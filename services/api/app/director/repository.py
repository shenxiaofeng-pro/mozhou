import json
from sqlite3 import Connection, Row
from uuid import uuid4

from app.creative_safety import CreativeSafetyGate, CreativeSafetyProvenance
from app.database import Database
from app.director.rules import regeneration_impact
from app.manuscript.chapters import insert_chapter
from app.models import (
    BookBlueprint,
    BookBlueprintContent,
    BookBlueprintField,
    ChapterStatus,
    ChapterVersionSource,
    DirectorEntityProposal,
    DirectorExpansionDraft,
    DirectorFieldProposal,
    DirectorPlanningSnapshot,
    DirectorStartupCandidate,
    Genre,
    RollingChapterPlan,
    RollingChapterPlanContent,
    UpdateBookBlueprintRequest,
    UpdateRollingChapterPlanRequest,
    UpdateVolumePlanRequest,
    VolumePlan,
    VolumePlanContent,
)
from app.review.repository import ReviewRepository


class DirectorNotFoundError(LookupError):
    pass


class StaleDirectorRevisionError(RuntimeError):
    pass


class InvalidDirectorChangeError(ValueError):
    pass


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _all_field_state[Value](value: Value) -> dict[BookBlueprintField, Value]:
    return {field: value for field in BookBlueprintField}


