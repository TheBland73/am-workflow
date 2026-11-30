"""组会（meeting）HTTP 接口与 SSE。

设计边界：
- 这里只做「校验入参 → 调 service → 返回快照」，不写业务规则。
- 组会不挂在 Run 的 DAG 上：它是独立域，结束后把记录写成 discussion 工件再交接。
- 凡是需要模型的动作（跑一轮、重说）都在请求内 await 完成，不留给后台；
  连续推进由 meetings.runner 负责，暂停/单步在轮次边界生效。
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.schemas import (
    DecisionActionIn, HandoffIn, HumanMessageIn, MeetingCreate, MeetingMemberIn,
    MessageRewriteIn, SpeakerIn,
)
from app.meetings import events as meeting_events
from app.meetings import service
from app.meetings.presets import list_presets
from app.meetings.runner import runner

router = APIRouter(tags=["meetings"])


def _guard(fn, *args, **kwargs) -> Any:
    """把领域异常翻译成 HTTP 状态码，避免每个端点重复 try。"""
    try:
        return fn(*args, **kwargs)
    except service.MeetingNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except service.MeetingError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/meeting-presets")
def meeting_presets() -> dict:
    return {"items": list_presets()}


@router.get("/meetings")
def meeting_list(limit: int = 50) -> dict:
    return {"items": service.list_meetings(limit)}


@router.post("/meetings", status_code=201)
def meeting_create(payload: MeetingCreate) -> dict:
    data = payload.model_dump()
    data["participants"] = [m.model_dump() for m in payload.participants]
    return _guard(service.create_meeting, data)


@router.get("/meetings/{meeting_id}")
def meeting_detail(meeting_id: str) -> dict:
    return _guard(service.get_meeting, meeting_id)


@router.get("/meetings/{meeting_id}/messages/{message_id}")
def meeting_message(meeting_id: str, message_id: int) -> dict:
    return _guard(service.get_message, meeting_id, message_id)


# ------------------------------------------------------------------ SSE


@router.get("/meetings/{meeting_id}/events")
async def meeting_events_stream(meeting_id: str, request: Request) -> StreamingResponse:
    _guard(service.get_meeting, meeting_id)
    since = 0
    raw_since = (request.headers.get("last-event-id")
                 or request.query_params.get("since") or "0")
    try:
        since = int(raw_since)
    except ValueError:
        since = 0

    queue = meeting_events.subscribe(meeting_id)

    async def generator():
        try:
            for event in meeting_events.load(meeting_id, since):
                yield meeting_events.dump(event)
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except (asyncio.TimeoutError, TimeoutError):
                    yield ": ping\n\n"
                    continue
                yield meeting_events.dump(event)
        finally:
            meeting_events.unsubscribe(meeting_id, queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@router.get("/meetings/{meeting_id}/events/history")
def meeting_event_history(meeting_id: str, since: int = 0, limit: int = 2000) -> dict:
    return {"items": meeting_events.load(meeting_id, since, limit)}


# ------------------------------------------------------------------ 推进控制


@router.post("/meetings/{meeting_id}/start")
async def meeting_start(meeting_id: str) -> dict:
    data = _guard(service.arm, meeting_id)
    runner.start(meeting_id)
    return data


@router.post("/meetings/{meeting_id}/pause")
def meeting_pause(meeting_id: str) -> dict:
    # 先让循环看到暂停意图，再改状态；正在生成的那一轮会自然结束。
    return _guard(service.pause, meeting_id)


@router.post("/meetings/{meeting_id}/resume")
async def meeting_resume(meeting_id: str) -> dict:
    data = _guard(service.arm, meeting_id)
    runner.start(meeting_id)
    return data


@router.post("/meetings/{meeting_id}/step")
async def meeting_step(meeting_id: str) -> dict:
    """单步：跑一轮就停，方便逐条检查补丁与指标变化。"""
    data = _guard(service.arm, meeting_id, single_step=True)
    runner.start(meeting_id)
    return data


@router.post("/meetings/{meeting_id}/finish")
async def meeting_finish(meeting_id: str) -> dict:
    await runner.stop(meeting_id, reason="人工结束")
    return _guard(service.finish_meeting, meeting_id)


# ------------------------------------------------------------------ 介入


@router.post("/meetings/{meeting_id}/messages", status_code=201)
async def meeting_human_message(meeting_id: str, payload: HumanMessageIn) -> dict:
    data = _guard(service.human_message, meeting_id, payload.content,
                  mentions=payload.mentions, next_speaker=payload.next_speaker,
                  name=payload.name)
    # 正在跑的循环会自己读到这条插话（pending_speaker 优先）；暂停中保持暂停，
    # 由前端显式 resume，避免「插一句就把组会重启」这种意外行为。
    return data


@router.post("/meetings/{meeting_id}/messages/{message_id}/rewrite")
async def meeting_rewrite(meeting_id: str, message_id: int, payload: MessageRewriteIn) -> dict:
    info = _guard(service.regenerate_last, meeting_id, message_id,
                  content=payload.content, note=payload.note)
    _guard(service.arm, meeting_id)
    result = await service.run_turn(meeting_id, force_role=info["role_key"],
                                    extra_note=info["extra_note"], redo_of=message_id)
    return {"rewrite": info, "turn": result}


@router.post("/meetings/{meeting_id}/speaker")
def meeting_speaker(meeting_id: str, payload: SpeakerIn) -> dict:
    return _guard(service.set_pending_speaker, meeting_id, payload.role_key)


@router.post("/meetings/{meeting_id}/decisions/{decision_id}")
def meeting_decide(meeting_id: str, decision_id: str, payload: DecisionActionIn) -> dict:
    return _guard(service.decide_decision, meeting_id, decision_id,
                  action=payload.action, note=payload.note)


@router.post("/meetings/{meeting_id}/participants", status_code=201)
def meeting_add_participant(meeting_id: str, payload: MeetingMemberIn) -> dict:
    return _guard(service.add_participant, meeting_id, payload.role_key,
                  model_id=payload.model_id, persona=payload.persona,
                  display_name=payload.display_name)


@router.delete("/meetings/{meeting_id}/participants/{participant_id}")
def meeting_remove_participant(meeting_id: str, participant_id: int) -> dict:
    return _guard(service.remove_participant, meeting_id, participant_id)


# ------------------------------------------------------------------ 产出与演变


@router.get("/meetings/{meeting_id}/export")
def meeting_export(meeting_id: str, fmt: str = "md") -> dict:
    return _guard(service.export, meeting_id, fmt=fmt)


@router.get("/meetings/{meeting_id}/graph")
def meeting_graph(meeting_id: str) -> dict:
    return _guard(service.relation_graph, meeting_id)


@router.get("/meetings/{meeting_id}/diff")
def meeting_diff(meeting_id: str, from_seq: int, to_seq: int) -> dict:
    return _guard(service.snapshot_diff, meeting_id, from_seq=from_seq, to_seq=to_seq)


@router.post("/meetings/{meeting_id}/handoff")
def meeting_handoff(meeting_id: str, payload: HandoffIn) -> dict:
    return _guard(service.handoff, meeting_id, run_id=payload.run_id,
                  create_run=payload.create_run, budget_tokens=payload.budget_tokens,
                  status=payload.status)
