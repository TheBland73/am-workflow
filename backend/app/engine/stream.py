"""统一事件流：一个信封、一个订阅入口、先落盘再推（D5 ｜ ADR-0010）。

事件主体（subject）只有两种，之后要加就再加常量，不再另开通道：

- ``run``  → ``events`` 表。seq 按 run 单调，既有查询面（运行页、审计、快照）都读它。
- ``plan`` → ``<data_dir>/streams/plan-<plan_id>.jsonl``。计划生成发生在计划落库之前，
  没有 Run 实体，用一个只追加的 jsonl 存同一套信封。

两侧共用：同一信封 ``{seq, type, node_id, ts, payload}``、同一内存扇出、同一 SSE 编排
（见 ``app/api/streams.py``）。写入顺序固定为**先落盘、再 publish**——回放只读盘，
内存扇出只负责「现在正在看的人」，丢了也不影响回放。

为什么 plan 侧走 ``artifacts.writer`` 而不是自己落盘：产物写入口是全仓唯一的字节写者
（ADR-0008 + ``tools/write_point_guard.py``），事件日志也是产物的一种，没有例外。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from am_contracts.events import TERMINAL_EVENTS, Subject

from app.artifacts import writer
from app.config import settings

log = logging.getLogger(__name__)

SUBJECTS: tuple[str, ...] = tuple(item.value for item in Subject)

# 终态事件：回放到它就可以收尾，不必等连接超时。取值只有一处（契约包），这里只转一次形。
TERMINAL: dict[str, frozenset[str]] = {
    subject.value: TERMINAL_EVENTS[subject] for subject in Subject
}

READ_LIMIT = 5000
SSE_PING_SECONDS = 15.0


def subject_key(subject: str, subject_id: str) -> str:
    """内存扇出的键。主体与 ID 拼在一起，缺一不可，避免两个主体撞同一个队列集合。"""
    if subject not in SUBJECTS:
        raise ValueError(f"未知事件主体：{subject!r}（只认 {SUBJECTS}）")
    if not subject_id:
        raise ValueError("事件主体 ID 不能为空")
    return f"{subject}:{subject_id}"


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def sse_format(event: dict[str, Any]) -> str:
    """一条 SSE 帧：``id`` 用 seq，断线重连时浏览器带回来当游标。

    ``node_token`` 这类不落盘的实时帧没有 seq，就不带 ``id``——带了会让浏览器
    把 ``None`` 记成游标，重连时按它续传会漏事件。
    """
    payload = json.dumps(event, ensure_ascii=False, default=str)
    if event.get("seq") is None:
        return f"event: {event.get('type')}\ndata: {payload}\n\n"
    return f"id: {event['seq']}\nevent: {event.get('type')}\ndata: {payload}\n\n"


class EventBus:
    """内存扇出：键是 ``主体:主体ID``，每个订阅者一个队列。

    publisher 可能是同步线程（节点执行在线程池里），订阅者在事件循环里等，
    所以队列用 ``asyncio.Queue`` + ``loop.call_soon_threadsafe``，跨线程安全。
    """

    def __init__(self) -> None:
        self._subs: dict[str, dict[asyncio.Queue[dict[str, Any]],
                                  asyncio.AbstractEventLoop | None]] = {}
        self._lock = threading.Lock()

    def subscribe(self, key: str,
                  loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
        with self._lock:
            self._subs.setdefault(key, {})[queue] = loop
        return queue

    def unsubscribe(self, key: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            queues = self._subs.get(key)
            if queues is None:
                return
            queues.pop(queue, None)
            if not queues:
                self._subs.pop(key, None)

    def publish(self, key: str, event: dict[str, Any]) -> None:
        with self._lock:
            targets = tuple(self._subs.get(key, {}).items())
        for queue, loop in targets:
            if loop is None or loop.is_closed():
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(event)
                continue
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except RuntimeError:  # pragma: no cover - 循环已关
                continue

    def subscriber_count(self, key: str) -> int:
        with self._lock:
            return len(self._subs.get(key, {}))


bus = EventBus()


# ---------------------------------------------------------------- plan 侧存储


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def plan_log_path(plan_id: str) -> Path:
    return Path(settings.data_dir) / "streams" / f"plan-{plan_id}.jsonl"


def _read_rows(plan_id: str) -> list[dict[str, Any]]:
    path = plan_log_path(plan_id)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    rows: list[dict[str, Any]] = []
    for index, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            log.warning("事件日志第 %d 行不是 JSON，已跳过：%s", index, path)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _write_rows(plan_id: str, rows: list[dict[str, Any]]) -> None:
    body = "".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in rows)
    writer.put_text(plan_log_path(plan_id), body, kind="event_stream", writer="engine.stream")


def _append_plan(plan_id: str, event_type: str, payload: dict[str, Any] | None,
                 node_id: int | None) -> dict[str, Any]:
    key = subject_key("plan", plan_id)
    with _lock_for(key):
        rows = _read_rows(plan_id)
        seq = int(rows[-1].get("seq") or 0) + 1 if rows else 1
        event = {
            "seq": seq,
            "type": event_type,
            "node_id": node_id,
            "ts": now_iso(),
            "payload": payload or {},
        }
        _write_rows(plan_id, [*rows, event])
    bus.publish(key, event)
    return event


# ---------------------------------------------------------------- 对外接口


def append_sync(subject: str, subject_id: str, event_type: str,
                payload: dict[str, Any] | None = None,
                node_id: int | None = None) -> dict[str, Any]:
    """追加一条事件：先落盘、再 publish，返回落盘后的信封。"""
    subject_key(subject, subject_id)
    if subject == "run":
        # 懒 import：events 也要用本模块的 bus，顶层互相 import 会成环。
        from app.engine.events import emit_sync

        return emit_sync(subject_id, event_type, node_id, payload)
    return _append_plan(subject_id, event_type, payload, node_id)


async def append(subject: str, subject_id: str, event_type: str,
                 payload: dict[str, Any] | None = None,
                 node_id: int | None = None) -> dict[str, Any]:
    return append_sync(subject, subject_id, event_type, payload, node_id)


def read(subject: str, subject_id: str, since: int = 0,
         limit: int = READ_LIMIT) -> list[dict[str, Any]]:
    """按游标读历史（``seq > since``）。读盘，不读内存。"""
    subject_key(subject, subject_id)
    if subject == "run":
        from app.engine.events import load_events

        return load_events(subject_id, since, limit)
    rows = [row for row in _read_rows(subject_id) if int(row.get("seq") or 0) > since]
    return rows[:limit]


def last_seq(subject: str, subject_id: str) -> int:
    rows = read(subject, subject_id)
    return int(rows[-1].get("seq") or 0) if rows else 0


def is_terminal(subject: str, event: dict[str, Any]) -> bool:
    return str(event.get("type")) in TERMINAL.get(subject, frozenset())


def subscribe(subject: str, subject_id: str) -> tuple[str, asyncio.Queue[dict[str, Any]]]:
    key = subject_key(subject, subject_id)
    return key, bus.subscribe(key)


def unsubscribe(subject: str, subject_id: str,
                queue: asyncio.Queue[dict[str, Any]]) -> None:
    bus.unsubscribe(subject_key(subject, subject_id), queue)


async def follow(subject: str, subject_id: str, since: int = 0) -> AsyncIterator[dict[str, Any]]:
    """SSE 编排：先补历史（``seq > since``），再挂实时；遇到终态事件即结束。

    补历史与挂订阅之间没有缝隙：**先订阅、再读盘**，重复的部分按 seq 去重——
    这样「读盘时的边界事件正好 publish」不会被吞掉。
    """
    key, queue = subscribe(subject, subject_id)
    cursor = since
    try:
        for event in read(subject, subject_id, since=cursor):
            cursor = max(cursor, int(event.get("seq") or 0))
            yield event
            if is_terminal(subject, event):
                return
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=SSE_PING_SECONDS)
            except TimeoutError:
                yield {"seq": cursor, "type": "ping", "node_id": None,
                       "ts": now_iso(), "payload": {}}
                continue
            raw = event.get("seq")
            if raw is None:
                # 不落盘的实时帧（token）不参与去重，也不推进游标。
                yield event
                continue
            seq = int(raw)
            if seq <= cursor:
                continue
            cursor = seq
            yield event
            if is_terminal(subject, event):
                return
    finally:
        bus.unsubscribe(key, queue)
