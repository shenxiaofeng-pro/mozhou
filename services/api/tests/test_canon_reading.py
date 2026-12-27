import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_canon_reconciliation_api import _batch, _choice, _ready_feedback, _reviewing_chapter, _sha
from test_project_trash import _move, _purge

from app.ai import AiGatewayManager, AiProviderError, DisabledAiGateway
from app.canon_reconciliation.reading_output import ReadingOutput
from app.main import create_app
from app.models import AiProvider, AiStatus
from app.providers import (
    AiErrorCategory,
    AiTaskType,
    CreateModelProfileRequest,
    UpdateAiTaskDefaultRequest,
)
from app.repository import OriginalityGateBlockedError

QUOTE = "沈砚与林瑶结盟"
CLAIM = {
    "kind": "character_state", "subject_key": "林瑶", "summary": "林瑶成为沈砚的盟友",
    "payload": {"character_name": "林瑶", "state": "盟友", "change": "与沈砚结盟"},
    "evidence": f"  {QUOTE}  ",
}


class ReadingGateway(DisabledAiGateway):
    def __init__(self):
        self.calls = []
        self.profile_id = None
        self.model = "test-model"
        self.claims = [CLAIM]
        self.error = None
        self.on_call = None

    def status(self):
        return AiStatus(configured=True, provider=AiProvider.OPENAI_COMPATIBLE, model=self.model,
                        profile_name="测试审校", profile_id=self.profile_id)

    def read_chapter_facts(self, context_text):
        self.calls.append(json.loads(context_text))
        if self.on_call:
            self.on_call()
        if self.error:
            raise self.error
        return ReadingOutput.model_validate({"candidates": self.claims})


@pytest.fixture
def reading(tmp_path: Path):
    gateway = ReadingGateway()
    app = create_app(tmp_path / "reading.db", AiGatewayManager(gateway), defer_job_runtime=True)
    with TestClient(app) as client:
        project, latest, decisions, initial = _ready_feedback(client, characters=(
            {"name": "沈砚", "current_state": "独行", "goal": "不应外发"},
            {"name": "林瑶", "current_state": "尚未结盟"},
        ))
        route = decisions.removesuffix("decisions") + "reading"
        yield client, gateway, project, latest, decisions, initial, route


def _confirm(client, route, snapshot, **kwargs):
    body = {"expected_revision": snapshot["reconciliation"]["revision"]}
    response = client.post(route + "/preview", json=body)
    assert response.is_success, response.text
    return {**body, "confirm_external_processing": True,
            "preview_sha256": response.json()["preview_sha256"], **kwargs}


def _run(client, route, data):
    response = client.post(route, json=data)
    assert response.is_success, response.text
    assert client.app.state.job_runtime.run_once()
    return response.json()["id"]