class DirectorRepository:
    def __init__(self, database: Database) -> None:
        self.database = database
        self._creative_safety_gate: CreativeSafetyGate | None = None

    def set_creative_safety_gate(self, gate: CreativeSafetyGate) -> None:
        self._creative_safety_gate = gate

    def _require_creative_safety(
        self,
        project_id: str,
        expected: CreativeSafetyProvenance | None,
    ) -> None:
        if self._creative_safety_gate is not None:
            self._creative_safety_gate.require_creative_safety(project_id, expected)

    def get_book_blueprint(self, project_id: str) -> BookBlueprint | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM book_blueprints WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return self.parse_book_blueprint(row) if row is not None else None

    def get_snapshot(self, project_id: str) -> DirectorPlanningSnapshot:
        with self.database.connect() as connection:
            if (
                connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
                is None
            ):
                raise DirectorNotFoundError(project_id)
        return DirectorPlanningSnapshot(
            book_blueprint=self.get_book_blueprint(project_id),
            volume_plans=self.list_volume_plans(project_id),
            rolling_chapter_plans=self.list_rolling_chapter_plans(project_id),
        )

    def require_book_blueprint(self, project_id: str) -> BookBlueprint:
        blueprint = self.get_book_blueprint(project_id)
        if blueprint is None:
            raise DirectorNotFoundError(project_id)
        return blueprint

    def list_volume_plans(self, project_id: str) -> list[VolumePlan]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM volume_plans WHERE project_id = ? ORDER BY volume_number",
                (project_id,),
            ).fetchall()
        return [self.parse_volume_plan(row) for row in rows]

    def list_rolling_chapter_plans(self, project_id: str) -> list[RollingChapterPlan]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM rolling_chapter_plans WHERE project_id = ? ORDER BY chapter_number",
                (project_id,),
            ).fetchall()
        return [self.parse_rolling_plan(row) for row in rows]

    def get_rolling_plan_for_chapter(
        self,
        project_id: str,
        chapter_number: int,
    ) -> RollingChapterPlan | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM rolling_chapter_plans WHERE project_id = ? AND chapter_number = ?",
                (project_id, chapter_number),
            ).fetchone()
        return self.parse_rolling_plan(row) if row is not None else None

    @staticmethod
    def adoption_content(
        connection: Connection,
        project_id: str,
        candidate: BookBlueprintContent,
        *,
        adopt_title: bool,
    ) -> BookBlueprintContent:
        project = connection.execute(
            "SELECT title FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if project is None:
            raise DirectorNotFoundError(project_id)
        return candidate if adopt_title else candidate.model_copy(update={"title": project["title"]})

    def select_startup_candidate(
        self,
        project_id: str,
        idea: str,
        candidate: DirectorStartupCandidate,
        expected_blueprint_revision: int | None,
        creative_safety: CreativeSafetyProvenance | None = None,
        *,
        adopt_title: bool = False,
    ) -> BookBlueprint:
        timestamp = _now_iso()
        blueprint_id = str(uuid4())
        locks = _all_field_state(False)
        versions = _all_field_state(1)
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_creative_safety(project_id, creative_safety)
            content = self.adoption_content(
                connection, project_id, candidate.blueprint, adopt_title=adopt_title
            )
            existing = connection.execute(
                "SELECT revision FROM book_blueprints WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if existing is not None:
                if expected_blueprint_revision != int(existing["revision"]):
                    raise StaleDirectorRevisionError(str(existing["revision"]))
                raise InvalidDirectorChangeError("startup_candidate_already_selected")
            if expected_blueprint_revision is not None:
                raise StaleDirectorRevisionError("missing_blueprint")
            connection.execute(
                """
                INSERT INTO book_blueprints (
                    id, project_id, idea, content_json, locks_json,
                    field_versions_json, stale_fields_json, plan_stale,
                    source_candidate_id, revision, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '[]', 1, ?, 0, ?, ?)
                """,
                (
                    blueprint_id,
                    project_id,
                    idea,
                    content.model_dump_json(),
                    _json({field.value: value for field, value in locks.items()}),
                    _json({field.value: value for field, value in versions.items()}),
                    candidate.id,
                    timestamp,
                    timestamp,
                ),
            )
            self._sync_project(connection, project_id, content, timestamp)
            row = connection.execute(
                "SELECT * FROM book_blueprints WHERE id = ?",
                (blueprint_id,),
            ).fetchone()
        if row is None:
            raise DirectorNotFoundError(blueprint_id)
        return self.parse_book_blueprint(row)

    def update_book_blueprint(
        self,
        project_id: str,
        request: UpdateBookBlueprintRequest,
    ) -> BookBlueprint:
        current = self.require_book_blueprint(project_id)
        if current.revision != request.expected_revision:
            raise StaleDirectorRevisionError(str(current.revision))
        before = current.content.model_dump(mode="json")
        after = request.content.model_dump(mode="json")
        actual_changed = {
            field for field in BookBlueprintField if before[field.value] != after[field.value]
        }
        declared = set(request.changed_fields)
        if actual_changed != declared:
            raise InvalidDirectorChangeError("declared_fields_do_not_match")
        for field in actual_changed:
            remains_locked = request.lock_updates.get(field, current.locks[field])
            if current.locks[field] and remains_locked:
                raise InvalidDirectorChangeError("locked_field")
        locks = dict(current.locks)
        locks.update(request.lock_updates)
        versions = dict(current.field_versions)
        for field in actual_changed:
            versions[field] += 1
        stale = set(current.stale_fields)
        plan_stale = current.plan_stale
        for field in actual_changed:
            stale.discard(field)
            impact = regeneration_impact(current, field)
            stale.update(
                dependant for dependant in impact.downstream_affected if not locks[dependant]
            )
            plan_stale = plan_stale or impact.will_mark_plan_stale
        revision = current.revision + 1
        timestamp = _now_iso()
        with self.database.connect() as connection:
            result = connection.execute(
                """
                UPDATE book_blueprints
                SET content_json = ?, locks_json = ?, field_versions_json = ?,
                    stale_fields_json = ?, plan_stale = ?, revision = ?, updated_at = ?
                WHERE project_id = ? AND revision = ?
                """,
                (
                    request.content.model_dump_json(),
                    _json({field.value: value for field, value in locks.items()}),
                    _json({field.value: value for field, value in versions.items()}),
                    _json([field.value for field in BookBlueprintField if field in stale]),
                    int(plan_stale),
                    revision,
                    timestamp,
                    project_id,
                    request.expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise StaleDirectorRevisionError(str(current.revision))
            self._sync_project(connection, project_id, request.content, timestamp)
            row = connection.execute(
                "SELECT * FROM book_blueprints WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if row is None:
            raise DirectorNotFoundError(project_id)
        return self.parse_book_blueprint(row)

    def apply_field_proposal(
        self,
        project_id: str,
        proposal: DirectorFieldProposal,
        expected_revision: int,
        creative_safety: CreativeSafetyProvenance | None = None,
    ) -> BookBlueprint:
        timestamp = _now_iso()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_creative_safety(project_id, creative_safety)
            row = connection.execute(
                "SELECT * FROM book_blueprints WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise DirectorNotFoundError(project_id)
            current = self.parse_book_blueprint(row)
            if (
                current.revision != expected_revision
                or proposal.project_id != project_id
                or proposal.blueprint_revision != expected_revision
            ):
                raise StaleDirectorRevisionError(str(current.revision))
            field = proposal.target_field
            if current.locks[field]:
                raise InvalidDirectorChangeError("locked_field")
            next_value = self._coerce_field_value(field, proposal.value)
            content_payload = current.content.model_dump(mode="json")
            if content_payload[field.value] == next_value:
                raise InvalidDirectorChangeError("unchanged_proposal")
            content_payload[field.value] = next_value
            content = BookBlueprintContent.model_validate(content_payload)
            versions = dict(current.field_versions)
            versions[field] += 1
            stale = set(current.stale_fields)
            stale.discard(field)
            impact = regeneration_impact(current, field)
            stale.update(
                dependant
                for dependant in impact.downstream_affected
                if not current.locks[dependant]
            )
            result = connection.execute(
                """
                UPDATE book_blueprints
                SET content_json = ?, field_versions_json = ?, stale_fields_json = ?,
                    plan_stale = ?, revision = revision + 1, updated_at = ?
                WHERE project_id = ? AND revision = ?
                """,
                (
                    content.model_dump_json(),
                    _json({item.value: value for item, value in versions.items()}),
                    _json([item.value for item in BookBlueprintField if item in stale]),
                    int(current.plan_stale or impact.will_mark_plan_stale),
                    timestamp,
                    project_id,
                    expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise StaleDirectorRevisionError(str(current.revision))
            self._sync_project(connection, project_id, content, timestamp)
            updated = connection.execute(
                "SELECT * FROM book_blueprints WHERE project_id = ?", (project_id,)
            ).fetchone()
        if updated is None:
            raise DirectorNotFoundError(project_id)
        return self.parse_book_blueprint(updated)

    def apply_expansion(
        self,
        project_id: str,
        proposal: DirectorExpansionDraft,
        expected_blueprint_revision: int,
        creative_safety: CreativeSafetyProvenance | None = None,
    ) -> tuple[BookBlueprint, list[VolumePlan], list[RollingChapterPlan]]:
        timestamp = _now_iso()
        volumes_by_number: dict[int, str] = {}
        manuscript_volumes: dict[int, str] = {}
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_creative_safety(project_id, creative_safety)
            blueprint_row = connection.execute(
                "SELECT * FROM book_blueprints WHERE project_id = ?", (project_id,)
            ).fetchone()
            if blueprint_row is None:
                raise DirectorNotFoundError(project_id)
            blueprint = self.parse_book_blueprint(blueprint_row)
            if blueprint.revision != expected_blueprint_revision:
                raise StaleDirectorRevisionError(str(blueprint.revision))
            if blueprint.stale_fields:
                raise InvalidDirectorChangeError("blueprint_has_stale_fields")
            for volume_content in sorted(proposal.volumes, key=lambda item: item.volume_number):
                existing = connection.execute(
                    "SELECT * FROM volume_plans WHERE project_id = ? AND volume_number = ?",
                    (project_id, volume_content.volume_number),
                ).fetchone()
                if existing is not None and bool(existing["locked"]):
                    if (
                        VolumePlanContent.model_validate_json(existing["content_json"])
                        != volume_content
                    ):
                        raise InvalidDirectorChangeError("locked_volume_plan")
                    volume_id = str(existing["id"])
                elif existing is None:
                    volume_id = str(uuid4())
                    connection.execute(
                        """
                        INSERT INTO volume_plans (
                            id, project_id, volume_number, content_json, locked,
                            revision, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, 0, 0, ?, ?)
                        """,
                        (
                            volume_id,
                            project_id,
                            volume_content.volume_number,
                            volume_content.model_dump_json(),
                            timestamp,
                            timestamp,
                        ),
                    )
                else:
                    volume_id = str(existing["id"])
                    connection.execute(
                        """
                        UPDATE volume_plans SET content_json = ?, revision = revision + 1,
                            updated_at = ? WHERE id = ?
                        """,
                        (volume_content.model_dump_json(), timestamp, volume_id),
                    )
                volumes_by_number[volume_content.volume_number] = volume_id

                manuscript_volumes[volume_content.volume_number] = self._ensure_volume(
                    connection, project_id, volume_content, timestamp
                )

            for chapter_content in sorted(proposal.chapters, key=lambda item: item.chapter_number):
                existing = connection.execute(
                    "SELECT * FROM rolling_chapter_plans "
                    "WHERE project_id = ? AND chapter_number = ?",
                    (project_id, chapter_content.chapter_number),
                ).fetchone()
                volume_number = chapter_content.volume_number
                if volume_number is None and existing is not None:
                    volume_number = next(
                        (
                            n
                            for n, vid in volumes_by_number.items()
                            if vid == existing["volume_plan_id"]
                        ),
                        None,
                    )
                volume_number = volume_number or min(volumes_by_number)
                plan_id = volumes_by_number[volume_number]
                # The stored relation is authoritative even if the volume is later renumbered.
                chapter_content = chapter_content.model_copy(update={"volume_number": None})
                if existing is not None and bool(existing["locked"]):
                    if (
                        existing["volume_plan_id"] != plan_id
                        or RollingChapterPlanContent.model_validate_json(existing["content_json"])
                        != chapter_content
                    ):
                        raise InvalidDirectorChangeError("locked_chapter_plan")
                elif existing is None:
                    connection.execute(
                        """
                        INSERT INTO rolling_chapter_plans (
                            id, project_id, volume_plan_id, chapter_number,
                            content_json, locked, revision, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?)
                        """,
                        (
                            str(uuid4()),
                            project_id,
                            plan_id,
                            chapter_content.chapter_number,
                            chapter_content.model_dump_json(),
                            timestamp,
                            timestamp,
                        ),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE rolling_chapter_plans
                        SET volume_plan_id = ?, content_json = ?, revision = revision + 1,
                            updated_at = ? WHERE id = ?
                        """,
                        (
                            plan_id,
                            chapter_content.model_dump_json(),
                            timestamp,
                            existing["id"],
                        ),
                    )
                self._apply_chapter_plan(
                    connection,
                    project_id,
                    manuscript_volumes[volume_number],
                    volume_number,
                    chapter_content,
                    timestamp,
                )
            for entity in proposal.entities:
                self._insert_entity_if_missing(connection, project_id, entity, timestamp)
            result = connection.execute(
                """
                UPDATE book_blueprints
                SET plan_stale = 0, updated_at = ?
                WHERE project_id = ? AND revision = ?
                """,
                (timestamp, project_id, expected_blueprint_revision),
            )
            if result.rowcount != 1:
                raise StaleDirectorRevisionError(str(blueprint.revision))
            connection.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (timestamp, project_id),
            )
        return (
            self.require_book_blueprint(project_id),
            self.list_volume_plans(project_id),
            self.list_rolling_chapter_plans(project_id),
        )

    @staticmethod
    def _ensure_volume(
        connection: Connection, project_id: str, plan: VolumePlanContent, timestamp: str
    ) -> str:
        volume = connection.execute(
            "SELECT id, deleted_at FROM manuscript_volumes WHERE project_id=? AND volume_number=?",
            (project_id, plan.volume_number),
        ).fetchone()
        if volume is not None:
            if volume["deleted_at"] is not None:
                raise InvalidDirectorChangeError("volume_deleted")
            return str(volume["id"])
        volume_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO manuscript_volumes (
                id, project_id, volume_number, title, sort_key, revision, created_at, updated_at
            )
            SELECT ?, ?, ?, ?, COALESCE(MAX(sort_key), 0) + 1024, 0, ?, ?
            FROM manuscript_volumes WHERE project_id = ? AND deleted_at IS NULL
            """,
            (
                volume_id,
                project_id,
                plan.volume_number,
                plan.title,
                timestamp,
                timestamp,
                project_id,
            ),
        )
        return volume_id

    @staticmethod
    def _apply_chapter_plan(
        connection: Connection,
        project_id: str,
        volume_id: str,
        volume_number: int,
        plan: RollingChapterPlanContent,
        timestamp: str,
    ) -> None:
        chapter = connection.execute(
            "SELECT * FROM chapters WHERE project_id = ? AND chapter_number = ?",
            (project_id, plan.chapter_number),
        ).fetchone()
        if chapter is None:
            insert_chapter(
                connection,
                chapter_id=str(uuid4()),
                project_id=project_id,
                volume_id=volume_id,
                volume_number=volume_number,
                chapter_number=plan.chapter_number,
                title=plan.title,
                brief=plan,
                timestamp=timestamp,
            )
            return
        if chapter["deleted_at"] is not None or chapter["status"] == ChapterStatus.APPROVED.value:
            return
        placeholders = {f"第{plan.chapter_number}章 未命名"}
        if plan.chapter_number == 1:
            placeholders.add("第一章 未命名")
        title = chapter["title"]
        if not chapter["content"].strip() and title in placeholders:
            title = plan.title
        fields = (
            "reader_promise",
            "opening_hook",
            "state_change",
            "emotional_payoff",
            "ending_cliffhanger",
        )
        brief = [chapter[key] if chapter[key].strip() else getattr(plan, key) for key in fields]
        if title == chapter["title"] and brief == [chapter[key] for key in fields]:
            return
        result = connection.execute(
            """
            UPDATE chapters SET title = ?, reader_promise = ?, opening_hook = ?,
                state_change = ?, emotional_payoff = ?, ending_cliffhanger = ?,
                revision = revision + 1, updated_at = ?
            WHERE id = ? AND revision = ? AND status != 'approved' AND deleted_at IS NULL
            """,
            (title, *brief, timestamp, chapter["id"], chapter["revision"]),
        )
        if result.rowcount != 1:
            raise StaleDirectorRevisionError(str(chapter["revision"]))
        ReviewRepository.append_chapter_version(
            connection,
            chapter_id=chapter["id"],
            chapter_revision=int(chapter["revision"]) + 1,
            content=chapter["content"],
            source=ChapterVersionSource.MANUAL_SAVE,
            created_at=timestamp,
        )

    def update_volume_plan(
        self,
        project_id: str,
        plan_id: str,
        request: UpdateVolumePlanRequest,
    ) -> VolumePlan:
        timestamp = _now_iso()
        with self.database.connect() as connection:
            current = connection.execute(
                "SELECT * FROM volume_plans WHERE id = ? AND project_id = ?",
                (plan_id, project_id),
            ).fetchone()
            if current is None:
                raise DirectorNotFoundError(plan_id)
            if int(current["revision"]) != request.expected_revision:
                raise StaleDirectorRevisionError(str(current["revision"]))
            previous = VolumePlanContent.model_validate_json(current["content_json"])
            if bool(current["locked"]) and request.locked and previous != request.content:
                raise InvalidDirectorChangeError("locked_volume_plan")
            result = connection.execute(
                """
                UPDATE volume_plans SET volume_number = ?, content_json = ?, locked = ?,
                    revision = revision + 1, updated_at = ?
                WHERE id = ? AND project_id = ? AND revision = ?
                """,
                (
                    request.content.volume_number,
                    request.content.model_dump_json(),
                    int(request.locked),
                    timestamp,
                    plan_id,
                    project_id,
                    request.expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise StaleDirectorRevisionError(str(request.expected_revision))
            row = connection.execute(
                "SELECT * FROM volume_plans WHERE id = ?",
                (plan_id,),
            ).fetchone()
        if row is None:
            raise DirectorNotFoundError(plan_id)
        return self.parse_volume_plan(row)

    def update_rolling_plan(
        self,
        project_id: str,
        plan_id: str,
        request: UpdateRollingChapterPlanRequest,
    ) -> RollingChapterPlan:
        timestamp = _now_iso()
        with self.database.connect() as connection:
            current = connection.execute(
                "SELECT * FROM rolling_chapter_plans WHERE id = ? AND project_id = ?",
                (plan_id, project_id),
            ).fetchone()
            if current is None:
                raise DirectorNotFoundError(plan_id)
            if int(current["revision"]) != request.expected_revision:
                raise StaleDirectorRevisionError(str(current["revision"]))
            previous = RollingChapterPlanContent.model_validate_json(current["content_json"])
            if bool(current["locked"]) and request.locked and previous != request.content:
                raise InvalidDirectorChangeError("locked_chapter_plan")
            result = connection.execute(
                """
                UPDATE rolling_chapter_plans
                SET chapter_number = ?, content_json = ?, locked = ?,
                    revision = revision + 1, updated_at = ?
                WHERE id = ? AND project_id = ? AND revision = ?
                """,
                (
                    request.content.chapter_number,
                    request.content.model_dump_json(),
                    int(request.locked),
                    timestamp,
                    plan_id,
                    project_id,
                    request.expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise StaleDirectorRevisionError(str(request.expected_revision))
            row = connection.execute(
                "SELECT * FROM rolling_chapter_plans WHERE id = ?",
                (plan_id,),
            ).fetchone()
        if row is None:
            raise DirectorNotFoundError(plan_id)
        return self.parse_rolling_plan(row)

    @staticmethod
    def _coerce_field_value(
        field: BookBlueprintField,
        value: str | list[str],
    ) -> object:
        if field == BookBlueprintField.CORE_SELLING_POINTS:
            if not isinstance(value, list):
                raise InvalidDirectorChangeError("selling_points_must_be_list")
            return value
        if not isinstance(value, str):
            raise InvalidDirectorChangeError("field_must_be_text")
        if field == BookBlueprintField.REBIRTH_YEAR:
            try:
                return int(value)
            except ValueError as error:
                raise InvalidDirectorChangeError("rebirth_year_must_be_integer") from error
        if field == BookBlueprintField.GENRE:
            try:
                return Genre(value).value
            except ValueError as error:
                raise InvalidDirectorChangeError("invalid_genre") from error
        return value

    @staticmethod
    def _sync_project(
        connection: Connection,
        project_id: str,
        content: BookBlueprintContent,
        timestamp: str,
    ) -> None:
        connection.execute(
            """
            UPDATE projects
            SET title = ?, genre = ?, rebirth_year = ?, rebirth_location = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                content.title,
                content.genre.value,
                content.rebirth_year,
                content.rebirth_location,
                timestamp,
                project_id,
            ),
        )

    @staticmethod
    def _insert_entity_if_missing(
        connection: Connection,
        project_id: str,
        entity: DirectorEntityProposal,
        timestamp: str,
    ) -> None:
        existing = connection.execute(
            "SELECT 1 FROM story_entities WHERE project_id = ? AND kind = ? AND name = ?",
            (project_id, entity.kind.value, entity.name),
        ).fetchone()
        if existing is not None:
            return
        connection.execute(
            """
            INSERT INTO story_entities (
                id, project_id, kind, name, role, goal, current_state,
                relationship_notes, revision, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                str(uuid4()),
                project_id,
                entity.kind.value,
                entity.name,
                entity.role,
                entity.goal,
                entity.initial_state,
                entity.relationship_notes,
                timestamp,
                timestamp,
            ),
        )

    @staticmethod
    def parse_book_blueprint(row: Row) -> BookBlueprint:
        return BookBlueprint.model_validate(
            {
                **dict(row),
                "content": json.loads(row["content_json"]),
                "locks": json.loads(row["locks_json"]),
                "field_versions": json.loads(row["field_versions_json"]),
                "stale_fields": json.loads(row["stale_fields_json"]),
                "plan_stale": bool(row["plan_stale"]),
            }
        )

    @staticmethod
    def parse_volume_plan(row: Row) -> VolumePlan:
        return VolumePlan.model_validate(
            {
                **json.loads(row["content_json"]),
                "id": row["id"],
                "project_id": row["project_id"],
                "revision": row["revision"],
                "locked": bool(row["locked"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    @staticmethod
    def parse_rolling_plan(row: Row) -> RollingChapterPlan:
        return RollingChapterPlan.model_validate(
            {
                **json.loads(row["content_json"]),
                "id": row["id"],
                "project_id": row["project_id"],
                "volume_plan_id": row["volume_plan_id"],
                "revision": row["revision"],
                "locked": bool(row["locked"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
