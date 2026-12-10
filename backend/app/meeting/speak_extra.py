"""发言的附属能力：心跳、结构化输出的按格式重发、多人发言的失败隔离。

拆出来是为了让 `calls.py` 保持在单文件 600 行的结构上限内。这里不反向导入
`calls` 的模块级名字（只在函数内惰性导入），避免循环导入。
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.engine.events import emit
from app.llm.pool import PLANE_CONTROL
from app.llm.types import Message
from app.meeting import store
from app.meeting.prompts import BASE_SYSTEM_PROMPT

if TYPE_CHECKING:
    from app.meeting.calls import CallOutputError
    from app.meeting.session import MeetingSession

THINK_HEARTBEAT_S = 2.0

JSON_REPAIR_INSTRUCTION = (
    "你上一次的输出不是符合要求的 JSON。请只重新输出一个 JSON 对象："
    "不要解释、不要 Markdown 围栏、不要任何前后缀文字，字段与示例完全一致。")


def _phase(mtg: MeetingSession) -> str:
    return store.get_meeting(mtg.meeting_id)["phase"]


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
            await emit(mtg.run_id, "meeting_thinking", mtg.node_id, {
                **base, "elapsed_s": round(time.monotonic() - since, 1)})
    except asyncio.CancelledError:
        return
    except Exception:            # 心跳失败不该拖累这通发言
        return


async def repair_structured(mtg: MeetingSession, participant: dict, *, model,
                            temperature: float, kind: str, turn_kind: str,
                            messages: list[Message], previous: str, problem: str,
                            tail_text: str, json_mode: bool):
    """带 schema 重发一次：把上一次的输出、校验问题与本次的尾部指令一起交给模型。"""
    from app.meeting.calls import run_agent  # 测试按 calls.run_agent 打桩，不能绕过

    speaker_name = participant["display_name"]
    # 节点级重试会把整场会议（前面所有轮次）推倒重来，代价是分钟级；
    # 合法 JSON 但形状不对时补一次「按这条指令的示例重写」通常就够。
    await emit(mtg.run_id, "node_log", mtg.node_id, {
        "level": "warn",
        "message": f"【{speaker_name}】的输出不合要求（{problem}），已要求按格式重发一次"[:300]})
    started = time.monotonic()
    heartbeat = asyncio.create_task(
        _thinking(mtg, participant, kind=kind, turn_kind=turn_kind, since=started))
    try:
        return await run_agent(
            run_id=mtg.run_id, node_id=mtg.node_id, attempt_id=mtg.ctx.attempt_id,
            model=model, system_prompt=BASE_SYSTEM_PROMPT, user_prompt="",
            toolbox=None, max_steps=1, temperature=temperature, quiet=True,
            token_extra={"meeting_id": mtg.meeting_id, "repair": True},
            json_mode=json_mode, plane=PLANE_CONTROL,
            extra_messages=[
                *messages,
                Message(role="assistant", content=previous[-4000:]),
                Message(
                    role="user",
                    content=(f"{JSON_REPAIR_INSTRUCTION}\n上一次的问题：{problem}\n\n"
                             "请严格按下面这条指令要求的字段与示例重写，只输出一个 JSON 对象：\n"
                             f"{tail_text}"),
                ),
            ])
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)


async def speak_many_resilient(mtg: MeetingSession, calls: list[dict], *,
                               fallback: Callable[[dict, CallOutputError], dict],
                               purpose: str = "发言") -> list[dict]:
    """并行发言里有人输出走形时逐人补问；仍不合格的用 fallback 降级，不拖垮整步。

    fallback(call, error) 返回这一步要求的 ``data`` 形状。降级数据会随发言落盘并留痕，
    让会议继续推进到决策点，而不是让一个参会者的格式问题把整场会议打回节点级重试。
    """
    from app.meeting.calls import CallOutputError, speak, speak_many  # 惰性导入避免循环

    try:
        return await speak_many(mtg, calls)
    except CallOutputError as exc:
        await emit(mtg.run_id, "node_log", mtg.node_id, {
            "level": "warn",
            "message": f"有参会者的{purpose}没按格式返回（{exc}），改为逐人补问"[:300]})
    results: list[dict] = []
    for call in calls:
        participant = call["participant"]
        try:
            results.append(await speak(mtg, **call))
        except CallOutputError as per_member:
            await emit(mtg.run_id, "node_log", mtg.node_id, {
                "level": "warn",
                "message": f"{participant['display_name']}：{purpose}仍未按格式返回"
                           f"（{per_member}），按降级数据继续"[:300]})
            results.append({"turn_id": None, "content": "",
                            "data": fallback(call, per_member)})
    return results