def test_preview_consent_route_payload_verification_cache_and_reread(reading):
    client, gateway, project, latest, _decisions, initial, route = reading
    state = client.app.state
    profiles = state.model_profiles
    profile = profiles.create_profile(CreateModelProfileRequest(
        name="专用审校", model=gateway.model, provider="openai_compatible",
        base_url="https://example.com/v1",
        input_cost_microusd_per_million=1000000, output_cost_microusd_per_million=2000000,
    ))
    gateway.profile_id = profile.id
    state.ai_manager._profile_gateways[profile.id] = gateway
    state.ai_manager._gateway = DisabledAiGateway()
    profiles.set_task_default(AiTaskType.REVIEW, UpdateAiTaskDefaultRequest(profile_id=profile.id))
    base = {"expected_revision": initial["reconciliation"]["revision"]}
    preview = client.post(route + "/preview", json=base).json()
    assert preview["profile_name"] == "专用审校"
    assert preview["model"] == gateway.model and preview["estimated_cost_microusd"] > 16000
    assert not preview["has_result"]
    data = _confirm(client, route, initial)
    assert client.post(route, json={**data, "confirm_external_processing": False}).status_code == 422
    assert client.post(route, json={**data, "preview_sha256": "0" * 64}).status_code == 409
    assert not gateway.calls and not state.job_runtime.run_once()
    local = next(c for c in initial["canon_candidates"] if c["kind"] == "progression")
    gateway.claims += [
        {**CLAIM, "evidence": "林瑶中了毒。"}, {**CLAIM, "payload": {"state": "不完整"}},
        {**CLAIM, "kind": "resource_state"}, CLAIM,
        {"kind": local["kind"], "subject_key": local["subject_key"], "payload": local["payload"],
         "summary": "沈砚已到炼气境", "evidence": "沈砚突破炼气境"},
    ]
    queued = client.post(route, json=data).json()
    assert queued["state"] == "queued" and queued["kind"] == "review"
    assert client.post(route, json=data).json()["id"] == queued["id"]
    assert client.get(latest).json()["reading"]["state"] == "queued"
    assert not gateway.calls
    assert state.job_runtime.run_once()
    result = client.get(latest).json()
    assert result["reading"]["state"] == "succeeded", result["reading"]
    assert result["reading"]["missing_evidence"] == 1
    assert result["reading"]["invalid_payloads"] == 2
    assert len(gateway.calls) == 1
    sent, = gateway.calls
    body = client.get("/api/chapters/" + initial["approval"]["chapter_id"]).json()["content"]
    assert sent == {"chapter": body, "entities": [
        {"kind": "character", "name": "林瑶", "state": "尚未结盟"},
        {"kind": "character", "name": "沈砚", "state": "独行"},
    ], "threads": []}
    candidates = result["canon_candidates"]
    assert len(candidates) == len(initial["canon_candidates"]) + 1
    assert not any(c["id"] == local["id"] for c in candidates)
    assert len([c for c in candidates if c["kind"] == "progression"]) == 1
    fact, = [c for c in candidates if c["summary"] == CLAIM["summary"]]
    evidence = fact["evidence"]
    assert evidence["source"] == "ai"
    assert body[evidence["start_char"]:evidence["end_char"]] == QUOTE
    assert state.canon_reconciliation_repository.list_canon_records(project) == []
    assert client.post(route, json=data).json()["id"] == queued["id"]
    repeat = _confirm(client, route, result)
    assert client.post(route, json=repeat).json()["id"] == queued["id"]
    assert not state.job_runtime.run_once()
    rerun = {**repeat, "reread": True}
    next_job = client.post(route, json=rerun).json()
    assert next_job["id"] != queued["id"]
    assert client.post(route, json=rerun).json()["id"] == next_job["id"]
    assert state.job_runtime.run_once()
    assert not state.job_runtime.run_once() and len(gateway.calls) == 2
    assert len(client.get(latest).json()["canon_candidates"]) == len(candidates)


