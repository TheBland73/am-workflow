"""Unit smoke tests for the single CI workflow configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _workflow() -> dict[str, Any]:
    files = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    assert len(files) == 1
    data: Any = yaml.safe_load(files[0].read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _run_text(job: dict[str, Any]) -> str:
    return "\n".join(
        str(step.get("run", "")) for step in job.get("steps", []) if isinstance(step, dict)
    )


def test_single_workflow_has_python_matrix_and_full_gates():
    data = _workflow()
    jobs = data["jobs"]
    python_jobs = [
        job
        for job in jobs.values()
        if {"ubuntu-latest", "windows-latest"}
        <= set(job.get("strategy", {}).get("matrix", {}).get("os", []))
    ]
    assert len(python_jobs) == 1
    job = python_jobs[0]
    assert job["runs-on"].strip() == "${{ matrix.os }}"
    text = _run_text(job)
    for command in (
        "uv sync --locked",
        "ruff check .",
        "ruff format --check .",
        "mypy src/se",
        "pytest -q",
        "npm ci --prefix src/ui",
        "npm --prefix src/ui run build",
    ):
        assert command in text
    assert "||" not in text


def test_ui_and_offline_e2e_jobs_are_real_commands():
    data = _workflow()
    jobs = data["jobs"]
    ui = jobs["ui"]
    e2e = jobs["e2e"]
    assert ui["runs-on"] == "ubuntu-latest"
    ui_text = _run_text(ui)
    for command in (
        "npm ci --prefix src/ui",
        "npm --prefix src/ui run build",
        "npm --prefix src/ui test",
    ):
        assert command in ui_text
    assert e2e["runs-on"] == "ubuntu-latest"
    e2e_text = _run_text(e2e)
    assert "uv sync --locked" in e2e_text
    assert "pytest -m e2e" in e2e_text
    assert "API_KEY" not in e2e_text and "secrets." not in e2e_text
    assert "scripts/gen_schemas.py" not in _run_text(ui) + _run_text(e2e) + _run_text(
        jobs["python"]
    )
