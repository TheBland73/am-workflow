"""Human rendering for budget status reports (#158)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def render_budget_status(status: Mapping[str, Any]) -> str:
    """Render a compact human summary of :func:`evaluate_budget` output."""
    lines = [
        f"budget · enabled={status.get('enabled')} · "
        f"global tokens={status.get('global', {}).get('tokens', 0)} "
        f"cost_usd={status.get('global', {}).get('cost_usd', 0.0)} "
        f"runs={status.get('global', {}).get('runs', 0)}",
    ]
    run = status.get("run")
    if isinstance(run, Mapping):
        lines.append(
            f"run {run.get('run_id')} · tokens={run.get('tokens', 0)} "
            f"cost_usd={run.get('cost_usd', 0.0)} records={run.get('records', 0)}"
        )
        tickets = status.get("by_ticket") or {}
        if tickets:
            lines.append("by_ticket:")
            for ticket, bucket in tickets.items():
                lines.append(
                    f"  - {ticket} tokens={bucket.get('tokens', 0)} "
                    f"cost_usd={bucket.get('cost_usd', 0.0)} role={bucket.get('role')}"
                )
        roles = status.get("by_role") or {}
        if roles:
            lines.append("by_role:")
            for role, bucket in roles.items():
                lines.append(
                    f"  - {role} tokens={bucket.get('tokens', 0)} cost_usd={bucket.get('cost_usd', 0.0)}"
                )
    breaches = status.get("breaches") or []
    if not breaches:
        lines.append("breaches: 无（未触发预算告警/超限）")
    else:
        lines.append(f"breaches: {len(breaches)}（exceeded={status.get('exceeded')}）")
        for item in breaches:
            label = item["scope"] + (f":{item['key']}" if item.get("key") else "")
            lines.append(
                f"  - [{item['state']}] {label} {item['metric']} "
                f"spent={item['spent']} limit={item['limit']} ratio={item['ratio']:.3f}"
            )
    return "\n".join(lines)
