"""中断续跑（03 R5）：恢复流程算断点、新 attempt 重放 ok 条目并跳过已完成步骤。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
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
from app.toolkit.registry import ToolOutcome

_MODEL = dict(model_name="m", display_name="M", context_window=1200,
              max_output_tokens=256, cap_tools=True, id=None)

_BACKEND_DIR = Path(__file__).resolve().parents[1]
# 本文件既是被 pytest 收集的用例，也是子进程入口：带这两个标记时只跑真进程角色。
_FLAG_RUN = "--resume-kill-run"
_FLAG_RESUME = "--resume-kill-resume"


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


def test_incomplete_tool_batch_is_carried_as_pending(monkeypatch) -> None:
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

    # 整批不直接进上下文（c2 缺结果会违反工具协议），但作为待补完批次交给新 attempt：
    # c1 的 ok 结果复用，只有 c2 需要执行。
    ctx = load_resume_context(node_id, current)
    assert ctx is not None
    assert ctx.messages == []
    assert ctx.pending is not None
    assert ctx.pending.step == 1
    assert set(ctx.pending.results) == {"c1"}
    assert (ctx.resumed_from_step, ctx.next_step) == (1, 2)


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
                          token_extra=None, plane=None):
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


class _RecordingToolbox:
    """只记录被执行的工具调用，用来验证续跑不会重做已 ok 的调用。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def schemas(self) -> list[dict]:
        return [{"name": "read_file"}, {"name": "write_file"}]

    async def execute(self, name, args):
        self.calls.append((name, args))
        return ToolOutcome(f"{name} 已执行", False)


