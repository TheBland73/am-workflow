"""Unit: #23 roles loader strictness and planning-prompt migration.

Only package-root public entries are imported (CLAUDE.md #3/#4): the test drives
``se.roles.load_roles`` and compares the model-visible system prompts through
``se.runtime.planning_request``.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from se.roles import load_roles
from se.runtime import planning_request

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "roles"
ROLE_CODES = {
    "architect",
    "coder",
    "evaluator",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
}
PROMPT_ROLE = {
    "P-PROPOSAL": "pm",
    "P-REQUIREMENT": "pm",
    "P-SPEC": "pm",
    "P-DESIGN": "architect",
    "P-TEST": "tester",
    "P-TASK": "planner",
}


def _copy_roles(tmp_path: Path) -> Path:
    target = tmp_path / "roles"
    shutil.copytree(ROLES, target)
    return target


def test_loads_exactly_the_eight_roles() -> None:
    roles = load_roles()
    assert set(roles) == ROLE_CODES
    for role in roles.values():
        assert role.prompt.strip(), role.code
        assert role.output_schema["type"] == "object", role.code


def test_executor_harness_and_capabilities_follow_d041() -> None:
    roles = load_roles()
    assert roles["pm"].executor == "direct"
    assert roles["pm"].harness is None
    assert roles["pm"].capabilities == ()
    assert roles["reviewer"].capabilities == ()
    assert roles["coder"].executor == "cli"
    assert roles["coder"].harness == "claude"
    assert "fs:write" in roles["coder"].capabilities
    assert "shell" in roles["fixer"].capabilities
    assert roles["evaluator"].executor == "direct"
    assert roles["evaluator"].harness is None
    assert roles["evaluator"].capabilities == ()
    assert set(roles["evaluator"].outputs) == {"evaluation_review"}
    assert set(roles["pm"].outputs) == {"goal", "proposal", "requirement", "spec"}


def test_planning_system_prompt_is_the_role_file_text() -> None:
    """Migrated prompts are still what the model receives, verbatim."""
    prompts = {role.code: role.prompt for role in load_roles().values()}
    for task_id, role_code in PROMPT_ROLE.items():
        system = planning_request(task_id)["system"]
        assert system in prompts[role_code], (task_id, role_code)


def test_evaluator_system_prompts_require_explicit_output_binding() -> None:
    from se.evaluation import EVALUATION_SEATS, evaluator_system_prompt

    for seat in EVALUATION_SEATS:
        system = evaluator_system_prompt(seat)
        assert "review_id=<evaluation_id>/<seat>/R<round_no>" in system
        assert "prior_finding_reviews" in system
        assert "不得漏写、多写或复核其他席位" in system


def test_pm_author_revision_prompt_requires_output_binding() -> None:
    prompt = load_roles()["pm"].prompt
    assert "输出绑定" in prompt
    assert "human_decision_id 无人工决定时为 null" in prompt
    assert "不得照抄示例占位符或沿用旧轮次/旧评价编号" in prompt


def test_unknown_top_level_field_is_rejected(tmp_path: Path) -> None:
    yaml_text = (ROLES / "pm" / "role.yaml").read_text(encoding="utf-8") + "foo: 1\n"
    target = _copy_roles(tmp_path)
    (target / "pm" / "role.yaml").write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValueError, match="未知字段"):
        load_roles(root=target, default_harness="claude")


def test_direct_role_rejects_harness(tmp_path: Path) -> None:
    yaml_text = (ROLES / "pm" / "role.yaml").read_text(encoding="utf-8") + "harness: claude\n"
    target = _copy_roles(tmp_path)
    (target / "pm" / "role.yaml").write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValueError, match="direct 角色不得声明 harness"):
        load_roles(root=target, default_harness="claude")


def test_cli_role_without_harness_or_default_is_rejected(tmp_path: Path) -> None:
    yaml_text = "\n".join(
        line
        for line in (ROLES / "coder" / "role.yaml").read_text(encoding="utf-8").splitlines()
        if not line.startswith("harness:")
    )
    target = _copy_roles(tmp_path)
    (target / "coder" / "role.yaml").write_text(yaml_text + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="必须声明 harness"):
        load_roles(root=target, default_harness=None)


def test_unknown_capability_is_rejected(tmp_path: Path) -> None:
    yaml_text = (
        (ROLES / "pm" / "role.yaml")
        .read_text(encoding="utf-8")
        .replace("capabilities: []", "capabilities:\n  - fs:exec")
    )
    target = _copy_roles(tmp_path)
    (target / "pm" / "role.yaml").write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValueError, match="未知能力"):
        load_roles(root=target, default_harness="claude")
