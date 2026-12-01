"""决策点汇总：立场计数、收敛度、按会议归组。"""

from __future__ import annotations

from app.db.models import (
    MEETING_ABANDONED,
    MEETING_COMPLETED,
    DecisionPoint,
)

OPEN_POINT_STATUSES = ("open", "reopened")


CLOSED_POINT_STATUSES = ("agreed", "ruled")


STANCE_FIELDS = {1: "agree", 2: "reserve", 3: "abstain", 4: "need_info", 5: "oppose"}


ZERO_STANCES = {"agree": 0, "reserve": 0, "abstain": 0, "need_info": 0, "oppose": 0}


CLOSURE_ALIASES = {"all_agreed": "unanimous", "unanimous": "unanimous",
                   "no_objection": "no_objection", "facilitator_rules": "facilitator_rules"}


KIND_TITLES = {"idea": "想法", "discussion": "讨论纪要", "proposal": "建设方案",
               "review": "评审报告", "requirement": "需求规格",
               "design": "设计规格", "task": "开发任务", "changelog": "交付说明"}


KIND_NODE_KEYS = {"idea": "idea", "discussion": "discuss", "proposal": "discuss",
                  "review": "review", "requirement": "requirement",
                  "design": "design", "task": "tasks", "changelog": "delivery"}


def _blank_stances() -> dict[str, int]:
    return dict(ZERO_STANCES)


def _points_summary(points: list[dict]) -> dict:
    return {
        "total": len(points),
        "agreed": sum(1 for point in points if point["status"] in CLOSED_POINT_STATUSES),
        "open": sum(1 for point in points if point["status"] in OPEN_POINT_STATUSES),
        "deferred": sum(1 for point in points if point["status"] == "deferred"),
    }


def _stance_counts(points: list[dict]) -> dict[str, int]:
    counts = _blank_stances()
    for point in points:
        for stance in (point.get("stances") or {}).values():
            field = STANCE_FIELDS.get(int((stance or {}).get("level") or 0))
            if field:
                counts[field] += 1
    return counts


def _convergence(meeting: dict | None, node_config: dict, points: list[dict]) -> dict:
    summary = _points_summary(points)
    total, agreed = summary["total"], summary["agreed"]
    if meeting is None:
        return {"protocol": "", "round": 0, "max_rounds": 0, "closed": False, **summary,
                "ratio": 0.0, "stances": _blank_stances(), "converged": False}
    config = node_config if isinstance(node_config, dict) else {}
    params = dict(config.get("params") or {})
    max_rounds = params.get("rounds_max") or config.get("max_rounds") or 0
    return {
        "protocol": meeting["protocol"],
        "round": int(meeting.get("round") or 0),
        "max_rounds": int(max_rounds or 0),
        "closed": meeting.get("status") in (MEETING_COMPLETED, MEETING_ABANDONED),
        **summary,
        "ratio": round(agreed / total, 4) if total else 0.0,
        "stances": _stance_counts(points),
        "converged": total > 0 and summary["open"] == 0,
    }


def _points_by_meeting(s, meeting_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {meeting_id: [] for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(DecisionPoint)
        .filter(DecisionPoint.meeting_id.in_(meeting_ids))
        .order_by(DecisionPoint.id.asc())
        .all()
    )
    for row in rows:
        out.setdefault(row.meeting_id, []).append({
            "id": row.id, "meeting_id": row.meeting_id, "index": row.index, "title": row.title,
            "status": row.status, "stances": dict(row.stances_json or {}),
        })
    return out
