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


def _orchestrator(tmp_path: Path, direct: PlanningExecutor) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_Coder(),
        direct_executor=direct,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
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
    assert [event["failure_class"] for event in reviews] == ["normal", "normal"]
    assert [event["failure_reason"] for event in reviews] == ["complete_result"] * 2
    assert all(event["will_retry"] is False for event in reviews)
    assert all(event["next_retry_at"] is None for event in reviews)
    assert [event["final_attribution"] for event in reviews] == ["success", "success"]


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
    assert [event["failure_code"] for event in reviews] == ["invalid_result"] * 3
    assert all("reviewer executor exit 1" in event["failure_reason"] for event in reviews)
    assert all(event["will_retry"] is False for event in reviews)
    assert all(event["next_retry_at"] is None for event in reviews)
    assert [event["final_attribution"] for event in reviews] == ["exhausted"] * 3