@pytest.mark.parametrize("action", ["skip", "submit", "draft"])
def test_late_addition_respects_existing_choices_and_archive_lifecycle(reading, action):
    client, gateway, project, latest, decisions, initial, route = reading
    initial_rows = initial["canon_candidates"]
    first = initial_rows[0]
    if action == "skip":
        batch = _batch(initial, "skip-everything", skip_remaining=True)
    elif action == "submit":
        batch = _batch(initial, "submit-initial", canon_decisions=[
            _choice(c, "accept" if c == first else "reject") for c in initial_rows
        ])
    if action != "draft":
        assert client.post(decisions, json=batch).is_success
    before = client.get(latest).json()
    assert before["reconciliation"]["state"] == ("ready" if action == "draft" else "decided")
    gateway.claims.append({
        "kind": first["kind"], "subject_key": first["subject_key"], "summary": "同一变化",
        "payload": first["payload"], "evidence": first["evidence"]["excerpt"],
    })
    data = _confirm(client, route, before, protected_ids=[first["id"]] if action == "draft" else [])
    job_id = _run(client, route, data)
    result = client.get(latest).json()
    assert result["reading"]["state"] == "succeeded", result["reading"]
    assert result["reconciliation"]["state"] == "ready"
    assert result["canon_candidates"][1:] == before["canon_candidates"]
    extra = result["canon_candidates"][0]
    assert extra["summary"] == CLAIM["summary"]
    saved = client.post(decisions, json=_batch(
        result, "confirm-supplement", canon_decisions=[_choice(extra, "accept")],
    ))
    assert saved.is_success, saved.text
    assert len(saved.json()["accepted_canon_record_ids"]) == 1
    records = client.app.state.canon_reconciliation_repository.list_canon_records(project)
    assert len(records) == (2 if action == "submit" else 1)
    archive = client.get(f"/api/projects/{project}/export").json()
    restored = client.post("/api/project-imports", json=archive)
    assert restored.is_success, restored.text
    imported = restored.json()
    copy = client.get(f"/api/projects/{imported['project']['id']}/chapters/"
                      f"{imported['chapters'][0]['id']}/canon-reconciliation/latest").json()
    assert copy["reading"]["state"] == "succeeded"
    assert copy["canon_candidates"][0]["evidence"]["source"] == "ai"
    assert copy["canon_candidates"][0]["state"] == "accepted"
    assert len(gateway.calls) == 1
    assert client.get("/api/diagnostics").json()["counts"]["jobs_succeeded"] == 4
    entry = _move(client, project)
    assert not client.post(route, json=data).is_success
    assert client.post(f"/api/project-trash/{project}/restore", json={
        "expected_trash_token": entry["trash_token"],
    }).is_success
    assert client.get(latest).json()["reading"]["id"] == job_id
    _move(client, project)
    deleted = _purge(client, project)
    assert deleted.is_success, deleted.text
    with client.app.state.repository.database.connect() as conn:
        for table in ("job_artifacts", "job_attempts", "job_events"):
            assert not conn.execute(f"SELECT 1 FROM {table} WHERE job_id=?", (job_id,)).fetchone()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("reason", ["timeout", "truncated", "cancel"])
def test_failure_cancel_and_retry_preserve_local_candidates(reading, reason):
    client, gateway, _, latest, _, initial, route = reading
    data = _confirm(client, route, initial)
    job_id = client.post(route, json=data).json()["id"]
    if reason == "timeout":
        gateway.error = TimeoutError()
    elif reason == "truncated":
        gateway.error = AiProviderError("provider info", category=AiErrorCategory.INVALID_RESPONSE,
                                        safe_message="输出被截断，请重试")
    else:
        gateway.on_call = lambda: client.post(f"/api/jobs/{job_id}/cancel")
    assert client.app.state.job_runtime.run_once()
    failed = client.get(latest).json()
    assert failed["canon_candidates"] == initial["canon_candidates"]
    assert failed["reading"]["state"] == ("cancelled" if reason == "cancel" else "failed")
    if reason != "cancel":
        assert ("超时" if reason == "timeout" else "截断") in failed["reading"]["error_message"]
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409
    gateway.error = gateway.on_call = None
    assert _run(client, route, _confirm(client, route, failed)) == job_id
    assert client.get(latest).json()["reading"]["state"] == "succeeded"
    assert len(gateway.calls) == (1 if reason == "cancel" else 2)


def test_changed_route_registered_state_safety_and_body_block_outbound(reading, monkeypatch):
    client, gateway, project, latest, _, initial, route = reading
    state = client.app.state
    data = _confirm(client, route, initial)
    gateway.model = "different"
    assert client.post(route, json=data).status_code == 409
    gateway.model = "test-model"
    assert client.post(f"/api/projects/{project}/story-entities", json={
        "kind": "resource", "name": "兵符", "current_state": "已归还",
    }).is_success
    assert client.post(route, json=data).status_code == 409
    data = _confirm(client, route, initial)
    with monkeypatch.context() as patch:
        def blocked(*args):
            raise OriginalityGateBlockedError
        patch.setattr(state.repository, "require_creative_safety", blocked)
        assert client.post(route, json=data).status_code == 409
    assert client.post(route, json=data).is_success
    with state.repository.database.connect() as conn:
        conn.execute("UPDATE chapters SET content='正文已变' WHERE project_id=?", (project,))
    assert state.job_runtime.run_once()
    assert client.get(latest).json()["reading"]["state"] == "failed"
    assert client.post(route, json=data).status_code == 409
    assert not gateway.calls


