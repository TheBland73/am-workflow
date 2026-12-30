"""Unit: #30 coding review loop (reviewer ticket, retry, artifact, gate).

Only package-root public entries are imported. The coding carrier is a small
filesystem double that writes ``src/app.py``; the reviewer is a scripted
``PlanningExecutor`` subclass so the real ``CliGit.diff_text`` feeds the prompt.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.roles import load_roles
from se.runtime import DirectModelExecutor, OpenAICompatibleExecutor, PlanningExecutor

pytestmark = pytest.mark.unit


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _reviewer_tickets(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    tickets = [
        ticket
        for ticket in state.get("tickets") or []
        if ticket.get("role") == "reviewer" and ticket.get("task_id") == "T1.1"
    ]
    tickets.sort(key=lambda item: item.get("attempt_no") or 0)
    return tickets


class _Coder:
    """Write an untracked ``src/app.py`` and return a contract-valid envelope."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text("print('review-diff-marker')\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "review loop coder",
            },
        }


class _ReviewPlanner(PlanningExecutor):
    """Deterministic planner whose reviewer tickets return scripted replies."""

    def __init__(self, responses: Sequence[Mapping[str, Any]]) -> None:
        self._responses = list(responses)
        self.review_tickets: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("role") != "reviewer":
            return super().run(ticket, run_dir, on_start=on_start)
        self.review_tickets.append(dict(ticket))
        return self._responses.pop(0)


def _review_reply(verdict: str) -> Mapping[str, Any]:
    status = "PASSED" if verdict == "PASSED" else "FAILED"
    return {
        "returncode": 0,
        "pid": None,
        "result": {
            "files_modified": [],
            "evidence": [{"type": "log", "ref": "src/app.py", "summary": verdict}],
            "payload": {
                "verdict": verdict,
                "rubric": [
                    {
                        "item": "实现符合 design_section 与 allowed_files",
                        "status": status,
                        "evidence": "src/app.py:1",
                    }
                ],
            },
            "self_report": "test reviewer",
        },
    }


def _orchestrator(
    tmp_path: Path,
    direct: PlanningExecutor,
    *,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_Coder(),
        direct_executor=direct,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
        clock=clock,
        sleep=sleep,
    )


def test_not_confirmed_retries_then_passed_writes_review_artifact(tmp_path: Path) -> None:
    direct = _ReviewPlanner([_review_reply("NOT_CONFIRMED"), _review_reply("PASSED")])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review retry")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempt"] == 2
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_REVIEW", "PASS"]
    assert task["attempts"][1].get("prior_evidence")
    assert task["attempts"][0]["review"]["verdict"] == "NOT_CONFIRMED"
    assert (
        task["attempts"][0]["review"]["rubric"][0]["item"]
        == "实现符合 design_section 与 allowed_files"
    )
    assert "review-diff-marker" in task["last_coding_diff"]
    coding_tickets = [
        ticket for ticket in state["tickets"] if ticket.get("role") in {"coder", "fixer"}
    ]
    assert len(coding_tickets) == 2
    fixer = coding_tickets[1]
    assert "review-diff-marker" in fixer["prior_diff"]
    assert "上一轮独立评审（必须逐项处理）" in fixer["prompt"]
    assert "src/app.py:1" in fixer["prompt"]
    assert "上一轮实现补丁（在此行为基础上修复）" in fixer["prompt"]

    tickets = _reviewer_tickets(state)
    assert len(tickets) == 2
    assert [ticket["status"] for ticket in tickets] == ["DONE", "DONE"]
    assert [ticket["verdict"] for ticket in tickets] == ["NOT_CONFIRMED", "PASSED"]
    assert [ticket["attempt_no"] for ticket in tickets] == [1, 2]
    for ticket in tickets:
        assert ticket["executor"] == "direct"
        assert ticket["node_id"] == "N_review"
        assert ticket["kind"] == "doc"
        assert ticket["role"] == "reviewer"
        assert ticket["evidence"]
        assert ticket["id"] in task["attempts"][ticket["attempt_no"] - 1]["ticket_ids"]
    assert tickets[1]["id"] == "T1.1-a2-N_review"

    role = load_roles()["reviewer"]
    assert all(ticket["model"] == role.model for ticket in tickets)
    assert role.prompt.strip() in tickets[0]["system"]
    prompt = tickets[1]["prompt"]
    assert "T1.1" in prompt and "T1.1-a2-N_fix" in prompt
    assert "src/app.py" in prompt and "review-diff-marker" in prompt
    assert "## 1. 架构总览" in prompt
    assert "CLI → Orchestrator → GraphBuilder → RunStore" in prompt
    assert "prior_evidence" in prompt

    changelog = run_dir / "artifacts" / "changelog.ndjson"
    lines = [line for line in changelog.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert not (run_dir / "quarantine" / "T1.1").exists()

    artifact = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert artifact.startswith("---\n")
    assert "doc_id: review-t1-1" in artifact
    assert "type: review" in artifact
    assert "doc_status: approved" in artifact
    assert "author_role: reviewer" in artifact
    assert "task_id: T1.1" in artifact
    assert "attempt: 2" in artifact
    assert re.search(r"^version: [0-9a-f]{8}$", artifact, re.MULTILINE)
    assert re.search(
        r"^depends_on: \[task@[0-9a-f]{8}, test@[0-9a-f]{8}\]$", artifact, re.MULTILINE
    )
    assert "## 结论\n\nPASSED\n" in artifact
    assert "NOT_CONFIRMED" not in artifact
    assert "## Rubric" in artifact
    assert "## 修复建议" in artifact
    assert "- 无" in artifact

    events = _events(run_dir)
    dispatched = [
        event
        for event in events
        if event["event"] == "ticket_dispatched" and event.get("ticket") == tickets[0]["id"]
    ]
    assert dispatched and dispatched[0].get("pid") is None
    finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event.get("ticket") == tickets[1]["id"]
    ]
    assert finished and finished[0]["status"] == "DONE"


