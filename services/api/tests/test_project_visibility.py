import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.database import Database
from app.jobs.models import JobKind
from app.jobs.repository import JobRepository
from app.main import create_app


def _project(client: TestClient, title: str = "回收隔离试验") -> dict[str, Any]:
    response = client.post(
        "/api/projects",
        json={
            "title": title,
            "genre": "urban_rebirth",
            "rebirth_year": 1992,
            "rebirth_location": "南平",
            "chapter_target_words": 500,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _trash(client: TestClient, project_id: str) -> dict[str, Any]:
    preview = client.get(f"/api/projects/{project_id}/trash-impact")
    assert preview.status_code == 200, preview.text
    impact = preview.json()
    response = client.post(
        f"/api/projects/{project_id}/trash",
        json={
            "confirm_title": impact["title"],
            "expected_impact_sha256": impact["impact_sha256"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _restore(client: TestClient, project_id: str, token: str) -> None:
    response = client.post(
        f"/api/project-trash/{project_id}/restore",
        json={"expected_trash_token": token},
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] == project_id


def test_old_chapter_links_cannot_read_or_save_a_trashed_project_and_restore_reopens_it(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(tmp_path / "visibility.db", defer_job_runtime=True)) as client:
        workspace = _project(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        original = "留在旧标签页里的正文。"
        saved = client.patch(
            f"/api/chapters/{chapter_id}",
            json={"content": original, "expected_revision": 0},
        )
        assert saved.status_code == 200, saved.text
        revision = saved.json()["revision"]
        versions = client.get(f"/api/chapters/{chapter_id}/versions").json()

        entry = _trash(client, project_id)
        for path in (
            f"/api/projects/{project_id}",
            f"/api/projects/{project_id}/summary",
            f"/api/chapters/{chapter_id}",
            f"/api/chapters/{chapter_id}/versions",
            f"/api/projects/{project_id}/export",
        ):
            response = client.get(path)
            assert response.status_code == 409, (path, response.text)
        rejected = client.patch(
            f"/api/chapters/{chapter_id}",
            json={"content": "不应落库的旧页面修改。", "expected_revision": revision},
        )
        assert rejected.status_code == 409, rejected.text

        _restore(client, project_id, entry["trash_token"])
        recovered = client.get(f"/api/chapters/{chapter_id}").json()
        assert recovered["content"] == original
        assert recovered["revision"] == revision
        assert client.get(f"/api/chapters/{chapter_id}/versions").json() == versions
        resaved = client.patch(
            f"/api/chapters/{chapter_id}",
            json={"content": "恢复后可以继续创作。", "expected_revision": revision},
        )
        assert resaved.status_code == 200, resaved.text
        assert resaved.json()["revision"] == revision + 1


def test_database_guard_rejects_a_save_after_its_project_was_trashed(tmp_path: Path) -> None:
    database_path = tmp_path / "inflight.db"
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        workspace = _project(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        database = Database(database_path)
        # This connection represents a request that already passed its read check.
        with database.connect() as delayed_save:
            before = delayed_save.execute(
                "SELECT content, revision FROM chapters WHERE id = ?", (chapter_id,)
            ).fetchone()
            assert before is not None
            assert delayed_save.execute(
                "SELECT 1 FROM project_trash WHERE project_id = ?", (project_id,)
            ).fetchone() is None
            with database.connect() as lifecycle:
                lifecycle.execute(
                    "INSERT INTO project_trash(project_id, trashed_at, trash_token) "
                    "VALUES (?, ?, ?)",
                    (project_id, "2026-09-16T00:00:00+00:00", str(uuid4())),
                )
            with pytest.raises(sqlite3.IntegrityError, match="project_trashed"):
                delayed_save.execute(
                    "UPDATE chapters SET content = ?, revision = revision + 1 "
                    "WHERE id = ? AND revision = ?",
                    ("竞态中的旧稿不能覆盖回收内容。", chapter_id, before["revision"]),
                )
        with database.connect() as connection:
            after = connection.execute(
                "SELECT content, revision FROM chapters WHERE id = ?", (chapter_id,)
            ).fetchone()
            assert tuple(after) == tuple(before)
            connection.execute("DELETE FROM project_trash WHERE project_id = ?", (project_id,))
        response = client.patch(
            f"/api/chapters/{chapter_id}",
            json={"content": "恢复后正常保存。", "expected_revision": before["revision"]},
        )
        assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE projects SET title = '不能修改的作品' WHERE id = :project_id",
        "DELETE FROM projects WHERE id = :project_id",
        (
            "INSERT INTO chapters (id, project_id, volume_id, volume_number, chapter_number, "
            "sort_key, title, content, status, revision, updated_at) "
            "SELECT :new_id, project_id, volume_id, volume_number, 99, 99999, title, content, "
            "status, revision, updated_at FROM chapters WHERE id = :chapter_id"
        ),
        "UPDATE chapters SET title = '不能修改的章节' WHERE id = :chapter_id",
        "DELETE FROM chapters WHERE id = :chapter_id",
        (
            "INSERT INTO chapter_versions (id, chapter_id, version_number, chapter_revision, "
            "content, content_sha256, source, is_candidate, created_at) "
            "SELECT :new_id, chapter_id, 99, chapter_revision, content, content_sha256, "
            "'manual_save', 0, created_at FROM chapter_versions WHERE id = :version_id"
        ),
        "UPDATE chapter_versions SET content = '不能修改的历史稿' WHERE id = :version_id",
        "DELETE FROM chapter_versions WHERE id = :version_id",
        (
            "UPDATE chapters SET project_id = :other_project_id, volume_id = :other_volume_id, "
            "chapter_number = 99 WHERE id = :chapter_id"
        ),
        (
            "UPDATE chapters SET project_id = :project_id, volume_id = :volume_id, "
            "chapter_number = 99 WHERE id = :other_chapter_id"
        ),
        (
            "UPDATE chapter_versions SET chapter_id = :other_chapter_id, version_number = 99 "
            "WHERE id = :version_id"
        ),
        (
            "UPDATE chapter_versions SET chapter_id = :chapter_id, version_number = 99 "
            "WHERE id = :other_version_id"
        ),
    ],
    ids=[
        "project-update", "project-delete", "chapter-insert", "chapter-update",
        "chapter-delete", "version-insert", "version-update", "version-delete",
        "chapter-reparent-out", "chapter-reparent-in", "version-reparent-out",
        "version-reparent-in",
    ],
)
def test_database_guards_cover_direct_and_indirect_writes_and_both_reparenting_ends(
    tmp_path: Path, statement: str,
) -> None:
    database_path = tmp_path / "raw-sql.db"
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        workspace = _project(client)
        other = _project(client, "不在回收站的另一部作品")
        chapter = workspace["chapters"][0]
        other_chapter = other["chapters"][0]
        project_id = workspace["project"]["id"]
        parameters = {
            "project_id": project_id,
            "chapter_id": chapter["id"],
            "volume_id": chapter["volume_id"],
            "version_id": client.get(f"/api/chapters/{chapter['id']}/versions").json()[0]["id"],
            "other_project_id": other["project"]["id"],
            "other_chapter_id": other_chapter["id"],
            "other_volume_id": other_chapter["volume_id"],
            "other_version_id": client.get(
                f"/api/chapters/{other_chapter['id']}/versions"
            ).json()[0]["id"],
            "new_id": str(uuid4()),
        }
        database = Database(database_path)

        def execute_and_rollback() -> None:
            with database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("PRAGMA defer_foreign_keys=ON")
                assert connection.execute(statement, parameters).rowcount == 1
                assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
                connection.rollback()

        # Every mutation is valid in an active project: a constraint typo must
        # never accidentally make the negative security assertion pass.
        execute_and_rollback()
        with database.connect() as connection:
            connection.execute(
                "INSERT INTO project_trash(project_id, trashed_at, trash_token) VALUES (?, ?, ?)",
                (project_id, "2026-09-16T00:00:00+00:00", str(uuid4())),
            )
        with pytest.raises(sqlite3.IntegrityError, match="project_trashed"):
            execute_and_rollback()
        assert client.get(f"/api/projects/{other['project']['id']}").json() == other
        with database.connect() as connection:
            connection.execute("DELETE FROM project_trash WHERE project_id = ?", (project_id,))
        assert client.get(f"/api/projects/{project_id}").json() == workspace
        execute_and_rollback()


def test_idea_lists_and_body_only_writes_respect_trash_without_hiding_global_ideas(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(tmp_path / "ideas.db", defer_job_runtime=True)) as client:
        project_id = _project(client)["project"]["id"]
        other_id = _project(client, "继续创作的作品")["project"]["id"]

        def idea(title: str, owner: str | None) -> dict[str, Any]:
            response = client.post(
                "/api/author-ideas",
                json={"title": title, "content": "一个尚未采用的创作想法。", "project_id": owner},
            )
            assert response.status_code == 201, response.text
            return response.json()

        global_idea = idea("全局灵感", None)
        hidden_idea = idea("回收作品的灵感", project_id)
        active_idea = idea("另一作品的灵感", other_id)
        entry = _trash(client, project_id)
        global_list = client.get("/api/author-ideas")
        assert global_list.status_code == 200, global_list.text
        assert global_list.json() == [global_idea]
        active_list = client.get("/api/author-ideas", params={"project_id": other_id})
        assert active_list.status_code == 200, active_list.text
        assert {row["id"] for row in active_list.json()} == {global_idea["id"], active_idea["id"]}
        assert client.get(
            "/api/author-ideas", params={"project_id": project_id}
        ).status_code == 409
        rejected = client.post(
            "/api/author-ideas",
            json={"title": "旧页面新灵感", "content": "不可写入回收作品。", "project_id": project_id},
        )
        assert rejected.status_code == 409, rejected.text
        updated = client.patch(
            f"/api/author-ideas/{hidden_idea['id']}",
            json={
                "title": "不应更新", "content": "不应更新", "status": "inbox",
                "expected_revision": hidden_idea["revision"],
            },
        )
        assert updated.status_code == 409, updated.text
        prepared = client.post(
            f"/api/author-ideas/{hidden_idea['id']}/prepare",
            json={"target_kind": "chapter_brief", "expected_revision": hidden_idea["revision"]},
        )
        assert prepared.status_code == 409, prepared.text
        new_global = idea("回收期间仍可记全局灵感", None)

        _restore(client, project_id, entry["trash_token"])
        restored = client.get("/api/author-ideas", params={"project_id": project_id})
        assert restored.status_code == 200, restored.text
        assert {row["id"] for row in restored.json()} == {
            global_idea["id"], hidden_idea["id"], new_global["id"],
        }
        assert next(row for row in restored.json() if row["id"] == hidden_idea["id"]) == hidden_idea


def test_child_routes_cannot_bypass_trash_via_production_comic_annotation_or_recovery_ids(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(tmp_path / "children.db", defer_job_runtime=True)) as client:
        workspace = _project(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        content = "山门尚未打开，他已听到门后的脚步声。"
        saved = client.patch(
            f"/api/chapters/{chapter_id}", json={"content": content, "expected_revision": 0},
        )
        assert saved.status_code == 200, saved.text
        chapter = saved.json()
        production = client.post(
            f"/api/projects/{project_id}/chapters/{chapter_id}/productions",
            json={
                "expected_chapter_revision": chapter["revision"],
                "expected_chapter_content_sha256": sha256(content.encode()).hexdigest(),
            },
        )
        assert production.status_code == 201, production.text
        production_id = production.json()["production"]["id"]
        comic = client.post(
            f"/api/projects/{project_id}/comic-projects",
            json={"title": "测试漫剧", "source_chapter_ids": [chapter_id]},
        )
        assert comic.status_code == 201, comic.text
        comic_id = comic.json()["project"]["id"]
        annotation = client.post(
            f"/api/chapters/{chapter_id}/annotations",
            json={
                "comment": "保留山门线索", "start_char": 0, "end_char": 2,
                "expected_chapter_revision": chapter["revision"],
            },
        )
        assert annotation.status_code == 201, annotation.text
        recovery = client.post(
            f"/api/projects/{project_id}/recovery-points", json={"label": "回收前恢复点"},
        )
        assert recovery.status_code == 201, recovery.text
        paths = (
            f"/api/chapter-productions/{production_id}",
            f"/api/chapter-productions/{production_id}/events",
            f"/api/comic-projects/{comic_id}",
            f"/api/comic-projects/{comic_id}/delete-impact",
            f"/api/directory-nodes/chapter/{chapter_id}/delete-impact",
            f"/api/chapters/{chapter_id}/annotations",
        )
        before = {}
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            before[path] = response.json()
        entry = _trash(client, project_id)
        for path in paths:
            response = client.get(path)
            assert response.status_code == 409, (path, response.text)
        rename = client.patch(
            f"/api/directory-nodes/chapter/{chapter_id}",
            json={"title": "旧目录页修改", "expected_revision": chapter["revision"]},
        )
        assert rename.status_code == 409, rename.text
        resolve = client.post(
            f"/api/chapter-annotations/{annotation.json()['id']}/resolve",
            json={"expected_revision": annotation.json()["revision"]},
        )
        assert resolve.status_code == 409, resolve.text
        copy_restore = client.post(f"/api/recovery-points/{recovery.json()['id']}/restore")
        assert copy_restore.status_code == 409, copy_restore.text
        assert client.get("/api/projects").json() == []
        _restore(client, project_id, entry["trash_token"])
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            assert response.json() == before[path]
        assert len(client.get("/api/projects").json()) == 1


def test_job_retry_and_late_job_submission_cannot_reactivate_a_trashed_project(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "jobs.db"
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        workspace = _project(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        jobs = JobRepository(Database(database_path))
        job, created = jobs.create_job(
            project_id=project_id, chapter_id=chapter_id, kind=JobKind.CHAPTER_DRAFT,
            idempotency_key="visibility-existing-job", input_payload={}, provider="demo", model="test",
        )
        assert created
        cancelled = client.post(f"/api/jobs/{job.id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["state"] == "cancelled"
        entry = _trash(client, project_id)
        assert client.get(f"/api/jobs/{job.id}").status_code == 409
        retried = client.post(f"/api/jobs/{job.id}/retry")
        assert retried.status_code == 409, retried.text
        with pytest.raises(sqlite3.IntegrityError, match="project_trashed"):
            jobs.retry_job(job.id)
        with pytest.raises(sqlite3.IntegrityError, match="project_trashed"):
            jobs.create_job(
                project_id=project_id, chapter_id=chapter_id, kind=JobKind.CHAPTER_DRAFT,
                idempotency_key="visibility-late-job", input_payload={}, provider="demo", model="test",
            )
        _restore(client, project_id, entry["trash_token"])
        restored = client.get(f"/api/jobs/{job.id}")
        assert restored.status_code == 200, restored.text
        assert restored.json()["state"] == "cancelled"
        assert restored.json()["attempts"] == []
        assert [item["id"] for item in client.get(f"/api/projects/{project_id}/jobs").json()] == [job.id]
