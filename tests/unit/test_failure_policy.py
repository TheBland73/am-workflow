"""Unit: T02 failure classification, bounded retry and diagnostic policy.

Only package-root public entries are imported.  Coding tickets run through the
offline ``PlanningExecutor`` and a scripted executor so no model or wall-clock
sleep is used.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit

TASK_LINE = (
    "- [ ] {id} 测试任务 <!-- id: {id}; kind: coding; deps: {deps}; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->\n"
)
SECRET = "sk-live-do-not-print-123456"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class _DependentPlanner(PlanningExecutor):
    """Two coding tasks: T2.1 depends on T1.1 and must not be dispatched."""

    def __init__(self, retry_limit: int = 3) -> None:
        self.body = (
            "## Phase 1\n\n"
            + TASK_LINE.format(id="T1.1", deps="-")
            + "\n## Phase 2\n\n"
            + TASK_LINE.format(id="T2.1", deps="T1.1")
        ).replace("retry-limit: 3", f"retry-limit: {retry_limit}")

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket["task_id"] != "P-TASK":
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        head, _, _ = payload["document"].partition("## Phase")
        payload["document"] = head + self.body
        result["payload"] = payload
        return dict(outcome, result=result)


class _ScriptedCoder:
    """Offline executor returning one scripted outcome per coding attempt."""

    def __init__(self, script: list[str], *, config_kind: str = "unrecognized_model") -> None:
        self.script = script
        self.config_kind = config_kind
        self.calls: list[int] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        self.calls.append(int(ticket["attempt_no"]))
        mode = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if mode == "rate_limit_with_config_warning":
            return {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {"kind": "rate_limit", "message": "429 too many requests"},
                "stderr": (f"warning: unrecognized_model fallback; authorization Bearer {SECRET}"),
            }
        if mode == "rate_limit":
            return {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {
                    "kind": "rate_limit",
                    "message": f"429 too many requests api_key={SECRET}",
                },
                "stderr": f"upstream busy token={SECRET}",
            }
        if mode == "timeout":
            return {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {"kind": "timeout", "message": f"request timed out {SECRET}"},
                "stderr": "deadline exceeded",
            }
        if mode in {"fatal", "contract"}:
            return {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {"kind": mode, "message": f"provider rejected payload {SECRET}"},
                "stderr": "provider rejected payload",
            }
        if mode == "config":
            return {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {
                    "kind": self.config_kind,
                    "message": f"unrecognized_model: model-x; api_key={SECRET}",
                },
                "stderr": f"unrecognized_model: model-x bearer {SECRET}",
            }
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text(
            "print('failure-policy-marker')\n", encoding="utf-8"
        )
        outcome: dict[str, Any] = {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "failure policy coder",
            },
        }
        if mode == "warned_success":
            outcome["stderr"] = (
                f"warning: unrecognized_model diagnostic from fallback; token={SECRET}"
            )
        if mode == "nonzero_complete_with_config_warning":
            outcome["returncode"] = 2
            outcome["stderr"] = "warning: unrecognized_model fallback; process failed afterwards"
        return outcome


class _ConfigPlanner(PlanningExecutor):
    """Direct planner whose first dispatch reports an unknown model."""

    def __init__(self) -> None:
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        self.calls += 1
        return {
            "returncode": 1,
            "pid": None,
            "result": None,
            "error": {
                "kind": "missing_model_config",
                "message": f"no model mapping; token={SECRET}",
            },
        }


def _orchestrator(
    tmp_path: Path,
    coder: _ScriptedCoder,
    *,
    planner: PlanningExecutor | None = None,
    **run_overrides: Any,
) -> Orchestrator:
    config = load_config(tmp_path / "missing.toml")
    if run_overrides:
        config = replace(config, run=replace(config.run, **run_overrides))
    return Orchestrator(
        tmp_path / "runs",
        config=config,
        executor=coder,
        direct_executor=planner if planner is not None else PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run_dir: 0,
        clock=lambda: 1000.0,
        sleep=SLEEPS.append,
    )


SLEEPS: list[float] = []


@pytest.fixture(autouse=True)
def _clear_sleeps() -> Iterator[None]:
    SLEEPS.clear()
    yield
    SLEEPS.clear()


def test_warned_complete_result_succeeds_and_preserves_redacted_diagnostic(tmp_path: Path) -> None:
    coder = _ScriptedCoder(["warned_success"])

    run_dir = _orchestrator(tmp_path, coder).run_to_completion("warning is not failure")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    ticket = next(item for item in state["tickets"] if item["task_id"] == "T1.1")
    events = _events(run_dir)
    assert coder.calls == [1]
    assert task["status"] == "DONE"
    assert state["status"] == "completed"
    assert task["attempt"] == 1
    assert ticket["status"] == "DONE"
    assert ticket["failure_class"] == "normal"
    assert ticket["failure_code"] == "complete_result"
    assert ticket["final_attribution"] == "success"
    assert ticket["will_retry"] is False
    assert "unrecognized_model" in ticket["diagnostic"]
    assert SECRET not in str(ticket)
    record = task["attempts"][0]
    assert record["outcome"] == "PASS"
    assert record["failure_class"] == "normal"
    assert record["final_attribution"] == "success"
    assert "warning" in record["diagnostic"]
    assert SECRET not in str(record)
    assert state.get("last_failure") is None
    assert not [event for event in events if event["event"] in {"retry_scheduled", "config_error"}]
    assert all(SECRET not in str(event) for event in events)


@pytest.mark.parametrize("kind", ["unrecognized_model", "missing_model_config", "unknown_model"])
def test_model_config_error_stops_once_without_consuming_attempt(tmp_path: Path, kind: str) -> None:
    coder = _ScriptedCoder(["config"], config_kind=kind)
    run_dir = _orchestrator(tmp_path, coder).run_to_completion("bad model config")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    ticket = next(item for item in state["tickets"] if item["task_id"] == "T1.1")
    events = _events(run_dir)
    assert coder.calls == [1]
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 0
    assert task["attempts"] == []
    assert task["failure_class"] == "config"
    assert task["failure_code"] == "model_config"
    assert task["retryable"] is False
    assert task["will_retry"] is False
    assert task["final_attribution"] == "needs_human:config"
    assert state["status"] == "needs_human"
    assert state["running"] == []
    assert ticket["status"] == "NEEDS_HUMAN"
    assert ticket["failure_class"] == "config"
    assert ticket["error"]
    config_events = [event for event in events if event["event"] == "config_error"]
    assert len(config_events) == 1
    assert config_events[0]["failure_class"] == "config"
    assert config_events[0]["will_retry"] is False
    assert config_events[0]["final_attribution"] == "needs_human:config"
    assert not [event for event in events if event["event"] == "retry_scheduled"]
    assert SLEEPS == []
    assert SECRET not in str(state)
    assert SECRET not in str(events)


def test_transient_failures_retry_with_bounded_exponential_delays_then_succeed(
    tmp_path: Path,
) -> None:
    coder = _ScriptedCoder(["rate_limit", "timeout", "success"])
    orchestrator = _orchestrator(
        tmp_path,
        coder,
        retry_backoff_s=0.5,
        retry_backoff_max_s=1.5,
        attempt_limit=3,
    )

    run_dir = orchestrator.run_to_completion("transient recovery")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    events = _events(run_dir)
    assert coder.calls == [1, 2, 3]
    assert SLEEPS == [0.5, 1.0]
    assert task["status"] == "DONE"
    assert task["attempt"] == 3
    assert task["failure_class"] == "normal"
    assert task["final_attribution"] == "success"
    assert [attempt["outcome"] for attempt in task["attempts"]] == [
        "FAIL_CONTRACT",
        "FAIL_CONTRACT",
        "PASS",
    ]
    first, second, third = task["attempts"]
    assert first["failure_class"] == second["failure_class"] == "transient"
    assert first["failure_code"] == "provider_retryable"
    assert second["failure_code"] == "timeout"
    assert first["will_retry"] is True and second["will_retry"] is True
    assert [first["retry_delay_s"], second["retry_delay_s"]] == [0.5, 1.0]
    assert first["final_attribution"] == second["final_attribution"] == "retry_scheduled"
    assert first["next_retry_at"] == "1970-01-01T00:16:40.500Z"
    assert second["next_retry_at"] == "1970-01-01T00:16:41.000Z"
    assert third["failure_class"] == "normal"
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 2
    assert [event["attempt"] for event in retries] == [2, 3]
    assert [event["failure_class"] for event in retries] == ["transient", "transient"]
    assert [event["retry_delay_s"] for event in retries] == [0.5, 1.0]
    assert all(event["will_retry"] is True for event in retries)
    assert all(event["next_retry_at"] for event in retries)
    assert all(event["reason"] for event in retries)
    assert all(event["final_attribution"] == "retry_scheduled" for event in retries)
    assert SECRET not in str(state)
    assert SECRET not in str(events)


def test_structured_transient_error_wins_over_nonfatal_config_warning(tmp_path: Path) -> None:
    coder = _ScriptedCoder(["rate_limit_with_config_warning", "success"])

    run_dir = _orchestrator(tmp_path, coder).run_to_completion("temporary rate limit with warning")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    events = _events(run_dir)
    assert coder.calls == [1, 2]
    assert SLEEPS == [0.5]
    assert state["status"] == "completed"
    assert task["status"] == "DONE"
    first, second = task["attempts"]
    assert first["failure_class"] == "transient"
    assert first["failure_code"] == "provider_retryable"
    assert first["will_retry"] is True
    assert first["retry_delay_s"] == 0.5
    assert second["failure_class"] == "normal"
    assert second["final_attribution"] == "success"
    assert not [event for event in events if event["event"] == "config_error"]
    assert len([event for event in events if event["event"] == "retry_scheduled"]) == 1
    assert SECRET not in str(state)
    assert SECRET not in str(events)


def test_nonzero_complete_envelope_with_config_warning_is_contract_not_config(
    tmp_path: Path,
) -> None:
    coder = _ScriptedCoder(["nonzero_complete_with_config_warning"])
    orchestrator = _orchestrator(tmp_path, coder, planner=_DependentPlanner(retry_limit=2))

    run_dir = orchestrator.run_to_completion("nonzero process with complete envelope")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    events = _events(run_dir)
    assert coder.calls == [1, 2]
    assert SLEEPS == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 2
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "invalid_result"
    assert task["final_attribution"] == "exhausted"
    assert not [event for event in events if event["event"] == "config_error"]


def test_direct_planning_config_error_does_not_retry_or_spawn_dependents(tmp_path: Path) -> None:
    planner = _ConfigPlanner()
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run_dir: 0,
    )

    run_dir = orchestrator.run_to_completion("direct config failure")

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    assert planner.calls == 1
    assert state["status"] == "needs_human"
    assert len(state["tasks"]) > 1
    assert state["tasks"][0]["status"] == "NEEDS_HUMAN"
    assert state["tasks"][0]["attempt"] == 0
    assert state["tasks"][0]["attempts"] == []
    assert state["tasks"][0]["failure_class"] == "config"
    assert any(task["status"] == "BLOCKED" for task in state["tasks"][1:])
    assert len([event for event in events if event["event"] == "config_error"]) == 1
    assert not [event for event in events if event["event"] == "retry_scheduled"]
    assert SECRET not in str(state)
    assert SECRET not in str(events)


@pytest.mark.parametrize(
    ("kind", "failure_code"),
    [("contract", "provider_contract"), ("fatal", "provider_fatal")],
)
def test_permanent_provider_failure_exhausts_budget_and_blocks_downstream(
    tmp_path: Path, kind: str, failure_code: str
) -> None:
    coder = _ScriptedCoder([kind], config_kind="")
    orchestrator = _orchestrator(tmp_path, coder, planner=_DependentPlanner(), attempt_limit=3)

    run_dir = orchestrator.run_to_completion("permanent provider failure")

    state = _read_json(run_dir / "state.json")
    tasks = {item["id"]: item for item in state["tasks"]}
    task = tasks["T1.1"]
    task_tickets = [item for item in state["tickets"] if item["task_id"] == "T1.1"]
    ticket = task_tickets[-1]
    events = _events(run_dir)
    assert coder.calls == [1, 2, 3]
    assert SLEEPS == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == failure_code
    assert task["retryable"] is True
    assert task["will_retry"] is False
    assert task["final_attribution"] == "exhausted"
    assert len(task["attempts"]) == 3
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT"] * 3
    assert [attempt["failure_code"] for attempt in task["attempts"]] == [failure_code] * 3
    assert [attempt["will_retry"] for attempt in task["attempts"]] == [True, True, False]
    assert [attempt["retry_delay_s"] for attempt in task["attempts"]] == [0.0, 0.0, None]
    assert [attempt["final_attribution"] for attempt in task["attempts"]] == [
        "retry_scheduled",
        "retry_scheduled",
        "exhausted",
    ]
    assert len(task_tickets) == 3
    assert ticket["status"] == "NEEDS_HUMAN"
    assert ticket["failure_code"] == failure_code
    assert ticket["final_attribution"] == "exhausted"
    assert tasks["T2.1"]["status"] == "BLOCKED"
    assert tasks["T2.1"]["attempt"] == 0
    assert all(ticket["task_id"] != "T2.1" for ticket in state["tickets"])
    assert state["status"] == "needs_human"
    assert state["running"] == []
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert [event["attempt"] for event in retries] == [2, 3]
    assert [event["failure_class"] for event in retries] == ["contract", "contract"]
    assert [event["retry_delay_s"] for event in retries] == [0.0, 0.0]
    assert not [event for event in events if event["event"] == "config_error"]
    assert SECRET not in str(state)
    assert SECRET not in str(events)


def test_repeated_transient_failure_exhausts_budget_and_blocks_downstream(tmp_path: Path) -> None:
    coder = _ScriptedCoder(["rate_limit", "rate_limit", "rate_limit"])
    orchestrator = _orchestrator(tmp_path, coder, planner=_DependentPlanner(), attempt_limit=3)

    run_dir = orchestrator.run_to_completion("budget exhausted")

    state = _read_json(run_dir / "state.json")
    tasks = {item["id"]: item for item in state["tasks"]}
    task = tasks["T1.1"]
    events = _events(run_dir)
    assert coder.calls == [1, 2, 3]
    assert SLEEPS == [0.5, 1.0]
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "transient"
    assert task["failure_code"] == "provider_retryable"
    assert task["retryable"] is True
    assert task["will_retry"] is False
    assert task["final_attribution"] == "exhausted"
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT"] * 3
    assert [attempt["failure_class"] for attempt in task["attempts"]] == ["transient"] * 3
    assert [attempt["will_retry"] for attempt in task["attempts"]] == [True, True, False]
    assert [attempt["final_attribution"] for attempt in task["attempts"]] == [
        "retry_scheduled",
        "retry_scheduled",
        "exhausted",
    ]
    assert tasks["T2.1"]["status"] == "BLOCKED"
    assert tasks["T2.1"]["attempt"] == 0
    assert all(ticket["task_id"] != "T2.1" for ticket in state["tickets"])
    assert state["status"] == "needs_human"
    assert state["running"] == []
    assert SECRET not in str(state)
    assert SECRET not in str(events)


def test_transient_backoff_reaches_configured_cap_before_exhausting_budget(tmp_path: Path) -> None:
    coder = _ScriptedCoder(["rate_limit"])
    orchestrator = _orchestrator(
        tmp_path,
        coder,
        planner=_DependentPlanner(retry_limit=6),
        retry_backoff_s=0.5,
        retry_backoff_max_s=1.5,
        attempt_limit=6,
    )

    run_dir = orchestrator.run_to_completion("capped backoff")

    state = _read_json(run_dir / "state.json")
    tasks = {item["id"]: item for item in state["tasks"]}
    task = tasks["T1.1"]
    events = _events(run_dir)
    assert coder.calls == [1, 2, 3, 4, 5, 6]
    assert SLEEPS == [0.5, 1.0, 1.5, 1.5, 1.5]
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 6
    assert task["failure_class"] == "transient"
    assert task["final_attribution"] == "exhausted"
    assert [attempt["retry_delay_s"] for attempt in task["attempts"]] == [
        0.5,
        1.0,
        1.5,
        1.5,
        1.5,
        None,
    ]
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert [event["attempt"] for event in retries] == [2, 3, 4, 5, 6]
    assert [event["retry_delay_s"] for event in retries] == [0.5, 1.0, 1.5, 1.5, 1.5]
    assert tasks["T2.1"]["status"] == "BLOCKED"
    assert tasks["T2.1"]["attempt"] == 0
    assert state["status"] == "needs_human"


def test_retry_run_config_defaults_and_toml_override(tmp_path: Path) -> None:
    defaults = load_config(tmp_path / "missing.toml").run
    assert (
        defaults.attempt_limit,
        defaults.retry_backoff_s,
        defaults.retry_backoff_max_s,
    ) == (3, 0.5, 30.0)

    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "[run]\nattempt_limit = 4\nretry_backoff_s = 0.25\nretry_backoff_max_s = 2.0\n",
        encoding="utf-8",
    )
    configured = load_config(config_path).run
    assert (
        configured.attempt_limit,
        configured.retry_backoff_s,
        configured.retry_backoff_max_s,
    ) == (4, 0.25, 2.0)


@pytest.mark.parametrize(
    ("text", "expected_error", "field"),
    [
        ("retry_backoff_s = -0.1\n", ValueError, "run.retry_backoff_s"),
        ("retry_backoff_max_s = -1.0\n", ValueError, "run.retry_backoff_max_s"),
        (
            "retry_backoff_s = 2.0\nretry_backoff_max_s = 1.0\n",
            ValueError,
            "run.retry_backoff_max_s",
        ),
        ("retry_backoff_s = nan\n", TypeError, "run.retry_backoff_s"),
        ("retry_backoff_max_s = inf\n", TypeError, "run.retry_backoff_max_s"),
        ("retry_backoff_s = true\n", TypeError, "run.retry_backoff_s"),
        ('retry_backoff_s = "0.5"\n', TypeError, "run.retry_backoff_s"),
        ("attempt_limit = 0\n", ValueError, "run.attempt_limit"),
        ("attempt_limit = true\n", TypeError, "run.attempt_limit"),
    ],
)
def test_retry_run_config_rejects_invalid_values(
    tmp_path: Path, text: str, expected_error: type[Exception], field: str
) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[run]\n" + text, encoding="utf-8")

    with pytest.raises(expected_error, match=field):
        load_config(config_path)
