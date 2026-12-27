"""Rework attempt loop and dispatch checks (D-052 / D-053 / D-058).

Internal only. One task item may be attempted ``retry_limit`` times; every
attempt starts from a worktree freshly cut from ``main`` (D-052), and a
dispatch-time configuration error never spends an attempt (D-058). Quarantine
of the last failure belongs to 14c; this module only drives the loop.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

#: spec-doc-contracts §3 / spec-orchestrator §4.1: a task id becomes a path
#: component and a ticket id prefix, so it must start with a letter and contain
#: only ``[A-Za-z0-9._-]``.
CODING_TASK_ID = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")
_REWORK_NODE_SUFFIX = {"N_code": "N_fix", "N_code_test": "N_fix_test"}


class DispatchConfigError(RuntimeError):
    """Dispatch-time configuration error (D-058): no attempt is consumed."""

    def __init__(self, message: str = "", *, recorded: bool = False) -> None:
        super().__init__(message)
        self.recorded = recorded


@dataclass(frozen=True)
class AttemptOutcome:
    """One attempt's derived result plus the worktree it ran in."""

    outcome: str
    record: dict[str, Any]
    worktree: Path | None = None
    error: str | None = None


def validate_coding_task_id(task_id: object, known: Set[str]) -> str:
    """Validate a coding task id before it reaches any path (B1 / spec-doc-contracts §3)."""
    if not isinstance(task_id, str) or CODING_TASK_ID.fullmatch(task_id) is None:
        raise DispatchConfigError(
            f"coding task id {task_id!r} does not match {CODING_TASK_ID.pattern}"
        )
    if task_id in known:
        raise DispatchConfigError(f"coding task id conflicts with an existing task: {task_id!r}")
    return task_id


def validate_task_graph(tasks: Sequence[Mapping[str, Any]]) -> None:
    """Reject a coding task graph whose deps are unknown or cyclic (D-058).

    A cycle means the run can never become dispatchable; treating it as a
    per-attempt failure would burn the budget on a configuration mistake.
    """
    dependencies = {str(task["id"]): [str(dep) for dep in task.get("deps", [])] for task in tasks}
    for task_id, deps in dependencies.items():
        unknown = [dep for dep in deps if dep not in dependencies]
        if unknown:
            raise DispatchConfigError(f"task {task_id!r} depends on unknown tasks: {unknown!r}")
    visiting: set[str] = set()
    settled: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in settled:
            return
        if task_id in visiting:
            raise DispatchConfigError(f"coding task deps form a cycle at {task_id!r}")
        visiting.add(task_id)
        for dep in dependencies[task_id]:
            visit(dep)
        visiting.remove(task_id)
        settled.add(task_id)

    for task_id in dependencies:
        visit(task_id)


def run_status_for(tasks: Sequence[Mapping[str, Any]], queue: Sequence[str]) -> str:
    """Derive run status from needs-human count and the dispatchable queue (D-057)."""
    needs_human = sum(1 for task in tasks if task.get("status") == "NEEDS_HUMAN")
    if needs_human >= 2:
        return "paused"
    if needs_human and not queue:
        return "needs_human"
    return "running"


def run_attempts(
    task: dict[str, Any],
    dispatch: Callable[[int], AttemptOutcome],
    limit: int,
    *,
    on_retry: Callable[[int, AttemptOutcome], None] | None = None,
    on_exhausted: Callable[[int, AttemptOutcome], None] | None = None,
    on_config_error: Callable[[DispatchConfigError], None] | None = None,
    before_dispatch: Callable[[int], bool] | None = None,
) -> None:
    """Drive one task item until PASS, a config error, or budget exhaustion.

    ``dispatch`` is expected to have recorded the attempt (``task["attempt"]``
    and ``task["attempts"]``) and set the derived status. A
    ``DispatchConfigError`` marks the task NEEDS_HUMAN without consuming an
    attempt (D-058). ``before_dispatch`` is the per-dispatch gate (#33): it
    runs before each attempt number is computed and returning ``False`` stops
    the loop without spending an attempt. The terminal state lives on ``task``;
    callers read that, not a return value, so no unregistered outcome names
    leak out of here.

    #34: ``task["attempt"]`` counts the budget round in use, while the new
    attempt number is ``len(task["attempts"]) + 1`` so a rerun never reuses a
    ticket id or rewrites old attempts history.
    """
    if int(task.get("attempt", 0)) >= limit:
        # A resumed task already at its budget must not spend another attempt.
        task["status"] = "NEEDS_HUMAN"
        return
    while True:
        round_no = int(task.get("attempt", 0)) + 1
        if before_dispatch is not None and not before_dispatch(round_no):
            return
        attempt_no = len(task.get("attempts", [])) + 1
        try:
            result = dispatch(attempt_no)
        except DispatchConfigError as error:
            task["status"] = "NEEDS_HUMAN"
            if on_config_error is not None and not getattr(error, "recorded", False):
                on_config_error(error)
            return
        if result.outcome == "MERGE_CONFLICT":
            # #31 / spec-orchestrator §4.5 step 7: a merge conflict stops the
            # task for human adjudication without spending another attempt.
            task["status"] = "NEEDS_HUMAN"
            return
        if result.outcome == "PASS":
            task["status"] = "DONE"
            return
        if round_no >= limit:
            task["status"] = "NEEDS_HUMAN"
            if on_exhausted is not None:
                on_exhausted(attempt_no, result)
            return
        if task.get("status") == "NEEDS_HUMAN":
            # A non-retryable verdict (for example a permanent configuration or
            # interruption stop) requires a human; do not turn it into a retry.
            return
        task["status"] = "READY"
        if on_retry is not None:
            on_retry(attempt_no, result)


