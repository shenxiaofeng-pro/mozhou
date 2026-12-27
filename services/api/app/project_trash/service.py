import json
import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from app.database import Database
from app.models import Project
from app.project_visibility import identifier, owned_tables

from .models import (
    MoveToTrashRequest,
    PermanentlyDeletedProject,
    PermanentlyDeleteProjectRequest,
    ProjectTrashEntry,
    ProjectTrashImpact,
    RestoreProjectRequest,
)


class ProjectTrashNotFoundError(LookupError):
    pass


class ProjectTrashConflictError(ValueError):
    pass


def _row_digest(row: sqlite3.Row, *, ignored_columns: set[str] | None = None) -> str:
    keys = row.keys()
    values = {
        key: {"blob_sha256": sha256(row[key]).hexdigest()}
        if isinstance(row[key], bytes)
        else row[key]
        for key in keys
        if key not in (ignored_columns or set())
    }
    return sha256(
        json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


class ProjectTrashService:
    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def _project(connection: sqlite3.Connection, project_id: str) -> Project:
        row = connection.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise ProjectTrashNotFoundError(project_id)
        return Project.model_validate(dict(row))

    @staticmethod
    def _counts(connection: sqlite3.Connection, project_id: str) -> dict[str, int]:
        return {
            key: int(connection.execute(query, (project_id,)).fetchone()[0])
            for key, query in {
                "chapter_count": "SELECT COUNT(*) FROM chapters WHERE project_id = ?",
                "chapter_version_count": (
                    "SELECT COUNT(*) FROM chapter_versions AS version "
                    "JOIN chapters AS chapter ON chapter.id = version.chapter_id "
                    "WHERE chapter.project_id = ?"
                ),
                "recovery_point_count": (
                    "SELECT COUNT(*) FROM project_recovery_points WHERE project_id = ?"
                ),
                "comic_project_count": "SELECT COUNT(*) FROM comic_projects WHERE project_id = ?",
            }.items()
        }

    @staticmethod
    def _job_counts(connection: sqlite3.Connection, project_id: str) -> tuple[int, int]:
        jobs = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE project_id = ? "
            "AND state NOT IN ('succeeded', 'failed', 'cancelled', 'interrupted')",
            (project_id,),
        ).fetchone()[0]
        legacy = connection.execute(
            "SELECT COUNT(*) FROM generation_runs AS run "
            "JOIN chapters AS chapter ON chapter.id = run.chapter_id "
            "WHERE chapter.project_id = ? AND run.state NOT IN ('drafted', 'applied', 'interrupted')",
            (project_id,),
        ).fetchone()[0]
        return int(jobs + legacy), int(legacy)

    @staticmethod
    def _content_fingerprint(connection: sqlite3.Connection, project_id: str) -> str:
        digest = sha256()
        for table, owner in sorted(owned_tables(connection).items()):
            digest.update(table.encode())
            for row in connection.execute(
                f"SELECT row.* FROM {identifier(table)} AS row WHERE {owner} = ? ORDER BY row.rowid",
                (project_id,),
            ):
                digest.update(_row_digest(row).encode())
        for row in connection.execute(
            "SELECT * FROM project_trash WHERE project_id = ?", (project_id,)
        ):
            digest.update(_row_digest(row).encode())
        return digest.hexdigest()

    def _impact(self, connection: sqlite3.Connection, project_id: str) -> ProjectTrashImpact:
        project = self._project(connection, project_id)
        trash = connection.execute(
            "SELECT trash_token FROM project_trash WHERE project_id = ?", (project_id,)
        ).fetchone()
        active, legacy = self._job_counts(connection, project_id)
        return ProjectTrashImpact(
            project_id=project_id,
            title=project.title,
            in_trash=trash is not None,
            trash_token=str(trash[0]) if trash is not None else None,
            active_job_count=active,
            legacy_active_job_count=legacy,
            blocker_reasons=["作品仍有活动生成任务，请等待完成或取消后再操作"] if active else [],
            impact_sha256=self._content_fingerprint(connection, project_id),
            **self._counts(connection, project_id),
        )

    def impact(self, project_id: str) -> ProjectTrashImpact:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            return self._impact(connection, project_id)

    def _entry(self, connection: sqlite3.Connection, project_id: str) -> ProjectTrashEntry:
        project = self._project(connection, project_id)
        row = connection.execute(
            "SELECT * FROM project_trash WHERE project_id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise ProjectTrashConflictError("作品不在回收站")
        return ProjectTrashEntry(
            project=project,
            trashed_at=row["trashed_at"],
            trash_token=row["trash_token"],
            **self._counts(connection, project_id),
        )

    def list_entries(self) -> list[ProjectTrashEntry]:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            return [
                self._entry(connection, row[0])
                for row in connection.execute(
                    "SELECT project_id FROM project_trash ORDER BY trashed_at DESC, project_id"
                ).fetchall()
            ]

    @staticmethod
    def _require_snapshot(impact: ProjectTrashImpact, body: MoveToTrashRequest) -> None:
        if impact.title != body.confirm_title:
            raise ProjectTrashConflictError("作品名不匹配，请输入准确书名")
        if impact.impact_sha256 != body.expected_impact_sha256:
            raise ProjectTrashConflictError("预览后作品内容已变化，请刷新影响范围后重新确认")

    @staticmethod
    def _require_confirmation(impact: ProjectTrashImpact, body: MoveToTrashRequest) -> None:
        ProjectTrashService._require_snapshot(impact, body)
        if impact.active_job_count:
            raise ProjectTrashConflictError(impact.blocker_reasons[0])

    def interrupt_legacy(self, project_id: str, body: MoveToTrashRequest) -> ProjectTrashImpact:
        """Explicitly stop accepting results from old runs; never cancel paid calls implicitly."""
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            impact = self._impact(connection, project_id)
            if impact.in_trash:
                raise ProjectTrashConflictError("作品已在回收站")
            self._require_snapshot(impact, body)
            if not impact.legacy_active_job_count:
                raise ProjectTrashConflictError("当前没有可中断的旧版生成记录，请刷新后继续")
            timestamp = datetime.now(UTC).isoformat()
            runs = connection.execute(
                "SELECT run.id FROM generation_runs AS run "
                "JOIN chapters AS chapter ON chapter.id = run.chapter_id "
                "WHERE chapter.project_id = ? AND run.state IN ('context_ready', 'generating')",
                (project_id,),
            ).fetchall()
            for row in runs:
                run_id = str(row[0])
                connection.execute(
                    "UPDATE generation_runs SET state = 'interrupted', updated_at = ? WHERE id = ?",
                    (timestamp, run_id),
                )
                connection.execute(
                    "INSERT INTO run_events(id, run_id, sequence, state, created_at) "
                    "SELECT ?, ?, COALESCE(MAX(sequence), 0) + 1, 'interrupted', ? "
                    "FROM run_events WHERE run_id = ?",
                    (str(uuid4()), run_id, timestamp, run_id),
                )
            return self._impact(connection, project_id)

    def move_to_trash(self, project_id: str, body: MoveToTrashRequest) -> ProjectTrashEntry:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            impact = self._impact(connection, project_id)
            if impact.in_trash:
                raise ProjectTrashConflictError("作品已在回收站")
            self._require_confirmation(impact, body)
            connection.execute(
                "INSERT INTO project_trash(project_id, trashed_at, trash_token) VALUES (?, ?, ?)",
                (project_id, datetime.now(UTC).isoformat(), str(uuid4())),
            )
            return self._entry(connection, project_id)

    def restore(self, project_id: str, body: RestoreProjectRequest) -> Project:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            entry = self._entry(connection, project_id)
            if entry.trash_token != body.expected_trash_token:
                raise ProjectTrashConflictError("回收记录已变化，请刷新后重试")
            connection.execute("DELETE FROM project_trash WHERE project_id = ?", (project_id,))
            return entry.project

    def permanently_delete(
        self, project_id: str, body: PermanentlyDeleteProjectRequest
    ) -> PermanentlyDeletedProject:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            impact = self._impact(connection, project_id)
            if not impact.in_trash or impact.trash_token != body.expected_trash_token:
                raise ProjectTrashConflictError("回收记录已变化，请刷新后重试")
            self._require_confirmation(impact, body)
            before = self._protected_fingerprint(connection, project_id)
            connection.execute("PRAGMA defer_foreign_keys=ON")
            connection.execute("DELETE FROM project_trash WHERE project_id = ?", (project_id,))
            try:
                # These records bind a SET NULL pointer to other columns with a
                # CHECK. Delete the owned dependant first: deferred FKs do not
                # defer CHECK constraints during SQLite's cascading traversal.
                for table in (
                    "canon_delta_candidates",
                    "author_preference_candidates",
                    "rolling_plan_replenishments",
                ):
                    connection.execute(
                        f"DELETE FROM {identifier(table)} WHERE project_id = ?", (project_id,)
                    )
                connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ProjectTrashConflictError("作品存在异常关联，已取消删除并保留全部内容")
                if before != self._protected_fingerprint(connection, project_id):
                    raise ProjectTrashConflictError("删除将影响其他作品或共享资料，已取消删除")
            except sqlite3.IntegrityError as error:
                raise ProjectTrashConflictError(
                    "作品存在异常关联，已取消删除并保留全部内容"
                ) from error
            return PermanentlyDeletedProject(project_id=project_id)

    @staticmethod
    def _protected_fingerprint(connection: sqlite3.Connection, project_id: str) -> str:
        """Rollback even valid cross-project CASCADE links; retain every shared asset.

        Only two nullable provenance pointers may clear when their source is purged.
        Hash one row at a time so long novels and recovery BLOBs do not accumulate.
        """
        owners = owned_tables(connection)
        digest = sha256()
        for table_row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall():
            table = str(table_row[0])
            owner = owners.get(table)
            if table == "project_trash":
                owner = 'row."project_id"'
            query = f"SELECT row.* FROM {identifier(table)} AS row"
            parameters: tuple[str, ...] = ()
            if owner is not None:
                query += f" WHERE ({owner}) IS NOT ?"
                parameters = (project_id,)
            query += " ORDER BY row.rowid"
            ignored = {
                "writing_pattern_recipes": {"created_from_project_id"},
                "craft_pattern_assets": {"source_job_id"},
            }.get(table, set())
            digest.update(table.encode())
            for row in connection.execute(query, parameters):
                digest.update(_row_digest(row, ignored_columns=ignored).encode())
        return digest.hexdigest()
