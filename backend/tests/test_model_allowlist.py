"""模型路由白名单（S18 · 03 R8）：建模型 / 连通性测试 / 运行期三处 403。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import ModelEntry
from app.llm.pool import ModelInfo, ProviderInfo, pool
from app.llm.routing import RouteNotAllowedError, guard_route, route_key
from app.main import app


def _provider(client: TestClient, name: str) -> int:
    response = client.post("/api/providers", json={
        "name": name, "protocol": "openai_chat",
        "base_url": "http://127.0.0.1:9/v1", "api_key": "sk-test-1234567890",
    })
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def test_route_key_normalizes_protocol_family_and_cli() -> None:
    assert route_key("openai_chat", "gpt-4.1-mini") == "openai:gpt-4.1-mini"
    assert route_key("anthropic_messages", "claude-sonnet-4") == "anthropic:claude-sonnet-4"
    assert route_key("openai_chat", "claude-code", kind="cli") == "cli:claude-code"


def test_strict_mode_rejects_unknown_route(monkeypatch) -> None:
    monkeypatch.setattr(settings, "model_allowlist_strict", True)
    assert guard_route("openai_chat", "gpt-4.1-mini") == "openai:gpt-4.1-mini"
    with pytest.raises(RouteNotAllowedError) as caught:
        guard_route("openai_chat", "gpt-5")
    assert caught.value.detail()["code"] == "E_ROUTE_NOT_ALLOWED"


def test_create_model_returns_403_outside_allowlist(monkeypatch) -> None:
    init_db()
    monkeypatch.setattr(settings, "model_allowlist_strict", True)
    with TestClient(app) as client:
        provider_id = _provider(client, "白名单-建模型")
        denied = client.post("/api/models", json={
            "provider_id": provider_id, "model_name": "gpt-5", "kind": "http",
        })
        assert denied.status_code == 403, denied.text
        assert denied.json()["detail"]["code"] == "E_ROUTE_NOT_ALLOWED"

        allowed = client.post("/api/models", json={
            "provider_id": provider_id, "model_name": "gpt-4.1-mini", "kind": "http",
        })
        assert allowed.status_code in (200, 201), allowed.text
        assert allowed.json()["kind"] == "http"


def test_connection_test_returns_403_for_existing_row(monkeypatch) -> None:
    """旧库里已有、之后才收紧的模型：连通性测试也要拦。"""
    init_db()
    monkeypatch.setattr(settings, "model_allowlist_strict", True)
    with TestClient(app) as client:
        provider_id = _provider(client, "白名单-测试连接")
        with session_scope() as s:
            row = ModelEntry(provider_id=provider_id, model_name="gpt-5", kind="http")
            s.add(row)
            s.flush()
            model_id = row.id
        denied = client.post(f"/api/providers/{provider_id}/test?model_id={model_id}")
        assert denied.status_code == 403, denied.text
        assert denied.json()["detail"]["route"] == "openai:gpt-5"


def test_adapter_for_rejects_route_at_runtime(monkeypatch) -> None:
    monkeypatch.setattr(settings, "model_allowlist_strict", True)
    provider = ProviderInfo(id=1, name="p", protocol="openai_chat",
                            base_url="http://127.0.0.1:9/v1")
    model = ModelInfo(id=1, provider_id=1, model_name="gpt-5", display_name="gpt-5",
                      provider=provider)
    with pytest.raises(RouteNotAllowedError):
        pool.adapter_for(model)
