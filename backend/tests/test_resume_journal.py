"""中断续跑（03 R5）：恢复流程算断点、新 attempt 重放 ok 条目并跳过已完成步骤。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Message, Node, NodeAttempt, Run, Workflow
from app.engine import agent_loop
from app.engine.agent_loop import run_agent
from app.engine.events import load_events
from app.engine.orchestrator import Orchestrator, orchestrator
from app.engine.orchestrator.resume import load_resume_context
from app.engine.templates import seed_defaults
from app.llm.types import Message as LlmMessage
from app.llm.types import ToolCall, Usage

_MODEL = dict(model_name="m", display_name="M", context_window=1200,
              max_output_tokens=256, cap_tools=True, id=None)


def _run(run_id: str) -> tuple[int, int]:
    """建一个运行、一个 running 节点与它的第 1 次 attempt。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running",
                  budget_tokens=10_000_000))
        s.flush()
        node = Node(node_key="collect", type="AGENT", name="collect", run_id=run_id,
                    status="running", order_index=0)
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return node.id, attempt.id


def _attempt(node_id: int, attempt_no: int, status: str) -> int:
    with session_scope() as s:
        row = NodeAttempt(node_id=node_id, attempt_no=attempt_no, status=status)
        s.add(row)
        s.flush()
        return row.id


def _item(node_id: int, attempt_id: int, step: int, kind: str, seq: int, *,
          status: str = "ok", role: str = "assistant", content: str = "",
          tool_calls: list | None = None, tool_call_id: str | None = None,
          name: str | None = None) -> None:
    with session_scope() as s:
        s.add(Message(
            node_id=node_id, attempt_id=attempt_id, role=role,
            content_json={"content": content, "tool_calls": tool_calls or [],
                          "tool_call_id": tool_call_id, "name": name},
            item_key=f"{step}:{kind}:{seq}", kind=kind, status=status, seq=seq,
        ))


def _items(attempt_id: int) -> list[SimpleNamespace]:
    with session_scope() as s:
        rows = (
            s.query(Message)
            .filter(Message.attempt_id == attempt_id)
            .order_by(Message.seq.asc(), Message.id.asc())
            .all()
        )
        return [
            SimpleNamespace(kind=row.kind, status=row.status, seq=row.seq,
                            content_json=dict(row.content_json or {}))
            for row in rows
        ]


def _partial_history(node_id: int, attempt_id: int) -> None:
    """第 1 步调了一次工具、第 2 步写正文；第 2 步的工具结果还没回执。"""
    _item(node_id, attempt_id, 1, "assistant_tool_calls", 1,
          content="", tool_calls=[{"id": "c1", "name": "read_file",
                                   "args": {"path": "a.txt"}}])
    _item(node_id, attempt_id, 1, "tool_result", 2, role="tool", content="内容",
          tool_call_id="c1", name="read_file")
    _item(node_id, attempt_id, 2, "assistant_text", 3, content="继续")
    _item(node_id, attempt_id, 2, "tool_result", 4, role="tool", status="running",
          tool_call_id="c2", name="read_file")


def test_recover_emits_run_resumed_and_abandons_open_items(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, attempt_id = _run("resume-a")
    _partial_history(node_id, attempt_id)
    started: list[str] = []
    monkeypatch.setattr(orchestrator, "start", started.append)

    asyncio.run(Orchestrator.recover(orchestrator))

    with session_scope() as s:
        assert s.get(NodeAttempt, attempt_id).status == "failed"
        assert s.get(Node, node_id).status == "pending"
    rows = _items(attempt_id)
    assert [row.status for row in rows] == ["ok", "ok", "ok", "abandoned"]
    events = [e for e in load_events("resume-a") if e["type"] == "run_resumed"]
    assert [e["payload"] for e in events] == [{
        "resumed_from_step": 2, "replayed_items": 3,
        "dropped_items": 1, "attempt_no": 2,
    }]
    assert "resume-a" in started


def test_finished_journal_is_never_resumed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, attempt_id = _run("resume-b")
    _item(node_id, attempt_id, 1, "assistant_text", 1, content="完成")
    _item(node_id, attempt_id, 1, "finish", 2, content="总结")
    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)

    asyncio.run(Orchestrator.recover(orchestrator))

    assert [e for e in load_events("resume-b") if e["type"] == "run_resumed"] == []
    with session_scope() as s:
        assert s.get(NodeAttempt, attempt_id).status == "failed"