def test_three_not_confirmed_exhausts_quarantine_without_changelog(tmp_path: Path) -> None:
    direct = _ReviewPlanner([_review_reply("NOT_CONFIRMED")] * 3)

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review exhausted")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_REVIEW"] * 3
    assert state["status"] == "needs_human"
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None

    tickets = _reviewer_tickets(state)
    assert len(tickets) == 3
    assert [ticket["status"] for ticket in tickets] == ["DONE"] * 3
    assert [ticket["verdict"] for ticket in tickets] == ["NOT_CONFIRMED"] * 3
    assert all(ticket["evidence"] for ticket in tickets)

    events = _events(run_dir)
    names = [event["event"] for event in events]
    assert names.count("retry_scheduled") == 2
    assert names.count("quarantine_created") == 1
    assert (run_dir / "quarantine" / "T1.1").is_dir()
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    assert not changelog.exists() or not changelog.read_text(encoding="utf-8").strip()
    assert not (run_dir / "artifacts" / "review" / "T1.1.md").exists()


@pytest.mark.parametrize(
    "bad_reply",
    [
        {"returncode": 1, "pid": None, "result": None},
        {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "payload": {"verdict": "PASSED", "rubric": []},
                "self_report": "missing evidence",
            },
        },
        {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": {"verdict": "MAYBE", "rubric": []},
                "self_report": "invalid verdict",
            },
        },
        {"returncode": 0, "pid": None, "timed_out": True, "timeout_s": 5.0, "result": None},
    ],
    ids=["nonzero", "missing-envelope-key", "invalid-verdict", "timeout"],
)
def test_contract_failure_retries_then_passes(tmp_path: Path, bad_reply: Mapping[str, Any]) -> None:
    direct = _ReviewPlanner([bad_reply, _review_reply("PASSED")])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("contract retry")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempt"] == 2
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT", "PASS"]

    tickets = _reviewer_tickets(state)
    assert len(tickets) == 2
    failed, passed = tickets
    assert failed["status"] == "FAILED"
    assert isinstance(failed.get("error"), str) and failed["error"].strip()
    assert "verdict" not in failed
    assert passed["status"] == "DONE" and passed["verdict"] == "PASSED"

    names = [event["event"] for event in _events(run_dir)]
    assert names.count("retry_scheduled") == 1
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    assert len([line for line in changelog.read_text(encoding="utf-8").splitlines() if line]) == 1
    artifact = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert "## 结论\n\nPASSED\n" in artifact


def test_reviewer_structured_timeout_is_transient_with_backoff(tmp_path: Path) -> None:
    timeout_reply = {
        "returncode": 0,
        "pid": None,
        "timed_out": True,
        "timeout_s": 5.0,
        "result": None,
        "stderr": "warning: api_key=sk-reviewer-timeout-secret",
    }
    direct = _ReviewPlanner([timeout_reply, _review_reply("PASSED")])
    sleeps: list[float] = []

    run_dir = _orchestrator(
        tmp_path, direct, clock=lambda: 1000.0, sleep=sleeps.append
    ).run_to_completion("review timeout backoff")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempt"] == 2
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT", "PASS"]
    assert sleeps == [0.5]
    assert "sk-reviewer-timeout-secret" not in str(state)

    events = _events(run_dir)
    reviews = [
        event
        for event in events
        if event["event"] == "ticket_finished" and str(event.get("ticket", "")).endswith("N_review")
    ]
    assert len(reviews) == 2
    failed, passed = reviews
    assert failed["status"] == "FAILED"
    assert failed["attempt"] == 1
    assert failed["failure_class"] == "transient"
    assert failed["failure_code"] == "timeout"
    assert failed["failure_reason"] == "reviewer timeout after 5.0s"
    assert failed["will_retry"] is True
    assert failed["retry_delay_s"] == 0.5
    assert failed["next_retry_at"] == "1970-01-01T00:16:40.500Z"
    assert failed["final_attribution"] == "retry_scheduled"
    assert passed["status"] == "DONE"
    assert passed["failure_class"] == "normal"
    assert passed["final_attribution"] == "success"
    assert "sk-reviewer-timeout-secret" not in str(events)

    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 1
    retry = retries[0]
    assert retry["attempt"] == 2
    for key in (
        "failure_class",
        "failure_code",
        "failure_reason",
        "will_retry",
        "retry_delay_s",
        "next_retry_at",
        "final_attribution",
    ):
        assert retry[key] == failed[key]
    assert retry["reason"] == failed["failure_reason"]


