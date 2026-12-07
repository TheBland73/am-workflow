"""run 主体的事件落盘：events 表 append-only + 统一扇出（D5 ｜ ADR-0010）。

本模块只管 run 主体：seq 按 run 单调、写库、再交给 ``engine.stream`` 扇出。
订阅入口、游标、回放、plan 主体全在 ``engine.stream``——两条主体共用一个 SSE 路由
（``app/api/streams.py``），不再有第二条通道。

token 的规矩（§5.4「token 也要落库，可回放」）：

- 实时帧 ``node_token`` 仍然只走内存、不占 seq（一帧一个 seq 会把 events 表撑爆）；
- 落库的是**摘要块** ``node_token_summary``：每攒够 ``TOKEN_SUMMARY_CHARS`` 字符落一条，
  同一节点的下一条正式事件到达时把余量收尾，run 进终态时把整场收尾；
- ``AM_TOKEN_EVENTS=off`` 关掉摘要（只留实时帧），``=summary``（缺省）按上面走。
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from am_contracts.events import TOKEN_EVENT, TOKEN_SUMMARY_EVENT

from app.db.base import session_scope
from app.db.models import Event
from app.engine import stream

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

_RUN_END_EVENTS = {"run_finished", "run_error", "run_stopped"}

TOKEN_SUMMARY_CHARS = 400

_locks: dict[str, threading.Lock] = {}
# 进程内 seq 游标：避免每个事件都做一次 max(seq) 查询（事件密集型 run 的主要 DB 热点）。
# 进程重启 / 唯一约束冲突时回落到 DB 重新取最大值，因此多进程写同一 run 也不会撞号。
_seq_cache: dict[str, int] = {}

# token 摘要缓冲：键 (run_id, node_id)，值是尚未落库的字符片段。
_token_buf: dict[tuple[str, int | None], list[str]] = {}
_token_guard = threading.Lock()


def _run_lock(run_id: str) -> threading.Lock:
    lock = _locks.get(run_id)
    if lock is None:
        lock = threading.Lock()
        _locks[run_id] = lock
    return lock


def reset_seq_cache(run_id: str | None = None) -> None:
    """丢弃内存 seq 游标与 token 缓冲（测试/恢复场景）；下一次 emit 自动从 DB 重新取。"""
    if run_id is None:
        _seq_cache.clear()
        with _token_guard:
            _token_buf.clear()
    else:
        _seq_cache.pop(run_id, None)
        with _token_guard:
            for key in [k for k in _token_buf if k[0] == run_id]:
                _token_buf.pop(key, None)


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


def token_events_mode() -> str:
    return (os.environ.get("AM_TOKEN_EVENTS") or "summary").strip().lower()


def flush_tokens(run_id: str, node_id: int | None, *, final: bool = True) -> dict | None:
    """把攒着的 token 落成一条摘要（先落库再扇出）。没有余量就什么也不做。"""
    with _token_guard:
        if token_events_mode() == "off":
            _token_buf.pop((run_id, node_id), None)
            return None
        parts = _token_buf.pop((run_id, node_id), [])
    text = "".join(parts)
    if not text:
        return None
    return emit_sync(run_id, TOKEN_SUMMARY_EVENT, node_id,
                     {"text": text, "chars": len(text), "final": final})


def flush_run_tokens(run_id: str) -> None:
    """把整场 run 里还没收尾的 token 摘要全部落库（run 进终态时调用）。"""
    with _token_guard:
        nodes = [key[1] for key in _token_buf if key[0] == run_id]
    for node_id in nodes:
        flush_tokens(run_id, node_id, final=True)


def emit_sync(run_id: str, type_: str, node_id: int | None = None,
              payload: dict | None = None) -> dict:
    """追加事件并广播。seq 在进程内按 run 串行分配（唯一约束兜底）。

    临界区全是同步 DB 操作（无 await），因此用 threading.Lock 而不是 asyncio.Lock：
    既能在单事件循环内串行，也不会把锁绑定到某个 loop（测试/多 loop 环境更稳）。
    """
    # 先把同一节点攒着的 token 收尾：不能放在持锁区内做（锁不可重入，摘要本身也要取锁）。
    if node_id is not None and type_ != TOKEN_SUMMARY_EVENT:
        flush_tokens(run_id, node_id, final=True)
    if type_ in _RUN_END_EVENTS:
        flush_run_tokens(run_id)
    with _run_lock(run_id):
        ts = datetime.now(UTC)
        for attempt in range(2):
            seq = _next_seq(run_id, reload=attempt > 0)
            try:
                with session_scope() as s:
                    row = Event(run_id=run_id, seq=seq, ts=ts, type=type_, node_id=node_id,
                                payload_json=payload or {})
                    s.add(row)
                    s.flush()
                break
            except IntegrityError:
                # 另一进程抢先写入了同号：丢弃缓存、重取最大 seq 后重试一次。
                if attempt == 1:
                    raise
        event = {
            "seq": seq,
            "type": type_,
            "node_id": node_id,
            "ts": ts.isoformat(),
            "payload": payload or {},
        }
    stream.bus.publish(stream.subject_key("run", run_id), event)
    if type_ in _RECORD_EVENTS:
        mirror_records(run_id)
    return event


async def emit(run_id: str, type_: str, node_id: int | None = None,
               payload: dict | None = None) -> dict:
    """``emit_sync`` 的 async 门面：函数体全是同步 DB 操作，保留 async 只为不惊动调用方。"""
    return emit_sync(run_id, type_, node_id, payload)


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
    """流式 token：内存直推（不占 seq），同时攒进摘要缓冲，够一块就落库。"""
    if not text:
        return
    stream.bus.publish(
        stream.subject_key("run", run_id),
        {
            "seq": None,
            "type": TOKEN_EVENT,
            "node_id": node_id,
            "ts": datetime.now(UTC).isoformat(),
            "payload": {"text": text, **(extra or {})},
        },
    )
    if token_events_mode() == "off":
        return
    with _token_guard:
        parts = _token_buf.setdefault((run_id, node_id), [])
        parts.append(text)
        total = sum(len(p) for p in parts)
    if total >= TOKEN_SUMMARY_CHARS:
        flush_tokens(run_id, node_id, final=False)


def sse_format(event: dict) -> str:
    """保留旧入口（个别脚本仍 import 它），实现只有一处。"""
    return stream.sse_format(event)
