"""会议（run 内节点实例）的查询与介入接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func

from app.artifacts.store import artifact_version, parse_front_matter, read_record
from app.db.base import session_scope
from app.db.models import (
    MEETING_ABANDONED,
    MEETING_COMPLETED,
    MEETING_SUSPENDED,
    MEETING_WAITING_REWORK,
    AgentTemplate,
    Gate,
    Meeting,
    MeetingIntervention,
    ModelEntry,
    Node,
    Run,
)
from app.engine.events import emit
from app.engine.gates import gate_payload
from app.engine.orchestrator import orchestrator
from app.meeting import store

router = APIRouter(tags=["meetings"])

EDITABLE_MODES = ("participant", "reviewer", "quality_reviewer")
ROSTER_PHASES = ("prepare", "roster")
EDITABLE_POINT_STATUSES = ("open", "agreed", "deferred")
MAX_QUEUED_INTERVENTIONS = 20


class ParticipantIn(BaseModel):
    role_key: str | None = None
    display_name: str = Field(min_length=1, max_length=120)
    persona: str = Field(default="", max_length=4000)   # 临时角色的人设；有 role_key 时忽略
    model_id: int | None = None
    mode: str = "participant"


class RosterIn(BaseModel):
    participants: list[ParticipantIn]


class PointPatch(BaseModel):
    status: str | None = None
    conclusion: str | None = Field(default=None, max_length=4000)


class IssuePatch(BaseModel):
    accepted: bool


class InterveneIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


def _meeting_or_404(run_id: str, meeting_id: int) -> dict:
    try:
        meeting = store.get_meeting(meeting_id)
    except LookupError as exc:
        raise HTTPException(404, "会议不存在") from exc
    if meeting["run_id"] != run_id:
        raise HTTPException(404, "会议不存在")
    return meeting


def _summary(meeting: dict) -> dict:
    return {"id": meeting["id"], "run_id": meeting["run_id"], "node_id": meeting["node_id"],
            "node_key": meeting["node_key"], "protocol": meeting["protocol"],
            "status": meeting["status"], "phase": meeting["phase"], "round": meeting["round"]}


def _list_row(meeting: Meeting, run: Run) -> dict:
    """总览行：会议本体 + 它所在运行的可读信息。

    会议属于某个 run，跨运行列表要能一眼看出「这场会在什么运行里、跑到哪一步」，
    所以带上 run 的状态、阶段和想法开头（idea_text 前 80 字）。
    """
    return {
        "id": meeting.id,
        "run_id": meeting.run_id,
        "node_id": meeting.node_id,
        "node_key": meeting.node_key,
        "protocol": meeting.protocol,
        "status": meeting.status,
        "phase": meeting.phase,
        "round": meeting.round,
        "created_at": meeting.created_at.isoformat() if meeting.created_at else None,
        "finished_at": meeting.finished_at.isoformat() if meeting.finished_at else None,
        "run_status": run.status,
        "run_phase": run.current_phase,
        "run_idea": (run.idea_text or "").strip()[:80],
    }


@router.get("/meetings")
def list_all_meetings(status: str | None = None, protocol: str | None = None,
                      run_id: str | None = None, limit: int = 100, offset: int = 0) -> dict:
    """跨运行的会议总览。

    进度条、状态这些在 run 页里看，但「我这段时间开了哪些会、哪些卡住了」需要
    一个不依赖 run_id 的入口——就是这里。按 id 倒序，最新的在前。
    """
    page = max(1, min(limit, 500))
    skip = max(0, offset)
    with session_scope() as s:
        query = s.query(Meeting, Run).join(Run, Run.id == Meeting.run_id)
        if status:
            query = query.filter(Meeting.status == status)
        if protocol:
            query = query.filter(Meeting.protocol == protocol)
        if run_id:
            query = query.filter(Meeting.run_id == run_id)
        total = query.count()
        rows = query.order_by(Meeting.id.desc()).limit(page).offset(skip).all()
        items = [_list_row(meeting, run) for meeting, run in rows]
    return {"items": items, "total": total}


@router.get("/runs/{run_id}/meetings")
def list_meetings(run_id: str) -> dict:
    with session_scope() as s:
        ids = [row.id for row in s.query(Meeting).filter(Meeting.run_id == run_id)
               .order_by(Meeting.id.asc()).all()]
    return {"items": [_summary(store.get_meeting(m)) for m in ids]}


@router.get("/runs/{run_id}/meetings/{meeting_id}")
def meeting_detail(run_id: str, meeting_id: int) -> dict:
    meeting = _meeting_or_404(run_id, meeting_id)
    with session_scope() as s:
        node = s.get(Node, meeting["node_id"])
        node_status = node.status if node else None
        checkpoints = [gate_payload(s, g) for g in
                       s.query(Gate).filter(Gate.node_id == meeting["node_id"])
                       .order_by(Gate.id.asc()).all()]
    # 评审意见账本累在 state 里，前端要逐条改判，所以随详情一起给出去
    issues = list((meeting.get("state") or {}).get("issues") or [])
    return {"meeting": _summary(meeting), "participants": store.list_participants(meeting_id, False),
            "decision_points": store.list_decision_points(meeting_id),
            "checkpoints": checkpoints, "turn_count": store.count_turns(meeting_id),
            "node_status": node_status, "issues": issues}


@router.get("/runs/{run_id}/meetings/{meeting_id}/turns")
def meeting_turns(run_id: str, meeting_id: int, since_seq: int = 0, limit: int = 200) -> dict:
    _meeting_or_404(run_id, meeting_id)
    items = store.list_turns(meeting_id, since_seq=since_seq, limit=max(1, min(limit, 1000)))
    return {"items": items, "last_seq": items[-1]["seq"] if items else since_seq}


@router.put("/runs/{run_id}/meetings/{meeting_id}/participants")
async def replace_participants(run_id: str, meeting_id: int, payload: RosterIn) -> dict:
    meeting = _meeting_or_404(run_id, meeting_id)
    if meeting["phase"] not in ROSTER_PHASES:
        raise HTTPException(400, "名单只能在会前准备和名单确认两步修改")
    # 先把请求全部校验完，再一次事务替换：任何一条不合法都不动库
    prompts: list[str] = []
    with session_scope() as s:
        node = s.get(Node, meeting["node_id"])
        params = dict((node.config_json or {}).get("params") or {}) if node else {}
        for item in payload.participants:
            if item.mode not in EDITABLE_MODES:
                raise HTTPException(400, f"不能指定模式为 {item.mode} 的角色")
            if item.model_id is not None:
                model = s.get(ModelEntry, item.model_id)
                if model is None or not model.enabled:
                    raise HTTPException(400, f"模型不存在或已禁用：{item.model_id}")
            prompt = item.persona
            if item.role_key:
                template = (s.query(AgentTemplate)
                            .filter(AgentTemplate.role_key == item.role_key).first())
                if template is None:
                    raise HTTPException(400, f"角色模板不存在：{item.role_key}")
                prompt = template.system_prompt
            prompts.append(prompt)
    count = sum(1 for item in payload.participants if item.mode == "participant")
    low, high = params.get("participants_min"), params.get("participants_max")
    if low is not None or high is not None:                # 运行里配了人数范围才约束
        low = max(1, int(low or 1))
        high = max(low, int(high if high is not None else low))
        if not low <= count <= high:
            raise HTTPException(400, f"参会人数须在 {low} 到 {high} 名之间")
    store.replace_participants(meeting_id, [
        {"role_key": item.role_key, "display_name": item.display_name, "mode": item.mode,
         "system_prompt": prompt, "model_id": item.model_id}
        for item, prompt in zip(payload.participants, prompts, strict=False)], EDITABLE_MODES)
    # 改名单不动账本：账本版本不变，事件带上当时的账本，前端据此刷新会议详情
    await emit(run_id, "meeting_ledger_updated", meeting["node_id"],
               {**store.ledger_snapshot(meeting_id), "roster": True})
    return {"meeting_id": meeting_id, "participants": store.list_participants(meeting_id)}


@router.patch("/runs/{run_id}/meetings/{meeting_id}/decision-points/{point_id}")
async def patch_decision_point(run_id: str, meeting_id: int, point_id: int,
                               payload: PointPatch) -> dict:
    meeting = _meeting_or_404(run_id, meeting_id)
    if meeting["status"] != "suspended":
        raise HTTPException(400, "决策点只能在会议挂起时修改")
    points = store.list_decision_points(meeting_id)
    current = next((p for p in points if p["id"] == point_id), None)
    if current is None:
        raise HTTPException(404, "决策点不存在")
    # 只改真的变了的字段：原样提交不算一次账本变化，不发事件
    changes: dict = {}
    if payload.status is not None:
        if payload.status not in EDITABLE_POINT_STATUSES:
            raise HTTPException(400, f"状态只能是 {EDITABLE_POINT_STATUSES}")
        if payload.status != current["status"]:
            changes["status"] = payload.status
    if payload.conclusion is not None and payload.conclusion != (current.get("conclusion") or ""):
        changes["conclusion"] = payload.conclusion
    if changes:
        store.update_decision_point(point_id, **changes)
        # 用户改了账本：账本版本加一并发事件，事件流与前端据此刷新
        store.bump_ledger_version(meeting_id)
        await emit(run_id, "meeting_ledger_updated", meeting["node_id"],
                   store.ledger_snapshot(meeting_id))
    return next(p for p in store.list_decision_points(meeting_id) if p["id"] == point_id)


@router.patch("/runs/{run_id}/meetings/{meeting_id}/issues/{issue_id}")
async def patch_issue(run_id: str, meeting_id: int, issue_id: str,
                      payload: IssuePatch) -> dict:
    """用户改判评审意见：只改执笔者的采纳与否，不改意见本身是否成立。"""
    meeting = _meeting_or_404(run_id, meeting_id)
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None or run.status != "waiting_human":
            raise HTTPException(400, "只有等待人工处理的运行才能改判评审意见")
    state = meeting["state"]
    issues = list(state.get("issues") or [])
    issue = next((item for item in issues if str(item.get("id")) == issue_id), None)
    if issue is None:
        raise HTTPException(404, "评审意见不存在")
    issue["accepted"] = bool(payload.accepted)
    issue["disposition"] = "用户改判：采纳" if payload.accepted else "用户改判：不采纳"
    state["issues"] = issues
    store.set_state(meeting_id, state)
    await emit(run_id, "meeting_issue_updated", meeting["node_id"], {
        "meeting_id": meeting_id, "issue_id": issue_id, "accepted": issue["accepted"],
        "disposition": issue["disposition"]})
    return issue


@router.get("/runs/{run_id}/meetings/{meeting_id}/minutes")
def meeting_minutes(run_id: str, meeting_id: int) -> dict:
    """这场会议自己写的那一版纪要：讨论会议取 discussion，评审与确认会议取 review。

    评审与确认会议共用 review 工件，所以不取最新版，只取会议状态里记下的版本
    （minutes_version，协议写纪要时记下）；还没写过的会议返回 404。
    """
    meeting = _meeting_or_404(run_id, meeting_id)
    kind = "discussion" if meeting["protocol"] == "discussion" else "review"
    version = meeting["state"].get("minutes_version")
    record = artifact_version(run_id, kind, int(version)) if version else None
    raw = read_record(record)
    if not raw:
        raise HTTPException(404, "这场会议还没有纪要")
    _meta, body = parse_front_matter(raw)
    return {"kind": kind, "version": record["version"], "body": body.strip()}


def _checkpoint_ordinal(s, run_id: str) -> int:
    """运行停在第几个确认点：按门 id 升序，取最后一个还开着的门的名次。"""
    rows = (s.query(Gate.id, Gate.status).filter(Gate.run_id == run_id)
            .order_by(Gate.id.asc()).all())
    ordinal = 0
    for index, (_gate_id, status) in enumerate(rows, start=1):
        if status == "open":
            ordinal = index
    return ordinal or len(rows) or 1


@router.post("/runs/{run_id}/meetings/{meeting_id}/intervene", status_code=201)
async def intervene(run_id: str, meeting_id: int, payload: InterveneIn) -> dict:
    meeting = _meeting_or_404(run_id, meeting_id)
    if meeting["status"] in (MEETING_COMPLETED, MEETING_ABANDONED):
        raise HTTPException(400, "会议已结束，不能再插话")
    with session_scope() as s:
        queued = s.query(func.count(MeetingIntervention.id)).filter(
            MeetingIntervention.meeting_id == meeting_id,
            MeetingIntervention.status == "queued").scalar() or 0
        run = s.get(Run, run_id)
        run_status = run.status if run is not None else ""
        checkpoint_no = _checkpoint_ordinal(s, run_id)
    if queued >= MAX_QUEUED_INTERVENTIONS:
        raise HTTPException(400, "排队中的插话过多，请等会议处理后再提交")
    intervention_id = store.queue_intervention(meeting_id, content=payload.content)
    await emit(run_id, "meeting_intervention_queued", meeting["node_id"],
               {"meeting_id": meeting_id, "intervention_id": intervention_id})
    # 已经停在确认点上：插话先排队，恢复后由会议在下一段发言前取用。409 让前端提示，
    # 而不是让用户点了没反应。
    if meeting["status"] in (MEETING_SUSPENDED, MEETING_WAITING_REWORK) or \
            run_status == "waiting_human":
        raise HTTPException(
            409, f"组会停在第 {checkpoint_no} 个确认点上，先处理确认点，插话会在恢复后生效")
    if run_status == "running":
        # 会议正在跑：叫醒编排器，下一次发言前就会取这条插话，不用等下一轮
        orchestrator.kick(run_id)
    return {"id": intervention_id, "status": "queued"}
