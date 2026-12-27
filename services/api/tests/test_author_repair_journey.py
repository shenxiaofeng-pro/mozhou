"""M43: the author-led flow crosses real APIs, jobs, safety gates and archive IO."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_pattern_adaptation import PatternGateway
from test_writing_patterns import _create_recipe, _materialize_stage

from app.ai import AiGatewayManager
from app.archive import canonical_json
from app.chapter_production.demo import DeterministicDemoChapterAdapter
from app.chapter_production.models import (
    PREWRITE_FIELDS,
    AdapterTextResult,
    DraftGenerationInput,
)
from app.database import Database
from app.main import create_app

AI_BODY = (
    "沈砚在车站反复回想过去的每一个细节，他慢慢地思考，"
    "又慢慢地走向出口。他解释了自己为什么必须回城，"
    "也解释了所有可能的风险和原因。"
) * 3
AUTHOR_BODY = "沈砚获得一笔资金。林雪获得一张订单。沈砚与林雪结盟。沈砚抵达南平老厂。"


class _JourneyAdapter(DeterministicDemoChapterAdapter):
    """Only the model boundary is deterministic; context and persistence stay real."""

    def __init__(self) -> None:
        super().__init__()
        self.draft_contexts: list[str] = []

    def draft_chapter(self, request: DraftGenerationInput) -> AdapterTextResult:
        self.draft_calls += 1
        self.draft_contexts.append(request.context.rendered_context)
        return AdapterTextResult(content=AI_BODY, prompt_version="author-journey-demo-v1")


def _sha(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _post(
    client: TestClient, url: str, body: dict[str, Any], *, status: int = 200,
) -> dict[str, Any]:
    response = client.post(url, json=body)
    assert response.status_code == status, response.text
    return response.json()


def _generate(
    app: FastAPI, client: TestClient, url: str, body: dict[str, Any],
) -> dict[str, Any]:
    preview = _post(client, f"{url}/preview", body)
    assert preview["provider"] == "demo"
    assert preview["estimated_cost_microusd"] == 0
    assert preview["context_compiler_version"] == "creative-context-v2"
    job = _post(client, f"{url}/jobs", {
        **body,
        "context_packet_id": preview["context_packet_id"],
        "context_packet_sha256": preview["context_packet_sha256"],
        "max_estimated_cost_microusd": 0,
    }, status=202)
    assert app.state.job_runtime.run_once()
    assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "succeeded"
    result = client.get(f"{url}/jobs/{job['id']}/result")
    assert result.status_code == 200, result.text
    return result.json()


def _compile_next(
    client: TestClient, project_id: str, chapter: dict[str, Any],
) -> dict[str, Any]:
    packet = _post(client, f"/api/projects/{project_id}/creative-context/packets", {
        "purpose": "brief",
        "subject": {"kind": "chapter", "id": chapter["id"], "revision": chapter["revision"]},
        "token_budget": 24_000,
    }, status=201)
    assert packet["blocking_reasons"] == []
    assert packet["overflow_tokens"] == 0
    return packet


def _adopt_pattern(
    app: FastAPI, client: TestClient, project_id: str, profile: dict[str, Any],
) -> None:
    request = {
        "profile_version_id": profile["id"],
        "expected_profile_fingerprint_sha256": profile["profile_fingerprint_sha256"],
        "expected_topic_revision": profile["topic_revision"],
        "expected_topic_content_sha256": profile["topic_content_sha256"],
        "expected_base_blueprint_revision": None,
        "expected_base_blueprint_content_sha256": None,
    }
    url = f"/api/projects/{project_id}/pattern-adaptations"
    preview = _post(client, f"{url}/preview", request)
    assert preview["estimated_cost_microusd"] == 0
    job = _post(client, url, {
        **request, "expected_preview_sha256": preview["preview_sha256"],
        "max_estimated_cost_microusd": 0,
    }, status=202)
    assert app.state.job_runtime.run_once()
    result = client.get(f"/api/projects/{project_id}/pattern-adaptation-jobs/{job['id']}/result")
    assert result.status_code == 200, result.text
    candidate = result.json()["candidates"][0]
    version = candidate["current_version"]
    adopted = _post(client, (
        f"/api/projects/{project_id}/pattern-adaptation-candidates/{candidate['id']}/adopt"
    ), {
        **{key: value for key, value in request.items() if key != "profile_version_id"},
        "expected_candidate_revision": version["revision"],
        "expected_candidate_content_sha256": version["content_sha256"],
        "expected_recipe_content_sha256": profile["recipe_content_sha256"],
        "idempotency_key": "journey-author-selects-transformed-blueprint",
    })
    report = _post(client, f"/api/projects/{project_id}/pattern-originality-checks", {
        "expected_blueprint_revision": adopted["blueprint"]["revision"],
        "expected_blueprint_content_sha256": adopted["adoption"]["blueprint_content_sha256"],
        "expected_profile_fingerprint_sha256": profile["profile_fingerprint_sha256"],
        "expected_recipe_content_sha256": profile["recipe_content_sha256"],
    })
    assert report["status"] == "passed"


def test_author_confirmed_production_feedback_and_archive_journey(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    database_path = tmp_path / "author-repair-journey.db"
    database = Database(database_path)
    pattern_gateway = PatternGateway()
    app = create_app(database_path, AiGatewayManager(pattern_gateway), defer_job_runtime=True)
    adapter = _JourneyAdapter()
    with TestClient(app) as client:
        app.state.chapter_production_service.adapter = adapter

        # The author confirms the topic, without seeding any official chapter brief.
        workspace = _post(client, "/api/projects", {
            "title": "南平工厂新生·闭环验收",
            "genre": "urban_rebirth",
            "rebirth_year": 1998,
            "rebirth_location": "福建南平",
            "template_id": "urban-rebirth",
            "topic_seed": "回到九八年，从挽救家庭工厂开始。",
        }, status=201)
        project_id = workspace["project"]["id"]
        chapter = workspace["chapters"][0]
        assert workspace["next_action"] == "confirm_topic"
        assert chapter["content"] == ""
        assert all(chapter[field] == "" for field in PREWRITE_FIELDS)
        topic = _post(client, f"/api/projects/{project_id}/topic-decision/confirm", {
            "expected_revision": workspace["topic_decision"]["revision"],
        })
        assert topic["status"] == "confirmed"

        # A self-owned, synthetic reference is the sole seeded upstream prerequisite.
        # Recipe compilation, conflict checks and author activation remain real APIs.
        asset = _materialize_stage(database, project_id, "journey")
        recipe = _create_recipe(client, project_id, asset, "journey")
        reuse_body = {
            "expected_recipe_content_sha256": recipe["content_sha256"],
            "expected_topic_revision": topic["confirmed_revision"],
        }
        recipe_url = f"/api/projects/{project_id}/writing-pattern-recipes/{recipe['id']}"
        reuse_preview = _post(client, f"{recipe_url}/reuse-preview", reuse_body)
        assert reuse_preview["model_safe_profile"]["safety_basis"] == "source_verified"
        profile = _post(client, f"{recipe_url}/reuse", {
            **reuse_body, "expected_preview_sha256": reuse_preview["preview_sha256"],
        }, status=201)
        _adopt_pattern(app, client, project_id, profile)
        assert pattern_gateway.calls == 1

        production = _post(client, (
            f"/api/projects/{project_id}/chapters/{chapter['id']}/productions"
        ), {
            "expected_chapter_revision": chapter["revision"],
            "expected_chapter_content_sha256": _sha(""),
        }, status=201)["production"]
        production_url = f"/api/chapter-productions/{production['id']}"
        outline = _generate(app, client, f"{production_url}/outline", {
            "author_intent": "用真实行动救下家庭工厂，保留选择代价。",
        })
        outline_version = outline["current_version"]
        outline_guard = {
            "outline_candidate_id": outline["id"],
            "expected_outline_revision": outline_version["revision"],
            "expected_outline_content_sha256": outline_version["content_sha256"],
        }
        preflight = _post(
            client, f"{production_url}/outlines/{outline['id']}/preflight", outline_guard,
        )
        assert preflight["passed"]
        candidate = _generate(app, client, f"{production_url}/draft", outline_guard)
        model_version = candidate["current_version"]
        assert model_version["content"] == AI_BODY
        assert model_version["trace"]["provider"] == "demo"
        assert adapter.outline_calls == adapter.draft_calls == 1
        assert '"creative_context"' in adapter.draft_contexts[0]
        assert "source_segment_ids" not in adapter.draft_contexts[0]
        assert "journey独特开篇证据" not in adapter.draft_contexts[0]
        assert client.get(f"/api/chapters/{chapter['id']}").json() == chapter

        # Author edits are versioned only inside the candidate, never the manuscript.
        candidate_url = f"{production_url}/candidates/{candidate['id']}"
        edit = client.patch(candidate_url, json={
            "expected_candidate_revision": model_version["revision"],
            "expected_candidate_content_sha256": model_version["content_sha256"],
            "selection": {
                "start_char": 0, "end_char": len(AI_BODY),
                "selected_text_sha256": _sha(AI_BODY),
            },
            "replacement": AUTHOR_BODY,
        })
        assert edit.status_code == 200, edit.text
        edited_version = edit.json()["current_version"]
        assert edited_version["operation"] == "author_edit"
        assert client.get(f"/api/chapters/{chapter['id']}").json() == chapter
        bound_outline = client.get(f"{candidate_url}/bound-outline").json()
        assert bound_outline["id"] == outline_version["id"]

        review = _generate(app, client, f"{candidate_url}/review", {
            "expected_candidate_revision": edited_version["revision"],
            "expected_candidate_content_sha256": edited_version["content_sha256"],
        })
        assert sorted(item["dimension"] for item in review["findings"]) == [
            "character", "format", "realism", "rebirth_logic", "serial_rhythm", "serial_rhythm", "style",
        ]
        rhythm = [item["summary"] for item in review["findings"] if item["dimension"] == "serial_rhythm"]
        assert any("缺少读者承诺、情绪回报" in summary for summary in rhythm)
        assert any("章尾拉力" in summary for summary in rhythm)
        assert adapter.review_calls == 5
        outcome = _post(client, f"{candidate_url}/adopt", {
            "expected_candidate_revision": edited_version["revision"],
            "expected_candidate_content_sha256": edited_version["content_sha256"],
            "expected_chapter_revision": chapter["revision"],
            "expected_chapter_content_sha256": _sha(""),
            "mode": "whole",
            "adopt_bound_outline": True,
            "idempotency_key": "journey-author-adopts-candidate-and-bound-outline",
        })
        adopted = client.get(f"/api/chapters/{chapter['id']}").json()
        assert adopted["content"] == AUTHOR_BODY
        assert adopted["status"] == "drafted"
        assert all(adopted[field] == outline_version["content"][field] for field in PREWRITE_FIELDS)
        reviewing = _post(client, f"/api/chapters/{chapter['id']}/transition", {
            "target_status": "reviewing", "expected_revision": adopted["revision"],
        })
        _post(client, f"/api/projects/{project_id}/story-entities", {
            "kind": "character", "name": "沈砚",
        }, status=201)
        approved = _post(client, f"/api/chapters/{chapter['id']}/transition", {
            "target_status": "approved",
            "expected_revision": reviewing["revision"],
            "expected_content_sha256": _sha(AUTHOR_BODY),
            "source_writing_outcome_id": outcome["id"],
        })
        assert approved["status"] == "approved"
        assert app.state.job_runtime.run_once()

        # Approval alone cannot teach a preference or install inferred facts.
        latest_url = (
            f"/api/projects/{project_id}/chapters/{chapter['id']}/canon-reconciliation/latest"
        )
        feedback = client.get(latest_url).json()
        assert feedback["reconciliation"]["state"] == "ready"
        preference = next(item for item in feedback["preference_candidates"]
                          if item["dimension"] == "pacing")
        assert preference["source_candidate_version_id"] == model_version["id"]
        assert preference["candidate_content_sha256"] == model_version["content_sha256"]
        fact = next(item for item in feedback["canon_candidates"]
                    if item["kind"] == "resource_state" and "沈砚" in item["summary"])
        assert len(feedback["canon_candidates"]) > 1
        assert len(feedback["preference_candidates"]) > 1
        assert client.get(f"/api/projects/{project_id}/author-preferences").json() == []
        with database.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM canon_records").fetchone()[0] == 0
        next_chapter = _post(client, f"/api/projects/{project_id}/chapters", {
            "expected_last_chapter_number": chapter["chapter_number"],
        }, status=201)
        before_confirmation = _compile_next(client, project_id, next_chapter)
        assert not any(item["included"] and item["kind"] in {"canon_record", "author_preference"}
                       for item in before_confirmation["items"])

        reconciliation = feedback["reconciliation"]
        _post(client, (
            f"/api/projects/{project_id}/canon-reconciliations/{reconciliation['id']}/decisions"
        ), {
            "reconciliation_id": reconciliation["id"],
            "expected_reconciliation_revision": reconciliation["revision"],
            "idempotency_key": "journey-author-confirms-one-fact-and-one-preference",
            "canon_decisions": [{
                "candidate_id": item["id"], "expected_revision": item["revision"],
                "action": "accept" if item["id"] == fact["id"] else "reject",
                **({"rejection_reason": "本轮不纳入长期事实"} if item["id"] != fact["id"] else {}),
            } for item in feedback["canon_candidates"]],
            "preference_decisions": [{
                "candidate_id": item["id"], "expected_revision": item["revision"],
                "action": "accept" if item["id"] == preference["id"] else "reject",
                **({"rejection_reason": "尚未确认是稳定偏好"}
                   if item["id"] != preference["id"] else {}),
            } for item in feedback["preference_candidates"]],
        })
        packet = _compile_next(client, project_id, next_chapter)
        assert client.get(latest_url).json()["reconciliation"]["state"] == "decided"
        canon_items = [item for item in packet["items"]
                       if item["included"] and item["kind"] == "canon_record"]
        preference_items = [item for item in packet["items"]
                            if item["included"] and item["kind"] == "author_preference"]
        assert len(canon_items) == len(preference_items) == 1
        assert "沈砚" in canon_items[0]["content"]
        assert "林雪" not in canon_items[0]["content"]
        assert preference["compact_rule"] in preference_items[0]["content"]
        for excluded in (AI_BODY, AUTHOR_BODY, "comparison_metrics", "diff", "source_candidate"):
            assert excluded not in preference_items[0]["content"]
        for rejected in feedback["preference_candidates"]:
            if rejected["id"] != preference["id"]:
                assert rejected["compact_rule"] not in packet["rendered_context"]

        # Real context packets and remapped feedback/candidate provenance must survive IO.
        archive_response = client.get(f"/api/projects/{project_id}/export")
        assert archive_response.status_code == 200, archive_response.text
        imported = client.post(
            "/api/project-imports", content=canonical_json(archive_response.json()),
            headers={"Content-Type": "application/json"},
        )
        assert imported.status_code == 201, imported.text
        restored = imported.json()
        restored_id = restored["project"]["id"]
        assert restored_id != project_id
        assert restored["chapters"][0]["content"] == AUTHOR_BODY
        assert restored["chapters"][0]["status"] == "approved"
        assert restored["topic_decision"]["status"] == "confirmed"
        restored_chapter_id = restored["chapters"][0]["id"]
        # The current-production endpoint intentionally excludes adopted/closed rounds.
        with database.connect() as connection:
            restored_production_row = connection.execute(
                "SELECT id FROM chapter_productions WHERE project_id = ? AND chapter_id = ?",
                (restored_id, restored_chapter_id),
            ).fetchone()
        assert restored_production_row is not None
        production_response = client.get(f"/api/chapter-productions/{restored_production_row['id']}")
        assert production_response.status_code == 200, production_response.text
        restored_production = production_response.json()
        restored_candidate = restored_production["candidates"][0]
        restored_outcome = restored_production["outcomes"][0]
        assert restored_outcome["id"] != outcome["id"]
        assert restored_outcome["candidate_version_id"] == restored_candidate["current_version"]["id"]
        assert restored_candidate["current_version"]["content"] == AUTHOR_BODY
        restored_candidate_url = (
            f"/api/chapter-productions/{restored_production['production']['id']}"
            f"/candidates/{restored_candidate['id']}"
        )
        restored_versions = client.get(f"{restored_candidate_url}/versions").json()
        restored_model = next(item for item in restored_versions if item["content"] == AI_BODY)
        assert restored_model["id"] != model_version["id"]
        trace = restored_model["trace"]
        context_response = client.get(f"/api/context-packets/{trace['context_packet_id']}")
        assert context_response.status_code == 200, context_response.text
        assert context_response.json()["project_id"] == restored_id
        assert context_response.json()["packet_sha256"] == trace["context_packet_sha256"]
        restored_feedback = client.get(
            f"/api/projects/{restored_id}/chapters/{restored_chapter_id}/canon-reconciliation/latest"
        ).json()
        assert restored_feedback["reconciliation"]["state"] == "decided"
        assert restored_feedback["approval"]["source_writing_outcome_id"] == restored_outcome["id"]
        restored_preference_candidate = next(
            item for item in restored_feedback["preference_candidates"]
            if item["compact_rule"] == preference["compact_rule"]
        )
        assert restored_preference_candidate["source_candidate_version_id"] == restored_model["id"]
        restored_preferences = client.get(f"/api/projects/{restored_id}/author-preferences").json()
        assert len(restored_preferences) == 1
        assert restored_preferences[0]["compact_rule"] == preference["compact_rule"]
        restored_packet = _compile_next(client, restored_id, restored["chapters"][1])
        assert sum(item["included"] and item["kind"] == "author_preference"
                   for item in restored_packet["items"]) == 1
        with database.connect() as connection:
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert client.get(f"/api/chapters/{chapter['id']}").json() == approved
