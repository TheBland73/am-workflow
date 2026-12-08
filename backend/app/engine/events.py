"""事件总线：events 表 append-only + 进程内 SSE 扇出（设计规格 §5.3、§5.4）。

红线：node_token 只在内存直推，不落库；SSE 生成器不持有数据库 session。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.db.base import session_scope
from app.db.models import Event

log = logging.getLogger(__name__)

# 这些事件之后把组会记录同步到磁盘（records/ 下的 md + jsonl）
_RECORD_EVENTS = {
    "meeting_started", "meeting_finished", "meeting_suspended",
    "meeting_turn_finished", "gate_requested", "gate_decided",
}

# run 级暂停/继续的控制事件名：暂停位由 orchestrator 在节点边界轮询读取，
# 前端与运维脚本靠这对事件看出「图被锁住 / 已解开」的时间点。
EVENT_RUN_PAUSED = "run_paused"
EVENT_RUN_RESUMED = "run_resumed"

_locks: dict[str, threading.Lock] = {}
# 进程内 seq 游标：避免每个事件都做一次 max(seq) 查询（事件密集型 run 的主要 DB 热点）。
# 进程重启 / 唯一约束冲突时回落到 DB 重新取最大值，因此多进程写同一 run 也不会撞号。
_seq_cache: dict[str, int] = {}


def _run_lock(run_id: str) -> threading.Lock:
    lock = _locks.get(run_id)
    if lock is None:
        lock = threading.Lock()
        _locks[run_id] = lock
    return lock


class EventBus:
    """内存扇出：每个订阅者一个队列；只保留会话期事件，历史从 events 表补。"""

    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = {}

    def subscribe(self, run_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._subs.setdefault(run_id, set()).add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue) -> None:
        subs = self._subs.get(run_id)
        if subs:
            subs.discard(queue)
            if not subs:
                self._subs.pop(run_id, None)

    def publish(self, run_id: str, event: dict) -> None:
        for queue in list(self._subs.get(run_id, ())):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)


bus = EventBus()


def reset_seq_cache(run_id: str | None = None) -> None:
    """丢弃内存 seq 游标（测试/恢复场景）；下一次 emit 自动从 DB 重新取。"""
    if run_id is None:
        _seq_cache.clear()
    else:
        _seq_cache.pop(run_id, None)


def _next_seq(run_id: str, *, reload: bool = False) -> int:
    if reload:
        _seq_cache.pop(run_id, None)
    current = _seq_cache.get(run_id)
    if current is None:
        with session_scope() as s:
            current = int(
                s.query(func.max(Event.seq)).filter(Event.run_id == run_id).scalar() or 0
            )
    seq = current + 1
    _seq_cache[run_id] = seq
    return seq


async def emit(run_id: str, type_: str, node_id: int | None = None,
               payload: dict | None = None) -> dict:
    """追加事件并广播。seq 在进程内按 run 串行分配（唯一约束兜底）。

    临界区全是同步 DB 操作（无 await），因此用 threading.Lock 而不是 asyncio.Lock：
    既能在单事件循环内串行，也不会把锁绑定到某个 loop（测试/多 loop 环境更稳）。
    """
    with _run_lock(run_id):
        ts = datetime.now(UTC)
        # 并行发言与门裁决会同时 emit：多给两次重取 seq 的机会，避免一条事件
        # 的唯一键冲突把整个节点打成失败（真机上出现过 events.run_id, events.seq 冲突）。
        for attempt in range(3):
            seq = _next_seq(run_id, reload=attempt > 0)
            try:
                with session_scope() as s:
                    row = Event(run_id=run_id, seq=seq, ts=ts, type=type_, node_id=node_id,
                                payload_json=payload or {})
                    s.add(row)
                    s.flush()
                break
            except IntegrityError:
                # 另一进程抢先写入了同号：丢弃缓存、重取最大 seq 后重试。
                if attempt == 2:
                    raise
        event = {
            "seq": seq,
            "type": type_,
            "node_id": node_id,
            "ts": ts.isoformat(),
            "payload": payload or {},
        }
    bus.publish(run_id, event)
    if type_ in _RECORD_EVENTS:
        mirror_records(run_id)
    return event


def mirror_records(run_id: str) -> None:
    """把这条 run 的组会记录重新算一遍写进 records/。

    记录是派生物：写盘失败只记日志，不能反过来打断组会本身。
    """
    try:
        from app import records

        records.sync_run(run_id)
    except Exception:  # pragma: no cover - 磁盘满/权限之类的环境问题
        log.warning("同步组会记录失败：run=%s", run_id, exc_info=True)


def load_events(run_id: str, since: int = 0, limit: int = 5000) -> list[dict]:
    with session_scope() as s:
        rows = (
            s.query(Event)
            .filter(Event.run_id == run_id, Event.seq > since)
            .order_by(Event.seq.asc())
            .limit(limit)
            .all()
        )
        return [
            {
                "seq": r.seq,
                "type": r.type,
                "node_id": r.node_id,
                "ts": r.ts.isoformat() if r.ts else "",
                "payload": r.payload_json or {},
            }
            for r in rows
        ]


def emit_token(run_id: str, node_id: int | None, text: str,
               extra: dict | None = None) -> None:
    """流式 token：内存直推，不写库、不分配 seq（§5.3 红线）。extra 是随载荷带上的附加字段。"""
    bus.publish(
        run_id,
        {
            "seq": None,
            "type": "node_token",
            "node_id": node_id,
            "ts": datetime.now(UTC).isoformat(),
            "payload": {"text": text, **(extra or {})},
        },
    )


def sse_format(event: dict) -> str:
    data = json.dumps(event, ensure_ascii=False, default=str)
    if event.get("seq") is None:
        return f"event: {event['type']}\ndata: {data}\n\n"
    return f"id: {event['seq']}\nevent: {event['type']}\ndata: {data}\n\n"