def test_run_agent_reuses_ok_tool_results_in_partial_batch(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    monkeypatch.setattr(settings, "resume_from_journal", True)
    node_id, source = _run("resume-h")
    _item(node_id, source, 1, "assistant_tool_calls", 1,
          tool_calls=[{"id": "c1", "name": "read_file", "args": {"path": "a.txt"}},
                      {"id": "c2", "name": "write_file",
                       "args": {"path": "b.txt", "content": "x"}}])
    _item(node_id, source, 1, "tool_result", 2, role="tool", content="旧结果",
          tool_call_id="c1", name="read_file")
    with session_scope() as s:
        s.get(NodeAttempt, source).status = "failed"
    current = _attempt(node_id, 2, "running")
    seen: list[list[LlmMessage]] = []
    _install_fake_stream(monkeypatch, seen)
    box = _RecordingToolbox()

    result = asyncio.run(run_agent(
        run_id="resume-h", node_id=node_id, attempt_id=current,
        model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="继续做",
        toolbox=box, max_steps=6, quiet=True))

    # 已 ok 的 c1 复用 journal 结果，不重新执行；只补缺结果的 c2。
    assert [name for name, _ in box.calls] == ["write_file"]
    assert [m.role for m in seen[0]] == [
        "system", "user", "assistant", "tool", "tool", "user"]
    assert seen[0][2].tool_calls[1].id == "c2"
    assert seen[0][3].content == "旧结果"
    assert seen[0][4].content == "write_file 已执行"
    assert result.steps == 2                   # 批次补完后从第 2 步继续
    kinds = [(row.kind, row.status) for row in _items(current)]
    assert kinds[:3] == [("assistant_tool_calls", "ok"), ("tool_result", "ok"),
                         ("tool_result", "ok")]
    assert ("finish", "ok") in kinds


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


class _KillProbeToolbox:
    """真跑 agent 循环的子进程用：记录实际执行的工具调用（续跑不应重做已完成步骤）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def schemas(self) -> list[dict]:
        return [{"name": "read_file"}]

    async def execute(self, name, args):
        self.calls.append((name, args))
        return ToolOutcome(f"读 {args.get('path')}", False)


def _kill_child_run(run_id: str) -> None:
    """子进程一：真 ``run_agent`` 写 journal 到第 6 步，第 7 次请求模型前停住等硬杀。"""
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
        node_id, attempt_id = node.id, attempt.id

    calls = {"n": 0}

    async def fake_stream(model, messages, schemas, params, *, run_id, node_id,
                          token_extra=None, plane=None):
        calls["n"] += 1
        if calls["n"] > 6:                  # 第 6 步已落库；活着等父进程 kill -9
            while True:
                await asyncio.sleep(3600)
        step = calls["n"]
        return LlmMessage(role="assistant", content=f"第 {step} 步",
                          tool_calls=[ToolCall(id=f"c{step}", name="read_file",
                                               args={"path": f"{step}.txt"})]), Usage(
            input_tokens=1, output_tokens=1)

    agent_loop._call_stream = fake_stream
    asyncio.run(run_agent(
        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
        model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="开始",
        toolbox=_KillProbeToolbox(), max_steps=12, quiet=True))


def _kill_child_resume(run_id: str, out_path: str) -> None:
    """子进程二：模拟重启——新解释器重新打开库，走启动恢复路径，再续跑 attempt 2。"""
    init_db()

    def no_start(_run_id: str) -> None:
        """调度拉起不在本验收范围；这里只验恢复算断点与续跑上下文重建。"""

    orchestrator.start = no_start
    asyncio.run(Orchestrator.recover(orchestrator))
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id).one()
        attempt = NodeAttempt(node_id=node.id, attempt_no=2, status="running")
        s.add(attempt)
        s.flush()
        node_id, attempt_id = node.id, attempt.id

    seen: dict = {}
    box = _KillProbeToolbox()

    async def fake_stream(model, messages, schemas, params, *, run_id, node_id,
                          token_extra=None, plane=None):
        seen["roles"] = [m.role for m in messages]
        seen["notice"] = messages[-1].content
        return LlmMessage(role="assistant", content="收尾"), Usage(
            input_tokens=1, output_tokens=1)

    agent_loop._call_stream = fake_stream
    result = asyncio.run(run_agent(
        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
        model=SimpleNamespace(**_MODEL), system_prompt="系统", user_prompt="继续",
        toolbox=box, max_steps=12, quiet=True))
    Path(out_path).write_text(
        json.dumps({"steps": result.steps, "tool_calls": box.calls, **seen},
                   ensure_ascii=False),
        encoding="utf-8")


def _has_step_six_tool_result(run_id: str) -> bool:
    with session_scope() as s:
        return (
            s.query(Message.id)
            .join(Node, Node.id == Message.node_id)
            .filter(Node.run_id == run_id,
                    Message.item_key.like("6:tool_result:%"))
            .first() is not None
        )


def _wait_for_step_six(run_id: str, writer: subprocess.Popen[str],
                       timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _has_step_six_tool_result(run_id):
            return
        if writer.poll() is not None:
            output, _ = writer.communicate(timeout=10)
            raise AssertionError(
                f"写 journal 的子进程提前退出（{writer.returncode}）：{output}")
        time.sleep(0.05)
    raise AssertionError("等待子进程把第 6 步写进 journal 超时")


def test_real_kill9_then_restart_resumes_from_step_six(tmp_path: Path) -> None:
    """A5 的真实进程半段：硬杀写者后，新进程恢复出的断点是第 6 步且不重做已完成步骤。

    与进程内 ``Orchestrator.recover`` 单测的区别：写 journal 的是独立解释器里的真
    ``run_agent``，父用例在 journal 写到第 6 步后 ``Popen.kill()``（Windows
    TerminateProcess / POSIX SIGKILL，即 kill -9）；恢复与续跑也发生在另一个全新进程。
    """
    run_id = "kill-resume"
    init_db()          # 父进程轮询 journal 前先把表建好；子进程的 init_db 是幂等的。
    env = {**os.environ, "AM_JOURNAL_V2": "1", "AM_RESUME_FROM_JOURNAL": "1"}
    python_path = [str(_BACKEND_DIR)]
    if os.environ.get("PYTHONPATH"):
        python_path.append(os.environ["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(python_path)
    script = str(Path(__file__).resolve())
    out_path = tmp_path / "resume.json"
    writer = subprocess.Popen(
        [sys.executable, "-X", "utf8", script, _FLAG_RUN, run_id],
        cwd=str(_BACKEND_DIR), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    try:
        _wait_for_step_six(run_id, writer)
        writer.kill()
        writer.communicate(timeout=30)
        assert writer.returncode != 0, writer.returncode

        resumed = subprocess.run(
            [sys.executable, "-X", "utf8", script, _FLAG_RESUME, run_id, str(out_path)],
            cwd=str(_BACKEND_DIR), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, check=False)
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr

        with session_scope() as s:
            node = s.query(Node).filter(Node.run_id == run_id).one()
            source = (
                s.query(NodeAttempt)
                .filter(NodeAttempt.node_id == node.id, NodeAttempt.attempt_no == 1)
                .one()
            )
            assert source.status == "failed"
            assert node.status == "pending"
            rows = (
                s.query(Message)
                .filter(Message.attempt_id == source.id)
                .order_by(Message.seq.asc(), Message.id.asc())
                .all()
            )
            assert [row.status for row in rows] == ["ok"] * 12
            assert {row.item_key.split(":", 1)[0] for row in rows} == {
                str(step) for step in range(1, 7)}
            second = (
                s.query(NodeAttempt)
                .filter(NodeAttempt.node_id == node.id, NodeAttempt.attempt_no == 2)
                .one()
            )
            second_rows = (
                s.query(Message)
                .filter(Message.attempt_id == second.id)
                .order_by(Message.seq.asc(), Message.id.asc())
                .all()
            )
            assert [(row.kind, row.status) for row in second_rows] == [
                ("retry_notice", "ok"), ("assistant_text", "ok"), ("finish", "ok")]

        events = [e for e in load_events(run_id) if e["type"] == "run_resumed"]
        assert [e["payload"] for e in events] == [{
            "resumed_from_step": 6, "replayed_items": 12,
            "dropped_items": 0, "attempt_no": 2,
        }]

        payload = json.loads(out_path.read_text(encoding="utf-8"))
        assert payload["steps"] == 7                 # attempt 2 从第 7 步开始，前 6 步不重做
        assert payload["tool_calls"] == []           # 已完成步骤的工具调用一个都没再执行
        assert payload["roles"] == ["system", "user"] + ["assistant", "tool"] * 6 + ["user"]
        assert "从第 6 步续跑" in payload["notice"]
    finally:
        if writer.poll() is None:
            writer.kill()
            writer.communicate(timeout=30)
        # 本用例把共享测试库里的运行留在 running；收尾置终态，避免后续 recover 再拉起它。
        with session_scope() as s:
            row = s.get(Run, run_id)
            if row is not None:
                row.status = "stopped"


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == _FLAG_RUN:
        _kill_child_run(sys.argv[2])
    elif len(sys.argv) >= 4 and sys.argv[1] == _FLAG_RESUME:
        _kill_child_resume(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"未知入口：{sys.argv[1:]}")
