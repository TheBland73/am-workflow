"""中断续跑：读条目级 journal 重建上下文（03 R5）。

两条入口：

* ``plan_recovery_resume()`` 由 ``recover()`` 在把 running attempt 判死前调用，
  计算断点并把该 attempt 里未完成的条目置 ``abandoned``；
* ``load_resume_context()`` 由 ``run_agent()`` 在新 attempt 开始时调用，
  把上一 attempt 的 ``ok`` 条目重放成模型消息，从断点后的下一步继续。

只有 ``ok`` 可重放；``finish`` 是节点完成声明，出现即不续跑。副作用不在重放范围：
重放只重建对话历史，工具调用本身不会再次执行。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import settings
from app.db.base import session_scope
from app.db.models import Message as MessageRow
from app.db.models import NodeAttempt
from app.llm.types import Message, ToolCall

# 能还原成模型消息的 kind；finish / usage / retry_notice 等只作账本，不进上下文。
REPLAYABLE_KINDS = frozenset({
    "system", "user", "assistant_text", "assistant_tool_calls", "tool_result", "tool_error",
})
_TOOL_KINDS = frozenset({"tool_result", "tool_error"})


def resume_enabled() -> bool:
    """续跑要同时打开 journal 与续跑开关。"""
    return bool(settings.journal_v2 and settings.resume_from_journal)


def step_of(row: MessageRow) -> int:
    """从 item_key 的 ``{step}:{kind}:...`` 前缀取步骤号；老行回填的 ``m<id>`` 记 0。"""
    head = str(row.item_key or "").split(":", 1)[0]
    try:
        return max(0, int(head))
    except (TypeError, ValueError):
        return 0


def _call_ids(row: MessageRow) -> list[str]:
    data = row.content_json or {}
    return [
        str(call.get("id") or "")
        for call in (data.get("tool_calls") or [])
        if isinstance(call, dict) and call.get("id")
    ]


def replayable_prefix(rows: list[MessageRow]) -> list[MessageRow]:
    """取可重放前缀：工具调用批缺少结果时，整批及其后条目都不重放。

    模型协议要求每个 assistant tool_call 紧跟对应的 tool 消息。进程若在工具执行到一半
    时崩溃，journal 里会留下不完整批次；把它之后的条目接进上下文会让模型请求直接 400，
    所以在这里截断，让该步重做。
    """
    selected = [row for row in rows if (row.kind or "assistant_text") in REPLAYABLE_KINDS]
    result: list[MessageRow] = []
    index = 0
    while index < len(selected):
        row = selected[index]
        if (row.kind or "") == "assistant_tool_calls":
            expected = set(_call_ids(row))
            cursor = index + 1
            answered: set[str] = set()
            while cursor < len(selected) and (selected[cursor].kind or "") in _TOOL_KINDS:
                data = selected[cursor].content_json or {}
                answered.add(str(data.get("tool_call_id") or ""))
                cursor += 1
            if expected - answered:
                break
            result.append(row)
            result.extend(selected[index + 1:cursor])
            index = cursor
            continue
        result.append(row)
        index += 1
    return result


@dataclass(frozen=True)
class ResumeContext:
    """新 attempt 要重放的历史与断点。"""

    messages: list[Message]
    resumed_from_step: int
    next_step: int
    source_attempt_no: int


@dataclass(frozen=True)
class RecoveryResume:
    """恢复流程算出的续跑摘要，用于发 ``run_resumed`` 事件。"""

    node_id: int
    attempt_no: int
    resumed_from_step: int
    replayed_items: int
    dropped_items: int


def _row_to_message(row: MessageRow) -> Message:
    data = row.content_json or {}
    text = str(data.get("content") or "")
    kind = row.kind or "assistant_text"
    if kind in ("tool_result", "tool_error"):
        return Message(role="tool", content=text,
                       tool_call_id=data.get("tool_call_id"),
                       name=data.get("name"))
    if kind == "assistant_tool_calls":
        calls = [
            ToolCall(id=str(call.get("id") or ""), name=str(call.get("name") or ""),
                     args=dict(call.get("args") or {}))
            for call in (data.get("tool_calls") or [])
            if isinstance(call, dict)
        ]
        return Message(role="assistant", content=text, tool_calls=calls)
    role = row.role if row.role in ("system", "user", "assistant") else "assistant"
    return Message(role=role, content=text)


def plan_recovery_resume(s, attempt: NodeAttempt) -> RecoveryResume | None:
    """在调用方的事务里读 attempt 的 journal，返回断点并丢弃未完成条目。

    ``s`` 是已打开的 Session：调用方（``recover()``）还会在同一次事务里把
    attempt 判死，这里不自己开事务，避免嵌套写。
    """
    rows = (
        s.query(MessageRow)
        .filter(MessageRow.attempt_id == attempt.id)
        .order_by(MessageRow.seq.asc(), MessageRow.id.asc())
        .all()
    )
    ok = [row for row in rows if (row.status or "ok") == "ok"]
    # 已声明完成（或没有任何完成条目）的 attempt 不续跑。
    if not ok or any((row.kind or "") == "finish" for row in ok):
        return None
    replay = replayable_prefix(ok)
    if not replay:
        return None
    dropped = 0
    for row in rows:
        if (row.status or "ok") in ("pending", "running"):
            row.status = "abandoned"
            dropped += 1
    return RecoveryResume(
        node_id=attempt.node_id,
        attempt_no=int(attempt.attempt_no) + 1,
        resumed_from_step=max(step_of(row) for row in replay),
        replayed_items=len(replay),
        dropped_items=dropped,
    )


def load_resume_context(node_id: int, attempt_id: int) -> ResumeContext | None:
    """给新 attempt 取上一失败 attempt 的 ``ok`` 条目；不满足续跑条件返回 None。"""
    if not resume_enabled():
        return None
    with session_scope() as s:
        current = s.get(NodeAttempt, attempt_id)
        if current is None:
            return None
        previous = (
            s.query(NodeAttempt)
            .filter(NodeAttempt.node_id == node_id,
                    NodeAttempt.attempt_no < current.attempt_no)
            .order_by(NodeAttempt.attempt_no.desc())
            .first()
        )
        # 只从「进程重启判死」的 attempt 续跑；正常 done 的 attempt 不复用。
        if previous is None or previous.status != "failed":
            return None
        already = (
            s.query(MessageRow.id)
            .filter(MessageRow.attempt_id == attempt_id, MessageRow.status == "ok")
            .first()
        )
        if already is not None:      # 本次 attempt 已经写过 journal，避免二次重放
            return None
        rows = (
            s.query(MessageRow)
            .filter(MessageRow.attempt_id == previous.id, MessageRow.status == "ok")
            .order_by(MessageRow.seq.asc(), MessageRow.id.asc())
            .all()
        )
        finished = any((row.kind or "") == "finish" for row in rows)
        replay = replayable_prefix(rows)
        source_attempt_no = int(previous.attempt_no)
    if finished or not replay:
        return None
    last_step = max(step_of(row) for row in replay)
    return ResumeContext(
        messages=[_row_to_message(row) for row in replay],
        resumed_from_step=last_step,
        next_step=last_step + 1,
        source_attempt_no=source_attempt_no,
    )