def test_load_resume_context_replays_only_ok_items(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, source = _run("resume-c")
    _partial_history(node_id, source)
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    current = _attempt(node_id, 2, "running")

    ctx = load_resume_context(node_id, current)

    assert ctx is not None
    assert (ctx.resumed_from_step, ctx.next_step, ctx.source_attempt_no) == (2, 3, 1)
    assert [m.role for m in ctx.messages] == ["assistant", "tool", "assistant"]
    assert ctx.messages[0].tool_calls == [ToolCall(id="c1", name="read_file",
                                                   args={"path": "a.txt"})]
    assert (ctx.messages[1].tool_call_id, ctx.messages[1].name) == ("c1", "read_file")


def test_incomplete_tool_batch_is_not_replayed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, source = _run("resume-g")
    _item(node_id, source, 1, "assistant_tool_calls", 1,
          tool_calls=[{"id": "c1", "name": "read_file", "args": {}},
                      {"id": "c2", "name": "write_file", "args": {}}])
    _item(node_id, source, 1, "tool_result", 2, role="tool", content="内容",
          tool_call_id="c1", name="read_file")
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    current = _attempt(node_id, 2, "running")

    # c2 没有结果：接进上下文会违反工具协议，整批不重放。
    assert load_resume_context(node_id, current) is None


def test_resume_context_needs_failed_previous_attempt(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, source = _run("resume-d")
    _partial_history(node_id, source)
    current = _attempt(node_id, 2, "running")

    # 上一次是正常 done（不是进程重启判死）时不复用它的历史。
    assert load_resume_context(node_id, current) is None
    monkeypatch.setattr(settings, "resume_from_journal", False)
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    assert load_resume_context(node_id, current) is None


def _install_fake_stream(monkeypatch, seen: list[list[LlmMessage]]) -> None:
    async def fake_stream(model, messages, schemas, params, *, run_id, node_id,
                          token_extra=None):
        seen.append(list(messages))
        return LlmMessage(role="assistant", content="完成"), Usage(
            input_tokens=10, output_tokens=5, cached_tokens=3)

    monkeypatch.setattr(agent_loop, "_call_stream", fake_stream)


def test_run_agent_continues_after_last_journal_step(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, source = _run("resume-e")
    _partial_history(node_id, source)
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    current = _attempt(node_id, 2, "running")
    seen: list[list[LlmMessage]] = []
    _install_fake_stream(monkeypatch, seen)

    result = asyncio.run(run_agent(
        run_id="resume-e", node_id=node_id, attempt_id=current,
        model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="继续做",
        toolbox=None, max_steps=6, quiet=True))

    assert result.steps == 3                   # 第 1、2 步已完成，从第 3 步开始
    assert [m.role for m in seen[0]] == [
        "system", "user", "assistant", "tool", "assistant", "user"]
    assert seen[0][2].tool_calls[0].id == "c1"
    assert "从第 2 步续跑" in seen[0][-1].content
    assert [(row.kind, row.status) for row in _items(current)] == [
        ("retry_notice", "ok"), ("assistant_text", "ok"), ("finish", "ok")]


def test_run_agent_without_resume_switch_starts_at_step_one(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", False)
    node_id, source = _run("resume-f")
    _partial_history(node_id, source)
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    current = _attempt(node_id, 2, "running")
    seen: list[list[LlmMessage]] = []
    _install_fake_stream(monkeypatch, seen)

    result = asyncio.run(run_agent(
        run_id="resume-f", node_id=node_id, attempt_id=current,
        model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="从头来",
        toolbox=None, max_steps=6, quiet=True))

    assert result.steps == 1
    assert [m.role for m in seen[0]] == ["system", "user"]