@pytest.mark.parametrize("old_version", [None, 3])
def test_rule_refresh_is_atomic_idempotent_and_skips_touched_feedback(reading, old_version):
    client, gateway, project, latest, decisions, initial, _route = reading
    job_id = initial["reconciliation"]["job_id"]
    def make_legacy():
        with client.app.state.repository.database.connect() as conn:
            if old_version is None:
                conn.execute("UPDATE jobs SET input_json=json_remove(input_json,'$.local_rules_version') "
                             "WHERE id=?", (job_id,))
            else:
                conn.execute("UPDATE jobs SET input_json=json_set(input_json,'$.local_rules_version', ?) "
                             "WHERE id=?", (old_version, job_id))
            conn.execute("UPDATE canon_delta_candidates SET summary='接。' WHERE project_id=?",
                         (project,))
    make_legacy()
    assert client.get(latest + "?has_drafts=true").json()["canon_candidates"][0]["summary"] == "接。"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: client.get(latest).json(), range(3)))
    assert all(r["reorganized"] for r in results)
    current = client.get(latest).json()
    assert current["reorganized"] and current["approval"] == initial["approval"]
    assert current["local_rules_version"] == initial["local_rules_version"] == 4
    assert current["reconciliation"]["revision"] == initial["reconciliation"]["revision"] + 1
    assert len(current["canon_candidates"]) == len(initial["canon_candidates"])
    assert all(r["canon_candidates"] == current["canon_candidates"] for r in results)
    assert all(c["summary"] != "接。" for c in current["canon_candidates"])
    reject = _choice(current["canon_candidates"][0], "reject")
    assert client.post(decisions, json=_batch(current, "reject-first", canon_decisions=[reject])).is_success
    assert not client.get(latest).json()["reorganized"]
    make_legacy()
    assert client.get(latest).json()["canon_candidates"][1]["summary"] == "接。"
    assert not gateway.calls


def test_zero_new_claims_cached_until_explicit_reread(reading):
    client, gateway, _, latest, _, initial, route = reading
    gateway.claims = [{**CLAIM, "evidence": "书中没有这一句"}]
    data = _confirm(client, route, initial)
    first = _run(client, route, data)
    after = client.get(latest).json()
    assert after["reconciliation"] == initial["reconciliation"]
    assert after["reading"]["missing_evidence"] == 1
    assert client.post(route, json=_confirm(client, route, after)).json()["id"] == first
    assert len(gateway.calls) == 1
    second = _run(client, route, _confirm(client, route, after, reread=True))
    assert first != second and len(gateway.calls) == 2


def test_changed_during_call_never_merges_into_stale_snapshot(reading):
    client, gateway, project, latest, _, initial, route = reading

    def change():
        with client.app.state.repository.database.connect() as conn:
            conn.execute("UPDATE chapters SET revision = revision + 1 WHERE project_id=?", (project,))

    gateway.on_call = change
    _run(client, route, _confirm(client, route, initial))
    snapshot = client.get(latest).json()
    assert snapshot["reading"]["state"] == "failed"
    assert snapshot["canon_candidates"] == initial["canon_candidates"]
    assert len(gateway.calls) == 1