def _model_ticket(model: str | None) -> dict[str, Any]:
    ticket: dict[str, Any] = {
        "id": "T1.1-a1-N_review",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_review",
        "kind": "doc",
        "role": "reviewer",
        "prompt": "review please",
        "schema": {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        },
    }
    if model is not None:
        ticket["model"] = model
    return ticket


def test_direct_model_run_uses_ticket_model_override(tmp_path: Path) -> None:
    class _Messages:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def create(self, **kwargs: Any) -> Any:
            self.calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"ok": true}')])

    messages = _Messages()
    client = SimpleNamespace(messages=messages)
    provider = DirectModelExecutor(
        api_key="k", model="default-model", client=client, max_attempts=1, backoff_s=0.0
    )

    outcome = provider.run(_model_ticket("role-model"), tmp_path)
    assert outcome["returncode"] == 0
    assert messages.calls[0]["model"] == "role-model"

    provider.run(_model_ticket(None), tmp_path)
    assert messages.calls[1]["model"] == "default-model"


def test_openai_model_run_uses_ticket_model_override(tmp_path: Path) -> None:
    class _Completions:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def create(self, **kwargs: Any) -> Any:
            self.calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
            )

    completions = _Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    provider = OpenAICompatibleExecutor(
        api_key="k", model="default-model", client=client, max_attempts=1, backoff_s=0.0
    )

    outcome = provider.run(_model_ticket("role-model"), tmp_path)
    assert outcome["returncode"] == 0
    assert completions.calls[0]["model"] == "role-model"

    provider.run(_model_ticket(None), tmp_path)
    assert completions.calls[1]["model"] == "default-model"


def test_reviewer_finished_events_include_taxonomy_fields(tmp_path: Path) -> None:
    direct = _ReviewPlanner([_review_reply("NOT_CONFIRMED"), _review_reply("PASSED")])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review events")

    events = _events(run_dir)
    reviews = [
        event
        for event in events
        if event["event"] == "ticket_finished" and str(event.get("ticket", "")).endswith("N_review")
    ]
    required = {
        "failure_class",
        "failure_reason",
        "attempt",
        "will_retry",
        "next_retry_at",
        "final_attribution",
    }
    assert len(reviews) == 2
    assert [event["status"] for event in reviews] == ["DONE", "DONE"]
    assert all(required <= set(event) for event in reviews)
    assert [event["attempt"] for event in reviews] == [1, 2]
    assert [event["failure_class"] for event in reviews] == ["gate", "normal"]
    assert [event["failure_code"] for event in reviews] == ["gate_failed", "complete_result"]
    assert [event["failure_reason"] for event in reviews] == [
        "reviewer verdict NOT_CONFIRMED",
        "complete_result",
    ]
    assert [event["will_retry"] for event in reviews] == [True, False]
    assert [event["retry_delay_s"] for event in reviews] == [0.0, None]
    assert reviews[0]["next_retry_at"] is not None
    assert reviews[1]["next_retry_at"] is None
    assert [event["final_attribution"] for event in reviews] == ["retry_scheduled", "success"]

    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 1
    retry = retries[0]
    assert retry["attempt"] == 2
    for key in (
        "failure_class",
        "failure_code",
        "failure_reason",
        "will_retry",
        "retry_delay_s",
        "next_retry_at",
        "final_attribution",
    ):
        assert retry[key] == reviews[0][key]


def test_reviewer_contract_failure_finished_events_include_taxonomy_fields(tmp_path: Path) -> None:
    failed_review = {
        "returncode": 1,
        "pid": None,
        "result": None,
        "error": {"kind": "fatal", "message": "review unavailable"},
    }
    direct = _ReviewPlanner([failed_review, failed_review, failed_review])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review contract failure")

    events = _events(run_dir)
    reviews = [
        event
        for event in events
        if event["event"] == "ticket_finished" and str(event.get("ticket", "")).endswith("N_review")
    ]
    assert len(reviews) == 3
    assert [event["status"] for event in reviews] == ["FAILED"] * 3
    assert [event["attempt"] for event in reviews] == [1, 2, 3]
    assert [event["failure_class"] for event in reviews] == ["contract"] * 3
    assert [event["failure_code"] for event in reviews] == ["provider_fatal"] * 3
    assert all("reviewer executor exit 1" in event["failure_reason"] for event in reviews)
    assert [event["will_retry"] for event in reviews] == [True, True, False]
    assert [event["retry_delay_s"] for event in reviews] == [0.0, 0.0, None]
    assert all(event["next_retry_at"] is not None for event in reviews[:2])
    assert reviews[2]["next_retry_at"] is None
    assert [event["final_attribution"] for event in reviews] == [
        "retry_scheduled",
        "retry_scheduled",
        "exhausted",
    ]

    retries = [event for event in _events(run_dir) if event["event"] == "retry_scheduled"]
    assert len(retries) == 2
    for failed, retry in zip(reviews[:2], retries, strict=True):
        assert retry["attempt"] == failed["attempt"] + 1
        for key in (
            "failure_class",
            "failure_code",
            "failure_reason",
            "will_retry",
            "retry_delay_s",
            "next_retry_at",
            "final_attribution",
        ):
            assert retry[key] == failed[key]


