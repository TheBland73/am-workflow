"""Retention governance for run artefacts (#158).

Public API (package root only):

- :class:`RetentionPolicy` — the frozen ``[retention]`` policy model;
- :func:`pin_run` / :func:`unpin_run` / :func:`list_pins` — human keep marks
  stored in ``<ops_dir>/pins.json`` (never inside a run directory);
- :func:`plan_retention` / :func:`apply_retention` — dry-run plan and
  delete/archive execution over direct child run directories;
- :func:`gc_runs` — the ``se gc`` sealed-only whole-run contract;
- :func:`restore_archive` — move an archived run back under ``runs_dir``.

Governance never edits the contents of a run: it removes/moves whole run
directories, protects unsealed / needs-human / pinned runs, and records every
mutation in the append-only operations audit log (``se.ops``).
"""

from ._internal.apply import apply_retention, restore_archive
from ._internal.gc import gc_runs, parse_duration
from ._internal.pins import list_pins, pin_run, unpin_run
from ._internal.plan import plan_retention
from ._internal.policy import PINS_SCHEMA_VERSION, RETENTION_PLAN_SCHEMA_VERSION, RetentionPolicy

__all__ = [
    "PINS_SCHEMA_VERSION",
    "RETENTION_PLAN_SCHEMA_VERSION",
    "RetentionPolicy",
    "apply_retention",
    "gc_runs",
    "list_pins",
    "parse_duration",
    "pin_run",
    "plan_retention",
    "restore_archive",
    "unpin_run",
]
