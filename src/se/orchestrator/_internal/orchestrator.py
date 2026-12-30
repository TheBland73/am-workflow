"""Internal orchestrator (G-22, D-021); public entry is ``se.orchestrator.Orchestrator``."""

from __future__ import annotations
import dataclasses
import hashlib
import inspect
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import psutil
from ...changelog import ChangelogWriter
from ...config import Config, load_config
from ... import evaluation as _ev
from ...acceptance import freeze_contract, run_acceptance
from ...probe import ProbeRunner
from ...roles import load_roles
from ...runtime import ExecutorAdapter, planning_request, validate_role_payload
from ... import usage as usage_api
from ...vcs import CliGit, GitAdapter
from ...vcs._internal.git import GitCommandError
from . import adjudicate, attempts, control, delivery, evaluation_decisions, failure
from .discussion import DiscussionRunner
from .doc_contracts import coding_tasks_from_task_md, freeze_documents, parse_task_items
from .graph import GraphBuilder
from .outcome import derive, finished_event
from .run_store import RunStore
from .sealer import seal_guard_error


#: Task / node / ticket ids become one path component under
#: ``.se/worktrees/<run>/`` and ``logs/``. ``..``, separators, or Windows's
#: ``:*?"<>|`` would escape the isolation area or make ``mkdir`` fail mid-run.
_SAFE_COMPONENT = re.compile(r"[A-Za-z0-9._-]+")

#: Unified envelope keys every executor result carries (D-026).
_ENVELOPE_KEYS = frozenset({"files_modified", "evidence", "payload", "self_report"})

#: Closed verdict vocabulary (spec-doc-contracts §3.7).
_REVIEW_VERDICTS = frozenset({"PASSED", "NOT_CONFIRMED"})
_FAILURE_EVENT_KEYS = "failure_class failure_code failure_reason retryable consumes_attempt diagnostic will_retry retry_delay_s next_retry_at final_attribution".split()


class _RunTerminated(Exception):
    """A control command already terminated and sealed the run mid-dispatch."""


def _safe_component(value: object, what: str) -> str:
    """Return *value* when it is safe as one path component, else raise (D-017)."""
    if (
        not isinstance(value, str)
        or _SAFE_COMPONENT.fullmatch(value) is None
        or value in {".", ".."}
    ):
        raise ValueError(f"不安全的{what}：{value!r}（只允许 [A-Za-z0-9._-]）")
    return value


def _now() -> str:
    """Return the current UTC instant in the event/state timestamp format."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso_at(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def _pid_create_time(pid: int) -> float | None:
    try:
        return float(psutil.Process(pid).create_time())
    except (psutil.Error, OSError, ValueError):
        return None


def _same_pid_identity(pid: int, expected: float) -> bool:
    actual = _pid_create_time(pid)
    return actual is not None and abs(actual - expected) < 0.001


def _terminate_verified_tree(pid: int, expected: float) -> bool:
    """Stop only a persisted, create-time-verified orphan tree; never a reused PID."""
    if not _same_pid_identity(pid, expected):
        return False
    try:
        root = psutil.Process(pid)
    except psutil.Error:
        return True
    targets: dict[int, tuple[Any, float]] = {root.pid: (root, expected)}
    try:
        root.suspend()
    except psutil.Error:
        pass
    try:
        for _ in range(2):
            discovered = False
            for child in root.children(recursive=True):
                if child.pid in targets:
                    continue
                try:
                    born = float(child.create_time())
                    child.suspend()
                except psutil.Error:
                    continue
                targets[child.pid] = (child, born)
                discovered = True
            if not discovered:
                break
        for child_pid, (child, born) in reversed(list(targets.items())):
            if child_pid != root.pid and _same_pid_identity(child_pid, born):
                try:
                    child.kill()
                except psutil.Error:
                    pass
        if _same_pid_identity(pid, expected):
            try:
                root.kill()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs([item for item, _ in targets.values()], timeout=2.0)
        for proc in alive:
            try:
                if _same_pid_identity(proc.pid, float(proc.create_time())):
                    proc.kill()
            except psutil.Error:
                pass
        if alive:
            psutil.wait_procs(alive, timeout=1.0)
    except psutil.Error:
        pass
    return not _same_pid_identity(pid, expected)


def _goal_error(outcome: Mapping[str, Any]) -> str | None:
    result: Any = outcome.get("result")
    if not isinstance(result, Mapping) or result.get("files_modified") != []:
        raise ValueError("goal envelope files_modified invalid")
    evidence = result.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("goal envelope evidence must be a non-empty list")
    _ev.validate_record("goal_snapshot", result.get("payload"))
    return None


def _author_error(ticket: Mapping[str, Any], payload: Mapping[str, Any], run_dir) -> str | None:
    content = payload.get("proposal_content")
    if set(payload) != {"proposal_content", "author_response"} or not isinstance(content, str):
        return "author revision fields invalid"
    norm = content.replace("\r\n", "\n").replace("\r", "\n")
    front, sep, body = norm.partition("\n---\n")
    need = "doc_id: doc_status: version: depends_on: created_at:".split()
    heads = ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")
    ok = norm.startswith("---\n") and bool(sep) and all(k in front for k in need)
    ok = ok and "type: proposal" in front and "author_role: pm" in front
    if not ok or not all(h in [line.strip() for line in body.splitlines()] for h in heads):
        return "author revision proposal document invalid"
    snap = Path(run_dir) / "targets" / f"{ticket['proposal_revision_id']}.md"
    if snap.is_file() and _ev.content_hash(content) != _ev.content_hash(snap.read_text("utf-8")):
        return "author revision snapshot hash mismatch"
    response = payload["author_response"]
    _ev.validate_record("author_response", response)
    rr = ticket.get("revision_request") or {}
    required = {i["finding_id"] for i in rr.get("items", []) if isinstance(i, Mapping)}
    keys = "evaluation_id cycle_id round_no proposal_revision_id human_decision_id".split()
    if (
        tuple(response[k] for k in keys) != tuple(ticket.get(k) for k in keys)
        or {i["finding_id"] for i in response["items"]} != required
    ):
        return "author_response binding mismatch"
    return None


def _author_part_error(ticket: Mapping[str, Any], payload: Mapping[str, Any]) -> str | None:
    content = payload.get("part_content")
    if set(payload) != {"part_content"} or type(content) is not str or not content.strip():
        return "author revision fragment fields invalid"
    chunk = ticket.get("evaluation_part_chars")
    if type(chunk) is not int or chunk < 1 or len(content) > chunk:
        return "author revision fragment exceeds chunk budget"
    part_no, total = ticket.get("evaluation_part_no"), ticket.get("evaluation_part_total")
    if (
        type(part_no) is not int
        or type(total) is not int
        or part_no < 1
        or total < 1
        or part_no > total
    ):
        return "author revision fragment position invalid"
    return None


def _author_meta_error(ticket: Mapping[str, Any], payload: Mapping[str, Any]) -> str | None:
    if set(payload) != {"author_response"} or not isinstance(payload["author_response"], Mapping):
        return "author revision metadata fields invalid"
    response = payload["author_response"]
    _ev.validate_record("author_response", response)
    rr = ticket.get("revision_request") or {}
    required = {item["finding_id"] for item in rr.get("items", []) if isinstance(item, Mapping)}
    keys = "evaluation_id cycle_id round_no proposal_revision_id human_decision_id".split()
    if (
        tuple(response[key] for key in keys) != tuple(ticket.get(key) for key in keys)
        or {item["finding_id"] for item in response["items"]} != required
    ):
        return "author_response binding mismatch"
    return None


def _trailing_contract_failures(task: Mapping[str, Any], window: int) -> int:
    """Count trailing consecutive ``FAIL_CONTRACT`` attempts in the budget window."""
    if window <= 0:
        return 0
    count = 0
    for item in reversed((task.get("attempts") or [])[-window:]):
        if not isinstance(item, Mapping) or item.get("outcome") != "FAIL_CONTRACT":
            break
        count += 1
    return count


def _pid_of(outcome: Mapping[str, Any]) -> int | None:
    pid = outcome.get("pid")
    return pid if isinstance(pid, int) and not isinstance(pid, bool) else None


def _duration_ms(started_at: str, finished_at: str) -> int:
    """Wall-clock milliseconds between two event timestamps (never negative)."""
    try:
        start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return 0
    return max(int(round((end - start).total_seconds() * 1000)), 0)


#: ProviderError.kind → the usage-record closed ``error_code`` set (#157 / D-129).
_PROVIDER_ERROR_CODE = {
    "retryable": "provider_retryable",
    "fatal": "provider_fatal",
    "timeout": "provider_timeout",
    "contract": "provider_contract",
}


def _usage_error_code(
    outcome: Mapping[str, Any],
    *,
    executor_error: str | None,
    contract_error: str | None,
    outcome_name: str | None = None,
) -> str | None:
    """Classify one execution into the closed ``error_code`` vocabulary."""
    if executor_error is not None:
        return "executor_error"
    error = outcome.get("error")
    if isinstance(error, Mapping):
        # ProviderError kinds are the more specific classification: a direct
        # timeout carries both ``timed_out`` and ``error.kind == "timeout"`` and
        # is reported as ``provider_timeout`` (the docs' mapping), while a CLI
        # timeout without an error mapping falls through to plain ``timeout``.
        mapped = _PROVIDER_ERROR_CODE.get(str(error.get("kind")))
        if mapped is not None:
            return mapped
    if outcome.get("timed_out"):
        return "timeout"
    if outcome.get("interrupted"):
        return "interrupted"
    code = outcome.get("returncode")
    if type(code) is int and code != 0:
        return "exit_nonzero"
    if contract_error is not None:
        return "contract"
    if outcome_name == "FAIL_CONTRACT":
        # Envelope / payload validation can fail inside ``derive`` without a
        # validator string; that is still a contract failure, not a clean run.
        return "contract"
    return None


def _fill_created_at(text: str) -> str:
    """Backfill an empty frontmatter ``created_at`` with the current instant.

    The planning prompts tell the model to leave ``created_at`` empty because it
    cannot know the orchestration time; the orchestrator fills it so the
    artifact satisfies spec-doc-contracts §2. A non-empty value is untouched.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---":
            break
        if line.startswith("created_at:"):
            if line.partition(":")[2].strip().strip('"'):
                return text
            lines[index] = f"created_at: {_now()}"
            suffix = "\n" if text.endswith("\n") else ""
            return "\n".join(lines) + suffix
    return text


def _missing_worktree_gate(ticket: Mapping[str, Any], run_dir: Path) -> int:
    """Fail a coding gate that has no worktree to run in (spec-orchestrator §4.5).

    Falling back to the run directory would make the gate vacuous: ``state.json``
    exists there from the moment the run starts, so a probe that looks for it
    would pass without ever checking the ticket's artifacts.
    """
    del ticket, run_dir
    return 1


def _write_artifact(path: Path, text: str) -> None:
    """Unique temp + flush + fsync + rename, with the state.json retry rule (D-063)."""
    for attempt in range(6):
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            Path(temp_name).unlink(missing_ok=True)
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def _execute_node(
    playbook: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any]:
    """Return the actor node of a playbook (``execute`` / ``discussion``)."""
    return next(
        nodes[node_id]
        for node_id in playbook["nodes"]
        if nodes[node_id]["type"] in {"execute", "discussion", "evaluation"}
    )


def _review_doc_id(task_id: str) -> str:
    """Lower-case ``review-<sanitized-task-id>`` (spec-doc-contracts §2)."""
    sanitized = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-") or "task"
    return f"review-{sanitized}"


def _artifact_version(run_dir: Path, stem: str) -> str | None:
    """Return the ``version`` frontmatter value of ``<stem>.md`` if present."""
    try:
        lines = (run_dir / "artifacts" / f"{stem}.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("version:"):
            value = line.removeprefix("version:").strip()
            return value or None
    return None


def _design_section_text(run_dir: Path, anchors: Mapping[str, Any]) -> str:
    """Extract the anchored design heading and body up to the next ``## ``."""
    section = anchors.get("design_section")
    if not isinstance(section, str) or not section.strip():
        return ""
    try:
        lines = (run_dir / "artifacts" / "design.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    pattern = re.compile(rf"^##\s+{re.escape(section.strip())}(?:\.(?!\d)|\s|$)")
    start = next((index for index, line in enumerate(lines) if pattern.match(line)), None)
    if start is None:
        return ""
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end]).strip()


def _review_rubric_parts(entry: Any) -> tuple[str, str, str]:
    """Normalize the rubric spellings used by real reviewer providers.

    The canonical shape is ``item/status/evidence``; some providers return
    ``title/pass/note`` (with a boolean result) or ``id/result/detail``.
    Keep the raw payload untouched, but expose a readable name, state and
    explanation to evidence views, retry context and the review artifact.
    """
    if not isinstance(entry, Mapping):
        return "rubric", "", str(entry)

    def first(*keys: str, default: str = "") -> str:
        for key in keys:
            value = entry.get(key)
            if value is not None and str(value).strip():
                return str(value)
        return default

    name = first("item", "title", "id", default="rubric")
    if entry.get("status") is not None and str(entry.get("status")).strip():
        state = str(entry.get("status"))
    elif entry.get("result") is not None and str(entry.get("result")).strip():
        state = str(entry.get("result"))
    elif isinstance(entry.get("pass"), bool):
        state = "PASS" if entry["pass"] else "FAIL"
    else:
        state = first("pass")
    detail = first("evidence", "detail", "note")
    return name, state, detail


def _render_review_artifact(
    run_dir: Path, task: Mapping[str, Any], attempt_no: int, payload: Mapping[str, Any]
) -> str:
    """Render ``review/<task-id>.md`` with §2 frontmatter and §3.7 headings."""
    task_id = str(task["id"])
    depends = [
        f"{stem}@{version}"
        for stem in ("task", "test")
        if (version := _artifact_version(run_dir, stem)) is not None
    ]
    raw_rubric = payload.get("rubric")
    rubric: list[Any] = raw_rubric if isinstance(raw_rubric, list) else []
    rubric_lines: list[str] = []
    for entry in rubric:
        if isinstance(entry, Mapping):
            item, status, evidence = _review_rubric_parts(entry)
            rubric_lines.append(f"- {item}: {status or 'PASSED'} — {evidence}")
        else:
            rubric_lines.append(f"- {entry}")
    suggestions = payload.get("suggestions")
    if isinstance(suggestions, str) and suggestions.strip():
        fix_lines = [f"- {suggestions.strip()}"]
    elif isinstance(suggestions, Sequence) and not isinstance(suggestions, (str, bytes)):
        fix_lines = [f"- {item}" for item in suggestions] or ["- 无"]
    else:
        fix_lines = ["- 无"]
    placeholder = "version: __VERSION__"
    header = [
        "---",
        f"doc_id: {_review_doc_id(task_id)}",
        "type: review",
        "doc_status: approved",
        placeholder,
        f"depends_on: [{', '.join(depends)}]",
        "author_role: reviewer",
        f"created_at: {_now()}",
        f"task_id: {task_id}",
        f"attempt: {attempt_no}",
        "---",
    ]
    body = [
        "",
        "## 结论",
        "",
        str(payload.get("verdict", "PASSED")),
        "",
        "## Rubric",
        "",
        *(rubric_lines or ["- 无"]),
        "",
        "## 修复建议",
        "",
        *fix_lines,
    ]
    lines = [*header, *body]
    without_version = "\n".join(line.rstrip() for line in lines if line != placeholder)
    digest = hashlib.sha256(without_version.encode("utf-8")).hexdigest()[:8]
    return "\n".join(f"version: {digest}" if line == placeholder else line for line in lines) + "\n"


SEATS = ("requirement", "feasibility", "delivery")
_EVAL = re.compile(r"eval-\d{4}")
_EVENT_KEYS = {
    "evaluation_round_started": ("round_started", "evaluation_id"),
    "evaluation_review_completed": ("review_completed", "evaluation_id,seat"),
    "evaluation_decision_recorded": ("decision_recorded", "evaluation_id"),
    "evaluation_author_revised": ("author_revised", "proposal_revision_id"),
    "evaluation_acceptance_recorded": ("acceptance_recorded", "acceptance_id"),
}


def initial_evaluation(max_revisions: int) -> dict[str, Any]:
    ev: dict[str, Any] = {"cycle_id": "ecycle-0001", "status": "pending", "current_round": 0}
    keys = "current_evaluation_id current_proposal_revision_id current_proposal_hash"
    keys += " last_decision_id current_acceptance_id waiting_human"
    ev.update(dict.fromkeys(keys.split(), None))
    ev.update(revisions_used=0, max_revisions=int(max_revisions), human_decision_ids=[])
    ev["budget_adjustments"] = []
    return ev


def manifest_evaluation(max_revisions: int) -> dict[str, Any]:
    meta: Any = {"cycle_id": "ecycle-0001", "policy_version": _ev.POLICY_VERSION}
    meta.update(
        template_version=_ev.REPORT_TEMPLATE_VERSION, checklist_version=_ev.CHECKLIST_VERSION
    )
    meta["max_revisions"] = int(max_revisions)
    return meta


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def after_evaluation(run_dir: str | Path, state: dict[str, Any]) -> list[dict[str, Any]]:
    root = Path(run_dir)
    ev = state.setdefault("evaluation", initial_evaluation(2))
    emitted: set[tuple[Any, ...]] = set()
    events_path = root / "events.jsonl"
    if events_path.is_file():
        for line in events_path.read_text(encoding="utf-8").splitlines():
            old = json.loads(line)
            spec = _EVENT_KEYS.get(old.get("event"))
            if spec:
                emitted.add((spec[0], *(old.get(f) for f in spec[1].split(","))))
    events: list[dict[str, Any]] = []

    def add(key: tuple[Any, ...], event: dict[str, Any]) -> None:
        if key not in emitted:
            emitted.add(key)
            events.append(event)

    req = dec = last_dec = acc = None
    evals_dir = root / "evaluations"
    dirs = sorted(p for p in evals_dir.glob("eval-*") if p.is_dir()) if evals_dir.is_dir() else []
    for directory in dirs:
        rp, dp = directory / "request.json", directory / "decision.json"
        request = _read(rp) if rp.is_file() else None
        decision = _read(dp) if dp.is_file() else None
        req, dec = request, decision
        if decision is not None:
            last_dec = decision
        if request is not None:
            req, p = request, request["proposal"]
            eid = request["evaluation_id"]
            event = {"event": "evaluation_round_started", "evaluation_id": eid}
            event.update(cycle_id=request["cycle_id"], round_no=request["round_no"])
            event.update(proposal_revision_id=p["revision_id"], proposal_hash=p["content_hash"])
            add(("round_started", eid), event)
        for seat in SEATS:
            sp = directory / "reviews" / f"{seat}.json"
            if sp.is_file():
                review = _read(sp)
                eid = review["evaluation_id"]
                event = {"event": "evaluation_review_completed", "evaluation_id": eid}
                event.update(seat=seat, round_no=review["round_no"], review_id=review["review_id"])
                event["review_hash"] = _ev.canonical_hash(review)
                add(("review_completed", eid, seat), event)
        if decision is not None:
            eid = decision["evaluation_id"]
            event = {"event": "evaluation_decision_recorded", "evaluation_id": eid}
            event.update(decision_id=decision["decision_id"], round_no=decision["round_no"])
            event.update(outcome=decision["outcome"], rule_id=decision["rule_id"])
            event["reason_codes"] = list(decision["reason_codes"])
            add(("decision_recorded", eid), event)
        arp = directory / "author-response.json"
        if request is not None and arp.is_file():
            response = _read(arp)
            revision_id = response["proposal_revision_id"]
            snapshot = root / "targets" / f"{revision_id}.md"
            if snapshot.is_file():
                eid = response["evaluation_id"]
                event = {"event": "evaluation_author_revised", "evaluation_id": eid}
                event.update(round_no=response["round_no"], proposal_revision_id=revision_id)
                event.update(parent_revision_id=request["proposal"]["revision_id"])
                event["proposal_hash"] = _ev.content_hash(snapshot.read_text(encoding="utf-8"))
                add(("author_revised", revision_id), event)
    adir = root / "acceptances"
    for path in sorted(adir.glob("acceptance-*.json")) if adir.is_dir() else []:
        acc = _read(path)
        event = {"event": "evaluation_acceptance_recorded", "acceptance_id": acc["acceptance_id"]}
        event.update(evaluation_id=acc["evaluation_id"], decision_id=acc["decision_id"])
        event.update(human_decision_id=acc["human_decision_id"])
        event.update(proposal_revision_id=acc["proposal_revision_id"])
        event.update(proposal_hash=acc["proposal_hash"], acceptance_kind=acc["acceptance_kind"])
        add(("acceptance_recorded", acc["acceptance_id"]), event)
    ev["current_acceptance_id"] = None
    if acc is not None:
        rev_no = int(str(acc["proposal_revision_id"]).rsplit("-r", 1)[1])
        rev = req["proposal"]["revision_id"] if req else acc["proposal_revision_id"]
        digest = req["proposal"]["content_hash"] if req else acc["proposal_hash"]
        rnd, used = (req["round_no"], req["revisions_used"]) if req else (0, rev_no - 1)
        ev.update(status="accepted", current_acceptance_id=acc["acceptance_id"], waiting_human=None)
        ev.update(current_proposal_revision_id=rev, current_proposal_hash=digest)
        ev.update(revisions_used=used, last_decision_id=acc["decision_id"])
        ev.update(current_evaluation_id=acc["evaluation_id"], current_round=rnd)
        return events
    ev["status"] = "pending" if req is None and dec is None and last_dec is None else "running"
    ev.update(waiting_human=None, last_decision_id=last_dec["decision_id"] if last_dec else None)
    if req is not None:
        prop = req["proposal"]
        ev.update(current_round=req["round_no"], current_evaluation_id=req["evaluation_id"])
        ev.update(current_proposal_revision_id=prop["revision_id"])
        ev.update(current_proposal_hash=prop["content_hash"], revisions_used=req["revisions_used"])
    if dec is not None:
        tgt = dec["target"]
        rev_no = int(str(tgt["proposal_revision_id"]).rsplit("-r", 1)[1])
        ev.update(last_decision_id=dec["decision_id"], current_round=dec["round_no"])
        ev.update(current_evaluation_id=dec["evaluation_id"], revisions_used=max(0, rev_no - 1))
        ev.update(current_proposal_revision_id=tgt["proposal_revision_id"])
        ev.update(current_proposal_hash=tgt["content_hash"])
        if dec["outcome"] == "needs_human":
            waiting = {"evaluation_id": dec["evaluation_id"], "round_no": dec["round_no"]}
            waiting.update(reason="needs_human", reason_codes=list(dec["reason_codes"]))
            waiting.update(
                decision_id=dec["decision_id"], proposal_revision_id=tgt["proposal_revision_id"]
            )
            waiting["proposal_hash"] = tgt["content_hash"]
            ev.update(status="waiting_human", waiting_human=waiting)
    return events