class _RaisingReviewPlanner(PlanningExecutor):
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("role") != "reviewer":
            return super().run(ticket, run_dir, on_start=on_start)
        self.calls += 1
        raise self.error


def test_reviewer_explicit_config_stops_once_without_consuming_attempt(tmp_path: Path) -> None:
    secret = "sk-review-config-evidence-secret"
    failed_review = {
        "returncode": 1,
        "pid": None,
        "result": None,
        "error": {"kind": "unrecognized_model", "message": f"unrecognized_model token={secret}"},
        "stderr": f"warning token={secret}",
    }
    direct = _ReviewPlanner([failed_review, failed_review, failed_review])
    sleeps: list[float] = []

    run_dir = _orchestrator(
        tmp_path, direct, clock=lambda: 1000.0, sleep=sleeps.append
    ).run_to_completion("review config stop")

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    tickets = [item for item in state["tickets"] if item["task_id"] == "T1.1"]
    coder = next(item for item in reversed(tickets) if item.get("role") != "reviewer")
    reviews = _reviewer_tickets(state)
    assert len(direct.review_tickets) == 1
    assert len(reviews) == 1
    assert sleeps == []
    assert state["status"] == "needs_human"
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 0
    assert task["attempts"] == []
    assert task["failure_class"] == "config"
    assert task["failure_code"] == "model_config"
    assert task["retryable"] is False
    assert task["consumes_attempt"] is False
    assert task["will_retry"] is False
    assert task["final_attribution"] == "needs_human:config"
    assert coder["status"] == "DONE"
    assert coder["failure_class"] == "config"
    assert coder["final_attribution"] == "needs_human:config"
    assert reviews[0]["status"] == "NEEDS_HUMAN"
    assert reviews[0]["failure_class"] == "config"
    assert reviews[0]["final_attribution"] == "needs_human:config"
    assert reviews[0]["error"]
    assert state["last_failure"]["ticket"] == reviews[0]["id"]
    assert [item["id"] for item in state["tasks"] if item["status"] == "NEEDS_HUMAN"] == ["T1.1"]
    assert all(
        ticket["task_id"] == "T1.1"
        for ticket in state["tickets"]
        if ticket.get("role") in {"coder", "reviewer"}
    )
    assert len(tickets) == 2
    config_events = [event for event in events if event["event"] == "config_error"]
    assert len(config_events) == 1
    config_event = config_events[0]
    assert config_event["ticket"] == reviews[0]["id"]
    assert config_event["failure_class"] == "config"
    assert config_event["failure_code"] == "model_config"
    assert config_event["consumes_attempt"] is False
    assert config_event["will_retry"] is False
    assert config_event["final_attribution"] == "needs_human:config"
    finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    assert [event["status"] for event in finished] == ["DONE", "NEEDS_HUMAN"]
    assert all(event["final_attribution"] == "needs_human:config" for event in finished)
    assert not [event for event in events if event["event"] == "retry_scheduled"]
    assert secret not in str(state)
    assert secret not in str(events)
    assert "[REDACTED]" in str(finished[1])


def test_reviewer_invalid_verdict_error_is_redacted_and_bounded(tmp_path: Path) -> None:
    secret = "sk-review-invalid-verdict-secret"
    bad_review = {
        "returncode": 0,
        "pid": None,
        "result": {
            "files_modified": [],
            "evidence": [{"type": "log", "ref": "src/app.py", "summary": "invalid verdict"}],
            "payload": {"verdict": f"MAYBE {secret} {'x' * 2000}", "rubric": []},
            "self_report": "invalid verdict redaction test",
        },
    }
    direct = _ReviewPlanner([bad_review, bad_review, bad_review])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review invalid verdict redaction")

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "invalid_result"
    assert [ticket["status"] for ticket in reviews] == ["FAILED"] * 3
    assert all(ticket["error"] and len(ticket["error"]) <= 600 for ticket in reviews)
    assert all("[REDACTED]" in ticket["error"] for ticket in reviews)
    assert secret not in str(state)
    assert secret not in str(events)
    finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    assert all(event.get("error") is None or len(event["error"]) <= 600 for event in finished)