def test_interruption_with_unknown_charge_and_restored_project_need_fresh_consent(reading):
    from datetime import UTC, datetime, timedelta

    from app.jobs import JobKind

    client, gateway, project, latest, _, initial, route = reading
    jobs = client.app.state.job_repository
    data = _confirm(client, route, initial)
    job_id = client.post(route, json=data).json()["id"]
    now = datetime.now(UTC)
    jobs.lease_next("worker", {JobKind.REVIEW}, lease_duration=timedelta(seconds=5), now=now)
    jobs.start_attempt(job_id, provider="test", model=gateway.model)
    jobs.recover_expired(now=now + timedelta(seconds=6))
    assert not client.app.state.job_runtime.run_once()
    assert client.get(latest).json()["reading"]["state"] == "interrupted"
    archive = client.get(f"/api/projects/{project}/export").json()
    copy = client.post("/api/project-imports", json=archive).json()
    copied_snapshot = client.get(f"/api/projects/{copy['project']['id']}/chapters/"
                                 f"{copy['chapters'][0]['id']}/canon-reconciliation/latest").json()
    copied_id = copied_snapshot["reading"]["id"]
    assert client.post(f"/api/jobs/{copied_id}/retry").status_code == 409
    assert not gateway.calls
    assert _run(client, route, _confirm(client, route, initial)) == job_id
    assert len(gateway.calls) == 1


def test_uncertain_clue_needs_individual_review_and_ignore_rest_writes_one(reading):
    client, *_ = reading
    project, chapter = _reviewing_chapter(client)
    chapter_id = chapter["id"]
    body = "沈砚突破炼气境。三天后，粮铺把赊账的额度缩到了五十文。"
    updated = client.patch(f"/api/chapters/{chapter_id}", json={
        "content": body, "expected_revision": chapter["revision"],
    }).json()
    approved = client.post(f"/api/chapters/{chapter_id}/transition", json={
        "target_status": "approved", "expected_revision": updated["revision"],
        "expected_content_sha256": _sha(body),
    })
    assert approved.is_success
    assert client.app.state.job_runtime.run_once()
    latest = f"/api/projects/{project}/chapters/{chapter_id}/canon-reconciliation/latest"
    current = client.get(latest).json()
    decisions = f"/api/projects/{project}/canon-reconciliations/{current['reconciliation']['id']}/decisions"
    first, clue = current["canon_candidates"]
    assert clue["evidence"]["uncertain"] is True
    rejected = client.post(decisions, json=_batch(
        current, "reject-bulk", canon_decisions=[_choice(first, "accept"), _choice(clue, "accept")],
    ))
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "clue_requires_individual_review"
    assert not client.app.state.canon_reconciliation_repository.list_canon_records(project)
    saved = client.post(decisions, json=_batch(current, "ignore-rest", canon_decisions=[
        _choice(first, "accept"), _choice(clue, "reject"),
    ]))
    assert saved.is_success
    assert len(saved.json()["accepted_canon_record_ids"]) == 1
    assert len(client.app.state.canon_reconciliation_repository.list_canon_records(project)) == 1


def test_conflict_after_accepted_fact_and_same_state_deduplication(reading):
    client, gateway, project, latest, decisions, initial, route = reading
    local = next(c for c in initial["canon_candidates"] if c["kind"] == "progression")
    assert client.post(decisions, json=_batch(
        initial, "accept-progress", canon_decisions=[_choice(local, "accept")],
    )).is_success
    current = client.get(latest).json()
    gateway.claims = [
        {"kind": "progression", "subject_key": "错误称谓",
         "payload": local["payload"], "summary": "沈砚抵达炼气境", "evidence": "沈砚重生回到728年"},
        {"kind": "progression", "subject_key": "沈砚",
         "payload": {**local["payload"], "rank": "新阶段"},
         "summary": "沈砚改变修炼方向", "evidence": "沈砚重生回到728年"},
    ]
    _run(client, route, _confirm(client, route, current))
    result = client.get(latest).json()
    assert result["reading"]["state"] == "succeeded"
    assert len(result["canon_candidates"]) == len(current["canon_candidates"]) + 1
    added = result["canon_candidates"][0]
    assert added["subject_key"] == "沈砚"
    assert added["conflicts"][0]["kind"] == "supersedes"
    assert added["conflicts"][0]["existing_record_revision"] == 0
    assert "目前记的是「沈砚，炼气境」" in added["conflicts"][0]["summary"]
    records = client.app.state.canon_reconciliation_repository.list_canon_records(project)
    assert len(records) == 1 and records[0].payload.rank == local["payload"]["rank"]


