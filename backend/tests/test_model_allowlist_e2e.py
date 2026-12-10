"""``AM_MODEL_ALLOWLIST_STRICT`` 端到端：严格模式三处拒绝 / 关闭时同一路由真跑 HTTP。

``test_model_allowlist.py`` 在进程内直接调 ``guard_route`` / ``adapter_for``；
``e2e_demo.py`` 的 mock 供应商本来就在白名单里，所以灰度矩阵 S18 一直把白名单标成
「不覆盖（mock 走 HTTP）」——严格模式的拦截路径没有一条端到端路径真正触发。

这里补上这一层：真实的 ProviderConfig / ModelEntry 落库，走 FastAPI 建模型与连通性测试，
再用 ``run_agent`` 真跑一次尝试。开关为 ``1`` 时三处都在发请求前拒绝；开关为 ``0`` 时
同一条白名单外路由可以建模型，并向本地 mock 端点发真实 HTTP 请求拿到回包。
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import (
    ModelEntry,
    Node,
    NodeAttempt,
    ProviderConfig,
    Run,
    Workflow,
    new_run_id,
)
from app.engine.agent_loop import run_agent
from app.engine.templates import seed_defaults
from app.llm.pool import pool
from app.llm.routing import RouteNotAllowedError
from app.main import app

OUTSIDE = "gpt-5-allowlist-e2e"
HTTP_REPLY = "allowlist-http-ok"
PROMPT = "用一句话证明白名单开关生效"


class _ChatHandler(BaseHTTPRequestHandler):
    """最小 OpenAI 兼容端点：只回一条 completion，并记录被请求的路径。"""

    paths: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        self.__class__.paths.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
        if payload.get("stream"):
            frames = [
                {"choices": [{"index": 0, "delta": {"content": HTTP_REPLY},
                              "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": usage},
            ]
            body = "".join(f"data: {json.dumps(item)}\n\n" for item in frames)
            body += "data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            body = json.dumps({
                "id": "mock-1",
                "object": "chat.completion",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": HTTP_REPLY},
                    "finish_reason": "stop",
                }],
                "usage": usage,
            })
            content_type = "application/json"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def http_provider():
    _ChatHandler.paths = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _seed_provider(base_url: str) -> int:
    init_db()
    seed_defaults()
    with session_scope() as s:
        provider = ProviderConfig(name=f"allowlist-e2e-{new_run_id()}", protocol="openai_chat",
                                  base_url=base_url, timeout_s=10)
        s.add(provider)
        s.flush()
        return provider.id


def _seed_legacy_model(provider_id: int) -> int:
    """旧库里已有、之后才收紧的模型行：建模型 API 拦不住它，只能靠运行期白名单。"""
    with session_scope() as s:
        row = ModelEntry(provider_id=provider_id, model_name=OUTSIDE, kind="http")
        s.add(row)
        s.flush()
        return row.id


def _make_run() -> tuple[str, int, int]:
    with session_scope() as s:
        workflow = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  budget_tokens=1_000_000)
        s.add(run)
        s.flush()
        node = Node(node_key="dev_allowlist", type="AGENT", name="allowlist route",
                    run_id=run.id, status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return run.id, node.id, attempt.id


def _call(run_id: str, node_id: int, attempt_id: int, model_id: int) -> str:
    result = asyncio.run(run_agent(
        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
        model=pool.load_model(model_id),
        system_prompt="你是测试角色。", user_prompt=PROMPT, toolbox=None,
        max_steps=1, quiet=True,
    ))
    return result.content


def test_strict_on_rejects_outside_route_at_all_entry_points(
        monkeypatch, http_provider) -> None:
    """``AM_MODEL_ALLOWLIST_STRICT=1``：建模型 / 连通性测试 / 运行期三处都拒绝。"""
    monkeypatch.setattr(settings, "model_allowlist_strict", True)
    provider_id = _seed_provider(http_provider)
    legacy_model_id = _seed_legacy_model(provider_id)

    with TestClient(app) as client:
        denied = client.post("/api/models", json={
            "provider_id": provider_id, "model_name": OUTSIDE, "kind": "http",
        })
        assert denied.status_code == 403, denied.text
        assert denied.json()["detail"]["code"] == "E_ROUTE_NOT_ALLOWED"
        assert denied.json()["detail"]["route"] == f"openai:{OUTSIDE}"

        tested = client.post(
            f"/api/providers/{provider_id}/test?model_id={legacy_model_id}")
        assert tested.status_code == 403, tested.text
        assert tested.json()["detail"]["route"] == f"openai:{OUTSIDE}"

    run_id, node_id, attempt_id = _make_run()
    with pytest.raises(RouteNotAllowedError):
        _call(run_id, node_id, attempt_id, legacy_model_id)
    assert not _ChatHandler.paths, "严格模式在发请求前就该拒绝，不该访问供应商 HTTP"


def test_strict_off_lets_outside_route_run_over_http(
        monkeypatch, http_provider) -> None:
    """``AM_MODEL_ALLOWLIST_STRICT=0``：同一白名单外路由可建模型，并经真实 HTTP 跑完。"""
    monkeypatch.setattr(settings, "model_allowlist_strict", False)
    provider_id = _seed_provider(http_provider)

    with TestClient(app) as client:
        created = client.post("/api/models", json={
            "provider_id": provider_id, "model_name": OUTSIDE, "kind": "http",
        })
        assert created.status_code == 201, created.text
        model_id = created.json()["id"]

    run_id, node_id, attempt_id = _make_run()
    assert _call(run_id, node_id, attempt_id, model_id) == HTTP_REPLY
    assert _ChatHandler.paths == ["/v1/chat/completions"]
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert (row.tokens_in, row.tokens_out) == (5, 3)