def test_reviewer_exception_is_executor_error_and_redacted(tmp_path: Path) -> None:
    secret = "sk-review-exception-evidence-secret"
    direct = _RaisingReviewPlanner(
        RuntimeError(f"reviewer transport crashed token={secret} {'y' * 2000}")
    )

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review exception redaction")

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert direct.calls == 3
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "executor_error"
    assert task["final_attribution"] == "exhausted"
    assert [ticket["status"] for ticket in reviews] == ["FAILED"] * 3
    assert all(ticket["error"] and len(ticket["error"]) <= 600 for ticket in reviews)
    assert all("[REDACTED]" in ticket["error"] for ticket in reviews)
    assert secret not in str(state)
    assert secret not in str(events)
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 2
    assert all(event["failure_code"] == "executor_error" for event in retries)


def test_reviewer_exception_preserves_short_windows_paths(tmp_path: Path) -> None:
    short_path = r"C:\a\b\c\file.toml"
    ordinary_path = r"D:\Users\Alice\workspace\project.toml"
    secret = "sk-review-windows-path-secret"
    direct = _RaisingReviewPlanner(
        RuntimeError(f"failed at {short_path} and {ordinary_path}: token={secret}")
    )

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review windows path redaction")

    state = _read_json(run_dir / "state.json")
    reviews = _reviewer_tickets(state)
    assert len(reviews) == 3
    assert all(short_path in ticket["error"] for ticket in reviews)
    assert all(ordinary_path in ticket["error"] for ticket in reviews)
    assert all("[REDACTED]" in ticket["error"] for ticket in reviews)
    assert secret not in str(state)


def _invalid_verdict_reply(verdict: Any) -> dict[str, Any]:
    reply: dict[str, Any] = json.loads(json.dumps(_review_reply("PASSED")))
    reply["result"]["payload"]["verdict"] = verdict
    return reply


def _all_unicode_escaped(text: str) -> str:
    return "".join(f"\\u{ord(character):04x}" for character in text)


def _slash_chain_key(word: str, width: int) -> str:
    return ("\\" * width).join(word)


_BASE_STRUCTURED_SECRET_SHAPES: tuple[tuple[str, Callable[[str], str]], ...] = (
    ("json", lambda secret: f'invalid {{"token": "{secret}"}}'),
    ("repr", lambda secret: f"invalid {{'token': '{secret}'}}"),
    ("escaped", lambda secret: f'invalid {{\\"token\\": \\"{secret}\\"}}'),
    ("nested", lambda secret: f'invalid {{"token": {{"nested": ["{secret}"]}}}}'),
    ("unicode", lambda secret: f'invalid {{"\\u0074oken": "{secret}"}}'),
    ("basic_auth", lambda secret: f"invalid Authorization: Basic {secret}"),
)

