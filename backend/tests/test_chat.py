"""单步模型调用（``engine/chat.py``）。

工具循环删掉之后，本仓只剩这一层"调一次模型"：会议发言、评审裁决、文档生成都走它。
这里钉住四件事：请求带上模型自己的输出上限、token 附加字段原样带出、带工具箱的单步调用被拒、
预算耗尽时抛的仍是 ``BudgetExceeded``。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, NodeAttempt, Run, Workflow
from app.engine import chat, usage
from app.engine.templates import seed_defaults
from app.llm.types import GenParams, Message, StreamEvent


class _Adapter:
    def __init__(self) -> None:
        self.params = None

    async def stream(self, messages, schemas, params):
        self.params = params
        yield StreamEvent(kind="text_delta", text="你")
        yield StreamEvent(kind="done", message=Message(role="assistant", content="你"))


@pytest.fixture(autouse=True)
def _db():
    """token 摘要与用量记账都要落库，先把表建起来。"""
    init_db()
    seed_defaults()


def _setup(run_id: str) -> int:
    """事件表的 run_id / node_id 都有外键：备一条运行与一个执行中的节点。"""
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running", budget_tokens=10_000_000))
        s.flush()
        node = Node(node_key="dev_x", type="AGENT", name="dev", run_id=run_id, status="running")
        s.add(node)
        s.flush()
        node_id = node.id
        s.add(NodeAttempt(node_id=node_id, attempt_no=1, status="running"))
    return node_id


def _model(**overrides):
    base = dict(model_name="m", display_name="M", context_window=8000,
                max_output_tokens=256, cap_tools=True, cap_json=True, id=None,
                provider=object())
    base.update(overrides)
    return SimpleNamespace(**base)


def _patches(monkeypatch: pytest.MonkeyPatch, adapter) -> None:
    async def slot(provider):
        return asyncio.Semaphore(1)

    monkeypatch.setattr(chat.pool, "adapter_for", lambda model: adapter)
    monkeypatch.setattr(chat.pool, "slot", slot)


def test_complete_requests_the_model_output_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _Adapter()
    node_id = _setup("chat-a")
    _patches(monkeypatch, adapter)
    monkeypatch.setattr(chat.settings, "stream_tokens", False)

    result = asyncio.run(chat.complete(
        run_id="chat-a", node_id=node_id, attempt_id=1, model=_model(),
        system_prompt="你是助手", user_prompt="你好"))

    assert result.content == "你"
    assert result.steps == 1 and result.stopped_by == "final"
    assert adapter.params.max_tokens == 256          # 模型自己的输出上限，不是 GenParams 缺省值


def test_token_extra_rides_on_streamed_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads: list[dict] = []

    def fake_emit_token(run_id, node_id, text, extra=None):
        payloads.append({"text": text, "extra": extra})

    node_id = _setup("chat-b")
    _patches(monkeypatch, _Adapter())
    monkeypatch.setattr(chat, "emit_token", fake_emit_token)
    monkeypatch.setattr(chat.settings, "stream_tokens", True)

    asyncio.run(chat.call_stream(
        _model(), [Message(role="user", content="你好")], None,
        GenParams(model="m"), run_id="chat-b", node_id=node_id, token_extra={"turn_id": 7}))

    assert payloads == [{"text": "你", "extra": {"turn_id": 7}}]


def test_run_chat_rejects_a_toolbox() -> None:
    """单步调用不给工具：传 toolbox 就是把"问答"和"干活"搞混了。"""
    from app.engine.agent_engine import AgentEngineError, run_chat

    with pytest.raises(AgentEngineError):
        asyncio.run(run_chat(toolbox=object(), model=_model(), run_id="chat-c", node_id=1))


def test_budget_exhausted_still_raises_budget_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    node_id = _setup("chat-d")
    _patches(monkeypatch, _Adapter())

    def blown(run_id, used):
        raise usage.BudgetExceeded("预算用完了")

    monkeypatch.setattr(chat, "consume_run_budget", blown)

    with pytest.raises(usage.BudgetExceeded):
        asyncio.run(chat.complete(
            run_id="chat-d", node_id=node_id, attempt_id=1, model=_model(),
            system_prompt="s", user_prompt="u"))
