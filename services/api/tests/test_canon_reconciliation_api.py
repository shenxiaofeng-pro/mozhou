from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.canon_reconciliation.models import AuthorPreferenceCandidateDraft
from app.canon_reconciliation.repository import (
    CanonReconciliationConflictError,
    CanonReconciliationRepository,
)
from app.chapter_production.models import (
    AdoptCandidateRequest,
    AdoptionMode,
    CandidateVersionOperation,
    ChapterOutline,
    EditableTextSelection,
    MergeCandidatesRequest,
    MergeSource,
    ModelTrace,
)
from app.context import CreativeContextPurpose
from app.database import Database
from app.main import create_app


def _sha(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _trace(purpose: CreativeContextPurpose) -> ModelTrace:
    return ModelTrace(
        purpose=purpose,
        context_packet_id=f"preference-{purpose.value}",
        context_packet_sha256="a" * 64,
        context_dependency_fingerprint_sha256="b" * 64,
        context_compiler_version="test-v1",
        provider="test",
        model="fixture",
        prompt_version="test-v1",
    )


def _reviewing_chapter(
    client: TestClient, *, characters: tuple[dict[str, str], ...] = (),
) -> tuple[str, dict[str, object]]:
    workspace = client.post(
        "/api/projects",
        json={
            "title": "定稿回流黄金项目",
            "genre": "eastern_fantasy",
            "rebirth_year": 728,
            "rebirth_location": "九州·云泽",
        },
    ).json()
    project_id = str(workspace["project"]["id"])
    for character in characters:
        entity = client.post(f"/api/projects/{project_id}/story-entities", json={
            "kind": "character", **character,
        })
        assert entity.status_code == 201, entity.text
    chapter = workspace["chapters"][0]
    body = (
        "沈砚重生回到728年。沈砚抵达云泽。"
        "沈砚获得灵石。沈砚突破炼气境。"
        "沈砚与林瑶结盟。沈砚发现宗门藏着一个秘密。三天后，魔军攻陷山门。"
    )
    chapter = client.patch(
        f"/api/chapters/{chapter['id']}",
        json={"content": body, "expected_revision": chapter["revision"]},
    ).json()
    chapter = client.patch(
        f"/api/chapters/{chapter['id']}/brief",
        json={
            "opening_hook": "重生后第一眼看见旧敌",
            "state_change": "沈砚突破炼气境",
            "ending_cliffhanger": "宗门秘密浮出水面",
            "expected_revision": chapter["revision"],
        },
    ).json()
    for target in ("drafted", "reviewing"):
        response = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={"target_status": target, "expected_revision": chapter["revision"]},
        )
        assert response.status_code == 200
        chapter = response.json()
    return project_id, chapter


def test_approval_commits_version_job_and_reconciliation_atomically(tmp_path: Path) -> None:
    database_path = tmp_path / "approval.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client)
        response = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(str(chapter["content"])),
            },
        )

        assert response.status_code == 200
        approved = response.json()
        assert approved["status"] == "approved"
        assert approved["revision"] == int(chapter["revision"]) + 1

        latest = client.get(
            f"/api/projects/{project_id}/chapters/{chapter['id']}/canon-reconciliation/latest"
        )
        assert latest.status_code == 200
        assert latest.json()["reconciliation"]["state"] == "pending"

        with Database(database_path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM chapter_approvals").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM canon_reconciliations").fetchone()[0] == 1
            assert connection.execute(
                "SELECT COUNT(*) FROM chapter_versions WHERE source = 'approval'"
            ).fetchone()[0] == 1
            job = connection.execute(
                "SELECT provider, estimated_calls, workflow FROM jobs WHERE id = ?",
                (latest.json()["reconciliation"]["job_id"],),
            ).fetchone()
            assert tuple(job) == ("local", 0, "canon_reconciliation_v1")


def test_wrong_approval_hash_rolls_back_every_side_effect(tmp_path: Path) -> None:
    database_path = tmp_path / "stale.db"
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        _project_id, chapter = _reviewing_chapter(client)
        response = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": "0" * 64,
            },
        )
        current = client.get(f"/api/chapters/{chapter['id']}").json()

    assert response.status_code == 409
    assert current["status"] == "reviewing"
    assert current["revision"] == chapter["revision"]
    with Database(database_path).connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM chapter_approvals").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM canon_reconciliations").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE workflow = 'canon_reconciliation_v1'"
        ).fetchone()[0] == 0


