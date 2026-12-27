from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_archive_api import _m34_decided_archive, _m34_preference_archive
from test_author_repair_journey import _adopt_pattern
from test_database import initialize_pre_trash_fixture
from test_pattern_adaptation import PatternGateway, _activate_profile
from test_writing_patterns import _create_confirmed_project

from app.ai import AiGatewayManager
from app.database import CURRENT_SCHEMA_VERSION, Database
from app.jobs import JobKind, JobRepository
from app.main import create_app
from app.models import GenerationState
from app.project_trash.models import MoveToTrashRequest
from app.project_trash.service import ProjectTrashConflictError, ProjectTrashService
from app.repository import ProjectRepository


def _create(client: TestClient, title: str = "回收站测试小说") -> dict:
    response = client.post(
        "/api/projects",
        json={
            "title": title,
            "genre": "eastern_fantasy",
            "rebirth_year": 0,
            "rebirth_location": "测试仙界",
            "chapter_target_words": 3000,
            "safety_buffer_chapters": 3,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _move(client: TestClient, project_id: str) -> dict:
    impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
    response = client.post(
        f"/api/projects/{project_id}/trash",
        json={
            "confirm_title": impact["title"],
            "expected_impact_sha256": impact["impact_sha256"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _purge(client: TestClient, project_id: str):
    impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
    return client.request(
        "DELETE",
        f"/api/project-trash/{project_id}",
        json={
            "confirm_title": impact["title"],
            "expected_impact_sha256": impact["impact_sha256"],
            "expected_trash_token": impact["trash_token"],
        },
    )


def test_project_trash_migration_is_additive_and_installs_write_guards(tmp_path: Path) -> None:
    database = Database(tmp_path / "trash.db")
    database.initialize()
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 34
        assert CURRENT_SCHEMA_VERSION == 34
        columns = connection.execute("PRAGMA table_info(project_trash)").fetchall()
        assert [row["name"] for row in columns] == ["project_id", "trashed_at", "trash_token"]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'"
            ).fetchone()[0]
            > 0
        )


def test_v31_upgrade_preserves_original_rows_and_creates_consistent_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = Database(tmp_path / "v31.db")
    initialize_pre_trash_fixture(database, monkeypatch)
    project_id, chapter_id = str(uuid4()), str(uuid4())
    content = "升级前已经由作者确认的正文，不能变化。"
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO projects VALUES (?, '旧版作品', 'eastern_fantasy', 728, '九州', "
            "3000, 3, 'before', 'before')",
            (project_id,),
        )
        connection.execute(
            "INSERT INTO chapters(id, project_id, volume_number, chapter_number, title, content, "
            "status, revision, updated_at) VALUES (?, ?, 1, 1, '第一章', ?, 'approved', 4, 'before')",
            (chapter_id, project_id, content),
        )
        connection.execute(
            "INSERT INTO chapter_versions(id, chapter_id, version_number, chapter_revision, "
            "content, content_sha256, source, created_at) VALUES (?, ?, 1, 4, ?, ?, 'approval', 'before')",
            (str(uuid4()), chapter_id, content, sha256(content.encode()).hexdigest()),
        )
        tables = ("projects", "chapters", "chapter_versions")
        before = {
            table: [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')]
            for table in tables
        }
    database.initialize()
    with database.connect() as connection:
        after = {
            table: [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')]
            for table in tables
        }
        volume = connection.execute(
            "SELECT id FROM manuscript_volumes WHERE project_id = ? AND volume_number = 1",
            (project_id,),
        ).fetchone()
        before["chapters"][0].update(volume_id=volume["id"], sort_key=1024)
        assert after == before
        assert connection.execute("SELECT COUNT(*) FROM project_trash").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    backups = list((tmp_path / "backups").glob("mozhou-before-v34-*.db"))
    assert len(backups) == 1
    with Database(backups[0]).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 31
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT content FROM chapters").fetchone()[0] == content


def test_concurrent_recycle_confirmation_has_one_winner(tmp_path: Path) -> None:
    path = tmp_path / "concurrent.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        project_id = _create(client)["project"]["id"]
        service = ProjectTrashService(Database(path))
        impact = service.impact(project_id)
        body = MoveToTrashRequest(
            confirm_title=impact.title, expected_impact_sha256=impact.impact_sha256
        )
        barrier = Barrier(2)

        def move() -> str:
            barrier.wait(timeout=5)
            try:
                service.move_to_trash(project_id, body)
                return "moved"
            except ProjectTrashConflictError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(move) for _ in range(2)]
            assert sorted(future.result(timeout=10) for future in futures) == ["conflict", "moved"]
        assert len(service.list_entries()) == 1


def test_validation_unknown_ids_and_active_project_cannot_be_permanently_deleted(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(tmp_path / "validation.db", defer_job_runtime=True)) as client:
        project_id = _create(client)["project"]["id"]
        impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
        body = {
            "confirm_title": impact["title"],
            "expected_impact_sha256": impact["impact_sha256"],
        }
        for invalid in ({**body, "force": True}, {**body, "expected_impact_sha256": "anything"}):
            assert client.post(f"/api/projects/{project_id}/trash", json=invalid).status_code == 422
        assert client.get("/api/projects/not-a-uuid/trash-impact").status_code == 422
        assert client.get(f"/api/projects/{uuid4()}/trash-impact").status_code == 404
        assert (
            client.post(
                f"/api/project-trash/{uuid4()}/restore",
                json={
                    "expected_trash_token": str(uuid4()),
                },
            ).status_code
            == 404
        )
        response = client.request(
            "DELETE",
            f"/api/project-trash/{project_id}",
            json={
                **body,
                "expected_trash_token": str(uuid4()),
            },
        )
        assert response.status_code == 409
        assert client.get(f"/api/projects/{project_id}").status_code == 200


def test_confirmation_rejects_wrong_title_stale_content_and_old_recycle_tokens(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cas.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        workspace = _create(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
        wrong = client.post(
            f"/api/projects/{project_id}/trash",
            json={
                "confirm_title": "错误书名",
                "expected_impact_sha256": impact["impact_sha256"],
            },
        )
        assert wrong.status_code == 409
        # Same row count, timestamp and revision: the full body still invalidates the preview.
        with Database(path).connect() as connection:
            connection.execute(
                "UPDATE chapters SET content = ? WHERE id = ?", ("作者新正文", chapter_id)
            )
        stale = client.post(
            f"/api/projects/{project_id}/trash",
            json={
                "confirm_title": impact["title"],
                "expected_impact_sha256": impact["impact_sha256"],
            },
        )
        assert stale.status_code == 409
        assert client.get("/api/project-trash").json() == []
        first = _move(client, project_id)
        restored = client.post(
            f"/api/project-trash/{project_id}/restore",
            json={
                "expected_trash_token": first["trash_token"],
            },
        )
        assert restored.status_code == 200
        second = _move(client, project_id)
        assert second["trash_token"] != first["trash_token"]
        assert (
            client.post(
                f"/api/project-trash/{project_id}/restore",
                json={
                    "expected_trash_token": first["trash_token"],
                },
            ).status_code
            == 409
        )
        fresh = client.get(f"/api/projects/{project_id}/trash-impact").json()
        for wrong_fields in (
            {"expected_trash_token": first["trash_token"]},
            {"expected_impact_sha256": impact["impact_sha256"]},
            {"confirm_title": "错误书名"},
        ):
            response = client.request(
                "DELETE",
                f"/api/project-trash/{project_id}",
                json={
                    "confirm_title": fresh["title"],
                    "expected_impact_sha256": fresh["impact_sha256"],
                    "expected_trash_token": fresh["trash_token"],
                    **wrong_fields,
                },
            )
            assert response.status_code == 409
        assert client.get("/api/project-trash").json() == [second]


@pytest.mark.parametrize("job_state", ["queued", "running", "pause_requested"])
def test_nonterminal_durable_jobs_block_trash(tmp_path: Path, job_state: str) -> None:
    path = tmp_path / "jobs.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        project_id = _create(client)["project"]["id"]
        job, _created = JobRepository(Database(path)).create_job(
            project_id=project_id,
            kind=JobKind.CHAPTER_DRAFT,
            idempotency_key="trash-job",
            input_payload={},
            provider="demo",
            model="test",
        )
        with Database(path).connect() as connection:
            connection.execute("UPDATE jobs SET state = ? WHERE id = ?", (job_state, job.id))
        impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
        assert impact["active_job_count"] == 1
        assert impact["blocker_reasons"]
        assert (
            client.post(
                f"/api/projects/{project_id}/trash",
                json={
                    "confirm_title": impact["title"],
                    "expected_impact_sha256": impact["impact_sha256"],
                },
            ).status_code
            == 409
        )
        assert client.get("/api/project-trash").json() == []
        # Defensive against a pre-existing inconsistent state: purge also checks tasks.
        with Database(path).connect() as connection:
            connection.execute(
                "INSERT INTO project_trash VALUES (?, 'test', ?)",
                (project_id, str(uuid4())),
            )
        assert _purge(client, project_id).status_code == 409


@pytest.mark.parametrize("state", ["context_ready", "generating"])
def test_legacy_generation_blocks_trash(tmp_path: Path, state: str) -> None:
    path = tmp_path / "legacy.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        workspace = _create(client)
        project_id = workspace["project"]["id"]
        with Database(path).connect() as connection:
            connection.execute(
                "INSERT INTO generation_runs(id, chapter_id, state, expected_chapter_revision, "
                "created_at, updated_at) VALUES (?, ?, ?, 0, 'test', 'test')",
                (str(uuid4()), workspace["chapters"][0]["id"], state),
            )
        impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
        assert impact["active_job_count"] == 1
        assert (
            client.post(
                f"/api/projects/{project_id}/trash",
                json={
                    "confirm_title": impact["title"],
                    "expected_impact_sha256": impact["impact_sha256"],
                },
            ).status_code
            == 409
        )


@pytest.mark.parametrize("relation", ["cascade", "set_null"])
def test_cross_project_dependency_rolls_back_permanent_delete(
    tmp_path: Path, relation: str
) -> None:
    path = tmp_path / "cross-project.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        first = _create(client, "同名小说")
        second = _create(client, "同名小说")
        first_id = first["project"]["id"]
        second_id = second["project"]["id"]
        if relation == "cascade":
            jobs = JobRepository(Database(path))
            parent, _ = jobs.create_job(
                project_id=first_id,
                kind=JobKind.CHAPTER_DRAFT,
                idempotency_key="parent",
                input_payload={},
                provider="demo",
                model="test",
            )
            jobs.create_job(
                project_id=second_id,
                kind=JobKind.CHAPTER_DRAFT,
                idempotency_key="child",
                input_payload={},
                provider="demo",
                model="test",
                parent_job_id=parent.id,
            )
            with Database(path).connect() as connection:
                connection.execute("UPDATE jobs SET state = 'failed'")
        else:
            with Database(path).connect() as connection:
                connection.execute(
                    "INSERT INTO timeline_events(id, project_id, layer, event_year, title, summary, "
                    "source_chapter_id, created_at) VALUES (?, ?, 'novel', 0, '异常交叉引用', '', ?, 'test')",
                    (str(uuid4()), second_id, first["chapters"][0]["id"]),
                )
        original_second = client.get(f"/api/projects/{second_id}").json()
        entry = _move(client, first_id)
        response = _purge(client, first_id)
        assert response.status_code == 409, response.text
        assert "其他作品" in response.text
        assert client.get("/api/project-trash").json() == [entry]
        assert client.get(f"/api/projects/{second_id}").json() == original_second
        with Database(path).connect() as connection:
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            assert connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 2


@pytest.mark.parametrize("state", ["context_ready", "generating"])
def test_explicit_legacy_interruption_is_cas_guarded_and_rejects_late_results(
    tmp_path: Path,
    state: str,
) -> None:
    path = tmp_path / "interrupt-legacy.db"
    database = Database(path)
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        workspace = _create(client)
        project_id = workspace["project"]["id"]
        chapter_id = workspace["chapters"][0]["id"]
        other = _create(client, "其他作品")
        run_id, other_run_id = str(uuid4()), str(uuid4())
        with database.connect() as connection:
            for run, chapter in (
                (run_id, chapter_id),
                (other_run_id, other["chapters"][0]["id"]),
            ):
                connection.execute(
                    "INSERT INTO generation_runs(id, chapter_id, state, expected_chapter_revision, "
                    "candidate_content, provider, model, created_at, updated_at) "
                    "VALUES (?, ?, ?, 0, '已保存的旧候选', 'openai', 'test-only-no-call', 'before', 'before')",
                    (run, chapter, state),
                )
                connection.execute(
                    "INSERT INTO run_events(id, run_id, sequence, state, created_at) "
                    "VALUES (?, ?, 1, ?, 'before')",
                    (str(uuid4()), run, state),
                )
            original_chapter = dict(
                connection.execute("SELECT * FROM chapters WHERE id = ?", (chapter_id,)).fetchone()
            )
            original_versions = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM chapter_versions WHERE chapter_id = ?", (chapter_id,)
                )
            ]
        durable, _ = JobRepository(database).create_job(
            project_id=project_id,
            kind=JobKind.CHAPTER_DRAFT,
            idempotency_key="not-auto-cancelled",
            input_payload={},
            provider="demo",
            model="test",
        )
        impact = client.get(f"/api/projects/{project_id}/trash-impact").json()
        assert impact["legacy_active_job_count"] == 1
        assert impact["active_job_count"] == 2
        body = {"confirm_title": impact["title"], "expected_impact_sha256": impact["impact_sha256"]}
        url = f"/api/projects/{project_id}/trash-interrupt-legacy"
        for invalid in (
            {**body, "confirm_title": "错误书名"},
            {**body, "expected_impact_sha256": "0" * 64},
        ):
            assert client.post(url, json=invalid).status_code == 409
        interrupted = client.post(url, json=body)
        assert interrupted.status_code == 200, interrupted.text
        assert interrupted.json()["legacy_active_job_count"] == 0
        assert interrupted.json()["active_job_count"] == 1
        assert interrupted.json()["in_trash"] is False
        assert client.post(url, json=body).status_code == 409
        # A worker already holding the prior state cannot persist its late output.
        late = ProjectRepository(database).transition_generation(
            run_id,
            GenerationState(state),
            GenerationState.DRAFTED,
            candidate_content="迟到模型正文",
        )
        assert late.state == GenerationState.INTERRUPTED
        assert late.candidate_content == "已保存的旧候选"
        with database.connect() as connection:
            assert (
                dict(
                    connection.execute(
                        "SELECT * FROM chapters WHERE id = ?", (chapter_id,)
                    ).fetchone()
                )
                == original_chapter
            )
            assert [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM chapter_versions WHERE chapter_id = ?", (chapter_id,)
                )
            ] == original_versions
            assert (
                connection.execute(
                    "SELECT state FROM generation_runs WHERE id = ?", (other_run_id,)
                ).fetchone()[0]
                == state
            )
            assert (
                connection.execute("SELECT state FROM jobs WHERE id = ?", (durable.id,)).fetchone()[
                    0
                ]
                == "queued"
            )
            assert [
                tuple(row)
                for row in connection.execute(
                    "SELECT sequence, state FROM run_events WHERE run_id = ? ORDER BY sequence",
                    (run_id,),
                )
            ] == [(1, state), (2, "interrupted")]
            connection.execute("UPDATE jobs SET state = 'cancelled' WHERE id = ?", (durable.id,))
        assert _move(client, project_id)["project"]["id"] == project_id


def test_trash_restore_preserves_ids_contents_versions_and_purge_is_explicit(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lifecycle.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        workspace = _create(client)
        project_id = workspace["project"]["id"]
        original = client.get(f"/api/projects/{project_id}").json()
        entry = _move(client, project_id)
        assert entry["project"] == original["project"]
        assert entry["chapter_count"] == 1
        assert entry["chapter_version_count"] == 1
        assert client.get("/api/projects").json() == []
        assert client.get("/api/project-trash").json() == [entry]
        restored = client.post(
            f"/api/project-trash/{project_id}/restore",
            json={
                "expected_trash_token": entry["trash_token"],
            },
        )
        assert restored.status_code == 200, restored.text
        assert client.get(f"/api/projects/{project_id}").json() == original
        _move(client, project_id)
        deleted = _purge(client, project_id)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json() == {"project_id": project_id, "deleted": True}
        assert client.get("/api/project-trash").json() == []
        assert client.get(f"/api/projects/{project_id}/trash-impact").status_code == 404
    with Database(path).connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM chapter_versions").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled", "interrupted"])
def test_terminal_job_history_is_retained_without_resuming_on_restore(
    tmp_path: Path, state: str
) -> None:
    path = tmp_path / "terminal.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        project_id = _create(client)["project"]["id"]
        job, _ = JobRepository(Database(path)).create_job(
            project_id=project_id,
            kind=JobKind.CHAPTER_DRAFT,
            idempotency_key="history",
            input_payload={},
            provider="demo",
            model="test",
        )
        with Database(path).connect() as connection:
            connection.execute("UPDATE jobs SET state = ? WHERE id = ?", (state, job.id))
            before = dict(
                connection.execute("SELECT * FROM jobs WHERE id = ?", (job.id,)).fetchone()
            )
        entry = _move(client, project_id)
        assert (
            client.post(
                f"/api/project-trash/{project_id}/restore",
                json={
                    "expected_trash_token": entry["trash_token"],
                },
            ).status_code
            == 200
        )
        with Database(path).connect() as connection:
            assert (
                dict(connection.execute("SELECT * FROM jobs WHERE id = ?", (job.id,)).fetchone())
                == before
            )


def test_deleted_chapter_history_is_included_and_archive_import_does_not_inherit_trash(
    tmp_path: Path,
) -> None:
    path = tmp_path / "archive-copy.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        workspace = _create(client)
        project_id = workspace["project"]["id"]
        second = client.post(
            f"/api/projects/{project_id}/chapters", json={"expected_last_chapter_number": 1}
        )
        assert second.status_code == 201
        assert (
            client.request(
                "DELETE",
                f"/api/directory-nodes/chapter/{second.json()['id']}",
                json={
                    "expected_revision": 0,
                    "confirm_impact": True,
                },
            ).status_code
            == 200
        )
        archive = client.get(f"/api/projects/{project_id}/export")
        assert archive.status_code == 200
        entry = _move(client, project_id)
        assert entry["chapter_count"] == 2
        assert entry["chapter_version_count"] == 2
        imported = client.post(
            "/api/project-imports",
            content=archive.content,
            headers={"Content-Type": "application/json"},
        )
        assert imported.status_code == 201, imported.text
        new_id = imported.json()["project"]["id"]
        assert new_id != project_id
        assert client.get(f"/api/projects/{new_id}").status_code == 200
        assert client.get("/api/project-trash").json() == [entry]


@pytest.mark.parametrize("fixture", ["canon", "candidate_preference"])
def test_rich_canon_candidate_comic_and_recovery_graph_can_be_restored_and_purged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture: str,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    path = tmp_path / "rich-graph.db"
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        if fixture == "canon":
            _archive, ids = _m34_decided_archive(client)
        else:
            _archive, ids = _m34_preference_archive(client, edit_in_candidate=True)
        project_id = ids["project"]
        other = _create(client, "不要删除的另一部作品")
        chapter_id = client.get(f"/api/projects/{project_id}").json()["chapters"][0]["id"]
        comic = client.post(
            f"/api/projects/{project_id}/comic-projects",
            json={
                "title": "回收漫剧测试",
                "source_chapter_ids": [chapter_id],
                "episode_target_count": 2,
                "episode_duration_seconds": 90,
                "aspect_ratio": "9:16",
                "art_style": "国漫",
                "adaptation_mode": "balanced",
            },
        )
        assert comic.status_code == 201, comic.text
        recovery = client.post(
            f"/api/projects/{project_id}/recovery-points", json={"label": "回收前"}
        )
        assert recovery.status_code == 201, recovery.text
        with Database(path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM chapter_approvals").fetchone()[0] > 0
            if fixture == "canon":
                assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] > 0
            else:
                assert (
                    connection.execute("SELECT COUNT(*) FROM chapter_draft_candidates").fetchone()[
                        0
                    ]
                    > 0
                )
                assert (
                    connection.execute("SELECT COUNT(*) FROM author_preferences").fetchone()[0] > 0
                )
        entry = _move(client, project_id)
        assert entry["comic_project_count"] == 1
        assert entry["recovery_point_count"] == 1
        restored = client.post(
            f"/api/project-trash/{project_id}/restore",
            json={
                "expected_trash_token": entry["trash_token"],
            },
        )
        assert restored.status_code == 200, restored.text
        assert (
            client.get(f"/api/projects/{project_id}/recovery-points").json()[0]["id"]
            == recovery.json()["id"]
        )
        _move(client, project_id)
        response = _purge(client, project_id)
        assert response.status_code == 200, response.text
        assert client.get(f"/api/projects/{other['project']['id']}").status_code == 200
    with Database(path).connect() as connection:
        for table in (
            "chapter_approvals",
            "canon_reconciliations",
            "canon_delta_candidates",
            "canon_records",
            "chapter_productions",
            "chapter_draft_candidates",
            "chapter_outline_candidates",
            "author_preferences",
            "author_preference_sources",
            "comic_projects",
            "project_recovery_points",
        ):
            assert connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_purging_adaptation_keeps_global_books_assets_recipes_and_other_project_links(
    tmp_path: Path,
) -> None:
    path = tmp_path / "shared-assets.db"
    database = Database(path)
    app = create_app(path, AiGatewayManager(PatternGateway()), defer_job_runtime=True)
    with TestClient(app) as client:
        project_id = _create_confirmed_project(client, "拆书来源作品")
        other_id = _create_confirmed_project(client, "继续使用资料的作品")
        profile = _activate_profile(client, database, project_id)
        _adopt_pattern(app, client, project_id, profile)
        with database.connect() as connection:
            asset = connection.execute("SELECT * FROM craft_pattern_assets").fetchone()
            recipe = connection.execute("SELECT * FROM writing_pattern_recipes").fetchone()
            reference = connection.execute("SELECT * FROM reference_works").fetchone()
            job = connection.execute(
                "SELECT id FROM jobs WHERE project_id = ?", (project_id,)
            ).fetchone()
            assert (
                asset is not None
                and recipe is not None
                and reference is not None
                and job is not None
            )
            connection.execute(
                "UPDATE craft_pattern_assets SET source_job_id = ? WHERE id = ?",
                (job[0], asset["id"]),
            )
            connection.execute(
                "INSERT INTO project_craft_pattern_assets(id, project_id, asset_version_id, "
                "created_at, updated_at) VALUES (?, ?, ?, 'test', 'test')",
                (str(uuid4()), other_id, asset["id"]),
            )
            connection.execute(
                "INSERT INTO project_reference_works(project_id, reference_work_id, created_at) VALUES (?, ?, 'test')",
                (other_id, reference["id"]),
            )
            source_id = str(uuid4())
            connection.execute(
                "INSERT INTO source_documents(id, title, source_filename, source_format, "
                "source_sha256, content_sha256, source_encoding, encoding_confidence, import_state, "
                "content, created_at, updated_at) "
                "VALUES (?, '共享地方志', 'local.txt', 'txt', ?, ?, 'utf-8', 1, 'ready', ?, 'test', 'test')",
                (
                    source_id,
                    sha256(b"source").hexdigest(),
                    sha256(b"source").hexdigest(),
                    "地方志原始正文",
                ),
            )
            for owner_id in (project_id, other_id):
                connection.execute(
                    "INSERT INTO source_cards(id, project_id, source_kind, title, source_reference, "
                    "applicable_year_start, applicable_year_end, confidence, source_document_id, "
                    "created_at, updated_at) "
                    "VALUES (?, ?, 'historical_record', '资料卡', '本地地方志', 1998, 1998, 'high', ?, 'test', 'test')",
                    (str(uuid4()), owner_id, source_id),
                )
            shared_tables = (
                "reference_works",
                "reference_segments",
                "writing_pattern_recipe_versions",
                "writing_pattern_recipe_sources",
                "source_documents",
            )
            before = {
                table: [
                    dict(row)
                    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                ]
                for table in shared_tables
            }
        _move(client, project_id)
        response = _purge(client, project_id)
        assert response.status_code == 200, response.text
        assert client.get(f"/api/projects/{other_id}").status_code == 200
        with database.connect() as connection:
            after = {
                table: [
                    dict(row)
                    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                ]
                for table in shared_tables
            }
            assert after == before
            retained_asset = dict(
                connection.execute("SELECT * FROM craft_pattern_assets").fetchone()
            )
            assert retained_asset == {**dict(asset), "source_job_id": None}
            retained_recipe = dict(
                connection.execute("SELECT * FROM writing_pattern_recipes").fetchone()
            )
            assert retained_recipe == {**dict(recipe), "created_from_project_id": None}
            assert (
                connection.execute(
                    "SELECT project_id FROM project_craft_pattern_assets"
                ).fetchone()[0]
                == other_id
            )
            assert (
                connection.execute("SELECT project_id FROM source_cards").fetchone()[0] == other_id
            )
            assert (
                connection.execute("SELECT COUNT(*) FROM writing_pattern_adoptions").fetchone()[0]
                == 0
            )
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM writing_pattern_adaptation_candidates"
                ).fetchone()[0]
                == 0
            )
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
