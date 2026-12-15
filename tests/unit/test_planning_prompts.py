"""Unit: 15e planning prompts carry system / prompt / ``{artifact, content}``.

Only the ``se.runtime`` package root is imported (CLAUDE.md #3/#4). The frozen
``tools/verify/ticket_15e.py`` covers the end-to-end dispatch and artifact
write; this test pins the request contract the provider consumes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from se.runtime import PLANNING_OUTPUT_SCHEMA, planning_request

pytestmark = pytest.mark.unit

TASKS = {
    "P-DISCUSSION": "discussion.md",
    "P-PROPOSAL": "proposal.md",
    "P-REQUIREMENT": "requirement.md",
    "P-SPEC": "spec.md",
    "P-DESIGN": "design.md",
    "P-TEST": "test.md",
    "P-TASK": "task.md",
}

#: The fixed headings PlanningExecutor.verify (the C-domain doc gate) requires.
GATE_HEADINGS = {
    "P-DISCUSSION": (
        "## R1",
        "### pm-R1",
        "### architect-R1",
        "### planner-R1",
        "## open_questions",
    ),
    "P-PROPOSAL": ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"),
    "P-REQUIREMENT": (
        "## 背景与目标",
        "## 核心用户故事",
        "### REQ-01",
        "## Out of Scope",
        "## 验收标准",
    ),
    "P-SPEC": ("## 1. 接口定义", "## 2. 业务状态机与规则", "## 3. 边界条件与错误码"),
    "P-DESIGN": ("## 1. 架构总览", "## 2. 模块划分与依赖", "## 3. 核心数据结构"),
    "P-TEST": ("### TC-01",),
    "P-TASK": ("## Phase 1",),
}

FRONTMATTER_FIELDS = (
    "doc_id:",
    "type:",
    "doc_status:",
    "version:",
    "depends_on:",
    "author_role:",
    "created_at:",
)


def test_schema_is_exactly_artifact_and_content_strings() -> None:
    properties = PLANNING_OUTPUT_SCHEMA["properties"]
    assert set(properties) == {"artifact", "content"}
    assert properties["artifact"]["type"] == "string"
    assert properties["content"]["type"] == "string"
    assert PLANNING_OUTPUT_SCHEMA["required"] == ["artifact", "content"]


@pytest.mark.parametrize(("task_id", "artifact"), TASKS.items())
def test_each_planning_ticket_has_a_complete_request(
    task_id: str, artifact: str, tmp_path: Path
) -> None:
    request = planning_request(task_id, idea="做一个待办清单", run_dir=tmp_path)

    system = request["system"]
    prompt = request["prompt"]
    assert system.strip(), task_id
    assert prompt.strip(), task_id
    assert request["schema"] is PLANNING_OUTPUT_SCHEMA
    assert artifact in system
    assert artifact in prompt
    for field in FRONTMATTER_FIELDS:
        assert field in system, (task_id, field)
    for heading in GATE_HEADINGS[task_id]:
        assert heading in system, (task_id, heading)
    assert "【你是谁】" in system and "【你要产出什么】" in system and "【输出形状】" in system


def test_task_skeleton_is_parseable(tmp_path: Path) -> None:
    """The exact task-item line must survive into the prompt verbatim."""
    system = planning_request("P-TASK", idea="x", run_dir=tmp_path)["system"]
    line = (
        "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
        "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
        "retry-limit: 3; scope: app -->"
    )
    assert line in system
    assert "allowed-files 不能为空" in system
    assert "test.md 中\n   真实存在的 TC 编号" in system


def test_test_skeleton_has_executable_commands(tmp_path: Path) -> None:
    """The TC block must be parseable and the probe must not rely on state.json."""
    system = planning_request("P-TEST", idea="x", run_dir=tmp_path)["system"]
    assert "### TC-01" in system
    assert "deploy_cmd: python -c" in system
    assert "probe_cmd: python -c" in system
    assert "src/app.py" in system
    assert "不许依赖 state.json" in system


def test_dependent_ticket_receives_upstream_context(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "discussion.md").write_text("上游讨论正文", encoding="utf-8")
    (artifacts / "proposal.md").write_text("上游提案正文", encoding="utf-8")

    prompt = planning_request("P-REQUIREMENT", idea="x", run_dir=tmp_path)["prompt"]

    assert "上游提案正文" in prompt
    assert "上游讨论正文" in prompt
    # Upstream labels use the doc id, not the filename, so the only artifact
    # filename in the prompt is the one this ticket must produce.
    assert "requirement.md" in prompt


def test_unknown_task_id_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(KeyError, match="不是规划票"):
        planning_request("T1.1", idea="x", run_dir=tmp_path)
