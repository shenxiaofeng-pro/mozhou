import json
import logging
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai import AiGatewayManager, DisabledAiGateway, OpenAiGateway
from app.main import create_app

SECRET = "never-echo-this-test-key"
TRUNCATED_MESSAGE = "连接成功，该模型思考较长，本次试连未等到完整回答"
ENDPOINT = {
    "provider": "openai_compatible",
    "base_url": "https://api.deepseek.com/",
    "model": "sample-model",
}


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (200, "连接成功"),
        (401, "密钥无效"),
        (403, "权限"),
        (404, "模型名不存在"),
        (429, "额度不足"),
        (402, "额度不足"),
        (400, "不支持结构化输出"),
        ("bad_json", "结构化输出"),
        ("truncated", TRUNCATED_MESSAGE),
        ("timeout", "模型服务响应超时，请稍后重试或检查网络"),
        ("offline", "无法连接"),
    ],
)
def test_connection_checks_only_the_form_once_without_leaking_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    result: int | str,
    message: str,
) -> None:
    requests: list[httpx.Request] = []

    def send(_client: httpx.Client, request: httpx.Request, **kwargs: object) -> httpx.Response:
        requests.append(request)
        if result == "offline":
            raise httpx.ConnectError("offline", request=request)
        if result == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if isinstance(result, int) and result != 200:
            return httpx.Response(result, request=request, json={
                "error": {"message": SECRET, "code": "response_format" if result == 400 else ""},
            })
        content = SECRET if result == "bad_json" else '{"ok":true}'
        truncated = result == "truncated"
        return httpx.Response(200, request=request, json={
            "choices": [{"index": 0, "finish_reason": "length" if truncated else "stop", "message": {
                "role": "assistant", "content": "" if truncated else content,
            }}],
        })

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(httpx.Client, "send", send)
    database = tmp_path / "checks.db"
    with TestClient(create_app(database, AiGatewayManager(DisabledAiGateway()))) as client:
        response = client.post("/api/ai/test-connection", json={**ENDPOINT, "api_key": SECRET})
        assert client.get("/api/ai/profiles").json() == []
        assert not client.get("/api/ai/status").json()["configured"]
    assert len(requests) == 1
    assert requests[0].url == "https://api.deepseek.com/chat/completions"
    assert requests[0].headers["authorization"] == f"Bearer {SECRET}"
    payload = json.loads(requests[0].content)
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["max_tokens"] == 1024
    assert requests[0].extensions["timeout"]["read"] == 45
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["model"] == "sample-model"
    assert response.status_code == 200
    assert response.json()["success"] is (result in (200, "truncated"))
    assert response.json()["duration_ms"] >= 0
    assert message in response.json()["message"]
    assert SECRET not in response.text
    assert SECRET not in caplog.text
    assert SECRET.encode() not in database.read_bytes()


@pytest.mark.parametrize(
    ("reason", "text", "success", "message"),
    [
        (None, '{"ok":true}', True, "连接成功"),
        ("max_output_tokens", None, True, TRUNCATED_MESSAGE),
        ("max_output_tokens", '{"ok":', True, TRUNCATED_MESSAGE),
        (None, SECRET, False, "结构化输出"),
        ("content_filter", None, False, "结构化输出"),
    ],
)
def test_responses_connection_distinguishes_truncation_from_invalid_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    reason: str | None,
    text: str | None,
    success: bool,
    message: str,
) -> None:
    requests: list[httpx.Request] = []

    def send(_client: httpx.Client, request: httpx.Request, **kwargs: object) -> httpx.Response:
        requests.append(request)
        fixture = Path(__file__).parent / "fixtures/provider_replays/openai_responses_text.json"
        response = json.loads(fixture.read_text())["response"]
        if reason:
            response["status"] = "incomplete"
            response["incomplete_details"] = {"reason": reason}
        if text is None:
            response["output"] = []
        else:
            response["output"][0]["status"] = response["status"]
            response["output"][0]["content"][0]["text"] = text
        return httpx.Response(200, request=request, json=response)

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(httpx.Client, "send", send)
    with TestClient(create_app(tmp_path / "responses.db")) as client:
        result = client.post("/api/ai/test-connection", json={
            "provider": "openai", "base_url": "https://api.openai.com/v1",
            "model": "reasoning-model", "api_key": SECRET,
        })
    assert len(requests) == 1
    assert result.status_code == 200
    assert result.json()["success"] is success
    assert message in result.json()["message"]
    assert result.json()["duration_ms"] >= 0
    assert SECRET not in result.text
    assert SECRET not in caplog.text
    assert requests[0].url == "https://api.openai.com/v1/responses"
    assert json.loads(requests[0].content)["max_output_tokens"] == 1024
    assert requests[0].extensions["timeout"]["read"] == 45


