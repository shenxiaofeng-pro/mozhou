from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_chapter_production import _system

from app.chapter_production.models import GenerateOutlineRequest, SubmitOutlineJobRequest
from app.chapter_production.repository import text_sha256
from app.main import create_app
from app.models import UpdateChapterRequest


@pytest.mark.parametrize("state", ["queued", "running", "pause_requested", "failed", "interrupted", "cancelled"])
def test_recovery_is_scoped_to_production_input_and_read_only(tmp_path, state):  # type: ignore[no-untyped-def]
    database, projects, productions, service, _, _, project_id, chapter_id = _system(tmp_path / "recovery.sqlite3")
    chapter = projects.get_workspace(project_id).chapters[0]
    old = productions.create_production(
        project_id=project_id, chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    preview = service.preview_outline(old.id, GenerateOutlineRequest())
    old_job = service.submit_outline(old.id, SubmitOutlineJobRequest(
        context_packet_id=preview.context_packet_id, context_packet_sha256=preview.context_packet_sha256,
    ))
    with database.connect() as connection:
        connection.execute("UPDATE jobs SET state = ? WHERE id = ?", (state, old_job.id))
    chapter = projects.update_chapter(chapter_id, UpdateChapterRequest(
        content="作者更新正文", expected_revision=chapter.revision,
    ))
    new = productions.create_production(
        project_id=project_id, chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    before = productions.get_snapshot(new.id)
    application = create_app(database_path=tmp_path / "recovery.sqlite3", defer_job_runtime=True)
    with TestClient(application) as client:
        assert client.get(f"/api/chapter-productions/{old.id}/recoverable-job").json()["id"] == old_job.id
        assert client.get(f"/api/chapter-productions/{new.id}/recoverable-job").json() is None
        missing = client.get(f"/api/chapter-productions/{uuid4()}/recoverable-job")
        assert missing.status_code == 404
        preview = service.preview_outline(new.id, GenerateOutlineRequest())
        current_job = service.submit_outline(new.id, SubmitOutlineJobRequest(
            context_packet_id=preview.context_packet_id, context_packet_sha256=preview.context_packet_sha256,
        ))
        response = client.get(f"/api/chapter-productions/{new.id}/recoverable-job")
        assert response.status_code == 200
        assert response.json()["id"] == current_job.id
        assert "input_json" not in response.json()
        assert "context" not in response.json()
        assert productions.get_snapshot(new.id) == before
        assert service.jobs.get_job(old_job.id).state.value == state


@pytest.mark.parametrize("tamper", ["production", "chapter", "workflow", "completed"])
def test_recovery_rejects_mismatched_or_completed_jobs(tmp_path, tamper):  # type: ignore[no-untyped-def]
    database, projects, productions, service, _, _, project_id, chapter_id = _system(tmp_path / "guard.sqlite3")
    chapter = projects.get_workspace(project_id).chapters[0]
    production = productions.create_production(
        project_id=project_id, chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    preview = service.preview_outline(production.id, GenerateOutlineRequest())
    job = service.submit_outline(production.id, SubmitOutlineJobRequest(
        context_packet_id=preview.context_packet_id, context_packet_sha256=preview.context_packet_sha256,
    ))
    with database.connect() as connection:
        if tamper == "completed":
            connection.execute("UPDATE jobs SET state = 'succeeded' WHERE id = ?", (job.id,))
        else:
            field = {"production": "production_id", "chapter": "chapter_id", "workflow": "workflow"}[tamper]
            connection.execute("UPDATE jobs SET input_json = json_set(input_json, ?, ?) WHERE id = ?", (
                f"$.{field}", str(uuid4()), job.id,
            ))
    assert service.get_recoverable_job(production.id) is None