def _normalize_path(value: str) -> str:
    """Strip a leading ``./`` / ``/``; git already reports POSIX separators."""
    path = value
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def _fold(value: str) -> str:
    """Windows filesystems are case-insensitive; POSIX ones are not."""
    return value.casefold() if os.name == "nt" else value


def is_allowed_path(path: str, allowed: Sequence[str]) -> bool:
    """Return whether a repo-relative *path* matches an ``allowed_files`` entry.

    ``PurePosixPath.match`` is used instead of ``fnmatch`` so ``*`` does not
    cross ``/`` (``src/*.py`` must not admit ``src/vendor/evil.py``).
    """
    normalized = _normalize_path(path)
    if not normalized:
        return False
    for pattern in allowed:
        candidate = _normalize_path(str(pattern))
        if not candidate:
            continue
        parts = PurePosixPath(candidate).parts
        if candidate.startswith("/") or ".." in parts:
            continue
        folded, folded_pattern = _fold(normalized), _fold(candidate)
        # A pattern with a separator is anchored at the repo root; one without
        # matches at any depth (like ``.gitignore``). ``full_match`` gives ``**``
        # its recursive meaning, while ``*`` still does not cross ``/``.
        if folded == folded_pattern:
            return True
        if "/" in folded_pattern:
            if PurePosixPath(folded).full_match(folded_pattern):
                return True
        elif PurePosixPath(folded).match(folded_pattern):
            return True
        if candidate.endswith("/") and folded.startswith(folded_pattern):
            return True
    return False


# Build caches generated by real toolchains are not source deliverables.  A
# coder that runs ``flutter test`` leaves hundreds of files under ``.dart_tool``
# (and ``flutter build apk`` leaves Gradle/CMake trees under ``build`` and
# ``android``); treating those as scope drift exhausted the whole retry budget
# before the actual patch could be reviewed.
_EPHEMERAL_BUILD_PREFIXES = (
    ".dart_tool/",
    "build/",
    ".gradle/",
    ".pub-cache/",
    ".idea/",
    "android/.gradle/",
    "android/.kotlin/",
    "android/build/",
    "android/app/build/",
    "android/app/.cxx/",
    "ios/Pods/",
    "macos/Pods/",
    "windows/flutter/ephemeral/",
    "linux/flutter/ephemeral/",
    "macos/Flutter/ephemeral/",
)
_EPHEMERAL_BUILD_FILES = frozenset(
    {
        ".flutter-plugins",
        ".flutter-plugins-dependencies",
        ".packages",
        ".pub-cache",
        "android/local.properties",
        "ios/Flutter/ephemeral/Flutter-Generated.xcconfig",
        "ios/Flutter/ephemeral/flutter_export_environment.sh",
    }
)


def is_ephemeral_build_artifact(path: str) -> bool:
    """Return whether *path* is disposable output from Dart/Flutter/Gradle.

    Only well-known generated locations are ignored.  Any other untracked file
    (including a source file hidden under a similarly named directory that is
    not one of these roots) still participates in the allowed-files check.
    """
    normalized = _fold(_normalize_path(path).replace("\\", "/"))
    if normalized in _EPHEMERAL_BUILD_FILES:
        return True
    return any(normalized.startswith(prefix) for prefix in _EPHEMERAL_BUILD_PREFIXES)


def drift_paths(changed: Sequence[str], allowed: Sequence[str]) -> list[str]:
    """Return source changes outside ``allowed_files`` (D-017 / §4.5).

    Standard Dart/Flutter/Gradle build caches are excluded: they are emitted by
    verification commands themselves, cannot be reviewed as product changes,
    and are not committed.  Real source drift is still rejected.
    """
    return [
        path
        for path in changed
        if not is_ephemeral_build_artifact(path) and not is_allowed_path(path, allowed)
    ]


def strip_ephemeral_diff(diff: str) -> str:
    """Remove generated build-cache sections before a diff reaches a model.

    Reviewer and fixer prompts have a finite character budget.  Hundreds of
    untracked ``.dart_tool`` files otherwise evict the actual source patch and
    make a retry depend on generated machine-specific paths.
    """
    if not diff:
        return diff
    sections = re.split(r"(?m)(?=^diff --git )", diff)
    kept: list[str] = []
    for section in sections:
        if not section:
            continue
        first_line = section.splitlines()[0]
        match = re.match(r"diff --git a/(.*?) b/", first_line)
        if match is not None and is_ephemeral_build_artifact(match.group(1)):
            continue
        kept.append(section)
    return "".join(kept)


def rework_node_id(playbook: Mapping[str, Any], attempt_no: int, code_node_id: str) -> str:
    """Return the entry node for *attempt_no*: ``execute`` first, ``retry_entry`` after."""
    if attempt_no == 1:
        return code_node_id
    entry = playbook.get("retry_entry")
    if isinstance(entry, str) and entry:
        return entry
    suffix = _REWORK_NODE_SUFFIX.get(code_node_id)
    return suffix if suffix is not None else code_node_id