def test_connection_checks_official_protocol_and_binds_key_to_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []

    def send(_client: httpx.Client, request: httpx.Request, **kwargs: object) -> httpx.Response:
        requests.append(request)
        fixture = Path(__file__).parent / "fixtures/provider_replays/openai_responses_text.json"
        response = json.loads(fixture.read_text())["response"]
        response["output"][0]["content"][0]["text"] = '{"ok":true}'
        return httpx.Response(200, request=request, json=response)

    monkeypatch.setattr(httpx.Client, "send", send)
    official = {**ENDPOINT, "provider": "openai", "base_url": "https://api.openai.com/v1"}
    with TestClient(create_app(tmp_path / "saved.db")) as client:
        profile = client.post("/api/ai/profiles", json={**official, "name": "主笔"}).json()
        client.post(f"/api/ai/profiles/{profile['id']}/activate", json={"api_key": SECRET})
        for url in ("http://untrusted.test", f"https://untrusted.test/?key={SECRET}"):
            invalid = client.post("/api/ai/test-connection", json={
                **ENDPOINT, "base_url": url, "api_key": SECRET,
            })
            assert invalid.status_code == 422
            assert SECRET not in invalid.text
        for endpoint in (ENDPOINT, {**official, "provider": "openai_compatible"}):
            refused = client.post("/api/ai/test-connection", json={
                **endpoint, "profile_id": profile["id"],
            })
            assert not refused.json()["success"]
        assert not requests
        success = client.post("/api/ai/test-connection", json={
            **official, "profile_id": profile["id"],
        })
        assert success.json()["success"]
        assert len(requests) == 1
        assert requests[0].url == "https://api.openai.com/v1/responses"
        assert json.loads(requests[0].content)["store"] is False


def test_metadata_refresh_and_restart_preserve_route_identity_and_revision(
    tmp_path: Path,
) -> None:
    database = tmp_path / "routes.db"
    manager = AiGatewayManager(DisabledAiGateway())
    with TestClient(create_app(database, manager)) as client:
        profile = client.post("/api/ai/profiles", json={**ENDPOINT, "name": "拆书"}).json()
        path = f"/api/ai/profiles/{profile['id']}"
        client.put("/api/ai/task-defaults/review", json={"profile_id": profile["id"]})
        client.post(f"{path}/activate", json={"api_key": SECRET})
        original = manager.gateway()
        assert isinstance(original, OpenAiGateway)
        update = {
            **ENDPOINT, "name": "新线路", "input_cost_microusd_per_million": 510,
            "output_cost_microusd_per_million": 2000, "expected_revision": 0,
        }
        assert client.put(path, json=update).json()["revision"] == 1
        assert client.put(path, json=update).status_code == 409
        current = manager.gateway()
        assert isinstance(current, OpenAiGateway)
        assert current.adapter is original.adapter
        assert current.input_cost_microusd_per_million == 510
        assert current.output_cost_microusd_per_million == 2000
        status = client.get("/api/ai/status").json()
        assert status["profile_name"] == "新线路"
        assert status["configured"] and status["task_routes"]["review"]["configured"]
    with TestClient(create_app(database, AiGatewayManager(DisabledAiGateway()))) as client:
        status = client.get("/api/ai/status").json()
        assert not status["configured"] and status["needs_key"]
        assert not status["task_routes"]["review"]["configured"]
        assert status["task_routes"]["review"]["profile_id"] == profile["id"]
        client.post(f"{path}/activate", json={"api_key": SECRET})
        assert client.put(path, json={
            **update, "expected_revision": 1, "base_url": "https://api.openai.com/v1",
        }).status_code == 200
        assert not client.get("/api/ai/status").json()["configured"]
        client.post(f"{path}/activate", json={"api_key": SECRET})
        assert client.put(path, json={
            **update, "expected_revision": 2, "base_url": "https://api.openai.com/v1",
            "provider": "openai",
        }).status_code == 200
        assert not client.get("/api/ai/status").json()["configured"]