def test_canon_uses_project_actors_and_never_materializes_unknown_subjects(tmp_path: Path) -> None:
    database_path = tmp_path / "multiple-actors.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client, characters=(
            {"name": "沈砚"}, {"name": "林雪"}, {"name": "阿尔忒弥斯"},
        ))
        unknown = "程砚秋的胃病加重了，医生要求她立刻住院。"
        body = (
            "沈砚获得十枚灵石。林雪获得一百金币。沈砚与林雪结盟。"
            "沈砚离开青云城。林雪抵达白塔。阿尔忒弥斯进入银城。有人受伤。"
            f"{unknown}"
        )
        chapter = client.patch(f"/api/chapters/{chapter['id']}", json={
            "content": body, "expected_revision": chapter["revision"],
        }).json()
        approved = client.post(f"/api/chapters/{chapter['id']}/transition", json={
            "target_status": "approved", "expected_revision": chapter["revision"],
            "expected_content_sha256": _sha(body),
        })
        assert approved.status_code == 200, approved.text
        assert app.state.job_runtime.run_once()
        snapshot = client.get(
            f"/api/projects/{project_id}/chapters/{chapter['id']}/canon-reconciliation/latest"
        ).json()
        assert snapshot["reconciliation"]["state"] == "ready"
        candidates = snapshot["canon_candidates"]
        assert len([item for item in candidates if item["kind"] == "resource_state"]) == 2
        assert len([item for item in candidates if item["kind"] == "location_state"]) == 3
        assert all("有人受伤" not in item["evidence"]["excerpt"] for item in candidates)
        assert not any(item["kind"] == "character_state" for item in candidates)
        assert [item["summary"] for item in candidates if item["kind"] == "timeline_event"] == [unknown]
        with Database(database_path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] == 0
        decided = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": snapshot["reconciliation"]["id"],
                "expected_reconciliation_revision": snapshot["reconciliation"]["revision"],
                "idempotency_key": "author-confirms-real-actors-only",
                "canon_decisions": [{
                    "candidate_id": item["id"], "expected_revision": item["revision"],
                    "action": "accept",
                } for item in candidates],
                "preference_decisions": [],
            },
        )
        assert decided.status_code == 200, decided.text
        with Database(database_path).connect() as connection:
            names = {row[0] for row in connection.execute(
                "SELECT name FROM story_entities WHERE kind = 'character'"
            )}
            assert names == {"阿尔忒弥斯", "沈砚", "林雪"}


def test_reopened_chapter_stales_ready_reconciliation_before_any_canon_write(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "reopened-ready-reconciliation.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client)
        approved = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(str(chapter["content"])),
            },
        ).json()
        assert app.state.job_runtime.run_once()
        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}"
            "/canon-reconciliation/latest"
        )
        snapshot = client.get(latest_url).json()
        assert snapshot["reconciliation"]["state"] == "ready"
        candidate = snapshot["canon_candidates"][0]
        reopened = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "drafted",
                "expected_revision": approved["revision"],
            },
        )
        assert reopened.status_code == 200, reopened.text

        decision = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": snapshot["reconciliation"]["id"],
                "expected_reconciliation_revision": snapshot["reconciliation"][
                    "revision"
                ],
                "idempotency_key": "reopened-chapter-must-stale",
                "canon_decisions": [
                    {
                        "candidate_id": candidate["id"],
                        "expected_revision": candidate["revision"],
                        "action": "accept",
                    }
                ],
                "preference_decisions": [],
            },
        )

        assert decision.status_code == 409, decision.text
        assert decision.json()["detail"]["code"] == "stale_revision"
        stale = client.get(latest_url).json()
        assert stale["reconciliation"]["state"] == "stale"
        assert all(item["state"] == "stale" for item in stale["canon_candidates"])
        with Database(database_path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] == 0


def test_local_worker_keeps_typed_candidates_isolated_until_author_decides(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "journey.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client, characters=({"name": "沈砚"},))
        approved = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(str(chapter["content"])),
            },
        )
        assert approved.status_code == 200
        assert app.state.job_runtime.run_once()

        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}"
            "/canon-reconciliation/latest"
        )
        snapshot = client.get(latest_url).json()
        assert snapshot["reconciliation"]["state"] == "ready"
        assert snapshot["canon_candidates"]
        assert snapshot["preference_candidates"] == []
        assert snapshot["reconciliation"]["preference_skip_reason"] == (
            "no_adopted_writing_outcome"
        )

        body = str(chapter["content"])
        for candidate in snapshot["canon_candidates"]:
            evidence = candidate["evidence"]
            assert body[evidence["start_char"] : evidence["end_char"]] == evidence["excerpt"]
        with Database(database_path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] == 0

        first, *rest = snapshot["canon_candidates"]
        assert rest
        first_request = {
            "reconciliation_id": snapshot["reconciliation"]["id"],
            "expected_reconciliation_revision": snapshot["reconciliation"]["revision"],
            "idempotency_key": "author-decision-part-0001",
            "canon_decisions": [
                {
                    "candidate_id": first["id"],
                    "expected_revision": first["revision"],
                    "action": "accept",
                }
            ],
            "preference_decisions": [],
        }
        partial = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json=first_request,
        )
        assert partial.status_code == 200, partial.text
        assert len(partial.json()["accepted_canon_record_ids"]) == 1
        assert partial.json()["rolling_plan_replenishment_id"] is None

        partial_snapshot = client.get(latest_url).json()
        final_request = {
            "reconciliation_id": partial_snapshot["reconciliation"]["id"],
            "expected_reconciliation_revision": partial_snapshot["reconciliation"][
                "revision"
            ],
            "idempotency_key": "author-decision-part-0002",
            "canon_decisions": [
                {
                    "candidate_id": item["id"],
                    "expected_revision": item["revision"],
                    "action": "reject",
                    "rejection_reason": "本章不作为长期设定",
                }
                for item in partial_snapshot["canon_candidates"]
                if item["state"] == "candidate"
            ],
            "preference_decisions": [],
        }
        decided = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json=final_request,
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["accepted_canon_record_ids"] == []
        assert decided.json()["rolling_plan_replenishment_id"] is not None
        replay = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json=final_request,
        )
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True

        final = client.get(latest_url).json()
        assert final["reconciliation"]["state"] == "decided"
        assert final["rolling_plan_replenishment"]["state"] == "not_needed"
        assert final["rolling_plan_replenishment"]["blocked_reason"] == (
            "volume_plan_required"
        )
        with Database(database_path).connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM story_facts").fetchone()[0] == 0