def goal_context(run_dir: str | Path) -> str:
    goal = _read(Path(run_dir) / "targets" / "goal.json")
    dumped = json.dumps(goal, ensure_ascii=False, sort_keys=True)
    meta = f"goal_version: {_ev.version_of(goal)} goal_content_hash: {_ev.canonical_hash(goal)}"
    return f"\n\n--- 目标快照 targets/goal.json ---\n{meta}\n{dumped}"


def acceptance_context(run_dir: str | Path) -> str:
    resolved = _ev.resolve_accepted_proposal(run_dir)
    acc, prop = resolved["acceptance"], resolved["proposal"]
    return (
        f"\n\n--- 被接受的方案版本 ---\nacceptance_id: {acc['acceptance_id']}\n"
        f"evaluation_id: {acc['evaluation_id']}\nproposal_revision_id: {prop['revision_id']}\n"
        f"proposal_hash: {prop['content_hash']}\n\n"
        f"冻结快照全文：\n{resolved['proposal_text']}\n\nAcceptanceRecord JSON：\n"
        + json.dumps(acc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def acceptance_gate_error(state: Mapping[str, Any], run_dir: str | Path) -> str | None:
    try:
        resolved = _ev.resolve_accepted_proposal(run_dir)
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    acc, prop = resolved["acceptance"], resolved["proposal"]
    p = state.get("evaluation") or {}
    keys = "current_acceptance_id current_proposal_revision_id current_proposal_hash current_evaluation_id"
    wanted = (
        acc["acceptance_id"],
        prop["revision_id"],
        prop["content_hash"],
        acc["evaluation_id"],
    )
    if tuple(p.get(k) for k in keys.split()) != wanted:
        return "state.evaluation 指针与 AcceptanceRecord 不一致"
    return None


def mark_execution_failed(state: dict[str, Any]) -> None:
    ev = state["evaluation"]
    ev.update(status="execution_failed", current_acceptance_id=None)
    waiting = {"evaluation_id": ev.get("current_evaluation_id") or "eval-0001"}
    waiting.update(round_no=int(ev.get("current_round") or 1), reason="execution_failed")
    waiting.update(reason_codes=[], decision_id=None)
    waiting.update(proposal_revision_id=ev.get("current_proposal_revision_id"))
    waiting["proposal_hash"] = ev.get("current_proposal_hash")
    ev["waiting_human"] = waiting


class Orchestrator:
    """Runs one run (G-29, D-021) and the fake-ticket loop: pick, dispatch, derive, persist."""

    def __init__(
        self,
        runs_dir: str | Path | None = None,
        *,
        config: Config | None = None,
        versions: Mapping[str, Any] | None = None,
        store: RunStore | None = None,
        executor: ExecutorAdapter | None = None,
        probe: Callable[[Mapping[str, Any], Path], int] | None = None,
        direct_executor: ExecutorAdapter | None = None,
        doc_verify: Callable[[Mapping[str, Any], Path], int] | None = None,
        git: GitAdapter | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._config = config if config is not None else load_config()
        self._versions = dict(versions or {})
        # Resolve the run store root once: every worktree path handed to the
        # VCS port must be absolute, never resolved through the process cwd at
        # cut time (B3).
        base_dir = runs_dir if runs_dir is not None else self._config.paths.runs_dir
        self._store = store or RunStore(Path(base_dir).resolve())
        self._git = git
        self._clock = clock or time.time
        self._sleep = sleep or time.sleep
        # ``executor`` is the CLI carrier for coding tickets; ``direct_executor``
        # is the in-process planning executor (G-77 / D-092). A direct executor
        # is also what opts the run into the coding phase, so existing callers
        # that only inject ``executor`` keep the planning-only skeleton.
        self._executor, self._probe = executor, probe
        self._direct_executor, self._doc_verify = direct_executor, doc_verify
        self._run_dir: Path | None = None
        self._role_cache: dict[str, Any] | None = None
        self._wait_for_control = False
        self._paused = False
        # #35a: ``reject`` defers ``manifest.sealed_at`` until the command file
        # has been moved to ``control/done/`` so no write follows the seal.
        self._pending_seal: str | None = None
        # #36: only true while an executor child is running, so a pause command
        # consumed at the completion boundary never marks a finished ticket
        # INTERRUPTED.
        self._dispatch_active = False
        self._cancel_requested = False

    def _schedule_retry(self, run_dir, state, task, attempt_no, result, limit) -> None:
        """Persist a classified retry decision, then wait its transient delay."""
        record = result.record
        event = self._retry_event(
            task["id"], attempt_no, limit, record, result.error or result.outcome
        )
        self._persist(run_dir, state, [event])
        self._wait_retry(record)

    @staticmethod
    def _retry_event(task_id, attempt_no, limit, record, fallback_reason=None) -> dict[str, Any]:
        event = {
            "event": "retry_scheduled",
            "task_id": task_id,
            "attempt": attempt_no + 1,
            "reason": record.get("failure_reason") or failure.redact(fallback_reason) or "retry",
            "retry_limit": limit,
        }
        event.update({key: record[key] for key in _FAILURE_EVENT_KEYS if key in record})
        return event

    def _wait_retry(self, record: Mapping[str, Any]) -> None:
        delay = record.get("retry_delay_s")
        if record.get("failure_class") == "transient" and isinstance(delay, (int, float)):
            self._sleep(max(0.0, float(delay)))

    def _verdict(
        self,
        state,
        task,
        record,
        round_no,
        attempt_no,
        limit,
        outcome_name,
        decision=None,
        terminal=None,
    ) -> dict[str, Any]:
        """Annotate planning/evaluation/discussion attempts with the same policy."""
        if decision is None:
            decision = failure.decision_from_fields(state.get("last_failure") or {})
        at_budget_end = round_no >= limit if terminal is None else terminal
        fields = failure.verdict_fields(
            decision, outcome_name, at_budget_end, round_no, self._clock, self._config.run
        )
        if record is not None:
            record.update(fields)
        task.update(fields)
        state["last_failure"] = {
            "task_id": task.get("id"),
            "attempt": attempt_no,
            "round": round_no,
            "outcome": outcome_name,
            **fields,
        }
        return fields

    def _success_fields(self) -> dict[str, Any]:
        decision = failure.FailureDecision(
            "normal", "complete_result", "complete_result", False, True
        )
        return failure.verdict_fields(decision, "PASS", False, 0, self._clock, self._config.run)

    def start(self, idea: str = "", *, tickets: Sequence[Mapping[str, Any]] = ()) -> Path:
        """Create the run directory; optionally seed QUEUED tickets (G-50)."""
        run_dir = self._store.create_run(
            idea=idea, config=dataclasses.asdict(self._config), versions=self._versions, roles=[]
        )
        max_revisions = int(self._config.evaluation.max_revisions)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest["evaluation"] = manifest_evaluation(max_revisions)
        self._store._write(run_dir / "manifest.json", manifest)
        state = self._read_state(run_dir)
        state["evaluation"] = initial_evaluation(max_revisions)
        self._store._write(run_dir / "state.json", state)
        self._run_dir = run_dir
        self._paused = False
        if tickets:
            self._seed(run_dir, tickets)
        return run_dir

    def _record_usage(
        self,
        run_dir: Path,
        ticket: Mapping[str, Any],
        outcome: Mapping[str, Any] | None,
        *,
        started_at: str,
        finished_at: str,
        executor_error: str | None = None,
        contract_error: str | None = None,
        harness: str | None = None,
        outcome_name: str | None = None,
    ) -> None:
        """Append one usage-ledger record (best-effort side channel, #157).

        The usage ledger never participates in ticket/run verdicts.  A disabled
        ``[usage]`` section or any ledger failure (I/O, contract, ...) is
        swallowed here so scheduling, attempts and sealing stay unchanged
        (D-127 / D-131).
        """
        usage_config = getattr(self._config, "usage", None)
        if usage_config is None or not getattr(usage_config, "enabled", True):
            return
        try:
            usage_api.record_usage(
                run_dir,
                ticket=ticket,
                outcome=outcome,
                duration_ms=_duration_ms(started_at, finished_at),
                error_code=_usage_error_code(
                    outcome or {},
                    executor_error=executor_error,
                    contract_error=contract_error,
                    outcome_name=outcome_name,
                ),
                recorded_at=finished_at,
                retention_days=int(getattr(usage_config, "retention_days", 30)),
                harness=harness,
            )
        except Exception:
            return

    def run_to_completion(self, idea: str = "", *, wait_for_control: bool = False) -> Path:
        """Create one run, freeze its graph (D-043), and drive the ticket chain.

        One ticket per planning task item is dispatched at a time; each task becomes
        ``DONE`` only when its last attempt derives ``outcome = PASS`` (D-046 /
        spec-orchestrator §4.1). Documents move ``draft -> approved`` after all
        planning tasks pass, ``task.md`` is then parsed into the sealed task area
        (D-043), and ``approved -> frozen`` happens only as the seal action once the
        run has reached ``completed`` (D-061). The terminal state and
        ``run_completed`` are persisted before ``manifest.sealed_at`` is written
        last, so nothing is appended to an already-sealed directory (G-35).

        With ``wait_for_control=True`` (#33) the run is resident: paused or
        needs-human runs poll ``control/`` and stay alive instead of returning.
        """
        self._wait_for_control = wait_for_control
        self._paused = False
        run_dir = self.start(idea)
        graph = json.loads(GraphBuilder(run_dir).freeze_template().read_text(encoding="utf-8"))
        state = self._read_state(run_dir)
        self._adopt_planning_tasks(state, graph)
        run_config, workflow = state.get("config", {}).get("run", {}), graph["workflow"]
        planning_ids = [task["id"] for task in graph["tasks"]]
        events: list[dict[str, Any]] = [
            {
                "event": "run_started",
                "project_path": state["project_path"],
                "max_concurrency": run_config.get("max_concurrency"),
                "template_frozen_at": graph["template_frozen_at"],
            },
            {
                "event": "template_frozen",
                "template_frozen_at": graph["template_frozen_at"],
                "node_count": len(workflow["nodes"]),
                "edge_count": len(workflow["edges"]),
                "planning_task_ids": planning_ids,
            },
        ]
        events += [
            {
                "event": "task_created",
                "task_id": task["id"],
                "phase": task["phase"],
                "kind": task["kind"],
                "deps": task["deps"],
                "playbook": task["playbook"],
            }
            for task in state["tasks"]
        ]
        self._persist(run_dir, state, events)
        if not self._run_planning_flow(run_dir, state, graph, idea):
            return run_dir
        try:
            # D-061 step ②: every planning task PASSed; documents move draft -> approved.
            _, approved_events = freeze_documents(run_dir, "approved")
        except Exception as error:
            self._fail(run_dir, state, error)
            raise
        # Record the approval before touching ``task.md`` so the event log always
        # agrees with the artifacts on disk if phase two fails.
        self._persist(run_dir, state, approved_events)
        try:
            # D-043 phase two: ``task.md`` passed validation, so seal the task area.
            tasks = coding_tasks_from_task_md(run_dir)
            sealed = json.loads(GraphBuilder(run_dir).seal_tasks(tasks).read_text(encoding="utf-8"))
        except Exception as error:
            # D-043 / D-058: an invalid ``task.md`` is a config error; the run must
            # end ``failed`` instead of lingering forever in ``running``. The
            # approved pass already happened, so the seal still freezes the docs
            # (G-61 / spec-doc-contracts §4).
            self._fail(run_dir, state, error, documents_approved=True)
            raise
        sealed_tasks = sealed["tasks"]
        acceptance_pointer: dict[str, Any] | None = None
        try:
            if self._probe is None:
                _, acceptance_pointer = freeze_contract(
                    run_dir, sealed_tasks, project_root=state.get("project_path")
                )
                state["acceptance"] = acceptance_pointer
        except Exception as error:
            self._fail(run_dir, state, error, documents_approved=True)
            raise
        state_path = run_dir / "state.json"
        events_path = run_dir / "events.jsonl"
        state_before = state_path.read_bytes()
        events_before = events_path.read_bytes() if events_path.exists() else None
        self._persist(
            run_dir,
            state,
            [
                {
                    "event": "task_graph_sealed",
                    "task_graph_sealed_at": sealed["task_graph_sealed_at"],
                    "task_count": len(sealed_tasks),
                    "coding_task_count": sum(t.get("kind") == "coding" for t in sealed_tasks),
                    "test_code_task_count": sum(t.get("kind") == "test-code" for t in sealed_tasks),
                },
                {
                    "event": "acceptance_frozen" if acceptance_pointer else "acceptance_skipped",
                    "contract": acceptance_pointer["path"] if acceptance_pointer else None,
                    "sha256": acceptance_pointer["sha256"] if acceptance_pointer else None,
                    "item_count": len(
                        json.loads(
                            (run_dir / acceptance_pointer["path"]).read_text(encoding="utf-8")
                        )["items"]
                    )
                    if acceptance_pointer
                    else 0,
                },
            ],
        )
        stopped = False
        if self._direct_executor is not None and self._executor is not None:
            adopted = False
            while True:
                try:
                    stopped = self._run_coding_phase(
                        run_dir,
                        state,
                        sealed_tasks,
                        graph["workflow"],
                        adopted=adopted,
                    )
                except Exception as error:
                    # D-058: a worktree / persist failure must not leave the run
                    # permanently ``running``; terminalize it as failed.
                    self._fail(run_dir, state, error, documents_approved=True)
                    raise
                adopted = True
                if not stopped:
                    break
                # D-053: exhausted attempts / a tripped circuit breaker stop the
                # run unsealed at ``needs_human`` / ``paused`` for adjudication.
                if not self._wait_for_control:
                    return run_dir
                if not self._wait_resident(run_dir, state):
                    return run_dir
        if not stopped:
            # Ticket completion is evidence about tickets, not about the product
            # requested by the operator. For an Android release, seal only after
            # the canonical main tree contains the wired app and a real APK.
            snapshot = delivery.delivery_snapshot(
                Path(str(state.get("project_path") or (run_dir / "project"))), idea
            )
            if snapshot["required"]:
                state["delivery"] = snapshot
                if not snapshot["passed"]:
                    reason = "delivery gate failed: " + "; ".join(snapshot["gaps"])
                    self._fail(run_dir, state, ValueError(reason), documents_approved=True)
                    raise ValueError(reason)
                self._persist(
                    run_dir,
                    state,
                    [
                        {
                            "event": "delivery_gate_passed",
                            "kind": snapshot["kind"],
                            "artifact": snapshot["artifact"],
                            "size": snapshot["size"],
                            "sha256": snapshot["sha256"],
                        }
                    ],
                )
        try:
            changelog_path = ChangelogWriter(run_dir).write(state["run_id"]).relative_to(run_dir)
        except Exception as error:
            self._fail(run_dir, state, error, documents_approved=True)
            raise
        completed_at = _now()
        previous = state["status"]
        state["status"], state["queue"] = "completed", []
        try:
            # T04: process exit, gate verdict, task completion and seal are four
            # distinct facts. Never enter the terminal/seal path with unfinished
            # tasks, active work, or an unaccepted evaluation.
            if guard := seal_guard_error(state):
                raise ValueError(guard)
            # D-061 step ③: the run reached ``completed``; freezing is the seal action.
            _, frozen_events = freeze_documents(run_dir, "frozen")
        except Exception as error:
            state["status"] = previous
            self._fail(run_dir, state, error, documents_approved=True)
            raise
        # G-35 / spec-infra §1.4: persist the terminal state and the closing event
        # *before* ``manifest.sealed_at`` is written, so no write follows the seal.
        self._persist(
            run_dir,
            state,
            [
                *frozen_events,
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "completed",
                    "reason": "all tasks DONE; changelog generated; run sealed",
                    "needs_human_count": 0,
                },
                {
                    "event": "run_completed",
                    "completed_at": completed_at,
                    "sealed_at": completed_at,
                    "task_count": len(state["tasks"]),
                    "changelog_path": changelog_path.as_posix(),
                    "sealed": True,
                },
            ],
        )
        try:
            self._seal(run_dir, completed_at)
        except Exception:
            # A failed manifest write must not leave completed/sealed=true in
            # durable state or events. Roll back this terminal append so the
            # outer failure path records one coherent failed, unsealed run.
            state_path.write_bytes(state_before)
            if events_before is None:
                events_path.unlink(missing_ok=True)
            else:
                events_path.write_bytes(events_before)
            state["seq"] = int(json.loads(state_before)["seq"])
            raise
        return run_dir

    def _planning_probe(self) -> Callable[[Mapping[str, Any], Path], int] | None:
        """Return the C-domain gate for planning tickets (same rule everywhere)."""
        if self._direct_executor is not None and self._doc_verify is not None:
            return self._doc_verify
        return self._probe

    def _run_planning_flow(
        self, run_dir: Path, state: dict[str, Any], graph: Mapping[str, Any], idea: str = ""
    ) -> bool:
        """Drive planning tasks in dependency order with retry + resident waiting (#35b).

        A failed document / discussion attempt is retried up to the task's
        ``retry_limit`` (recording attempts and ``retry_scheduled`` events).
        Exhaustion leaves the task and its last ticket ``NEEDS_HUMAN`` and the
        run unsealed (``needs_human``, or ``paused`` for the double-kill latch);
        independent branches keep running. In resident mode the loop waits for
        adjudication and re-enters dispatch after accept / retry / resume.
        Returns ``False`` when a pause gate stops the flow without waiting (#33).
        """
        # Ticket type picks the carrier (D-092): planning tickets are ``direct``
        # and stay in-process even when a CLI carrier is injected for coding.
        executor = self._direct_executor or self._executor
        probe = self._planning_probe()
        if executor is None or probe is None:
            raise RuntimeError("run_to_completion() requires an executor and a probe")
        nodes = {node["id"]: node for node in graph["workflow"]["nodes"]}
        playbooks = graph["workflow"]["playbooks"]
        planning = [task for task in state["tasks"] if task.get("phase") == "planning"]
        default_limit = int(
            state.get("config", {}).get("run", {}).get("attempt_limit")
            or self._config.run.attempt_limit
        )
        while True:
            if not self._control_gate(run_dir, state):
                return False
            done = {task["id"] for task in planning if task.get("status") == "DONE"}
            blocking = {
                task["id"]
                for task in planning
                if task.get("status") in {"NEEDS_HUMAN", "FAILED", "BLOCKED"}
            }
            for task in planning:
                if task.get("status") not in {"READY", "TODO", "BLOCKED"}:
                    continue
                deps = task.get("deps") or []
                if any(dep in blocking for dep in deps):
                    task["status"] = "BLOCKED"
                elif all(dep in done for dep in deps):
                    task["status"] = "READY"
                else:
                    task["status"] = "TODO"
            pending = [
                task
                for task in planning
                if task.get("status") in {"READY", "TODO"}
                and all(dep in done for dep in task.get("deps") or [])
            ]
            if pending:
                task = pending[0]
                node = _execute_node(playbooks[task["playbook"]], nodes)
                limit = int(task.get("retry_limit") or default_limit)
                try:
                    tid = task.get("id")
                    if tid == "P-DISCUSSION" or task.get("playbook") == "discussion.v1":
                        finished = self._run_discussion_task(
                            run_dir, state, task, executor, probe, idea, limit
                        )
                    elif tid == "P-GOAL":
                        finished = self._run_goal_task(run_dir, state, task, executor, idea, limit)
                    elif tid == "P-EVALUATION":
                        finished = self._run_evaluation_task(
                            run_dir, state, task, executor, idea, limit
                        )
                    else:
                        finished = self._run_planning_task(
                            run_dir, state, task, node, executor, probe, idea, limit
                        )
                except _RunTerminated:
                    # #35b: a reject consumed mid-dispatch already sealed the
                    # failed run; stop cleanly (CLI exits 0) with no later writes.
                    return False
                except attempts.DispatchConfigError as error:
                    # A classified model/config failure was already persisted by
                    # _dispatch (NEEDS_HUMAN, no attempt spent). Independent
                    # planning branches may still proceed; no exception escapes
                    # as a generic run/session failure.
                    if not getattr(error, "recorded", False):
                        raise
                    task["status"] = "NEEDS_HUMAN"
                    continue
                if not finished:
                    return False
                continue
            if all(task.get("status") == "DONE" for task in planning):
                return self._control_gate(run_dir, state)
            needs_human = sum(1 for task in state["tasks"] if task.get("status") == "NEEDS_HUMAN")
            if needs_human == 0:
                raise RuntimeError("planning task graph has unresolvable dependencies")
            target = "paused" if needs_human >= 2 else "needs_human"
            previous = state["status"]
            if previous != target:
                state["status"] = target
                self._persist(
                    run_dir,
                    state,
                    [
                        {
                            "event": "run_status_changed",
                            "from": previous,
                            "to": target,
                            "reason": "attempt budget exhausted; awaiting adjudication",
                            "needs_human_count": needs_human,
                        }
                    ],
                )
            if not self._wait_for_control:
                return False
            if not self._wait_resident(run_dir, state):
                return False

    def _run_discussion_task(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        executor: ExecutorAdapter,
        probe: Callable[[Mapping[str, Any], Path], int],
        idea: str,
        limit: int,
    ) -> bool:
        """Run one ``P-DISCUSSION`` task through the multi-round DiscussionRunner."""
        task_id = str(task["id"])
        cfg = state.get("config", {}).get("discussion", {})
        max_rounds = max(1, int(cfg.get("max_rounds") or self._config.discussion.max_rounds))
        while True:
            if not self._control_gate(run_dir, state):
                return False
            attempts_list = task.setdefault("attempts", [])
            attempt_no = len(attempts_list) + 1
            unfinished = any(
                item.get("task_id") == task_id
                and item.get("kind") == "discussion"
                and item.get("attempt_no") == attempt_no
                for item in state["tickets"]
            )
            round_no = (
                int(task.get("attempt", 0)) if unfinished else int(task.get("attempt", 0)) + 1
            )
            if not unfinished and round_no > limit:
                task["status"] = "NEEDS_HUMAN"
                self._persist(run_dir, state, [])
                return True
            started_at = _now()
            ticket_ids: list[str] = []
            prior = (
                adjudicate.retry_prior_evidence(task)
                if attempt_no > 1 or task.get("retry_reasons")
                else None
            )

            def dispatch_utterance(
                ticket: dict[str, Any], known_ids: set[str]
            ) -> Mapping[str, Any]:
                if prior:
                    ticket["prior_evidence"] = list(prior)
                    ticket["prompt"] = str(ticket.get("prompt", "")) + (
                        "\n\nprior_evidence：\n"
                        + json.dumps(prior, ensure_ascii=False, sort_keys=True)
                    )
                ticket["input_hash"] = hashlib.sha256(
                    json.dumps(
                        {k: v for k, v in ticket.items() if k != "input_hash"},
                        sort_keys=True,
                        ensure_ascii=False,
                        default=str,
                    ).encode("utf-8")
                ).hexdigest()
                state["tickets"].append(ticket)
                state["queue"] = [
                    item["id"] for item in state["tickets"] if item["status"] == "QUEUED"
                ]
                role = str(ticket["role"])

                def validate(outcome: Mapping[str, Any]) -> str | None:
                    result = outcome.get("result")
                    if not isinstance(result, Mapping):
                        return "discussion result missing envelope"
                    if result.get("files_modified") != []:
                        return "discussion envelope files_modified must be empty"
                    if result.get("evidence") != []:
                        return "discussion envelope evidence must be empty"
                    payload = result.get("payload")
                    try:
                        validate_role_payload(role, "discussion", payload)
                    except ValueError as exc:
                        return f"invalid discussion speech: {exc}"
                    response_to = (
                        payload.get("response_to") if isinstance(payload, Mapping) else None
                    )
                    if response_to is not None and response_to not in known_ids:
                        return f"discussion response_to unknown utterance {response_to!r}"
                    return None

                result = self._dispatch(
                    run_dir,
                    state,
                    ticket,
                    task,
                    executor,
                    lambda _t, _r: 0,
                    terminal=False,
                    emit_run_status=False,
                    record_attempt=False,
                    round_no=round_no,
                    keep_task_active=True,
                    result_validator=validate,
                )
                ticket_ids.append(str(ticket["id"]))
                raw = result.get("result")
                if result.get("outcome") == "PASS" and result.get("status") == "DONE":
                    payload = raw.get("payload") if isinstance(raw, Mapping) else None
                    return {"ok": True, "payload": payload}
                return {"ok": False, "error": result.get("error") or str(result.get("outcome"))}

            runner = DiscussionRunner(
                run_dir=run_dir,
                idea=idea,
                task_id=task_id,
                attempt_no=attempt_no,
                max_rounds=max_rounds,
                resume=unfinished,
                gate=lambda: self._control_gate(run_dir, state),
                dispatch=dispatch_utterance,
            )
            outcome = runner.run_attempt()
            if outcome == "PAUSED":
                if task.get("status") == "RUNNING":
                    task["status"] = "READY"
                    self._persist(run_dir, state, [])
                return False
            error: str | None = None
            if outcome == "PASS":
                try:
                    probe_exit = probe({"task_id": task_id}, run_dir)
                    if probe_exit != 0:
                        error = f"discussion output failed C validation (exit {probe_exit})"
                except Exception as exc:
                    error = f"discussion C validation error: {type(exc).__name__}: {exc}"
                if error is None:
                    record = {
                        "attempt_no": attempt_no,
                        "entry_node": "N_discussion",
                        "ticket_ids": ticket_ids,
                        "outcome": "PASS",
                        "started_at": started_at,
                        "finished_at": _now(),
                    }
                    normal_fields = self._success_fields()
                    record.update(normal_fields)
                    task.update(normal_fields)
                    state.pop("last_failure", None)
                    if prior:
                        record["prior_evidence"] = list(prior)
                    task["attempts"].append(record)
                    task["attempt"] = round_no
                    task["status"] = "DONE"
                    self._persist(run_dir, state, [])
                    return True
            else:
                error = "discussion speech failed contract"
            (run_dir / "artifacts" / "discussion.md").unlink(missing_ok=True)
            record = {
                "attempt_no": attempt_no,
                "entry_node": "N_discussion",
                "ticket_ids": ticket_ids,
                "outcome": "FAIL_CONTRACT",
                "started_at": started_at,
                "finished_at": _now(),
            }
            if prior:
                record["prior_evidence"] = list(prior)
            task["attempts"].append(record)
            task["attempt"] = round_no
            if outcome == "PASS":
                decision = failure.FailureDecision(
                    "gate",
                    "c_validation_failed",
                    failure.redact(error) or "discussion output failed C validation",
                    True,
                    True,
                )
            else:
                decision = None
            fields = self._verdict(
                state, task, record, round_no, attempt_no, limit, "FAIL_CONTRACT", decision
            )
            if not fields["will_retry"]:
                task["status"] = "NEEDS_HUMAN"
                for item in reversed(state["tickets"]):
                    if item.get("id") in ticket_ids:
                        item["status"] = "NEEDS_HUMAN"
                        break
                final_event = {
                    "event": "attempt_finalized",
                    "task_id": task_id,
                    "attempt": attempt_no,
                    "outcome": "FAIL_CONTRACT",
                    "reason": fields["failure_reason"],
                    **fields,
                }
                self._persist(run_dir, state, [final_event])
                return True
            task["status"] = "READY"
            event = self._retry_event(task_id, attempt_no, limit, fields, error or "FAIL_CONTRACT")
            self._persist(run_dir, state, [event])
            self._wait_retry(fields)

    def _run_planning_task(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        node: Mapping[str, Any],
        executor: ExecutorAdapter,
        probe: Callable[[Mapping[str, Any], Path], int],
        idea: str,
        limit: int,
    ) -> bool:
        """Run one planning task through ``attempts.run_attempts`` (#35b)."""
        stopped = False

        def before_dispatch(attempt_no: int) -> bool:
            nonlocal stopped
            del attempt_no
            if not self._control_gate(run_dir, state):
                stopped = True
                return False
            return True

        def dispatch(attempt_no: int) -> attempts.AttemptOutcome:
            round_no = int(task.get("attempt", 0)) + 1
            ticket: dict[str, Any] = {
                "id": f"{task['id']}-a{attempt_no}-{node['id']}",
                "task_id": task["id"],
                "attempt_no": attempt_no,
                "node_id": node["id"],
                "kind": task["kind"],
                "role": node.get("role", "pm"),
                "executor": "direct",
                "status": "QUEUED",
                "input_hash": "",
                "evidence": {},
            }
            # 15e: attach the planning prompt contract before hashing/dispatch,
            # so the provider receives system + prompt + schema instead of the
            # ticket JSON fallback in ``_ticket_request``.
            ticket.update(planning_request(task["id"], idea=idea, run_dir=run_dir))
            if task["id"] == "P-PROPOSAL":
                ticket["prompt"] = str(ticket["prompt"]) + goal_context(run_dir)
            elif task["id"] == "P-REQUIREMENT":
                error = acceptance_gate_error(state, run_dir)
                if error is None:
                    try:
                        ticket["prompt"] = str(ticket["prompt"]) + acceptance_context(run_dir)
                    except Exception as exc:
                        error = f"{type(exc).__name__}: {exc}"
                if error is not None:
                    task["status"] = "NEEDS_HUMAN"
                    event = {
                        "event": "config_error",
                        "phase": "dispatch",
                        "code": "ACCEPTANCE_INVALID",
                    }
                    event.update(message=f"ACCEPTANCE_INVALID: {error}", task_id=task["id"])
                    self._persist(run_dir, state, [event])
                    raise attempts.DispatchConfigError("ACCEPTANCE_INVALID")
            if attempt_no > 1 or task.get("retry_reasons"):
                ticket["prior_evidence"] = adjudicate.retry_prior_evidence(task)
            ticket["input_hash"] = hashlib.sha256(
                json.dumps(ticket, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()
            state["tickets"].append(ticket)
            state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
            opts: dict[str, Any] = {
                "terminal": round_no >= limit,
                "emit_run_status": False,
                "round_no": round_no,
            }
            if task["id"] == "P-TASK" and delivery.requests_android_release(idea):
                # Check the plan's terminal integration task before its payload
                # becomes the frozen task graph. A contract failure is retried
                # with the concrete gap, rather than discovered after all work.
                def validate_delivery_plan(outcome: Mapping[str, Any]) -> str | None:
                    result = outcome.get("result")
                    payload = result.get("payload") if isinstance(result, Mapping) else None
                    if not isinstance(payload, Mapping):
                        return "task.md planning result has no payload"
                    # Model-backed planning returns ``content``; the bundled
                    # deterministic PlanningExecutor returns ``document``.
                    content = payload.get("content") or payload.get("document")
                    if not isinstance(content, str):
                        return "task.md planning result has neither content nor document"
                    gaps = delivery.plan_delivery_gaps(parse_task_items(content), idea)
                    return "; ".join(gaps) if gaps else None

                opts["result_validator"] = validate_delivery_plan
            result = self._dispatch(
                run_dir,
                state,
                ticket,
                task,
                executor,
                probe,
                **opts,
            )
            return attempts.AttemptOutcome(
                outcome=str(result["outcome"]),
                record=dict(result["record"]),
                error=result.get("error"),
            )

        def on_retry(attempt_no: int, result: attempts.AttemptOutcome) -> None:
            self._schedule_retry(run_dir, state, task, attempt_no, result, limit)

        attempts.run_attempts(
            task,
            dispatch,
            limit,
            on_retry=on_retry,
            before_dispatch=before_dispatch,
        )
        return not stopped

    def _run_goal_task(self, run_dir, state, task, executor, idea, limit) -> bool:
        while True:
            if not self._control_gate(run_dir, state):
                return False
            round_no = int(task.get("attempt", 0)) + 1
            if round_no > limit:
                task["status"] = "NEEDS_HUMAN"
                self._persist(run_dir, state, [])
                return True
            attempt_no = len(task.setdefault("attempts", [])) + 1
            ticket: Any = {"id": f"P-GOAL-a{attempt_no}-N_goal_execute", "task_id": "P-GOAL"}
            ticket.update(attempt_no=attempt_no, node_id="N_goal_execute", kind="doc", role="pm")
            ticket.update(_ev.goal_request(idea, run_dir=run_dir), response_kind="goal")
            ticket.update(executor="direct", status="QUEUED", input_hash="", evidence={})
            if attempt_no > 1 or task.get("retry_reasons"):
                ticket["prior_evidence"] = adjudicate.retry_prior_evidence(task)
            body = json.dumps(ticket, sort_keys=True, ensure_ascii=False, default=str)
            ticket["input_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
            state["tickets"].append(ticket)
            state["queue"] = [t["id"] for t in state["tickets"] if t["status"] == "QUEUED"]
            opts = {"terminal": round_no >= limit, "emit_run_status": False, "round_no": round_no}
            opts["result_validator"] = _goal_error
            result = self._dispatch(
                run_dir, state, ticket, task, executor, lambda _t, _r: 0, **opts
            )
            if result.get("outcome") == "PASS" and result.get("status") == "DONE":
                goal = _ev.freeze_goal_snapshot(run_dir, result["result"]["payload"])
                event = {"event": "goal_snapshot_frozen", "goal_id": goal["goal_id"]}
                event.update(version=_ev.version_of(goal), content_hash=_ev.canonical_hash(goal))
                event["path"] = "targets/goal.json"
                self._persist(run_dir, state, [event])
                return True
            if (
                task.get("status") == "DONE"
                or round_no >= limit
                or not result.get("will_retry", True)
            ):
                return True
            event = self._retry_event(
                task["id"], attempt_no, limit, result, result.get("error") or "FAIL_CONTRACT"
            )
            self._persist(run_dir, state, [event])
            self._wait_retry(result)

    def _run_evaluation_task(self, run_dir, state, task, executor, idea, limit) -> bool:
        task_id = "P-EVALUATION"
        while True:
            if not self._control_gate(run_dir, state):
                return False
            round_no = int(task.get("attempt", 0)) + 1
            if round_no > limit and _trailing_contract_failures(task, round_no - 1) >= limit:
                task["status"] = "NEEDS_HUMAN"
                task["evaluation_waiting"] = "execution_failed"
                mark_execution_failed(state)
                self._persist(run_dir, state, [])
                return True
            attempt_no = len(task.setdefault("attempts", [])) + 1
            started_at, first_ticket = _now(), len(state["tickets"])

            def dispatch(ticket: dict[str, Any]) -> Mapping[str, Any]:
                ticket.setdefault("status", "QUEUED")
                state["tickets"].append(ticket)
                state["queue"] = [t["id"] for t in state["tickets"] if t["status"] == "QUEUED"]

                def validate(outcome: Mapping[str, Any]) -> str | None:
                    raw_error = outcome.get("error")
                    if isinstance(raw_error, Mapping):
                        provider_error = {
                            key: raw_error.get(key)
                            for key in (
                                "kind",
                                "status_code",
                                "message",
                                "attempts",
                                "finish_reason",
                            )
                        }
                        ticket["provider_error"] = provider_error
                        suffix = (
                            f"kind={provider_error['kind']} "
                            f"attempts={provider_error['attempts']} "
                            f"status_code={provider_error['status_code']} "
                            f"finish_reason={provider_error['finish_reason']} "
                            f"message={provider_error['message']}"
                        )
                        if provider_error["finish_reason"] == "length":
                            return (
                                "evaluation provider failed "
                                f"(truncated, finish_reason=length): {suffix}"
                            )
                        return f"evaluation provider failed: {suffix}"
                    result = outcome.get("result")
                    if not isinstance(result, Mapping):
                        return f"evaluation result is not a mapping: {type(result).__name__}"
                    if result.get("files_modified") != []:
                        return "evaluation envelope files_modified must be an empty list"
                    payload = result.get("payload")
                    if not isinstance(payload, Mapping):
                        return "evaluation payload must be an object"
                    try:
                        response_kind = ticket.get("response_kind")
                        if response_kind == "evaluation_review":
                            _ev.validate_review_against_request(payload, ticket["request"], ())
                            if payload.get("seat") != ticket.get("evaluation_seat"):
                                return "evaluation review seat mismatch"
                        elif response_kind == "evaluation_author_part":
                            if (error := _author_part_error(ticket, payload)) is not None:
                                return error
                        elif response_kind == "evaluation_author_meta":
                            if (error := _author_meta_error(ticket, payload)) is not None:
                                return error
                        elif (error := _author_error(ticket, payload, run_dir)) is not None:
                            return error
                    except ValueError as exc:
                        return f"invalid evaluation payload: {exc}"
                    return None

                opts: Any = {"terminal": False, "emit_run_status": False, "record_attempt": False}
                opts.update(round_no=round_no, keep_task_active=True, result_validator=validate)
                result = self._dispatch(
                    run_dir, state, ticket, task, executor, lambda _t, _r: 0, **opts
                )
                if result.get("outcome") == "PASS" and result.get("status") == "DONE":
                    raw = result.get("result")
                    payload = raw.get("payload") if isinstance(raw, Mapping) else None
                    return {"ok": True, "payload": payload}
                return {"ok": False, "error": result.get("error") or str(result.get("outcome"))}

            def gate() -> bool:
                return self._control_gate(run_dir, state)

            kw = dict(run_dir=run_dir, idea=idea, dispatch=dispatch, gate=gate)
            kw.update(max_revisions=int(state["evaluation"]["max_revisions"]))
            kw.update(
                author_revision_chunk_chars=self._config.evaluation.author_revision_chunk_chars
            )
            kw.update(run_id=state.get("run_id"), task_id=task_id, attempt_no=attempt_no)
            outcome = _ev.EvaluationRunner(**kw).run_attempt()
            ticket_ids = [t["id"] for t in state["tickets"][first_ticket:]]
            events = after_evaluation(run_dir, state)
            if outcome == "PAUSED":
                if task.get("status") == "RUNNING":
                    task["status"] = "READY"
                self._persist(run_dir, state, events)
                return False
            record = {"attempt_no": attempt_no, "entry_node": "N_evaluation", "outcome": outcome}
            record.update(ticket_ids=ticket_ids, started_at=started_at, finished_at=_now())
            task["attempt"] = round_no
            task["attempts"].append(record)
            task["evaluation_terminated"] = False
            failed = outcome == "FAIL_CONTRACT"
            if outcome == "PASS":
                fields = self._success_fields()
                state.pop("last_failure", None)
            elif failed:
                last_failure = state.get("last_failure")
                decision = (
                    failure.decision_from_fields(last_failure)
                    if isinstance(last_failure, Mapping)
                    else failure.FailureDecision(
                        "contract", "evaluation_failed", "evaluation failed contract", True, True
                    )
                )
                terminal = (
                    _trailing_contract_failures(task, round_no) >= limit or not decision.retryable
                )
                fields = self._verdict(
                    state,
                    task,
                    record,
                    round_no,
                    attempt_no,
                    limit,
                    "FAIL_CONTRACT",
                    decision,
                    terminal,
                )
            else:
                decision = failure.FailureDecision(
                    "gate", "needs_human", "evaluation requires adjudication", False, True
                )
                fields = self._verdict(
                    state, task, record, round_no, attempt_no, limit, "NEEDS_HUMAN", decision, True
                )
            record.update(fields)
            exhausted = failed and not fields["will_retry"]
            attempt_event = {"event": "outcome_derived", "task_id": task_id, "outcome": outcome}
            attempt_event.update(attempt=attempt_no, ticket=ticket_ids[-1] if ticket_ids else None)
            if outcome != "PASS":
                attempt_event["reason"] = fields.get("failure_reason") or (
                    "FAIL_CONTRACT" if failed else "needs_human"
                )
            attempt_event.update(fields)
            events.append(attempt_event)
            accepted = state["evaluation"].get("current_acceptance_id")
            task["evaluation_acceptance_id"] = accepted if outcome == "PASS" else None
            task["evaluation_waiting"] = "needs_human" if outcome == "NEEDS_HUMAN" else None
            if exhausted:
                task["evaluation_waiting"] = "execution_failed"
            task["status"] = "DONE" if outcome == "PASS" else "NEEDS_HUMAN"
            if failed and not exhausted:
                task["status"] = "READY"
            if exhausted:
                mark_execution_failed(state)
                for item in reversed(state["tickets"]):
                    if item.get("task_id") == task_id and item.get("status") == "FAILED":
                        item["status"] = "NEEDS_HUMAN"
                        break
            if not failed or exhausted:
                self._persist(run_dir, state, events)
                if outcome == "NEEDS_HUMAN":
                    self._maybe_enqueue_autopilot_decision(run_dir, state)
                return True
            event = self._retry_event(task_id, attempt_no, limit, fields, "FAIL_CONTRACT")
            self._persist(run_dir, state, [*events, event])
            self._wait_retry(fields)

    @staticmethod
    def _maybe_enqueue_autopilot_decision(run_dir: Path, state: Mapping[str, Any]) -> None:
        """Let an explicitly delegated desktop run accept the plan owner's defaults.

        The evaluation report is preserved verbatim: open blocking findings are
        recorded as accepted risks/conditions instead of being reported as
        resolved.  Manual CLI runs keep the human adjudication gate because the
        environment switch is set only by the desktop launch environment (or by
        an operator explicitly opting in).
        """
        if os.environ.get("SE_AUTOPILOT", "").strip().lower() not in {"1", "true", "yes", "on"}:
            return
        ev = state.get("evaluation")
        if not isinstance(ev, Mapping):
            return
        waiting = ev.get("waiting_human")
        if not isinstance(waiting, Mapping) or waiting.get("reason") != "needs_human":
            return
        evaluation_id = ev.get("current_evaluation_id")
        if not isinstance(evaluation_id, str) or not evaluation_id:
            return
        control_dir = run_dir / "control"
        control_dir.mkdir(parents=True, exist_ok=True)
        name = f"autopilot-{evaluation_id}.json"
        if (control_dir / name).exists() or (control_dir / "done" / name).exists():
            return
        payload = {
            "type": "evaluation-decision",
            "evaluation_id": evaluation_id,
            "decision": "accept",
            "reason": "自动继续：采用方案中的默认选择；未解决的必须修改项原样保留并作为后续实施约束。",
            "required_changes": [
                "将评价报告中的默认选择、未解决必须修改项和整改建议带入需求、规格及实现计划，逐条落实并在交付证据中说明。",
                "保持评价报告原文和风险记录可追溯，不把已接受的风险标记为已修复。",
            ],
        }
        fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=control_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, control_dir / name)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise

    @staticmethod
    def _adopt_planning_tasks(state: dict[str, Any], graph: Mapping[str, Any]) -> None:
        """Mirror ``graph.json.tasks[]`` into the runtime view with derived status (D-046)."""
        state["tasks"] = [
            {
                **{key: raw[key] for key in ("id", "phase", "kind", "playbook")},
                "deps": list(raw["deps"]),
                "allowed_files": list(raw["allowed_files"]),
                "anchors": dict(raw["anchors"]),
                "retry_limit": raw["retry_limit"],
                "attempt": 0,
                "attempts": [],
                "status": "READY" if not raw["deps"] else "TODO",
            }
            for raw in graph["tasks"]
        ]
        task = next(t for t in state["tasks"] if t["id"] == "P-EVALUATION")
        task.update(evaluation_acceptance_id=None, evaluation_terminated=False)
        task["evaluation_waiting"] = None
        cfg = (state.get("config") or {}).get("evaluation") or {}
        state.setdefault("evaluation", initial_evaluation(int(cfg.get("max_revisions", 2))))
        state["queue"] = []

    def _adopt_coding_tasks(
        self, run_dir: Path, state: dict[str, Any], sealed_tasks: Sequence[Mapping[str, Any]]
    ) -> None:
        """Mirror the sealed coding tasks into the runtime view (spec-orchestrator §4.1)."""
        known = {task["id"] for task in state["tasks"]}
        # B1: validate every id before mutating state, so a bad later id cannot
        # leave adopted tasks whose ``task_created`` events were never persisted.
        pending = [raw for raw in sealed_tasks if raw.get("kind") in {"coding", "test-code"}]
        for raw in pending:
            attempts.validate_coding_task_id(raw.get("id"), known)
            known.add(raw["id"])
        done = {task["id"] for task in state["tasks"] if task["status"] == "DONE"}
        events: list[dict[str, Any]] = []
        for raw in pending:
            task = {
                **{key: raw[key] for key in ("id", "phase", "kind", "playbook")},
                "deps": list(raw.get("deps", [])),
                "allowed_files": list(raw.get("allowed_files", [])),
                "anchors": dict(raw.get("anchors", {})),
                "retry_limit": int(raw.get("retry_limit", self._config.run.attempt_limit)),
                "attempt": 0,
                "attempts": [],
                "status": "READY" if all(dep in done for dep in raw.get("deps", [])) else "TODO",
            }
            for field in ("title", "change_type"):
                if raw.get(field) is not None:
                    task[field] = raw[field]
            state["tasks"].append(task)
            known.add(task["id"])
            events.append(
                {
                    "event": "task_created",
                    "task_id": task["id"],
                    "phase": task["phase"],
                    "kind": task["kind"],
                    "deps": task["deps"],
                    "playbook": task["playbook"],
                }
            )
        if events:
            self._persist(run_dir, state, events)

    def _run_coding_phase(
        self,
        run_dir: Path,
        state: dict[str, Any],
        sealed_tasks: Sequence[Mapping[str, Any]],
        workflow: Mapping[str, Any],
        *,
        adopted: bool = False,
    ) -> bool:
        """Run sealed coding tasks through the rework loop (D-052 / D-053).

        Returns True when the run must stop unsealed: a task exhausted its
        attempts, hit a dispatch configuration error, or two ``NEEDS_HUMAN``
        tasks tripped the global circuit breaker. A single failure blocks only
        its downstream; independent branches keep running (D-053). #34: a
        resident rerun re-enters with ``adopted=True`` so task adoption and
        graph validation happen only once.
        """
        if not adopted:
            self._adopt_coding_tasks(run_dir, state, sealed_tasks)
        coding = [task for task in state["tasks"] if task["kind"] in {"coding", "test-code"}]
        if not coding:
            return False
        if not adopted:
            # D-058: a cyclic / unknown-dependency graph is a configuration
            # error, not something the attempt budget should pay for.
            attempts.validate_task_graph(coding)
        default_limit = int(
            state.get("config", {}).get("run", {}).get("attempt_limit")
            or self._config.run.attempt_limit
        )
        worktrees_root = self._worktrees_root(run_dir)
        repo = self._git or CliGit(run_dir / "project", git_bin=self._config.git.bin)
        repo.ensure_repo()
        # #33 keeps the scheduler re-entrant across a pause/resume wait: each
        # round recomputes done/blocking/pending from state instead of holding
        # a stale local work list across the gate.
        while True:
            done = {task["id"] for task in state["tasks"] if task["status"] == "DONE"}
            blocking = {
                task["id"]
                for task in state["tasks"]
                if task["status"] in {"NEEDS_HUMAN", "FAILED", "BLOCKED"}
            }
            # #34: a downstream task that was blocked by an upstream failure can
            # resume once that dependency becomes DONE (e.g. after a rerun).
            unblocked = False
            for task in coding:
                if task["status"] != "BLOCKED":
                    continue
                if any(dep in blocking for dep in task["deps"]):
                    continue
                task["status"] = "READY" if all(dep in done for dep in task["deps"]) else "TODO"
                unblocked = True
            if unblocked:
                continue
            pending = [task for task in coding if task["status"] in {"READY", "TODO"}]
            if not pending:
                break
            needs_human = sum(1 for task in state["tasks"] if task["status"] == "NEEDS_HUMAN")
            if needs_human >= 2:
                break  # D-053 global double kill: dispatch nothing new
            newly_blocked = [
                task for task in pending if any(dep in blocking for dep in task["deps"])
            ]
            if newly_blocked:
                for task in newly_blocked:
                    task["status"] = "BLOCKED"
                continue
            # ``task.md`` order is not topological, so rescan after every task.
            task = next(
                (item for item in pending if all(dep in done for dep in item["deps"])), None
            )
            if task is None:
                break
            limit = int(task.get("retry_limit") or default_limit)
            try:
                finished = self._run_coding_task(
                    run_dir, state, task, repo, worktrees_root, workflow, limit
                )
            except _RunTerminated:
                return True
            if not finished:
                # #33: a dispatch gate paused the task with wait_for_control=False;
                # pause already persisted the run status, so stop unsealed.
                return True
        done = {task["id"] for task in state["tasks"] if task["status"] == "DONE"}
        blocking = {
            task["id"]
            for task in state["tasks"]
            if task["status"] in {"NEEDS_HUMAN", "FAILED", "BLOCKED"}
        }
        for task in coding:
            if task["status"] not in {"READY", "TODO"}:
                continue
            if any(dep in blocking for dep in task["deps"]):
                task["status"] = "BLOCKED"
            elif all(dep in done for dep in task["deps"]):
                task["status"] = "READY"
            else:
                task["status"] = "TODO"
        if all(task["status"] == "DONE" for task in coding):
            return False
        self._drop_empty_quarantine(run_dir)
        target = attempts.run_status_for(state["tasks"], state["queue"])
        if target == "running":
            # B4 / D-058: a coding phase that cannot finish must not leave the
            # run silently ``running`` with no dispatchable work.
            target = "needs_human"
        previous = state["status"]
        events: list[dict[str, Any]] = []
        if previous != "paused":
            state["status"] = target
            needs_human_count = sum(1 for task in state["tasks"] if task["status"] == "NEEDS_HUMAN")
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": target,
                    "reason": "attempt budget exhausted or dispatch blocked; awaiting adjudication",
                    "needs_human_count": needs_human_count,
                }
            )
        # #36: when paused keep status paused until explicit resume, but persist
        # the recomputed task statuses (e.g. downstream BLOCKED) immediately.
        self._persist(run_dir, state, events)
        return True

    def _worktrees_root(self, run_dir: Path) -> Path:
        """Return the absolute per-run worktree directory (B3 / spec-infra §2)."""
        configured = Path(self._config.paths.worktrees_dir)
        base = configured if configured.is_absolute() else run_dir.parent.parent / configured
        return (base / run_dir.name).resolve()

    def _run_coding_task(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        repo: GitAdapter,
        worktrees_root: Path,
        workflow: Mapping[str, Any],
        limit: int,
    ) -> bool:
        """Drive one task item through ``attempts.run_attempts`` (D-052 / D-053).

        Returns ``False`` when a pause gate stopped the attempt loop without
        waiting (#33); ``True`` means the task reached a derived end state.
        """
        stopped = False

        def before_dispatch(attempt_no: int) -> bool:
            nonlocal stopped
            del attempt_no
            if not self._control_gate(run_dir, state):
                stopped = True
                return False
            return True

        def dispatch(attempt_no: int) -> attempts.AttemptOutcome:
            # #34: ``task["attempt"]`` is the budget round; ``attempt_no`` is the
            # monotonic attempt id (``len(attempts) + 1``) used for ticket ids.
            round_no = int(task.get("attempt", 0)) + 1
            return self._dispatch_coding_attempt(
                run_dir, state, task, attempt_no, round_no, repo, worktrees_root, workflow, limit
            )

        def on_retry(attempt_no: int, result: attempts.AttemptOutcome) -> None:
            # D-052: discard the failed worktree before the next clean cut. The
            # next ``add_worktree`` re-cuts the same fixed path even if this
            # best-effort cleanup is defeated by a Windows lock.
            if result.worktree is not None:
                try:
                    repo.remove_worktree(result.worktree)
                except Exception:
                    pass
            # spec-ui §1.2 #8: the event names the attempt the retry will run,
            # the failure that caused it and the limit actually in force for
            # this task (``task.md`` may override ``config.run.attempt_limit``).
            self._schedule_retry(run_dir, state, task, attempt_no, result, limit)

        def on_exhausted(attempt_no: int, result: attempts.AttemptOutcome) -> None:
            # D-056: the last failed worktree is preserved read-only for human
            # adjudication; earlier attempts were already discarded in on_retry.
            self._quarantine_exhausted(run_dir, state, task, repo, result, attempt_no)

        def on_config_error(error: attempts.DispatchConfigError) -> None:
            # D-058: NEEDS_HUMAN without spending an attempt; leave a record
            # that explains the dead end (spec-orchestrator §4.9).
            self._persist(
                run_dir,
                state,
                [
                    {
                        "event": "config_error",
                        "phase": "dispatch",
                        "code": "dispatch_config_error",
                        "message": f"{type(error).__name__}: {error}",
                        "task_id": task["id"],
                    }
                ],
            )

        attempts.run_attempts(
            task,
            dispatch,
            limit,
            on_retry=on_retry,
            on_exhausted=on_exhausted,
            on_config_error=on_config_error,
            before_dispatch=before_dispatch,
        )
        return not stopped

    def _append_changelog(
        self,
        run_dir: Path,
        task: Mapping[str, Any],
        ticket: Mapping[str, Any],
        changes: Sequence[Mapping[str, str]],
        commit: str,
        *,
        status: str = "SUCCESS",
        human_accept: bool | None = None,
        reason_override: str | None = None,
    ) -> int:
        """Append one merged coding ticket to ``artifacts/changelog.ndjson``.

        The ndjson is the truth source for the derived ``CHANGELOG.md`` (D-068)
        and only code writes it. #31: the entry is written only after the
        ticket's commit is merged into ``main``; ``commit`` is that merge commit
        and ``files_modified`` mirrors the real merge diff. The file is append
        only and fsynced, matching the event log contract (spec-doc-contracts
        §3.9). #35a extends it with ``status=HUMAN_ACCEPT`` / ``human_accept``
        for an accepted quarantine.
        """
        changelog = run_dir / "artifacts" / "changelog.ndjson"
        changelog.parent.mkdir(parents=True, exist_ok=True)
        existing = (
            [line for line in changelog.read_text(encoding="utf-8").splitlines() if line.strip()]
            if changelog.is_file()
            else []
        )
        anchors = task.get("anchors") or {}
        reason_parts: list[str] = []
        design_section = anchors.get("design_section")
        if design_section:
            reason_parts.append(f"design §{design_section}")
        test_cases = anchors.get("test_cases")
        if isinstance(test_cases, Sequence) and not isinstance(test_cases, (str, bytes)):
            reason_parts.extend(str(case) for case in test_cases)
        reason = reason_override or "; ".join(reason_parts) or f"task {task['id']} passed its gate"
        role = str(ticket.get("role", "coder"))
        if role not in {"coder", "fixer", "reviewer", "orchestrator"}:
            role = "coder"
        files_modified = [
            {"path": str(item.get("path", "")), "change": str(item.get("change", "modified"))}
            for item in changes
        ]
        review_path = run_dir / "artifacts" / "review" / f"{task['id']}.md"
        entry: dict[str, Any] = {
            "seq": len(existing) + 1,
            "ts": _now(),
            "task_id": task["id"],
            "ticket_id": ticket["id"],
            "attempt": ticket["attempt_no"],
            "agent_role": role,
            "status": status,
            "files_modified": files_modified,
            "reason": reason,
            "commit": commit,
            "source": "code",
        }
        if human_accept is not None:
            entry["human_accept"] = human_accept
        if task.get("title") is not None:
            entry["title"] = task["title"]
        if task.get("change_type") is not None:
            entry["change_type"] = task["change_type"]
        if review_path.is_file():
            entry["review_evidence"] = review_path.relative_to(run_dir).as_posix()
        with changelog.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return int(entry["seq"])

    def _merge_back(
        self,
        run_dir: Path,
        task: Mapping[str, Any],
        ticket: Mapping[str, Any],
        repo: GitAdapter,
    ) -> dict[str, Any]:
        """Commit, rebase/probe if main moved, and ``--no-ff`` merge (#31).

        A conflict or a failing post-rebase probe returns ``MERGE_CONFLICT``
        and leaves the worktree in place for adjudication. The project's main
        working tree stays clean (``merge_no_ff`` aborts on failure).
        """
        worktree = str(ticket.get("worktree") or "")
        task_id = str(task["id"])
        attempt_no = int(ticket["attempt_no"])
        message = f"feat({task_id}): attempt {attempt_no}"
        if not worktree:
            return {
                "outcome": "MERGE_CONFLICT",
                "error": "merge back failed: ticket has no worktree",
                "events": [],
            }
        try:
            self._commit_ticket_delta(repo, worktree, message, task)
            if repo.base_commit(worktree) != repo.main_head():
                try:
                    repo.rebase_onto_main(worktree)
                except GitCommandError as error:
                    return {
                        "outcome": "MERGE_CONFLICT",
                        "error": f"rebase onto main failed: {error}",
                        "events": [],
                    }
                gate = ProbeRunner(
                    timeout_s=float(self._config.timeouts.probe_s), cwd=Path(worktree)
                )(ticket, run_dir)
                if gate != 0:
                    return {
                        "outcome": "MERGE_CONFLICT",
                        "error": f"probe exit {gate} after rebase",
                        "events": [],
                    }
            head = repo.head_commit(worktree)
            merge_sha = repo.merge_no_ff(head, message)
        except GitCommandError as error:
            return {
                "outcome": "MERGE_CONFLICT",
                "error": f"merge back failed: {error}",
                "events": [],
            }
        changes = repo.merged_changes(merge_sha)
        seq = self._append_changelog(run_dir, task, ticket, changes, merge_sha)
        events: list[dict[str, Any]] = [
            {
                "event": "merge_completed",
                "task_id": ticket["task_id"],
                "ticket": ticket["id"],
                "attempt": attempt_no,
                "commit": merge_sha,
                "files_modified": changes,
                "human_accept": False,
            },
            {
                "event": "changelog_appended",
                "task_id": ticket["task_id"],
                "ticket": ticket["id"],
                "attempt": attempt_no,
                "changelog_seq": seq,
                "commit": merge_sha,
                "status": "SUCCESS",
                "files_modified": changes,
            },
        ]
        try:
            repo.remove_worktree(worktree)
        except Exception:
            pass
        return {"outcome": "PASS", "error": None, "events": events}

    @staticmethod
    def _commit_ticket_delta(
        repo: GitAdapter,
        worktree: str | Path,
        message: str,
        task: Mapping[str, Any],
    ) -> str:
        """Commit only the ticket's reviewable delta in *worktree*.

        Coding agents legitimately run Flutter, Gradle and native compilers in
        their worktree.  Those tools leave large machine-specific trees under
        ``build``, ``.dart_tool`` and Android intermediates.  ``git add -A``
        committed those artifacts on every merge; apart from leaking local
        paths and binaries into history, Windows rejects paths beyond MAX_PATH
        with "Filename too long" before the real ticket can be merged.

        Scope comes from the frozen ticket allow-list, not from the agent's
        claims.  Build caches are always excluded, and caches already tracked
        by an older SE version are removed from the index in the same scoped
        commit (the working copies remain available to local tooling).
        """
        allowed = [str(path) for path in task.get("allowed_files", [])]
        changed = repo.changed_paths(worktree)
        include = [
            path
            for path in changed
            if not attempts.is_ephemeral_build_artifact(path)
            and attempts.is_allowed_path(path, allowed)
        ]
        untrack = [
            path
            for path in repo.tracked_paths(worktree)
            if attempts.is_ephemeral_build_artifact(path)
        ]
        return repo.commit_scoped(worktree, message, include=include, untrack=untrack)

    def _quarantine_exhausted(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        repo: GitAdapter,
        result: attempts.AttemptOutcome,
        attempt_no: int,
    ) -> None:
        """Preserve the exhausted attempt's worktree as a read-only quarantine (D-056).

        Isolation is a fail-closed operation: if the move or the read-only pass
        fails, the task stays ``NEEDS_HUMAN`` and the run is left unsealed so a
        human can inspect the worktree. It must never bubble out to
        ``run_to_completion``'s ``_fail`` path, which would seal the run and set
        ``manifest.sealed_at`` (spec-infra §1.4 / G-35), contradicting the
        needs-human terminal state.
        """
        if result.worktree is None:
            return
        # spec-orchestrator §4.1: the ticket that owns the preserved worktree is
        # the execution ticket awaiting adjudication. Its status must say so and
        # its ``worktree`` must point at the isolated copy; otherwise a human (or
        # the UI) looking up the ticket three months later sees FAILED and a path
        # that no longer exists (D-056).
        ticket = self._owning_ticket(state, result)
        if ticket is not None:
            ticket["status"] = "NEEDS_HUMAN"
        try:
            destination = repo.quarantine_worktree(
                result.worktree, run_dir / "quarantine", str(task["id"])
            )
        except Exception as error:
            # Isolation failure is an I/O / internal error, not a configuration
            # error: G-58 limits ``config_error`` to input/config that fails the
            # dispatch precondition, and spec-ui §1.2 event 16 only allows the
            # ``startup`` / ``dispatch`` phases. The spec-defined record is the
            # ticket's ``error`` field (§4.1); ``tasks[]`` has no ``error`` field,
            # so writing one there would drift from the state schema. The run
            # stays unsealed either way.
            detail = f"quarantine failed: {type(error).__name__}: {error}"
            if ticket is not None:
                prior = ticket.get("error")
                ticket["error"] = f"{prior}; {detail}" if prior else detail
            return
        try:
            relative = destination.relative_to(run_dir).as_posix()
        except ValueError:
            relative = Path(destination).as_posix()
        task["quarantine"] = relative
        if ticket is not None:
            # The dispatch path is now empty; keep the ticket pointing at the
            # isolated worktree so adjudication can find it (D-056).
            ticket["worktree"] = str(destination)
        attempt_records = task.get("attempts")
        if isinstance(attempt_records, list) and attempt_records:
            attempt_records[-1]["quarantine"] = relative
        quarantined = state.get("quarantine")
        if not isinstance(quarantined, list):
            quarantined = state["quarantine"] = []
        quarantined.append({"task_id": task["id"], "path": relative})
        # spec-ui §1.2 #9: only a successful isolation is announced. A failed
        # move keeps the fail-closed path above and emits no event, so the UI
        # never shows a quarantine entry the filesystem does not have.
        self._persist(
            run_dir,
            state,
            [
                {
                    "event": "quarantine_created",
                    "task_id": task["id"],
                    "attempt": attempt_no,
                    "quarantine_path": relative,
                    "outcome": result.outcome,
                }
            ],
        )

    @staticmethod
    def _owning_ticket(
        state: dict[str, Any], result: attempts.AttemptOutcome
    ) -> dict[str, Any] | None:
        """Return the execution ticket that ran in the exhausted attempt's worktree."""
        record_ids = result.record.get("ticket_ids")
        wanted = (
            {str(ticket_id) for ticket_id in record_ids}
            if isinstance(record_ids, (list, tuple))
            else set()
        )
        source = str(result.worktree) if result.worktree is not None else None
        for ticket in state.get("tickets", []):
            if ticket.get("id") in wanted:
                return ticket
            if source is not None and ticket.get("worktree") == source:
                return ticket
        return None

    def _dispatch_coding_attempt(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        attempt_no: int,
        round_no: int,
        repo: GitAdapter,
        worktrees_root: Path,
        workflow: Mapping[str, Any],
        limit: int,
    ) -> attempts.AttemptOutcome:
        """Cut a clean worktree and dispatch one coding / rework ticket (D-052)."""
        if self._executor is None:
            raise attempts.DispatchConfigError("no CLI executor is injected")
        kind = task.get("kind")
        if kind not in {"coding", "test-code"}:
            raise attempts.DispatchConfigError(f"unsupported task kind {kind!r}")
        playbook = workflow["playbooks"].get(task["playbook"])
        if not isinstance(playbook, Mapping):
            raise attempts.DispatchConfigError(f"unknown playbook {task['playbook']!r}")
        nodes = {node["id"]: node for node in workflow["nodes"]}
        code_node = _execute_node(playbook, nodes)
        code_node_id = _safe_component(code_node["id"], "节点 id")
        # spec-orchestrator §4.1: ``<task-id>-a<attempt>-<node-id>``; a rework
        # attempt enters the playbook's ``retry_entry`` (D-052). #34 decouples
        # the budget round (node selection) from the monotonic attempt id.
        node_id = _safe_component(
            attempts.rework_node_id(playbook, round_no, code_node_id), "节点 id"
        )
        task_id = _safe_component(task["id"], "任务 id")
        ticket_id = _safe_component(f"{task_id}-a{attempt_no}-{node_id}", "票 id")
        # D-016 / spec-runtime §4.2: one worktree per ticket, cut fresh from
        # ``main``. Every attempt has its own ticket id, so a reused previous
        # tree (exit 99 in the leak probe) is a real regression, not the norm.
        worktree = worktrees_root / ticket_id
        try:
            repo.add_worktree(worktree)
        except Exception:
            try:
                repo.remove_worktree(worktree)
            except Exception:
                pass
            raise
        entry_node = nodes.get(node_id, code_node)
        role_code = str(entry_node.get("role", "coder" if attempt_no == 1 else "fixer"))
        ticket: dict[str, Any] = {
            "id": ticket_id,
            "task_id": task_id,
            "attempt_no": attempt_no,
            "node_id": node_id,
            "kind": kind,
            "role": role_code,
            "executor": "cli",
            "status": "QUEUED",
            "input_hash": "",
            "evidence": {},
            "worktree": str(worktree),
            "allowed_files": list(task.get("allowed_files", [])),
            "anchors": dict(task.get("anchors", {})),
        }
        if attempt_no > 1 or task.get("retry_reasons"):
            ticket["prior_evidence"] = adjudicate.retry_prior_evidence(task)
            prior_diff = task.get("last_coding_diff")
            if isinstance(prior_diff, str) and prior_diff.strip():
                # A retry gets a *fresh* worktree cut from main.  Without the
                # previous patch a fixer starts from the repository skeleton
                # again, so review feedback cannot be applied incrementally.
                ticket["prior_diff"] = prior_diff
        # CLI carriers receive only the ticket JSON.  Attach the same role
        # contract the direct executor already consumes, plus the frozen
        # artifacts, so the worker knows what to build and how to report it.
        # Previously the stdin prompt only named result.json; a real Claude
        # worker had no implementation/schema instructions and produced an
        # empty report, exhausting every attempt.
        role_config = self._roles().get(role_code)
        if role_config is not None:
            ticket["system"] = role_config.prompt
            ticket["schema"] = dict(role_config.output_schema)
            ticket["prompt"] = self._coding_prompt(run_dir, task, role_code)
        ticket["input_hash"] = hashlib.sha256(
            json.dumps(ticket, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
        state["tickets"].append(ticket)
        state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
        executor = self._bind_worktree(self._executor, worktree)
        probe = self._probe if self._probe is not None else _missing_worktree_gate
        changed_paths: list[str] = []

        def drift_check(_ticket: Mapping[str, Any]) -> str | None:
            changed_paths[:] = repo.diff_names(worktree)
            outside = attempts.drift_paths(changed_paths, task.get("allowed_files", []))
            return f"diff outside allowed_files: {outside}" if outside else None

        try:
            result = self._dispatch(
                run_dir,
                state,
                ticket,
                task,
                executor,
                probe,
                terminal=round_no >= limit,
                emit_run_status=False,
                drift_check=drift_check,
                review={"workflow": workflow, "repo": repo},
                round_no=round_no,
            )
            # Keep the previous attempt's patch before the retry scheduler
            # removes its worktree.  The next fresh worktree has no access to
            # that tree, so the fixer needs this snapshot in its brief.
            attempt_records = task.get("attempts")
            if (
                isinstance(attempt_records, list)
                and attempt_records
                and attempt_records[-1].get("attempt_no") == attempt_no
                and worktree.is_dir()
            ):
                diff_fn = getattr(repo, "diff_text", None)
                if callable(diff_fn):
                    diff = attempts.strip_ephemeral_diff(str(diff_fn(worktree)))
                    if diff.strip():
                        max_chars = 50000
                        task["last_coding_diff"] = (
                            diff
                            if len(diff) <= max_chars
                            else diff[:max_chars]
                            + "\n[prior_diff truncated: original length "
                            + str(len(diff))
                            + " chars]"
                        )
        except _RunTerminated:
            raise
        except Exception:
            try:
                repo.remove_worktree(worktree)
            except Exception:
                pass
            raise
        return attempts.AttemptOutcome(
            outcome=str(result["outcome"]),
            record=dict(result["record"]),
            worktree=worktree,
            error=result.get("error"),
        )

    @staticmethod
    def _coding_prompt(run_dir: Path, task: Mapping[str, Any], role_code: str) -> str:
        """Build the CLI worker brief from the frozen run artifacts."""
        lines = [
            f"你正在执行 SE 的 {role_code} 票据。只在当前 worktree 的 allowed_files 内实现，",
            "不要伪造结果；必须实际修改文件并运行可用的验证命令。",
            f"任务：{task.get('id')}；允许修改：{json.dumps(list(task.get('allowed_files', [])), ensure_ascii=False)}",
            f"锚点：{json.dumps(dict(task.get('anchors', {})), ensure_ascii=False, sort_keys=True)}",
        ]
        manifest_path = run_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                idea = manifest.get("idea") if isinstance(manifest, Mapping) else None
                if isinstance(idea, str) and idea.strip():
                    lines.extend(["", "原始需求：", idea])
            except (OSError, ValueError):
                pass
        for name in ("spec.md", "design.md", "task.md", "test.md"):
            artifact = run_dir / "artifacts" / name
            if artifact.is_file():
                try:
                    text = artifact.read_text(encoding="utf-8")
                except OSError:
                    continue
                lines.extend(["", f"## 冻结文档 {name}", text])
        if role_code == "fixer":
            attempts = task.get("attempts")
            previous = attempts[-1] if isinstance(attempts, list) and attempts else None
            if isinstance(previous, Mapping):
                review = previous.get("review")
                if isinstance(review, Mapping):
                    lines.extend(
                        [
                            "",
                            "## 上一轮独立评审（必须逐项处理）",
                            json.dumps(review, ensure_ascii=False, sort_keys=True, default=str),
                        ]
                    )
                prior_diff = task.get("last_coding_diff")
                if isinstance(prior_diff, str) and prior_diff.strip():
                    lines.extend(["", "## 上一轮实现补丁（在此行为基础上修复）", prior_diff])
        return "\n".join(lines)

    @staticmethod
    def _bind_worktree(executor: ExecutorAdapter, worktree: Path) -> ExecutorAdapter:
        """Bind a carrier to the attempt's worktree through its public API.

        Only ``CliAgentExecutor`` has a cwd; other adapters read the worktree
        from ``ticket["worktree"]`` themselves, so they are used unchanged.
        """
        with_cwd = getattr(executor, "with_cwd", None)
        if callable(with_cwd):
            return with_cwd(worktree)
        return executor

    def _roles(self) -> Mapping[str, Any]:
        """Load and cache role definitions once per orchestrator.

        Resolve roles from this orchestrator's frozen ``Config`` rather than
        re-reading ``se.toml`` from the process cwd, so dispatch and the CLI
        preflight observe the same central model mapping (T01). An explicit
        non-registered command does not consume a Claude model and keeps its
        legacy model-less role configs.
        """
        if self._role_cache is None:
            requires_cli_model = getattr(self._executor, "harness", None) is not None
            self._role_cache = dict(
                load_roles(config=self._config, _require_cli_model=requires_cli_model)
            )
        return self._role_cache

    @staticmethod
    def _review_node(workflow: Mapping[str, Any], playbook_name: str) -> Mapping[str, Any] | None:
        """Return the coding playbook's review node (type review, reviewer role)."""
        playbook = workflow.get("playbooks", {}).get(playbook_name)
        if not isinstance(playbook, Mapping):
            return None
        nodes = {
            str(node.get("id")): node
            for node in workflow.get("nodes", [])
            if isinstance(node, Mapping)
        }
        for node_id in playbook.get("nodes", []):
            node = nodes.get(str(node_id))
            if (
                isinstance(node, Mapping)
                and node.get("type") == "review"
                and node.get("role") == "reviewer"
            ):
                return node
        return None

    @staticmethod
    def _review_prompt(
        run_dir: Path,
        task: Mapping[str, Any],
        ticket: Mapping[str, Any],
        review_ticket_id: str,
        diff: str,
        implementation_evidence: Sequence[Mapping[str, Any]] = (),
        is_terminal_delivery: bool = True,
    ) -> str:
        """Assemble the reviewer user prompt: context, design section and diff."""
        anchors = task.get("anchors")
        anchor_map = anchors if isinstance(anchors, Mapping) else {}
        prior = task.get("attempts") or []
        lines = [
            f"任务：{task['id']}",
            f"票：{ticket['id']}",
            f"reviewer 票：{review_ticket_id}",
            f"尝试：{ticket.get('attempt_no')}",
            f"allowed_files：{json.dumps(list(task.get('allowed_files', [])), ensure_ascii=False)}",
            f"anchors：{json.dumps(dict(anchor_map), ensure_ascii=False, sort_keys=True)}",
            f"prior_evidence：{json.dumps(prior, ensure_ascii=False, sort_keys=True, default=str)}",
            "实施证据（供核对原始命令、退出码与产物）："
            f"{json.dumps(list(implementation_evidence), ensure_ascii=False, sort_keys=True, default=str)}",
            "",
            "design_section：",
            _design_section_text(run_dir, anchor_map) or "（无）",
            "",
            "完整 diff：",
            diff or "（无改动）",
        ]
        manifest_path = run_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                idea = manifest.get("idea") if isinstance(manifest, Mapping) else None
                if isinstance(idea, str) and idea.strip():
                    if is_terminal_delivery:
                        lines.extend(
                            [
                                "",
                                "原始需求（本票是最终集成交付任务，必须核对真实交付物）：",
                                idea.strip(),
                            ]
                        )
                    else:
                        lines.extend(
                            [
                                "",
                                "原始需求（仅作背景；本票是阶段子任务，不得要求它完成整机交付）：",
                                idea.strip(),
                                "评审范围：只核对本票 allowed_files、anchors/依赖合同、所属 TC 与实施证据。"
                                "其他阶段、最终 APK、CI 或 GitHub PR 尚未实现属于计划内拆分，"
                                "不得据此给 NOT_CONFIRMED。",
                            ]
                        )
            except (OSError, ValueError):
                pass
        return "\n".join(lines)

    def _run_review(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        coder_ticket: Mapping[str, Any],
        workflow: Mapping[str, Any],
        repo: GitAdapter,
        attempt_no: int,
        implementation_evidence: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any] | None:
        """Dispatch the reviewer ticket and derive the review outcome.

        Returns ``None`` when the playbook has no review node or no direct
        executor is injected, so planning / seeded flows keep their old shape.
        """
        node = self._review_node(workflow, str(task.get("playbook", "")))
        if node is None or self._direct_executor is None:
            return None
        node_id = _safe_component(str(node["id"]), "节点 id")
        task_id = _safe_component(str(task["id"]), "任务 id")
        review_id = _safe_component(f"{task_id}-a{attempt_no}-{node_id}", "票 id")
        role = self._roles().get("reviewer")
        worktree = str(coder_ticket.get("worktree") or "")
        diff = ""
        if worktree:
            diff_fn = getattr(repo, "diff_text", None)
            if callable(diff_fn):
                diff = attempts.strip_ephemeral_diff(str(diff_fn(worktree)))
        review_ticket: dict[str, Any] = {
            "id": review_id,
            "task_id": task_id,
            "attempt_no": attempt_no,
            "node_id": node_id,
            "kind": str(node.get("ticket_kind") or "doc"),
            "role": "reviewer",
            "executor": "direct",
            "status": "RUNNING",
            "input_hash": "",
            "evidence": {},
            "worktree": worktree,
        }
        contract_error: str | None = None
        executor_error: str | None = None
        if role is None:
            contract_error = "roles/reviewer is not configured"
            review_ticket.update(model="", system="", prompt="", schema={})
        else:
            coding_tasks = [
                item
                for item in state.get("tasks", [])
                if isinstance(item, Mapping) and item.get("id")
            ]
            dependent_ids = {
                str(dep) for other in coding_tasks for dep in (other.get("deps") or [])
            }
            is_terminal_delivery = task_id not in dependent_ids
            review_ticket.update(
                model=role.model,
                system=role.prompt,
                prompt=self._review_prompt(
                    run_dir,
                    task,
                    coder_ticket,
                    review_id,
                    diff,
                    implementation_evidence,
                    is_terminal_delivery=is_terminal_delivery,
                ),
                schema=dict(role.output_schema),
            )
            if role.executor != "direct":
                contract_error = f"reviewer role executor must be direct, got {role.executor!r}"
        review_ticket["input_hash"] = hashlib.sha256(
            json.dumps(review_ticket, sort_keys=True, ensure_ascii=False, default=str).encode(
                "utf-8"
            )
        ).hexdigest()
        state["tickets"].append(review_ticket)
        state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
        selected = {
            "event": "ticket_selected",
            "task_id": task_id,
            "ticket": review_id,
            "node": node_id,
            "kind": review_ticket["kind"],
            "role": "reviewer",
            "executor": "direct",
            "reason": "review node after gate PASS",
        }
        dispatched = {
            "event": "ticket_dispatched",
            "task_id": task_id,
            "ticket": review_id,
            "node": node_id,
            "kind": review_ticket["kind"],
            "role": "reviewer",
            "executor": "direct",
            "attempt": attempt_no,
            "input_hash": review_ticket["input_hash"],
            "pid": None,
        }
        self._persist(run_dir, state, [selected, dispatched])
        raw: Mapping[str, Any] = {}
        started_at: str | None = None
        ran_executor = False
        if contract_error is None:
            started_at = _now()
            ran_executor = True
            try:
                result = self._direct_executor.run(review_ticket, run_dir)
            except Exception as exc:
                detail = failure.redact(f"{type(exc).__name__}: {exc}") or type(exc).__name__
                contract_error = detail
                executor_error = detail
            else:
                if isinstance(result, Mapping):
                    raw = result
                else:
                    contract_error = (
                        f"reviewer executor returned {type(result).__name__}, expected Mapping"
                    )
        finished_at = _now() if ran_executor else None
        payload: Mapping[str, Any] = {}
        verdict: str | None = None
        rubric: list[Any] = []
        if contract_error is None:
            if raw.get("timed_out"):
                contract_error = f"reviewer timeout after {raw.get('timeout_s')}s"
            elif raw.get("returncode") != 0:
                contract_error = f"reviewer executor exit {raw.get('returncode')}"
            else:
                envelope = raw.get("result")
                if not isinstance(envelope, Mapping):
                    contract_error = "reviewer result unreadable"
                elif missing := _ENVELOPE_KEYS - set(envelope):
                    contract_error = f"reviewer envelope missing {sorted(missing)}"
                else:
                    candidate = envelope.get("payload")
                    if not isinstance(candidate, Mapping):
                        contract_error = "reviewer payload is not an object"
                    elif (
                        not isinstance(candidate.get("verdict"), str)
                        or candidate.get("verdict") not in _REVIEW_VERDICTS
                    ):
                        candidate_verdict = candidate.get("verdict")
                        if isinstance(candidate_verdict, str):
                            contract_error = "reviewer verdict invalid: string '[REDACTED]'"
                        else:
                            contract_error = (
                                f"reviewer verdict invalid: non-string "
                                f"{type(candidate_verdict).__name__}"
                            )
                    elif not isinstance(candidate.get("rubric"), list):
                        contract_error = "reviewer rubric must be a list"
                    else:
                        payload = candidate
                        verdict = str(candidate["verdict"])
                        rubric = list(candidate["rubric"])
        if ran_executor and finished_at is not None:
            # Record after the reviewer contract validation so a contract failure
            # is reflected in error_code; the ledger write still precedes every
            # persist/return and the seal (#157).
            self._record_usage(
                run_dir,
                review_ticket,
                raw,
                started_at=started_at or finished_at,
                finished_at=finished_at,
                executor_error=executor_error,
                contract_error=contract_error,
                harness=None,
            )
        if contract_error is not None:
            safe_contract_error = failure.redact(contract_error) or "reviewer contract error"
            review_ticket["status"] = "FAILED"
            review_ticket["error"] = safe_contract_error
            review_ticket["evidence"] = []
            return {
                "ticket_id": review_id,
                "ticket": review_ticket,
                "outcome": "FAIL_CONTRACT",
                "error": safe_contract_error,
                "status": "FAILED",
                "result": raw,
                "executor_error": executor_error,
                "event": finished_event(review_ticket, "FAILED", raw, safe_contract_error),
            }
        review_ticket["status"] = "DONE"
        assert verdict is not None
        review_ticket["verdict"] = verdict
        review_ticket["rubric"] = rubric

        review_ticket["evidence"] = [
            {"type": "review", "ref": review_id, "summary": f"verdict={verdict}"},
            *[
                {
                    "type": "rubric",
                    "ref": name,
                    "summary": f"{state}: {detail}",
                }
                for name, state, detail in map(_review_rubric_parts, rubric)
            ],
        ]
        event = finished_event(review_ticket, "DONE", raw, None)
        if verdict == "NOT_CONFIRMED":
            return {
                "ticket_id": review_id,
                "ticket": review_ticket,
                "outcome": "FAIL_REVIEW",
                "error": "reviewer verdict NOT_CONFIRMED",
                "status": "DONE",
                "result": raw,
                "executor_error": None,
                "event": event,
            }
        review_path = run_dir / "artifacts" / "review" / f"{task_id}.md"
        review_path.parent.mkdir(parents=True, exist_ok=True)
        _write_artifact(review_path, _render_review_artifact(run_dir, task, attempt_no, payload))
        return {
            "ticket_id": review_id,
            "ticket": review_ticket,
            "outcome": "PASS",
            "error": None,
            "status": "DONE",
            "result": raw,
            "executor_error": None,
            "event": event,
        }

    @staticmethod
    def _drop_empty_quarantine(run_dir: Path) -> None:
        """Remove the empty ``quarantine/`` skeleton when nothing was quarantined.

        ``RunStore`` creates the directory unconditionally; a run that never
        quarantines anything must not advertise the state (14c adds quarantine).
        """
        try:
            (run_dir / "quarantine").rmdir()
        except OSError:
            pass

    def _seal(self, run_dir: Path, sealed_at: str) -> None:
        """Write ``manifest.sealed_at`` last (spec-infra §1.4); then the run is read-only."""
        state = self._read_state(run_dir)
        if guard := seal_guard_error(state):
            raise ValueError(guard)
        manifest_path = run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["sealed_at"] = sealed_at
        self._store._write(manifest_path, manifest)

    def _fail(
        self,
        run_dir: Path,
        state: dict[str, Any],
        error: Exception,
        *,
        documents_approved: bool = False,
    ) -> None:
        """Terminate the run as ``failed`` and seal it (D-043 / D-058, spec-infra §1.4).

        ``se gc`` only deletes sealed runs and ``se seal`` only finishes
        ``completed`` / ``failed`` runs, so a validation error must not leave the
        directory permanently ``running``. Sealing a failed run still performs the
        seal action from spec-infra §1.4 / G-61: an already-approved document set
        moves ``approved -> frozen`` and ``CHANGELOG.md`` is generated. Both happen
        before ``manifest.sealed_at``, so nothing is written after the seal (G-35).
        A failure before the approved pass leaves the artifacts ``draft`` because
        D-061 only allows ``approved -> frozen`` at seal time.

        The bookkeeping failure never replaces the original error, which is
        re-raised by the caller.
        """
        previous = state["status"]
        state["status"], state["queue"] = "failed", []
        # A failed run must never keep a RUNNING ticket or a stale pid behind
        # (spec-runtime §4.7 / test_orchestrator.py): the child is already gone
        # or will be reaped by the caller's error path.
        state["running"] = []
        for ticket in state["tickets"]:
            if ticket.get("status") in {"RUNNING", "QUEUED"}:
                ticket["status"] = "FAILED"
        for task in state["tasks"]:
            if task.get("status") == "RUNNING":
                task["status"] = "FAILED"
            elif task.get("status") in {"READY", "TODO"}:
                task["status"] = "BLOCKED"
        failed_at = _now()
        reason = f"{type(error).__name__}: {error}"
        if isinstance(error, attempts.DispatchConfigError):
            phase = "config"
        elif isinstance(error, (ValueError, FileNotFoundError)):
            phase = "validation"
        else:
            phase = "internal"
        events: list[dict[str, Any]] = []
        if isinstance(error, attempts.DispatchConfigError):
            events.append(
                {
                    "event": "config_error",
                    "phase": "startup",
                    "code": "dispatch_config_error",
                    "message": reason,
                }
            )
        if documents_approved:
            try:
                _, frozen_events = freeze_documents(run_dir, "frozen")
            except Exception as freeze_error:
                error.add_note(f"failed to freeze documents for the failed run: {freeze_error}")
            else:
                events.extend(frozen_events)
        try:
            ChangelogWriter(run_dir).write(state["run_id"])
        except Exception as changelog_error:
            error.add_note(f"failed to generate CHANGELOG.md for the failed run: {changelog_error}")
        events.extend(
            [
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "failed",
                    "reason": reason,
                    "needs_human_count": sum(
                        1 for task in state["tasks"] if task["status"] == "NEEDS_HUMAN"
                    ),
                },
                {
                    "event": "run_failed",
                    "failed_at": failed_at,
                    "reason": reason,
                    "phase": phase,
                },
            ]
        )
        try:
            self._persist(run_dir, state, events)
            self._seal(run_dir, failed_at)
        except Exception as bookkeeping_error:
            error.add_note(f"failed to persist the run-level failed status: {bookkeeping_error}")

    def _tick_interval_s(self, state: Mapping[str, Any]) -> float:
        """Run.tick_interval_ms from the state snapshot, fallback to config (#33)."""
        config = state.get("config")
        run = config.get("run") if isinstance(config, Mapping) else None
        raw = run.get("tick_interval_ms") if isinstance(run, Mapping) else None
        if not isinstance(raw, int) or isinstance(raw, bool) or raw <= 0:
            raw = self._config.run.tick_interval_ms
        # Clamp so a tiny/zero tick can never busy-spin the resident loop.
        return max(0.01, raw / 1000.0)

    def _consume_control(
        self, run_dir: Path, state: dict[str, Any], *, only_pause: bool = False
    ) -> None:
        """Process every current ``control/*.json`` in ascending filename order.

        ``only_pause`` is the mid-run poll mode (#36): only ``pause`` commands
        are consumed; all other commands (and invalid files) stay pending for
        the post-executor boundary where the child tree is dead and cleaned.
        """
        for path in control.pending_files(run_dir):
            if control.already_done(run_dir, path.name):
                try:
                    control.discard(path)
                except OSError:
                    pass
                continue
            try:
                command = control.parse_command(path)
            except control.InvalidCommand as error:
                if only_pause:
                    continue
                try:
                    control.reject(run_dir, path, str(error))
                except OSError:
                    pass
                continue
            except FileNotFoundError:
                continue
            except OSError as error:
                try:
                    control.reject(run_dir, path, f"cannot read command: {error}")
                except OSError:
                    pass
                continue
            if only_pause and command.kind != "pause":
                continue
            if command.kind == "pause":
                self._apply_pause(run_dir, state, command)
            elif command.kind == "resume":
                self._apply_resume(run_dir, state)
            elif command.kind == "rerun-ticket":
                rejection = self._apply_rerun(run_dir, state, command)
                if rejection is not None:
                    code, message = rejection
                    try:
                        control.reject(run_dir, path, message, code=code)
                    except OSError:
                        pass
                    continue
            elif command.kind == "adjudicate":
                rejection = self._apply_adjudicate(run_dir, state, command)
                if rejection is not None:
                    code, message = rejection
                    try:
                        control.reject(run_dir, path, message, code=code)
                    except OSError:
                        pass
                    continue
            elif command.kind == "evaluation-decision":
                rejection = self._apply_evaluation_decision(run_dir, state, command)
                if rejection is not None:
                    code, message = rejection
                    try:
                        control.reject(run_dir, path, message, code=code)
                    except OSError:
                        pass
                    continue
            try:
                control.complete(run_dir, path)
            except OSError:
                pass
            if self._pending_seal is not None:
                sealed_at, self._pending_seal = self._pending_seal, None
                self._seal(run_dir, sealed_at)
                break

    def _pending_reject_requested(self, run_dir: Path, state: Mapping[str, Any]) -> bool:
        """Whether a valid terminal ``adjudicate reject`` is waiting (#36 G).

        The command is left untouched for the post-executor boundary so its
        terminal state change and seal happen only after the active child tree
        is dead and cleaned; mid-run polling only uses this as a cancel signal.
        """
        for path in control.pending_files(run_dir):
            if control.already_done(run_dir, path.name):
                continue
            try:
                command = control.parse_command(path)
            except (control.InvalidCommand, OSError):
                continue
            if command.kind != "adjudicate" or command.payload.get("decision") != "reject":
                continue
            task_id = command.payload.get("task_id")
            if (
                isinstance(task_id, str)
                and adjudicate.semantic_rejection(state, task_id, "reject") is None
            ):
                return True
        return False

    def _apply_rerun(
        self, run_dir: Path, state: dict[str, Any], command: control.Command
    ) -> tuple[str, str] | None:
        """Validate and requeue one ``rerun-ticket`` request (#34).

        Returns ``(code, message)`` for a semantic rejection, or ``None`` when
        the task item was requeued as READY. Only the task status changes: the
        attempt budget and the attempts history stay intact.
        """
        task_id = str(command.payload.get("task_id", ""))
        task = next(
            (item for item in state.get("tasks", []) if item.get("id") == task_id),
            None,
        )
        if task is None:
            return ("INVALID_COMMAND", f"rerun-ticket: unknown task_id {task_id!r}")
        tickets = [
            ticket for ticket in state.get("tickets", []) if ticket.get("task_id") == task_id
        ]
        if task.get("status") == "RUNNING" or any(
            ticket.get("status") == "RUNNING" for ticket in tickets
        ):
            return ("TASK_RUNNING", f"{task_id} still has a RUNNING ticket")
        attempts_list = task.get("attempts") or []
        last_attempt = attempts_list[-1] if attempts_list else None
        last_passed = isinstance(last_attempt, Mapping) and last_attempt.get("outcome") == "PASS"
        if task.get("status") == "DONE" or last_passed:
            return ("TASK_DONE", f"{task_id} is already DONE")
        default_limit = int(
            state.get("config", {}).get("run", {}).get("attempt_limit")
            or self._config.run.attempt_limit
        )
        limit = int(task.get("retry_limit") or default_limit)
        used = int(task.get("attempt", 0))
        if used >= limit:
            return (
                "BUDGET_EXHAUSTED",
                f"{task_id} retry budget exhausted ({used}/{limit}); "
                "only adjudicate retry can start another attempt",
            )
        status_changed = task.get("status") != "READY"
        task["status"] = "READY"
        events: list[dict[str, Any]] = []
        if (
            state.get("status") == "needs_human"
            and not self._paused
            and self._resume_target(state) == "running"
        ):
            previous = state["status"]
            state["status"] = "running"
            needs_human_count = sum(
                1
                for item in state.get("tasks", [])
                if isinstance(item, Mapping) and item.get("status") == "NEEDS_HUMAN"
            )
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "running",
                    "reason": "rerun-ticket command re-queued a task",
                    "needs_human_count": needs_human_count,
                }
            )
            status_changed = True
        if status_changed:
            self._persist(run_dir, state, events)
        return None

    def _apply_adjudicate(
        self, run_dir: Path, state: dict[str, Any], command: control.Command
    ) -> tuple[str, str] | None:
        """Validate and apply one ``adjudicate`` request (#35a)."""
        task_id = str(command.payload.get("task_id", ""))
        decision = str(command.payload.get("decision", ""))
        reason = str(command.payload.get("reason", ""))
        rejection = adjudicate.semantic_rejection(state, task_id, decision)
        if rejection is not None:
            return rejection
        task = adjudicate.find_task(state, task_id)
        assert task is not None
        if decision == "accept":
            return self._accept_quarantine(run_dir, state, task, command, reason)
        if decision == "reject":
            self._reject_task(run_dir, state, task, command, reason)
            return None
        self._retry_task(run_dir, state, task, command, reason)
        return None

    @staticmethod
    def _is_doc_task(task: Mapping[str, Any]) -> bool:
        """Return whether *task* is a planning document / discussion task."""
        return task.get("phase") == "planning" or task.get("kind") in {"doc", "discussion"}

    def _accept_quarantine(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        command: control.Command,
        reason: str,
    ) -> tuple[str, str] | None:
        """Accept a quarantined coding tree or a validated document artifact."""
        if self._is_doc_task(task):
            return self._accept_doc(run_dir, state, task, command, reason)
        task_id = str(task["id"])
        repo = self._git or CliGit(run_dir / "project", git_bin=self._config.git.bin)
        ticket = adjudicate.owning_ticket(state, task_id)
        quarantine = adjudicate.quarantine_dir(run_dir, task)
        if quarantine is None or not quarantine.is_dir():
            return ("MERGE_FAILED", f"{task_id} has no quarantine directory to accept")
        attempt_no = int(ticket.get("attempt_no") or 0) if ticket else 0
        ticket_id = str(ticket["id"]) if ticket else f"{task_id}-a{attempt_no}-human"
        message = f"feat({task_id}): human accept attempt {attempt_no}"
        try:
            base = repo.base_commit(quarantine)
            # Generated leftovers may keep the worktree "dirty" after an
            # earlier scoped accept commit.  The idempotent scoped commit
            # returns the existing HEAD in that case instead of committing
            # caches or failing on an empty commit.
            head = self._commit_ticket_delta(repo, quarantine, message, task)
            if head == base:
                return ("MERGE_FAILED", f"{task_id} quarantine has no changes to accept")
            merge_sha = repo.merge_no_ff(head, message)
            changes = repo.merged_changes(merge_sha)
        except Exception as error:
            return (
                "MERGE_FAILED",
                f"{task_id} accept merge failed: {type(error).__name__}: {error}",
            )
        previous = state["status"]
        paused = previous == "paused" or self._paused
        task["status"] = "DONE"
        task["human_accept"] = True
        adjudicate.settle_tickets(state, task_id, "FAILED")
        if ticket is not None:
            ticket["status"] = "DONE"
        adjudicate.recompute_downstream(state)
        changelog_ticket = ticket or {
            "id": ticket_id,
            "attempt_no": attempt_no,
            "role": "coder",
        }
        seq = self._append_changelog(
            run_dir,
            task,
            changelog_ticket,
            changes,
            merge_sha,
            status="HUMAN_ACCEPT",
            human_accept=True,
            reason_override=reason,
        )
        events: list[dict[str, Any]] = [
            {
                "event": "adjudication_received",
                "task_id": task_id,
                "decision": "accept",
                "reason": reason,
                "command_file": command.name,
            },
            {
                "event": "human_accept",
                "task_id": task_id,
                "attempt": attempt_no,
                "ticket": ticket_id,
                "commit": merge_sha,
                "merged": True,
                "reason": reason,
            },
            {
                "event": "merge_completed",
                "task_id": task_id,
                "ticket": ticket_id,
                "attempt": attempt_no,
                "commit": merge_sha,
                "files_modified": changes,
                "human_accept": True,
            },
            {
                "event": "changelog_appended",
                "task_id": task_id,
                "ticket": ticket_id,
                "attempt": attempt_no,
                "changelog_seq": seq,
                "commit": merge_sha,
                "status": "HUMAN_ACCEPT",
                "files_modified": changes,
            },
        ]
        if not paused and previous != "running":
            needs_human_count = sum(
                1 for item in state["tasks"] if item.get("status") == "NEEDS_HUMAN"
            )
            state["status"] = "running"
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "running",
                    "reason": "adjudicate accept merged quarantine; run resumes",
                    "needs_human_count": needs_human_count,
                }
            )
        self._persist(run_dir, state, events)
        return None

    def _accept_doc(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        command: control.Command,
        reason: str,
    ) -> tuple[str, str] | None:
        """Accept a document task only when its on-disk artifact passes C validation.

        Validation runs before any state / event / changelog mutation, so a
        rejected ``accept`` leaves the run byte-for-byte unchanged and its
        filename reusable. A document accept never commits or writes changelog
        rows (user decision, #35b): it records ``human_accept`` with
        ``merged=false`` and resumes the flow.
        """
        task_id = str(task["id"])
        ticket = adjudicate.owning_ticket(state, task_id)
        probe = self._planning_probe()
        if ticket is None or probe is None:
            return (
                "DOC_VALIDATION_FAILED",
                f"{task_id} has no document ticket or C validator to accept",
            )
        try:
            exit_code = probe(ticket, run_dir)
        except Exception as error:
            return (
                "DOC_VALIDATION_FAILED",
                f"{task_id} document validation error: {type(error).__name__}: {error}",
            )
        if exit_code != 0:
            return (
                "DOC_VALIDATION_FAILED",
                f"{task_id} document failed C validation (exit {exit_code})",
            )
        task["status"] = "DONE"
        task["human_accept"] = True
        adjudicate.settle_tickets(state, task_id, "FAILED")
        ticket["status"] = "DONE"
        adjudicate.recompute_downstream(state)
        attempt_no = int(ticket.get("attempt_no") or 0)
        ticket_id = str(ticket["id"])
        previous = state["status"]
        paused = previous == "paused" or self._paused
        events: list[dict[str, Any]] = [
            {
                "event": "adjudication_received",
                "task_id": task_id,
                "decision": "accept",
                "reason": reason,
                "command_file": command.name,
            },
            {
                "event": "human_accept",
                "task_id": task_id,
                "attempt": attempt_no,
                "ticket": ticket_id,
                "merged": False,
                "reason": reason,
            },
        ]
        if not paused and previous != "running" and self._resume_target(state) == "running":
            needs_human_count = sum(
                1 for item in state["tasks"] if item.get("status") == "NEEDS_HUMAN"
            )
            state["status"] = "running"
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "running",
                    "reason": "adjudicate accept accepted document; run resumes",
                    "needs_human_count": needs_human_count,
                }
            )
        self._persist(run_dir, state, events)
        return None

    def _reject_task(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        command: control.Command,
        reason: str,
    ) -> None:
        """Discard quarantine and terminate the run as ``failed`` (human_reject)."""
        task_id = str(task["id"])
        repo = self._git or CliGit(run_dir / "project", git_bin=self._config.git.bin)
        quarantine = adjudicate.quarantine_dir(run_dir, task)
        if quarantine is not None:
            try:
                repo.remove_worktree(quarantine)
            except Exception:
                pass
        adjudicate.clear_quarantine(state, task_id)
        task["status"] = "FAILED"
        task.pop("human_accept", None)
        adjudicate.settle_tickets(state, task_id, "FAILED")
        for ticket in state.get("tickets", []):
            if ticket.get("status") in {"RUNNING", "QUEUED"}:
                worktree = ticket.get("worktree")
                if isinstance(worktree, str) and worktree:
                    try:
                        repo.remove_worktree(worktree)
                    except Exception:
                        pass
                ticket["status"] = "FAILED"
        adjudicate.recompute_downstream(state)
        for item in state.get("tasks", []):
            if item.get("status") == "RUNNING":
                item["status"] = "FAILED"
            elif item.get("status") in {"READY", "TODO"}:
                item["status"] = "BLOCKED"
        previous = state["status"]
        state["status"], state["queue"], state["running"] = "failed", [], []
        failed_at = _now()
        events: list[dict[str, Any]] = [
            {
                "event": "adjudication_received",
                "task_id": task_id,
                "decision": "reject",
                "reason": reason,
                "command_file": command.name,
            }
        ]
        try:
            _, frozen_events = freeze_documents(run_dir, "frozen")
        except Exception:
            pass
        else:
            events.extend(frozen_events)
        try:
            ChangelogWriter(run_dir).write(state["run_id"])
        except Exception:
            pass
        needs_human_count = sum(1 for item in state["tasks"] if item.get("status") == "NEEDS_HUMAN")
        events.extend(
            [
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "failed",
                    "reason": f"human reject: {reason}",
                    "needs_human_count": needs_human_count,
                },
                {
                    "event": "run_failed",
                    "failed_at": failed_at,
                    "reason": reason,
                    "phase": "human_reject",
                    "task_id": task_id,
                },
            ]
        )
        self._persist(run_dir, state, events)
        # Sealed by ``_consume_control`` after the command file moves to done/.
        self._pending_seal = failed_at

    def _retry_task(
        self,
        run_dir: Path,
        state: dict[str, Any],
        task: dict[str, Any],
        command: control.Command,
        reason: str,
    ) -> None:
        """Discard quarantine, reset the budget and inject the human reason."""
        task_id = str(task["id"])
        repo = self._git or CliGit(run_dir / "project", git_bin=self._config.git.bin)
        quarantine = adjudicate.quarantine_dir(run_dir, task)
        if quarantine is not None:
            try:
                repo.remove_worktree(quarantine)
            except Exception:
                pass
        adjudicate.clear_quarantine(state, task_id)
        adjudicate.settle_tickets(state, task_id, "FAILED")
        task["attempt"] = 0
        task.pop("human_accept", None)
        reasons = task.get("retry_reasons")
        if not isinstance(reasons, list):
            reasons = task["retry_reasons"] = []
        reasons.append({"reason": reason, "at": _now()})
        done = {item["id"] for item in state["tasks"] if item.get("status") == "DONE"}
        task["status"] = "READY" if all(dep in done for dep in task.get("deps", [])) else "TODO"
        adjudicate.recompute_downstream(state)
        previous = state["status"]
        events: list[dict[str, Any]] = [
            {
                "event": "adjudication_received",
                "task_id": task_id,
                "decision": "retry",
                "reason": reason,
                "command_file": command.name,
            }
        ]
        if (
            previous != "paused"
            and not self._paused
            and self._has_dispatchable_task(state)
            and previous != "running"
        ):
            needs_human_count = sum(
                1 for item in state["tasks"] if item.get("status") == "NEEDS_HUMAN"
            )
            state["status"] = "running"
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous,
                    "to": "running",
                    "reason": "adjudicate retry re-queued a task",
                    "needs_human_count": needs_human_count,
                }
            )
        self._persist(run_dir, state, events)

    def _resume_eval(
        self,
        state: dict[str, Any],
        previous: str,
        paused: bool,
        events: list[dict[str, Any]],
        reason: str,
    ) -> None:
        if paused or previous in {"running", "failed", "completed"}:
            return
        state["status"] = "running"
        count = sum(
            isinstance(item, Mapping) and item.get("status") == "NEEDS_HUMAN"
            for item in state.get("tasks") or []
        )
        event: dict[str, Any] = {"event": "run_status_changed", "from": previous, "to": "running"}
        event.update(reason=reason, needs_human_count=count)
        events.append(event)

    def _apply_evaluation_decision(
        self, run_dir: Path, state: dict[str, Any], command: control.Command
    ) -> tuple[str, str] | None:
        """Validate and apply one ``evaluation-decision`` command (spec-evaluation §7)."""
        payload = command.payload
        rejection = evaluation_decisions.semantic_rejection(state, run_dir, payload)
        if rejection is not None:
            return rejection
        hd, acceptance, decision = evaluation_decisions.write_records(
            run_dir, state, payload, command.name
        )
        evaluation_id, kind, reason = hd["evaluation_id"], hd["decision"], hd["reason"]
        ev = state["evaluation"]
        previous = state["status"]
        paused = previous == "paused" or self._paused
        ev["human_decision_ids"] = [
            *list(ev.get("human_decision_ids") or []),
            hd["human_decision_id"],
        ]
        ev["waiting_human"] = None
        task = evaluation_decisions.find_task(state)
        events: list[dict[str, Any]] = [
            {
                "event": "evaluation_human_decision_recorded",
                "human_decision_id": hd["human_decision_id"],
                "evaluation_id": evaluation_id,
                "decision": kind,
                "reason": reason,
                "command_file": command.name,
            }
        ]
        if kind == "accept":
            assert acceptance is not None and decision is not None
            ev.update(
                status="accepted",
                current_acceptance_id=acceptance["acceptance_id"],
                last_decision_id=decision["decision_id"],
            )
            if task is not None:
                task["status"] = "DONE"
                task["evaluation_acceptance_id"] = acceptance["acceptance_id"]
                task["evaluation_waiting"], task["evaluation_terminated"] = None, False
            adjudicate.recompute_downstream(state)
            events.append(
                {
                    "event": "evaluation_acceptance_recorded",
                    "acceptance_id": acceptance["acceptance_id"],
                    "evaluation_id": acceptance["evaluation_id"],
                    "decision_id": acceptance["decision_id"],
                    "human_decision_id": acceptance["human_decision_id"],
                    "proposal_revision_id": acceptance["proposal_revision_id"],
                    "proposal_hash": acceptance["proposal_hash"],
                    "acceptance_kind": acceptance["acceptance_kind"],
                }
            )
            self._resume_eval(state, previous, paused, events, "evaluation decision accept")
            self._persist(run_dir, state, events)
            return None
        if kind == "terminate":
            failed_at = _now()
            ev.update(status="terminated", current_acceptance_id=None)
            if task is not None:
                task["status"] = "FAILED"
                task["evaluation_terminated"] = True
                task["evaluation_waiting"], task["evaluation_acceptance_id"] = None, None
            adjudicate.recompute_downstream(state)
            state["status"], state["queue"], state["running"] = "failed", [], []
            state["failed_at"] = failed_at
            needs_human_count = sum(
                1
                for item in state.get("tasks") or []
                if isinstance(item, Mapping) and item.get("status") == "NEEDS_HUMAN"
            )
            events.extend(
                [
                    {
                        "event": "evaluation_terminated",
                        "evaluation_id": evaluation_id,
                        "human_decision_id": hd["human_decision_id"],
                        "reason": reason,
                    },
                    {
                        "event": "run_status_changed",
                        "from": previous,
                        "to": "failed",
                        "reason": f"human terminate: {reason}",
                        "needs_human_count": needs_human_count,
                    },
                    {
                        "event": "run_failed",
                        "failed_at": failed_at,
                        "reason": reason,
                        "phase": "human_terminate",
                    },
                ]
            )
            self._persist(run_dir, state, events)
            self._pending_seal = failed_at
            return None
        # request_revision / retry_evaluation: clear waiting and re-queue the task.
        ev.update(status="running", waiting_human=None, current_acceptance_id=None)
        if kind == "request_revision":
            adjustments = ev.get("budget_adjustments")
            if not isinstance(adjustments, list):
                adjustments = ev["budget_adjustments"] = []
            adjustments.append(
                {
                    "human_decision_id": hd["human_decision_id"],
                    "extra_revisions": 1,
                    "evaluation_id": evaluation_id,
                    "at": _now(),
                }
            )
        if task is not None:
            task["status"] = "READY"
            task["evaluation_waiting"], task["evaluation_acceptance_id"] = None, None
            task["evaluation_terminated"] = False
            if kind == "retry_evaluation":
                task["attempt"] = 0
        adjudicate.recompute_downstream(state)
        self._resume_eval(state, previous, paused, events, f"evaluation decision {kind}")
        self._persist(run_dir, state, events)
        return None

    def _apply_pause(self, run_dir: Path, state: dict[str, Any], command: control.Command) -> None:
        kill_running = bool(command.payload.get("kill_running", False))
        self._paused = True
        # #36: honor kill_running even when the run is already paused and a
        # previous graceful pause let the current child keep running.
        if kill_running and self._dispatch_active:
            self._cancel_requested = True
        status = state.get("status")
        if status in {"completed", "failed", "paused"}:
            return
        state["status"] = "paused"
        needs_human_count = sum(1 for task in state["tasks"] if task.get("status") == "NEEDS_HUMAN")
        self._persist(
            run_dir,
            state,
            [
                {
                    "event": "run_status_changed",
                    "from": status,
                    "to": "paused",
                    "reason": "pause command received",
                    "needs_human_count": needs_human_count,
                }
            ],
        )

    def _apply_resume(self, run_dir: Path, state: dict[str, Any]) -> None:
        self._paused = False
        if state.get("status") != "paused":
            return
        target = self._resume_target(state)
        if target == "paused":
            return
        state["status"] = target
        needs_human_count = sum(1 for task in state["tasks"] if task.get("status") == "NEEDS_HUMAN")
        self._persist(
            run_dir,
            state,
            [
                {
                    "event": "run_status_changed",
                    "from": "paused",
                    "to": target,
                    "reason": "resume command received",
                    "needs_human_count": needs_human_count,
                }
            ],
        )

    @staticmethod
    def _resume_target(state: Mapping[str, Any]) -> str:
        tasks = [task for task in state.get("tasks", []) if isinstance(task, Mapping)]
        needs_human = sum(1 for task in tasks if task.get("status") == "NEEDS_HUMAN")
        if needs_human >= 2:
            return "paused"
        done = {task.get("id") for task in tasks if task.get("status") == "DONE"}
        dispatchable = any(
            task.get("status") in {"READY", "TODO"}
            and all(dep in done for dep in task.get("deps", []))
            for task in tasks
        )
        if dispatchable:
            return "running"
        if needs_human:
            return "needs_human"
        return "running"

    def _control_gate(self, run_dir: Path, state: dict[str, Any]) -> bool:
        """Consume control; block until resumed in resident mode, else stop dispatch."""
        self._consume_control(run_dir, state)
        if state.get("status") in {"completed", "failed"}:
            return False
        while self._paused or state.get("status") == "paused":
            if state.get("status") in {"completed", "failed"}:
                return False
            if not self._wait_for_control:
                return False
            time.sleep(self._tick_interval_s(state))
            self._consume_control(run_dir, state)
        return True

    @staticmethod
    def _has_dispatchable_task(
        state: Mapping[str, Any], kinds: frozenset[str] | None = None
    ) -> bool:
        """Return whether a task item is ready to dispatch right now."""
        tasks = [task for task in state.get("tasks", []) if isinstance(task, Mapping)]
        done = {task.get("id") for task in tasks if task.get("status") == "DONE"}
        return any(
            (kinds is None or task.get("kind") in kinds)
            and task.get("status") in {"READY", "TODO"}
            and all(dep in done for dep in task.get("deps", []))
            for task in tasks
        )

    def _wait_resident(self, run_dir: Path, state: dict[str, Any]) -> bool:
        """Poll control at needs_human/paused; return True to re-enter dispatch (#33/#34).

        A paused run (including the two-``NEEDS_HUMAN`` latch) never resumes on
        its own; only an explicit ``resume`` clears it. Returns False once the
        run reaches ``completed`` / ``failed``.
        """
        while True:
            status = state.get("status")
            if status in {"completed", "failed"}:
                return False
            if status == "running" and not self._paused:
                return True
            if status != "paused" and not self._paused and self._has_dispatchable_task(state):
                return True
            time.sleep(self._tick_interval_s(state))
            self._consume_control(run_dir, state)

    def run_once(self, run_dir: str | Path | None = None) -> Mapping[str, Any] | None:
        """Pick one ticket, run its child + probe, and persist the verdict."""
        if run_dir is not None:
            self._run_dir = Path(run_dir)
        if self._run_dir is None or self._executor is None or self._probe is None:
            raise RuntimeError("start() with an executor and probe is required")
        run_dir = self._run_dir
        state = self._read_state(run_dir)
        self._reconcile_orphans(run_dir, state)
        self._consume_control(run_dir, state)
        # D-053 / D-057: a paused run (or any non-running run) must not dispatch.
        if self._paused or state.get("status") != "running":
            return None
        ticket = next((item for item in state["tickets"] if item["status"] == "QUEUED"), None)
        if ticket is None:
            return None
        task = next(item for item in state["tasks"] if item["id"] == ticket["task_id"])
        return self._dispatch(run_dir, state, ticket, task, self._executor, self._probe)

    def _reconcile_orphans(self, run_dir: Path, state: dict[str, Any]) -> bool:
        """Heal persisted RUNNING survivors before any new dispatch; second call is a no-op."""
        raw_entries = state.get("running") or []
        entries = [entry for entry in raw_entries if isinstance(entry, Mapping)]
        tickets = [item for item in state.get("tickets", []) if isinstance(item, dict)]
        stale_tickets = [item for item in tickets if item.get("status") == "RUNNING"]
        if not entries and not stale_tickets:
            return False
        reports: list[dict[str, Any]] = []
        handled: set[str] = set()
        for entry in entries:
            ticket_id = str(entry.get("ticket_id") or "")
            handled.add(ticket_id)
            pid = entry.get("pid")
            expected = entry.get("pid_create_time")
            report: dict[str, Any] = {
                "task_id": entry.get("task_id"),
                "ticket": ticket_id,
                "pid": pid,
                "alive": False,
                "stopped": False,
            }
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
                report["reason"] = "invalid_pid"
            else:
                actual = _pid_create_time(pid)
                report["alive"] = actual is not None
                if not isinstance(expected, (int, float)) or isinstance(expected, bool):
                    report["reason"] = (
                        "unverified_legacy_pid" if actual is not None else "process_missing"
                    )
                elif actual is None:
                    report["reason"] = "process_missing"
                elif abs(actual - float(expected)) >= 0.001:
                    report["reason"] = "pid_reused"
                else:
                    stopped = _terminate_verified_tree(pid, float(expected))
                    report["stopped"] = stopped
                    report["alive"] = _pid_create_time(pid) is not None
                    report["reason"] = (
                        "live_orphan_stopped" if stopped else "live_orphan_stop_unconfirmed"
                    )
            reports.append(report)
        for ticket in stale_tickets:
            if str(ticket.get("id")) not in handled:
                reports.append(
                    {
                        "task_id": ticket.get("task_id"),
                        "ticket": ticket.get("id"),
                        "pid": None,
                        "alive": False,
                        "stopped": False,
                        "reason": "running_without_pid_record",
                    }
                )
        by_id = {str(item.get("id")): item for item in tickets}
        tasks_by_id = {
            str(item.get("id")): item for item in state.get("tasks", []) if isinstance(item, dict)
        }
        marked: list[str] = []
        events: list[dict[str, Any]] = []
        for report in reports:
            ticket_id = str(report.get("ticket") or "")
            target_ticket: dict[str, Any] | None = by_id.get(ticket_id)
            if target_ticket is not None and target_ticket.get("status") == "RUNNING":
                reason = str(report["reason"])
                decision = failure.FailureDecision(
                    "interrupted",
                    "orphaned_running",
                    f"recovered stale RUNNING: {reason}",
                    False,
                    False,
                )
                fields = failure.verdict_fields(
                    decision,
                    "FAIL_INTERRUPTED",
                    True,
                    int(target_ticket.get("attempt_no", 1) or 1),
                    self._clock,
                    self._config.run,
                )
                fields["outcome"] = "FAIL_INTERRUPTED"
                target_ticket["status"] = "FAILED"
                target_ticket["evidence"] = []
                target_ticket["error"] = f"recovered stale RUNNING: {reason}"
                target_ticket.update(fields)
                task = tasks_by_id.get(str(target_ticket.get("task_id")))
                if task is not None:
                    task.update(fields)
                    task["status"] = "NEEDS_HUMAN"
                state["last_failure"] = {
                    "task_id": target_ticket.get("task_id"),
                    "ticket": ticket_id,
                    "attempt": target_ticket.get("attempt_no"),
                    "outcome": "FAIL_INTERRUPTED",
                    **fields,
                }
                marked.append(ticket_id)
                report.update(fields)
        state["running"] = []
        state["queue"] = [item["id"] for item in tickets if item.get("status") == "QUEUED"]
        previous_status = str(state.get("status"))
        if previous_status == "paused":
            target_status = "paused"
        elif previous_status in {"completed", "failed"}:
            target_status = previous_status
        else:
            target_status = attempts.run_status_for(state["tasks"], state["queue"])
        if target_status != previous_status:
            state["status"] = target_status
            events.append(
                {
                    "event": "run_status_changed",
                    "from": previous_status,
                    "to": target_status,
                    "reason": "persisted orphan reconciliation completed before dispatch",
                }
            )
        events.append(
            {
                "event": "run_reconciled",
                "reason": ", ".join(dict.fromkeys(str(item["reason"]) for item in reports)),
                "reports": reports,
                "tickets_marked_failed": marked,
                "previous_run_status": previous_status,
                "run_status": target_status,
            }
        )
        touched = {str(item.get("id")) for item in stale_tickets}
        touched.update(str(item.get("ticket") or "") for item in reports)
        for ticket_id in touched:
            if ticket_id:
                try:
                    (run_dir / "logs" / ticket_id / "heartbeat.json").unlink()
                except OSError:
                    pass
        self._persist(run_dir, state, events)
        return True

    def _dispatch(
        self,
        run_dir: Path,
        state: dict[str, Any],
        ticket: dict[str, Any],
        task: dict[str, Any],
        executor: ExecutorAdapter,
        probe: Callable[[Mapping[str, Any], Path], int],
        *,
        terminal: bool = True,
        emit_run_status: bool = True,
        record_attempt: bool = True,
        drift_check: Callable[[Mapping[str, Any]], str | None] | None = None,
        review: Mapping[str, Any] | None = None,
        round_no: int | None = None,
        keep_task_active: bool = False,
        result_validator: Callable[[Mapping[str, Any]], str | None] | None = None,
    ) -> Mapping[str, Any]:
        """Run one ticket through the executor + probe and persist its verdict.

        ``terminal=False`` leaves a failed task ``READY`` so the rework loop can
        schedule another clean attempt; ``emit_run_status=False`` keeps the
        attempt loop in charge of the run-level status; ``drift_check`` runs
        after a contract-valid result and turns an out-of-whitelist diff into
        ``FAILED_DRIFT`` / ``FAIL_DRIFT`` (D-017 / §4.5). ``round_no`` is the
        budget round for a coding attempt (#34); planning / seeded callers keep
        the ticket's attempt number.
        """
        ticket["status"] = task["status"] = "RUNNING"
        previous_attempt = task.get("attempt", 0)
        task["attempt"] = round_no if round_no is not None else ticket["attempt_no"]
        started_at = _now()
        started_clock = self._clock()
        effective_timeout_s = float(getattr(executor, "timeout_s", self._config.timeouts.coding_s))
        deadline_at = _iso_at(started_clock + effective_timeout_s)
        running_record: dict[str, Any] = {
            "ticket_id": ticket["id"],
            "task_id": ticket["task_id"],
            "pid": None,
            "pid_create_time": None,
            "phase": "starting",
            "started_at": started_at,
            "last_activity_at": started_at,
            "deadline_at": deadline_at,
            "timeout_s": effective_timeout_s,
        }
        last_heartbeat_clock: float | None = None
        heartbeat_write_failures = 0
        state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
        selected = {
            "event": "ticket_selected",
            "task_id": ticket["task_id"],
            "ticket": ticket["id"],
            "node": ticket["node_id"],
            "kind": ticket["kind"],
            "role": ticket["role"],
            "executor": ticket["executor"],
            "reason": "first QUEUED ticket in queue order",
        }
        dispatched = {
            "event": "ticket_dispatched",
            "task_id": ticket["task_id"],
            "ticket": ticket["id"],
            "node": ticket["node_id"],
            "kind": ticket["kind"],
            "role": ticket["role"],
            "executor": ticket["executor"],
            "attempt": ticket["attempt_no"],
            "input_hash": ticket["input_hash"],
        }
        for extra_key in ("round", "utterance_id"):
            if extra_key in ticket:
                selected[extra_key] = ticket[extra_key]
                dispatched[extra_key] = ticket[extra_key]
        spawn_seen = False

        def on_start(pid: int) -> None:
            # spec-ui §1.2 #5: dispatch is recorded when the child starts, with its pid.
            nonlocal spawn_seen
            if spawn_seen:
                return
            spawn_seen = True
            running_record.update(
                {"pid": pid, "pid_create_time": _pid_create_time(pid), "phase": "running"}
            )
            state["running"] = [running_record]
            try:
                self._persist(run_dir, state, [selected, dict(dispatched, pid=pid)])
            except Exception:
                # The heartbeat/status file is not the authority for success.
                # Keep the child supervised; a later durable transition converges.
                nonlocal heartbeat_write_failures
                heartbeat_write_failures += 1

        def on_heartbeat(payload: Mapping[str, Any]) -> None:
            nonlocal last_heartbeat_clock, heartbeat_write_failures
            if not spawn_seen or running_record.get("pid") != payload.get("pid"):
                return
            now_clock = self._clock()
            interval = float(self._config.run.heartbeat_interval_s)
            if (
                last_heartbeat_clock is not None
                and now_clock - last_heartbeat_clock < interval * 0.9
            ):
                return
            progress = bool(payload.get("progress"))
            observed_at = _iso_at(now_clock)
            if progress:
                running_record["last_activity_at"] = observed_at
            running_record["last_observed_at"] = observed_at
            remaining = payload.get("remaining_s")
            if isinstance(remaining, (int, float)) and remaining >= 0:
                running_record["deadline_at"] = _iso_at(now_clock + float(remaining))
            heartbeat = {
                "version": 1,
                "ticket_id": ticket["id"],
                "task_id": ticket["task_id"],
                "pid": running_record.get("pid"),
                "pid_create_time": running_record.get("pid_create_time"),
                "phase": str(payload.get("phase") or "running"),
                "observed_at": observed_at,
                "last_activity_at": running_record["last_activity_at"],
                "deadline_at": running_record["deadline_at"],
                "progress": progress,
                "elapsed_s": payload.get("elapsed_s"),
                "remaining_s": remaining,
                "timeout_s": payload.get("timeout_s"),
                "stall_timeout_s": payload.get("stall_timeout_s"),
            }
            try:
                heartbeat_path = run_dir / "logs" / ticket["id"] / "heartbeat.json"
                self._store._write(heartbeat_path, heartbeat)
                last_heartbeat_clock = now_clock
            except Exception:
                heartbeat_write_failures += 1

        def on_poll() -> bool:
            """Consume safe mid-run control and report cancellation (#36).

            Only ``pause`` commands are consumed while the CLI child runs, so
            ``pause(kill_running:true)`` can terminate the tree in time (even
            when the run is already paused). A pending valid
            ``adjudicate reject`` for a ``NEEDS_HUMAN`` task also cancels the
            active child promptly, but stays pending: its terminal processing,
            worktree cleanup and seal happen after the executor returns with
            the tree dead. Other commands (accept/retry/rerun-ticket) defer to
            the post-executor boundary. Returning true asks the executor to
            kill the running child tree and report ``interrupted``.
            """
            self._consume_control(run_dir, state, only_pause=True)
            if (
                self._cancel_requested
                or self._pending_reject_requested(run_dir, state)
                or state.get("status") in {"failed", "completed"}
            ):
                return True
            return False

        outcome: Mapping[str, Any] = {}
        contract_error: str | None = None
        spawn_pid: int | None = None
        drift_error: str | None = None
        git_error: Exception | None = None
        ticket_status: str = "FAILED"
        outcome_name: str = "FAIL_CONTRACT"
        evidence: list[Mapping[str, Any]] = []
        error: str | None = "internal error"
        executor_error: str | None = None
        interrupted = False
        usage_recorded = False

        def flush_usage(outcome_name: str | None = None, finished_at: str | None = None) -> None:
            """Write this execution's one usage record; the first call wins.

            Called after the verdict is derived on the normal path, and on the
            post-execution early-exit paths (a git/drift infrastructure error,
            or a control command that terminates the run) before the exception
            is raised.  Every execution that actually ran is recorded exactly
            once, always before any ``_persist``/seal that follows (#157).
            """
            nonlocal usage_recorded
            if usage_recorded:
                return
            usage_recorded = True
            self._record_usage(
                run_dir,
                ticket,
                outcome,
                started_at=started_at,
                finished_at=finished_at or _now(),
                executor_error=executor_error,
                contract_error=contract_error,
                harness=getattr(executor, "harness", None),
                outcome_name=outcome_name,
            )

        timeout_info: dict[str, Any] = {}
        try:
            self._dispatch_active = True
            self._cancel_requested = False
            try:
                run_any: Any = executor.run
                if self._accepts_on_heartbeat(run_any):
                    raw = run_any(
                        ticket,
                        run_dir,
                        on_start=on_start,
                        on_poll=on_poll if self._accepts_on_poll(run_any) else None,
                        on_heartbeat=on_heartbeat,
                    )
                elif self._accepts_on_poll(run_any):
                    raw = run_any(ticket, run_dir, on_start=on_start, on_poll=on_poll)
                elif self._accepts_on_start(run_any):
                    raw = run_any(ticket, run_dir, on_start=on_start)
                else:
                    raw = run_any(ticket, run_dir)
            finally:
                self._dispatch_active = False
                try:
                    (run_dir / "logs" / ticket["id"] / "heartbeat.json").unlink()
                except OSError:
                    pass
            if isinstance(raw, Mapping):
                outcome = raw
                interrupted = bool(outcome.get("interrupted"))
            if state.get("status") in {"failed", "completed"}:
                # Keep the returned outcome readable for the usage flush in the
                # ``_RunTerminated`` handler below (interrupted/timed_out/...).
                raise _RunTerminated
            if not isinstance(raw, Mapping):
                contract_error = f"executor returned {type(raw).__name__}, expected Mapping"
            if state.get("status") in {"failed", "completed"}:
                raise _RunTerminated
            spawn_pid = _pid_of(outcome)
            if not interrupted:
                if contract_error is None and result_validator is not None:
                    try:
                        contract_error = result_validator(outcome)
                    except Exception as exc:
                        contract_error = f"{type(exc).__name__}: {exc}"
                if contract_error is None:
                    # #41: only a contract-valid result may write a document
                    # payload; a failed or raising validator must not touch
                    # artifacts/.
                    contract_error = self._write_payload(run_dir, outcome)
                # §4.5 order: a contract failure wins over drift; drift wins over
                # the gate. Only a result that could still be DONE is diffed.
                if (
                    contract_error is None
                    and drift_check is not None
                    and not outcome.get("timed_out")
                    and outcome.get("returncode") == 0
                    and isinstance(outcome.get("result"), Mapping)
                ):
                    try:
                        drift_error = drift_check(ticket)
                    except Exception as exc:
                        # A git failure is infrastructure, not an agent contract
                        # failure: do not burn an attempt by mislabelling it.
                        git_error = exc
        except _RunTerminated:
            flush_usage()
            raise
        except Exception as exc:
            # A raising executor must still leave a persisted, reconcilable verdict.
            executor_error = f"{type(exc).__name__}: {exc}"
        if git_error is not None:
            # A drift-check infrastructure error is not an execution-layer
            # error (``error_code`` stays null), but the execution did happen:
            # record it before raising so the ledger matches the dispatch count.
            flush_usage()
            raise git_error
        # #34: consume control outside the executor error capture. The ticket is
        # still RUNNING in state here, before its outcome is derived, so a
        # ``rerun-ticket`` sees TASK_RUNNING and a pending pause takes effect
        # before the next dispatch boundary. A control exception must not be
        # misread as an executor FAIL_CONTRACT.
        #
        # #157: a pending ``adjudicate reject`` seals the run *inside*
        # ``_consume_control`` — the just-finished execution must be recorded
        # before that seal.  Likewise, if control consumption itself raises,
        # record it before propagating.  The normal (non-terminal) path still
        # records after ``derive`` below.
        try:
            will_terminate = state.get("status") in {"failed", "completed"} or (
                self._pending_reject_requested(run_dir, state)
            )
        except Exception:
            will_terminate = True
        if will_terminate:
            flush_usage()
        try:
            self._consume_control(run_dir, state)
        except BaseException:
            flush_usage()
            raise
        if state.get("status") in {"failed", "completed"}:
            flush_usage()
            raise _RunTerminated
        if outcome.get("timed_out") and executor_error is None:
            requested_kind = str(outcome.get("timeout_kind") or "execution")
            kind = requested_kind if requested_kind in {"execution", "stall"} else "execution"
            raw_limit = outcome.get("timeout_s")
            if not isinstance(raw_limit, (int, float)):
                raw_limit = (
                    self._config.run.stall_timeout_s if kind == "stall" else effective_timeout_s
                )
            limit = float(raw_limit)
            ticket_status, outcome_name, evidence = "FAILED", "FAIL_TIMEOUT", []
            error = f"dispatch {kind} timeout expired after {limit:g}s; process tree terminated"
            timeout_info = {
                "timeout_kind": kind,
                "timeout_s": limit,
                "execution_timeout_s": effective_timeout_s,
                "timeout_deadline_at": running_record.get("deadline_at"),
                "elapsed_s": outcome.get("elapsed_s"),
            }
        elif executor_error is not None:
            ticket_status, outcome_name, evidence = "FAILED", "FAIL_CONTRACT", []
            error = executor_error
        else:
            try:
                gate = self._gate_probe(probe, ticket)
                ticket_status, outcome_name, evidence, error = derive(
                    ticket, outcome, gate, run_dir
                )
                if contract_error is not None:
                    ticket_status, outcome_name, evidence = "FAILED", "FAIL_CONTRACT", []
                    error = contract_error
                elif drift_error is not None and outcome_name != "FAIL_CONTRACT":
                    ticket_status, outcome_name, evidence = "FAILED_DRIFT", "FAIL_DRIFT", []
                    error = drift_error
                elif ticket.get("kind") in {"doc", "discussion"} and outcome_name == "FAIL_GATE":
                    # #35b: a document / discussion C-validation failure is a
                    # failed ticket + FAIL_CONTRACT, not an attempt-level gate.
                    ticket_status, outcome_name = "FAILED", "FAIL_CONTRACT"
            except Exception as exc:
                ticket_status, outcome_name, evidence = "FAILED", "FAIL_CONTRACT", []
                error = f"{type(exc).__name__}: {exc}"
        finished_at = _now()
        flush_usage(outcome_name=outcome_name, finished_at=finished_at)
        if not spawn_seen:
            # A direct executor has no child process, so pid stays null; the
            # dispatch is still recorded so no ticket finishes unseen (G-50).
            self._persist(run_dir, state, [selected, dict(dispatched, pid=spawn_pid)])
        decision = failure.classify_dispatch(
            outcome=outcome,
            outcome_name=outcome_name,
            ticket_status=ticket_status,
            error=error,
            contract_error=contract_error,
            executor_error=executor_error,
            drift_error=drift_error,
            interrupted=interrupted,
        )
        if decision.classification == "config":
            message = decision.reason
            ticket["status"], ticket["evidence"], ticket["error"] = "NEEDS_HUMAN", evidence, message
            failure_fields = failure.verdict_fields(
                decision, outcome_name, True, ticket["attempt_no"], self._clock, self._config.run
            )
            ticket.update(failure_fields)
            task.update(failure_fields)
            task["status"], task["attempt"] = "NEEDS_HUMAN", previous_attempt
            state["running"] = []
            state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
            state["last_failure"] = {
                "task_id": ticket["task_id"],
                "ticket": ticket["id"],
                "attempt": ticket["attempt_no"],
                "outcome": outcome_name,
                **failure_fields,
            }
            finished = finished_event(ticket, "NEEDS_HUMAN", outcome, message)
            finished.update(failure_fields)
            config_event: dict[str, Any] = {
                "event": "config_error",
                "phase": "dispatch",
                "code": "model_config",
                "message": message,
                "task_id": ticket["task_id"],
                "ticket": ticket["id"],
                "attempt": ticket["attempt_no"],
                **failure_fields,
            }
            config_events: list[dict[str, Any]] = [finished, config_event]
            if emit_run_status:
                run_event = self._run_status_event(state)
                if run_event is not None:
                    config_events.append(run_event)
            self._persist(run_dir, state, config_events)
            raise attempts.DispatchConfigError(message, recorded=True)
        ticket_ids = [ticket["id"]]
        review_event: dict[str, Any] | None = None
        review_outcome: Mapping[str, Any] | None = None
        review_failed = False
        reviewed_ticket: dict[str, Any] | None = None
        review_status = ticket_status
        review_executor_error: str | None = None
        merge_events: list[dict[str, Any]] = []
        acceptance_event: dict[str, Any] | None = None
        acceptance_outcome: dict[str, Any] | None = None
        if review is not None and outcome_name == "PASS" and ticket_status == "DONE":
            workflow = review.get("workflow")
            repo = review.get("repo")
            if isinstance(workflow, Mapping) and repo is not None:
                reviewed = self._run_review(
                    run_dir,
                    state,
                    task,
                    ticket,
                    workflow,
                    repo,
                    ticket["attempt_no"],
                    evidence,
                )
                if reviewed is not None:
                    ticket_ids.append(str(reviewed["ticket_id"]))
                    outcome_name = str(reviewed["outcome"])
                    error = reviewed["error"]
                    review_event = reviewed["event"]
                    review_outcome = reviewed["result"]
                    review_failed = outcome_name != "PASS"
                    reviewed_ticket = reviewed["ticket"]
                    review_status = str(reviewed["status"])
                    review_executor_error = reviewed.get("executor_error")
            if (
                outcome_name == "PASS"
                and self._probe is None
                and state.get("acceptance")
                and ticket.get("kind") in {"coding", "test-code"}
            ):
                acceptance_outcome = run_acceptance(
                    run_dir,
                    state,
                    task,
                    ticket,
                    timeout_s=float(self._config.timeouts.probe_s),
                )
                ticket["acceptance"] = {
                    "passed": acceptance_outcome["passed"],
                    "evidence": acceptance_outcome["evidence"],
                    "items": acceptance_outcome["items"],
                }
                acceptance_event = {
                    "event": "acceptance_verdict",
                    "task_id": str(task["id"]),
                    "ticket": str(ticket["id"]),
                    "attempt": int(ticket["attempt_no"]),
                    "passed": acceptance_outcome["passed"],
                    "evidence": acceptance_outcome["evidence"],
                    "items": acceptance_outcome["items"],
                }
                if not acceptance_outcome["passed"]:
                    outcome_name = "FAIL_GATE"
                    error = str(acceptance_outcome["reason"])
                    ticket_status = "FAILED"
                    evidence.append(
                        {
                            "type": "acceptance",
                            "ref": str(
                                acceptance_outcome["evidence"] or "acceptance/contract.json"
                            ),
                            "summary": error,
                        }
                    )
                    if acceptance_event["evidence"] is None:
                        acceptance_event["evidence"] = "acceptance/contract.json"
            if (
                outcome_name == "PASS"
                and ticket_status == "DONE"
                and repo is not None
                and ticket.get("kind") in {"coding", "test-code"}
            ):
                merged = self._merge_back(run_dir, task, ticket, repo)
                outcome_name = str(merged["outcome"])
                error = merged["error"]
                merge_events = list(merged["events"])
        # Review/merge may turn a complete implementation into a gate failure
        # or merge conflict.  The final verdict is classified after those steps.
        if review_failed and review_outcome is not None:
            # The reviewer is the final dispatched ticket of this round.  Judge
            # the round from its structured outcome and let the outer retry
            # decision below annotate both tickets with the same verdict.
            # Diagnostics on reviewer stderr are not a task configuration
            # signal; structured provider errors and timeouts still classify.
            decision = failure.classify_dispatch(
                outcome={key: value for key, value in review_outcome.items() if key != "stderr"},
                outcome_name=outcome_name,
                ticket_status=review_status,
                error=error,
                executor_error=review_executor_error,
            )
        else:
            decision = failure.classify_dispatch(
                outcome=outcome,
                outcome_name=outcome_name,
                ticket_status=ticket_status,
                error=error,
                contract_error=contract_error,
                executor_error=executor_error,
                drift_error=drift_error,
                interrupted=interrupted,
            )
        if decision.classification == "config":
            # A reviewer configuration error is a human stop: the implementation
            # already passed, the reviewer consumed no attempt, and both tickets
            # share the round's configuration attribution.
            assert reviewed_ticket is not None
            message = decision.reason
            failure_fields = failure.verdict_fields(
                decision, outcome_name, True, ticket["attempt_no"], self._clock, self._config.run
            )
            ticket["status"], ticket["evidence"] = "DONE", evidence
            ticket.pop("error", None)
            ticket.pop("diagnostic", None)
            ticket.update(failure_fields)
            reviewed_ticket["status"] = "NEEDS_HUMAN"
            reviewed_ticket["evidence"] = []
            reviewed_ticket["error"] = message
            reviewed_ticket.pop("diagnostic", None)
            reviewed_ticket.update(failure_fields)
            task.update(failure_fields)
            task["status"], task["attempt"] = "NEEDS_HUMAN", previous_attempt
            state["running"] = []
            state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
            state["last_failure"] = {
                "task_id": ticket["task_id"],
                "ticket": reviewed_ticket["id"],
                "attempt": reviewed_ticket["attempt_no"],
                "outcome": outcome_name,
                **failure_fields,
            }
            finished = finished_event(ticket, "DONE", outcome, None)
            finished.update(failure_fields)
            review_config_finished = finished_event(
                reviewed_ticket, "NEEDS_HUMAN", review_outcome or {}, message
            )
            review_config_finished.update(failure_fields)
            review_config_event: dict[str, Any] = {
                "event": "config_error",
                "phase": "review",
                "code": "model_config",
                "message": message,
                "task_id": ticket["task_id"],
                "ticket": reviewed_ticket["id"],
                "attempt": reviewed_ticket["attempt_no"],
                **failure_fields,
            }
            review_config_events: list[dict[str, Any]] = [
                finished,
                review_config_finished,
                review_config_event,
            ]
            if emit_run_status:
                run_event = self._run_status_event(state)
                if run_event is not None:
                    review_config_events.append(run_event)
            self._persist(run_dir, state, review_config_events)
            raise attempts.DispatchConfigError(message, recorded=True)
        safe_error = failure.redact(error)
        ticket["status"], ticket["evidence"] = ticket_status, evidence
        if safe_error is not None and ticket_status != "DONE":
            ticket["error"] = safe_error
        else:
            ticket.pop("error", None)
        budget_round = int(round_no if round_no is not None else ticket["attempt_no"])
        failure_fields = failure.verdict_fields(
            decision, outcome_name, terminal, budget_round, self._clock, self._config.run
        )
        will_retry = bool(failure_fields["will_retry"])
        ticket.pop("diagnostic", None)
        ticket.update(failure_fields)
        if timeout_info:
            ticket.update(timeout_info)
        if reviewed_ticket is not None:
            reviewed_ticket.update(failure_fields)
        task.update(failure_fields)
        if timeout_info:
            task.update(timeout_info)
        if decision.classification == "normal":
            state.pop("last_failure", None)
        else:
            state["last_failure"] = {
                "task_id": ticket["task_id"],
                "ticket": ticket["id"],
                "attempt": ticket["attempt_no"],
                "round": budget_round,
                "outcome": outcome_name,
                "reason": decision.reason,
                **failure_fields,
                **timeout_info,
            }
        attempt_record = {
            "attempt_no": ticket["attempt_no"],
            "entry_node": ticket["node_id"],
            "ticket_ids": ticket_ids,
            "outcome": outcome_name,
            "started_at": started_at,
            "finished_at": finished_at,
            **failure_fields,
            **timeout_info,
        }
        if ticket.get("prior_evidence"):
            attempt_record["prior_evidence"] = list(ticket["prior_evidence"])
        if reviewed_ticket is not None:
            review_record: dict[str, Any] = {
                "ticket_id": reviewed_ticket.get("id"),
                "status": reviewed_ticket.get("status"),
            }
            for key in ("verdict", "rubric", "error"):
                if key in reviewed_ticket:
                    review_record[key] = reviewed_ticket[key]
            # The next attempt receives prior_evidence.  Preserve the actual
            # rubric (not just "NOT_CONFIRMED") so the fixer can act on every
            # finding instead of resubmitting the same implementation.
            attempt_record["review"] = review_record
        if acceptance_outcome is not None:
            attempt_record["acceptance"] = {
                "passed": acceptance_outcome["passed"],
                "evidence": acceptance_outcome["evidence"],
                "items": acceptance_outcome["items"],
            }
        if record_attempt:
            task["attempts"].append(attempt_record)
        if outcome_name == "PASS":
            task["status"] = "RUNNING" if keep_task_active else "DONE"
        elif outcome_name == "MERGE_CONFLICT":
            task["status"] = "NEEDS_HUMAN"
        elif will_retry:
            task["status"] = "READY"
        else:
            task["status"] = "NEEDS_HUMAN"
        if (
            ticket_status != "DONE"
            and task["status"] == "NEEDS_HUMAN"
            and (ticket.get("kind") in {"doc", "discussion"} or ticket.get("worktree"))
        ):
            # #35b / D-056: the final ticket awaiting adjudication (document or
            # preserved coding worktree) must be NEEDS_HUMAN in durable state
            # BEFORE ticket_finished is written, so the event stream does not
            # contradict state.tickets (T04). Earlier retryable failures remain
            # FAILED; ticket_status still carries the executor/gate verdict.
            ticket["status"] = "NEEDS_HUMAN"
        final_ticket_status = str(ticket["status"])
        state["running"] = []
        state["queue"] = [item["id"] for item in state["tickets"] if item["status"] == "QUEUED"]
        derived: dict[str, Any] = {
            "event": "outcome_derived",
            "task_id": ticket["task_id"],
            "attempt": ticket["attempt_no"],
            "outcome": outcome_name,
            "ticket": ticket["id"],
            **failure_fields,
        }
        if safe_error is not None:
            derived["reason"] = safe_error
        finished = finished_event(ticket, final_ticket_status, outcome, safe_error)
        finished.update(failure_fields)
        events: list[dict[str, Any]] = [finished]
        if review_event is not None:
            review_event = dict(review_event)
            if review_event.get("error") is not None:
                review_event["error"] = failure.redact(review_event["error"])
            review_event.update(failure_fields)
            events.append(review_event)
        if acceptance_event is not None:
            acceptance_event = dict(acceptance_event)
            acceptance_event.update(failure_fields)
            events.append(acceptance_event)
        events.extend(merge_events)
        events.append(derived)
        if emit_run_status:
            run_event = self._run_status_event(state)
            if run_event is not None:
                events.append(run_event)
        self._persist(run_dir, state, events)
        response: dict[str, Any] = {
            "ticket_id": ticket["id"],
            "status": ticket_status,
            "outcome": outcome_name,
            "evidence": evidence,
            "error": safe_error,
            "pid": spawn_pid,
            "record": attempt_record,
            "result": outcome.get("result"),
        }
        response.update(failure_fields)
        response.update(timeout_info)
        return response

    def _gate_probe(
        self,
        probe: Callable[[Mapping[str, Any], Path], int],
        ticket: Mapping[str, Any],
    ) -> Callable[[Mapping[str, Any], Path], int]:
        """Bind a coding ticket's gate to its worktree (spec-orchestrator §4.5 step 5).

        Doc / discussion tickets have no worktree and keep the injected probe.
        A coding / test-code ticket without a declared worktree fails closed
        instead of falling back to the run directory, where ``state.json`` would
        make a probe pass without checking any artifact (counterexample two).
        """
        if ticket.get("kind") not in {"coding", "test-code"}:
            return probe
        worktree = ticket.get("worktree")
        if not isinstance(worktree, str) or not worktree:
            return _missing_worktree_gate
        return ProbeRunner(timeout_s=float(self._config.timeouts.probe_s), cwd=Path(worktree))

    @staticmethod
    def _accepts_on_start(run: Callable[..., Any]) -> bool:
        """Detect whether an executor can report the child pid at spawn time."""
        try:
            parameters = inspect.signature(run).parameters
        except (TypeError, ValueError):
            return False
        return "on_start" in parameters or any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
        )

    @staticmethod
    def _accepts_on_poll(run: Callable[..., Any]) -> bool:
        """Detect whether an executor can poll/cancel a running child (#36)."""
        try:
            parameters = inspect.signature(run).parameters
        except (TypeError, ValueError):
            return False
        return "on_poll" in parameters or any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
        )

    @staticmethod
    def _accepts_on_heartbeat(run: Callable[..., Any]) -> bool:
        try:
            parameters = inspect.signature(run).parameters
        except (TypeError, ValueError):
            return False
        return "on_heartbeat" in parameters

    @staticmethod
    def _run_status_event(state: dict[str, Any]) -> dict[str, Any] | None:
        """Derive run status from queue + needs_human tasks (D-053 / D-057)."""
        if state.get("status") == "paused":
            # #34: a pause consumed while the ticket was still RUNNING must not
            # be undone by the outcome-derived status of that same dispatch.
            return None
        needs_human_count = sum(1 for task in state["tasks"] if task["status"] == "NEEDS_HUMAN")
        target = attempts.run_status_for(state["tasks"], state["queue"])
        previous = state["status"]
        if target == previous:
            return None
        state["status"] = target
        return {
            "event": "run_status_changed",
            "from": previous,
            "to": target,
            "reason": "dispatchable queue and needs_human count determine run status",
            "needs_human_count": needs_human_count,
        }

    def _seed(self, run_dir: Path, tickets: Sequence[Mapping[str, Any]]) -> None:
        state = self._read_state(run_dir)
        state["tickets"] = []
        tasks: dict[str, dict[str, Any]] = {}
        for raw in tickets:
            ticket = dict(
                raw,
                attempt_no=raw.get("attempt_no", 1),
                node_id=raw.get("node_id", "N_code"),
                kind=raw.get("kind", "coding"),
                role=raw.get("role", "coder"),
                executor=raw.get("executor", "cli"),
                status="QUEUED",
                evidence={},
            )
            ticket["input_hash"] = hashlib.sha256(
                json.dumps(ticket, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()
            state["tickets"].append(ticket)
            tasks.setdefault(
                ticket["task_id"],
                {
                    "id": ticket["task_id"],
                    "phase": "coding",
                    "kind": ticket["kind"],
                    "playbook": "coding.v1",
                    "deps": [],
                    "allowed_files": [],
                    "anchors": [],
                    "retry_limit": 1,
                    "attempt": 0,
                    "attempts": [],
                    "status": "READY",
                },
            )
        state["tasks"] = list(tasks.values())
        state["queue"] = [ticket["id"] for ticket in state["tickets"]]
        run_config = state.get("config", {}).get("run", {})
        events: list[dict[str, Any]] = [
            {
                "event": "run_started",
                "project_path": state["project_path"],
                "max_concurrency": run_config.get("max_concurrency"),
            }
        ]
        events.extend(
            {
                "event": "task_created",
                "task_id": task["id"],
                "phase": task["phase"],
                "kind": task["kind"],
                "deps": task["deps"],
                "playbook": task["playbook"],
            }
            for task in tasks.values()
        )
        self._persist(run_dir, state, events)

    @staticmethod
    def _write_payload(run_dir: Path, outcome: Mapping[str, Any]) -> str | None:
        """Write the executor's document payload (spec-doc-contracts §3.0).

        15e adds the model reply shape ``{artifact, content}``; the pre-15e
        direct executor shape ``{artifact, document}`` is kept so existing
        PlanningExecutor callers and their tests keep working.
        """
        result = outcome.get("result")
        payload = result.get("payload") if isinstance(result, Mapping) else None
        if not isinstance(payload, Mapping):
            return None
        artifact = payload.get("artifact")
        content = payload.get("content")
        document = payload.get("document")
        if artifact is None and content is None and document is None:
            return None
        if (
            not isinstance(artifact, str)
            or Path(artifact).name != artifact
            or not artifact.endswith(".md")
        ):
            return "executor payload has an invalid artifact name"
        if content is not None:
            if not isinstance(content, str):
                return "executor payload content must be a string"
            _write_artifact(run_dir / "artifacts" / artifact, _fill_created_at(content))
            return None
        if not isinstance(document, str):
            return "executor payload document must be a string"
        _write_artifact(run_dir / "artifacts" / artifact, document)
        return None

    @staticmethod
    def _read_state(run_dir: Path) -> dict[str, Any]:
        return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))

    def _persist(self, run_dir: Path, state: dict[str, Any], events: list[dict[str, Any]]) -> None:
        events_path = run_dir / "events.jsonl"
        for attempt in range(3):
            previous_seq = state["seq"]
            seq = previous_seq + 1
            state["seq"] = seq
            ts = _now()
            run_id = state["run_id"]
            original_size = events_path.stat().st_size if events_path.exists() else 0
            try:
                # D-070: events and fsync first, then atomically replace state.
                with events_path.open("a", encoding="utf-8", newline="\n") as handle:
                    for event in events:
                        line: dict[str, Any] = {
                            "seq": seq,
                            "ts": ts,
                            "run_id": run_id,
                            "event": event["event"],
                        }
                        for key, value in event.items():
                            if key == "event":
                                continue
                            line["ticket" if key == "ticket_id" else key] = value
                        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                # Reuse #6's flush + fsync + rename + Windows PermissionError backoff.
                self._store._write(run_dir / "state.json", state)
                return
            except Exception:
                state["seq"] = previous_seq
                try:
                    if events_path.exists():
                        with events_path.open("r+b") as rollback:
                            rollback.truncate(original_size)
                            rollback.flush()
                            os.fsync(rollback.fileno())
                except OSError:
                    pass
                if attempt == 2:
                    raise
                self._sleep(0.01 * (attempt + 1))
