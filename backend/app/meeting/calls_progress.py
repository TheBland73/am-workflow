"""发言过程中的可见性：阶段读取、思考心跳与失败发言落盘。

从 `calls.py` 拆出（行为零变化）：这三件事都只读会议状态再推事件，与上下文装配、
模型调用无关，因此单独成模块——`calls.speak` 与续写路径都只把它们当"副作用助手"。
"""
from __future__ import annotations

import asyncio
import time

from app.meeting import store
from app.meeting.calls_output import _facade
from app.meeting.session import MeetingSession


def _phase(mtg: MeetingSession) -> str:
    return store.get_meeting(mtg.meeting_id)["phase"]


THINK_HEARTBEAT_S = 2.0


async def _thinking(mtg: MeetingSession, participant: dict, *, kind: str,
                    turn_kind: str, since: float) -> None:
    """模型在想的时候每两秒报一次心跳：前端据此显示「谁、哪一步、已经想了几秒」。"""
    base = {
        "meeting_id": mtg.meeting_id, "speaker": participant["display_name"],
        "speaker_id": participant["id"], "call": kind, "turn_kind": turn_kind,
        "phase": _phase(mtg), "round": int(mtg.round_no() or 1),
    }
    try:
        while True:
            await asyncio.sleep(THINK_HEARTBEAT_S)
            await _facade().emit(mtg.run_id, "meeting_thinking", mtg.node_id, {
                **base, "elapsed_s": round(time.monotonic() - since, 1)})
    except asyncio.CancelledError:
        return
    except Exception:            # 心跳失败不该拖累这通发言
        return


async def _record_error_turn(mtg: MeetingSession, speaker_name: str, *, kind: str,
                            model, error: BaseException) -> int | None:
    """把一次模型调用失败落成一条 kind="error" 的发言，并推一条 meeting_error 事件。

    供应商连不上时整场会议一个字都写不出来，前端只会反复轮询空结果——看起来就是「卡住」。
    把它落成一条真实发言，会议页才有东西可显示（谁、哪一步、哪个模型、什么原因），
    人也不用去翻日志猜。同一原因的连续重试只留一条，避免页面被同样的红条刷满。
    """
    text = str(error) or error.__class__.__name__
    text = text[:2000]
    previous = store.last_turn(mtg.meeting_id)
    if previous and previous["kind"] == "error" and previous["content"] == text:
        return None
    turn_id = store.add_turn(
        mtg.meeting_id, round=mtg.round_no() or 1, phase=_phase(mtg), speaker_id=None,
        speaker_name=speaker_name or "系统", kind="error", content=text,
        model_id=getattr(model, "id", None))
    provider = getattr(model, "provider", None)
    await _facade().emit(mtg.run_id, "meeting_error", mtg.node_id, {
        "meeting_id": mtg.meeting_id, "turn_id": turn_id,
        "seq": store.turn_seq(mtg.meeting_id, turn_id),
        "speaker": speaker_name, "call": kind, "error": text[:500],
        "model": getattr(model, "model_name", None),
        "provider": getattr(provider, "name", None),
        "base_url": getattr(provider, "base_url", None),
    })
    return turn_id
