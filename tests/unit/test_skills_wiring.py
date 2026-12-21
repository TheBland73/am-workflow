"""Wiring: skill prompts reach reviewer and pre-dispatch reloads reject tampering (#150)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import load_config
from se.orchestrator import Orchestrator
from se.roles import load_roles
from se.skills import SKILL_TEXT, install_skill

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "roles"
SKILLS = ROOT / "skills"
BUILTIN = "code-review-checklist"


def _config(tmp_path: Path, roles_dir: Path, harness: str = "") -> Path:
    path = tmp_path / "se.toml"
    path.write_text(
        f"[paths]\nroles_dir = {json.dumps(str(roles_dir))}\n\n{harness}\n", encoding="utf-8"
    )
    return path


def _enable_skill(role_yaml: Path, skill: str) -> None:
    text = role_yaml.read_text(encoding="utf-8")
    assert "skills: []" in text
    role_yaml.write_text(text.replace("skills: []", f"skills:\n  - {skill}"), encoding="utf-8")


def _copy_builtin_tree(tmp_path: Path) -> tuple[Path, Path]:
    roles, skills = tmp_path / "roles", tmp_path / "skills"
    shutil.copytree(ROLES, roles)
    shutil.copytree(SKILLS, skills)
    return roles, skills


def test_enabled_builtin_skill_text_reaches_reviewer_ticket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_harness_toml
) -> None:
    monkeypatch.chdir(tmp_path)
    roles, _ = _copy_builtin_tree(tmp_path)
    _enable_skill(roles / "reviewer" / "role.yaml", BUILTIN)
    config_path = _config(tmp_path, roles, fake_harness_toml(tmp_path / "harness"))

    run_dir = se.run(
        "build a calculator", config=load_config(config_path), runs_dir=tmp_path / "runs"
    )
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    reviewer = next(ticket for ticket in state["tickets"] if ticket["role"] == "reviewer")

    assert state["status"] == "completed"
    assert reviewer["status"] == "DONE"
    assert "code-review-checklist" in reviewer["system"]
    assert "CR-01" in reviewer["system"] and "CR-08" in reviewer["system"]
    assert "CR-01" not in load_roles(root=ROLES)["reviewer"].prompt


def test_dispatch_revalidates_skill_before_running_ticket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    roles, skills = _copy_builtin_tree(tmp_path)
    source = tmp_path / "source" / "demo-guard"
    source.mkdir(parents=True)
    body = "# demo-guard\n\nOnly inspect; never execute.\n"
    (source / SKILL_TEXT).write_text(body, encoding="utf-8", newline="\n")
    manifest = {
        "schema_version": 1,
        "kind": "text",
        "name": "demo-guard",
        "version": "1.0.0",
        "source": "local:test",
        "capabilities": ["fs:read"],
        "roles": ["coder"],
        "compatibility": ">=0.1.0 <1.0.0",
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }
    (source / "skill.json").write_text(json.dumps(manifest), encoding="utf-8")
    install_skill(source, root=skills)
    _enable_skill(roles / "coder" / "role.yaml", "demo-guard")
    config_path = _config(tmp_path, roles)

    class _NeverRun:
        calls = 0

        def run(self, ticket: Mapping[str, Any], run_dir: Path) -> Mapping[str, Any]:
            self.calls += 1
            return {}

    executor = _NeverRun()
    orchestrator = Orchestrator(
        tmp_path / "runs", config=load_config(config_path), executor=executor, probe=lambda t, r: 0
    )
    ticket = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    run_dir = orchestrator.start("tamper guard", tickets=[ticket])
    load_roles()  # valid before tampering
    (skills / "demo-guard" / SKILL_TEXT).write_text(
        body + "tampered\n", encoding="utf-8", newline="\n"
    )

    with pytest.raises(ValueError, match="SHA-256"):
        orchestrator.run_once()

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert executor.calls == 0
    assert state["tickets"][0]["status"] == "QUEUED"
    assert not [event for event in events if event["event"] == "ticket_dispatched"]


def test_offline_ab_evaluation_is_deterministic_and_passes() -> None:
    script = ROOT / "tools" / "eval" / "code_review_skill_ab.py"
    outputs = []
    for _ in range(2):
        completed = subprocess.run(
            [sys.executable, str(script)], cwd=ROOT, capture_output=True, text=True, check=False
        )
        assert completed.returncode == 0, completed.stderr
        outputs.append(completed.stdout)

    assert outputs[0] == outputs[1]
    report = json.loads(outputs[0])
    assert report["kind"] == "deterministic prompt-coverage ablation"
    assert report["baseline"]["score"] == 0.0
    assert report["enabled"]["score"] == 1.0
    assert report["enabled"]["caught_count"] == report["expected_finding_count"] == 7
    assert report["delta"] == 1.0 and report["passed"] is True
    assert report["checklist_controls"]["missing_from_enabled"] == []
    assert "NOT an online model-quality benchmark" in " ".join(report["limitations"])