def test_stale_decision_snapshot_does_not_discard_another_authors_pending_work(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "concurrent-canon-decisions.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client)
        approved = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(str(chapter["content"])),
            },
        )
        assert approved.status_code == 200, approved.text
        assert app.state.job_runtime.run_once()
        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}"
            "/canon-reconciliation/latest"
        )
        original = client.get(latest_url).json()
        first, second, *_rest = original["canon_candidates"]

        accepted = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{original['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": original["reconciliation"]["id"],
                "expected_reconciliation_revision": original["reconciliation"][
                    "revision"
                ],
                "idempotency_key": "concurrent-canon-first-window",
                "canon_decisions": [
                    {
                        "candidate_id": first["id"],
                        "expected_revision": first["revision"],
                        "action": "accept",
                    }
                ],
                "preference_decisions": [],
            },
        )
        assert accepted.status_code == 200, accepted.text

        stale = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{original['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": original["reconciliation"]["id"],
                "expected_reconciliation_revision": original["reconciliation"][
                    "revision"
                ],
                "idempotency_key": "concurrent-canon-stale-window",
                "canon_decisions": [
                    {
                        "candidate_id": second["id"],
                        "expected_revision": second["revision"],
                        "action": "reject",
                        "rejection_reason": "旧窗口中的决定",
                    }
                ],
                "preference_decisions": [],
            },
        )

        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "stale_revision"
        current = client.get(latest_url).json()
        assert current["reconciliation"]["state"] == "ready"
        states = {item["id"]: item["state"] for item in current["canon_candidates"]}
        assert states[first["id"]] == "accepted"
        assert states[second["id"]] == "candidate"


def test_older_ready_reconciliation_cannot_overwrite_newer_canon_record(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "out-of-order-canon-decisions.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, first_chapter = _reviewing_chapter(client, characters=({"name": "沈砚"},))
        first_approval = client.post(
            f"/api/chapters/{first_chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": first_chapter["revision"],
                "expected_content_sha256": _sha(str(first_chapter["content"])),
            },
        )
        assert first_approval.status_code == 200, first_approval.text
        assert app.state.job_runtime.run_once()
        first_url = (
            f"/api/projects/{project_id}/chapters/{first_chapter['id']}"
            "/canon-reconciliation/latest"
        )
        first_snapshot = client.get(first_url).json()
        assert first_snapshot["reconciliation"]["state"] == "ready"

        second_chapter = client.post(
            f"/api/projects/{project_id}/chapters",
            json={"expected_last_chapter_number": 1},
        ).json()
        second_body = "沈砚获得灵石。沈砚突破筑基境。"
        second_chapter = client.patch(
            f"/api/chapters/{second_chapter['id']}",
            json={
                "content": second_body,
                "expected_revision": second_chapter["revision"],
            },
        ).json()
        second_chapter = client.patch(
            f"/api/chapters/{second_chapter['id']}/brief",
            json={
                "opening_hook": "灵石内的新力量苏醒",
                "state_change": "沈砚突破筑基境",
                "ending_cliffhanger": "白塔守门人发现了他",
                "expected_revision": second_chapter["revision"],
            },
        ).json()
        for target in ("drafted", "reviewing"):
            transitioned = client.post(
                f"/api/chapters/{second_chapter['id']}/transition",
                json={
                    "target_status": target,
                    "expected_revision": second_chapter["revision"],
                },
            )
            assert transitioned.status_code == 200, transitioned.text
            second_chapter = transitioned.json()
        second_approval = client.post(
            f"/api/chapters/{second_chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": second_chapter["revision"],
                "expected_content_sha256": _sha(second_body),
            },
        )
        assert second_approval.status_code == 200, second_approval.text
        assert app.state.job_runtime.run_once()
        second_url = (
            f"/api/projects/{project_id}/chapters/{second_chapter['id']}"
            "/canon-reconciliation/latest"
        )
        second_snapshot = client.get(second_url).json()
        assert second_snapshot["reconciliation"]["state"] == "ready"

        first_progression = next(
            item
            for item in first_snapshot["canon_candidates"]
            if item["kind"] == "progression"
        )
        first_unrelated = next(
            item
            for item in first_snapshot["canon_candidates"]
            if item["kind"] == "timeline_event"
        )
        second_progression = next(
            item
            for item in second_snapshot["canon_candidates"]
            if item["kind"] == "progression"
        )
        assert first_progression["subject_key"] == second_progression["subject_key"]
        assert first_progression["conflicts"] == []
        assert second_progression["conflicts"] == []

        newer_decision = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{second_snapshot['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": second_snapshot["reconciliation"]["id"],
                "expected_reconciliation_revision": second_snapshot["reconciliation"][
                    "revision"
                ],
                "idempotency_key": "newer-canon-confirmation",
                "canon_decisions": [
                    {
                        "candidate_id": second_progression["id"],
                        "expected_revision": second_progression["revision"],
                        "action": "accept",
                    }
                ],
                "preference_decisions": [],
            },
        )
        assert newer_decision.status_code == 200, newer_decision.text

        stale_decision = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{first_snapshot['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": first_snapshot["reconciliation"]["id"],
                "expected_reconciliation_revision": first_snapshot["reconciliation"][
                    "revision"
                ],
                "idempotency_key": "older-canon-must-not-regress",
                "canon_decisions": [
                    {
                        "candidate_id": first_unrelated["id"],
                        "expected_revision": first_unrelated["revision"],
                        "action": "accept",
                    },
                    {
                        "candidate_id": first_progression["id"],
                        "expected_revision": first_progression["revision"],
                        "action": "accept",
                    },
                ],
                "preference_decisions": [],
            },
        )

        assert stale_decision.status_code == 409, stale_decision.text
        assert stale_decision.json()["detail"]["code"] == "stale_revision"
        current_first = client.get(first_url).json()
        assert current_first["reconciliation"]["state"] == "ready"
        assert all(
            item["state"] == "candidate"
            for item in current_first["canon_candidates"]
        )
        with Database(database_path).connect() as connection:
            records = connection.execute(
                "SELECT kind, subject_key, source_candidate_id FROM canon_records"
            ).fetchall()
            assert [tuple(row) for row in records] == [
                (
                    "progression",
                    second_progression["subject_key"],
                    second_progression["id"],
                )
            ]
            assert connection.execute(
                "SELECT COUNT(*) FROM timeline_events WHERE project_id = ?",
                (project_id,),
            ).fetchone()[0] == 0


