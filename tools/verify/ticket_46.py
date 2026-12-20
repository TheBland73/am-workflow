#!/usr/bin/env python3
"""#46 acceptance: human ``evaluation-decision`` command and four decision effects.

Entirely offline, deterministic, using only public package-root entries
(``se.config``, ``se.evaluation``, ``se.orchestrator.Orchestrator``,
``se.runtime.PlanningExecutor``) and the on-disk ``control/*.json`` channel.
No ``_internal`` module is imported. Every resident scenario runs the public
``Orchestrator.run_to_completion(..., wait_for_control=True)`` in a child
process with an injected deterministic planner; the parent drives commands and
inspects the run directory.

Scenarios:
A. accept_flow: invalid parse matrix (INVALID_COMMAND), semantic rejections
   (EVALUATION_NOT_FOUND, EVALUATION_NOT_EXECUTION_FAILED,
   REQUEST_CHANGES_REQUIRED, ACCEPT_CONDITIONS_REQUIRED), E15 idle wait,
   rejected-not-idempotent-key reuse, valid ``accept`` with open blockers ->
   HumanDecision hd-0001 + AcceptanceRecord human_waiver + downstream
   P-REQUIREMENT prompt receiving AcceptanceRecord/accepted snapshot + seal.
B. pause_accept_flow: paused run consumes ordered commands, accepts without
   resuming/dispatching, duplicate filename in done skipped, second command
   rejected EVALUATION_NOT_WAITING_HUMAN, resume completes; E17.
C. request_revision_flow: blocked author window shows task READY + cleared
   markers + no acceptance; required_changes/human_decision_id reach author;
   r2 snapshot, next eval round effective max_revisions=3, revisions_used=1,
   auto acceptance on r2/eval-0002, old r1 records retained.
D. terminate_flow (paused): terminate overrides paused; HumanDecision extra 0;
   P-EVALUATION FAILED/terminated, downstream BLOCKED, run failed phase
   human_terminate, sealed, history retained.
E. exec_terminate_flow: terminate on execution_failed (no decision.json,
   automation_decision_id null) has the same terminal effects.
F. retry_flow: technical exhaustion -> execution_failed waiting; accept and
   request_revision rejected EVALUATION_INCOMPLETE; retry_evaluation resets
   task attempt to 0 while retaining attempts/tickets, reuses saved reviews,
   only retries the failed seat, produces pass on r1 with no author call, and
   rejects a concurrently submitted command TASK_RUNNING while a ticket runs.
G. human_accept_flow: accept with no open blocking findings ->
   acceptance_kind ``human``, waived_blocking_findings [], conditions [].
H. two_rounds_flow: request_revision -> r2 still needs_human -> second
   HumanDecision is globally numbered hd-0002 under eval-0002 and the second
   accept produces acceptance-0001 for r2/eval-0002 with its own waiver.
I. Fixture cases via public ``Orchestrator.start`` + ``run_once``: state.evaluation
   missing/current mismatch, missing evaluation dir, waiting_human null /
   wrong eval id, P-EVALUATION task RUNNING, evaluation ticket RUNNING, and
   duplicate accept after acceptance each reject with the exact code and leave
   state/records unchanged.

On the baseline without evaluation-decision support the script fails as
``AssertionError("#46 ...")`` with exit code 1. On success prints
``OK #46 ...`` and exits 0.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    from se.config import load_config  # noqa: E402
    from se.evaluation import (  # noqa: E402
        SCHEMA_VERSIONS,
        canonical_hash,
        content_hash,
        default_evaluation_plan,
        render_evaluation_report,
        resolve_accepted_proposal,
        validate_record,
        validate_review_against_request,
    )
    from se.orchestrator import Orchestrator  # noqa: E402
    from se.runtime import PlanningExecutor  # noqa: E402
except (ImportError, ModuleNotFoundError) as exc:  # pragma: no cover
    raise AssertionError(f"#46 public package import failed: {exc}") from None

SEATS = ("requirement", "feasibility", "delivery")
REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)
PENDING_HUMAN_ITEMS = (
    "**要决定什么。**",
    "**为什么需要人决定。**",
    "**可选处理。**",
    "**自动评价已经确定的结论。**",
    "**如果接受风险，要留下什么条件。**",
)
OUTCOME_WORD = {"pass": "通过", "revise": "退回修改", "needs_human": "等待人工决定"}
HUMAN_HEADINGS = [
    "# 人工决定报告",
    "## 决定",
    "## 理由",
    "## 豁免的问题与接受的风险",
    "## 下游约束",
    "## 对应自动评价",
]
HASH_RE = re.compile(r"sha256:[0-9a-f]{64}")
EVAL_DECISION_TYPES = {"accept", "request_revision", "terminate", "retry_evaluation"}
REQUIRED_DECISION_FIELDS = {
    "type",
    "evaluation_id",
    "decision",
    "reason",
    "required_changes",
}

PASS_CONFIG = """[run]
max_concurrency = 1
attempt_limit = 3
tick_interval_ms = 20