def test_structured_schema_and_independent_validation_for_all_kinds():
    from app.canon_reconciliation.models import CanonKind, ChapterApproval
    from app.canon_reconciliation.reading_output import verify_reading

    body = "🌕𠀀。Iris 与阿夜回到了旧港。"
    approval = ChapterApproval(
        id="approval", chapter_version_id="version", chapter_revision=2, project_id="novel",
        chapter_id="chapter", chapter_content_sha256=_sha(body), created_at="",
    )
    fields = {
        "character_state": {"character_name": "iris", "state": "失忆", "change": "失去记忆"},
        "relationship": {"source_name": "iris", "target_name": "阿夜", "relation_type": "同行"},
        "resource_state": {"resource_name": "船", "delta": "得到", "state": "可用"},
        "location_state": {"subject_name": "阿夜", "location": "旧港", "movement": "返回"},
        "character_knowledge": {"character_name": "iris", "knowledge": "航路已断"},
        "future_knowledge": {"holder_name": "iris", "knowledge": "下周会起风"},
        "story_thread": {"title": "船的来历"},
        "progression": {"character_name": "阿夜", "rank": "领航员", "change": "升任"},
        "timeline_event": {"title": "回港"},
    }
    assert set(fields) == set(CanonKind)
    assert set(ReadingOutput.model_json_schema()["$defs"]["CanonKind"]["enum"]) == set(fields)
    claims = [
        {**CLAIM, "kind": kind, "evidence": " Iris 与阿夜 ", "payload": payload}
        for kind, payload in fields.items()
    ]
    invalid = [{**claims[0], "summary": "错" * 61}, {**claims[0], "payload": None}]
    output = ReadingOutput.model_validate_json(json.dumps({"candidates": [
        *invalid, *claims, *[CLAIM] * 25,
    ]}))
    result = verify_reading(output, approval, body, ["Iris"])
    assert result.invalid_payloads == 2 and result.missing_evidence == 9
    assert {c.kind for c in result.candidates} == set(CanonKind)
    assert result.candidates[0].subject_key == "Iris"
    assert result.candidates[1].subject_key == "Iris→阿夜"
    assert all(c.evidence.start_char == 3 for c in result.candidates)


def _readable_chapter(client, body):
    project, chapter = _reviewing_chapter(client, characters=({"name": "沈砚"},))
    chapter_id = chapter["id"]
    updated = client.patch(f"/api/chapters/{chapter_id}", json={
        "content": body, "expected_revision": chapter["revision"],
    }).json()
    approved = client.post(f"/api/chapters/{chapter_id}/transition", json={
        "target_status": "approved", "expected_revision": updated["revision"],
        "expected_content_sha256": _sha(body),
    })
    assert approved.is_success, approved.text
    assert client.app.state.job_runtime.run_once()
    latest = f"/api/projects/{project}/chapters/{chapter_id}/canon-reconciliation/latest"
    before = client.get(latest).json()
    route = f"/api/projects/{project}/canon-reconciliations/{before['reconciliation']['id']}/reading"
    return latest, route, before