def test_failed_canon_reconciliation_can_resume_after_transient_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "retry-canon-reconciliation.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        project_id, chapter = _reviewing_chapter(client)
        approved = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(str(chapter["content"])),
            },
        )
        assert approved.status_code == 200, approved.text
        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}"
            "/canon-reconciliation/latest"
        )
        pending = client.get(latest_url).json()
        job_id = pending["reconciliation"]["job_id"]
        service = app.state.canon_reconciliation_service
        original = service._canon_candidates
        attempts = 0

        def fail_once(**kwargs: object):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ValueError("temporary extraction failure")
            return original(**kwargs)

        monkeypatch.setattr(service, "_canon_candidates", fail_once)
        assert app.state.job_runtime.run_once()
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "failed"
        assert client.get(latest_url).json()["reconciliation"]["state"] == "failed"

        retried = client.post(f"/api/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["state"] == "queued"
        assert client.get(latest_url).json()["reconciliation"]["state"] == "pending"
        assert app.state.job_runtime.run_once()

        completed = client.get(latest_url).json()
        assert completed["reconciliation"]["state"] == "ready"
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "succeeded"


@pytest.mark.parametrize(
    "edit_path", [
        "manuscript", "candidate", "bound_outline_candidate", "undo",
        "ai_rewrite", "ai_rewrite_then_author", "merge",
    ],
)
def test_whole_ai_candidate_can_yield_confirmed_compact_preference(
    tmp_path: Path, edit_path: str,
) -> None:
    database_path = tmp_path / "preference.db"
    app = create_app(database_path, defer_job_runtime=True)
    with TestClient(app) as client:
        workspace = client.post(
            "/api/projects",
            json={
                "title": "作者偏好回流",
                "genre": "urban_rebirth",
                "rebirth_year": 1998,
                "rebirth_location": "福建南平",
            },
        ).json()
        project_id = workspace["project"]["id"]
        chapter = workspace["chapters"][0]
        productions = app.state.chapter_production_repository
        production = productions.create_production(
            project_id=project_id,
            chapter_id=chapter["id"],
            expected_chapter_revision=chapter["revision"],
            expected_chapter_content_sha256=_sha(chapter["content"]),
        )
        outline = productions.add_outline_candidate(
            production_id=production.id,
            outline=ChapterOutline(
                title="第一章 返城",
                reader_promise="主角改变第一次选择",
                opening_hook="老车票上的日期提前了",
                state_change="主角决定提前回城",
                emotional_payoff="赶在事故前见到父亲",
                ending_cliffhanger="厂门口出现不该在的人",
                scene_beats=["发现日期", "改变行程", "抵达厂门"],
            ),
            label="作者确认章纲",
            trace=_trace(CreativeContextPurpose.BRIEF),
        )
        productions.record_preflight(
            production_id=production.id,
            outline_candidate_id=outline.id,
            expected_outline_revision=outline.current_version.revision,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            checks={
                "reader_promise": True,
                "opening_hook": True,
                "state_change": True,
                "emotional_payoff": True,
                "ending_cliffhanger": True,
            },
            missing_fields=[],
        )
        ai_body = (
            "沈砚在车站反复回想过去的每一个细节，他慢慢地思考，"
            "又慢慢地走向出口。他解释了自己为什么必须回城，"
            "也解释了所有可能的风险和原因。"
        )
        candidate = productions.create_draft_candidate(
            production_id=production.id,
            outline_candidate_id=outline.id,
            expected_outline_revision=outline.current_version.revision,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            content=ai_body,
            label="AI 正文候选",
            trace=_trace(CreativeContextPurpose.DRAFT),
        )
        model_version = candidate.current_version
        other_version = productions.create_draft_candidate(
            production_id=production.id, outline_candidate_id=outline.id,
            expected_outline_revision=outline.current_version.revision,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            content=ai_body, label="不可混用的另一份候选",
            trace=_trace(CreativeContextPurpose.DRAFT),
        ).current_version
        baseline_body = ai_body
        final_body = "沈砚收起车票，直奔南平老厂。"
        if edit_path != "manuscript":
            candidate = productions.replace_candidate_selection(
                production_id=production.id,
                candidate_id=candidate.id,
                expected_candidate_revision=candidate.current_version.revision,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                selection=EditableTextSelection(
                    start_char=0, end_char=len(ai_body),
                    selected_text_sha256=_sha(ai_body),
                ),
                replacement=final_body,
                operation=CandidateVersionOperation.AUTHOR_EDIT,
                instruction="作者压缩解释",
            )
        if edit_path == "undo":
            candidate = productions.undo_candidate(
                production_id=production.id, candidate_id=candidate.id,
                expected_candidate_revision=candidate.current_version.revision,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                target_version_id=model_version.id,
            )
            final_body = ai_body
        if edit_path.startswith("ai_rewrite"):
            baseline_body = "这是模型重新补写的背景。" * 10
            candidate = productions.replace_candidate_selection(
                production_id=production.id, candidate_id=candidate.id,
                expected_candidate_revision=candidate.current_version.revision,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                selection=EditableTextSelection(
                    start_char=0, end_char=len(final_body),
                    selected_text_sha256=_sha(final_body),
                ),
                replacement=baseline_body, operation=CandidateVersionOperation.LOCAL_REWRITE,
                instruction="模型补足背景", trace=_trace(CreativeContextPurpose.DRAFT),
            )
            model_version = candidate.current_version
            if edit_path == "ai_rewrite_then_author":
                candidate = productions.replace_candidate_selection(
                    production_id=production.id, candidate_id=candidate.id,
                    expected_candidate_revision=candidate.current_version.revision,
                    expected_candidate_content_sha256=candidate.current_version.content_sha256,
                    selection=EditableTextSelection(
                        start_char=0, end_char=len(baseline_body),
                        selected_text_sha256=_sha(baseline_body),
                    ),
                    replacement=final_body, operation=CandidateVersionOperation.AUTHOR_EDIT,
                    instruction="作者再次压缩",
                )
            else:
                final_body = baseline_body
        if edit_path == "merge":
            candidate = productions.merge_candidates(
                production_id=production.id,
                request=MergeCandidatesRequest(sources=[
                    MergeSource(
                        candidate_id=version.candidate_id,
                        candidate_version_id=version.id,
                        candidate_revision=version.revision,
                        candidate_content_sha256=version.content_sha256,
                        start_char=0, end_char=len(version.content),
                        selected_text_sha256=_sha(version.content),
                    ) for version in (candidate.current_version, other_version)
                ]),
            )
            final_body = candidate.current_version.content
        outcome = productions.adopt_candidate(
            production_id=production.id,
            candidate_id=candidate.id,
            request=AdoptCandidateRequest(
                expected_candidate_revision=candidate.current_version.revision,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                expected_chapter_revision=chapter["revision"],
                expected_chapter_content_sha256=_sha(chapter["content"]),
                mode=AdoptionMode.WHOLE,
                adopt_bound_outline=edit_path == "bound_outline_candidate",
                idempotency_key="adopt-whole-for-preference",
            ),
        )
        chapter = client.get(f"/api/chapters/{chapter['id']}").json()
        if edit_path == "manuscript":
            chapter = client.patch(
                f"/api/chapters/{chapter['id']}",
                json={
                    "content": final_body,
                    "expected_revision": outcome.final_chapter_revision,
                },
            ).json()
        if edit_path == "bound_outline_candidate":
            # M38 → M39: no manually prefilled or patched official brief can hide the gap.
            assert chapter["opening_hook"] == outline.current_version.content.opening_hook
            assert chapter["state_change"] == outline.current_version.content.state_change
            assert chapter["ending_cliffhanger"] == outline.current_version.content.ending_cliffhanger
            assert chapter["revision"] == outcome.final_chapter_revision
        else:
            chapter = client.patch(
                f"/api/chapters/{chapter['id']}/brief",
                json={
                    "opening_hook": "收起车票直奔老厂",
                    "state_change": "沈砚决定不再解释",
                    "ending_cliffhanger": "老厂提前关门",
                    "expected_revision": chapter["revision"],
                },
            ).json()
        chapter = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={"target_status": "reviewing", "expected_revision": chapter["revision"]},
        ).json()
        approved = client.post(
            f"/api/chapters/{chapter['id']}/transition",
            json={
                "target_status": "approved",
                "expected_revision": chapter["revision"],
                "expected_content_sha256": _sha(final_body),
                "source_writing_outcome_id": outcome.id,
            },
        )
        assert approved.status_code == 200, approved.text
        assert app.state.job_runtime.run_once()

        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}"
            "/canon-reconciliation/latest"
        )
        snapshot = client.get(latest_url).json()
        if edit_path in {"merge", "undo", "ai_rewrite"}:
            assert snapshot["canon_candidates"] == []
            assert snapshot["reconciliation"]["state"] == "decided"
        else:
            assert snapshot["reconciliation"]["state"] == "ready"
        if edit_path == "merge":
            assert snapshot["preference_candidates"] == []
            assert snapshot["reconciliation"]["preference_skip_reason"]
            return
        if edit_path in {"undo", "ai_rewrite"}:
            assert snapshot["preference_candidates"] == []
            assert snapshot["reconciliation"]["preference_skip_reason"] == "author_kept_ai_candidate"
            assert client.get(f"/api/projects/{project_id}/author-preferences").json() == []
            return
        assert snapshot["preference_candidates"]
        preference = snapshot["preference_candidates"][0]
        assert preference["dimension"] == "pacing"
        assert preference["source_candidate_version_id"] == model_version.id
        assert preference["candidate_content_sha256"] == model_version.content_sha256
        assert preference["comparison_metrics"]["candidate_characters"] == len(baseline_body)
        assert client.get(f"/api/projects/{project_id}/author-preferences").json() == []
        assert ai_body not in preference["compact_rule"]
        if edit_path == "candidate":
            draft = AuthorPreferenceCandidateDraft.model_validate({
                key: preference[key] for key in AuthorPreferenceCandidateDraft.model_fields
            })
            with Database(database_path).connect() as connection:
                approval = connection.execute(
                    "SELECT * FROM chapter_approvals WHERE source_writing_outcome_id = ?",
                    (outcome.id,),
                ).fetchone()
                assert approval is not None
                for forged_version in (candidate.current_version, other_version):
                    forged = draft.model_copy(update={
                        "source_candidate_version_id": forged_version.id,
                        "candidate_content_sha256": forged_version.content_sha256,
                    })
                    with pytest.raises(
                        CanonReconciliationConflictError,
                        match="preference_model_baseline_not_eligible",
                    ):
                        CanonReconciliationRepository._validate_preference_source(
                            connection, approval, forged,
                        )

        if edit_path == "candidate":
            route = f"/api/projects/{project_id}/canon-reconciliations/{snapshot['reconciliation']['id']}/decisions"
            assert client.post(route, json=_batch(snapshot, "skip-prefs", skip_remaining=True)).is_success
            snapshot = client.get(latest_url).json()
            assert all(c["state"] == "skipped" for c in snapshot["preference_candidates"])
            assert client.get(f"/api/projects/{project_id}/author-preferences").json() == []
            preference = snapshot["preference_candidates"][0]
        response = client.post(
            f"/api/projects/{project_id}/canon-reconciliations/"
            f"{snapshot['reconciliation']['id']}/decisions",
            json={
                "reconciliation_id": snapshot["reconciliation"]["id"],
                "expected_reconciliation_revision": snapshot["reconciliation"]["revision"],
                "idempotency_key": "confirm-one-author-preference",
                "canon_decisions": [
                    {
                        "candidate_id": item["id"],
                        "expected_revision": item["revision"],
                        "action": "reject",
                        "rejection_reason": "不需要长期记忆",
                    }
                    for item in snapshot["canon_candidates"]
                ],
                "preference_decisions": [
                    {
                        "candidate_id": preference["id"],
                        "expected_revision": preference["revision"],
                        "action": "accept",
                    },
                    *[
                        {
                            "candidate_id": item["id"],
                            "expected_revision": item["revision"],
                            "action": "reject",
                            "rejection_reason": "暂不作为长期偏好",
                        }
                        for item in snapshot["preference_candidates"][1:]
                    ],
                ],
            },
        )
        assert response.status_code == 200, response.text
        preferences = client.get(f"/api/projects/{project_id}/author-preferences").json()
        assert len(preferences) == 1
        assert preferences[0]["compact_rule"] == preference["compact_rule"]
        assert ai_body not in preferences[0]["compact_rule"]

        deleted = client.request(
            "DELETE",
            f"/api/projects/{project_id}/author-preferences/{preferences[0]['id']}",
            json={"expected_revision": preferences[0]["revision"]},
        )
        assert deleted.status_code == 200
        assert deleted.json()["state"] == "deleted"
        assert client.get(f"/api/projects/{project_id}/author-preferences").json() == []


