"""Usage observability package (#157): contract, aggregation and read-only queries.

Public API (package root only):

- ``USAGE_RECORD_SCHEMA`` / ``USAGE_SUMMARY_SCHEMA`` — JSON Schema constants
  (``usage-record/1`` / ``usage-summary/1``), single source of the contract;
- ``validate_usage_record`` / ``validate_usage_summary`` — raise ``ValueError``
  with the offending field path when a value violates the contract;
- ``summarize_usage`` — aggregate validated records into a summary;
- ``load_usage`` / ``load_usage_summary`` — read ``usage.jsonl`` / ``usage.json``
  from a run directory without writing anything.

Usage data is a side ledger: it never participates in ticket/run verdicts and
never enters ``state.json`` or ``events.jsonl`` (D-105).
"""

from ._internal.contract import (
    MAX_RETENTION_DAYS,
    USAGE_ERROR_CODES,
    USAGE_EXECUTORS,
    USAGE_RECORD_SCHEMA,
    USAGE_RECORD_SCHEMA_VERSION,
    USAGE_REPORTERS,
    USAGE_STATUSES,
    USAGE_SUMMARY_SCHEMA,
    USAGE_SUMMARY_SCHEMA_VERSION,
    validate_usage_record,
    validate_usage_summary,
)
from ._internal.summary import load_usage, load_usage_summary, summarize_usage
from ._internal.ledger import record_usage
from ._internal.query import render_usage_summary, summary_for_run
from ._internal.retention import prune_usage

__all__ = [
    "MAX_RETENTION_DAYS",
    "USAGE_ERROR_CODES",
    "USAGE_EXECUTORS",
    "USAGE_RECORD_SCHEMA",
    "USAGE_RECORD_SCHEMA_VERSION",
    "USAGE_REPORTERS",
    "USAGE_STATUSES",
    "USAGE_SUMMARY_SCHEMA",
    "USAGE_SUMMARY_SCHEMA_VERSION",
    "load_usage",
    "load_usage_summary",
    "prune_usage",
    "record_usage",
    "render_usage_summary",
    "summarize_usage",
    "summary_for_run",
    "validate_usage_record",
    "validate_usage_summary",
]
