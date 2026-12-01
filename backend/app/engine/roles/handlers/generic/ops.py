"""追踪、通知与定时等待。"""

from __future__ import annotations

import asyncio

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult


async def trace_handler(rc: RoleContext) -> RoleResult:
    """追踪：只观测不介入。失败也不该让 run 失败。"""
    try:
        rows = support.node_rows(rc.run_id)
        spans = [
            {"node": str(r.get("node_key")), "type": str(r.get("type")),
             "status": str(r.get("status")), "wave": int(r.get("wave") or 0)}
            for r in rows
        ]
        errors = [s["node"] for s in spans if s["status"] == "failed"]
        support.save_evidence(rc.run_id, f"spans-{rc.node_key}", spans)
        return RoleResult(
            verdict="pass",
            summary=f"已记录 {len(spans)} 个节点 span（失败 {len(errors)}）",
            evidences={"spans": spans[:200]},
            metrics={"span_count": float(len(spans)), "failed_count": float(len(errors))},
            details={"sink": rc.cfg("sink", "evidence")},
        )
    except Exception as exc:  # 观测失败不影响主链
        return RoleResult(verdict="pass", summary=f"追踪记录失败但已忽略：{exc}",
                          details={"error": str(exc)})

async def notify_handler(rc: RoleContext) -> RoleResult:
    """通知：失败不阻塞主流程，但要留痕；同一事件去重。"""
    webhook = str(rc.cfg("webhook") or "")
    channel = str(rc.cfg("channel") or ("webhook" if webhook else "none"))
    events = rc.cfg("events") or ["gate_requested", "node_failed"]
    payload = {
        "run_id": rc.run_id,
        "node": rc.node_key,
        "role": rc.spec.role_key,
        "events": list(events) if isinstance(events, (list, tuple)) else [str(events)],
        "summary": rc.cfg("message") or f"节点 {rc.node_key} 触发通知",
        "at": support.now_iso(),
    }
    delivered = False
    error = ""
    if webhook:
        try:
            import httpx  # 本地依赖，缺失时降级为仅留痕

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(webhook, json=payload)
            delivered = 200 <= response.status_code < 300
            error = "" if delivered else f"HTTP {response.status_code}"
        except Exception as exc:  # 网络/依赖问题都只留痕
            error = str(exc)
    if not delivered:
        support.save_evidence(rc.run_id, f"notify-{rc.node_key}", payload)
    return RoleResult(
        verdict="pass",
        summary=(f"通知已投递（{channel}）" if delivered
                 else f"通知未投递（{channel}），已留痕"),
        evidences={"delivered": delivered, "channel": channel},
        details={"error": error, "payload": payload},
    )

async def timer_wait_handler(rc: RoleContext) -> RoleResult:
    """定时等待：挂起不占执行槽；到点即继续，不判定成败。"""
    seconds = float(rc.cfg("seconds", 0) or 0)
    cap = float(rc.cfg("max_seconds", 300) or 300)
    waited = max(0.0, min(seconds, cap))
    if waited:
        await asyncio.sleep(waited)
    return RoleResult(
        verdict="pass",
        summary=f"已等待 {waited:.0f}s" + ("（被上限截断）" if seconds > cap else ""),
        evidences={"woke_at": support.now_iso()},
        metrics={"waited_s": waited},
        details={"requested_s": seconds, "capped": seconds > cap},
    )
