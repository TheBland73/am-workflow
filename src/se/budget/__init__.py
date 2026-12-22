"""Budget governance for run token / USD spend (#158).

Public API (package root only):

- :class:`BudgetPolicy` — the frozen ``[budget]`` policy model;
- :func:`record_spend` / :func:`load_ledger` — append-only spend ledger under
  ``<ops_dir>/budget/ledger.jsonl`` (never inside a run directory);
- :func:`evaluate_budget` / :func:`render_budget_status` — scope totals
  (run / ticket / role / global) and warn/exceeded breaches;
- :func:`reconcile_statement` / :func:`jsonl_statement_adapter` /
  :func:`csv_statement_adapter` — pluggable provider-bill reconciliation.
"""

from ._internal.ledger import (
    budget_dir,
    evaluate_budget,
    ledger_path,
    load_ledger,
    record_spend,
)
from ._internal.render import render_budget_status
from ._internal.policy import (
    BUDGET_STATUS_SCHEMA_VERSION,
    RECONCILE_SCHEMA_VERSION,
    SPEND_SCHEMA_VERSION,
    BudgetPolicy,
)
from ._internal.reconcile import (
    csv_statement_adapter,
    jsonl_statement_adapter,
    reconcile_statement,
)

__all__ = [
    "BUDGET_STATUS_SCHEMA_VERSION",
    "RECONCILE_SCHEMA_VERSION",
    "SPEND_SCHEMA_VERSION",
    "BudgetPolicy",
    "budget_dir",
    "csv_statement_adapter",
    "evaluate_budget",
    "jsonl_statement_adapter",
    "ledger_path",
    "load_ledger",
    "reconcile_statement",
    "record_spend",
    "render_budget_status",
]
