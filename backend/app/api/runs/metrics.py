"""指标面：阶段耗时、节点统计、成本。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func

from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    Event,
    Gate,
    Meeting,
    MeetingTurn,
    ModelEntry,
    Node,
    NodeAttempt,
    Run,
)

from .common import (
    router,
)
from .review import (
    _front_review_reports,
)


def _aware(value: datetime | None) -> datetime | None:
    """SQLite 读回的 DateTime 可能丢 tzinfo，统一按 UTC 处理后再做差。"""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _span_ms(start: datetime | None, end: datetime | None) -> int:
    a, b = _aware(start), _aware(end)
    if a is None or b is None:
        return 0
    return max(0, int((b - a).total_seconds() * 1000))


@router.get("/runs/{run_id}/metrics")
def run_metrics(run_id: str) -> dict:
    """运行指标：耗时、重试、token/成本、门等待。供看板与回归对比使用。"""
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        nodes = (
            s.query(Node).filter(Node.run_id == run_id)
            .order_by(Node.order_index.asc(), Node.id.asc()).all()
        )
        node_ids = [n.id for n in nodes]
        attempts = (
            s.query(NodeAttempt)
            .filter(NodeAttempt.node_id.in_(node_ids))
            .order_by(NodeAttempt.node_id.asc(), NodeAttempt.attempt_no.asc())
            .all()
        ) if node_ids else []
        gates = s.query(Gate).filter(Gate.run_id == run_id).all()
        events = int(s.query(func.count(Event.id)).filter(Event.run_id == run_id).scalar() or 0)
        review_data = [
            {
                "node_id": n.id, "node_key": n.node_key, "name": n.name,
                "round": int((n.config_json or {}).get("round") or 0),
                "max_rounds": int((n.config_json or {}).get("max_rounds") or 2),
                "report": dict((n.config_json or {}).get("review") or {}),
                "history": list((n.config_json or {}).get("review_history") or []),
            }
            for n in nodes if n.type == "REVIEW"
        ]
        prices = {
            row.id: (float(row.price_in or 0), float(row.price_out or 0))
            for row in s.query(ModelEntry).all()
        }
        compactions = int(
            s.query(func.count(Event.id))
            .filter(Event.run_id == run_id, Event.type == "context_compacted").scalar() or 0)
        cached_tokens = int(
            s.query(func.coalesce(func.sum(NodeAttempt.cached_tokens), 0))
            .filter(NodeAttempt.node_id.in_(node_ids)).scalar() or 0) if node_ids else 0
        meeting_total = int(
            s.query(func.count(Meeting.id)).filter(Meeting.run_id == run_id).scalar() or 0)
        meeting_turns = int(
            s.query(func.count(MeetingTurn.id))
            .join(Meeting, Meeting.id == MeetingTurn.meeting_id)
            .filter(Meeting.run_id == run_id, MeetingTurn.content != "").scalar() or 0)
        run_created, run_finished, run_status = run.created_at, run.finished_at, run.status

    by_node: dict[int, list[NodeAttempt]] = {}
    for attempt in attempts:
        by_node.setdefault(attempt.node_id, []).append(attempt)

    per_node: list[dict] = []
    durations: list[int] = []
    retries = 0
    tokens_in = tokens_out = 0
    cost = 0.0
    status_counts = {"total": len(nodes), "done": 0, "failed": 0, "running": 0,
                     "pending": 0, "waiting_human": 0, "skipped": 0}
    for n in nodes:
        rows = by_node.get(n.id, [])
        node_ms = 0
        n_in = n_out = 0
        for a in rows:
            if a.status == "running":
                dur = _span_ms(a.started_at, now)
            else:
                dur = _span_ms(a.started_at, a.finished_at)
            node_ms += dur
            durations.append(dur)
            a_in, a_out = int(a.tokens_in or 0), int(a.tokens_out or 0)
            n_in += a_in
            n_out += a_out
            price = prices.get(a.model_id) if a.model_id else None
            if price:
                cost += a_in / 1_000_000 * price[0] + a_out / 1_000_000 * price[1]
        retries += max(0, len(rows) - 1)
        tokens_in += n_in
        tokens_out += n_out
        status_counts[n.status] = status_counts.get(n.status, 0) + 1
        last = rows[-1] if rows else None
        per_node.append({
            "node_key": n.node_key, "type": n.type, "name": n.name, "phase": n.phase,
            "status": n.status, "attempts": len(rows), "retries": max(0, len(rows) - 1),
            "exec_ms": node_ms, "tokens_in": n_in, "tokens_out": n_out,
            "last_error": (last.error[:500] if last and last.error else None),
        })

    durations.sort()
    stale_before = now - timedelta(seconds=float(settings.attempt_stale_s))
    stale_attempts = sum(
        1 for a in attempts
        if a.status == "running"
        and (_aware(a.heartbeat_at) or _aware(a.started_at) or now) < stale_before
    )
    decided = [g for g in gates if g.decided_at is not None]
    decision_ms = [_span_ms(g.created_at, g.decided_at) for g in decided]
    open_wait_ms = [_span_ms(g.created_at, now) for g in gates if g.status == "open"]
    gate_counts = {"total": len(gates), "open": 0, "approved": 0, "rejected": 0}
    for g in gates:
        gate_counts[g.status] = gate_counts.get(g.status, 0) + 1
    # 确认点按判定者分：模型以 model: 前缀认，程序是 program/proxy，其余算人工，没决定的是开着
    checkpoints = {"human": 0, "program": 0, "model": 0, "open": 0}
    for gate in gates:
        decided_by = str(gate.decided_by or "")
        if gate.status == "open":
            checkpoints["open"] += 1
        elif decided_by.startswith("model:"):
            checkpoints["model"] += 1
        elif decided_by in ("program", "proxy"):
            checkpoints["program"] += 1
        else:
            checkpoints["human"] += 1

    # 评审指标：轮次、一次通过、阻塞/问题分布、评审耗时。
    severities = {"blocker": 0, "major": 0, "minor": 0}
    review_nodes: list[dict] = []
    review_ms: list[int] = []
    for item in review_data:
        rows = by_node.get(item["node_id"], [])
        ms = [_span_ms(a.started_at, a.finished_at) for a in rows]
        review_ms.extend(ms)
        report = item["report"]
        issues = report.get("issues")
        if not isinstance(issues, list):
            issues = []
        for issue in issues:
            severity = str(issue.get("severity") or "minor")
            severities[severity] = severities.get(severity, 0) + 1
        history = item["history"]
        review_nodes.append({
            "node_key": item["node_key"], "name": item["name"],
            "verdict": report.get("verdict"),
            "round": item["round"] or int(report.get("round") or 0),
            "max_rounds": item["max_rounds"] or int(report.get("max_rounds") or 2),
            "issues": len(issues), "blocking": int(report.get("blocking") or 0),
            "summary": str(report.get("summary") or ""), "reviewed_at": report.get("reviewed_at"),
            "attempts": len(rows), "exec_ms": sum(ms),
            "blocks": sum(1 for h in history if str(h.get("verdict")) == "block"),
            "history": history[-8:],
        })
    # 前半段的评审/确认会议：每个节点取最近一场写出报告的会议，历史按会议先后。
    # 一场运行不会同时有 REVIEW 节点与会议报告，两段不会重复计数。
    front_reports = _front_review_reports(run_id)
    front_by_node: dict[int, list[dict]] = {}
    for report in front_reports:
        front_by_node.setdefault(report["node_id"], []).append(report)
    for node_id in sorted(front_by_node, key=lambda nid: front_by_node[nid][0]["order_index"]):
        rows = front_by_node[node_id]
        latest = rows[-1]
        node_rows = by_node.get(node_id, [])
        ms = [_span_ms(a.started_at, a.finished_at) for a in node_rows]
        review_ms.extend(ms)
        for issue in latest["rows"]:
            severity = str(issue.get("severity") or "minor")
            severities[severity] = severities.get(severity, 0) + 1
        review_nodes.append({
            "node_key": latest["node_key"], "name": latest["node_name"],
            "verdict": latest["verdict"],
            "round": latest["round"], "max_rounds": latest["max_rounds"],
            "issues": len(latest["rows"]), "blocking": latest["blocking"],
            "summary": latest["summary"], "reviewed_at": latest["finished_at"],
            "attempts": len(node_rows), "exec_ms": sum(ms),
            "blocks": sum(1 for r in rows if r["verdict"] == "block"),
            "history": [{"round": r["round"], "verdict": r["verdict"], "issues": len(r["rows"]),
                         "blocking": r["blocking"], "at": r["finished_at"],
                         "summary": r["summary"][:300]} for r in rows],
        })
    latest_review = review_nodes[-1] if review_nodes else None
    first_pass = bool(
        latest_review
        and latest_review["verdict"] == "pass"
        and latest_review["round"] == 1
        and latest_review["blocks"] == 0
    )
    rework_count = max(0, (latest_review["round"] - 1)) if latest_review else 0

    return {
        "run_id": run_id,
        "status": run_status,
        "wall_ms": _span_ms(run_created, run_finished or now),
        "nodes": status_counts,
        "execution": {
            "attempts": len(attempts),
            "retries": retries,
            "busy_ms": sum(durations),
            "avg_attempt_ms": int(sum(durations) / len(durations)) if durations else 0,
            "p95_attempt_ms": durations[min(len(durations) - 1, int(len(durations) * 0.95))]
            if durations else 0,
            "max_attempt_ms": durations[-1] if durations else 0,
            "stale_attempts": stale_attempts,
        },
        "usage": {
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "total": tokens_in + tokens_out,
            "estimated_cost": round(cost, 6),
        },
        "gates": {
            **gate_counts,
            "avg_decision_ms": int(sum(decision_ms) / len(decision_ms)) if decision_ms else 0,
            "open_wait_ms": sum(open_wait_ms),
        },
        "context": {
            "compactions": compactions,
            "cached_tokens": cached_tokens,
            "cache_hit_rate": round(cached_tokens / tokens_in, 4) if tokens_in else 0,
        },
        "meetings": {
            "total": meeting_total,
            "turns": meeting_turns,
            "checkpoints": checkpoints,
        },
        "events": events,
        "review": {
            "total": len(review_nodes),
            "verdict": latest_review["verdict"] if latest_review else None,
            "round": latest_review["round"] if latest_review else 0,
            "max_rounds": latest_review["max_rounds"] if latest_review else 0,
            "first_pass": first_pass,
            "rework_count": rework_count,
            "blocks": latest_review["blocks"] if latest_review else 0,
            "issues": latest_review["issues"] if latest_review else 0,
            "blocking": latest_review["blocking"] if latest_review else 0,
            "severities": severities,
            "avg_review_ms": int(sum(review_ms) / len(review_ms)) if review_ms else 0,
            "nodes": review_nodes,
        },
        "per_node": per_node,
    }