def _ready_feedback(
    client: TestClient, *, characters: tuple[dict[str, str], ...] = (),
) -> tuple[str, str, str, dict]:
    project_id, chapter = _reviewing_chapter(client, characters=characters)
    with client.app.state.repository.database.connect() as connection:
        # These fixtures represent an existing manuscript past onboarding.
        connection.execute("UPDATE topic_decisions SET onboarding_required=0 WHERE project_id = ?", (project_id,))
    approved = client.post(f"/api/chapters/{chapter['id']}/transition", json={
        "target_status": "approved", "expected_revision": chapter["revision"],
        "expected_content_sha256": _sha(str(chapter["content"])),
    })
    assert approved.status_code == 200
    assert client.app.state.job_runtime.run_once()
    latest = f"/api/projects/{project_id}/chapters/{chapter['id']}/canon-reconciliation/latest"
    snapshot = client.get(latest).json()
    assert snapshot["reconciliation"]["state"] == "ready"
    route = f"/api/projects/{project_id}/canon-reconciliations/{snapshot['reconciliation']['id']}"
    return project_id, latest, f"{route}/decisions", snapshot


def _batch(snapshot: dict, key: str, **fields: object) -> dict:
    return {
        "reconciliation_id": snapshot["reconciliation"]["id"],
        "expected_reconciliation_revision": snapshot["reconciliation"]["revision"],
        "idempotency_key": key,
        **fields,
    }


