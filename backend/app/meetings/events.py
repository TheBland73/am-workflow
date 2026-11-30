"""组会事件：meeting_events 追加 + 进程内 SSE 扇出。

与 Run 的事件总线同构（events.py），但独立编号空间：组会不写 runs 表，
所以不能借用 run_id 作为 seq 键，否则两套事件的补发会互相干扰。
"""
from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.db.base import session_scope
from app.db.models import MeetingEvent
from app.engine.events import EventBus, sse_format  # noqa: F401  （sse_format 供 API 复用）

_bus = EventBus()
_locks: dict[str, threading.Lock] = {}
_seq_cache: dict[str, int] = {}


def _key(meeting_id: str) -> str:
    return f"meeting:{meeting_id}"


def _lock(meeting_id: str) -> threading.Lock:
    lock = _locks.get(meeting_id)
    if lock is None:
        lock = threading.Lock()
        _locks[meeting_id] = lock
    return lock


def _next_seq(meeting_id: str, *, reload: bool = False) -> int:
    if reload:
        _seq_cache.pop(meeting_id, None)
    current = _seq_cache.get(meeting_id)
    if current is None:
        with session_scope() as s:
            current = int(
                s.query(func.max(MeetingEvent.seq))
                .filter(MeetingEvent.meeting_id == meeting_id)
                .scalar()
                or 0
            )
    seq = current + 1
    _seq_cache[meeting_id] = seq
    return seq


def reset(meeting_id: str | None = None) -> None:
    if meeting_id is None:
        _seq_cache.clear()
    else:
        _seq_cache.pop(meeting_id, None)


def emit(meeting_id: str, type_: str, payload: dict | None = None,
         message_id: int | None = None) -> dict:
    """追加事件并广播；临界区是同步 DB 操作，因此用 threading.Lock。"""
    with _lock(meeting_id):
        ts = datetime.now(timezone.utc)
        for attempt in range(2):
            seq = _next_seq(meeting_id, reload=attempt > 0)
            try:
                with session_scope() as s:
                    s.add(MeetingEvent(meeting_id=meeting_id, seq=seq, ts=ts, type=type_,
                                       message_id=message_id, payload_json=payload or {}))
                    s.flush()
                break
            except IntegrityError:
                if attempt == 1:
                    raise
        event = {
            "seq": seq,
            "type": type_,
            "message_id": message_id,
            "ts": ts.isoformat(),
            "payload": payload or {},
        }
    _bus.publish(_key(meeting_id), event)
    return event


def push_token(meeting_id: str, message_id: int | None, text: str, *, seq: int | None = None) -> None:
    """流式 token：只走内存，不分配 seq、不落库。"""
    _bus.publish(
        _key(meeting_id),
        {
            "seq": None,
            "type": "meeting_token",
            "message_id": message_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "payload": {"seq": seq, "text": text},
        },
    )


def load(meeting_id: str, since: int = 0, limit: int = 3000) -> list[dict]:
    with session_scope() as s:
        rows = (
            s.query(MeetingEvent)
            .filter(MeetingEvent.meeting_id == meeting_id, MeetingEvent.seq > since)
            .order_by(MeetingEvent.seq.asc())
            .limit(limit)
            .all()
        )
        return [
            {
                "seq": r.seq,
                "type": r.type,
                "message_id": r.message_id,
                "ts": r.ts.isoformat() if r.ts else "",
                "payload": r.payload_json or {},
            }
            for r in rows
        ]


def subscribe(meeting_id: str) -> asyncio.Queue:
    return _bus.subscribe(_key(meeting_id))


def unsubscribe(meeting_id: str, queue: asyncio.Queue) -> None:
    _bus.unsubscribe(_key(meeting_id), queue)


def dump(event: dict) -> str:
    return sse_format(event)


def loads(raw: str) -> dict:  # pragma: no cover - 仅调试用
    return json.loads(raw)
