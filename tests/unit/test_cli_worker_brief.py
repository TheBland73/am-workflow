"""The CLI carrier receives the real role brief and an actionable report contract."""

from __future__ import annotations

import json
from pathlib import Path

from se.orchestrator import Orchestrator
from se.runtime import CliAgentExecutor


def test_cli_stdin_prompt_explains_envelope_and_schema(tmp_path: Path) -> None:
    executor = CliAgentExecutor("claude")
    argv, prompt = getattr(executor, "_argv_for")(
        tmp_path / "input.json",
        json.dumps({"ticket_data": {"schema": {"type": "object"}}}),
        tmp_path / "result.json",
    )
    assert argv
    assert prompt is not None
    assert "ticket_data.prompt" in prompt
    assert "ticket_data.schema" in prompt
    assert "files_modified" in prompt
    assert "evidence" in prompt
    assert "payload" in prompt
    assert "self_report" in prompt
    assert str(tmp_path / "result.json") in prompt


def test_coding_brief_carries_frozen_spec_design_tests_and_task(
    tmp_path: Path,
) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    for name, text in {
        "spec.md": "SPEC-BODY-42",
        "design.md": "DESIGN-BODY-42",
        "task.md": "TASK-BODY-42",
        "test.md": "TEST-BODY-42",
    }.items():
        (artifacts / name).write_text(text, encoding="utf-8")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"idea": "IDEA-BODY-42"}), encoding="utf-8"
    )
    prompt = getattr(Orchestrator, "_coding_prompt")(
        tmp_path,
        {"id": "T1.1", "allowed_files": ["src/app.py"], "anchors": {"test_cases": ["TC-01"]}},
        "coder",
    )
    for expected in (
        "IDEA-BODY-42",
        "SPEC-BODY-42",
        "DESIGN-BODY-42",
        "TASK-BODY-42",
        "TEST-BODY-42",
        "src/app.py",
        "TC-01",
    ):
        assert expected in prompt
