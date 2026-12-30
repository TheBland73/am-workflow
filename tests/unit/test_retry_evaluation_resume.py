"""Regression: retry_evaluation resumes a pending human-requested revision (#82)."""

from __future__ import annotations

import copy
import json
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se import Orchestrator, PlanningExecutor, load_config
from se.evaluation import validate_record

pytestmark = pytest.mark.unit


class _Planner(PlanningExecutor):
    def __init__(self) -> None:
        self.author_attempts: list[int] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        kind = ticket.get("response_kind")
        if kind == "evaluation_review" and ticket.get("evaluation_seat") == "requirement":
            if ticket.get("round_no") == 1:
                out = copy.deepcopy(dict(super().run(ticket, run_dir, on_start=on_start)))
                seat, eid = ticket["evaluation_seat"], ticket["evaluation_id"]
                rid = ticket["target"]["proposal_revision_id"]
                finding: dict[str, Any] = {
                    "id": f"{eid}/{seat}/F01",
                    "seat": seat,
                    "severity": "blocking",
                    "kind": "owner_decision",
                    "category": "scope",
                    "claim": "需要人工决定是否修订",
                    "rationale": "回归夹具：首轮需要人工决定",
                    "missing_material": "",
                    "required_change": "人工要求修订方案",
                    "status": "open",
                    "affected_goal_or_rule": "G-01",
                    "target": {
                        "artifact": "proposal",
                        "revision": rid,
                        "anchor": "## Proposed Solution",
                        "quote": "模板",
                    },
                    "evidence": [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "模板"}],
                }
                out["result"]["payload"]["findings"] = [finding]
                return out
        if kind == "evaluation_revision":
            attempt = int(ticket["attempt_no"])
            self.author_attempts.append(attempt)
            out = copy.deepcopy(dict(super().run(ticket, run_dir, on_start=on_start)))
            if attempt in (2, 3, 4):
                out["result"]["payload"]["author_response"]["human_decision_id"] = "hd-9999"
            return out
        return super().run(ticket, run_dir, on_start=on_start)


def _state(run_dir: Path) -> dict[str, Any]:
    # The resident orchestrator atomically replaces state.json on Windows;
    # a reader racing that replace can observe a transient sharing error.
    for _ in range(100):
        try:
            loaded = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
            return dict(loaded)
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.01)
    raise AssertionError(f"state.json remained unreadable: {run_dir}")


def _wait(
    label: str, predicate: Callable[[], bool], box: dict[str, Any], timeout: float = 30.0
) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if box.get("error"):
            raise AssertionError(f"{label}: {box['error']}") from box["error"]
        if time.monotonic() >= deadline:
            raise AssertionError(f"timeout waiting for {label}")
        time.sleep(0.02)


def _decide(run_dir: Path, name: str, payload: Mapping[str, Any], box: dict[str, Any]) -> None:
    control = run_dir / "control"
    tmp = control / f".{name}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(control / name)
    _wait(
        f"command {name}",
        lambda: (
            (control / "done" / name).exists()
            or (control / "rejected" / f"{name[:-5]}.reason.json").exists()
        ),
        box,
    )
    rejected = control / "rejected" / f"{name[:-5]}.reason.json"
    assert not rejected.exists(), rejected.read_text(encoding="utf-8")


def test_retry_evaluation_recovers_pending_request_revision(tmp_path: Path) -> None:
    planner = _Planner()
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run: 0,
    )
    box: dict[str, Any] = {"run_dir": None, "error": None}

    def target() -> None:
        try:
            box["run_dir"] = orchestrator.run_to_completion(
                "retry_evaluation 恢复验证", wait_for_control=True
            )
        except BaseException as exc:  # surfaced by _wait for a useful assertion
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    try:
        found: list[Path] = []

        def run_state() -> bool:
            found[:] = sorted(p.parent for p in (tmp_path / "runs").rglob("state.json"))
            return bool(found)

        _wait("run state", run_state, box)
        run_dir = found[0]

        def evaluation() -> dict[str, Any]:
            ev = _state(run_dir).get("evaluation")
            return ev if isinstance(ev, dict) else {}

        def task() -> dict[str, Any]:
            return next(
                (t for t in _state(run_dir).get("tasks", []) if t.get("id") == "P-EVALUATION"),
                {},
            )

        _wait("initial needs_human", lambda: evaluation().get("status") == "waiting_human", box)
        wait = evaluation()["waiting_human"]
        _decide(
            run_dir,
            "01-request-revision.json",
            {
                "type": "evaluation-decision",
                "evaluation_id": wait["evaluation_id"],
                "decision": "request_revision",
                "reason": "人工要求修订",
                "required_changes": ["按阻塞意见修订方案"],
            },
            box,
        )
        _wait("retry budget exhausted", lambda: task().get("status") == "NEEDS_HUMAN", box)
        failed = _state(run_dir)
        assert failed["evaluation"]["waiting_human"]["reason"] == "execution_failed"
        assert [a["outcome"] for a in task()["attempts"]] == [
            "NEEDS_HUMAN",
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
        ]
        _decide(
            run_dir,
            "02-retry-evaluation.json",
            {
                "type": "evaluation-decision",
                "evaluation_id": wait["evaluation_id"],
                "decision": "retry_evaluation",
                "reason": "重试恢复待处理修订",
                "required_changes": [],
            },
            box,
        )
        thread.join(timeout=30.0)
        assert not thread.is_alive()
        assert box["error"] is None
        final = _state(run_dir)
        final_task = task()
        assert [a["outcome"] for a in final_task["attempts"]] == [
            "NEEDS_HUMAN",
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
            "FAIL_CONTRACT",
            "PASS",
        ]
        assert planner.author_attempts == [2, 3, 4, 5]
        ev = run_dir / "evaluations" / "eval-0001"
        response = json.loads((ev / "author-response.json").read_text(encoding="utf-8"))
        validate_record("author_response", response)
        assert response["human_decision_id"] == "hd-0001"
        assert response["proposal_revision_id"] == "proposal-0001-r2"
        assert (run_dir / "targets" / "proposal-0001-r2.md").is_file()
        assert (run_dir / "acceptances" / "acceptance-0001.json").is_file()
        assert final["status"] == "completed"
        assert final["evaluation"]["status"] == "accepted"
        assert final["evaluation"]["current_proposal_revision_id"] == "proposal-0001-r2"
    finally:
        if thread.is_alive():
            box["error"] = None
            try:
                run_dir = (
                    box["run_dir"] or sorted((tmp_path / "runs").rglob("state.json"))[0].parent
                )
                ev = _state(run_dir)["evaluation"]
                wait = ev.get("waiting_human")
                if isinstance(wait, dict):
                    _decide(
                        run_dir,
                        "99-terminate.json",
                        {
                            "type": "evaluation-decision",
                            "evaluation_id": wait["evaluation_id"],
                            "decision": "terminate",
                            "reason": "test cleanup",
                            "required_changes": [],
                        },
                        {"error": None},
                    )
            except Exception:
                pass
            thread.join(timeout=5.0)
