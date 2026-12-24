"""Frozen acceptance ledger; never reads a coder's self-report as evidence."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..probe import ProbeRunner
from ..probe._internal import inline_python_code, parse_blocks, split_command

CONTRACT_PATH = "acceptance/contract.json"
_FIELDS = ("requirement", "preconditions", "input", "expected", "deploy_cmd", "probe_cmd")
_PLACEHOLDERS = re.compile(r"<[^>\n]+>|\b(?:TODO|TBD|placeholder)\b|待补充|代码已实现|函数存在")
_SINKS = frozenset(
    {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "system",
        "popen",
        "urlopen",
        "urlretrieve",
        "request",
        "HTTPConnection",
        "HTTPSConnection",
        "create_connection",
        "connect",
        "sendall",
        "exec",
        "eval",
        "import_module",
        "launch",
        "goto",
        "click",
        "send_keys",
        "press",
        "wait_for_selector",
    }
)
_PROTECTED = re.compile(
    r"(^|/)(tests?|tools/verify)/|(^|/)(test_.*\.py|.*_test\.py|.*\.(test|spec)\.[jt]sx?)$"
)
_SELF_AUTHORS = frozenset({"coder", "fixer", "implementer"})


class AcceptanceError(ValueError):
    """The acceptance contract, author boundary, or frozen evidence is invalid."""


def _digest(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _probe_problem(command: str) -> str | None:
    argv = split_command(command)
    code = inline_python_code(command)
    if code is None:
        return "probe_cmd cannot be parsed as argv" if not argv else None
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"probe_cmd has Python syntax error: {exc.msg}"
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    sinks: set[str] = set()
    for call in calls:
        if isinstance(call.func, ast.Name):
            sinks.add(call.func.id)
        elif isinstance(call.func, ast.Attribute):
            sinks.add(call.func.attr)
    if sinks & _SINKS:
        return None
    if not calls:
        return "probe_cmd is a placeholder/static-only inline probe (no runtime interaction)"
    return (
        "probe_cmd is static-only for an observable check: inline Python must exercise "
        "runtime behavior (subprocess/network/GUI/tool sink), not only inspect files or source"
    )


def _protected_files(commands: Sequence[str], project_root: Path | None) -> dict[str, str]:
    if project_root is None:
        return {}
    frozen: dict[str, str] = {}
    for command in commands:
        for token in split_command(command) or []:
            if _PROTECTED.search(token.replace("\\", "/")):
                candidate = (project_root / token).resolve()
                try:
                    relative = candidate.relative_to(project_root.resolve()).as_posix()
                except ValueError:
                    continue
                if candidate.is_file():
                    frozen[relative] = _digest(candidate.read_bytes())
    return frozen


def _build_contract(
    test_text: str, tasks: Sequence[Mapping[str, Any]], project_root: Path | None
) -> dict[str, Any]:
    blocks = parse_blocks(test_text)
    if not blocks:
        raise AcceptanceError("artifacts/test.md has no numbered TC blocks")
    contracts: list[dict[str, Any]] = []
    for tc_id, fields in blocks.items():
        for field in _FIELDS:
            value = fields.get(field, "").strip()
            if not value:
                raise AcceptanceError(f"{tc_id}: missing acceptance field {field}")
            if _PLACEHOLDERS.search(value):
                raise AcceptanceError(f"{tc_id}: placeholder or unprovable '{field}': {value!r}")
        if not split_command(fields["deploy_cmd"]):
            raise AcceptanceError(f"{tc_id}: deploy_cmd is not executable argv")
        if problem := _probe_problem(fields["probe_cmd"]):
            raise AcceptanceError(f"{tc_id}: {problem}")
        command_text = _canonical([fields["deploy_cmd"], fields["probe_cmd"]])
        contracts.append(
            {
                "id": tc_id,
                **{field: fields[field].strip() for field in _FIELDS},
                "command_sha256": _digest(command_text),
                "verification_mode": "runtime",
                "pass_condition": "deploy_cmd and probe_cmd both exit 0 with recorded runtime evidence",
                "task_ids": [],
            }
        )
    by_id = {item["id"]: item for item in contracts}
    for task in tasks:
        if task.get("kind") not in {"coding", "test-code"}:
            continue
        task_id = str(task["id"])
        anchors = task.get("anchors")
        cases = anchors.get("test_cases", []) if isinstance(anchors, Mapping) else []
        if not cases:
            raise AcceptanceError(f"acceptance mapping missing: {task_id} has no test_cases")
        for tc_id in cases:
            if tc_id not in by_id:
                raise AcceptanceError(f"acceptance mapping broken: {task_id} -> unknown {tc_id}")
            if task_id not in by_id[tc_id]["task_ids"]:
                by_id[tc_id]["task_ids"].append(task_id)
    unmapped = [tc_id for tc_id, item in by_id.items() if not item["task_ids"]]
    if unmapped:
        raise AcceptanceError(f"acceptance mapping missing: unmapped TC items {unmapped}")
    commands = [str(item[key]) for item in contracts for key in ("deploy_cmd", "probe_cmd")]
    return {
        "version": 1,
        "kind": "se.acceptance.contract",
        "frozen": True,
        "generated_by_role": "tester",
        "source": "artifacts/test.md",
        "test_md_sha256": _digest(test_text),
        "protected_files": _protected_files(commands, project_root),
        "items": contracts,
    }


def _read_contract(run_dir: Path) -> tuple[dict[str, Any], str]:
    path = run_dir / CONTRACT_PATH
    try:
        raw = path.read_bytes()
        contract = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AcceptanceError(f"frozen acceptance contract unreadable: {exc}") from exc
    if not isinstance(contract, dict) or not contract.get("frozen"):
        raise AcceptanceError("acceptance contract is not frozen")
    return contract, _digest(raw)


def _state_pointer(state: Mapping[str, Any]) -> Mapping[str, Any]:
    pointer = state.get("acceptance")
    if not isinstance(pointer, Mapping) or pointer.get("path") != CONTRACT_PATH:
        raise AcceptanceError("state has no frozen acceptance pointer")
    return pointer


def _check_frozen(run_dir: Path, state: Mapping[str, Any]) -> dict[str, Any]:
    contract, raw_digest = _read_contract(run_dir)
    pointer = _state_pointer(state)
    if pointer.get("sha256") != raw_digest:
        raise AcceptanceError("frozen acceptance contract sha256 mismatch (contract was rewritten)")
    try:
        test_text = (run_dir / "artifacts" / "test.md").read_text(encoding="utf-8")
    except OSError as exc:
        raise AcceptanceError(f"frozen test document unreadable: {exc}") from exc
    if _digest(test_text) != contract.get("test_md_sha256"):
        raise AcceptanceError(
            "frozen verification document changed: artifacts/test.md sha256 mismatch; "
            "implementation must not rewrite acceptance assertions or thresholds"
        )
    for item in contract.get("items", []):
        expected = _digest(_canonical([item["deploy_cmd"], item["probe_cmd"]]))
        if expected != item.get("command_sha256"):
            raise AcceptanceError(f"{item.get('id')}: frozen command hash mismatch")
    return contract


def freeze_contract(
    run_dir: str | Path,
    tasks: Sequence[Mapping[str, Any]],
    *,
    author: str = "tester",
    project_root: str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and freeze independent acceptance before any implementation runs.

    Returns ``(contract, state_pointer)``. Calling again is idempotent only when
    the test document and mappings are unchanged; an implementer cannot revise it.
    """
    if author in _SELF_AUTHORS:
        raise AcceptanceError(f"{author} must not author or rewrite frozen acceptance")
    if author != "tester":
        raise AcceptanceError(f"only the non-implementing tester can freeze checks, got {author!r}")
    root = Path(run_dir)
    test_text = (root / "artifacts" / "test.md").read_text(encoding="utf-8")
    contract = _build_contract(test_text, tasks, Path(project_root) if project_root else None)
    raw = json.dumps(contract, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    path = root / CONTRACT_PATH
    if path.exists():
        existing, existing_digest = _read_contract(root)
        if existing == contract:
            return existing, {"path": CONTRACT_PATH, "sha256": existing_digest}
        raise AcceptanceError(
            "frozen acceptance contract already exists; use tester/arbiter revision"
        )
    _write(path, raw)
    pointer = {"path": CONTRACT_PATH, "sha256": _digest(raw)}
    _write(
        root / "acceptance" / "revisions.jsonl",
        json.dumps(
            {
                "revision": 1,
                "author": author,
                "sha256": pointer["sha256"],
                "reason": "initial independent acceptance freeze",
            },
            ensure_ascii=False,
        )
        + "\n",
    )
    return contract, pointer


def revise_contract(
    run_dir: str | Path,
    state: Mapping[str, Any],
    revised_test_md: str,
    *,
    revised_by: str,
    reason: str,
    tasks: Sequence[Mapping[str, Any]],
    project_root: str | Path | None = None,
) -> dict[str, Any]:
    """Explicit test-defect/requirement revision; product implementers have no lane here."""
    if revised_by not in {"tester", "acceptance-arbiter"}:
        raise AcceptanceError(f"{revised_by} must not revise frozen acceptance")
    if not reason.strip():
        raise AcceptanceError("acceptance revision requires a recorded reason")
    root = Path(run_dir)
    old, old_digest = _read_contract(root)
    contract = _build_contract(revised_test_md, tasks, Path(project_root) if project_root else None)
    raw = json.dumps(contract, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    _write(root / "artifacts" / "test.md", revised_test_md)
    _write(root / CONTRACT_PATH, raw)
    pointer = {"path": CONTRACT_PATH, "sha256": _digest(raw)}
    revisions = root / "acceptance" / "revisions.jsonl"
    prior = [
        json.loads(line) for line in revisions.read_text(encoding="utf-8").splitlines() if line
    ]
    record = {
        "revision": len(prior) + 1,
        "author": revised_by,
        "reason": reason.strip(),
        "previous_sha256": old_digest,
        "sha256": pointer["sha256"],
        "changed_items": [item["id"] for item in old["items"] if item not in contract["items"]],
    }
    with revisions.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return pointer


def verify_contract(
    run_dir: str | Path, state: Mapping[str, Any], *, worktree: str | Path | None = None
) -> dict[str, Any]:
    """Fail closed on changed tests, changed frozen scripts, or a changed contract."""
    root = Path(run_dir)
    contract = _check_frozen(root, state)
    if worktree is not None:
        for relative, expected in contract.get("protected_files", {}).items():
            path = Path(worktree) / relative
            if not path.is_file() or _digest(path.read_bytes()) != expected:
                raise AcceptanceError(
                    f"frozen verification file changed by implementation: {relative}"
                )
    return contract


def run_acceptance(
    run_dir: str | Path,
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    ticket: Mapping[str, Any],
    *,
    timeout_s: float,
) -> dict[str, Any]:
    """Execute every mapped frozen item in the implementation worktree and persist raw evidence."""
    root = Path(run_dir)
    worktree = Path(str(ticket.get("worktree") or ""))
    if not str(worktree) or not worktree.is_dir():
        return {
            "passed": False,
            "reason": "independent acceptance has no implementation worktree",
            "items": [],
            "evidence": None,
        }
    try:
        contract = verify_contract(root, state, worktree=worktree)
    except AcceptanceError as exc:
        return {"passed": False, "reason": str(exc), "items": [], "evidence": None}
    safe_task = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(task["id"]))
    attempt = int(ticket.get("attempt_no", 1))
    evidence_dir = root / "acceptance" / "evidence" / safe_task / f"a{attempt}"
    items = [item for item in contract["items"] if str(task["id"]) in item["task_ids"]]
    if not items:
        return {
            "passed": False,
            "reason": f"acceptance mapping missing for task {task['id']}",
            "items": [],
            "evidence": None,
        }
    records: list[dict[str, Any]] = []
    failed: list[str] = []
    for item in items:
        tc_id = item["id"]
        run_id = f"acceptance-{safe_task}-a{attempt}-{tc_id}"
        runner_ticket = {"id": run_id, "anchors": {"test_cases": [tc_id]}}
        rc = ProbeRunner(timeout_s=timeout_s, cwd=worktree)(runner_ticket, root)
        log_dir = root / "logs" / run_id
        try:
            result = json.loads((log_dir / "probe-result.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            result = {
                "status": "evidence_error",
                "exit_code": rc,
                "error": str(exc),
                "commands": [],
            }
        record = {
            "version": 1,
            "kind": "independent_acceptance_evidence",
            "task_id": str(task["id"]),
            "ticket_id": str(ticket["id"]),
            "attempt_no": attempt,
            "test_case": tc_id,
            "requirement": item["requirement"],
            "expected": item["expected"],
            "pass_condition": item["pass_condition"],
            "command_sha256": item["command_sha256"],
            "deploy_cmd": item["deploy_cmd"],
            "probe_cmd": item["probe_cmd"],
            "exit_code": rc,
            "runner": result,
            "stdout_log": f"logs/{run_id}/stdout.log",
            "stderr_log": f"logs/{run_id}/stderr.log",
            "passed": rc == 0 and result.get("status") == "passed" and result.get("exit_code") == 0,
            "recorded_by": "acceptance verifier (independent of coder self_report)",
        }
        path = evidence_dir / f"{tc_id}.json"
        _write(path, json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
        records.append(
            {
                "id": tc_id,
                "passed": record["passed"],
                "exit_code": rc,
                "evidence": path.relative_to(root).as_posix(),
                "command_sha256": item["command_sha256"],
            }
        )
        if not record["passed"]:
            failed.append(f"{tc_id} (exit {rc}, evidence {path.relative_to(root).as_posix()})")
    outcome = {
        "passed": not failed,
        "reason": None if not failed else "independent acceptance failed: " + ", ".join(failed),
        "items": records,
        "evidence": evidence_dir.relative_to(root).as_posix(),
    }
    _write(evidence_dir / "summary.json", json.dumps(outcome, ensure_ascii=False, indent=2) + "\n")
    return outcome