_HARDENED_SECRET_SHAPES: tuple[tuple[str, Callable[[str], str]], ...] = (
    (
        "digest_header",
        lambda secret: (
            'invalid Authorization: Digest username="Mufasa", realm="test", '
            f'nonce="n", uri="/dir", response="{secret}"'
        ),
    ),
    ("unknown_auth_scheme", lambda secret: f"invalid Authorization: ApiKey {secret}"),
    ("aws_secret_access_key", lambda secret: f'invalid {{"aws_secret_access_key": "{secret}"}}'),
    ("camel_secret_key", lambda secret: f'invalid {{"secretKey": "{secret}"}}'),
    ("camel_access_token", lambda secret: f'invalid {{"accessToken": "{secret}"}}'),
    ("x_api_key_header", lambda secret: f"invalid x-api-key: {secret}"),
    (
        "all_unicode_key",
        lambda secret: f'invalid {{"{_all_unicode_escaped("token")}": "{secret}"}}',
    ),
    (
        "pretty_json_scalar_newline",
        lambda secret: f'invalid {{\n  "token":\n    "{secret}"\n}}',
    ),
    (
        "pretty_json_nested_newline",
        lambda secret: (
            "invalid {\n"
            '  "context": [\n'
            "    {\n"
            '      "accessToken":\n'
            f'        "{secret}"\n'
            "    }\n"
            "  ]\n"
            "}"
        ),
    ),
    (
        "yaml_literal_secret_block",
        lambda secret: f"invalid config:\npassword: |\n  {secret}\nnext: ok",
    ),
    (
        "yaml_plain_secret_block",
        lambda secret: f"invalid config:\npassword:\n  {secret}\nnext: ok",
    ),
    (
        "yaml_inline_secret_continuation",
        lambda secret: f"invalid config:\npassword: first {secret}\n  second {secret}\nnext: ok",
    ),
    (
        "yaml_quoted_key_inline_continuation",
        lambda secret: f'invalid config:\n"password": first {secret}\n  second {secret}\nnext: ok',
    ),
    (
        "yaml_nested_mapping_secret",
        lambda secret: f"invalid config:\npassword:\n  value: {secret}\nnext: ok",
    ),
    (
        "yaml_nested_sequence_secret",
        lambda secret: f"invalid config:\ntoken:\n  - {secret}\n  - second\nnext: ok",
    ),
    (
        "yaml_tagged_secret",
        lambda secret: f"invalid config:\npassword: !!str {secret}\nnext: ok",
    ),
    (
        "yaml_anchored_secret",
        lambda secret: f"invalid config:\npassword: &anchor {secret}\nnext: ok",
    ),
    (
        "yaml_tagged_multiline_quoted",
        lambda secret: (
            f'invalid config:\npassword: !!str "first {secret}\n  second {secret}"\nnext: ok'
        ),
    ),
    (
        "python_triple_quoted_secret",
        lambda secret: f'invalid password = """{secret}\n  continued {secret}"""',
    ),
    (
        "python_parenthesized_triple_secret",
        lambda secret: f"invalid password = ('''{secret}\n  continued {secret}''')",
    ),
    (
        "python_prefixed_string_secret",
        lambda secret: f'invalid password = f"{secret} {secret}"',
    ),
    (
        "container_triple_quoted_secret",
        lambda secret: (
            f'invalid {{"password": ("""first {secret}\n  second {secret}""")}}\nnext: ok'
        ),
    ),
    (
        "repr_pretty_json_secret",
        lambda secret: repr(f'invalid {{\n  "token":\n    "{secret}"\n}}'),
    ),
    (
        "escaped_double_slash_chain_key",
        lambda secret: f'invalid {{"{_slash_chain_key("token", 2)}": "{secret}"}}',
    ),
    (
        "escaped_triple_slash_chain_key",
        lambda secret: f'invalid {{"{_slash_chain_key("token", 3)}": "{secret}"}}',
    ),
    (
        "yaml_indentless_sequence_plain",
        lambda secret: f"invalid config:\npassword:\n- {secret}\n- other\nnext: ok",
    ),
    (
        "yaml_indentless_sequence_quoted",
        lambda secret: f"invalid config:\npassword:\n- '{secret}'\n- other\nnext: ok",
    ),
    (
        "yaml_indentless_sequence_nested",
        lambda secret: f"invalid config:\nitems:\n  password:\n  - {secret}\n  - other\nnext: ok",
    ),
    (
        "yaml_anchor_defined_elsewhere",
        lambda secret: f"invalid config:\nbase: &pw {secret}\npassword: *pw\nnext: ok",
    ),
    (
        "yaml_anchor_flow_elsewhere",
        lambda secret: f"invalid config:\nbase: &pw {{value: {secret}}}\npassword: *pw\nnext: ok",
    ),
    (
        "yaml_anchor_nested_mapping",
        lambda secret: (
            f"invalid config:\nbase: &pw {{value: {secret}}}\npassword:\n  value: *pw\nnext: ok"
        ),
    ),
    (
        "yaml_anchor_nested_sequence",
        lambda secret: f"invalid config:\nbase: &pw [{secret}]\npassword:\n  - *pw\nnext: ok",
    ),
    (
        "yaml_anchor_inline_mapping",
        lambda secret: f"invalid config:\nbase: &pw {secret}\npassword: {{value: *pw}}\nnext: ok",
    ),
    (
        "yaml_anchor_inline_sequence",
        lambda secret: f"invalid config:\nbase: &pw {secret}\npassword: [*pw]\nnext: ok",
    ),
    (
        "yaml_anchor_nested_opaque",
        lambda secret: (
            f"invalid config:\nbase: &pw {{opaque: {secret}}}\npassword:\n  item: *pw\nnext: ok"
        ),
    ),
)

_STRUCTURED_SECRET_SHAPES = (*_BASE_STRUCTURED_SECRET_SHAPES, *_HARDENED_SECRET_SHAPES)


@pytest.mark.parametrize(
    ("shape", "render"),
    _STRUCTURED_SECRET_SHAPES,
    ids=[shape for shape, _ in _STRUCTURED_SECRET_SHAPES],
)
def test_reviewer_structured_verdict_secrets_are_redacted_everywhere(
    tmp_path: Path, shape: str, render: Callable[[str], str]
) -> None:
    secret = f"r5verdict{shape}secret1234567890"
    replies = [_invalid_verdict_reply(render(secret)) for _ in range(3)]
    direct = _ReviewPlanner(replies)
    sleeps: list[float] = []

    run_dir = _orchestrator(tmp_path, direct, sleep=sleeps.append).run_to_completion(
        f"review structured verdict {shape}"
    )

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert len(direct.review_tickets) == 3
    assert len(reviews) == 3
    assert sleeps == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "invalid_result"
    assert task["final_attribution"] == "exhausted"
    assert state["last_failure"]["failure_code"] == "invalid_result"
    assert [ticket["status"] for ticket in reviews] == ["FAILED"] * 3
    assert all("[REDACTED]" in ticket["error"] for ticket in reviews)
    assert all(secret not in ticket["prompt"] for ticket in reviews)
    assert secret not in str(state)
    assert secret not in str(events)
    assert len([event for event in events if event["event"] == "retry_scheduled"]) == 2


