"""角色提示词质量约束：按模块覆盖拆任务、设计写交付形态、无入口必明说、PM 与覆盖口径一致。

这里是提示词级的回归守卫：一次 run 只产出库、没有可运行入口，直接原因写在提示词里，
所以这些字样一旦被改回去，必须有用例先红。
"""
from __future__ import annotations

import pytest

from app.engine.roles.seed import ROLES
from app.engine.templates import role_fields, role_fingerprint


def _prompt(role_key: str) -> str:
    return next(role["system_prompt"] for role in ROLES if role["role_key"] == role_key)


def test_task_breaker_covers_every_designed_module() -> None:
    """配额由模块清单驱动：不得再出现「2-4 个任务」这种写死的上限。"""
    prompt = _prompt("task_breaker")
    assert "每个非“可选壳”模块至少 1 个任务" in prompt
    assert "不得少于模块数" in prompt
    assert "2-4 个任务" not in prompt


def test_task_breaker_requires_an_entrypoint_task() -> None:
    """至少要有一条入口/集成任务，且验收方式是可执行命令，否则只会产出库。"""
    prompt = _prompt("task_breaker")
    assert "入口/集成任务" in prompt
    assert "其验收方式必须是一条可执行的启动命令" in prompt


def test_task_breaker_forbids_invented_sections_and_cases() -> None:
    prompt = _prompt("task_breaker")
    assert "design-section 必须指向设计正文中真实存在的章节" in prompt
    assert "只能引用设计测试章节中真实存在的用例编号" in prompt
    assert "不得自造" in prompt


def test_task_breaker_does_not_invent_assignees() -> None:
    """流水线只有 dev 一个实现角色：提示词可以描述装配能力，但不许点名不存在的 assignee。"""
    prompt = _prompt("task_breaker")
    assert "assignee: dev" in prompt
    assert "assignee 默认 dev" in prompt
    assert "不要标注 ui、cli 或其它未注册的角色" in prompt


def test_design_prompt_requires_delivery_chapter() -> None:
    prompt = _prompt("design")
    assert "## 8 交付形态与运行方式" in prompt
    for item in (
        "入口文件",
        "可复制执行的启动命令",
        "依赖与安装步骤",
        "数据目录与首次启动行为",
        "冒烟验收步骤",
    ):
        assert item in prompt, f"第 8 章缺这一项：{item}"
    assert "不得写“待定" in prompt
    assert "可选壳" in prompt and "取舍理由" in prompt


def test_design_prompt_keeps_chapter_numbers_in_order() -> None:
    """插入第 8 章后，测试策略与追踪矩阵顺延到 9/10，不能出现重号或倒序。"""
    prompt = _prompt("design")
    delivery = prompt.index("## 8 交付形态与运行方式")
    test_strategy = prompt.index("## 9 测试策略")
    traceability = prompt.index("## 10 需求追踪矩阵")
    assert delivery < test_strategy < traceability


def test_delivery_prompt_must_state_missing_entrypoint() -> None:
    """没有可执行入口时，必须写进「已知限制」第一条，不能淡化成排期项。"""
    prompt = _prompt("delivery")
    assert "没有可执行入口" in prompt
    assert "没有可运行入口" in prompt
    assert "`## 4 已知限制` 的第一条" in prompt
    assert "不得只写成后续排期项" in prompt
    assert "输入工件未提供退出码" in prompt


def test_pm_prompt_matches_module_coverage() -> None:
    prompt = _prompt("pm")
    assert "任务数量 8-40" in prompt
    assert "每个顶层模块必须被至少一个任务引用" in prompt


@pytest.mark.parametrize("role_key", ["design", "task_breaker", "pm", "delivery"])
def test_edited_roles_still_build(role_key: str) -> None:
    """改了提示词不等于改了结构：字段仍可装配，指纹仍是 64 位 sha256。"""
    role = next(item for item in ROLES if item["role_key"] == role_key)
    fields = role_fields(role)
    fingerprint = role_fingerprint(role)
    assert len(fingerprint) == 64
    assert all(ch in "0123456789abcdef" for ch in fingerprint)
    assert fields["system_prompt"] == role["system_prompt"]
    assert fields["name"]
    assert fields["max_steps"] >= 1


def test_all_roles_fingerprint_without_error() -> None:
    fingerprints = {role["role_key"]: role_fingerprint(role) for role in ROLES}
    assert len(fingerprints) == len(ROLES)
    # 指纹互不相同，才能靠它区分「哪一条内置定义变了」
    assert len(set(fingerprints.values())) == len(ROLES)
