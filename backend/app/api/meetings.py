"""会议的只读导出接口（run 内节点实例）。

P2-2（D6）：会议不是独立产品面。组会页、跨运行会议总览、名单/决策点/评审意见/插话的
写入接口都已删除——会议的唯一入口是 `discussion` 节点的执行（`app.engine.nodes.discussion`），
它要的名单、账本、发言都由协议自己写。

这里只剩「读」：某个 run 里有哪几场会、一场会的详情、逐条发言、纪要。留着它是因为
排障与既有用例需要一条不依赖库的观察通道；一个写接口都不许在这里加回来。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.artifacts.store import artifact_version, parse_front_matter, read_record
from app.db.base import session_scope
from app.db.models import Gate, Meeting, Node
from app.engine.gates import gate_payload
from app.meeting import store

router = APIRouter(tags=["meetings"])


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
    # 评审意见账本累在 state 里，只读导出原样给出去（改判接口已随产品面删除）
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
