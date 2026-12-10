"""条目级 journal（03 R4）：确定性条目键、kind 映射、状态矩阵与默认关的旧语义。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Message, Node, NodeAttempt, Run, Workflow
from app.db.models.runs import (
    JOURNAL_KINDS,
    JOURNAL_STATUSES,
    journal_can_transition,
    journal_transition,
)
from app.engine.agent_loop import _item_key, _save_message
from app.engine.orchestrator.resume import plan_recovery_resume
from app.engine.templates import seed_defaults


def _setup(run_id: str) -> tuple[int, int]:
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running",
                  budget_tokens=10_000_000))
        s.flush()
        node = Node(node_key="dev_j", type="AGENT", name="dev", run_id=run_id,
                    status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return node.id, attempt.id


def _rows(attempt_id: int) -> list[SimpleNamespace]:
    with session_scope() as s:
        rows = (
            s.query(Message)
            .filter(Message.attempt_id == attempt_id)
            .order_by(Message.seq.asc(), Message.id.asc())
            .all()
        )
        return [
            SimpleNamespace(item_key=row.item_key, kind=row.kind, status=row.status,
                            seq=row.seq, content_json=dict(row.content_json or {}))
            for row in rows
        ]


def test_journal_kind_and_status_sets_are_closed() -> None:
    assert len(JOURNAL_KINDS) == 13
    assert len(set(JOURNAL_KINDS)) == 13
    assert len(JOURNAL_STATUSES) == 7
    assert len(set(JOURNAL_STATUSES)) == 7


def test_status_transition_matrix_rejects_terminal_escape() -> None:
    assert journal_can_transition("pending", "running")
    assert journal_can_transition("pending", "abandoned")
    assert journal_can_transition("running", "ok")
    assert journal_can_transition("error", "superseded")
    assert journal_can_transition("ok", "superseded")
    # 只有 ok 能走向 superseded；三个终态不再迁出。
    assert not journal_can_transition("ok", "running")
    assert not journal_can_transition("superseded", "ok")
    assert not journal_can_transition("abandoned", "running")
    assert not journal_can_transition("skipped", "ok")
    assert not journal_can_transition("unknown", "ok")
    # 原地不动永远允许。
    assert journal_can_transition("running", "running")


def test_transition_guard_raises_on_illegal_move() -> None:
    assert journal_transition("running", "ok") == "ok"
    assert journal_transition("pending", "abandoned") == "abandoned"
    with pytest.raises(ValueError):
        journal_transition("superseded", "ok")
    with pytest.raises(ValueError):
        journal_transition("running", "superseded")


def test_save_message_goes_through_transition_guard(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    node_id, attempt_id = _setup("journal-guard-write")
    calls = []

    def guard(source: str, target: str) -> str:
        calls.append((source, target))
        raise ValueError("blocked")

    monkeypatch.setattr("app.engine.agent_loop.journal_transition", guard)
    with pytest.raises(ValueError, match="blocked"):
        _save_message(node_id, attempt_id, "assistant", "完成", step=1)
    assert calls == [("running", "ok")]


def test_recovery_abandon_goes_through_transition_guard(monkeypatch) -> None:
    node_id, attempt_id = _setup("journal-guard-abandon")
    with session_scope() as s:
        s.add(Message(node_id=node_id, attempt_id=attempt_id, role="assistant",
                      content_json={"content": "已记录"}, item_key="1:assistant_text:d",
                      kind="assistant_text", status="ok", seq=1))
        s.add(Message(node_id=node_id, attempt_id=attempt_id, role="assistant",
                      content_json={"content": "未完成"}, item_key="2:assistant_text:h",
                      kind="assistant_text", status="running", seq=2))
    calls = []

    def guard(source: str, target: str) -> str:
        calls.append((source, target))
        return target

    monkeypatch.setattr("app.engine.orchestrator.resume.journal_transition", guard)
    with session_scope() as s:
        point = plan_recovery_resume(s, s.get(NodeAttempt, attempt_id))
    assert point is not None
    assert calls == [("running", "abandoned")]


def test_item_key_is_stable_and_keeps_tool_calls_apart() -> None:
    assert _item_key(3, "tool_result", "call-1", "输出") == \
        _item_key(3, "tool_result", "call-1", "另一段输出")
    assert _item_key(3, "tool_result", "call-1", "") != \
        _item_key(3, "tool_result", "call-2", "")
    assert _item_key(2, "assistant_text", None, "同一段") == \
        _item_key(2, "assistant_text", None, "同一段")


def test_same_item_key_is_written_once(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    node_id, attempt_id = _setup("journal-a")

    for _ in range(3):
        _save_message(node_id, attempt_id, "assistant", "完成", step=1)

    rows = _rows(attempt_id)
    assert len(rows) == 1
    assert rows[0].item_key == _item_key(1, "assistant_text", None, "完成")
    assert (rows[0].kind, rows[0].status, rows[0].seq) == ("assistant_text", "ok", 1)


def test_journal_records_kind_seq_and_tool_identity(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", True)
    node_id, attempt_id = _setup("journal-b")

    _save_message(node_id, attempt_id, "assistant", "",
                  [{"id": "c1", "name": "read_file", "args": {"path": "a.txt"}}], step=1)
    _save_message(node_id, attempt_id, "tool", "内容", tool_call_id="c1",
                  step=1, name="read_file")
    _save_message(node_id, attempt_id, "assistant", "总结", step=2, kind="finish")

    rows = _rows(attempt_id)
    assert [(r.kind, r.seq) for r in rows] == [
        ("assistant_tool_calls", 1), ("tool_result", 2), ("finish", 3)]
    assert rows[1].content_json["name"] == "read_file"
    assert rows[1].content_json["tool_call_id"] == "c1"


def test_journal_off_keeps_legacy_write_semantics(monkeypatch) -> None:
    monkeypatch.setattr(settings, "journal_v2", False)
    node_id, attempt_id = _setup("journal-c")

    _save_message(node_id, attempt_id, "assistant", "完成", step=1)
    _save_message(node_id, attempt_id, "assistant", "完成", step=1)

    rows = _rows(attempt_id)
    assert len(rows) == 2
    assert [(r.item_key, r.kind, r.status, r.seq) for r in rows] == [
        ("", "assistant_text", "ok", 0), ("", "assistant_text", "ok", 0)]


def test_journal_indexes_exist_after_init() -> None:
    init_db()
    with session_scope() as s:
        names = {
            row[0]
            for row in s.execute(text(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='messages'"
            ))
        }
    assert {"ux_messages_item", "ix_messages_node_seq"} <= names
