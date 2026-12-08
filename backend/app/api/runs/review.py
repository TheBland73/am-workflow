"""评审面：运行级评审报告与驳回重跑。"""

from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.artifacts.store import (
    latest_artifact,
    parse_front_matter,
    read_artifact,
    read_record,
)
from app.db.base import session_scope
from app.db.models import (
    Meeting,
    Node,
    Run,
)
from app.engine.gates import GateError
from app.engine.orchestrator import orchestrator

from .run_payload import (
    router,
)

_PASS_VERDICTS = ("pass", "accept", "conditional")


def _front_review_reports(run_id: str) -> list[dict]:
    """前半段写出评审/确认报告的会议，按会议先后排列。

    报告正文写在 review 工件里（front-matter 的 review_type 区分评审与确认报告），
    版本记在会议状态 minutes_version；结论、意见/待办、摘要与阻塞数是写报告时
    记进会议状态的。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            return []
        nodes = {row.id: row for row in s.query(Node).filter(Node.run_id == run_id)}
        meetings = (s.query(Meeting)
                    .filter(Meeting.run_id == run_id, Meeting.protocol.in_(("review", "confirm")))
                    .order_by(Meeting.id.asc()).all())
        reports = []
        for row in meetings:
            state = dict(row.state_json or {})
            if not state.get("minutes_version"):
                continue
            node = nodes.get(row.node_id)
            if node is None:
                continue
            verdict_raw = str(state.get("verdict") or "")
            reports.append({
                "node_id": row.node_id, "node_key": node.node_key, "node_name": node.name,
                "node_status": node.status, "order_index": node.order_index,
                "max_rounds": int((node.config_json or {}).get("max_rounds") or 3),
                "meeting_id": row.id, "round": int(row.round or 1),
                "review_type": "requirement" if row.protocol == "confirm" else "proposal",
                "version": int(state.get("minutes_version") or 0),
                "verdict_raw": verdict_raw,
                "verdict": ("pass" if verdict_raw in _PASS_VERDICTS else "block") if verdict_raw
                           else None,
                "summary": str(state.get("summary") or ""),
                "blocking": int(state.get("blocking") or 0),
                "rows": list(state.get("issues") or []) if row.protocol == "review"
                        else list(state.get("items") or []),
                "finished_at": row.finished_at.isoformat() if row.finished_at else None,
                "run_status": run.status,
            })
    return reports


def _front_report_issues(report: dict) -> list[dict]:
    """报告里的意见/待办映射成前端问题清单的形状（task_uid 恒空：前半段没有可回退的任务）。"""
    is_requirement = report["review_type"] == "requirement"
    return [{
        "severity": str(row.get("severity") or "minor"),
        "task_uid": "",
        "file": (str(row.get("requirement") or row.get("index") or "") if is_requirement
                 else str(row.get("location") or "")),
        "message": str(row.get("problem") or ""),
        "suggestion": str(row.get("suggestion") or ""),
    } for row in report["rows"]]


@router.get("/runs/{run_id}/review")
def get_run_review(run_id: str) -> dict:
    """最新评审报告：结论、问题清单、报告正文与是否可回退。

    前半段的评审/确认报告写在 review 工件里（front-matter 的 review_type），
    结构化字段取自写出报告的那场会议的状态；旧运行的报告仍在 REVIEW 节点的
    配置里（它写的工件没有 review_type），按节点取。
    """
    reports = _front_review_reports(run_id)
    record = latest_artifact(run_id, "review")
    meta, body = {}, ""
    if record:
        raw = read_record(record)
        if raw:
            meta, body = parse_front_matter(raw)
            body = body.strip()
    if str(meta.get("review_type") or "") in ("proposal", "requirement"):
        report = next((r for r in reversed(reports)
                       if r["version"] == (record or {}).get("version")), None)
        if report is not None:
            return {
                "available": True,
                "run_id": run_id,
                "run_status": report["run_status"],
                "node_id": report["node_id"],
                "node_key": report["node_key"],
                "node_status": report["node_status"],
                "verdict": report["verdict"],
                "summary": report["summary"],
                "issues": _front_report_issues(report),
                "blocking": report["blocking"],
                "targets": [],
                "round": report["round"],
                "max_rounds": report["max_rounds"],
                "reviewed_at": report["finished_at"],
                "files": [],
                "history": [{"round": r["round"], "verdict": r["verdict"],
                             "issues": len(r["rows"]), "blocking": r["blocking"],
                             "at": r["finished_at"], "summary": r["summary"][:300]}
                            for r in reports if r["node_id"] == report["node_id"]],
                "escalated": False,
                "can_rework": False,
                "artifact": record,
                "body": body,
                "review_type": report["review_type"],
            }
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        node = (
            s.query(Node)
            .filter(Node.run_id == run_id, Node.type == "REVIEW")
            .order_by(Node.order_index.desc(), Node.id.desc())
            .first()
        )
        if node is None:
            return {"available": False, "run_id": run_id, "run_status": run.status}
        config = dict(node.config_json or {})
        report = dict(config.get("review") or {})
        issues = report.get("issues")
        if not isinstance(issues, list):
            issues = []
        payload = {
            "available": bool(report),
            "run_id": run_id,
            "run_status": run.status,
            "node_id": node.id,
            "node_key": node.node_key,
            "node_status": node.status,
            "verdict": report.get("verdict"),
            "summary": report.get("summary"),
            "issues": issues,
            "blocking": int(report.get("blocking") or 0),
            "targets": list(report.get("targets") or []),
            "round": int(config.get("round") or report.get("round") or 0),
            "max_rounds": int(config.get("max_rounds") or report.get("max_rounds") or 2),
            "reviewed_at": report.get("reviewed_at"),
            "files": list(report.get("files") or []),
            "history": list(config.get("review_history") or [])[-8:],
            "escalated": bool(config.get("escalation")),
            "can_rework": run.status in ("waiting_human", "failed") and bool(report),
        }
    payload["artifact"] = latest_artifact(run_id, "review")
    raw = read_artifact(run_id, "review")
    if raw:
        _meta, artifact_body = parse_front_matter(raw)
        payload["body"] = artifact_body.strip()
    return payload


class ReviewReworkIn(BaseModel):
    task_uids: list[str] = Field(default_factory=list)
    feedback: str | None = None


@router.post("/runs/{run_id}/review/rework")
async def rework_from_review(run_id: str, payload: ReviewReworkIn) -> dict:
    if not payload.task_uids:
        raise HTTPException(400, "至少选择一个要回退的任务")
    try:
        return await orchestrator.rework_review(run_id, payload.task_uids, payload.feedback)
    except GateError as exc:
        raise HTTPException(400, str(exc)) from exc
