"""#158h: budget gate — usage→ledger, warn/pause/reject, resume grace, no state loss."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import se.budget as budget_api
from se.config import load_config
from se.ops import read_audit
from se.orchestrator import Orchestrator

pytestmark = pytest.mark.unit

STATE_KEYS = set(
    "run_id seq status project_path graph_ref config versions "
    "tasks tickets running queue quarantine evaluation".split()
)


def _config(tmp_path: Path, budget_toml: str) -> Any:
    path = tmp_path / "se.toml"
    path.write_text("[budget]\n" + budget_toml, encoding="utf-8")
    return load_config(path)


class _UsageExecutor:
    """Fake CLI carrier whose outcome optionally carries a usage report."""

    def __init__(
        self,
        *,
        tokens: int = 0,
        cost: float | None = 0.0,
        reporter: str = "claude",
        usage: bool = True,
    ) -> None:
        self.tokens = tokens
        self.cost = cost
        self.reporter = reporter
        self.usage = usage
        self.calls = 0

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None, on_poll: Any = None
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_poll
        self.calls += 1
        if on_start is not None:
            on_start(os.getpid())
        outcome: dict[str, Any] = {
            "returncode": 0,
            "pid": os.getpid(),
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": {},
                "self_report": "unit",
            },
        }
        if self.usage:
            outcome["usage"] = {
                "reporter": self.reporter,
                "harness": self.reporter,
                "model": "fake-model",
                "tokens": {
                    "input": max(0, self.tokens - 5),
                    "output": 5,
                    "cache_read": 0,
                    "cache_write": 0,
                    "total": self.tokens,
                },
                "cost": {
                    "usd": self.cost,
                    "source": "reported" if self.cost is not None else "none",
                },
                "requests": 1,
                "tool_calls": None,
            }
        return outcome


def _ticket(index: int, *, role: str = "pm") -> dict[str, Any]:
    return {
        "id": f"T{index}.1-a1-N_pm",
        "task_id": f"T{index}.1",
        "attempt_no": 1,
        "node_id": "N_pm",
        "kind": "doc",
        "role": role,
        "executor": "cli",
    }


def _orch(tmp_path: Path, config: Any, executor: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=config,
        executor=executor,
        probe=lambda ticket, run_dir: 0,
    )


def _state(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_resume(run_dir: Path, name: str = "001-resume.json") -> None:
    target = run_dir / "control" / name
    target.write_text(json.dumps({"type": "resume"}), encoding="utf-8")


def test_warn_allows_dispatch_and_audits_thresholds(tmp_path: Path) -> None:
    cfg = _config(
        tmp_path, "enabled = true\non_exceed = 'warn'\nwarn_percent = 80\nrun_tokens = 100\n"
    )
    executor = _UsageExecutor(tokens=40)
    orch = _orch(tmp_path, cfg, executor)
    run_dir = orch.start("warn", tickets=[_ticket(1), _ticket(2), _ticket(3)])
    results = [orch.run_once() for _ in range(3)]
    assert all(result is not None and result["status"] == "DONE" for result in results)
    assert executor.calls == 3
    assert [entry["tokens"] for entry in budget_api.load_ledger(run_dir.parent)] == [40, 40, 40]
    assert [entry["event"] for entry in read_audit(run_dir.parent)] == [
        "budget.warn",
        "budget.exceeded",
    ]
    state = _state(run_dir)
    assert state["status"] == "running" and set(state) == STATE_KEYS
    assert all(task["status"] == "DONE" for task in state["tasks"])


def test_pause_resume_grants_one_grace_dispatch_then_pauses_again(tmp_path: Path) -> None:
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'pause'\nrun_tokens = 100\n")
    executor = _UsageExecutor(tokens=60)
    orch = _orch(tmp_path, cfg, executor)
    run_dir = orch.start("pause", tickets=[_ticket(1), _ticket(2), _ticket(3), _ticket(4)])

    assert orch.run_once() is not None  # 0 -> 60 tokens
    assert orch.run_once() is not None  # 60 -> 120 tokens (crosses 100)
    assert orch.run_once() is None  # gate: paused before ticket 3
    state = _state(run_dir)
    assert state["status"] == "paused" and set(state) == STATE_KEYS
    assert [task["status"] for task in state["tasks"]] == ["DONE", "DONE", "READY", "READY"]
    assert [task["attempts"] for task in state["tasks"]][2:] == [[], []]
    assert executor.calls == 2
    assert len(budget_api.load_ledger(run_dir.parent)) == 2
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["sealed_at"] is None
    audit = read_audit(run_dir.parent)
    assert [entry["event"] for entry in audit] == ["budget.exceeded", "budget.pause"]
    pause = audit[-1]
    assert pause["actor"] == "orchestrator" and pause["run_id"] == run_dir.name
    assert pause["details"]["action"] == "pause"
    assert pause["details"]["breaches"][0]["scope"] == "run"
    state_event = [e for e in _events(run_dir) if e.get("event") == "run_status_changed"][-1]
    assert state_event["to"] == "paused" and "budget" in state_event["reason"]

    # Explicit resume: one grace dispatch is allowed, then the gate pauses again.
    _write_resume(run_dir)
    assert orch.run_once() is not None
    assert executor.calls == 3
    assert _state(run_dir)["status"] == "running"
    assert [entry["event"] for entry in read_audit(run_dir.parent)][-1] == "budget.grace"
    assert len(budget_api.load_ledger(run_dir.parent)) == 3
    assert orch.run_once() is None  # still exceeded: pause again (no more grace)
    state = _state(run_dir)
    assert state["status"] == "paused"
    assert state["tasks"][3]["attempts"] == []
    assert executor.calls == 3
    events = [entry["event"] for entry in read_audit(run_dir.parent)]
    assert events == ["budget.exceeded", "budget.pause", "budget.grace", "budget.pause"]
    assert set(state) == STATE_KEYS


def test_reject_marks_task_needs_human_without_spending_attempt(tmp_path: Path) -> None:
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'reject'\nrun_tokens = 100\n")
    executor = _UsageExecutor(tokens=60)
    orch = _orch(tmp_path, cfg, executor)
    run_dir = orch.start("reject", tickets=[_ticket(1), _ticket(2), _ticket(3)])
    assert orch.run_once() is not None
    assert orch.run_once() is not None
    assert orch.run_once() is None  # gate rejects ticket 3 before dispatch
    state = _state(run_dir)
    assert set(state) == STATE_KEYS
    assert state["status"] == "needs_human"
    assert [task["status"] for task in state["tasks"]] == ["DONE", "DONE", "NEEDS_HUMAN"]
    assert state["tasks"][2]["attempts"] == [] and state["tasks"][2]["attempt"] == 0
    assert executor.calls == 2
    assert len(budget_api.load_ledger(run_dir.parent)) == 2
    config_errors = [e for e in _events(run_dir) if e.get("event") == "config_error"]
    assert len(config_errors) == 1
    error = config_errors[0]
    assert error["phase"] == "dispatch" and "budget" in error["code"]
    assert error["task_id"] == "T3.1"
    assert "budget exceeded" in error["message"]
    audit = read_audit(run_dir.parent)
    assert [entry["event"] for entry in audit][-1] == "budget.reject"
    assert audit[-1]["actor"] == "orchestrator" and audit[-1]["details"]["action"] == "reject"
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["sealed_at"] is None
    assert orch.run_once() is None  # task is no longer dispatchable
    assert executor.calls == 2


def test_seed_reject_retry_reenters_gate_instead_of_stuck_running(tmp_path: Path) -> None:
    """QA B5: rerun-ticket after a seed-path reject must re-enter the budget gate."""
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'reject'\nrun_tokens = 100\n")
    executor = _UsageExecutor(tokens=60)
    orch = _orch(tmp_path, cfg, executor)
    run_dir = orch.start("seed retry", tickets=[_ticket(1)])
    # Pre-existing spend over the run budget (e.g. from planning usage) makes
    # the very first seeded dispatch hit the gate.
    budget_api.record_spend(run_dir.parent, run_id=run_dir.name, ticket_id="seed", tokens=100)
    assert orch.run_once() is None  # must not dispatch before the first attempt at all
    assert executor.calls == 0
    state = _state(run_dir)
    assert state["status"] == "needs_human"
    assert state["tasks"][0]["status"] == "NEEDS_HUMAN"
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "000001-rerun.json").write_text(
        json.dumps({"type": "rerun-ticket", "task_id": "T1.1"}), encoding="utf-8"
    )
    assert orch.run_once() is None  # gate rejects again; not stuck as running with no ticket
    state = _state(run_dir)
    assert state["status"] == "needs_human"
    assert state["tasks"][0]["status"] == "NEEDS_HUMAN"
    assert state["tasks"][0]["attempts"] == []
    assert executor.calls == 0
    assert (control / "done" / "000001-rerun.json").is_file()
    assert len(budget_api.load_ledger(run_dir.parent)) == 1


def test_ticket_scope_and_role_scope_trigger(tmp_path: Path) -> None:
    for limit_line in ("ticket_tokens = 50", "role_tokens = 50"):
        case = tmp_path / ("ticket" if "ticket" in limit_line else "role")
        case.mkdir()
        cfg = _config(case, f"enabled = true\non_exceed = 'pause'\n{limit_line}\n")
        executor = _UsageExecutor(tokens=60)
        orch = _orch(case, cfg, executor)
        run_dir = orch.start("scope", tickets=[_ticket(1), _ticket(2)])
        assert orch.run_once() is not None  # ticket 1 spends 60
        assert orch.run_once() is None  # gate pauses ticket 2
        state = _state(run_dir)
        assert state["status"] == "paused"
        assert state["tasks"][1]["attempts"] == []
        audit = read_audit(run_dir.parent)
        assert audit[-1]["event"] == "budget.pause"
        assert audit[-1]["details"]["breaches"][0]["scope"] == (
            "ticket" if "ticket" in limit_line else "role"
        )


def test_global_scope_uses_other_runs_ledger(tmp_path: Path) -> None:
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'pause'\nglobal_tokens = 100\n")
    orch = _orch(tmp_path, cfg, _UsageExecutor(tokens=10))
    task_ticket = _ticket(1)
    run_dir = orch.start("global", tickets=[task_ticket])
    budget_api.record_spend(
        run_dir.parent,
        run_id="another-run",
        ticket_id="X-a1-N_code",
        role="coder",
        tokens=100,
        cost_usd=0.0,
        provider="claude",
    )
    assert orch.run_once() is None
    state = _state(run_dir)
    assert state["status"] == "paused"
    assert state["tasks"][0]["attempts"] == []
    audit = read_audit(run_dir.parent)
    assert audit[-1]["event"] == "budget.pause"
    assert audit[-1]["details"]["breaches"][0]["scope"] == "global"


def test_no_usage_and_disabled_and_malformed_usage_do_not_trigger(tmp_path: Path) -> None:
    # No usage in outcome -> nothing recorded, budget never triggers.
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'pause'\nrun_tokens = 1\n")
    plain = _UsageExecutor(usage=False)
    orch = _orch(tmp_path, cfg, plain)
    run_dir = orch.start("plain", tickets=[_ticket(1), _ticket(2)])
    assert orch.run_once() is not None and orch.run_once() is not None
    assert budget_api.load_ledger(run_dir.parent) == []
    assert read_audit(run_dir.parent) == []
    assert plain.calls == 2

    # enabled=false: even a huge usage report writes nothing.
    case2 = tmp_path / "disabled"
    case2.mkdir()
    cfg2 = _config(case2, "enabled = false\non_exceed = 'pause'\nrun_tokens = 1\n")
    big = _UsageExecutor(tokens=999)
    orch2 = _orch(case2, cfg2, big)
    run_dir2 = orch2.start("off", tickets=[_ticket(1), _ticket(2)])
    assert orch2.run_once() is not None and orch2.run_once() is not None
    assert budget_api.load_ledger(run_dir2.parent) == []
    assert read_audit(run_dir2.parent) == []
    assert big.calls == 2

    # Malformed usage (bad tokens total) is ignored, not treated as zero spend.
    class _BadUsage(_UsageExecutor):
        def run(self, ticket, run_dir, *, on_start=None, on_poll=None):
            outcome = dict(super().run(ticket, run_dir, on_start=on_start, on_poll=on_poll))
            outcome["usage"] = {"tokens": {"total": "oops"}, "cost": {"usd": 1.0}}
            return outcome

    case3 = tmp_path / "bad"
    case3.mkdir()
    cfg3 = _config(case3, "enabled = true\non_exceed = 'pause'\nrun_tokens = 1\n")
    orch3 = _orch(case3, cfg3, _BadUsage())
    run_dir3 = orch3.start("bad", tickets=[_ticket(1)])
    assert orch3.run_once() is not None
    assert budget_api.load_ledger(run_dir3.parent) == []


def test_record_spend_exception_is_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _config(tmp_path, "enabled = true\non_exceed = 'pause'\nrun_tokens = 1\n")

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("ledger exploded")

    monkeypatch.setattr(budget_api, "record_spend", boom)
    orch = _orch(tmp_path, cfg, _UsageExecutor(tokens=500))
    run_dir = orch.start("boom", tickets=[_ticket(1), _ticket(2)])
    assert orch.run_once() is not None and orch.run_once() is not None
    state = _state(run_dir)
    assert state["status"] == "running"
    assert all(task["status"] == "DONE" for task in state["tasks"])