@pytest.mark.parametrize(
    ("shape", "render"),
    _STRUCTURED_SECRET_SHAPES,
    ids=[shape for shape, _ in _STRUCTURED_SECRET_SHAPES],
)
def test_reviewer_structured_exception_secrets_are_redacted_everywhere(
    tmp_path: Path, shape: str, render: Callable[[str], str]
) -> None:
    secret = f"r5exception{shape}secret1234567890"
    direct = _RaisingReviewPlanner(RuntimeError(f"upstream rejected {render(secret)}"))
    sleeps: list[float] = []

    run_dir = _orchestrator(tmp_path, direct, sleep=sleeps.append).run_to_completion(
        f"review structured exception {shape}"
    )

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert direct.calls == 3
    assert len(reviews) == 3
    assert sleeps == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "executor_error"
    assert task["final_attribution"] == "exhausted"
    assert state["last_failure"]["failure_code"] == "executor_error"
    assert [ticket["status"] for ticket in reviews] == ["FAILED"] * 3
    assert all("[REDACTED]" in ticket["error"] for ticket in reviews)
    assert all(secret not in ticket["prompt"] for ticket in reviews)
    assert secret not in str(state)
    assert secret not in str(events)
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 2
    assert all(event["failure_code"] == "executor_error" for event in retries)


def test_reviewer_config_structured_diagnostics_are_redacted(tmp_path: Path) -> None:
    message_secret = "r5configjsonsecret1234567890"
    stderr_secret = "r5configreprsecret1234567890"
    failed_review = {
        "returncode": 1,
        "pid": None,
        "result": None,
        "error": {
            "kind": "unrecognized_model",
            "message": f'provider rejected {{"token": "{message_secret}"}}',
        },
        "stderr": f"provider warning {{'secret': '{stderr_secret}'}}",
    }
    direct = _ReviewPlanner([failed_review, failed_review, failed_review])
    sleeps: list[float] = []

    run_dir = _orchestrator(tmp_path, direct, sleep=sleeps.append).run_to_completion(
        "review config structured diagnostics"
    )

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert len(direct.review_tickets) == 1
    assert len(reviews) == 1
    assert sleeps == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 0
    assert task["attempts"] == []
    assert task["failure_class"] == "config"
    assert task["failure_code"] == "model_config"
    assert task["consumes_attempt"] is False
    assert task["final_attribution"] == "needs_human:config"
    assert reviews[0]["status"] == "NEEDS_HUMAN"
    assert reviews[0]["failure_code"] == "model_config"
    assert "[REDACTED]" in task["diagnostic"]
    assert "[REDACTED]" in reviews[0]["diagnostic"]
    config_events = [event for event in events if event["event"] == "config_error"]
    assert len(config_events) == 1
    assert "[REDACTED]" in config_events[0]["diagnostic"]
    review_finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event["ticket"] == reviews[0]["id"]
    ]
    assert len(review_finished) == 1
    assert "[REDACTED]" in review_finished[0]["provider_error"]["message"]
    assert message_secret not in str(state)
    assert stderr_secret not in str(state)
    assert message_secret not in str(events)
    assert stderr_secret not in str(events)
    assert not [event for event in events if event["event"] == "retry_scheduled"]


@pytest.mark.parametrize(
    ("shape", "render"),
    _HARDENED_SECRET_SHAPES,
    ids=[shape for shape, _ in _HARDENED_SECRET_SHAPES],
)
def test_reviewer_config_hardened_diagnostics_are_redacted(
    tmp_path: Path, shape: str, render: Callable[[str], str]
) -> None:
    secret = f"r6config{shape}secret1234567890"
    message = render(secret)
    failed_review = {
        "returncode": 1,
        "pid": None,
        "result": None,
        "error": {"kind": "unrecognized_model", "message": f"provider rejected {message}"},
        "stderr": f"provider warning {message}",
    }
    direct = _ReviewPlanner([failed_review, failed_review, failed_review])
    sleeps: list[float] = []

    run_dir = _orchestrator(tmp_path, direct, sleep=sleeps.append).run_to_completion(
        f"review config hardened diagnostics {shape}"
    )

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert len(direct.review_tickets) == 1
    assert len(reviews) == 1
    assert sleeps == []
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 0
    assert task["attempts"] == []
    assert task["failure_class"] == "config"
    assert task["failure_code"] == "model_config"
    assert task["consumes_attempt"] is False
    assert task["final_attribution"] == "needs_human:config"
    assert reviews[0]["status"] == "NEEDS_HUMAN"
    assert "[REDACTED]" in task["diagnostic"]
    assert "[REDACTED]" in reviews[0]["diagnostic"]
    config_events = [event for event in events if event["event"] == "config_error"]
    assert len(config_events) == 1
    assert "[REDACTED]" in config_events[0]["diagnostic"]
    review_finished = [
        event
        for event in events
        if event["event"] == "ticket_finished" and event["ticket"] == reviews[0]["id"]
    ]
    assert len(review_finished) == 1
    assert "[REDACTED]" in review_finished[0]["provider_error"]["message"]
    assert secret not in str(state)
    assert secret not in str(events)
    assert not [event for event in events if event["event"] == "retry_scheduled"]