def test_short_quote_must_be_a_complete_sentence_and_count_matches_workspace(reading):
    client, gateway, *_ = reading
    body = "🌙  他听说城破了。\n　城破了。\n林瑶成为了他的盟友。"
    latest, route, before = _readable_chapter(client, body)
    gateway.claims = [
        {**CLAIM, "evidence": "他"}, {**CLAIM, "evidence": "林瑶成为了"},
        {**CLAIM, "evidence": "林瑶成为了他"},
        {"kind": "timeline_event", "subject_key": "城破", "summary": "城池失守",
         "evidence": " 城破了。 ", "payload": {"title": "城破"}},
    ]
    base = {"expected_revision": before["reconciliation"]["revision"]}
    preview = client.post(route + "/preview", json=base).json()
    assert preview["character_count"] == len("🌙他听说城破了。城破了。林瑶成为了他的盟友。") + 1
    _run(client, route, _confirm(client, route, before))
    result = client.get(latest).json()
    assert result["reading"]["missing_evidence"] == 2
    assert result["reading"]["current_step"] == "通读完成，补充了 2 条。"
    ai = [c for c in result["canon_candidates"] if c["evidence"].get("source") == "ai"]
    assert [c["evidence"]["excerpt"] for c in ai] == ["林瑶成为了他", "城破了。"]
    assert ai[1]["evidence"]["start_char"] == body.rindex("城破了。")
    assert gateway.calls[0]["chapter"] == body


def test_repeated_excerpt_replaces_last_local_match_without_inventing_a_timeline(reading):
    client, gateway, *_ = reading
    sentence = "沈砚抵达了青石镇。"
    latest, route, before = _readable_chapter(client, sentence + "夜深了。" + sentence)
    local, = before["canon_candidates"]
    assert local["kind"] == "location_state" and local["evidence"]["start_char"] > 0
    gateway.claims = [{
        "kind": "location_state", "subject_key": "沈砚", "summary": "沈砚抵达青石镇",
        "payload": {"subject_name": "沈砚", "location": "青石镇境内", "movement": "抵达"},
        "evidence": "沈砚抵达了青石镇",
    }]
    _run(client, route, _confirm(client, route, before))
    fact, = client.get(latest).json()["canon_candidates"]
    assert fact["kind"] == "location_state" and fact["id"] != local["id"]
    assert fact["evidence"]["start_char"] == 0 and fact["evidence"]["source"] == "ai"


@pytest.mark.parametrize("protect", ["none", "draft", "accepted"])
def test_only_unprotected_local_events_yield_to_ai_of_another_kind(reading, protect):
    client, gateway, *_ = reading
    body = "沈砚抵达了青石镇。三天后，林瑶攻陷了山门。盐铺把赊账的额度缩到了五十文。"
    latest, route, before = _readable_chapter(client, body)
    event, typed, clue = before["canon_candidates"]
    assert event["kind"] == "timeline_event" and typed["kind"] == "location_state"
    assert clue["evidence"]["uncertain"]
    if protect == "accepted":
        assert client.post(route.removesuffix("reading") + "decisions", json=_batch(
            before, "accepted-event", canon_decisions=[_choice(event, "accept")],
        )).is_success
        before = client.get(latest).json()
    protected = [event["id"]] if protect == "draft" else []
    gateway.claims = [
        {**CLAIM, "summary": "林瑶攻破山门", "evidence": "林瑶攻陷了山门",
         "payload": {"character_name": "林瑶", "state": "占据山门", "change": "破门"}},
        {"kind": "timeline_event", "subject_key": "抵达", "summary": "沈砚到了青石镇",
         "payload": {"title": "到达青石镇"}, "evidence": "沈砚抵达了青石镇"},
    ]
    _run(client, route, _confirm(client, route, before, protected_ids=protected))
    after = client.get(latest).json()["canon_candidates"]
    assert len(after) == 4 and after[-1] == clue and after[-2] == typed
    if protect == "none":
        assert [c["kind"] for c in after[:2]] == ["character_state", "timeline_event"]
        assert all(c["evidence"]["source"] == "ai" for c in after[:2])
        assert all(c["id"] != event["id"] for c in after)
    else:
        assert after[0]["evidence"]["source"] == "ai"
        assert after[1] == before["canon_candidates"][0]
