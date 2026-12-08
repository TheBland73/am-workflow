"""只读面：组会列表、详情、回合流水。"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func

from app.api.meetings import meeting_detail
from app.artifacts.store import latest_artifact, parse_front_matter, read_record
from app.db.base import session_scope
from app.db.models import (
    Artifact,
    MeetingParticipant,
    MeetingTurn,
    Node,
    NodeAttempt,
    Run,
    Workflow,
)
from app.engine.events import load_events
from app.engine.materials import list_materials
from app.meeting import store

from .meeting_defaults import (
    EVENT_LIMIT,
    LIST_TEMPLATE_KEYS,
    _iso,
    router,
)
from .points import (
    KIND_NODE_KEYS,
    KIND_TITLES,
    _convergence,
    _points_by_meeting,
    _points_summary,
)
from .stage import (
    DONE_STATUSES,
    GATE_REJECTED,
    NODE_RUNNING_STATUSES,
    STAGES,
    _current_meeting,
    _gate_status_of,
    _human_gates,
    _meetings_of,
    _node_status_of,
    _pick_meeting,
    _requirement_ready,
    derive_stage,
)


def _run_row(s, run: Run, template_key: str) -> dict:
    return {
        "run_id": run.id,
        "idea": run.idea_text or "",
        "status": run.status,
        "phase": run.current_phase or "",
        "created_at": _iso(run.created_at),
        "finished_at": _iso(run.finished_at),
        "template_key": template_key,
    }


def _turn_counts(s, meeting_ids: list[int]) -> dict[int, int]:
    out = {meeting_id: 0 for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(MeetingTurn.meeting_id, func.count(MeetingTurn.id))
        .filter(MeetingTurn.meeting_id.in_(meeting_ids))
        .group_by(MeetingTurn.meeting_id)
        .all()
    )
    for meeting_id, count in rows:
        out[int(meeting_id)] = int(count or 0)
    return out


def _participant_counts(s, meeting_ids: list[int]) -> dict[int, int]:
    out = {meeting_id: 0 for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(MeetingParticipant.meeting_id, func.count(MeetingParticipant.id))
        .filter(MeetingParticipant.meeting_id.in_(meeting_ids),
                MeetingParticipant.status == "active")
        .group_by(MeetingParticipant.meeting_id)
        .all()
    )
    for meeting_id, count in rows:
        out[int(meeting_id)] = int(count or 0)
    return out


@router.get("/group-meetings")
def list_group_meetings(status: str | None = None, q: str | None = None,
                        limit: int = 20, offset: int = 0) -> dict:
    page = max(1, min(limit, 100))
    skip = max(0, offset)
    keyword = (q or "").strip()
    with session_scope() as s:
        query = (
            s.query(Run, Workflow.template_key)
            .join(Workflow, Workflow.id == Run.workflow_id)
            .filter(Workflow.template_key.in_(LIST_TEMPLATE_KEYS))
        )
        if status:
            query = query.filter(Run.status == status)
        if keyword:
            query = query.filter(Run.idea_text.like(f"%{keyword}%"))
        total = query.count()
        rows = (query.order_by(Run.created_at.desc(), Run.id.desc())
                .limit(page).offset(skip).all())
        runs = [_run_row(s, run, str(template_key)) for run, template_key in rows]
        run_ids = [item["run_id"] for item in runs]
        node_status = _node_status_of(s, run_ids)
        gate_status = _gate_status_of(s, run_ids)
        ready_runs = _requirement_ready(s, run_ids)
        meetings = _meetings_of(s, run_ids)
        current = {run_id: _pick_meeting(items) for run_id, items in meetings.items()}
        meeting_ids = [item["id"] for item in current.values() if item]
        points = _points_by_meeting(s, meeting_ids)
        turns = _turn_counts(s, meeting_ids)
        participants = _participant_counts(s, meeting_ids)

    items = []
    for run in runs:
        run_id = run["run_id"]
        meeting = current.get(run_id)
        meeting_id = meeting["id"] if meeting else None
        items.append({
            **run,
            "stage": derive_stage(run_status=run["status"],
                                  node_status=node_status.get(run_id) or {},
                                  gate_status=gate_status.get(run_id) or {},
                                  requirement_ready=run_id in ready_runs),
            "meeting_id": meeting_id,
            "participants": participants.get(meeting_id, 0) if meeting_id else 0,
            "turns": turns.get(meeting_id, 0) if meeting_id else 0,
            "points": _points_summary(points.get(meeting_id, []) if meeting_id else []),
            "requirement_ready": run_id in ready_runs,
        })
    return {"items": items, "total": total}


def _stage_entries(stage: str, nodes: dict[str, dict], gate_status: dict[str, str],
                   meetings: list[dict], points: dict[int, list[dict]],
                   turns: dict[int, int]) -> list[dict]:
    by_node: dict[str, dict] = {}
    for meeting in meetings:                    # 同一个节点可能有多场会议：留最新的
        by_node[meeting["node_key"]] = meeting
    entries = []
    for key, label, node_key in STAGES:
        node = nodes.get(node_key) or {}
        node_state = str(node.get("status") or "")
        gate_state = str(gate_status.get(node_key) or "")
        meeting = by_node.get(node_key)
        meeting_id = meeting["id"] if meeting else None
        if node_state == "failed" or (gate_state == GATE_REJECTED and node_state == "pending"):
            state = "blocked"
        elif node_state in DONE_STATUSES:
            state = "done"
        elif node_state in NODE_RUNNING_STATUSES or key == stage:
            state = "active"
        else:
            state = "pending"
        entries.append({
            "key": key,
            "label": label,
            "state": state,
            "node_key": node_key,
            "node_status": node_state or None,
            "meeting_id": meeting_id,
            "turn_count": turns.get(meeting_id, 0) if meeting_id else 0,
            "points": _points_summary(points.get(meeting_id, []) if meeting_id else []),
            "owner": "human" if node.get("type") == "HUMAN_GATE" else "model",
        })
    return entries


@router.get("/group-meetings/{run_id}")
def group_meeting_detail(run_id: str) -> dict:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "组会不存在")
        workflow = s.get(Workflow, run.workflow_id)
        template_key = workflow.template_key if workflow is not None else ""
        spent = (
            s.query(func.coalesce(func.sum(NodeAttempt.tokens_in + NodeAttempt.tokens_out), 0))
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .scalar()
            or 0
        )
        run_payload = {
            "id": run.id, "idea": run.idea_text or "", "status": run.status,
            "phase": run.current_phase or "", "template_key": template_key,
            "created_at": _iso(run.created_at), "finished_at": _iso(run.finished_at),
            "budget_tokens": run.budget_tokens, "spent_tokens": int(spent or 0),
            "plan_id": run.plan_id,
        }
        nodes = {
            row.node_key: {"id": row.id, "status": row.status, "type": row.type,
                           "phase": row.phase, "name": row.name,
                           "config": dict(row.config_json or {})}
            for row in s.query(Node).filter(Node.run_id == run_id).all()
        }
        gate_status, gates = _human_gates(s, run_id)
        meetings = _meetings_of(s, [run_id])[run_id]
        meeting_ids = [item["id"] for item in meetings]
        points = _points_by_meeting(s, meeting_ids)
        turns = _turn_counts(s, meeting_ids)
        artifacts: list[dict] = []
        seen: set[str] = set()
        for row in (s.query(Artifact).filter(Artifact.run_id == run_id)
                    .order_by(Artifact.kind.asc(), Artifact.version.desc()).all()):
            if row.kind in seen:                # 每个 kind 只给最新版
                continue
            seen.add(row.kind)
            artifacts.append({
                "kind": row.kind,
                "title": KIND_TITLES.get(row.kind, row.kind),
                "node_key": KIND_NODE_KEYS.get(row.kind, ""),
                "updated_at": _iso(row.created_at),
                "artifact_id": row.id,
                "version": int(row.version or 1),
            })
        requirement_ready = "requirement" in seen

    current = _pick_meeting(meetings)
    current_points = points.get(current["id"], []) if current else []
    current_node_config = (nodes.get(current["node_key"]) or {}).get("config") if current else {}
    stage = derive_stage(run_status=run_payload["status"], node_status={
        key: str((value or {}).get("status") or "") for key, value in nodes.items()},
        gate_status=gate_status, requirement_ready=requirement_ready)
    requirement_record = latest_artifact(run_id, "requirement")
    requirement_raw = read_record(requirement_record)
    requirement_body = None
    if requirement_raw:
        _meta, requirement_body = parse_front_matter(requirement_raw)
    return {
        "run": run_payload,
        "stage": stage,
        "stages": _stage_entries(stage, nodes, gate_status, meetings, points, turns),
        "meeting": meeting_detail(run_id, current["id"]) if current else None,
        "meetings": [{"id": item["id"], "node_key": item["node_key"],
                      "protocol": item["protocol"], "status": item["status"],
                      "round": item["round"]} for item in meetings],
        "convergence": _convergence(current, current_node_config or {}, current_points),
        "gates": gates,
        "artifacts": artifacts,
        "requirement": {"content": (requirement_body or "").strip() or None},
        "materials": list_materials(run_id),
        "events": load_events(run_id)[-EVENT_LIMIT:],
    }


@router.get("/group-meetings/{run_id}/turns")
def group_meeting_turns(run_id: str, since_seq: int = 0, limit: int = 200) -> dict:
    meeting = _current_meeting(run_id)
    if meeting is None:                         # 还没开会：给空结构，不当错误
        return {"meeting_id": None, "status": "", "round": 0, "items": []}
    items = store.list_turns(meeting["id"], since_seq=since_seq,
                             limit=max(1, min(limit, 1000)))
    # 群聊流按「发言人」展示，前端读 speaker；原生的 speaker_name 一并保留，
    # 这样这份 items 与 /runs/{id}/meetings/{mid}/turns 逐字段对得上。
    items = [{**item, "speaker": item.get("speaker_name")} for item in items]
    return {"meeting_id": meeting["id"], "status": meeting["status"],
            "round": meeting["round"], "items": items}
