"""``AM_BUDGET_USD`` 端到端：真实 run/node/attempt 走 ``run_agent``，美元轨开关决定是否开门。

``test_budget_usd.py`` 在进程内直接调 ``add_attempt_usage`` / ``consume_run_budget``；
``e2e_demo.py`` 的 mock 供应商没有单价，所以灰度矩阵 S18 一直把美元轨标成
「不覆盖（mock 走 HTTP）」——开启开关后从真实模型回包累加美元、再触发硬门的这条
路径没有端到端用例。

这里补上这一层：模型条目带真实单价落库，``run_agent`` 向本地 mock 端点发一次真实
HTTP 请求拿到 usage。开关为 ``1`` 且 ``runs.budget_usd > 0`` 时，超限抛
``BudgetExtensionRequiredError``（调度器据此开 ``budget_extension`` 门）；开关为
``0`` 时同一条路由、同一份用量照常跑完，只记账不拦门。
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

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
from app.engine.usage import BudgetExtensionRequiredError, run_usage
from app.llm.pool import pool

HTTP_REPLY = "budget-usd-http-ok"
PROMPT = "用一句话证明美元预算开关生效"
PRICE_IN = 1_000_000.0   # 每百万 token 100 万美元：5 个输入 token 就是 5 美元
BUDGET_USD = 0.01


class _ChatHandler(BaseHTTPRequestHandler):
    """最小 OpenAI 兼容端点：流式回一条 completion，并在最后一帧带上 usage。"""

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


def _setup(base_url: str) -> tuple[str, int, int, int]:
    init_db()
    seed_defaults()
    with session_scope() as s:
        provider = ProviderConfig(name=f"budget-usd-e2e-{new_run_id()}", protocol="openai_chat",
                                  base_url=base_url, timeout_s=10)
        s.add(provider)
        s.flush()
        model = ModelEntry(provider_id=provider.id, model_name="budget-e2e",
                           price_in=PRICE_IN, price_out=0.0)
        s.add(model)
        workflow = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  budget_tokens=1_000_000, budget_usd=BUDGET_USD)
        s.add(run)
        s.flush()
        node = Node(node_key="dev_budget_usd", type="AGENT", name="budget usd",
                    run_id=run.id, status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return run.id, node.id, attempt.id, model.id


def _call(run_id: str, node_id: int, attempt_id: int, model_id: int) -> str:
    result = asyncio.run(run_agent(
        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
        model=pool.load_model(model_id),
        system_prompt="你是测试角色。", user_prompt=PROMPT, toolbox=None,
        max_steps=1, quiet=True,
    ))
    return result.content


def test_budget_usd_on_raises_extension_after_real_http_usage(
        monkeypatch, http_provider) -> None:
    """``AM_BUDGET_USD=1``：真实 HTTP 回包累加出 5 美元，超 0.01 上限即抛扩展异常。"""
    monkeypatch.setattr(settings, "budget_usd_enabled", True)
    monkeypatch.setattr(settings, "model_allowlist_strict", False)
    run_id, node_id, attempt_id, model_id = _setup(http_provider)

    with pytest.raises(BudgetExtensionRequiredError) as caught:
        _call(run_id, node_id, attempt_id, model_id)

    payload = caught.value.payload
    assert payload["used_usd"] == pytest.approx(5.0)
    assert payload["limit_usd"] == pytest.approx(BUDGET_USD)
    # 硬门在真实回包之后触发：供应商 HTTP 确实被访问过，不是进程内假用量。
    assert _ChatHandler.paths == ["/v1/chat/completions"]
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert (row.tokens_in, row.tokens_out) == (5, 3)
        assert row.usd == pytest.approx(5.0)


def test_budget_usd_off_accepts_same_usage_without_extension(
        monkeypatch, http_provider) -> None:
    """``AM_BUDGET_USD=0``：同路由同用量跑完，美元照记但不开门。"""
    monkeypatch.setattr(settings, "budget_usd_enabled", False)
    monkeypatch.setattr(settings, "model_allowlist_strict", False)
    run_id, node_id, attempt_id, model_id = _setup(http_provider)

    assert _call(run_id, node_id, attempt_id, model_id) == HTTP_REPLY

    assert _ChatHandler.paths == ["/v1/chat/completions"]
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert (row.tokens_in, row.tokens_out) == (5, 3)
        assert row.usd == pytest.approx(5.0)
    usage = run_usage(run_id)
    assert usage["used_usd"] == pytest.approx(5.0)
    assert usage["usd_enabled"] is False
