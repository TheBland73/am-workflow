"""Unit: #39a multi-round discussion runner via public Orchestrator entry."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


class _ScriptedDiscussion(PlanningExecutor):
    """Return scripted speech payloads and record every discussion ticket."""

    def __init__(self, *, risks: Mapping[int, str] | None = None, stop: bool = False) -> None:
        self._risks = dict(risks or {})
        self._stop = stop
        self.tickets: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        self.tickets.append(dict(ticket))
        outcome = super().run(ticket, run_dir, on_start=on_start)
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        round_no = int(ticket["round"])
        payload["risk"] = self._risks.get(round_no, "")
        payload["stop"] = self._stop if ticket["role"] == "planner" else False
        result["payload"] = payload
        return dict(outcome, result=result)


def _run(tmp_path: Path, executor: _ScriptedDiscussion) -> Path:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=executor,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    return orchestrator.run_to_completion("discussion unit")


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def test_converged_round_dispatches_three_speech_tickets(tmp_path: Path) -> None:
    executor = _ScriptedDiscussion()
    run_dir = _run(tmp_path, executor)

    assert [(t["role"], t["round"], t["utterance_id"]) for t in executor.tickets] == [
        ("pm", 1, "pm-R1"),
        ("architect", 1, "architect-R1"),
        ("planner", 1, "planner-R1"),
    ]
    assert "第 1 轮讨论开始：无上一轮记录。" in executor.tickets[0]["prompt"]
    assert "### pm-R1" in executor.tickets[1]["discussion_transcript"]
    assert "### architect-R1" in executor.tickets[2]["discussion_transcript"]
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    discussion_tickets = [t for t in state["tickets"] if t.get("kind") == "discussion"]
    assert [t["id"] for t in discussion_tickets] == [
        "P-DISCUSSION-a1-pm-R1",
        "P-DISCUSSION-a1-architect-R1",
        "P-DISCUSSION-a1-planner-R1",
    ]
    assert all(t["status"] == "DONE" and t["input_hash"] for t in discussion_tickets)
    text = (run_dir / "artifacts" / "discussion.md").read_text(encoding="utf-8")
    assert text.count("## R1") == 1
    assert text.count("## open_questions") == 1
    assert "无" in text.split("## open_questions", 1)[1]
    assert "doc_status: frozen" in text


def test_stop_rule_ends_after_one_complete_round_with_risks(tmp_path: Path) -> None:
    executor = _ScriptedDiscussion(risks={1: "未决风险", 2: "未决风险"}, stop=True)
    run_dir = _run(tmp_path, executor)

    assert len(executor.tickets) == 3
    assert {t["round"] for t in executor.tickets} == {1}
    text = (run_dir / "artifacts" / "discussion.md").read_text(encoding="utf-8")
    assert "## R2" not in text
    assert "## open_questions" in text
    tail = text.split("## open_questions", 1)[1]
    assert "未决风险" in tail
    for field in ("question:", "positions:", "default_choice:", "recheck_trigger:", "rechecker:"):
        assert field in tail, field
    assert "进入 P-REQUIREMENT 前" in tail


class _InvalidOnceDiscussion(_ScriptedDiscussion):
    def __init__(self) -> None:
        super().__init__()
        self.injected = False

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket.get("kind") != "discussion" or self.injected:
            return outcome
        self.injected = True
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        payload["response_to"] = "pm-R99"
        result["payload"] = payload
        return dict(outcome, result=result)


def test_invalid_response_to_fails_attempt_and_retries(tmp_path: Path) -> None:
    executor = _InvalidOnceDiscussion()
    run_dir = _run(tmp_path, executor)

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    task = next(item for item in state["tasks"] if item["id"] == "P-DISCUSSION")
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT", "PASS"]
    tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
    assert [item["attempt_no"] for item in tickets] == [1, 2, 2, 2]
    assert [item["status"] for item in tickets] == ["FAILED", "DONE", "DONE", "DONE"]
    text = (run_dir / "artifacts" / "discussion.md").read_text(encoding="utf-8")
    assert "pm-R99" not in text
    assert text.count("### pm-R1") == 1
