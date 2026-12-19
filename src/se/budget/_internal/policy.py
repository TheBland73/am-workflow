"""Budget policy model and shared version constants (#158)."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone

BUDGET_STATUS_SCHEMA_VERSION = "budget-status/1"
SPEND_SCHEMA_VERSION = "budget-spend/1"
RECONCILE_SCHEMA_VERSION = "budget-reconcile/1"

ON_EXCEED_ACTIONS = ("warn", "pause", "reject")

TOKEN_FIELDS = ("run_tokens", "ticket_tokens", "role_tokens", "global_tokens")
USD_FIELDS = ("run_cost_usd", "ticket_cost_usd", "role_cost_usd", "global_cost_usd")


@dataclasses.dataclass(frozen=True, slots=True)
class BudgetPolicy:
    """Configurable token / USD budgets across four scopes.

    ``0`` / ``0.0`` disables that particular limit; ``enabled=False`` (the
    default) disables both enforcement and breach evaluation entirely.
    ``on_exceed`` selects the gate action: ``warn`` only audits, ``pause``
    pauses the run (one grace dispatch after an explicit ``resume``), and
    ``reject`` refuses the dispatch via the existing dispatch-config-error path.
    """

    enabled: bool = False
    on_exceed: str = "pause"
    warn_percent: int = 80
    run_tokens: int = 0
    run_cost_usd: float = 0.0
    ticket_tokens: int = 0
    ticket_cost_usd: float = 0.0
    role_tokens: int = 0
    role_cost_usd: float = 0.0
    global_tokens: int = 0
    global_cost_usd: float = 0.0


def parse_now(now: str | datetime | None) -> datetime:
    """Normalise None / ISO string / datetime to an aware UTC datetime."""
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)
    if isinstance(now, str):
        text = now.strip()
        if not text:
            raise ValueError("now 不能为空字符串")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"now 必须是 ISO-8601 时间，当前为 {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    raise TypeError(f"now 必须是 ISO 字符串或 datetime，当前为 {type(now).__name__}")


def iso_utc(moment: datetime) -> str:
    """Format an aware datetime as UTC ISO-8601 with a ``Z`` suffix."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