def _choice(item: dict, action: str, **fields: object) -> dict:
    return {"candidate_id": item["id"], "expected_revision": item["revision"],
            "action": action, **fields}


def test_reasonless_rejection_skip_replay_and_late_acceptance(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "skip.db", defer_job_runtime=True)) as client:
        project, latest, route, initial = _ready_feedback(client)
        first, second, third, *_ = initial["canon_candidates"]
        mixed = _batch(initial, "mixed-skip", skip_remaining=True,
                       canon_decisions=[_choice(first, "accept")])
        assert client.post(route, json=mixed).status_code == 422
        reject = _batch(initial, "reject-three", canon_decisions=[
            _choice(first, "reject"), _choice(second, "reject", rejection_reason="  "),
            _choice(third, "reject", rejection_reason="重复"),
        ])
        result = client.post(route, json=reject)
        assert result.status_code == 200, result.text
        assert result.json()["rejected_candidate_ids"] == [first["id"], second["id"], third["id"]]
        ready = client.get(latest).json()
        assert [c["rejection_reason"] for c in ready["canon_candidates"][:3]] == [None, None, "重复"]
        assert client.post(route, json=_batch(initial, "stale-skip", skip_remaining=True)).status_code == 409
        skip = _batch(ready, "skip-rest", skip_remaining=True)
        assert client.post(route, json=skip).status_code == 200
        assert client.post(route, json=skip).json()["replayed"] is True
        after = client.get(latest).json()
        assert after["approval_number"] == 1
        assert after["reconciliation"]["state"] == "decided"
        assert all(item["state"] == "rejected" for item in after["canon_candidates"][:3])
        assert all(item["state"] == "skipped" for item in after["canon_candidates"][3:])
        next_step = client.get(f"/api/projects/{project}/summary").json()["author_next_action"]
        assert next_step["kind"] == "create_next_chapter"
        assert next_step["chapter_number"] == 2
        with client.app.state.repository.database.connect() as connection:
            for table in ("canon_records", "timeline_events", "story_facts", "author_preferences"):
                assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        stale = _batch(after, "stale-candidate", canon_decisions=[
            _choice(initial["canon_candidates"][3], "accept")
        ])
        assert client.post(route, json=stale).status_code == 409
        late = _batch(after, "late-accept", canon_decisions=[
            _choice(after["canon_candidates"][3], "accept")
        ])
        response = client.post(route, json=late)
        assert len(response.json()["accepted_canon_record_ids"]) == 1
        assert client.post(route, json=late).json()["replayed"] is True
        final = client.get(latest).json()
        assert final["reconciliation"]["state"] == "decided"
        assert final["canon_candidates"][3]["state"] == "accepted"
        assert final["canon_candidates"][4]["state"] == "skipped"


