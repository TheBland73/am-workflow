"""Unit: evaluation failures preserve provider detail and classify causes (#81)."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor, ProviderError

pytestmark = pytest.mark.unit


def _finding(ticket: Mapping[str, Any]) -> dict[str, Any]:
    eid, seat = ticket["evaluation_id"], ticket["evaluation_seat"]
    rid = ticket["target"]["proposal_revision_id"]
    finding: dict[str, Any] = {"id": f"{eid}/{seat}/F01", "seat": seat, "severity": "blocking"}
    finding.update(kind="fixable", category="scope", claim="需要修订", rationale="缺少细节")
    finding.update(missing_material="", required_change="补充细节", status="open")
    finding.update(affected_goal_or_rule="G-01", target={"artifact": "proposal", "revision": rid})
    finding["target"].update(anchor="## Proposed Solution", quote="模板")
    finding["evidence"] = [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "模板"}]
    return finding


def _revise(base: Mapping[str, Any], change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    result: dict[str, Any] = dict(base["result"])
    result["payload"] = dict(result["payload"])
    change(result)
    return {**base, "result": result}


class _Planner(PlanningExecutor):
    def __init__(self, author_reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]) -> None:
        self._author_reply = author_reply

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        kind = ticket.get("response_kind")
        if kind == "evaluation_review":
            if ticket["evaluation_seat"] == "requirement" and ticket["round_no"] == 1:
                base = super().run(ticket, run_dir, on_start=on_start)

                def add(result: dict[str, Any]) -> None:
                    result["payload"]["findings"] = [_finding(ticket)]

                return _revise(base, add)
        elif kind == "evaluation_revision":
            return self._author_reply(ticket)
        return super().run(ticket, run_dir, on_start=on_start)


def _mutate(
    change: Callable[[dict[str, Any]], None],
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    def reply(ticket: Mapping[str, Any]) -> Mapping[str, Any]:
        return _revise(PlanningExecutor().run(ticket, Path(".")), change)

    return reply


def _run(
    root: Path, author_reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    orchestrator = Orchestrator(
        root / "runs",
        config=load_config(root / "missing.toml"),
        direct_executor=_Planner(author_reply),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _t, _r: 0,
    )
    run_dir = orchestrator.run_to_completion("评价错误保真验证")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    graph = json.loads((run_dir / "graph.json").read_text(encoding="utf-8"))
    lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    return state, graph, events


def _author_tickets(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [t for t in state["tickets"] if t.get("response_kind") == "evaluation_revision"]


def _limit(graph: Mapping[str, Any]) -> int:
    task = next(t for t in graph["tasks"] if t["id"] == "P-EVALUATION")
    return int(task.get("retry_limit", 3))


@pytest.mark.parametrize(
    ("error_payload", "expected_label"),
    [
        (
            {
                "kind": "contract",
                "attempts": 1,
                "status_code": None,
                "message": "模型响应被截断",
                "finish_reason": "length",
            },
            "(truncated, finish_reason=length)",
        ),
        (
            {
                "kind": "fatal",
                "attempts": 1,
                "status_code": 401,
                "message": "HTTP 401 fatal",
                "finish_reason": None,
            },
            "kind=fatal attempts=1 status_code=401 finish_reason=None",
        ),
    ],
)
def test_provider_failure_detail_is_persisted_in_ticket_and_events(
    tmp_path: Path, error_payload: dict[str, Any], expected_label: str
) -> None:
    outcome = {"returncode": 1, "pid": None, "result": None, "error": error_payload}
    state, graph, events = _run(tmp_path, lambda _t: outcome)

    assert state["status"] == "needs_human"
    tickets = _author_tickets(state)
    assert len(tickets) == _limit(graph)
    finished = {str(e["ticket"]): e for e in events if e.get("event") == "ticket_finished"}
    for ticket in tickets:
        error = ticket["error"]
        assert error.startswith("evaluation provider failed")
        assert expected_label in error
        assert error_payload["message"] in error
        assert "evaluation envelope invalid" not in error.lower()
        assert ticket["provider_error"] == error_payload
        event = finished[str(ticket["id"])]
        assert event["error"] == error
        assert event["provider_error"] == error_payload
        assert any(
            e.get("event") == "outcome_derived"
            and e.get("ticket") == ticket["id"]
            and e.get("outcome") == "FAIL_CONTRACT"
            and e.get("reason") == error
            for e in events
        )


def test_non_provider_failures_are_distinct_and_do_not_invent_provider_error(
    tmp_path: Path,
) -> None:
    def no_result(_ticket: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"returncode": 1, "pid": None, "result": None}

    scenarios: list[tuple[str, Callable[[Mapping[str, Any]], Mapping[str, Any]], str]] = [
        ("result-none", no_result, "mapping"),
        (
            "files-modified",
            _mutate(lambda result: result.update(files_modified=[{"path": "x"}])),
            "files_modified",
        ),
        (
            "payload-not-object",
            _mutate(lambda result: result.update(payload=["x"])),
            "payload",
        ),
        (
            "payload-fields",
            _mutate(lambda result: result.update(payload={"proposal_content": "x"})),
            "fields",
        ),
        (
            "author-response",
            _mutate(lambda result: result["payload"].update(author_response={"bad": True})),
            "invalid evaluation payload",
        ),
    ]
    messages: list[str] = []
    for name, reply, token in scenarios:
        root = tmp_path / name
        root.mkdir()
        state, graph, events = _run(root, reply)
        tickets = _author_tickets(state)
        assert state["status"] == "needs_human"
        assert len(tickets) == _limit(graph)
        for ticket in tickets:
            error = ticket["error"]
            assert token in error.lower()
            assert "provider" not in error.lower()
            assert "evaluation envelope invalid" not in error.lower()
            assert "provider_error" not in ticket
        assert all("provider_error" not in e for e in events)
        messages.append(tickets[0]["error"])
    assert len(set(messages)) == len(messages)


def test_default_planning_evaluation_still_passes(tmp_path: Path) -> None:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _t, _r: 0,
    )
    run_dir = orchestrator.run_to_completion("离线正常评价回归")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]

    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"
    assert state["evaluation"]["current_acceptance_id"] == "acceptance-0001"
    assert all(t.get("status") == "DONE" for t in state["tickets"])
    assert all("error" not in t and "provider_error" not in t for t in state["tickets"])
    finished = [e for e in events if e.get("event") == "ticket_finished"]
    assert finished and all("error" not in e and "provider_error" not in e for e in finished)
    derived = [e for e in events if e.get("event") == "outcome_derived"]
    assert all(e.get("outcome") == "PASS" for e in derived if e.get("ticket"))


def test_provider_error_finish_reason_is_optional() -> None:
    default = ProviderError("fatal", "x", attempts=1, status_code=401)
    assert default.finish_reason is None
    truncated = ProviderError("contract", "x", attempts=1, finish_reason="length")
    assert truncated.finish_reason == "length"
