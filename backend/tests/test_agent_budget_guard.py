"""工具循环的看护：连续只读不写、步数将尽时插一句提醒。

背景是 dev_T3：三次尝试把 16 步全用在 read_file（18/19/19 次）与 run_command 上，
write_file 0、finish 0，最后以「超过最大步数」转人工。系统提示与模板改了之后，
循环本身也要能在"已经在空转"时点一句，而不是等步数耗尽。

同时钉住重试反馈里的行为统计：每次尝试都是干净上下文，模型只能从 feedback 看到
上一次"读了 19 次、写了 0 次"。
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.artifacts.store import workspace_dir
from app.db.base import init_db, session_scope
from app.db.models import Message, Node, NodeAttempt, Run, Workflow
from app.engine import agent_loop
from app.engine.agent_loop import AgentExceededError, run_agent
from app.engine.orchestrator.failures import _behaviour_hint
from app.llm.types import Message as LlmMessage
from app.llm.types import ToolCall, Usage
from app.toolkit.registry import Toolbox

_MODEL = dict(model_name="m", display_name="M", context_window=8000,
              max_output_tokens=512, cap_tools=True, id=None)


def _setup(run_id: str) -> tuple[int, int]:
    init_db()
    with session_scope() as s:
        workflow = s.query(Workflow).order_by(Workflow.id).first()
        if workflow is None:
            workflow = Workflow(template_key="sdlc_v1", name="测试流程", definition_json={})
            s.add(workflow)
            s.flush()
        s.add(Run(id=run_id, workflow_id=workflow.id, status="running",
                  budget_tokens=10_000_000))
        s.flush()
        node = Node(node_key="dev_x", type="AGENT", name="dev", run_id=run_id, status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return node.id, attempt.id


def _install(monkeypatch, seen: list[list[str]], *, tool: str = "list_files") -> None:
    """每次请求都调同一个工具（默认只读），并把当时的消息文本留下来。"""

    async def fake_stream(model, messages, schemas, params, *, run_id, node_id,
                           token_extra=None):
        seen.append([m.content or "" for m in messages])
        return (
            LlmMessage(role="assistant", content="",
                       tool_calls=[ToolCall(id=f"c{len(seen)}", name=tool, args={})]),
            Usage(input_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(agent_loop, "_call_stream", fake_stream)


def _texts(seen: list[list[str]]) -> str:
    return "\n".join("\n".join(messages) for messages in seen)


def test_read_only_streak_gets_a_behaviour_nudge(monkeypatch) -> None:
    run_id = f"guard-{uuid.uuid4().hex[:8]}"
    node_id, attempt_id = _setup(run_id)
    seen: list[list[str]] = []
    _install(monkeypatch, seen, tool="read_file")

    with pytest.raises(AgentExceededError):
        asyncio.run(run_agent(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id,
            model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="干活",
            toolbox=Toolbox(workspace_dir(run_id), allow_shell=False),
            max_steps=8, quiet=True))

    text = _texts(seen)
    assert "行为提醒" in text
    assert "只读" in text and "write_file" in text


def test_budget_nudge_fires_before_the_last_steps(monkeypatch) -> None:
    run_id = f"guard-{uuid.uuid4().hex[:8]}"
    node_id, attempt_id = _setup(run_id)
    seen: list[list[str]] = []
    _install(monkeypatch, seen, tool="write_file")   # 有写入，不触发只读提醒

    with pytest.raises(AgentExceededError):
        asyncio.run(run_agent(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id,
            model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="干活",
            toolbox=Toolbox(workspace_dir(run_id), allow_shell=False),
            max_steps=6, quiet=True))

    text = _texts(seen)
    assert "预算提醒" in text
    assert "finish" in text


def test_short_roles_are_not_nudged(monkeypatch) -> None:
    """评审只有 2 步、交付只有 3 步：那是正常的两三步活，不该被提醒刷屏。"""
    run_id = f"guard-{uuid.uuid4().hex[:8]}"
    node_id, attempt_id = _setup(run_id)
    seen: list[list[str]] = []
    _install(monkeypatch, seen, tool="read_file")

    with pytest.raises(AgentExceededError):
        asyncio.run(run_agent(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id,
            model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="评审",
            toolbox=Toolbox(workspace_dir(run_id), allow_shell=False),
            max_steps=3, quiet=True))

    text = _texts(seen)
    assert "行为提醒" not in text
    assert "预算提醒" not in text


def test_meeting_calls_keep_their_own_message_list(monkeypatch) -> None:
    """会议自带 extra_messages：往里插提醒会打乱冻结区前缀，提醒必须让位。"""
    run_id = f"guard-{uuid.uuid4().hex[:8]}"
    node_id, attempt_id = _setup(run_id)
    seen: list[list[str]] = []
    _install(monkeypatch, seen, tool="read_file")

    with pytest.raises(AgentExceededError):
        asyncio.run(run_agent(
            run_id=run_id, node_id=node_id, attempt_id=attempt_id,
            model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="会议",
            toolbox=Toolbox(workspace_dir(run_id), allow_shell=False),
            max_steps=8, quiet=True,
            extra_messages=[LlmMessage(role="user", content="议程")]))

    text = _texts(seen)
    assert "行为提醒" not in text
    assert "预算提醒" not in text


def test_behaviour_hint_reports_a_read_heavy_attempt() -> None:
    """重试反馈要能把"读了 3 次、写了 0 次、没 finish"直接说给下一次听。"""
    run_id = f"guard-{uuid.uuid4().hex[:8]}"
    node_id, attempt_id = _setup(run_id)
    calls = [
        {"id": "c1", "name": "read_file", "args": {"path": "a.py"}},
        {"id": "c2", "name": "read_file", "args": {"path": "b.py"}},
        {"id": "c3", "name": "read_file", "args": {"path": "c.py"}},
        {"id": "c4", "name": "run_command", "args": {"command": "ls"}},
    ]
    with session_scope() as s:
        s.add(Message(node_id=node_id, attempt_id=attempt_id, role="assistant",
                      content_json={"content": "", "tool_calls": calls}))
        s.add(Message(node_id=node_id, attempt_id=attempt_id, role="tool",
                      content_json={"content": "输出", "tool_calls": [], "tool_call_id": "c1"}))
        s.flush()

    hint = _behaviour_hint(attempt_id)

    assert "read_file×3" in hint
    assert "一个文件都没写" in hint
    assert "finish" in hint