def test_reopened_skip_cannot_write_outdated_facts(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "skip-reopen.db", defer_job_runtime=True)) as client:
        project, latest, route, initial = _ready_feedback(client)
        assert client.post(route, json=_batch(initial, "skip-reopen", skip_remaining=True)).is_success
        after = client.get(latest).json()
        approval = after["approval"]
        reopened = client.post(f"/api/chapters/{approval['chapter_id']}/transition", json={
            "target_status": "drafted", "expected_revision": approval["chapter_revision"],
        })
        assert reopened.status_code == 200
        late = _batch(after, "late-stale", canon_decisions=[
            _choice(after["canon_candidates"][0], "accept")
        ])
        assert client.post(route, json=late).status_code == 409
        stale = client.get(latest).json()
        assert stale["reconciliation"]["state"] == "stale"
        assert all(item["state"] == "stale" for item in stale["canon_candidates"])
        assert client.app.state.canon_reconciliation_repository.list_canon_records(project) == []


@pytest.mark.parametrize("reopen", [False, True])
def test_skip_can_still_prepare_and_adopt_following_plan(tmp_path: Path, reopen: bool) -> None:
    from uuid import uuid4

    from app.models import VolumePlanContent

    with TestClient(create_app(tmp_path / "skip-plan.db", defer_job_runtime=True)) as client:
        project, latest, route, initial = _ready_feedback(client)
        volume = VolumePlanContent(
            volume_number=1, title="筑基新局", direction="进入白塔争夺传承",
            central_conflict="白塔封锁了功法", state_goal="站稳筑基初期", resource_goal="获得令牌",
            emotional_payoff="保护家人", climax="击败守门人", verification="拿到传承",
        )
        with client.app.state.repository.database.connect() as connection:
            connection.execute(
                "INSERT INTO volume_plans (id, project_id, volume_number, content_json, locked, "
                "revision, created_at, updated_at) VALUES (?, ?, 1, ?, 0, 0, 'now', 'now')",
                (str(uuid4()), project, volume.model_dump_json()),
            )
        result = client.post(route, json=_batch(initial, "skip-plan", skip_remaining=True))
        assert result.status_code == 200, result.text
        plan = client.get(latest).json()["rolling_plan_replenishment"]
        assert plan["source_canon_record_ids"] == []
        assert len(plan["plans"]) == 5
        assert "沈砚突破炼气境" in plan["plans"][0]["opening_hook"]
        summary = client.get(f"/api/projects/{project}/summary").json()
        assert summary["author_next_action"]["kind"] == "review_rolling_plan"
        assert len(summary["chapters"]) == 1
        if reopen:
            chapter = summary["chapters"][0]
            reopened = client.post(f"/api/chapters/{chapter['id']}/transition", json={
                "target_status": "drafted", "expected_revision": chapter["revision"],
            })
            assert reopened.is_success
            updated = client.get(f"/api/projects/{project}/summary").json()
            assert updated["author_next_action"]["kind"] == "continue_chapter_draft"
        response = client.post(
            f"/api/projects/{project}/rolling-plan-replenishments/{plan['id']}/adopt",
            json={"expected_revision": plan["revision"], "expected_plans_sha256": plan["plans_sha256"],
                  "idempotency_key": "adopt-after-skip"},
        )
        if reopen:
            assert response.status_code == 409
            assert client.get(latest).json()["rolling_plan_replenishment"]["state"] == "stale"
            assert len(client.get(f"/api/projects/{project}/summary").json()["chapters"]) == 1
            return
        assert response.status_code == 200, response.text
        next_step = client.get(f"/api/projects/{project}/summary").json()["author_next_action"]
        assert next_step["chapter_number"] == 2
        assert next_step["kind"] == "generate_chapter_candidate"
        assert client.app.state.canon_reconciliation_repository.list_canon_records(project) == []


