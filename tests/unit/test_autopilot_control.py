"""Explicitly delegated runs can continue past a completed evaluation waiver."""

from __future__ import annotations

from pathlib import Path

from se.orchestrator._internal.control import parse_command
from se.orchestrator._internal.orchestrator import Orchestrator


def _waiting_state() -> dict:
    return {
        "evaluation": {
            "current_evaluation_id": "eval-0001",
            "waiting_human": {"evaluation_id": "eval-0001", "reason": "needs_human"},
        }
    }


def test_autopilot_records_an_explicit_accept_condition(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SE_AUTOPILOT", "1")
    Orchestrator._maybe_enqueue_autopilot_decision(tmp_path, _waiting_state())
    command = parse_command(tmp_path / "control" / "autopilot-eval-0001.json")
    assert command.kind == "evaluation-decision"
    assert command.payload["evaluation_id"] == "eval-0001"
    assert command.payload["decision"] == "accept"
    assert command.payload["reason"]
    assert command.payload["required_changes"]


def test_autopilot_is_opt_in_and_does_not_duplicate_a_waiver(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SE_AUTOPILOT", raising=False)
    Orchestrator._maybe_enqueue_autopilot_decision(tmp_path, _waiting_state())
    assert not (tmp_path / "control").exists()
    monkeypatch.setenv("SE_AUTOPILOT", "true")
    Orchestrator._maybe_enqueue_autopilot_decision(tmp_path, _waiting_state())
    target = tmp_path / "control" / "autopilot-eval-0001.json"
    original = target.read_bytes()
    Orchestrator._maybe_enqueue_autopilot_decision(tmp_path, _waiting_state())
    assert target.read_bytes() == original