@pytest.mark.parametrize(
    ("verdict_factory", "expected_type"),
    [
        (lambda secret: {"token": secret}, "dict"),
        (lambda secret: ["token", secret], "list"),
        (lambda secret: None, "NoneType"),
        (lambda secret: 7, "int"),
        (lambda secret: True, "bool"),
    ],
    ids=["dict", "list", "none", "int", "bool"],
)
def test_reviewer_non_string_verdict_uses_bounded_invalid_result(
    tmp_path: Path, verdict_factory: Callable[[str], Any], expected_type: str
) -> None:
    secret = f"r5nonstring{expected_type.lower()}secret1234567890"
    verdict = verdict_factory(secret)
    replies = [_invalid_verdict_reply(verdict) for _ in range(3)]
    direct = _ReviewPlanner(replies)
    sleeps: list[float] = []

    run_dir = _orchestrator(tmp_path, direct, sleep=sleeps.append).run_to_completion(
        f"review non-string verdict {expected_type}"
    )

    state = _read_json(run_dir / "state.json")
    events = _events(run_dir)
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    reviews = _reviewer_tickets(state)
    assert len(direct.review_tickets) == 3
    assert len(reviews) == 3
    assert sleeps == []
    assert state["status"] == "needs_human"
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert task["failure_class"] == "contract"
    assert task["failure_code"] == "invalid_result"
    assert task["final_attribution"] == "exhausted"
    assert state["last_failure"]["failure_code"] == "invalid_result"
    assert state["last_failure"]["failure_class"] == "contract"
    assert [ticket["status"] for ticket in reviews] == ["FAILED"] * 3
    assert all(
        ticket["error"] == f"reviewer verdict invalid: non-string {expected_type}"
        for ticket in reviews
    )
    assert all(ticket["failure_code"] == "invalid_result" for ticket in reviews)
    retries = [event for event in events if event["event"] == "retry_scheduled"]
    assert len(retries) == 2
    assert all(event["failure_code"] == "invalid_result" for event in retries)
    assert not [event for event in events if event["event"] == "config_error"]
    assert secret not in str(state)
    assert secret not in str(events)


def test_reviewer_receives_implementation_evidence_and_normalizes_detail(
    tmp_path: Path,
) -> None:
    reply = _review_reply("PASSED")
    payload = dict(reply["result"]["payload"])
    payload["rubric"] = [{"item": "执行证据可核对", "result": "PASS", "detail": "原始命令退出码 0"}]
    reply = {**reply, "result": {**reply["result"], "payload": payload}}
    direct = _ReviewPlanner([reply])

    run_dir = _orchestrator(tmp_path, direct).run_to_completion("review evidence")

    state = _read_json(run_dir / "state.json")
    reviewer = _reviewer_tickets(state)[0]
    assert "实施证据（供核对原始命令、退出码与产物）" in reviewer["prompt"]
    assert '"summary": "created"' in reviewer["prompt"]
    rubric = next(item for item in reviewer["evidence"] if item["type"] == "rubric")
    assert rubric["summary"] == "PASS: 原始命令退出码 0"


@pytest.mark.parametrize(
    ("entry", "expected_ref", "expected_summary", "expected_line"),
    [
        (
            {
                "id": "scope",
                "title": "改动范围符合 allowed_files",
                "pass": True,
                "note": "仅修改允许的文件",
            },
            "改动范围符合 allowed_files",
            "PASS: 仅修改允许的文件",
            "- 改动范围符合 allowed_files: PASS — 仅修改允许的文件",
        ),
        (
            {
                "id": "assets",
                "title": "词书声明完整",
                "pass": False,
                "note": "缺少 cet6.json",
            },
            "词书声明完整",
            "FAIL: 缺少 cet6.json",
            "- 词书声明完整: FAIL — 缺少 cet6.json",
        ),
        (
            {
                "id": "android_scaffold",
                "status": "pass",
                "detail": "Gradle 与 MainActivity 可构建",
            },
            "android_scaffold",
            "pass: Gradle 与 MainActivity 可构建",
            "- android_scaffold: pass — Gradle 与 MainActivity 可构建",
        ),
        (
            {
                "id": "tc01_acceptance_mapping",
                "result": "PARTIAL",
                "note": "缺少原始退出码证据",
            },
            "tc01_acceptance_mapping",
            "PARTIAL: 缺少原始退出码证据",
            "- tc01_acceptance_mapping: PARTIAL — 缺少原始退出码证据",
        ),
    ],
)
def test_reviewer_evidence_and_artifact_support_real_rubric_shapes(
    tmp_path: Path,
    entry: dict[str, Any],
    expected_ref: str,
    expected_summary: str,
    expected_line: str,
) -> None:
    reply = _review_reply("PASSED")
    payload = dict(reply["result"]["payload"])
    payload["rubric"] = [entry]
    reply = {**reply, "result": {**reply["result"], "payload": payload}}

    run_dir = _orchestrator(tmp_path, _ReviewPlanner([reply])).run_to_completion("rubric shapes")

    state = _read_json(run_dir / "state.json")
    reviewer = _reviewer_tickets(state)[0]
    rubric = next(item for item in reviewer["evidence"] if item["type"] == "rubric")
    assert rubric["ref"] == expected_ref
    assert rubric["summary"] == expected_summary
    artifact = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert expected_line in artifact