[evaluation]
max_revisions = 2
"""

#: Child-process driver: public APIs only, deterministic planner, mode-driven.
DRIVER_SOURCE = r"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ["SE46_SRC"])
from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

MODE = sys.argv[1]
WORK = Path(sys.argv[2])
RUNS = Path(sys.argv[3])
LOG_PATH = Path(sys.argv[4])
SIGNALS = Path(sys.argv[5])
SIGNALS.mkdir(parents=True, exist_ok=True)


def finding(eid, seat, rev, severity, kind, category, marker):
    return {
        "id": f"{eid}/{seat}/F01",
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": rev,
            "anchor": "## Proposed Solution",
            "quote": marker,
        },
        "claim": f"{marker}-claim：方案需要处理",
        "evidence": [
            {"source": "proposal", "ref": f"{rev}#Proposed Solution", "quote": marker}
        ],
        "rationale": "离线确定性评审理由。",
        "missing_material": "",
        "required_change": f"按 {marker} 修改方案并补充验证",
        "affected_goal_or_rule": "DC-01 / CON-01",
        "status": "open",
    }


class Planner(PlanningExecutor):
    def __init__(self):
        self.log_path = LOG_PATH

    def log(self, record):
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def wait_signal(self, ready, release, timeout=40.0):
        (SIGNALS / ready).write_text("1", encoding="utf-8")
        deadline = time.monotonic() + timeout
        while not (SIGNALS / release).exists():
            if time.monotonic() > deadline:
                raise RuntimeError(f"signal timeout waiting for {release}")
            time.sleep(0.01)

    def review_payload(self, ticket):
        req = ticket["request"]
        seat = str(ticket["evaluation_seat"])
        eid = str(req["evaluation_id"])
        rnd = int(req["round_no"])
        prop = req["proposal"]
        rev = str(prop["revision_id"])
        digest = str(prop["content_hash"])
        prior = list(req.get("prior_blocking_findings") or [])
        prior_reviews = []
        for old in prior:
            if (
                old.get("seat") == seat
                and old.get("severity") == "blocking"
                and old.get("status") == "open"
            ):
                prior_reviews.append(
                    {
                        "finding_id": old["id"],
                        "resolution": "resolved",
                        "reason": "新修订已解决旧问题并给出可核对说明。",
                        "evidence": [
                            {
                                "source": "proposal",
                                "ref": f"{rev}#Proposed Solution",
                                "quote": rev,
                            }
                        ],
                    }
                )
        findings = []
        invalid_hash = False
        if MODE in {"owner", "owner_gate_author", "owner_twice"}:
            if rnd == 1:
                if seat == "requirement":
                    findings.append(
                        finding(eid, seat, rev, "advisory", "fixable", "clarity_advice", "REQ-ADVICE")
                    )
                elif seat == "feasibility":
                    findings.append(
                        finding(
                            eid,
                            seat,
                            rev,
                            "blocking",
                            "owner_decision",
                            "scope_tradeoff",
                            "FEAS-OWNER",
                        )
                    )
                elif seat == "delivery":
                    findings.append(
                        finding(
                            eid,
                            seat,
                            rev,
                            "blocking",
                            "owner_decision",
                            "risk_acceptance",
                            "DELIV-OWNER",
                        )
                    )
            elif MODE == "owner_twice" and rnd == 2 and seat == "delivery":
                findings.append(
                    finding(
                        eid,
                        seat,
                        rev,
                        "blocking",
                        "owner_decision",
                        "risk_acceptance",
                        "DELIV-ROUND2",
                    )
                )
        elif MODE in {"exec_fail", "exec_fail_term"}:
            if seat == "delivery":
                if MODE == "exec_fail_term" or not (SIGNALS / "fix_delivery").exists():
                    invalid_hash = True
                if (
                    MODE == "exec_fail"
                    and (SIGNALS / "arm_block").exists()
                    and not (SIGNALS / "block_done").exists()
                ):
                    self.wait_signal("delivery_blocked", "release_delivery")
                    (SIGNALS / "block_done").write_text("1", encoding="utf-8")
        target_hash = "sha256:" + "0" * 64 if invalid_hash else digest
        return {
            "schema_version": "se.evaluation.review.v1",
            "review_id": f"{eid}/{seat}/R{rnd}",
            "evaluation_id": eid,
            "cycle_id": str(req["cycle_id"]),
            "round_no": rnd,
            "seat": seat,
            "target": {"proposal_revision_id": rev, "content_hash": target_hash},
            "plan_ref": {
                "plan_id": str(req["plan_ref"]["plan_id"]),
                "content_hash": str(req["plan_ref"]["content_hash"]),
            },
            "status": "complete",
            "findings": findings,
            "prior_finding_reviews": prior_reviews,
            "notes": [],
        }

    def run(self, ticket, run_dir, *, on_start=None):
        record = {
            "ticket_id": ticket.get("id"),
            "task_id": ticket.get("task_id"),
            "kind": ticket.get("kind"),
            "role": ticket.get("role"),
            "response_kind": ticket.get("response_kind"),
            "seat": ticket.get("evaluation_seat"),
            "attempt_no": ticket.get("attempt_no"),
            "round_no": ticket.get("round_no"),
            "proposal_revision_id": ticket.get("proposal_revision_id"),
            "human_decision_id": ticket.get("human_decision_id"),
        }
        if ticket.get("task_id") == "P-REQUIREMENT":
            record["prompt"] = ticket.get("prompt")
        if ticket.get("response_kind") == "evaluation_review":
            payload = self.review_payload(ticket)
            record["payload"] = payload
            self.log(record)
            result = {
                "files_modified": [],
                "evidence": [],
                "payload": payload,
                "self_report": f"46 deterministic review {ticket.get('evaluation_seat')}",
            }
            return {"returncode": 0, "pid": None, "result": result}
        if ticket.get("response_kind") == "evaluation_revision":
            record["prompt"] = ticket.get("prompt")
            record["human_decision"] = ticket.get("human_decision")
            record["revision_request"] = ticket.get("revision_request")
            record["prior_proposal"] = ticket.get("prior_proposal")
            if MODE == "owner_gate_author" and not (SIGNALS / "author_seen").exists():
                self.log(record)
                self.wait_signal("author_blocked", "release_author")
                (SIGNALS / "author_seen").write_text("1", encoding="utf-8")
                return super().run(ticket, run_dir, on_start=on_start)
        self.log(record)
        return super().run(ticket, run_dir, on_start=on_start)


def main():
    config = load_config(WORK / "se.toml")
    planner = Planner()
    orchestrator = Orchestrator(
        RUNS,
        config=config,
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion(
        f"46 offline evaluation decision ({MODE})", wait_for_control=True
    )
    print(str(run_dir.resolve()))


if __name__ == "__main__":
    main()
"""

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _assert(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(f"#46 {message}")


def _iso_ok(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _read_text(path: Path, label: str) -> str:
    _assert(path.is_file(), f"missing {label}: {path}")
    return path.read_text(encoding="utf-8")


def _read_bytes(path: Path, label: str) -> bytes:
    _assert(path.is_file(), f"missing {label}: {path}")
    return path.read_bytes()


def _read_json(path: Path, label: str) -> Any:
    return json.loads(_read_text(path, label))


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _write_json_atomic(path: Path, payload: Any) -> None:
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _cmd(
    evaluation_id: Any,
    decision: Any,
    reason: Any,
    required_changes: Any,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "evaluation-decision",
        "evaluation_id": evaluation_id,
        "decision": decision,
        "reason": reason,
        "required_changes": required_changes,
    }
    payload.update(extra)
    return payload


def _place_control(run_dir: Path, name: str, payload: str | Mapping[str, Any]) -> str:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    _write_text_atomic(run_dir / "control" / name, text)
    return text


def _name(number: int, label: str = "") -> str:
    tail = f"{number:012d}"
    return f"00000000-0000-4000-8646-{tail}.json"


def _state(run_dir: Path) -> dict[str, Any]:
    return _read_json(run_dir / "state.json", "state.json")


def _manifest(run_dir: Path) -> dict[str, Any]:
    return _read_json(run_dir / "manifest.json", "manifest.json")


def _events(run_dir: Path, *, require: bool = True) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if require:
        _assert(path.is_file(), f"missing events.jsonl: {path}")
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    previous = 0
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"#46 events line {index + 1} invalid JSON: {line!r}") from exc
        _assert(isinstance(event, dict), f"events line {index + 1} not object: {event!r}")
        _assert(event.get("run_id") == run_dir.name, f"event run_id mismatch: {event!r}")
        _assert(
            isinstance(event.get("seq"), int) and event["seq"] >= previous,
            f"event seq regressed: {event!r}",
        )
        previous = event["seq"]
        _assert(_iso_ok(event.get("ts")), f"event ts missing/invalid: {event!r}")
        _assert(
            isinstance(event.get("event"), str) and event["event"], f"event name missing: {event!r}"
        )
        events.append(event)
    return events


def _by_name(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        grouped.setdefault(str(event["event"]), []).append(event)
    return grouped


def _event_position(events: list[dict[str, Any]], event: Mapping[str, Any]) -> int:
    for index, candidate in enumerate(events):
        if candidate is event:
            return index
    raise AssertionError(f"#46 event not found in events list: {event!r}")


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    task = next(
        (
            item
            for item in state.get("tasks") or []
            if isinstance(item, dict) and item.get("id") == task_id
        ),
        None,
    )
    _assert(task is not None, f"state.tasks missing {task_id}: {state.get('tasks')!r}")
    return task


def _tickets_for(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    return [
        item
        for item in state.get("tickets") or []
        if isinstance(item, dict) and item.get("task_id") == task_id
    ]


def _snapshot(run_dir: Path) -> dict[str, bytes]:
    captured: dict[str, bytes] = {}
    for name in ("state.json", "events.jsonl", "manifest.json"):
        path = run_dir / name
        if path.is_file():
            captured[name] = path.read_bytes()
    for root_name in ("targets", "evaluations", "acceptances"):
        root = run_dir / root_name
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file():
                captured[path.relative_to(run_dir).as_posix()] = path.read_bytes()
    return captured


def _assert_snapshot_equal(before: Mapping[str, bytes], run_dir: Path, label: str) -> None:
    after = _snapshot(run_dir)
    if before == after:
        return
    missing = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    changed = sorted(key for key in set(before) & set(after) if before[key] != after[key])
    raise AssertionError(
        f"#46 {label} changed run records: missing={missing} added={added} changed={changed}"
    )


def _wait(
    predicate: Callable[[], Any],
    timeout: float,
    message: str,
    *,
    resident: "Resident | None" = None,
    detail: Callable[[], str] | None = None,
    interval: float = 0.02,
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = predicate()
        except AssertionError:
            raise
        except Exception:
            value = None
        if value:
            return value
        if resident is not None and resident.exited():
            raise AssertionError(
                f"#46 {message}: resident exited rc={resident.returncode}\n{resident.tail()}"
            )
        if time.monotonic() >= deadline:
            extra = detail() if detail is not None else ""
            tail = resident.tail() if resident is not None else ""
            raise AssertionError(f"#46 {message}\n{extra}\n{tail}".rstrip())
        time.sleep(interval)


def _scenario_detail(run_dir: Path | None, resident: "Resident | None") -> str:
    parts: list[str] = []
    if run_dir is not None:
        state_path = run_dir / "state.json"
        if state_path.is_file():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
                tasks = [
                    (item.get("id"), item.get("status"), item.get("attempt"))
                    for item in state.get("tasks") or []
                    if isinstance(item, dict)
                ]
                tickets = [
                    (item.get("id"), item.get("status"), item.get("task_id"))
                    for item in state.get("tickets") or []
                    if isinstance(item, dict)
                ]
                parts.append(
                    f"state.status={state.get('status')!r} tasks={tasks!r} tickets={tickets[-12:]!r}"
                )
                parts.append(f"state.evaluation={state.get('evaluation')!r}")
            except ValueError:
                parts.append("state.json unreadable")
        control = run_dir / "control"
        if control.is_dir():
            parts.append(f"control={sorted(p.name for p in control.glob('*.json'))!r}")
            for sub in ("done", "rejected"):
                folder = control / sub
                if folder.is_dir():
                    parts.append(f"{sub}={sorted(p.name for p in folder.glob('*'))!r}")
    if resident is not None:
        parts.append(resident.tail(limit=2000))
    return "\n".join(parts)


class Resident:
    """One resident public-Orchestrator driver process with robust cleanup."""

    def __init__(self, work: Path, driver: Path, mode: str) -> None:
        self.work = work
        self.driver = driver
        self.mode = mode
        self.runs = work / "runs"
        self.signals = work / "signals"
        self.log = work / "planner.ndjson"
        self.out_path = work / ".driver.stdout.log"
        self.err_path = work / ".driver.stderr.log"
        self.proc: subprocess.Popen[bytes] | None = None
        self._out_handle: Any = None
        self._err_handle: Any = None

    def start(self) -> "Resident":
        self.signals.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        for key in ("SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY"):
            env.pop(key, None)
        old = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + old if old else "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["SE46_SRC"] = str(SRC)
        self._out_handle = self.out_path.open("wb")
        self._err_handle = self.err_path.open("wb")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(self.driver),
                self.mode,
                str(self.work),
                str(self.runs),
                str(self.log),
                str(self.signals),
            ],
            cwd=self.work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self._out_handle,
            stderr=self._err_handle,
        )
        return self

    @property
    def returncode(self) -> int | None:
        return None if self.proc is None else self.proc.poll()

    def exited(self) -> bool:
        return self.proc is not None and self.proc.poll() is not None

    def tail(self, limit: int = 1400) -> str:
        def safe(path: Path) -> str:
            try:
                return path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""

        out = safe(self.out_path).strip()[-limit:]
        err = safe(self.err_path).strip()[-limit:]
        return f"[driver {self.mode}] rc={self.returncode}\nSTDOUT:\n{out}\nSTDERR:\n{err}"

    def wait_exit(self, timeout: float = 60.0, *, expected_rc: int = 0) -> int:
        _assert(self.proc is not None, f"resident {self.mode} never started")
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.stop()
            raise AssertionError(
                f"#46 resident {self.mode} did not exit in {timeout}s\n{self.tail()}"
            )
        _assert(
            rc == expected_rc,
            f"resident {self.mode} rc={rc}, expected {expected_rc}\n{self.tail()}",
        )
        return rc

    def stop(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        for handle in (self._out_handle, self._err_handle):
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
        self._out_handle = None
        self._err_handle = None


class Scenario:
    """Context manager: create isolated work dir, start driver, always clean up."""

    def __init__(
        self, root: Path, driver: Path, name: str, mode: str, *, tick_ms: int = 20
    ) -> None:
        self.root = root
        self.driver = driver
        self.name = name
        self.mode = mode
        self.tick_ms = tick_ms
        self.work = root / "scenarios" / name
        self.resident: Resident | None = None
        self.run_dir: Path | None = None
        self._stopped = False

    def __enter__(self) -> "Scenario":
        self.work.mkdir(parents=True)
        config = PASS_CONFIG.replace("tick_interval_ms = 20", f"tick_interval_ms = {self.tick_ms}")
        (self.work / "se.toml").write_text(config, encoding="utf-8")
        self.resident = Resident(self.work, self.driver, self.mode).start()
        return self

    @property
    def signals(self) -> Path:
        assert self.resident is not None
        return self.resident.signals

    def wait_run_dir(self) -> Path:
        assert self.resident is not None
        self.run_dir = _wait(
            lambda: self._find_run(),
            30,
            f"{self.name}: run directory not created",
            resident=self.resident,
        )
        return self.run_dir

    def _find_run(self) -> Path | None:
        assert self.resident is not None
        runs = self.resident.runs
        if not runs.is_dir():
            return None
        candidates = [
            item for item in runs.iterdir() if item.is_dir() and (item / "state.json").is_file()
        ]
        return candidates[0] if candidates else None

    def detail(self) -> str:
        return _scenario_detail(self.run_dir, self.resident)

    def finish_process(self, timeout: float = 60.0) -> int:
        assert self.resident is not None
        rc = self.resident.wait_exit(timeout=timeout, expected_rc=0)
        self._stopped = True
        return rc

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        assert self.resident is not None
        tail = ""
        if exc is not None:
            tail = self.resident.tail()
        self.resident.stop()
        if exc is not None and isinstance(exc, AssertionError) and tail:
            text = str(exc)
            if "STDERR:" not in text:
                exc.add_note(tail)
        return False


def _planner_records(work: Path, log: Path) -> list[dict[str, Any]]:
    if not log.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _records_for(
    work: Path, *, task_id: str | None = None, response_kind: str | None = None
) -> list[dict[str, Any]]:
    records = _planner_records(work, work / "planner.ndjson")
    selected = []
    for record in records:
        if task_id is not None and record.get("task_id") != task_id:
            continue
        if response_kind is not None and record.get("response_kind") != response_kind:
            continue
        selected.append(record)
    return selected


def _wait_rejected(
    scenario: Scenario,
    name: str,
    original_text: str,
    expected_code: str,
    *,
    check_unchanged: bool = True,
    timeout: float = 20.0,
) -> dict[str, Any]:
    run_dir = scenario.run_dir
    assert run_dir is not None
    before = _snapshot(run_dir) if check_unchanged else None
    control = run_dir / "control"
    rejected = control / "rejected"
    _wait(
        lambda: (
            not (control / name).exists()
            and (rejected / name).is_file()
            and (rejected / f"{name[:-5]}.reason.json").is_file()
        ),
        timeout,
        f"{scenario.name}: command {name} not moved to rejected with reason",
        resident=scenario.resident,
        detail=scenario.detail,
    )
    rejected_path = rejected / name
    _assert(
        rejected_path.read_bytes() == original_text.encode("utf-8"),
        f"{scenario.name}: rejected command bytes changed for {name}: "
        f"{rejected_path.read_text(encoding='utf-8', errors='replace')!r} != {original_text!r}",
    )
    reason = _read_json(rejected / f"{name[:-5]}.reason.json", f"{name[:-5]}.reason.json")
    _assert(isinstance(reason, dict), f"{scenario.name}: reason for {name} not object: {reason!r}")
    _assert(
        set(reason) == {"code", "message", "at"},
        f"{scenario.name}: reason keys for {name} = {sorted(reason)!r}",
    )
    _assert(
        reason["code"] == expected_code,
        f"{scenario.name}: {name} rejected code={reason['code']!r}, expected {expected_code!r}; "
        f"message={reason.get('message')!r}",
    )
    _assert(
        isinstance(reason["message"], str) and bool(reason["message"].strip()),
        f"{scenario.name}: {name} reason.message empty: {reason!r}",
    )
    _assert(_iso_ok(reason["at"]), f"{scenario.name}: {name} reason.at invalid: {reason!r}")
    _assert(
        not (control / "done" / name).exists(),
        f"{scenario.name}: rejected command {name} unexpectedly present in control/done",
    )
    if before is not None:
        _assert_snapshot_equal(before, run_dir, f"rejection {name} ({expected_code})")
    return reason


def _wait_done(scenario: Scenario, name: str, timeout: float = 20.0) -> None:
    run_dir = scenario.run_dir
    assert run_dir is not None
    control = run_dir / "control"
    _wait(
        lambda: not (control / name).exists() and (control / "done" / name).is_file(),
        timeout,
        f"{scenario.name}: command {name} not moved to done",
        resident=scenario.resident,
        detail=scenario.detail,
    )


def _submit_rejected(
    scenario: Scenario,
    name: str,
    payload: str | Mapping[str, Any],
    expected_code: str,
    *,
    check_unchanged: bool = True,
) -> dict[str, Any]:
    run_dir = scenario.run_dir
    assert run_dir is not None
    text = _place_control(run_dir, name, payload)
    return _wait_rejected(scenario, name, text, expected_code, check_unchanged=check_unchanged)


def _submit_done(scenario: Scenario, name: str, payload: str | Mapping[str, Any]) -> str:
    run_dir = scenario.run_dir
    assert run_dir is not None
    text = _place_control(run_dir, name, payload)
    _wait_done(scenario, name)
    return text


def _submit_control(scenario: Scenario, name: str, payload: Mapping[str, Any]) -> None:
    run_dir = scenario.run_dir
    assert run_dir is not None
    _place_control(run_dir, name, payload)
    _wait_done(scenario, name)


def _wait_state(
    scenario: Scenario,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float,
    message: str,
) -> dict[str, Any]:
    run_dir = scenario.run_dir
    assert run_dir is not None

    def check() -> dict[str, Any] | None:
        state_path = run_dir / "state.json"
        if not state_path.is_file():
            return None
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except ValueError:
            return None
        if predicate(state):
            return state
        return None

    return _wait(
        check,
        timeout,
        message,
        resident=scenario.resident,
        detail=scenario.detail,
    )


# ---------------------------------------------------------------------------
# Record, layout, template and state assertions
# ---------------------------------------------------------------------------


def _goal_ref(run_dir: Path) -> dict[str, Any]:
    goal = _read_json(run_dir / "targets" / "goal.json", "targets/goal.json")
    validate_record("goal_snapshot", goal)
    return {
        "goal_id": goal["goal_id"],
        "version": _version_of(goal),
        "content_hash": canonical_hash(goal),
        "path": "targets/goal.json",
    }


def _version_of(value: Any) -> str:
    return canonical_hash(value).split(":", 1)[1][:8]


def _proposal_record(text: str, revision_no: int) -> dict[str, Any]:
    rid = f"proposal-0001-r{revision_no}"
    return {
        "schema_version": SCHEMA_VERSIONS["proposal_revision"],
        "proposal_id": "proposal-0001",
        "revision_id": rid,
        "revision_no": revision_no,
        "path": f"targets/{rid}.md",
        "content_hash": content_hash(text),
        "parent_revision_id": None if revision_no == 1 else f"proposal-0001-r{revision_no - 1}",
    }


def _doc_body(text: str) -> str:
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if norm.startswith("---\n"):
        end = norm.find("\n---", 4)
        if end != -1:
            close = end + len("\n---")
            return (
                norm[close + 1 :].strip()
                if norm[close : close + 1] == "\n"
                else norm[close:].strip()
            )
    return norm.strip()


def _check_targets(run_dir: Path, expected_revisions: list[int]) -> dict[str, str]:
    targets = run_dir / "targets"
    _assert(targets.is_dir(), f"targets/ missing in {run_dir}")
    expected = {"goal.json"} | {f"proposal-0001-r{n}.md" for n in expected_revisions}
    actual = {path.name for path in targets.iterdir() if path.is_file()}
    _assert(
        actual == expected,
        f"targets/ files={sorted(actual)!r}, expected={sorted(expected)!r}",
    )
    _assert(
        not [path for path in targets.iterdir() if path.is_dir() or path.name.endswith(".tmp")],
        f"targets/ contains unexpected dirs/tmp: {sorted(p.name for p in targets.iterdir())!r}",
    )
    _goal_ref(run_dir)
    hashes: dict[str, str] = {}
    for number in sorted(expected_revisions):
        text = (targets / f"proposal-0001-r{number}.md").read_text(encoding="utf-8")
        record = _proposal_record(text, number)
        validate_record("proposal_revision", record)
        hashes[record["revision_id"]] = record["content_hash"]
    latest = f"proposal-0001-r{max(expected_revisions)}"
    artifact = run_dir / "artifacts" / "proposal.md"
    _assert(artifact.is_file(), f"artifacts/proposal.md missing in {run_dir}")
    artifact_text = artifact.read_text(encoding="utf-8")
    latest_text = (targets / f"{latest}.md").read_text(encoding="utf-8")
    _assert(
        _doc_body(artifact_text) == _doc_body(latest_text),
        f"artifacts/proposal.md body differs from latest {latest} readable copy",
    )
    return hashes


_HUMAN_MD_SECTIONS = HUMAN_HEADINGS[1:]


def _human_md_sections(text: str) -> dict[str, str]:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    headings = [line.strip() for line in lines if line.startswith("# ") or line.startswith("## ")]
    _assert(
        headings == HUMAN_HEADINGS,
        f"HumanDecision.md headings={headings!r}, expected={HUMAN_HEADINGS!r}",
    )
    sections: dict[str, str] = {}
    for index, heading in enumerate(_HUMAN_MD_SECTIONS):
        start = lines.index(heading) + 1
        end = (
            lines.index(_HUMAN_MD_SECTIONS[index + 1])
            if index + 1 < len(_HUMAN_MD_SECTIONS)
            else len(lines)
        )
        sections[heading] = "\n".join(lines[start:end]).strip()
    return sections


def _check_human_decision_md(path: Path, record: Mapping[str, Any]) -> dict[str, str]:
    text = _read_text(path, path.name)
    sections = _human_md_sections(text)
    _assert(
        record["reason"] in text,
        f"{path.name} lacks reason {record['reason']!r}",
    )
    for change in record["required_changes"]:
        _assert(change in text, f"{path.name} lacks required_change {change!r}")
    if record["waivers"]:
        for waiver in record["waivers"]:
            _assert(
                waiver["finding_id"] in sections["## 豁免的问题与接受的风险"],
                f"{path.name} waiver section lacks {waiver['finding_id']!r}",
            )
            _assert(
                waiver["accepted_risk"] in text,
                f"{path.name} lacks accepted_risk {waiver['accepted_risk']!r}",
            )
        for waiver in record["waivers"]:
            for condition in waiver["conditions"]:
                _assert(condition in text, f"{path.name} lacks waiver condition {condition!r}")
    else:
        _assert(
            "无。" in sections["## 豁免的问题与接受的风险"],
            f"{path.name} empty waiver section lacks 无。: {sections['## 豁免的问题与接受的风险']!r}",
        )
    if record["required_changes"]:
        for change in record["required_changes"]:
            _assert(
                change in sections["## 下游约束"],
                f"{path.name} 下游约束 section lacks {change!r}",
            )
    else:
        _assert(
            "无。" in sections["## 下游约束"],
            f"{path.name} empty 下游约束 section lacks 无。: {sections['## 下游约束']!r}",
        )
    _assert(bool(sections["## 决定"].strip()), f"{path.name} empty 决定 section")
    _assert(bool(sections["## 理由"].strip()), f"{path.name} empty 理由 section")
    _assert(
        bool(sections["## 对应自动评价"].strip()),
        f"{path.name} empty 对应自动评价 section",
    )
    return sections


def _all_human_decisions(run_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    found: dict[str, tuple[Path, dict[str, Any]]] = {}
    evals = run_dir / "evaluations"
    if not evals.is_dir():
        return found
    for eval_dir in sorted(path for path in evals.iterdir() if path.is_dir()):
        folder = eval_dir / "human-decisions"
        if not folder.is_dir():
            continue
        for json_path in sorted(folder.glob("*.json")):
            _assert(
                re.fullmatch(r"hd-\d{4}\.json", json_path.name) is not None,
                f"unexpected human decision file {json_path}",
            )
            record = _read_json(json_path, f"{json_path}")
            validate_record("human_decision", record)
            _assert(
                record["human_decision_id"] == json_path.stem,
                f"{json_path} id={record['human_decision_id']!r} != stem",
            )
            _assert(
                record["evaluation_id"] == eval_dir.name,
                f"{json_path} evaluation_id={record['evaluation_id']!r} != dir {eval_dir.name}",
            )
            md_path = json_path.with_suffix(".md")
            _assert(md_path.is_file(), f"missing human decision report {md_path}")
            _check_human_decision_md(md_path, record)
            _assert(
                record["human_decision_id"] not in found,
                f"duplicate human_decision_id {record['human_decision_id']}",
            )
            found[record["human_decision_id"]] = (json_path, record)
        names = {path.name for path in folder.iterdir()}
        expected: set[str] = set()
        for json_path in folder.glob("*.json"):
            expected.add(json_path.name)
            expected.add(json_path.with_suffix(".md").name)
        _assert(
            names == expected,
            f"unexpected files in {folder}: {sorted(names - expected)!r}",
        )
    numbers = sorted(int(hid.split("-")[1]) for hid in found)
    _assert(
        numbers == list(range(1, len(numbers) + 1)),
        f"human decision IDs not globally contiguous: {sorted(found)!r}",
    )
    return found


def _check_report_template(text: str, evaluation_id: str, outcome: str) -> None:
    norm = text.replace("\r\n", "\n")
    lines = norm.splitlines()
    _assert(len(lines) >= 5, f"{evaluation_id} evaluation.md too short")
    _assert(lines[0] == "report_type: evaluation", f"bad report_type: {lines[0]!r}")
    _assert(
        lines[1] == "report_version: se.evaluation.report.v1", f"bad report_version: {lines[1]!r}"
    )
    _assert(
        lines[2] == f"evaluation_id: {evaluation_id}", f"bad report evaluation_id: {lines[2]!r}"
    )
    _assert(lines[3] == "", "report lacks blank line after YAML")
    _assert(lines[4] == "# 多智能体评价报告", f"bad report title: {lines[4]!r}")
    headings = [line for line in lines if line.startswith("## ")]
    _assert(tuple(headings) == REPORT_HEADINGS, f"{evaluation_id} report headings={headings!r}")
    sections: dict[str, str] = {}
    for index, heading in enumerate(REPORT_HEADINGS):
        start = norm.index(heading)
        end = (
            norm.index(REPORT_HEADINGS[index + 1])
            if index + 1 < len(REPORT_HEADINGS)
            else len(norm)
        )
        sections[heading] = norm[start:end]
    section2 = sections["## 2. 自动结论与下一步"]
    _assert(
        OUTCOME_WORD[outcome] in section2,
        f"{evaluation_id} section 2 lacks outcome word {OUTCOME_WORD[outcome]!r}",
    )
    section4 = sections["## 4. 待人工决定"]
    if outcome == "needs_human":
        for marker in PENDING_HUMAN_ITEMS:
            _assert(marker in section4, f"{evaluation_id} section 4 lacks {marker}")
        _assert(
            "| 自动结论 | 通过 |" not in section2, f"{evaluation_id} pending report claims 通过"
        )
    else:
        _assert("无。" in section4, f"{evaluation_id} non-pending section 4 lacks 无。")
    for marker in (
        "| 运行编号 |",
        "| 评价编号 |",
        "| 评价周期 |",
        "| 轮次 |",
        "| 方案名称与修订 |",
        "| 方案内容哈希 |",
        "| 目标快照版本 |",
        "| 评价计划与规则版本 |",
        "| 需求与范围评审 |",
        "| 技术可行性与风险评审 |",
        "| 交付与验证评审 |",
        "| 本报告模板版本 |",
        "| 自动结论 |",
        "| 触发原因 |",
        "| 下一步 |",
        "| 决定编号 |",
    ):
        _assert(marker in norm, f"{evaluation_id} report lacks fixed field {marker}")
    for heading in (
        "### 3.1 尚未解决的必须修改项",
        "### 3.2 建议项",
        "### 5.1 需求与范围",
        "### 5.2 技术可行性与风险",
        "### 5.3 交付与验证",
        "### 6.1 旧问题复核",
        "### 6.2 本轮新发现的问题",
        "### 6.3 作者异议与评审回应",
        "### 6.4 修改次数",
    ):
        _assert(heading in norm, f"{evaluation_id} report lacks subsection {heading}")


def _check_manifest(run_dir: Path, *, sealed: bool) -> dict[str, Any]:
    manifest = _read_json(run_dir / "manifest.json", "manifest.json")
    meta = manifest.get("evaluation")
    _assert(isinstance(meta, dict), f"manifest.evaluation missing: {meta!r}")
    _assert(meta.get("cycle_id") == "ecycle-0001", f"manifest cycle_id={meta.get('cycle_id')!r}")
    _assert(
        meta.get("policy_version") == "se-evaluation-policy-v1",
        f"manifest policy_version={meta.get('policy_version')!r}",
    )
    _assert(
        meta.get("template_version") == "se.evaluation.report.v1",
        f"manifest template_version={meta.get('template_version')!r}",
    )
    _assert(
        meta.get("checklist_version") == "se-evaluation-checks-v1",
        f"manifest checklist_version={meta.get('checklist_version')!r}",
    )
    _assert(meta.get("max_revisions") == 2, f"manifest max_revisions={meta.get('max_revisions')!r}")
    if sealed:
        _assert(
            _iso_ok(manifest.get("sealed_at")),
            f"manifest.sealed_at missing/invalid: {manifest.get('sealed_at')!r}",
        )
    else:
        _assert(
            manifest.get("sealed_at") is None,
            f"manifest unexpectedly sealed: {manifest.get('sealed_at')!r}",
        )
    return manifest


def _check_layout(
    run_dir: Path,
    *,
    expected_eval_ids: list[str],
    expected_targets: list[int],
    expected_acceptances: list[str],
) -> None:
    targets = run_dir / "targets"
    _assert(targets.is_dir(), f"targets/ missing: {run_dir}")
    _assert(
        {path.name for path in targets.iterdir() if path.is_file()}
        == {"goal.json"} | {f"proposal-0001-r{n}.md" for n in expected_targets},
        f"targets/ layout mismatch: {sorted(p.name for p in targets.iterdir())!r}",
    )
    _assert(
        not [p for p in targets.iterdir() if p.is_dir() or p.name.endswith(".tmp")],
        "targets/ has dirs or temp files",
    )
    evals = run_dir / "evaluations"
    _assert(evals.is_dir(), f"evaluations/ missing: {run_dir}")
    actual_evals = sorted(path.name for path in evals.iterdir() if path.is_dir())
    _assert(
        actual_evals == sorted(expected_eval_ids),
        f"evaluations/ dirs={actual_evals!r}, expected={sorted(expected_eval_ids)!r}",
    )
    allowed_top = {
        "plan.json",
        "request.json",
        "input-snapshot.json",
        "decision.json",
        "evaluation.md",
        "revision-request.json",
        "author-response.json",
    }
    for eval_id in expected_eval_ids:
        eval_dir = evals / eval_id
        for path in sorted(eval_dir.rglob("*")):
            rel = path.relative_to(eval_dir).as_posix()
            if path.is_dir():
                _assert(
                    rel in {"reviews", "human-decisions"}, f"unexpected dir in {eval_id}: {rel}"
                )
                continue
            _assert(
                not path.name.startswith(".") and not path.name.endswith(".tmp"),
                f"temp file in {eval_id}: {rel}",
            )
            parts = rel.split("/")
            allowed = (
                (len(parts) == 1 and rel in allowed_top)
                or (
                    len(parts) == 2
                    and parts[0] == "reviews"
                    and parts[1] in {f"{seat}.json" for seat in SEATS}
                )
                or (
                    len(parts) == 2
                    and parts[0] == "human-decisions"
                    and re.fullmatch(r"hd-\d{4}\.(json|md)", parts[1]) is not None
                )
            )
            _assert(allowed, f"unexpected file in {eval_id}: {rel}")
    acceptances = run_dir / "acceptances"
    expected_files = sorted(
        item if item.endswith(".json") else f"{item}.json" for item in expected_acceptances
    )
    if expected_files:
        _assert(acceptances.is_dir(), f"acceptances/ missing: {run_dir}")
        actual = sorted(path.name for path in acceptances.iterdir() if path.is_file())
        _assert(
            actual == expected_files,
            f"acceptances/ files={actual!r}, expected={expected_files!r}",
        )
        _assert(
            not [p for p in acceptances.iterdir() if p.is_dir() or p.name.endswith(".tmp")],
            "acceptances/ has dirs or temp files",
        )
    else:
        _assert(
            not acceptances.is_dir() or not any(acceptances.iterdir()),
            "unexpected acceptances/ files: "
            + repr(sorted(p.name for p in acceptances.iterdir()) if acceptances.is_dir() else []),
        )


def _check_state_evaluation_shape(state: Mapping[str, Any]) -> dict[str, Any]:
    ev = state.get("evaluation")
    _assert(isinstance(ev, dict), f"state.evaluation missing: {ev!r}")
    required = {
        "cycle_id",
        "status",
        "current_round",
        "current_evaluation_id",
        "current_proposal_revision_id",
        "current_proposal_hash",
        "revisions_used",
        "max_revisions",
        "last_decision_id",
        "current_acceptance_id",
        "waiting_human",
        "human_decision_ids",
        "budget_adjustments",
    }
    _assert(required <= set(ev), f"state.evaluation missing keys: {sorted(required - set(ev))}")
    _assert(ev["cycle_id"] == "ecycle-0001", f"state.evaluation.cycle_id={ev['cycle_id']!r}")
    _assert(
        ev["status"]
        in {"pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"},
        f"state.evaluation.status={ev['status']!r}",
    )
    _assert(isinstance(ev["human_decision_ids"], list), "human_decision_ids not list")
    _assert(isinstance(ev["budget_adjustments"], list), "budget_adjustments not list")
    waiting = ev["waiting_human"]
    if waiting is not None:
        _assert(isinstance(waiting, dict), f"waiting_human not object: {waiting!r}")
        for key in (
            "evaluation_id",
            "round_no",
            "reason",
            "reason_codes",
            "decision_id",
            "proposal_revision_id",
            "proposal_hash",
        ):
            _assert(key in waiting, f"waiting_human missing {key}: {waiting!r}")
        _assert(
            waiting["reason"] in {"needs_human", "execution_failed"},
            f"waiting reason={waiting['reason']!r}",
        )
        _assert(isinstance(waiting["reason_codes"], list), "waiting reason_codes not list")
        _assert(isinstance(waiting["round_no"], int), "waiting round_no not int")
        _assert(
            waiting["proposal_revision_id"] is None
            or re.fullmatch(r"proposal-\d{4}-r[1-9]\d*", str(waiting["proposal_revision_id"])),
            f"waiting proposal_revision_id={waiting['proposal_revision_id']!r}",
        )
        _assert(
            waiting["proposal_hash"] is None or HASH_RE.fullmatch(str(waiting["proposal_hash"])),
            f"waiting proposal_hash={waiting['proposal_hash']!r}",
        )
    return ev


def _check_peval_task(
    task: Mapping[str, Any], *, status: str, waiting: Any, acceptance: Any, terminated: Any
) -> None:
    _assert(
        task.get("status") == status,
        f"P-EVALUATION status={task.get('status')!r}, expected {status!r}",
    )
    _assert("evaluation_acceptance_id" in task, "P-EVALUATION missing evaluation_acceptance_id")
    _assert("evaluation_waiting" in task, "P-EVALUATION missing evaluation_waiting")
    _assert("evaluation_terminated" in task, "P-EVALUATION missing evaluation_terminated")
    _assert(
        task.get("evaluation_acceptance_id") == acceptance,
        f"P-EVALUATION evaluation_acceptance_id={task.get('evaluation_acceptance_id')!r}, expected {acceptance!r}",
    )
    _assert(
        task.get("evaluation_waiting") == waiting,
        f"P-EVALUATION evaluation_waiting={task.get('evaluation_waiting')!r}, expected {waiting!r}",
    )
    _assert(
        task.get("evaluation_terminated") == terminated,
        f"P-EVALUATION evaluation_terminated={task.get('evaluation_terminated')!r}, expected {terminated!r}",
    )


def _check_events_common(
    run_dir: Path, *, terminal: str
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    events = _events(run_dir)
    _assert(events, f"events.jsonl empty in {run_dir}")
    grouped = _by_name(events)
    _assert(len(grouped.get("run_started", [])) == 1, "expected exactly one run_started")
    manifest = _check_manifest(run_dir, sealed=True)
    if terminal == "completed":
        completed = grouped.get("run_completed", [])
        _assert(len(completed) == 1, f"run_completed count={len(completed)}")
        _assert(completed[0].get("sealed") is True, "run_completed.sealed not true")
        _assert(
            completed[0].get("completed_at") == manifest["sealed_at"],
            "run_completed.completed_at != manifest.sealed_at",
        )
        _assert(
            events[-1].get("event") == "run_completed", f"last event={events[-1].get('event')!r}"
        )
        _assert(not grouped.get("run_failed"), "completed run has run_failed event")
    elif terminal == "failed":
        failed = grouped.get("run_failed", [])
        _assert(len(failed) == 1, f"run_failed count={len(failed)}")
        _assert(
            failed[0].get("phase") == "human_terminate",
            f"run_failed phase={failed[0].get('phase')!r}",
        )
        _assert(
            isinstance(failed[0].get("reason"), str) and bool(failed[0]["reason"].strip()),
            f"run_failed reason missing: {failed[0]!r}",
        )
        _assert(
            failed[0].get("failed_at") == manifest["sealed_at"],
            f"run_failed.failed_at={failed[0].get('failed_at')!r} != sealed_at={manifest['sealed_at']!r}",
        )
        _assert(events[-1].get("event") == "run_failed", f"last event={events[-1].get('event')!r}")
        _assert(not grouped.get("run_completed"), "failed run has run_completed event")
    else:
        raise AssertionError(f"#46 unknown terminal {terminal!r}")
    return events, grouped


def _check_human_decision_event(
    event: Mapping[str, Any],
    *,
    human_decision_id: str,
    evaluation_id: str,
    decision: str,
    reason: str,
    command_file: str,
) -> None:
    got = {
        "human_decision_id": human_decision_id,
        "evaluation_id": evaluation_id,
        "decision": decision,
        "reason": reason,
        "command_file": command_file,
    }
    for key, value in got.items():
        _assert(
            event.get(key) == value,
            f"human event {key}={event.get(key)!r}, expected {value!r} ({event!r})",
        )


def _check_acceptance_event(event: Mapping[str, Any], acceptance: Mapping[str, Any]) -> None:
    for key in (
        "acceptance_id",
        "evaluation_id",
        "decision_id",
        "human_decision_id",
        "proposal_revision_id",
        "proposal_hash",
        "acceptance_kind",
    ):
        _assert(
            event.get(key) == acceptance[key],
            f"acceptance event {key}={event.get(key)!r}, expected {acceptance[key]!r}",
        )


def _check_history(
    run_dir: Path,
    *,
    expected_eval_ids: list[str],
    expected_targets: list[int],
    expected_acceptances: list[str],
    render_human_decisions: Mapping[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Validate every persisted evaluation/human/acceptance record in *run_dir*."""
    _check_layout(
        run_dir,
        expected_eval_ids=expected_eval_ids,
        expected_targets=expected_targets,
        expected_acceptances=expected_acceptances,
    )
    target_hashes = _check_targets(run_dir, expected_targets)
    goal_ref = _goal_ref(run_dir)
    human_decisions = _all_human_decisions(run_dir)
    for _, record in human_decisions.values():
        _assert(
            (run_dir / "control" / "done" / record["command_file"]).is_file(),
            f"human decision {record['human_decision_id']} command_file {record['command_file']!r} "
            "not in control/done",
        )
        _assert(
            record["automation_decision_id"] is None
            or re.fullmatch(r"evaldec-\d{4}", str(record["automation_decision_id"])),
            f"human decision automation_decision_id={record['automation_decision_id']!r}",
        )
    decisions: dict[str, dict[str, Any]] = {}
    requests: dict[str, dict[str, Any]] = {}
    reviews_by_eval: dict[str, list[dict[str, Any]]] = {}
    accept_by_id: dict[str, dict[str, Any]] = {}
    for eval_id in expected_eval_ids:
        eval_dir = run_dir / "evaluations" / eval_id
        plan = _read_json(eval_dir / "plan.json", f"{eval_id}/plan.json")
        validate_record("evaluation_plan", plan)
        expected_plan = default_evaluation_plan(2)
        _assert(plan == expected_plan, f"{eval_id} plan differs from default_evaluation_plan(2)")
        plan_hash = canonical_hash(plan)
        request = _read_json(eval_dir / "request.json", f"{eval_id}/request.json")
        validate_record("evaluation_request", request)
        requests[eval_id] = request
        _assert(request["evaluation_id"] == eval_id, f"{eval_id} request evaluation_id mismatch")
        _assert(request["cycle_id"] == "ecycle-0001", f"{eval_id} request cycle_id mismatch")
        _assert(
            request["round_no"] == int(eval_id.split("-")[1]),
            f"{eval_id} request round_no mismatch",
        )
        _assert(request["goal_ref"] == goal_ref, f"{eval_id} request goal_ref mismatch")
        _assert(
            request["plan_ref"]["plan_id"] == "evalplan-0001", f"{eval_id} plan_ref id mismatch"
        )
        _assert(
            request["plan_ref"]["content_hash"] == plan_hash,
            f"{eval_id} request plan_ref hash mismatch",
        )
        proposal = request["proposal"]
        rid = proposal["revision_id"]
        _assert(rid in target_hashes, f"{eval_id} request revision {rid!r} not in targets")
        _assert(
            proposal["content_hash"] == target_hashes[rid],
            f"{eval_id} request proposal hash mismatch",
        )
        _assert(
            proposal["path"] == f"targets/{rid}.md",
            f"{eval_id} request proposal path mismatch",
        )
        snapshot_text = (run_dir / "targets" / f"{rid}.md").read_text(encoding="utf-8")
        _assert(
            content_hash(proposal["full_text"]) == target_hashes[rid],
            f"{eval_id} request full_text hash mismatch",
        )
        _assert(
            content_hash(snapshot_text) == target_hashes[rid],
            f"{eval_id} snapshot hash mismatch",
        )
        input_snapshot = _read_json(
            eval_dir / "input-snapshot.json", f"{eval_id}/input-snapshot.json"
        )
        validate_record("input_snapshot", input_snapshot)
        prior = request.get("prior_blocking_findings") or []
        _assert(
            input_snapshot["request_hash"] == canonical_hash(request),
            f"{eval_id} input request_hash mismatch",
        )
        _assert(
            input_snapshot["goal_hash"] == goal_ref["content_hash"],
            f"{eval_id} input goal_hash mismatch",
        )
        _assert(input_snapshot["plan_hash"] == plan_hash, f"{eval_id} input plan_hash mismatch")
        _assert(
            input_snapshot["proposal_revision_id"] == rid
            and input_snapshot["proposal_hash"] == target_hashes[rid],
            f"{eval_id} input proposal binding mismatch",
        )
        _assert(
            input_snapshot["prior_findings_hash"] == canonical_hash(prior),
            f"{eval_id} input prior_findings_hash mismatch",
        )
        ar = request.get("author_response")
        _assert(
            input_snapshot["author_response_hash"]
            == (canonical_hash(ar) if ar is not None else None),
            f"{eval_id} input author_response_hash mismatch",
        )
        body = {key: value for key, value in input_snapshot.items() if key != "input_hash"}
        _assert(
            input_snapshot["input_hash"] == canonical_hash(body), f"{eval_id} input_hash mismatch"
        )
        if ar is not None:
            validate_record("author_response", ar)
        reviews: list[dict[str, Any]] = []
        reviews_dir = eval_dir / "reviews"
        if reviews_dir.is_dir():
            for seat in SEATS:
                review_path = reviews_dir / f"{seat}.json"
                if not review_path.is_file():
                    continue
                review = _read_json(review_path, f"{eval_id}/reviews/{seat}.json")
                validate_record("review", review)
                validate_review_against_request(review, request, prior)
                _assert(review["seat"] == seat, f"{eval_id}/{seat} seat mismatch")
                _assert(
                    review["review_id"] == f"{eval_id}/{seat}/R{request['round_no']}",
                    f"{eval_id}/{seat} review_id mismatch",
                )
                _assert(
                    review["target"]
                    == {"proposal_revision_id": rid, "content_hash": target_hashes[rid]},
                    f"{eval_id}/{seat} review target mismatch",
                )
                reviews.append(review)
        reviews_by_eval[eval_id] = reviews
        decision_path = eval_dir / "decision.json"
        decision: dict[str, Any] | None = None
        if decision_path.is_file():
            decision = _read_json(decision_path, f"{eval_id}/decision.json")
            validate_record("decision", decision)
            decisions[eval_id] = decision
            _assert(
                decision["evaluation_id"] == eval_id, f"{eval_id} decision evaluation_id mismatch"
            )
            _assert(decision["cycle_id"] == "ecycle-0001", f"{eval_id} decision cycle_id mismatch")
            _assert(
                decision["decision_id"] == f"evaldec-{eval_id.split('-')[1]}",
                f"{eval_id} decision_id mismatch",
            )
            _assert(
                decision["target"]
                == {"proposal_revision_id": rid, "content_hash": target_hashes[rid]},
                f"{eval_id} decision target mismatch",
            )
            _assert(
                decision["budget"]["revisions_used"] == request["revisions_used"],
                f"{eval_id} decision revisions_used != request",
            )
            _assert(
                decision["outcome"] in {"pass", "revise", "needs_human"},
                f"{eval_id} outcome={decision['outcome']!r}",
            )
            _assert(decision["outcome"] != "terminate", "automatic rule produced terminate")
            report_path = eval_dir / "evaluation.md"
            _assert(report_path.is_file(), f"{eval_id} missing evaluation.md despite decision")
            report_text = report_path.read_text(encoding="utf-8")
            _check_report_template(report_text, eval_id, decision["outcome"])
            if render_human_decisions is not None and eval_id in render_human_decisions:
                _assert(
                    len(reviews) == 3, f"{eval_id} render check needs 3 reviews, got {len(reviews)}"
                )
                expected_report = render_evaluation_report(
                    request, reviews, decision, human_decisions=render_human_decisions[eval_id]
                )
                _assert(
                    report_text == expected_report,
                    f"{eval_id} evaluation.md differs from render_evaluation_report",
                )
            if decision["outcome"] == "revise":
                rr_path = eval_dir / "revision-request.json"
                _assert(rr_path.is_file(), f"{eval_id} revise missing revision-request.json")
                rr = _read_json(rr_path, f"{eval_id}/revision-request.json")
                validate_record("revision_request", rr)
                _assert(
                    [item["finding_id"] for item in rr["items"]]
                    == decision["open_blocking_finding_ids"],
                    f"{eval_id} revision-request items != decision open ids",
                )
            else:
                _assert(
                    not (eval_dir / "revision-request.json").exists(),
                    f"{eval_id} unexpected revision-request.json for {decision['outcome']}",
                )
        else:
            _assert(
                not (eval_dir / "evaluation.md").exists(),
                f"{eval_id} evaluation.md exists without decision.json",
            )
        rr_path = eval_dir / "revision-request.json"
        if rr_path.is_file() and eval_id not in decisions:
            rr = _read_json(rr_path, f"{eval_id}/revision-request.json")
            validate_record("revision_request", rr)
        arp = eval_dir / "author-response.json"
        if arp.is_file():
            author_response = _read_json(arp, f"{eval_id}/author-response.json")
            validate_record("author_response", author_response)
            _assert(
                author_response["evaluation_id"] == eval_id,
                f"{eval_id} author-response evaluation_id mismatch",
            )
    acceptance_dir = run_dir / "acceptances"
    if acceptance_dir.is_dir():
        for path in sorted(acceptance_dir.glob("*.json")):
            acc = _read_json(path, path.name)
            validate_record("acceptance_record", acc)
            accept_by_id[acc["acceptance_id"]] = acc
            _assert(acc["acceptance_id"] == path.stem, f"{path} id/stem mismatch")
            rid = acc["proposal_revision_id"]
            _assert(rid in target_hashes, f"{path.name} revision {rid!r} not in targets")
            _assert(
                acc["proposal_hash"] == target_hashes[rid], f"{path.name} proposal_hash mismatch"
            )
            _assert(
                acc["proposal_path"] == f"targets/{rid}.md", f"{path.name} proposal_path mismatch"
            )
            _assert(acc["goal_ref"] == goal_ref, f"{path.name} goal_ref mismatch")
            _assert(_iso_ok(acc["accepted_at"]), f"{path.name} accepted_at invalid")
            _assert(acc["evaluation_id"] in decisions, f"{path.name} evaluation not decided")
            decision = decisions[acc["evaluation_id"]]
            _assert(
                acc["decision_id"] == decision["decision_id"], f"{path.name} decision_id mismatch"
            )
            _assert(
                set(item["finding_id"] for item in acc["advisory_findings"])
                == set(decision["advisory_finding_ids"]),
                f"{path.name} advisory_findings ids != decision advisory ids",
            )
            for item in acc["advisory_findings"]:
                _assert(
                    set(item) == {"finding_id", "seat", "claim", "required_change"},
                    f"{path.name} advisory keys={sorted(item)}",
                )
                _assert(
                    item["seat"] == item["finding_id"].split("/")[1],
                    f"{path.name} advisory seat mismatch",
                )
            if acc["acceptance_kind"] == "none":
                raise AssertionError("#46 unknown acceptance_kind")
            if acc["acceptance_kind"] == "auto":
                _assert(acc["human_decision_id"] is None, f"{path.name} auto human not null")
            else:
                _assert(
                    acc["human_decision_id"] in human_decisions,
                    f"{path.name} human decision missing",
                )
                _hd = human_decisions[acc["human_decision_id"]][1]
                _assert(
                    _hd["decision"] == "accept",
                    f"{path.name} linked human decision is {_hd['decision']!r}",
                )
                if acc["acceptance_kind"] == "human_waiver":
                    _assert(
                        [item["finding_id"] for item in acc["waived_blocking_findings"]]
                        == decision["open_blocking_finding_ids"],
                        f"{path.name} waived ids != decision open ids",
                    )
                    for item in acc["waived_blocking_findings"]:
                        _assert(
                            set(item)
                            == {"finding_id", "seat", "claim", "risk", "reason", "conditions"},
                            f"{path.name} waiver keys={sorted(item)}",
                        )
                        _assert(
                            item["reason"] == _hd["reason"],
                            f"{path.name} waiver reason != human reason",
                        )
                        _assert(
                            item["conditions"] == acc["conditions"],
                            f"{path.name} waiver conditions != acceptance conditions",
                        )
                else:
                    _assert(
                        decision["open_blocking_finding_ids"] == [],
                        f"{path.name} human acceptance but decision open blockers nonempty",
                    )
            _assert(
                [item["finding_id"] for item in acc["waived_blocking_findings"]]
                == decision["open_blocking_finding_ids"]
                if acc["acceptance_kind"] == "human_waiver"
                else not acc["waived_blocking_findings"],
                f"{path.name} waiver vs decision mismatch",
            )
    if accept_by_id:
        resolved = resolve_accepted_proposal(run_dir)
        acc = resolved["acceptance"]
        _assert(
            acc["acceptance_id"] in accept_by_id,
            "resolve_accepted_proposal chose unknown acceptance",
        )
        _assert(
            content_hash(resolved["proposal_text"]) == acc["proposal_hash"],
            "resolved proposal_text hash mismatch",
        )
        _assert(
            resolved["goal"] == goal_ref,
            "resolved goal_ref mismatch",
        )
    return {
        "goal_ref": goal_ref,
        "human_decisions": human_decisions,
        "decisions": decisions,
        "requests": requests,
        "reviews": reviews_by_eval,
        "acceptances": accept_by_id,
    }


# ---------------------------------------------------------------------------
# Scenario helpers
# ---------------------------------------------------------------------------


def _copy_fixture(run_dir: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(run_dir, destination)


def _find_finding(info: Mapping[str, Any], evaluation_id: str, finding_id: str) -> dict[str, Any]:
    for review in info["reviews"].get(evaluation_id, []):
        for finding in review["findings"]:
            if finding["id"] == finding_id:
                return finding
    raise AssertionError(f"#46 finding {finding_id} missing from {evaluation_id} reviews")


def _wait_needs_human(
    scenario: Scenario, run_dir: Path, *, evaluation_id: str = "eval-0001", timeout: float = 30.0
) -> dict[str, Any]:
    decision_path = run_dir / "evaluations" / evaluation_id / "decision.json"

    def ready(state: dict[str, Any]) -> bool:
        if state.get("status") != "needs_human":
            return False
        ev = state.get("evaluation")
        if not isinstance(ev, dict) or ev.get("status") != "waiting_human":
            return False
        waiting = ev.get("waiting_human")
        if not isinstance(waiting, dict) or waiting.get("evaluation_id") != evaluation_id:
            return False
        tasks = state.get("tasks") or []
        task = next(
            (item for item in tasks if isinstance(item, dict) and item.get("id") == "P-EVALUATION"),
            None,
        )
        return (
            isinstance(task, dict)
            and task.get("status") == "NEEDS_HUMAN"
            and task.get("evaluation_waiting") == "needs_human"
            and decision_path.is_file()
        )

    return _wait_state(
        scenario,
        ready,
        timeout,
        f"{scenario.name}: never reached needs_human waiting {evaluation_id}",
    )


def _assert_owner_round1_waiting(
    scenario: Scenario, run_dir: Path
) -> tuple[dict[str, Any], dict[str, Any]]:
    state = _wait_needs_human(scenario, run_dir)
    info = _check_history(
        run_dir,
        expected_eval_ids=["eval-0001"],
        expected_targets=[1],
        expected_acceptances=[],
        render_human_decisions={"eval-0001": []},
    )
    decision = info["decisions"]["eval-0001"]
    _assert(
        decision["outcome"] == "needs_human", f"expected needs_human, got {decision['outcome']!r}"
    )
    _assert(decision["rule_id"] == "R2", f"expected R2 owner decision, got {decision['rule_id']!r}")
    _assert(
        decision["reason_codes"] == ["HUMAN_OWNER_DECISION"],
        f"reason_codes={decision['reason_codes']!r}",
    )
    _assert(
        decision["open_blocking_finding_ids"]
        == ["eval-0001/feasibility/F01", "eval-0001/delivery/F01"],
        f"open_blocking_finding_ids={decision['open_blocking_finding_ids']!r}",
    )
    _assert(
        decision["advisory_finding_ids"] == ["eval-0001/requirement/F01"],
        f"advisory_finding_ids={decision['advisory_finding_ids']!r}",
    )
    _assert(
        decision["next_action"]["type"] == "needs_human", f"next_action={decision['next_action']!r}"
    )
    _assert(
        decision["target"]["proposal_revision_id"] == "proposal-0001-r1",
        f"decision target={decision['target']!r}",
    )
    ev = _check_state_evaluation_shape(state)
    _assert(ev["status"] == "waiting_human", f"state.evaluation.status={ev['status']!r}")
    _assert(ev["waiting_human"]["reason"] == "needs_human", f"waiting={ev['waiting_human']!r}")
    _assert(
        ev["waiting_human"]["decision_id"] == "evaldec-0001",
        f"waiting decision_id={ev['waiting_human']['decision_id']!r}",
    )
    _assert(
        ev["waiting_human"]["reason_codes"] == ["HUMAN_OWNER_DECISION"],
        f"waiting reason_codes={ev['waiting_human']['reason_codes']!r}",
    )
    _assert(
        ev["current_evaluation_id"] == "eval-0001",
        f"current_evaluation_id={ev['current_evaluation_id']!r}",
    )
    _assert(ev["current_round"] == 1, f"current_round={ev['current_round']!r}")
    _assert(ev["revisions_used"] == 0, f"revisions_used={ev['revisions_used']!r}")
    _assert(ev["max_revisions"] == 2, f"max_revisions={ev['max_revisions']!r}")
    _assert(
        ev["current_acceptance_id"] is None,
        f"current_acceptance_id={ev['current_acceptance_id']!r}",
    )
    _assert(ev["human_decision_ids"] == [], f"human_decision_ids={ev['human_decision_ids']!r}")
    _assert(ev["budget_adjustments"] == [], f"budget_adjustments={ev['budget_adjustments']!r}")
    task = _task(state, "P-EVALUATION")
    _check_peval_task(
        task, status="NEEDS_HUMAN", waiting="needs_human", acceptance=None, terminated=False
    )
    _assert(
        not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
        "acceptance exists while waiting",
    )
    _assert(
        not _all_human_decisions(run_dir),
        "HumanDecision exists while waiting before any command",
    )
    req_tickets = _tickets_for(state, "P-REQUIREMENT")
    _assert(not req_tickets, f"P-REQUIREMENT dispatched while waiting: {req_tickets!r}")
    _assert(
        not (run_dir / "artifacts" / "requirement.md").exists(),
        "requirement.md exists while waiting",
    )
    _check_manifest(run_dir, sealed=False)
    events = _events(run_dir)
    grouped = _by_name(events)
    _assert(not grouped.get("run_completed"), "waiting run has run_completed")
    _assert(not grouped.get("run_failed"), "waiting run has run_failed")
    _assert(not grouped.get("evaluation_human_decision_recorded"), "waiting run has human event")
    _assert(not grouped.get("evaluation_acceptance_recorded"), "waiting run has acceptance event")
    _assert(len(grouped.get("evaluation_round_started", [])) == 1, "expected 1 round_started event")
    _assert(len(grouped.get("evaluation_review_completed", [])) == 3, "expected 3 review events")
    _assert(len(grouped.get("evaluation_decision_recorded", [])) == 1, "expected 1 decision event")
    decision_events = grouped["evaluation_decision_recorded"]
    _assert(
        decision_events[0].get("outcome") == "needs_human"
        and decision_events[0].get("rule_id") == "R2"
        and decision_events[0].get("decision_id") == "evaldec-0001",
        f"decision event mismatch: {decision_events[0]!r}",
    )
    status_events = grouped.get("run_status_changed", [])
    _assert(
        any(event.get("to") == "needs_human" for event in status_events),
        f"missing run_status_changed to needs_human: {status_events!r}",
    )
    _assert(
        any(event.get("event") == "goal_snapshot_frozen" for event in events),
        "missing goal_snapshot_frozen event",
    )
    return state, info


def _invalid_parse_cases() -> list[tuple[str, str]]:
    base: dict[str, Any] = {
        "type": "evaluation-decision",
        "evaluation_id": "eval-0001",
        "decision": "accept",
        "reason": "合法理由",
        "required_changes": ["条件"],
    }

    def variant(**changes: Any) -> str:
        payload = dict(base)
        for key, value in changes.items():
            if value is _REMOVE:
                payload.pop(key, None)
            else:
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False)

    cases = [
        "{ this is not json",
        "[]",
        '"just a string"',
        variant(type=_REMOVE),
        variant(type="bogus"),
        variant(evaluation_id=_REMOVE),
        variant(evaluation_id=""),
        variant(evaluation_id="   "),
        variant(evaluation_id=123),
        variant(decision=_REMOVE),
        variant(decision="approve"),
        variant(decision=None),
        variant(reason=_REMOVE),
        variant(reason=""),
        variant(reason="   "),
        variant(reason=17),
        variant(required_changes=_REMOVE),
        variant(required_changes="condition"),
        variant(required_changes={"a": 1}),
        variant(required_changes=None),
        variant(required_changes=[1]),
        variant(required_changes=[""]),
        variant(required_changes=["ok", "   "]),
        variant(required_changes=["ok", None]),
    ]
    return [(f"_REMOVE_{index:02d}", text) for index, text in enumerate(cases)]


_REMOVE = object()


def _assert_invalid_matrix(scenario: Scenario) -> None:
    run_dir = scenario.run_dir
    assert run_dir is not None
    base_snapshot = _snapshot(run_dir)
    for index, (_, text) in enumerate(_invalid_parse_cases(), start=1):
        name = _name(200 + index)
        _place_control(run_dir, name, text)
        _wait_rejected(scenario, name, text, "INVALID_COMMAND", check_unchanged=False)
        _assert_snapshot_equal(base_snapshot, run_dir, f"invalid parse case #{index}")


def _assert_accept_record_waivers(
    acceptance: Mapping[str, Any],
    info: Mapping[str, Any],
    *,
    reason: str,
    required_changes: list[str],
    expected_open_ids: list[str],
) -> None:
    _assert(
        [item["finding_id"] for item in acceptance["waived_blocking_findings"]]
        == expected_open_ids,
        f"waived ids={[item['finding_id'] for item in acceptance['waived_blocking_findings']]!r}, "
        f"expected={expected_open_ids!r}",
    )
    _assert(
        acceptance["conditions"] == required_changes,
        f"acceptance conditions={acceptance['conditions']!r}, expected={required_changes!r}",
    )
    for item in acceptance["waived_blocking_findings"]:
        finding = _find_finding(info, acceptance["evaluation_id"], item["finding_id"])
        _assert(item["seat"] == finding["seat"], f"waiver seat mismatch: {item!r}")
        _assert(
            item["claim"] == finding["claim"],
            f"waiver claim mismatch: {item!r} vs {finding['claim']!r}",
        )
        _assert(item["risk"] == finding["claim"], f"waiver risk != finding.claim: {item!r}")
        _assert(item["reason"] == reason, f"waiver reason={item['reason']!r}, expected={reason!r}")
        _assert(item["conditions"] == required_changes, f"waiver conditions={item['conditions']!r}")


def _assert_requirement_prompt(
    work: Path,
    *,
    acceptance_id: str,
    acceptance_kind: str,
    human_decision_id: str | None,
    revision_id: str,
    proposal_hash: str,
    conditions: list[str],
    snapshot_marker: str,
) -> None:
    records = _records_for(work, task_id="P-REQUIREMENT")
    _assert(len(records) == 1, f"expected exactly one P-REQUIREMENT call, got {len(records)}")
    prompt = str(records[0].get("prompt") or "")
    for needle in (
        acceptance_id,
        acceptance_kind,
        revision_id,
        proposal_hash,
        snapshot_marker,
    ):
        _assert(needle in prompt, f"P-REQUIREMENT prompt lacks {needle!r}")
    if human_decision_id is not None:
        _assert(
            human_decision_id in prompt,
            f"P-REQUIREMENT prompt lacks human_decision_id {human_decision_id!r}",
        )
    for condition in conditions:
        _assert(condition in prompt, f"P-REQUIREMENT prompt lacks condition {condition!r}")


def _scenario_accept_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "accept", "owner") as scenario:
        run_dir = scenario.wait_run_dir()
        state, info = _assert_owner_round1_waiting(scenario, run_dir)
        decision = info["decisions"]["eval-0001"]
        _copy_fixture(run_dir, root / "fixtures" / "needs_human")
        decision_bytes = (run_dir / "evaluations" / "eval-0001" / "decision.json").read_bytes()
        report_bytes = (run_dir / "evaluations" / "eval-0001" / "evaluation.md").read_bytes()

        # E15: idle waiting must not auto-pass, auto-accept or time out.
        idle_before = _snapshot(run_dir)
        time.sleep(0.4)
        idle_after = _snapshot(run_dir)
        _assert(idle_before == idle_after, "waiting run changed while idle (auto-progress/timeout)")
        _assert(
            _state(run_dir).get("status") == "needs_human",
            "waiting run status changed while idle",
        )

        # 1. Invalid command shape -> INVALID_COMMAND, nothing else changes.
        _assert_invalid_matrix(scenario)

        # 2. Semantic rejections; each leaves all records untouched.
        _submit_rejected(
            scenario,
            _name(301),
            _cmd("eval-9999", "accept", "未知评价", ["条件"], extra="ignored"),
            "EVALUATION_NOT_FOUND",
        )
        _submit_rejected(
            scenario,
            _name(302),
            _cmd("eval-0001", "retry_evaluation", "质量结论不能重试", []),
            "EVALUATION_NOT_EXECUTION_FAILED",
        )
        _submit_rejected(
            scenario,
            _name(303),
            _cmd("eval-0001", "request_revision", "要求修改但未列内容", []),
            "REQUEST_CHANGES_REQUIRED",
        )
        reuse_name = _name(304)
        reuse_old_text = json.dumps(
            _cmd("eval-0001", "accept", "带风险放行但没写条件", []), ensure_ascii=False
        )
        _place_control(run_dir, reuse_name, reuse_old_text)
        _wait_rejected(scenario, reuse_name, reuse_old_text, "ACCEPT_CONDITIONS_REQUIRED")
        _assert(
            (run_dir / "control" / "rejected" / reuse_name).is_file(),
            "rejected reuse command missing",
        )

        # 3. Valid accept reusing the rejected filename (rejected does not own the key).
        reason = "已确认取舍，接受带风险方案"
        changes = ["需求阶段把离线冲突行为列为显式验收项", "补充回滚与离线验证条件"]
        payload = _cmd("eval-0001", "accept", reason, changes, operator="offline-human", ignored=42)
        new_text = json.dumps(payload, ensure_ascii=False)
        _place_control(run_dir, reuse_name, new_text)
        _wait_done(scenario, reuse_name)
        _assert(
            json.loads((run_dir / "control" / "done" / reuse_name).read_text(encoding="utf-8"))
            == payload,
            "valid accept command content not preserved in done/",
        )
        _assert(
            (run_dir / "control" / "rejected" / reuse_name).read_text(encoding="utf-8")
            == reuse_old_text,
            "previous rejected command overwritten by resubmission",
        )
        wait_state = _wait_state(
            scenario,
            lambda value: (
                value.get("status") == "completed"
                and (run_dir / "acceptances" / "acceptance-0001.json").is_file()
                and _task(value, "P-EVALUATION").get("status") == "DONE"
            ),
            40,
            "accept: run did not complete after accept",
        )
        scenario.finish_process()
        _copy_fixture(run_dir, root / "fixtures" / "accepted")

        _assert(
            (run_dir / "evaluations" / "eval-0001" / "decision.json").read_bytes()
            == decision_bytes,
            "automatic decision.json changed after human accept",
        )
        _assert(
            (run_dir / "evaluations" / "eval-0001" / "evaluation.md").read_bytes() == report_bytes,
            "automatic evaluation.md changed after human accept",
        )

        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions={"eval-0001": []},
        )
        _assert(set(final_info["human_decisions"]) == {"hd-0001"}, "expected only hd-0001")
        hd_path, hd = final_info["human_decisions"]["hd-0001"]
        _assert(hd["evaluation_id"] == "eval-0001", f"hd evaluation_id={hd['evaluation_id']!r}")
        _assert(hd["cycle_id"] == "ecycle-0001", f"hd cycle_id={hd['cycle_id']!r}")
        _assert(hd["round_no"] == 1, f"hd round_no={hd['round_no']!r}")
        _assert(
            hd["proposal_revision_id"] == "proposal-0001-r1",
            f"hd revision={hd['proposal_revision_id']!r}",
        )
        _assert(
            hd["proposal_hash"] == _check_targets(run_dir, [1])["proposal-0001-r1"],
            f"hd proposal_hash={hd['proposal_hash']!r}",
        )
        _assert(hd["decision"] == "accept", f"hd decision={hd['decision']!r}")
        _assert(hd["reason"] == reason, f"hd reason={hd['reason']!r}")
        _assert(
            hd["required_changes"] == changes, f"hd required_changes={hd['required_changes']!r}"
        )
        _assert(hd["extra_revisions"] == 0, f"hd extra_revisions={hd['extra_revisions']!r}")
        _assert(hd["conditions"] == changes, f"hd conditions={hd['conditions']!r}")
        _assert(
            hd["automation_decision_id"] == "evaldec-0001",
            f"hd automation={hd['automation_decision_id']!r}",
        )
        _assert(hd["command_file"] == reuse_name, f"hd command_file={hd['command_file']!r}")
        _assert(_iso_ok(hd["created_at"]), f"hd created_at={hd['created_at']!r}")
        _assert(len(hd["waivers"]) == 2, f"hd waivers={hd['waivers']!r}")
        _assert(
            [item["finding_id"] for item in hd["waivers"]] == decision["open_blocking_finding_ids"],
            f"hd waiver ids={[item['finding_id'] for item in hd['waivers']]!r}",
        )
        for item in hd["waivers"]:
            _assert(
                item["reason"] == reason
                and isinstance(item["accepted_risk"], str)
                and bool(item["accepted_risk"].strip())
                and item["conditions"] == changes,
                f"hd waiver mismatch: {item!r}",
            )
        md_text = hd_path.with_suffix(".md").read_text(encoding="utf-8")
        _assert(
            "eval-0001" in md_text and "evaldec-0001" in md_text,
            "hd md lacks evaluation/decision id",
        )

        acc = final_info["acceptances"]["acceptance-0001"]
        _assert(acc["cycle_id"] == "ecycle-0001", f"acceptance cycle_id={acc['cycle_id']!r}")
        _assert(
            acc["evaluation_id"] == "eval-0001",
            f"acceptance evaluation_id={acc['evaluation_id']!r}",
        )
        _assert(
            acc["decision_id"] == "evaldec-0001", f"acceptance decision_id={acc['decision_id']!r}"
        )
        _assert(
            acc["human_decision_id"] == "hd-0001",
            f"acceptance human_decision_id={acc['human_decision_id']!r}",
        )
        _assert(
            acc["acceptance_kind"] == "human_waiver", f"acceptance_kind={acc['acceptance_kind']!r}"
        )
        _assert(acc["proposal_revision_id"] == "proposal-0001-r1", "acceptance revision mismatch")
        _assert(
            acc["proposal_hash"] == hd["proposal_hash"],
            f"acceptance proposal_hash={acc['proposal_hash']!r} != hd proposal_hash",
        )
        _assert(
            acc["proposal_path"] == "targets/proposal-0001-r1.md",
            "acceptance proposal_path mismatch",
        )
        _assert(acc["conditions"] == changes, f"acceptance conditions={acc['conditions']!r}")
        _assert_accept_record_waivers(
            acc,
            final_info,
            reason=reason,
            required_changes=changes,
            expected_open_ids=decision["open_blocking_finding_ids"],
        )
        _assert(
            len(acc["advisory_findings"]) == 1, f"acceptance advisory={acc['advisory_findings']!r}"
        )
        advisory = acc["advisory_findings"][0]
        req_finding = _find_finding(final_info, "eval-0001", "eval-0001/requirement/F01")
        _assert(
            advisory
            == {
                "finding_id": req_finding["id"],
                "seat": req_finding["seat"],
                "claim": req_finding["claim"],
                "required_change": req_finding["required_change"],
            },
            f"acceptance advisory row mismatch: {advisory!r}",
        )
        _assert(_iso_ok(acc["accepted_at"]), f"accepted_at={acc['accepted_at']!r}")

        # State/task markers and downstream ordering.
        _check_state_evaluation_shape(wait_state)
        ev = wait_state["evaluation"]
        _assert(ev["status"] == "accepted", f"state.evaluation.status={ev['status']!r}")
        _assert(ev["waiting_human"] is None, f"waiting_human not cleared: {ev['waiting_human']!r}")
        _assert(
            ev["current_acceptance_id"] == "acceptance-0001",
            f"current_acceptance_id={ev['current_acceptance_id']!r}",
        )
        _assert(
            ev["last_decision_id"] == "evaldec-0001", f"last_decision_id={ev['last_decision_id']!r}"
        )
        _assert(
            ev["human_decision_ids"] == ["hd-0001"],
            f"human_decision_ids={ev['human_decision_ids']!r}",
        )
        _assert(ev["budget_adjustments"] == [], f"budget_adjustments={ev['budget_adjustments']!r}")
        _assert(ev["revisions_used"] == 0, f"revisions_used={ev['revisions_used']!r}")
        _assert(
            ev["current_evaluation_id"] == "eval-0001",
            f"current_evaluation_id={ev['current_evaluation_id']!r}",
        )
        _assert(ev["current_round"] == 1, f"current_round={ev['current_round']!r}")
        _assert(
            ev["current_proposal_revision_id"] == "proposal-0001-r1",
            "current_proposal_revision_id mismatch",
        )
        _assert(
            ev["current_proposal_hash"] == hd["proposal_hash"], "current_proposal_hash mismatch"
        )
        _check_peval_task(
            _task(wait_state, "P-EVALUATION"),
            status="DONE",
            waiting=None,
            acceptance="acceptance-0001",
            terminated=False,
        )
        _check_manifest(run_dir, sealed=True)
        for task in wait_state.get("tasks") or []:
            _assert(
                task.get("status") == "DONE",
                f"planning task {task.get('id')} not DONE at completion",
            )

        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="human_waiver",
            human_decision_id="hd-0001",
            revision_id="proposal-0001-r1",
            proposal_hash=acc["proposal_hash"],
            conditions=changes,
            snapshot_marker="代码内置固定模板",
        )
        _assert(
            not _records_for(scenario.work, response_kind="evaluation_revision"),
            "unexpected author call",
        )

        events, grouped = _check_events_common(run_dir, terminal="completed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, f"human event count={len(human_events)}")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="accept",
            reason=reason,
            command_file=reuse_name,
        )
        accept_events = grouped.get("evaluation_acceptance_recorded", [])
        _assert(len(accept_events) == 1, f"acceptance event count={len(accept_events)}")
        _check_acceptance_event(accept_events[0], acc)
        _assert(
            not grouped.get("evaluation_terminated"), "accept run has evaluation_terminated event"
        )
        _assert(
            _event_position(events, human_events[0]) < _event_position(events, accept_events[0]),
            "human decision event not before acceptance event",
        )
        status_events = grouped.get("run_status_changed", [])
        _assert(
            any(event.get("to") == "running" for event in status_events),
            f"accept did not emit run_status_changed to running: {status_events!r}",
        )
        req_dispatches = [
            event
            for event in events
            if event.get("event") == "ticket_dispatched" and event.get("task_id") == "P-REQUIREMENT"
        ]
        _assert(len(req_dispatches) == 1, f"P-REQUIREMENT dispatches={len(req_dispatches)}")
        _assert(
            _event_position(events, accept_events[0]) < _event_position(events, req_dispatches[0]),
            "P-REQUIREMENT dispatched before acceptance recorded",
        )
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            len(decision_events) == 1 and decision_events[0].get("outcome") == "needs_human",
            f"automatic decision events changed: {decision_events!r}",
        )
    print("OK #46 scenario A accept_flow")


def _scenario_pause_accept_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "pause_accept", "owner", tick_ms=500) as scenario:
        run_dir = scenario.wait_run_dir()
        _assert_owner_round1_waiting(scenario, run_dir)
        pause_name = _name(1)
        _submit_control(scenario, pause_name, {"type": "pause", "kill_running": False})
        paused = _wait_state(
            scenario,
            lambda state: state.get("status") == "paused",
            10,
            "pause_accept: run did not enter paused",
        )
        _assert(_task(paused, "P-EVALUATION").get("status") == "NEEDS_HUMAN", "pause changed task")
        _check_manifest(run_dir, sealed=False)

        first_name, second_name = _name(2), _name(3)
        first_reason, second_reason = "暂停中接受A", "应被拒绝的重复接受B"
        first_changes = ["暂停期间条件A", "保留离线验证"]
        first_payload = _cmd("eval-0001", "accept", first_reason, first_changes)
        second_payload = _cmd("eval-0001", "accept", second_reason, ["不应生效条件B"])
        second_text = json.dumps(second_payload, ensure_ascii=False)
        # Both files exist before the next poll; ascending filename order must apply 0002 first,
        # so 0003 observes accepted/no-waiting and is rejected WITHOUT creating a second record.
        _write_text_atomic(
            run_dir / "control" / second_name,
            second_text,
        )
        _write_text_atomic(
            run_dir / "control" / first_name,
            json.dumps(first_payload, ensure_ascii=False),
        )
        _wait_done(scenario, first_name)
        _wait_rejected(
            scenario,
            second_name,
            second_text,
            "EVALUATION_NOT_WAITING_HUMAN",
            check_unchanged=False,
        )
        paused_state = _wait_state(
            scenario,
            lambda state: (
                _task(state, "P-EVALUATION").get("status") == "DONE"
                and state.get("evaluation", {}).get("current_acceptance_id") == "acceptance-0001"
            ),
            10,
            "pause_accept: accepted task not persisted while paused",
        )
        _assert(
            paused_state.get("status") == "paused",
            f"accept while paused resumed run: {paused_state.get('status')!r}",
        )
        _assert(
            not _tickets_for(paused_state, "P-REQUIREMENT"),
            "P-REQUIREMENT dispatched while paused",
        )
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "requirement.md created while paused",
        )
        _assert(
            _check_manifest(run_dir, sealed=False).get("sealed_at") is None,
            "paused accept sealed run",
        )
        _check_peval_task(
            _task(paused_state, "P-EVALUATION"),
            status="DONE",
            waiting=None,
            acceptance="acceptance-0001",
            terminated=False,
        )
        ev = _check_state_evaluation_shape(paused_state)
        _assert(ev["status"] == "accepted", f"evaluation status={ev['status']!r}")
        _assert(ev["waiting_human"] is None, "waiting_human not cleared")
        _assert(ev["current_acceptance_id"] == "acceptance-0001", "acceptance pointer mismatch")
        _assert(ev["human_decision_ids"] == ["hd-0001"], f"human ids={ev['human_decision_ids']!r}")
        _assert(ev["budget_adjustments"] == [], "accept added budget adjustment")
        hds = _all_human_decisions(run_dir)
        _assert(list(hds) == ["hd-0001"], f"human decisions={list(hds)!r}")
        _assert(hds["hd-0001"][1]["reason"] == first_reason, "wrong human decision applied")
        acc = _read_json(run_dir / "acceptances" / "acceptance-0001.json", "acceptance-0001.json")
        _assert(acc["conditions"] == first_changes, f"acceptance conditions={acc['conditions']!r}")
        _assert(
            len(list((run_dir / "acceptances").glob("acceptance-*.json"))) == 1,
            "duplicate acceptance file",
        )
        events = _events(run_dir)
        grouped = _by_name(events)
        _assert(
            not any(
                event.get("to") == "running" for event in grouped.get("run_status_changed", [])
            ),
            "paused acceptance emitted a resume",
        )

        # Rejecting an already-done filename skips idempotently; changed content is ignored.
        before_duplicate = _snapshot(run_dir)
        reattempt_text = json.dumps(
            _cmd("eval-0001", "accept", "伪造重复", ["篡改条件"]), ensure_ascii=False
        )
        _place_control(run_dir, first_name, reattempt_text)
        _wait(
            lambda: not (run_dir / "control" / first_name).exists(),
            10,
            "pause_accept: duplicate done filename not discarded",
            resident=scenario.resident,
            detail=scenario.detail,
        )
        _assert(
            not (run_dir / "control" / "rejected" / first_name).exists(),
            "duplicate done filename moved to rejected instead of skipped",
        )
        _assert(
            json.loads((run_dir / "control" / "done" / first_name).read_text(encoding="utf-8"))
            == first_payload,
            "duplicate changed done command bytes",
        )
        _assert(
            (run_dir / "control" / "rejected" / second_name).is_file(),
            "earlier rejected command disappeared",
        )
        _assert_snapshot_equal(before_duplicate, run_dir, "duplicate done filename re-submission")
        _assert(
            list(_all_human_decisions(run_dir)) == ["hd-0001"],
            "duplicate done filename created second HumanDecision",
        )
        _assert(
            len(list((run_dir / "acceptances").glob("acceptance-*.json"))) == 1,
            "duplicate done filename created second AcceptanceRecord",
        )
        time.sleep(0.25)
        still = _state(run_dir)
        _assert(still.get("status") == "paused", "paused run left paused without resume")
        _assert(not _tickets_for(still, "P-REQUIREMENT"), "P-REQUIREMENT dispatched without resume")
        _assert(
            not _records_for(scenario.work, task_id="P-REQUIREMENT"),
            "requirement called without resume",
        )

        resume_name = _name(4)
        _submit_control(scenario, resume_name, {"type": "resume"})
        final = _wait_state(
            scenario,
            lambda state: state.get("status") == "completed",
            40,
            "pause_accept: run did not complete after resume",
        )
        scenario.finish_process()
        _check_events_common(run_dir, terminal="completed")
        _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions={"eval-0001": []},
        )
        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="human_waiver",
            human_decision_id="hd-0001",
            revision_id="proposal-0001-r1",
            proposal_hash=acc["proposal_hash"],
            conditions=first_changes,
            snapshot_marker="代码内置固定模板",
        )
        _assert(
            _check_state_evaluation_shape(final)["human_decision_ids"] == ["hd-0001"],
            "duplicate accept leaked into final human_decision_ids",
        )
        grouped = _by_name(_events(run_dir))
        status_pairs = [
            (event.get("from"), event.get("to")) for event in grouped.get("run_status_changed", [])
        ]
        _assert(
            ("paused", "running") in status_pairs,
            f"resume did not emit paused->running: {status_pairs!r}",
        )
        _assert(
            sum(1 for event in grouped.get("evaluation_acceptance_recorded", [])) == 1,
            "acceptance event duplicated",
        )
        _assert(
            sum(1 for event in grouped.get("evaluation_human_decision_recorded", [])) == 1,
            "human event duplicated",
        )
    print("OK #46 scenario B pause_accept_flow")


def _scenario_request_revision_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "request_revision", "owner_gate_author") as scenario:
        run_dir = scenario.wait_run_dir()
        _, waiting_info = _assert_owner_round1_waiting(scenario, run_dir)
        decision_path = run_dir / "evaluations" / "eval-0001" / "decision.json"
        decision_bytes = decision_path.read_bytes()
        r1_bytes = (run_dir / "targets" / "proposal-0001-r1.md").read_bytes()
        reason = "追加一次修改预算并要求补齐取舍"
        changes = ["修订需求范围并补充验证方案", "明确 owner 取舍与接受风险"]
        command_name = _name(10)
        payload = _cmd("eval-0001", "request_revision", reason, changes)
        _submit_done(scenario, command_name, payload)
        _wait(
            lambda: (scenario.signals / "author_blocked").is_file(),
            20,
            "request_revision: author ticket was not dispatched/blocked",
            resident=scenario.resident,
            detail=scenario.detail,
        )
        mid_state = _state(run_dir)
        _assert(
            mid_state.get("status") == "running",
            f"request_revision run status={mid_state.get('status')!r}",
        )
        task = _task(mid_state, "P-EVALUATION")
        _check_peval_task(task, status="READY", waiting=None, acceptance=None, terminated=False)
        _assert(
            task.get("attempts") and task["attempts"][-1].get("outcome") == "NEEDS_HUMAN",
            f"prior attempt history lost: {task.get('attempts')!r}",
        )
        ev = _check_state_evaluation_shape(mid_state)
        _assert(ev["status"] == "running", f"evaluation status={ev['status']!r}")
        _assert(ev["waiting_human"] is None, f"waiting_human not cleared: {ev['waiting_human']!r}")
        _assert(ev["current_acceptance_id"] is None, "acceptance pointer set before pass")
        _assert(ev["human_decision_ids"] == ["hd-0001"], f"human ids={ev['human_decision_ids']!r}")
        _assert(
            len(ev["budget_adjustments"]) == 1, f"budget_adjustments={ev['budget_adjustments']!r}"
        )
        adj = ev["budget_adjustments"][0]
        _assert(
            adj.get("human_decision_id") == "hd-0001"
            and adj.get("extra_revisions") == 1
            and adj.get("evaluation_id") == "eval-0001"
            and _iso_ok(adj.get("at")),
            f"budget_adjustments entry={adj!r}",
        )
        _assert(
            not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
            "acceptance exists during round 2",
        )
        _assert(
            not (run_dir / "targets" / "proposal-0001-r2.md").exists(),
            "r2 snapshot written before author returns",
        )
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "author-response.json").exists(),
            "author-response.json written before author returns",
        )
        mid_hd = _all_human_decisions(run_dir)
        _assert(list(mid_hd) == ["hd-0001"], f"human decisions during round2={list(mid_hd)!r}")
        hd_path, hd = mid_hd["hd-0001"]
        hd_bytes = hd_path.read_bytes()
        hd_md_bytes = hd_path.with_suffix(".md").read_bytes()
        _assert(hd["decision"] == "request_revision", f"hd decision={hd['decision']!r}")
        _assert(
            hd["required_changes"] == changes, f"hd required_changes={hd['required_changes']!r}"
        )
        _assert(hd["extra_revisions"] == 1, f"hd extra_revisions={hd['extra_revisions']!r}")
        _assert(hd["waivers"] == [], f"hd waivers={hd['waivers']!r}")
        _assert(hd["conditions"] == [], f"hd conditions={hd['conditions']!r}")
        _assert(
            hd["automation_decision_id"] == "evaldec-0001",
            f"hd automation={hd['automation_decision_id']!r}",
        )
        _assert(hd["command_file"] == command_name, f"hd command_file={hd['command_file']!r}")
        _check_human_decision_md(hd_path.with_suffix(".md"), hd)
        mid_events = _by_name(_events(run_dir))
        _assert(
            len(mid_events.get("evaluation_human_decision_recorded", [])) == 1,
            "human decision event missing while author blocked",
        )
        _check_human_decision_event(
            mid_events["evaluation_human_decision_recorded"][0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="request_revision",
            reason=reason,
            command_file=command_name,
        )

        author_records = _records_for(scenario.work, response_kind="evaluation_revision")
        _assert(len(author_records) == 1, f"author calls={len(author_records)}")
        author_record = author_records[0]
        _assert(
            author_record.get("human_decision_id") == "hd-0001",
            f"author ticket human={author_record!r}",
        )
        _assert(
            author_record.get("proposal_revision_id") == "proposal-0001-r2",
            f"author ticket revision={author_record.get('proposal_revision_id')!r}",
        )
        _assert(
            author_record.get("human_decision", {}).get("required_changes") == changes,
            f"author ticket human_decision={author_record.get('human_decision')!r}",
        )
        for change in changes:
            _assert(
                change in str(author_record.get("prompt") or ""), f"author prompt lacks {change!r}"
            )
        _assert(
            [item["finding_id"] for item in author_record["revision_request"]["items"]]
            == waiting_info["decisions"]["eval-0001"]["open_blocking_finding_ids"],
            "author revision instruction does not cover open blocking findings",
        )

        (scenario.signals / "release_author").write_text("1", encoding="utf-8")
        final = _wait_state(
            scenario,
            lambda state: (
                state.get("status") == "completed"
                and (run_dir / "evaluations" / "eval-0002" / "decision.json").is_file()
            ),
            45,
            "request_revision: run did not complete after author revision",
        )
        scenario.finish_process()

        _assert(decision_bytes == decision_path.read_bytes(), "eval-0001 decision.json changed")
        _assert(
            r1_bytes == (run_dir / "targets" / "proposal-0001-r1.md").read_bytes(),
            "r1 snapshot changed",
        )
        _assert(
            (run_dir / "evaluations" / "eval-0001" / "evaluation.md").is_file(),
            "eval-0001 report lost",
        )
        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002"],
            expected_targets=[1, 2],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions={"eval-0001": [], "eval-0002": [hd]},
        )
        _assert(hd_path.read_bytes() == hd_bytes, "hd-0001 modified later")
        _assert(hd_md_bytes == hd_path.with_suffix(".md").read_bytes(), "hd-0001 md modified later")
        _assert(
            list(final_info["human_decisions"]) == ["hd-0001"], "unexpected extra human decision"
        )
        final_hd = _all_human_decisions(run_dir)["hd-0001"][1]
        _assert(final_hd == hd, "hd-0001 content changed after command")

        eval1_dir = run_dir / "evaluations" / "eval-0001"
        ar = _read_json(eval1_dir / "author-response.json", "eval-0001/author-response.json")
        validate_record("author_response", ar)
        _assert(
            ar["evaluation_id"] == "eval-0001" and ar["round_no"] == 1,
            f"author_response binding={ar!r}",
        )
        _assert(
            ar["proposal_revision_id"] == "proposal-0001-r2", "author_response revision mismatch"
        )
        _assert(
            ar["human_decision_id"] == "hd-0001",
            f"author_response human_decision_id={ar['human_decision_id']!r}",
        )
        _assert(
            {item["finding_id"] for item in ar["items"]}
            == set(waiting_info["decisions"]["eval-0001"]["open_blocking_finding_ids"]),
            f"author_response items={ar['items']!r}",
        )
        _assert(all(item["action"] == "fixed" for item in ar["items"]), "author items not fixed")

        request2 = final_info["requests"]["eval-0002"]
        _assert(request2["round_no"] == 2, f"eval-0002 round_no={request2['round_no']!r}")
        _assert(
            request2["revisions_used"] == 1,
            f"eval-0002 revisions_used={request2['revisions_used']!r}",
        )
        prop2 = request2["proposal"]
        _assert(
            prop2["revision_id"] == "proposal-0001-r2" and prop2["revision_no"] == 2,
            f"request2 proposal={prop2!r}",
        )
        r2_hash = content_hash(
            (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8")
        )
        _assert(prop2["content_hash"] == r2_hash, "request2 r2 hash mismatch")
        _assert(
            [item["id"] for item in request2["prior_blocking_findings"]]
            == waiting_info["decisions"]["eval-0001"]["open_blocking_finding_ids"],
            f"request2 prior findings={request2['prior_blocking_findings']!r}",
        )
        _assert(
            request2["author_response"] == ar,
            "request2 author_response != saved author-response.json",
        )
        _assert(
            request2["revision_request_ref"] is None,
            f"request2 revision_request_ref={request2['revision_request_ref']!r}",
        )
        _assert(
            request2["author_response_ref"] == "evaluations/eval-0001/author-response.json",
            f"request2 author_response_ref={request2['author_response_ref']!r}",
        )
        decision2 = final_info["decisions"]["eval-0002"]
        _assert(decision2["outcome"] == "pass", f"eval-0002 outcome={decision2['outcome']!r}")
        _assert(decision2["rule_id"] == "R4", f"eval-0002 rule={decision2['rule_id']!r}")
        _assert(
            decision2["reason_codes"] == ["PASS_NO_OPEN_BLOCKING"],
            "eval-0002 reason_codes mismatch",
        )
        _assert(
            decision2["budget"]
            == {"max_revisions": 3, "revisions_used": 1, "revisions_remaining": 2},
            f"eval-0002 budget={decision2['budget']!r}",
        )
        _assert(decision2["open_blocking_finding_ids"] == [], "eval-0002 still has open blockers")
        _assert(
            [
                (item["finding_id"], item["resolution"], item["closed"])
                for item in decision2["prior_finding_results"]
            ]
            == [
                ("eval-0001/feasibility/F01", "resolved", True),
                ("eval-0001/delivery/F01", "resolved", True),
            ],
            f"eval-0002 prior_finding_results={decision2['prior_finding_results']!r}",
        )
        for seat in SEATS:
            review2 = next(
                item for item in final_info["reviews"]["eval-0002"] if item["seat"] == seat
            )
            own_prior = [
                item["id"] for item in request2["prior_blocking_findings"] if item["seat"] == seat
            ]
            _assert(
                [item["finding_id"] for item in review2["prior_finding_reviews"]] == own_prior,
                f"eval-0002/{seat} prior reviews={review2['prior_finding_reviews']!r}",
            )

        acc = final_info["acceptances"]["acceptance-0001"]
        _assert(acc["acceptance_kind"] == "auto", f"acceptance kind={acc['acceptance_kind']!r}")
        _assert(acc["human_decision_id"] is None, "auto acceptance has human_decision_id")
        _assert(
            acc["waived_blocking_findings"] == [] and acc["conditions"] == [],
            "auto acceptance has waivers/conditions",
        )
        _assert(
            acc["evaluation_id"] == "eval-0002",
            f"acceptance evaluation_id={acc['evaluation_id']!r}",
        )
        _assert(
            acc["decision_id"] == "evaldec-0002", f"acceptance decision_id={acc['decision_id']!r}"
        )
        _assert(acc["proposal_revision_id"] == "proposal-0001-r2", "acceptance revision mismatch")
        _assert(acc["proposal_hash"] == r2_hash, "acceptance r2 hash mismatch")
        _assert(acc["advisory_findings"] == [], "eval-0002 unexpected advisory findings")

        ev = _check_state_evaluation_shape(final)
        _assert(ev["status"] == "accepted", f"state evaluation status={ev['status']!r}")
        _assert(ev["current_acceptance_id"] == "acceptance-0001", "current acceptance mismatch")
        _assert(
            ev["current_evaluation_id"] == "eval-0002",
            f"current_evaluation_id={ev['current_evaluation_id']!r}",
        )
        _assert(ev["current_round"] == 2, f"current_round={ev['current_round']!r}")
        _assert(
            ev["current_proposal_revision_id"] == "proposal-0001-r2", "current revision mismatch"
        )
        _assert(ev["current_proposal_hash"] == r2_hash, "current hash mismatch")
        _assert(ev["revisions_used"] == 1, f"revisions_used={ev['revisions_used']!r}")
        _assert(ev["max_revisions"] == 2, f"state max_revisions={ev['max_revisions']!r}")
        _assert(
            ev["last_decision_id"] == "evaldec-0002", f"last_decision_id={ev['last_decision_id']!r}"
        )
        _assert(ev["waiting_human"] is None, "waiting_human not None")
        _assert(ev["human_decision_ids"] == ["hd-0001"], f"human ids={ev['human_decision_ids']!r}")
        _assert(
            len(ev["budget_adjustments"]) == 1, f"budget_adjustments={ev['budget_adjustments']!r}"
        )
        _assert(
            ev["budget_adjustments"][0]
            == {
                "human_decision_id": "hd-0001",
                "extra_revisions": 1,
                "evaluation_id": "eval-0001",
                "at": ev["budget_adjustments"][0].get("at"),
            }
            and _iso_ok(ev["budget_adjustments"][0].get("at")),
            f"budget_adjustments={ev['budget_adjustments']!r}",
        )
        task = _task(final, "P-EVALUATION")
        _check_peval_task(
            task, status="DONE", waiting=None, acceptance="acceptance-0001", terminated=False
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []]
            == ["NEEDS_HUMAN", "PASS"],
            f"task attempts={[(a.get('attempt_no'), a.get('outcome')) for a in task.get('attempts') or []]!r}",
        )

        events, grouped = _check_events_common(run_dir, terminal="completed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, f"human events={len(human_events)}")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="request_revision",
            reason=reason,
            command_file=command_name,
        )
        revised = grouped.get("evaluation_author_revised", [])
        _assert(len(revised) == 1, f"author_revised events={len(revised)}")
        _assert(
            revised[0].get("evaluation_id") == "eval-0001"
            and revised[0].get("round_no") == 1
            and revised[0].get("proposal_revision_id") == "proposal-0001-r2"
            and revised[0].get("proposal_hash") == r2_hash
            and revised[0].get("parent_revision_id") == "proposal-0001-r1",
            f"author_revised event={revised[0]!r}",
        )
        round_events = grouped.get("evaluation_round_started", [])
        _assert(len(round_events) == 2, f"round_started events={len(round_events)}")
        _assert(
            [event.get("evaluation_id") for event in round_events] == ["eval-0001", "eval-0002"],
            "round_started ids/order mismatch",
        )
        _assert(
            round_events[1].get("proposal_revision_id") == "proposal-0001-r2"
            and round_events[1].get("proposal_hash") == r2_hash,
            f"eval-0002 round_started event={round_events[1]!r}",
        )
        review_events = grouped.get("evaluation_review_completed", [])
        _assert(len(review_events) == 6, f"review events={len(review_events)}")
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            [(event.get("evaluation_id"), event.get("outcome")) for event in decision_events]
            == [("eval-0001", "needs_human"), ("eval-0002", "pass")],
            f"decision events={decision_events!r}",
        )
        accept_events = grouped.get("evaluation_acceptance_recorded", [])
        _assert(len(accept_events) == 1, f"acceptance events={len(accept_events)}")
        _check_acceptance_event(accept_events[0], acc)
        ordered = [
            _event_position(events, item)
            for item in (
                human_events[0],
                revised[0],
                round_events[1],
                decision_events[1],
                accept_events[0],
            )
        ]
        _assert(
            ordered == sorted(ordered),
            "human->author->round2->decision->acceptance event order broken",
        )
        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="auto",
            human_decision_id=None,
            revision_id="proposal-0001-r2",
            proposal_hash=r2_hash,
            conditions=[],
            snapshot_marker="修订说明（proposal-0001-r2）",
        )
        _assert(
            len(_records_for(scenario.work, response_kind="evaluation_revision")) == 1,
            "author called more than once",
        )
    print("OK #46 scenario C request_revision_flow")


def _scenario_terminate_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "terminate", "owner") as scenario:
        run_dir = scenario.wait_run_dir()
        _, info = _assert_owner_round1_waiting(scenario, run_dir)
        decision_bytes = (run_dir / "evaluations" / "eval-0001" / "decision.json").read_bytes()
        report_bytes = (run_dir / "evaluations" / "eval-0001" / "evaluation.md").read_bytes()
        r1_bytes = (run_dir / "targets" / "proposal-0001-r1.md").read_bytes()
        history_before = {
            key: value
            for key, value in _snapshot(run_dir).items()
            if key.startswith(("targets/", "evaluations/"))
        }
        _submit_control(scenario, _name(1), {"type": "pause", "kill_running": False})
        _wait_state(
            scenario,
            lambda state: state.get("status") == "paused",
            10,
            "terminate: run did not pause",
        )
        reason = "人工决定终止本轮规划"
        command_name = _name(2)
        payload = _cmd("eval-0001", "terminate", reason, [])
        _submit_control(scenario, command_name, payload)
        final = _wait_state(
            scenario,
            lambda state: state.get("status") == "failed",
            20,
            "terminate: run did not become failed",
        )
        sealed = _wait(
            lambda: _manifest(run_dir).get("sealed_at"),
            10,
            "terminate: manifest not sealed",
            resident=scenario.resident,
            detail=scenario.detail,
        )
        scenario.finish_process()
        _assert(_iso_ok(sealed), f"terminate sealed_at invalid: {sealed!r}")
        _assert(
            (run_dir / "control" / "done" / command_name).is_file(),
            "terminate command not in done/",
        )
        _assert(
            not (run_dir / "control" / "rejected" / command_name).exists(),
            "terminate command unexpectedly rejected",
        )
        for key, value in history_before.items():
            path = run_dir / key
            _assert(path.is_file(), f"terminate lost history file {key}")
            _assert(path.read_bytes() == value, f"terminate modified history file {key}")
        _assert(
            (run_dir / "evaluations" / "eval-0001" / "decision.json").read_bytes()
            == decision_bytes,
            "terminate modified automatic decision.json",
        )
        _assert(
            (run_dir / "evaluations" / "eval-0001" / "evaluation.md").read_bytes() == report_bytes,
            "terminate modified automatic evaluation.md",
        )
        _assert(
            (run_dir / "targets" / "proposal-0001-r1.md").read_bytes() == r1_bytes,
            "terminate modified r1 snapshot",
        )

        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=[],
            render_human_decisions={"eval-0001": []},
        )
        _assert(
            list(final_info["human_decisions"]) == ["hd-0001"], "terminate human decisions mismatch"
        )
        hd_path, hd = final_info["human_decisions"]["hd-0001"]
        _assert(hd["decision"] == "terminate", f"hd decision={hd['decision']!r}")
        _assert(hd["reason"] == reason, f"hd reason={hd['reason']!r}")
        _assert(hd["required_changes"] == [], f"hd required_changes={hd['required_changes']!r}")
        _assert(hd["extra_revisions"] == 0, f"hd extra_revisions={hd['extra_revisions']!r}")
        _assert(hd["waivers"] == [], f"hd waivers={hd['waivers']!r}")
        _assert(hd["conditions"] == [], f"hd conditions={hd['conditions']!r}")
        _assert(
            hd["automation_decision_id"] == "evaldec-0001",
            f"hd automation={hd['automation_decision_id']!r}",
        )
        _assert(hd["command_file"] == command_name, f"hd command_file={hd['command_file']!r}")
        _assert(hd["proposal_revision_id"] == "proposal-0001-r1", "hd revision mismatch")
        _assert(
            hd["proposal_hash"] == info["decisions"]["eval-0001"]["target"]["content_hash"],
            "hd hash mismatch",
        )
        _assert(_iso_ok(hd["created_at"]), "hd created_at invalid")
        _check_human_decision_md(hd_path.with_suffix(".md"), hd)

        ev = _check_state_evaluation_shape(final)
        _assert(ev["status"] == "terminated", f"evaluation status={ev['status']!r}")
        _assert(ev["waiting_human"] is None, f"waiting_human not cleared: {ev['waiting_human']!r}")
        _assert(
            ev["current_acceptance_id"] is None,
            f"current_acceptance_id={ev['current_acceptance_id']!r}",
        )
        _assert(ev["human_decision_ids"] == ["hd-0001"], f"human ids={ev['human_decision_ids']!r}")
        _assert(ev["budget_adjustments"] == [], f"budget_adjustments={ev['budget_adjustments']!r}")
        _assert(
            ev["last_decision_id"] in {"evaldec-0001", None},
            f"last_decision_id={ev['last_decision_id']!r}",
        )
        task = _task(final, "P-EVALUATION")
        _check_peval_task(task, status="FAILED", waiting=None, acceptance=None, terminated=True)
        _assert(
            _task(final, "P-REQUIREMENT").get("status") == "BLOCKED",
            f"P-REQUIREMENT status={_task(final, 'P-REQUIREMENT').get('status')!r} after terminate",
        )
        _assert(not _tickets_for(final, "P-REQUIREMENT"), "terminate dispatched P-REQUIREMENT")
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "terminate wrote requirement.md",
        )
        _assert(final.get("queue") == [], f"failed queue={final.get('queue')!r}")
        _assert(final.get("running") == [], f"failed running={final.get('running')!r}")
        _assert(_iso_ok(final.get("failed_at")), f"state.failed_at={final.get('failed_at')!r}")
        _assert(
            not (run_dir / "evaluations" / "eval-0002").exists(),
            "terminate started another round",
        )
        _assert(not (run_dir / "targets" / "proposal-0001-r2.md").exists(), "terminate wrote r2")
        _assert(
            not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
            "terminate wrote acceptance",
        )

        events, grouped = _check_events_common(run_dir, terminal="failed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, f"human events={len(human_events)}")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="terminate",
            reason=reason,
            command_file=command_name,
        )
        terminal_events = grouped.get("evaluation_terminated", [])
        _assert(len(terminal_events) == 1, f"evaluation_terminated count={len(terminal_events)}")
        _assert(
            terminal_events[0].get("evaluation_id") == "eval-0001"
            and terminal_events[0].get("human_decision_id") == "hd-0001"
            and terminal_events[0].get("reason") == reason,
            f"evaluation_terminated fields={terminal_events[0]!r}",
        )
        failed_events = grouped["run_failed"]
        _assert(
            failed_events[0].get("phase") == "human_terminate"
            and failed_events[0].get("reason") == reason,
            f"run_failed fields={failed_events[0]!r}",
        )
        status_events = grouped.get("run_status_changed", [])
        _assert(
            any(event.get("to") == "failed" for event in status_events),
            f"missing run_status_changed to failed: {status_events!r}",
        )
        ordered = [
            _event_position(events, item)
            for item in (human_events[0], terminal_events[0], failed_events[0])
        ]
        _assert(ordered == sorted(ordered), "terminate human/terminated/run_failed order broken")
        _assert(
            not grouped.get("evaluation_acceptance_recorded"), "terminate emitted acceptance event"
        )
        _assert(
            not grouped.get("evaluation_author_revised"),
            "terminate emitted author revision event",
        )
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            len(decision_events) == 1 and decision_events[0].get("outcome") == "needs_human",
            f"terminate changed automatic decision events: {decision_events!r}",
        )
        _assert(not grouped.get("run_completed"), "terminate emitted run_completed")
        after_seal = _snapshot(run_dir)
        time.sleep(0.2)
        _assert(after_seal == _snapshot(run_dir), "terminate wrote files after seal")
    print("OK #46 scenario D terminate_flow")


def _wait_execution_failed(scenario: Scenario, run_dir: Path) -> dict[str, Any]:
    def ready(state: dict[str, Any]) -> bool:
        if state.get("status") != "needs_human":
            return False
        ev = state.get("evaluation")
        if not isinstance(ev, dict) or ev.get("status") != "execution_failed":
            return False
        waiting = ev.get("waiting_human")
        if not isinstance(waiting, dict) or waiting.get("reason") != "execution_failed":
            return False
        tasks = state.get("tasks") or []
        task = next(
            (item for item in tasks if isinstance(item, dict) and item.get("id") == "P-EVALUATION"),
            None,
        )
        return (
            isinstance(task, dict)
            and task.get("status") == "NEEDS_HUMAN"
            and task.get("evaluation_waiting") == "execution_failed"
            and task.get("evaluation_terminated") is False
            and task.get("evaluation_acceptance_id") is None
        )

    return _wait_state(
        scenario,
        ready,
        30,
        f"{scenario.name}: never reached execution_failed waiting",
    )


def _assert_execution_failed_state(state: Mapping[str, Any], run_dir: Path) -> None:
    ev = _check_state_evaluation_shape(state)
    _assert(ev["status"] == "execution_failed", f"evaluation status={ev['status']!r}")
    _assert(ev["waiting_human"]["reason"] == "execution_failed", f"waiting={ev['waiting_human']!r}")
    _assert(ev["waiting_human"]["decision_id"] is None, "execution_failed waiting has decision_id")
    _assert(ev["waiting_human"]["evaluation_id"] == "eval-0001", "execution_failed waiting eval id")
    _assert(ev["waiting_human"]["round_no"] == 1, "execution_failed waiting round_no")
    _assert(ev["waiting_human"]["proposal_revision_id"] == "proposal-0001-r1", "waiting revision")
    _assert(ev["revisions_used"] == 0, f"execution_failed revisions_used={ev['revisions_used']!r}")
    _assert(ev["max_revisions"] == 2, f"execution_failed max_revisions={ev['max_revisions']!r}")
    _assert(ev["current_acceptance_id"] is None, "execution_failed acceptance pointer")
    _assert(ev["last_decision_id"] is None, "execution_failed last_decision_id")
    _assert(
        ev["human_decision_ids"] == [], f"execution_failed human ids={ev['human_decision_ids']!r}"
    )
    task = _task(state, "P-EVALUATION")
    _check_peval_task(
        task, status="NEEDS_HUMAN", waiting="execution_failed", acceptance=None, terminated=False
    )
    _assert(task.get("attempt") == 3, f"P-EVALUATION attempt={task.get('attempt')!r}")
    attempts = task.get("attempts") or []
    _assert(
        [item.get("outcome") for item in attempts]
        == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
        f"P-EVALUATION attempts={[item.get('outcome') for item in attempts]!r}",
    )
    _assert(
        [item.get("attempt_no") for item in attempts] == [1, 2, 3],
        f"P-EVALUATION attempt numbers={[item.get('attempt_no') for item in attempts]!r}",
    )
    eval_dir = run_dir / "evaluations" / "eval-0001"
    _assert(not (eval_dir / "decision.json").exists(), "execution_failed wrote decision.json")
    _assert(not (eval_dir / "evaluation.md").exists(), "execution_failed wrote evaluation.md")
    _assert(
        not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
        "execution_failed wrote acceptance",
    )
    _assert(
        _task(state, "P-REQUIREMENT").get("status") != "DONE",
        "downstream DONE after execution_failed",
    )
    _assert(
        not _tickets_for(state, "P-REQUIREMENT"), "downstream dispatched after execution_failed"
    )
    _assert(
        not (run_dir / "artifacts" / "requirement.md").exists(),
        "requirement.md after execution_failed",
    )
    _check_manifest(run_dir, sealed=False)


def _scenario_exec_terminate_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "exec_terminate", "exec_fail_term") as scenario:
        run_dir = scenario.wait_run_dir()
        state = _wait_execution_failed(scenario, run_dir)
        _assert_execution_failed_state(state, run_dir)
        _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=[],
            render_human_decisions=None,
        )
        events = _events(run_dir)
        grouped = _by_name(events)
        _assert(
            len(grouped.get("evaluation_round_started", [])) == 1,
            f"round_started events={len(grouped.get('evaluation_round_started', []))}",
        )
        _assert(
            sorted(event.get("seat") for event in grouped.get("evaluation_review_completed", []))
            == ["feasibility", "requirement"],
            f"review_completed events={grouped.get('evaluation_review_completed', [])!r}",
        )
        _assert(
            not grouped.get("evaluation_decision_recorded"),
            "execution_failed emitted decision event",
        )
        _assert(
            not grouped.get("evaluation_acceptance_recorded"),
            "execution_failed emitted acceptance event",
        )
        peval_outcomes = [
            event.get("outcome")
            for event in grouped.get("outcome_derived", [])
            if event.get("task_id") == "P-EVALUATION"
        ]
        _assert(
            peval_outcomes.count("PASS") == 2 and peval_outcomes.count("FAIL_CONTRACT") >= 3,
            f"unexpected P-EVALUATION outcome_derived events: {peval_outcomes!r}",
        )
        _assert(
            len(
                [
                    event
                    for event in grouped.get("retry_scheduled", [])
                    if event.get("task_id") == "P-EVALUATION"
                ]
            )
            == 2,
            "expected 2 retry_scheduled events before exhaustion",
        )
        old_tickets = _tickets_for(state, "P-EVALUATION")
        _assert(len(old_tickets) == 5, f"execution_failed tickets={len(old_tickets)}")
        before_eval = {
            key: value
            for key, value in _snapshot(run_dir).items()
            if key.startswith(("targets/", "evaluations/"))
        }

        reason = "技术执行失败后人工终止"
        command_name = _name(1)
        _submit_control(scenario, command_name, _cmd("eval-0001", "terminate", reason, []))
        final = _wait_state(
            scenario,
            lambda value: value.get("status") == "failed",
            20,
            "exec_terminate: run did not become failed",
        )
        sealed = _wait(
            lambda: _manifest(run_dir).get("sealed_at"),
            10,
            "exec_terminate: manifest not sealed",
            resident=scenario.resident,
            detail=scenario.detail,
        )
        scenario.finish_process()
        _assert(_iso_ok(sealed), "exec_terminate sealed_at invalid")
        for key, value in before_eval.items():
            path = run_dir / key
            _assert(
                path.is_file() and path.read_bytes() == value,
                f"exec terminate changed history {key}",
            )
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "decision.json").exists(),
            "exec terminate created decision.json",
        )
        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=[],
            render_human_decisions=None,
        )
        _assert(list(final_info["human_decisions"]) == ["hd-0001"], "exec terminate hd mismatch")
        hd = final_info["human_decisions"]["hd-0001"][1]
        _assert(hd["decision"] == "terminate", f"hd decision={hd['decision']!r}")
        _assert(
            hd["extra_revisions"] == 0 and hd["waivers"] == [] and hd["conditions"] == [],
            "hd fields mismatch",
        )
        _assert(hd["required_changes"] == [], f"hd required_changes={hd['required_changes']!r}")
        _assert(
            hd["automation_decision_id"] is None, f"hd automation={hd['automation_decision_id']!r}"
        )
        _assert(
            hd["proposal_revision_id"] == "proposal-0001-r1", "exec terminate hd revision mismatch"
        )
        _assert(
            hd["proposal_hash"]
            == content_hash(
                (run_dir / "targets" / "proposal-0001-r1.md").read_text(encoding="utf-8")
            ),
            "exec terminate hd hash mismatch",
        )
        _assert(hd["round_no"] == 1, f"hd round_no={hd['round_no']!r}")
        _assert(hd["command_file"] == command_name, "exec terminate hd command_file mismatch")
        ev = _check_state_evaluation_shape(final)
        _assert(ev["status"] == "terminated", f"evaluation status={ev['status']!r}")
        _assert(
            ev["waiting_human"] is None and ev["current_acceptance_id"] is None,
            "exec terminate pointers",
        )
        _assert(ev["human_decision_ids"] == ["hd-0001"], f"human ids={ev['human_decision_ids']!r}")
        _check_peval_task(
            _task(final, "P-EVALUATION"),
            status="FAILED",
            waiting=None,
            acceptance=None,
            terminated=True,
        )
        _assert(
            _task(final, "P-REQUIREMENT").get("status") == "BLOCKED",
            f"P-REQUIREMENT status={_task(final, 'P-REQUIREMENT').get('status')!r}",
        )
        _assert(
            final.get("queue") == [] and final.get("running") == [],
            "exec terminate queue/running nonempty",
        )
        _assert(_iso_ok(final.get("failed_at")), "exec terminate failed_at invalid")
        events, grouped = _check_events_common(run_dir, terminal="failed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, "exec terminate human event count")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="terminate",
            reason=reason,
            command_file=command_name,
        )
        terminated = grouped.get("evaluation_terminated", [])
        _assert(len(terminated) == 1, "exec terminate evaluation_terminated count")
        _assert(
            terminated[0].get("evaluation_id") == "eval-0001"
            and terminated[0].get("human_decision_id") == "hd-0001",
            f"evaluation_terminated={terminated[0]!r}",
        )
        _assert(
            not grouped.get("evaluation_decision_recorded"), "exec terminate emitted decision event"
        )
        _assert(
            not grouped.get("evaluation_acceptance_recorded"),
            "exec terminate emitted acceptance event",
        )
        _assert(not grouped.get("run_completed"), "exec terminate emitted run_completed")
        _assert(
            grouped["run_failed"][0].get("phase") == "human_terminate",
            "exec terminate run_failed phase",
        )
        _assert(
            not any(event.get("event") == "run_completed" for event in events),
            "run_completed present",
        )
        # Attempt/ticket history retained (old failed tickets are not dropped).
        _assert(
            len(_tickets_for(final, "P-EVALUATION")) >= len(old_tickets),
            "exec terminate dropped old tickets",
        )
    print("OK #46 scenario E exec_terminate_flow")


def _scenario_retry_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "retry", "exec_fail") as scenario:
        run_dir = scenario.wait_run_dir()
        state = _wait_execution_failed(scenario, run_dir)
        _assert_execution_failed_state(state, run_dir)
        _copy_fixture(run_dir, root / "fixtures" / "exec_failed")
        _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=[],
            render_human_decisions=None,
        )
        r1_bytes = (run_dir / "targets" / "proposal-0001-r1.md").read_bytes()
        request1_bytes = (run_dir / "evaluations" / "eval-0001" / "request.json").read_bytes()

        _submit_rejected(
            scenario,
            _name(601),
            _cmd("eval-0001", "accept", "执行失败不能接受", ["条件"]),
            "EVALUATION_INCOMPLETE",
        )
        _submit_rejected(
            scenario,
            _name(602),
            _cmd("eval-0001", "accept", "执行失败且无条件", []),
            "EVALUATION_INCOMPLETE",
        )
        _submit_rejected(
            scenario,
            _name(603),
            _cmd("eval-0001", "request_revision", "执行失败不能退回修改", ["条件"]),
            "EVALUATION_INCOMPLETE",
        )

        retry_name = _name(604)
        old_accept_text = json.dumps(
            _cmd("eval-0001", "accept", "先被拒绝的接受", ["条件"]), ensure_ascii=False
        )
        _place_control(run_dir, retry_name, old_accept_text)
        _wait_rejected(scenario, retry_name, old_accept_text, "EVALUATION_INCOMPLETE")

        # Fix delivery and make the next delivery review park until released.
        (scenario.signals / "fix_delivery").write_text("1", encoding="utf-8")
        (scenario.signals / "arm_block").write_text("1", encoding="utf-8")
        retry_reason = "技术失败后人工要求重试评价"
        payload = _cmd("eval-0001", "retry_evaluation", retry_reason, [], operator="offline-human")
        _place_control(run_dir, retry_name, json.dumps(payload, ensure_ascii=False))
        _wait_done(scenario, retry_name)
        _assert(
            (run_dir / "control" / "rejected" / retry_name).read_text(encoding="utf-8")
            == old_accept_text,
            "rejected retry filename overwritten",
        )
        _wait(
            lambda: (scenario.signals / "delivery_blocked").is_file(),
            20,
            "retry: delivery review after retry was not dispatched",
            resident=scenario.resident,
            detail=scenario.detail,
        )
        mid_state = _state(run_dir)
        _assert(
            mid_state.get("status") == "running", f"retry run status={mid_state.get('status')!r}"
        )
        task = _task(mid_state, "P-EVALUATION")
        _check_peval_task(task, status="READY", waiting=None, acceptance=None, terminated=False)
        _assert(
            task.get("attempt") == 0,
            f"retry did not reset task.attempt to 0: {task.get('attempt')!r}",
        )
        old_attempts = task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in old_attempts] == ["FAIL_CONTRACT"] * 3,
            f"retry lost attempts history: {[a.get('outcome') for a in old_attempts]!r}",
        )
        ev = _check_state_evaluation_shape(mid_state)
        _assert(ev["status"] == "running", f"evaluation status={ev['status']!r}")
        _assert(
            ev["waiting_human"] is None,
            f"retry did not clear waiting_human: {ev['waiting_human']!r}",
        )
        _assert(ev["current_acceptance_id"] is None, "retry set acceptance pointer")
        _assert(
            ev["human_decision_ids"] == ["hd-0001"], f"retry human ids={ev['human_decision_ids']!r}"
        )
        _assert(
            ev["budget_adjustments"] == [],
            f"retry altered budget adjustments: {ev['budget_adjustments']!r}",
        )
        _assert(ev["revisions_used"] == 0, f"retry changed revisions_used={ev['revisions_used']!r}")
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "decision.json").exists(),
            "retry wrote decision",
        )
        _assert(
            not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
            "retry wrote acceptance",
        )
        hd_path, hd = _all_human_decisions(run_dir)["hd-0001"]
        _assert(hd["decision"] == "retry_evaluation", f"hd decision={hd['decision']!r}")
        _assert(hd["reason"] == retry_reason, f"hd reason={hd['reason']!r}")
        _assert(hd["required_changes"] == [], f"hd required_changes={hd['required_changes']!r}")
        _assert(hd["extra_revisions"] == 0, f"hd extra_revisions={hd['extra_revisions']!r}")
        _assert(hd["waivers"] == [] and hd["conditions"] == [], "retry hd waivers/conditions")
        _assert(
            hd["automation_decision_id"] is None,
            f"retry hd automation={hd['automation_decision_id']!r}",
        )
        _assert(
            hd["proposal_revision_id"] == "proposal-0001-r1",
            f"retry hd revision={hd['proposal_revision_id']!r}",
        )
        _assert(
            hd["proposal_hash"] == content_hash(r1_bytes.decode("utf-8")),
            "retry hd proposal_hash mismatch",
        )
        _assert(hd["round_no"] == 1, f"retry hd round_no={hd['round_no']!r}")
        _assert(hd["command_file"] == retry_name, f"retry hd command_file={hd['command_file']!r}")
        _assert(_iso_ok(hd["created_at"]), "retry hd created_at invalid")
        _check_human_decision_md(hd_path.with_suffix(".md"), hd)
        hd_bytes = hd_path.read_bytes()

        # A command submitted while the delivery ticket is RUNNING must reject TASK_RUNNING.
        running_name = _name(605)
        running_text = json.dumps(
            _cmd("eval-0001", "terminate", "不应在票运行时终止", []), ensure_ascii=False
        )
        _write_text_atomic(run_dir / "control" / running_name, running_text)
        (scenario.signals / "release_delivery").write_text("1", encoding="utf-8")
        _wait_rejected(scenario, running_name, running_text, "TASK_RUNNING", check_unchanged=False)
        final = _wait_state(
            scenario,
            lambda value: (
                value.get("status") == "completed"
                and (run_dir / "acceptances" / "acceptance-0001.json").is_file()
            ),
            45,
            "retry: run did not complete after delivery retry",
        )
        scenario.finish_process()

        _assert(hd_path.read_bytes() == hd_bytes, "hd-0001 changed during retry completion")
        _assert(
            r1_bytes == (run_dir / "targets" / "proposal-0001-r1.md").read_bytes(),
            "retry changed r1 snapshot",
        )
        _assert(
            request1_bytes == (run_dir / "evaluations" / "eval-0001" / "request.json").read_bytes(),
            "retry rewrote request.json",
        )
        _assert(
            not (run_dir / "targets" / "proposal-0001-r2.md").exists(), "retry created r2 snapshot"
        )
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "author-response.json").exists(),
            "retry created author response",
        )
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "revision-request.json").exists(),
            "retry created revision request",
        )
        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions={"eval-0001": [hd]},
        )
        _assert(list(final_info["human_decisions"]) == ["hd-0001"], "retry extra human decisions")
        _assert(final_info["human_decisions"]["hd-0001"][1] == hd, "retry hd content changed")
        decision = final_info["decisions"]["eval-0001"]
        _assert(decision["outcome"] == "pass", f"retry decision outcome={decision['outcome']!r}")
        _assert(
            decision["rule_id"] == "R4" and decision["reason_codes"] == ["PASS_NO_OPEN_BLOCKING"],
            "retry rule mismatch",
        )
        _assert(
            decision["budget"]
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"retry decision budget={decision['budget']!r}",
        )
        _assert(
            decision["open_blocking_finding_ids"] == [] and decision["advisory_finding_ids"] == [],
            "retry decision findings",
        )
        _assert(
            decision["target"]
            == {
                "proposal_revision_id": "proposal-0001-r1",
                "content_hash": content_hash(r1_bytes.decode("utf-8")),
            },
            f"retry decision target={decision['target']!r}",
        )
        acc = final_info["acceptances"]["acceptance-0001"]
        _assert(
            acc["acceptance_kind"] == "auto", f"retry acceptance_kind={acc['acceptance_kind']!r}"
        )
        _assert(
            acc["evaluation_id"] == "eval-0001" and acc["decision_id"] == "evaldec-0001",
            "retry acceptance ids",
        )
        _assert(acc["proposal_revision_id"] == "proposal-0001-r1", "retry acceptance revision")
        _assert(acc["proposal_hash"] == decision["target"]["content_hash"], "retry acceptance hash")
        _assert(acc["human_decision_id"] is None, "retry acceptance human id")
        _assert(
            acc["waived_blocking_findings"] == [] and acc["conditions"] == [],
            "retry acceptance waivers/conditions",
        )
        _assert(acc["advisory_findings"] == [], "retry acceptance advisories")

        ev = _check_state_evaluation_shape(final)
        _assert(ev["status"] == "accepted", f"final evaluation status={ev['status']!r}")
        _assert(ev["current_acceptance_id"] == "acceptance-0001", "final acceptance pointer")
        _assert(ev["current_evaluation_id"] == "eval-0001", "final current evaluation id")
        _assert(ev["current_round"] == 1, f"final current round={ev['current_round']!r}")
        _assert(ev["current_proposal_revision_id"] == "proposal-0001-r1", "final revision")
        _assert(ev["current_proposal_hash"] == decision["target"]["content_hash"], "final hash")
        _assert(ev["revisions_used"] == 0 and ev["max_revisions"] == 2, "final budget fields")
        _assert(ev["last_decision_id"] == "evaldec-0001", "final last decision")
        _assert(ev["waiting_human"] is None, "final waiting human")
        _assert(
            ev["human_decision_ids"] == ["hd-0001"], f"final human ids={ev['human_decision_ids']!r}"
        )
        _assert(ev["budget_adjustments"] == [], "final budget adjustments")

        task = _task(final, "P-EVALUATION")
        _check_peval_task(
            task, status="DONE", waiting=None, acceptance="acceptance-0001", terminated=False
        )
        attempts = task.get("attempts") or []
        _assert(
            [item.get("attempt_no") for item in attempts] == [1, 2, 3, 4],
            f"final attempts numbers={[item.get('attempt_no') for item in attempts]!r}",
        )
        _assert(
            [item.get("outcome") for item in attempts]
            == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"final attempts outcomes={[item.get('outcome') for item in attempts]!r}",
        )
        _assert(task.get("attempt") == 1, f"final task attempt={task.get('attempt')!r}")
        eval_tickets = _tickets_for(final, "P-EVALUATION")
        _assert(
            len(eval_tickets) == 6,
            f"expected 6 P-EVALUATION tickets, got {len(eval_tickets)}: {[t.get('id') for t in eval_tickets]!r}",
        )
        new_tickets = [ticket for ticket in eval_tickets if ticket.get("attempt_no") == 4]
        _assert(
            len(new_tickets) == 1
            and new_tickets[0].get("id") == "P-EVALUATION-a4-eval-0001-delivery-try1"
            and new_tickets[0].get("status") == "DONE",
            f"retry new ticket={new_tickets!r}",
        )
        old_tickets = [ticket for ticket in eval_tickets if ticket.get("attempt_no") in {1, 2, 3}]
        _assert(len(old_tickets) == 5, f"old ticket count={len(old_tickets)}")
        _assert(
            len([ticket for ticket in old_tickets if ticket.get("status") == "FAILED"]) >= 2,
            f"old failed tickets altered: {[(t.get('id'), t.get('status')) for t in old_tickets]!r}",
        )

        records = _planner_records(scenario.work, scenario.resident.log)
        review_records = [r for r in records if r.get("response_kind") == "evaluation_review"]
        seat_counts = {
            seat: sum(1 for r in review_records if r.get("seat") == seat) for seat in SEATS
        }
        _assert(
            seat_counts == {"requirement": 1, "feasibility": 1, "delivery": 4},
            f"retry review call counts={seat_counts!r}",
        )
        _assert(
            not [r for r in records if r.get("response_kind") == "evaluation_revision"],
            "retry called author",
        )
        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="auto",
            human_decision_id=None,
            revision_id="proposal-0001-r1",
            proposal_hash=decision["target"]["content_hash"],
            conditions=[],
            snapshot_marker="代码内置固定模板",
        )

        events, grouped = _check_events_common(run_dir, terminal="completed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, f"retry human events={len(human_events)}")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="retry_evaluation",
            reason=retry_reason,
            command_file=retry_name,
        )
        _assert(
            len(grouped.get("evaluation_round_started", [])) == 1,
            "retry emitted extra round_started",
        )
        review_events = grouped.get("evaluation_review_completed", [])
        _assert(
            sorted((event.get("evaluation_id"), event.get("seat")) for event in review_events)
            == sorted(("eval-0001", seat) for seat in SEATS),
            f"retry review events={review_events!r}",
        )
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            len(decision_events) == 1 and decision_events[0].get("outcome") == "pass",
            f"retry decision events={decision_events!r}",
        )
        accept_events = grouped.get("evaluation_acceptance_recorded", [])
        _assert(len(accept_events) == 1, f"retry acceptance events={len(accept_events)}")
        _check_acceptance_event(accept_events[0], acc)
        _assert(not grouped.get("evaluation_author_revised"), "retry emitted author_revised")
        _assert(not grouped.get("evaluation_terminated"), "retry emitted evaluation_terminated")
        ordered = [
            _event_position(events, item)
            for item in (human_events[0], decision_events[0], accept_events[0])
        ]
        _assert(ordered == sorted(ordered), "retry human/decision/acceptance event order broken")
        _assert(
            any(event.get("to") == "running" for event in grouped.get("run_status_changed", [])),
            "retry did not resume running",
        )
        rejected_reason = _read_json(
            run_dir / "control" / "rejected" / f"{running_name[:-5]}.reason.json",
            "running command reason",
        )
        _assert(
            rejected_reason.get("code") == "TASK_RUNNING", f"running rejection={rejected_reason!r}"
        )
        _assert(
            not (run_dir / "control" / "done" / running_name).exists(),
            "TASK_RUNNING command unexpectedly in done",
        )
    print("OK #46 scenario F retry_flow")


def _scenario_human_accept_flow(root: Path, driver: Path) -> None:
    """accept with an empty open-blocking list -> acceptance_kind ``human``."""
    with Scenario(root, driver, "human_accept", "owner") as scenario:
        run_dir = scenario.wait_run_dir()
        _assert_owner_round1_waiting(scenario, run_dir)
        decision_path = run_dir / "evaluations" / "eval-0001" / "decision.json"
        decision = _read_json(decision_path, "decision.json")
        decision["open_blocking_finding_ids"] = []
        validate_record("decision", decision)
        _write_json_atomic(decision_path, decision)
        modified_bytes = decision_path.read_bytes()
        reason = "无开放阻断项的人工接受"
        command_name = _name(700)
        payload = _cmd("eval-0001", "accept", reason, [])
        _submit_done(scenario, command_name, payload)
        final = _wait_state(
            scenario,
            lambda state: (
                state.get("status") == "completed"
                and (run_dir / "acceptances" / "acceptance-0001.json").is_file()
            ),
            40,
            "human_accept: run did not complete",
        )
        scenario.finish_process()
        _assert(decision_path.read_bytes() == modified_bytes, "human_accept modified decision.json")
        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=[1],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions=None,
        )
        _assert(list(final_info["human_decisions"]) == ["hd-0001"], "human_accept hd mismatch")
        _, hd = final_info["human_decisions"]["hd-0001"]
        _assert(hd["decision"] == "accept" and hd["reason"] == reason, f"hd={hd!r}")
        _assert(
            hd["required_changes"] == [] and hd["conditions"] == [], "human_accept hd conditions"
        )
        _assert(hd["extra_revisions"] == 0, "human_accept hd extra_revisions")
        _assert(hd["waivers"] == [], f"human_accept hd waivers={hd['waivers']!r}")
        _assert(hd["automation_decision_id"] == "evaldec-0001", "human_accept automation id")
        _assert(hd["command_file"] == command_name, "human_accept command_file")
        _check_human_decision_md(
            run_dir / "evaluations" / "eval-0001" / "human-decisions" / "hd-0001.md", hd
        )
        acc = final_info["acceptances"]["acceptance-0001"]
        _assert(acc["acceptance_kind"] == "human", f"acceptance_kind={acc['acceptance_kind']!r}")
        _assert(acc["human_decision_id"] == "hd-0001", "human_accept acceptance human id")
        _assert(
            acc["waived_blocking_findings"] == [],
            f"human_accept waived={acc['waived_blocking_findings']!r}",
        )
        _assert(acc["conditions"] == [], f"human_accept conditions={acc['conditions']!r}")
        _assert(
            acc["evaluation_id"] == "eval-0001" and acc["decision_id"] == "evaldec-0001",
            "human_accept ids",
        )
        _assert(acc["proposal_revision_id"] == "proposal-0001-r1", "human_accept revision")
        _assert(
            acc["proposal_hash"]
            == content_hash(
                (run_dir / "targets" / "proposal-0001-r1.md").read_text(encoding="utf-8")
            ),
            "human_accept proposal hash",
        )
        _assert(
            len(acc["advisory_findings"]) == 1
            and acc["advisory_findings"][0]["finding_id"] == "eval-0001/requirement/F01",
            f"human_accept advisories={acc['advisory_findings']!r}",
        )
        ev = _check_state_evaluation_shape(final)
        _assert(
            ev["status"] == "accepted" and ev["waiting_human"] is None,
            "human_accept state evaluation",
        )
        _assert(ev["current_acceptance_id"] == "acceptance-0001", "human_accept current acceptance")
        _assert(ev["human_decision_ids"] == ["hd-0001"], "human_accept human ids")
        _assert(ev["budget_adjustments"] == [], "human_accept budget adjustments")
        _check_peval_task(
            _task(final, "P-EVALUATION"),
            status="DONE",
            waiting=None,
            acceptance="acceptance-0001",
            terminated=False,
        )
        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="human",
            human_decision_id="hd-0001",
            revision_id="proposal-0001-r1",
            proposal_hash=acc["proposal_hash"],
            conditions=[],
            snapshot_marker="代码内置固定模板",
        )
        events, grouped = _check_events_common(run_dir, terminal="completed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 1, "human_accept human events")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="accept",
            reason=reason,
            command_file=command_name,
        )
        accept_events = grouped.get("evaluation_acceptance_recorded", [])
        _assert(len(accept_events) == 1, "human_accept acceptance events")
        _check_acceptance_event(accept_events[0], acc)
        _assert(
            _event_position(events, human_events[0]) < _event_position(events, accept_events[0]),
            "human_accept event order",
        )
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            len(decision_events) == 1 and decision_events[0].get("outcome") == "needs_human",
            "human_accept changed decision event",
        )
        _assert(not grouped.get("evaluation_terminated"), "human_accept emitted terminated event")
    print("OK #46 scenario G human_accept_flow")


def _scenario_two_rounds_flow(root: Path, driver: Path) -> None:
    with Scenario(root, driver, "two_rounds", "owner_twice") as scenario:
        run_dir = scenario.wait_run_dir()
        _, round1_info = _assert_owner_round1_waiting(scenario, run_dir)
        hd1_name = _name(800)
        reason1 = "先追加一次修订"
        changes1 = ["第一轮人工追加修改要求"]
        _submit_done(scenario, hd1_name, _cmd("eval-0001", "request_revision", reason1, changes1))
        waiting2 = _wait_state(
            scenario,
            lambda state: (
                state.get("status") == "needs_human"
                and state.get("evaluation", {}).get("waiting_human", {}).get("evaluation_id")
                == "eval-0002"
                and state.get("evaluation", {}).get("waiting_human", {}).get("decision_id")
                == "evaldec-0002"
                and (run_dir / "evaluations" / "eval-0002" / "decision.json").is_file()
                and _task(state, "P-EVALUATION").get("status") == "NEEDS_HUMAN"
            ),
            40,
            "two_rounds: round 2 did not reach needs_human",
        )
        mid_hds = _all_human_decisions(run_dir)
        _assert(list(mid_hds) == ["hd-0001"], f"two_rounds mid human decisions={list(mid_hds)!r}")
        hd1_path, hd1 = mid_hds["hd-0001"]
        _assert(
            hd1_path.parent.parent.name == "eval-0001", f"hd-0001 in wrong eval dir: {hd1_path}"
        )
        hd1_bytes = hd1_path.read_bytes()
        hd1_md_bytes = hd1_path.with_suffix(".md").read_bytes()
        mid_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002"],
            expected_targets=[1, 2],
            expected_acceptances=[],
            render_human_decisions={"eval-0001": [], "eval-0002": [hd1]},
        )
        _assert(
            not (run_dir / "evaluations" / "eval-0002" / "human-decisions").exists(),
            "hd-0001 leaked into eval-0002",
        )
        decision2 = mid_info["decisions"]["eval-0002"]
        r2_hash = mid_info["requests"]["eval-0002"]["proposal"]["content_hash"]
        _assert(decision2["outcome"] == "needs_human", f"round2 outcome={decision2['outcome']!r}")
        _assert(
            decision2["rule_id"] == "R2" and decision2["reason_codes"] == ["HUMAN_OWNER_DECISION"],
            "round2 rule",
        )
        _assert(
            decision2["open_blocking_finding_ids"] == ["eval-0002/delivery/F01"],
            f"round2 open ids={decision2['open_blocking_finding_ids']!r}",
        )
        _assert(
            decision2["advisory_finding_ids"] == [],
            f"round2 advisory={decision2['advisory_finding_ids']!r}",
        )
        _assert(
            decision2["budget"]
            == {"max_revisions": 3, "revisions_used": 1, "revisions_remaining": 2},
            f"round2 budget={decision2['budget']!r}",
        )
        _assert(
            [
                (item["finding_id"], item["resolution"], item["closed"])
                for item in decision2["prior_finding_results"]
            ]
            == [
                ("eval-0001/feasibility/F01", "resolved", True),
                ("eval-0001/delivery/F01", "resolved", True),
            ],
            f"round2 prior results={decision2['prior_finding_results']!r}",
        )
        request2 = mid_info["requests"]["eval-0002"]
        _assert(
            request2["round_no"] == 2 and request2["revisions_used"] == 1, "round2 request fields"
        )
        _assert(
            [item["id"] for item in request2["prior_blocking_findings"]]
            == round1_info["decisions"]["eval-0001"]["open_blocking_finding_ids"],
            "round2 prior findings mismatch",
        )
        _assert(request2["author_response"] is not None, "round2 request lacks author response")
        _assert(
            request2["author_response"]["human_decision_id"] == "hd-0001",
            "round2 author human_decision_id",
        )
        ev2 = _check_state_evaluation_shape(waiting2)
        _assert(ev2["status"] == "waiting_human", "round2 state evaluation status")
        waiting = ev2["waiting_human"]
        _assert(
            waiting["evaluation_id"] == "eval-0002"
            and waiting["round_no"] == 2
            and waiting["reason"] == "needs_human"
            and waiting["decision_id"] == "evaldec-0002"
            and waiting["proposal_revision_id"] == "proposal-0001-r2"
            and waiting["proposal_hash"] == r2_hash,
            f"round2 waiting_human={waiting!r}",
        )
        _assert(
            ev2["current_round"] == 2 and ev2["current_evaluation_id"] == "eval-0002",
            "round2 pointers",
        )
        _assert(
            ev2["current_proposal_revision_id"] == "proposal-0001-r2", "round2 current revision"
        )
        _assert(ev2["current_proposal_hash"] == r2_hash, "round2 current hash")
        _assert(
            ev2["human_decision_ids"] == ["hd-0001"],
            f"round2 human ids={ev2['human_decision_ids']!r}",
        )
        task2 = _task(waiting2, "P-EVALUATION")
        _check_peval_task(
            task2, status="NEEDS_HUMAN", waiting="needs_human", acceptance=None, terminated=False
        )
        _assert(
            [attempt.get("outcome") for attempt in task2.get("attempts") or []]
            == ["NEEDS_HUMAN", "NEEDS_HUMAN"],
            f"round2 attempts={[a.get('outcome') for a in task2.get('attempts') or []]!r}",
        )
        mid_events = _by_name(_events(run_dir))
        _assert(
            len(mid_events.get("evaluation_human_decision_recorded", [])) == 1,
            "mid human event count",
        )
        _assert(
            not mid_events.get("evaluation_acceptance_recorded"), "mid acceptance event present"
        )
        _assert(not mid_events.get("evaluation_terminated"), "mid terminated event present")
        _assert(
            [
                event.get("evaluation_id")
                for event in mid_events.get("evaluation_decision_recorded", [])
            ]
            == ["eval-0001", "eval-0002"],
            "mid decision events mismatch",
        )

        hd2_name = _name(801)
        reason2 = "第二轮人工接受带风险"
        changes2 = ["第二轮接受条件"]
        _submit_done(scenario, hd2_name, _cmd("eval-0002", "accept", reason2, changes2))
        final = _wait_state(
            scenario,
            lambda state: (
                state.get("status") == "completed"
                and (run_dir / "acceptances" / "acceptance-0001.json").is_file()
            ),
            40,
            "two_rounds: run did not complete after round2 accept",
        )
        scenario.finish_process()
        _assert(hd1_path.read_bytes() == hd1_bytes, "hd-0001 json changed after hd-0002")
        _assert(
            hd1_path.with_suffix(".md").read_bytes() == hd1_md_bytes,
            "hd-0001 md changed after hd-0002",
        )
        final_info = _check_history(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002"],
            expected_targets=[1, 2],
            expected_acceptances=["acceptance-0001"],
            render_human_decisions={"eval-0001": [], "eval-0002": [hd1]},
        )
        hds = final_info["human_decisions"]
        _assert(list(hds) == ["hd-0001", "hd-0002"], f"final hd ids={list(hds)!r}")
        hd2_path, hd2 = hds["hd-0002"]
        _assert(
            hd2_path.parent.parent.name == "eval-0002", f"hd-0002 in wrong eval dir: {hd2_path}"
        )
        _assert(
            not (
                run_dir / "evaluations" / "eval-0002" / "human-decisions" / "hd-0001.json"
            ).exists(),
            "eval-0002 reused hd-0001",
        )
        _assert(hd2["decision"] == "accept", f"hd2 decision={hd2['decision']!r}")
        _assert(hd2["reason"] == reason2, f"hd2 reason={hd2['reason']!r}")
        _assert(
            hd2["required_changes"] == changes2, f"hd2 required_changes={hd2['required_changes']!r}"
        )
        _assert(hd2["extra_revisions"] == 0, "hd2 extra_revisions")
        _assert(hd2["conditions"] == changes2, f"hd2 conditions={hd2['conditions']!r}")
        _assert(
            hd2["waivers"]
            and [w["finding_id"] for w in hd2["waivers"]] == ["eval-0002/delivery/F01"],
            f"hd2 waivers={hd2['waivers']!r}",
        )
        _assert(
            all(w["conditions"] == changes2 and w["reason"] == reason2 for w in hd2["waivers"]),
            f"hd2 waiver fields={hd2['waivers']!r}",
        )
        _assert(
            hd2["automation_decision_id"] == "evaldec-0002",
            f"hd2 automation={hd2['automation_decision_id']!r}",
        )
        _assert(hd2["command_file"] == hd2_name, "hd2 command_file")
        _assert(hd2["evaluation_id"] == "eval-0002" and hd2["round_no"] == 2, "hd2 binding")
        _assert(hd2["proposal_revision_id"] == "proposal-0001-r2", "hd2 revision")
        _assert(hd2["proposal_hash"] == r2_hash, "hd2 hash")
        _check_human_decision_md(hd2_path.with_suffix(".md"), hd2)

        acc = final_info["acceptances"]["acceptance-0001"]
        _assert(
            acc["acceptance_kind"] == "human_waiver",
            f"two_rounds acceptance_kind={acc['acceptance_kind']!r}",
        )
        _assert(
            acc["evaluation_id"] == "eval-0002" and acc["decision_id"] == "evaldec-0002",
            "two_rounds acceptance ids",
        )
        _assert(
            acc["human_decision_id"] == "hd-0002",
            f"two_rounds acceptance human={acc['human_decision_id']!r}",
        )
        _assert(
            acc["proposal_revision_id"] == "proposal-0001-r2" and acc["proposal_hash"] == r2_hash,
            "two_rounds acceptance rev",
        )
        _assert(acc["conditions"] == changes2, "two_rounds acceptance conditions")
        _assert_accept_record_waivers(
            acc,
            final_info,
            reason=reason2,
            required_changes=changes2,
            expected_open_ids=["eval-0002/delivery/F01"],
        )
        _assert(acc["advisory_findings"] == [], "two_rounds acceptance advisories")

        ev = _check_state_evaluation_shape(final)
        _assert(ev["status"] == "accepted" and ev["waiting_human"] is None, "two_rounds eval state")
        _assert(ev["current_acceptance_id"] == "acceptance-0001", "two_rounds acceptance pointer")
        _assert(
            ev["current_evaluation_id"] == "eval-0002" and ev["current_round"] == 2,
            "two_rounds pointers",
        )
        _assert(
            ev["current_proposal_revision_id"] == "proposal-0001-r2", "two_rounds current revision"
        )
        _assert(ev["current_proposal_hash"] == r2_hash, "two_rounds current hash")
        _assert(ev["revisions_used"] == 1 and ev["max_revisions"] == 2, "two_rounds revisions")
        _assert(ev["last_decision_id"] == "evaldec-0002", "two_rounds last decision")
        _assert(
            ev["human_decision_ids"] == ["hd-0001", "hd-0002"],
            f"two_rounds human ids={ev['human_decision_ids']!r}",
        )
        _assert(
            len(ev["budget_adjustments"]) == 1
            and ev["budget_adjustments"][0]["human_decision_id"] == "hd-0001"
            and ev["budget_adjustments"][0]["extra_revisions"] == 1,
            f"two_rounds budget_adjustments={ev['budget_adjustments']!r}",
        )
        task = _task(final, "P-EVALUATION")
        _check_peval_task(
            task, status="DONE", waiting=None, acceptance="acceptance-0001", terminated=False
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []]
            == ["NEEDS_HUMAN", "NEEDS_HUMAN"],
            f"two_rounds final attempts={[a.get('outcome') for a in task.get('attempts') or []]!r}",
        )
        _assert(task.get("attempt") == 2, f"two_rounds final task attempt={task.get('attempt')!r}")

        events, grouped = _check_events_common(run_dir, terminal="completed")
        human_events = grouped.get("evaluation_human_decision_recorded", [])
        _assert(len(human_events) == 2, f"two_rounds human events={len(human_events)}")
        _check_human_decision_event(
            human_events[0],
            human_decision_id="hd-0001",
            evaluation_id="eval-0001",
            decision="request_revision",
            reason=reason1,
            command_file=hd1_name,
        )
        _check_human_decision_event(
            human_events[1],
            human_decision_id="hd-0002",
            evaluation_id="eval-0002",
            decision="accept",
            reason=reason2,
            command_file=hd2_name,
        )
        decision_events = grouped.get("evaluation_decision_recorded", [])
        _assert(
            [(event.get("evaluation_id"), event.get("outcome")) for event in decision_events]
            == [("eval-0001", "needs_human"), ("eval-0002", "needs_human")],
            f"two_rounds decision events={decision_events!r}",
        )
        revised = grouped.get("evaluation_author_revised", [])
        _assert(
            len(revised) == 1 and revised[0].get("proposal_revision_id") == "proposal-0001-r2",
            f"two_rounds author_revised={revised!r}",
        )
        accept_events = grouped.get("evaluation_acceptance_recorded", [])
        _assert(len(accept_events) == 1, "two_rounds acceptance events")
        _check_acceptance_event(accept_events[0], acc)
        ordered = [
            _event_position(events, item)
            for item in (
                human_events[0],
                revised[0],
                decision_events[1],
                human_events[1],
                accept_events[0],
            )
        ]
        _assert(ordered == sorted(ordered), "two_rounds event ordering broken")
        _assert_requirement_prompt(
            scenario.work,
            acceptance_id="acceptance-0001",
            acceptance_kind="human_waiver",
            human_decision_id="hd-0002",
            revision_id="proposal-0001-r2",
            proposal_hash=r2_hash,
            conditions=changes2,
            snapshot_marker="修订说明（proposal-0001-r2）",
        )
        _assert(
            len(_records_for(scenario.work, response_kind="evaluation_revision")) == 1,
            "two_rounds author call count",
        )
    print("OK #46 scenario H two_rounds_flow")


def _fixture_case(
    root: Path,
    fixture: Path,
    case: str,
    *,
    mutate: Callable[[dict[str, Any], Path], None],
    payload: Mapping[str, Any],
    expected_code: str,
    name: str,
) -> None:
    work = root / "fixtures_cases" / case
    work.mkdir(parents=True, exist_ok=True)
    cfg = load_config(work / "missing.toml")
    orchestrator = Orchestrator(
        work / "runs",
        config=cfg,
        executor=PlanningExecutor(),
        probe=lambda ticket, run_dir: 0,
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
    )
    run_dir = orchestrator.start(f"46 synthetic fixture {case}")
    for dirname in ("targets", "evaluations", "acceptances", "artifacts"):
        src = fixture / dirname
        dst = run_dir / dirname
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        elif dst.exists():
            shutil.rmtree(dst)
    state = json.loads((fixture / "state.json").read_text(encoding="utf-8"))
    state["run_id"] = run_dir.name
    mutate(state, run_dir)
    _write_json_atomic(run_dir / "state.json", state)
    before = _snapshot(run_dir)
    text = json.dumps(payload, ensure_ascii=False)
    _write_text_atomic(run_dir / "control" / name, text)
    result = orchestrator.run_once()
    _assert(result is None, f"fixture {case}: run_once returned {result!r} instead of None")
    control = run_dir / "control"
    rejected = control / "rejected"
    _assert(
        not (control / name).exists()
        and (rejected / name).is_file()
        and (rejected / f"{name[:-5]}.reason.json").is_file(),
        f"fixture {case}: command not moved to rejected with reason",
    )
    _assert(
        (rejected / name).read_bytes() == text.encode("utf-8"),
        f"fixture {case}: rejected command bytes changed",
    )
    reason = _read_json(rejected / f"{name[:-5]}.reason.json", f"{case} reason")
    _assert(
        isinstance(reason, dict) and set(reason) == {"code", "message", "at"},
        f"fixture {case}: reason shape={reason!r}",
    )
    _assert(
        reason["code"] == expected_code,
        f"fixture {case}: code={reason['code']!r}, expected={expected_code!r}; message={reason.get('message')!r}",
    )
    _assert(
        isinstance(reason["message"], str) and reason["message"].strip(),
        f"fixture {case}: empty message",
    )
    _assert(_iso_ok(reason["at"]), f"fixture {case}: invalid at={reason['at']!r}")
    _assert(
        not (control / "done" / name).exists(),
        f"fixture {case}: rejected command in done/",
    )
    _assert_snapshot_equal(before, run_dir, f"fixture {case}")


def _scenario_fixtures(root: Path) -> None:
    needs_human = root / "fixtures" / "needs_human"
    accepted = root / "fixtures" / "accepted"
    _assert(needs_human.is_dir(), "missing needs_human fixture")
    _assert(accepted.is_dir(), "missing accepted fixture")
    base_accept = _cmd("eval-0001", "accept", "夹具拒绝测试", ["条件"])

    def missing_evaluation(state: dict[str, Any], run_dir: Path) -> None:
        del state["evaluation"]

    _fixture_case(
        root,
        needs_human,
        "evaluation_missing",
        mutate=missing_evaluation,
        payload=base_accept,
        expected_code="EVALUATION_NOT_FOUND",
        name=_name(901),
    )

    def pointer_mismatch(state: dict[str, Any], run_dir: Path) -> None:
        state["evaluation"]["current_evaluation_id"] = "eval-0002"

    _fixture_case(
        root,
        needs_human,
        "pointer_mismatch",
        mutate=pointer_mismatch,
        payload=base_accept,
        expected_code="EVALUATION_NOT_FOUND",
        name=_name(902),
    )

    def delete_eval_dir(state: dict[str, Any], run_dir: Path) -> None:
        shutil.rmtree(run_dir / "evaluations" / "eval-0001")

    _fixture_case(
        root,
        needs_human,
        "eval_dir_missing",
        mutate=delete_eval_dir,
        payload=base_accept,
        expected_code="EVALUATION_NOT_FOUND",
        name=_name(903),
    )

    def waiting_empty(state: dict[str, Any], run_dir: Path) -> None:
        state["evaluation"]["waiting_human"] = None
        state["evaluation"]["status"] = "running"

    _fixture_case(
        root,
        needs_human,
        "waiting_empty",
        mutate=waiting_empty,
        payload=base_accept,
        expected_code="EVALUATION_NOT_WAITING_HUMAN",
        name=_name(904),
    )

    def waiting_other_eval(state: dict[str, Any], run_dir: Path) -> None:
        state["evaluation"]["waiting_human"]["evaluation_id"] = "eval-0002"

    _fixture_case(
        root,
        needs_human,
        "waiting_other_eval",
        mutate=waiting_other_eval,
        payload=base_accept,
        expected_code="EVALUATION_NOT_WAITING_HUMAN",
        name=_name(905),
    )

    def task_running(state: dict[str, Any], run_dir: Path) -> None:
        task = _task(state, "P-EVALUATION")
        task["status"] = "RUNNING"

    _fixture_case(
        root,
        needs_human,
        "task_running",
        mutate=task_running,
        payload=_cmd("eval-0001", "terminate", "不应在任务运行时终止", []),
        expected_code="TASK_RUNNING",
        name=_name(906),
    )

    def ticket_running(state: dict[str, Any], run_dir: Path) -> None:
        task = _task(state, "P-EVALUATION")
        task["status"] = "NEEDS_HUMAN"
        tickets = _tickets_for(state, "P-EVALUATION")
        _assert(tickets, "fixture needs at least one P-EVALUATION ticket")
        tickets[0]["status"] = "RUNNING"

    _fixture_case(
        root,
        needs_human,
        "ticket_running",
        mutate=ticket_running,
        payload=base_accept,
        expected_code="TASK_RUNNING",
        name=_name(907),
    )

    def accepted_state(state: dict[str, Any], run_dir: Path) -> None:
        _assert(
            state.get("status") == "completed", f"accepted fixture status={state.get('status')!r}"
        )

    _fixture_case(
        root,
        accepted,
        "already_accepted_duplicate",
        mutate=accepted_state,
        payload=_cmd("eval-0001", "accept", "接受后的重复命令", ["条件"]),
        expected_code="EVALUATION_NOT_WAITING_HUMAN",
        name=_name(908),
    )

    def accepted_terminate(state: dict[str, Any], run_dir: Path) -> None:
        _assert(state.get("status") == "completed", "accepted fixture not completed")

    _fixture_case(
        root,
        accepted,
        "already_accepted_terminate",
        mutate=accepted_terminate,
        payload=_cmd("eval-0001", "terminate", "已接受后终止", []),
        expected_code="EVALUATION_NOT_WAITING_HUMAN",
        name=_name(909),
    )
    print("OK #46 scenario I fixtures")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-46-") as tmp:
            root = Path(tmp)
            driver = root / "_ticket_46_driver.py"
            driver.write_text(DRIVER_SOURCE, encoding="utf-8")
            _assert(driver.is_file(), "could not materialize driver")
            _scenario_accept_flow(root, driver)
            _scenario_pause_accept_flow(root, driver)
            _scenario_request_revision_flow(root, driver)
            _scenario_terminate_flow(root, driver)
            _scenario_exec_terminate_flow(root, driver)
            _scenario_retry_flow(root, driver)
            _scenario_human_accept_flow(root, driver)
            _scenario_two_rounds_flow(root, driver)
            _scenario_fixtures(root)
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#46 unexpected {type(exc).__name__}: {exc}") from exc
    print("OK #46 evaluation-decision human decisions verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
