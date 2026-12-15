"""e2e: #144 real ``se run`` subprocess executes role variants and rejects bad ones."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
VARIANTS = ROOT / "examples" / "role-variants"


def _run_cli(cwd: Path, idea: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), env.get("PYTHONPATH")) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", idea],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_se_run_executes_configured_role_variant(tmp_path: Path, fake_harness_toml) -> None:
    toml_text = (
        fake_harness_toml(tmp_path / "harness")
        + "\n\n[roles]\n"
        + f'variants_dir = "{VARIANTS.as_posix()}"\n'
        + 'enabled = ["coder-python", "reviewer-strict"]\n'
        + 'coding_role = "coder-python"\n'
        + 'review_role = "reviewer-strict"\n'
    )
    (tmp_path / "se.toml").write_text(toml_text, encoding="utf-8")

    completed = _run_cli(tmp_path, "用角色变体完成端到端运行")
    assert completed.returncode == 0, completed.stderr
    run_id = completed.stdout.strip()
    run_dir = tmp_path / "runs" / run_id

    state = _read_json(run_dir / "state.json")
    assert state["status"] == "completed"
    coding_ticket = next(
        t for t in state["tickets"] if t["task_id"] == "T1.1" and t["executor"] == "cli"
    )
    review_ticket = next(
        t for t in state["tickets"] if t["task_id"] == "T1.1" and t["executor"] == "direct"
    )
    assert coding_ticket["role"] == "coder-python"
    assert "Python 3.13" in coding_ticket["system"]
    assert review_ticket["role"] == "reviewer-strict"
    assert "reviewer-strict" in review_ticket["system"]

    input_pkg = _read_json(run_dir / "logs" / coding_ticket["id"] / "input.json")
    assert input_pkg["ticket"]["role"] == "coder-python"
    assert input_pkg["ticket"]["role_version"] == "1.0.0"

    manifest = _read_json(run_dir / "manifest.json")
    role_map = {entry["role"]: entry for entry in manifest["roles"]}
    assert {"coder-python", "reviewer-strict"} <= set(role_map)
    assert role_map["coder-python"]["extends"] == "coder"

    review_md = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert "author_role: reviewer-strict" in review_md
    changelog_entry = _read_json(run_dir / "artifacts" / "changelog.ndjson")
    assert changelog_entry["agent_role"] == "coder-python"


def test_se_run_fails_startup_on_invalid_variant_config(tmp_path: Path, fake_harness_toml) -> None:
    bad_dir = tmp_path / "bad_variants" / "broken-variant"
    bad_dir.mkdir(parents=True)
    (bad_dir / "role.yaml").write_text(
        'extends: reviewer\nversion: "1.0.0"\nexecutor: cli\n', encoding="utf-8"
    )

    toml_text = (
        fake_harness_toml(tmp_path / "harness")
        + "\n\n[roles]\n"
        + f'variants_dir = "{(tmp_path / "bad_variants").as_posix()}"\n'
    )
    (tmp_path / "se.toml").write_text(toml_text, encoding="utf-8")

    completed = _run_cli(tmp_path, "非法变体应启动失败")
    assert completed.returncode != 0
    assert "不得变更" in completed.stderr or "broken-variant" in completed.stderr
    assert not (tmp_path / "runs").exists()