def test_conflict_requires_individual_review_in_batch(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "batch.db", defer_job_runtime=True)) as client:
        project, latest, route, initial = _ready_feedback(client)
        first, second, *_ = initial["canon_candidates"]
        with client.app.state.repository.database.connect() as connection:
            connection.execute(
                "UPDATE canon_delta_candidates SET conflicts_json=? WHERE id=?",
                ('[{"kind":"inconsistent","summary":"人物状态与前文不一致"}]', second["id"]),
            )
        batch = _batch(initial, "unsafe-batch", canon_decisions=[
            _choice(first, "accept"), _choice(second, "accept"),
        ])
        result = client.post(route, json=batch)
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "conflict_requires_individual_review"
        assert client.app.state.canon_reconciliation_repository.list_canon_records(project) == []
        assert client.get(latest).json()["reconciliation"] == initial["reconciliation"]


def test_v33_decisions_survive_migration_and_archive_restore(tmp_path: Path, monkeypatch) -> None:
    import app.database as db
    from app.migrations import v31

    path = tmp_path / "v33.db"
    with monkeypatch.context() as legacy:
        legacy.setattr(db, "CURRENT_SCHEMA_VERSION", 33)
        legacy.setattr("app.archive.CURRENT_SCHEMA_VERSION", 33)
        legacy.setattr(db, "MIGRATIONS", db.MIGRATIONS[:33])
        old_sql = v31.CANON_RECONCILIATION_SCHEMA_SQL.replace(", 'skipped'", "").replace(
            "rejection_reason IS NULL OR state = 'rejected'",
            "(state = 'rejected') = (rejection_reason IS NOT NULL)",
        )
        legacy.setattr(v31, "CANON_RECONCILIATION_SCHEMA_SQL", old_sql)
        with TestClient(create_app(path, defer_job_runtime=True)) as client:
            project, latest, route, initial = _ready_feedback(client)
            first, second, *_ = initial["canon_candidates"]
            original = _batch(initial, "legacy-decisions", canon_decisions=[
                _choice(first, "accept"), _choice(second, "reject", rejection_reason="旧版原因"),
            ])
            assert client.post(route, json=original).status_code == 200
            archive = client.get(f"/api/projects/{project}/export").json()
            previous = client.get(latest).json()
    with TestClient(create_app(path, defer_job_runtime=True)) as client:
        assert client.get(latest).json() == previous
        assert client.post(route, json=original).json()["replayed"] is True
        with Database(path).connect() as connection:
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            for table in ("canon_delta_candidates", "author_preference_candidates"):
                assert connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' "
                    "AND tbl_name=? AND name LIKE 'project_trash_%'", (table,),
                ).fetchone()[0] == 3
        restored = client.post("/api/project-imports", json=archive)
        assert restored.status_code == 201, restored.text
        imported = restored.json()
        imported_route = (f"/api/projects/{imported['project']['id']}/chapters/"
                          f"{imported['chapters'][0]['id']}/canon-reconciliation/latest")
        rows = client.get(imported_route).json()["canon_candidates"]
        assert rows[0]["state"] == "accepted"
        assert rows[1]["rejection_reason"] == "旧版原因"
        without_reason = _batch(previous, "ignore-after-upgrade", canon_decisions=[
            _choice(previous["canon_candidates"][2], "reject")
        ])
        assert client.post(route, json=without_reason).is_success
        skip = _batch(client.get(latest).json(), "skip-after-upgrade", skip_remaining=True)
        assert client.post(route, json=skip).is_success
        new_archive = client.get(f"/api/projects/{project}/export").json()
        restored = client.post("/api/project-imports", json=new_archive)
        assert restored.status_code == 201, restored.text
        imported = restored.json()
        imported_route = (f"/api/projects/{imported['project']['id']}/chapters/"
                          f"{imported['chapters'][0]['id']}/canon-reconciliation/latest")
        rows = client.get(imported_route).json()["canon_candidates"]
        assert rows[2]["state"] == "rejected" and rows[2]["rejection_reason"] is None
        assert all(row["state"] == "skipped" for row in rows[3:])
