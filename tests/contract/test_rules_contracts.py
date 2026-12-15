"""Contract tests for A1–A7 / B1–B5 specs, templates, examples, and v1 preservation."""

from __future__ import annotations

from pathlib import Path

import pytest

import se
from se.config import load_config
from se.contracts import RULE_FILE_KEYS, RULE_SPECS, check_rules, validate_rule_file
from se.roles import load_roles

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]


def test_rule_catalog_templates_and_config_vocabulary_match() -> None:
    assert tuple(RULE_SPECS) == RULE_FILE_KEYS
    for key, spec in RULE_SPECS.items():
        template_path = ROOT / spec.template
        assert template_path.is_file(), (key, spec.template)
        assert spec.layer == "dev"
        # Every config-accepted rule key must match RULE_FILE_KEYS cleanly.
        assert key in RULE_FILE_KEYS


def test_v2_selective_example_passes_strict_validation() -> None:
    example = ROOT / "examples" / "rules" / "v2-selective"
    result = check_rules(example)
    assert result.ok is True, result.errors
    assert set(result.checked) == set(RULE_FILE_KEYS)
    assert result.skipped == ()


def test_v1_minimal_example_and_repo_defaults_preserve_v1_run_behavior(
    tmp_path: Path, fake_harness_toml
) -> None:
    v1_example = ROOT / "examples" / "rules" / "v1-minimal"
    rule_result = check_rules(v1_example)
    assert rule_result.ok is True
    assert rule_result.checked == ()
    assert rule_result.errors == ()

    # Old se.toml without [rules] produces identical Config() defaults and runs
    # the exact v1 planning + coding flow untouched.
    cfg_path = tmp_path / "se.toml"
    cfg_path.write_text(fake_harness_toml(tmp_path / "harness") + "\n", encoding="utf-8")
    cfg = load_config(cfg_path)
    assert cfg.rules.enabled == ()
    run_dir = se.run("v1 regression check", config=cfg, runs_dir=tmp_path / "runs")
    assert (run_dir / "artifacts" / "task.md").is_file()
    assert (run_dir / "artifacts" / "requirement.md").is_file()
    assert not (run_dir / "artifacts" / "PRD.md").exists()
    assert not (run_dir / "artifacts" / "HANDOFF.md").exists()


def test_repo_dev_layer_rule_files_and_roles_remain_consistent() -> None:
    for key, path in (
        ("agents", ROOT / "docs" / "AGENTS.md"),
        ("constraints", ROOT / "docs" / "CONSTRAINTS.md"),
        ("context", ROOT / "docs" / "CONTEXT.md"),
    ):
        res = validate_rule_file(key, path)
        assert res.ok is True, (key, res.errors)

    spec_artifacts = (ROOT / "docs" / "spec-artifacts.md").read_text(encoding="utf-8")
    for code in ("A1", "A2", "A3", "A4", "A5", "A6", "A7", "B1", "B2", "B3", "B4", "B5"):
        assert f"**{code}**" in spec_artifacts, code

    # Frozen v1 role contracts and prompts must remain loadable and intact.
    roles = load_roles()
    assert set(roles) == {"architect", "coder", "fixer", "planner", "pm", "reviewer", "tester"}
