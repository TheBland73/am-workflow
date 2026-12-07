"""任务工件的模块覆盖校验 + 交付节点的 verify 证据透传。"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from app.db.base import init_db, session_scope
from app.db.models import Event, Node, Run, Workflow
from app.engine import nodes as runners
from app.engine.nodes import DEFAULT_INPUTS, NodeContext, docs_agent
from app.engine.validate import validate_artifact

# 设计里 5 个非可选模块（api 标了「可选壳」）+ 一张数据模型表：
# 4.1 的首列同样是反引号标识符，用来确认覆盖检查不会把字段当模块。
DESIGN = """# 设计规格

## 1 概述与目标

把待办清单工具拆成可替换的分层模块，界面形态的不确定性只允许留在壳层内。

## 3 模块划分

### 3.1 模块清单与边界

| 模块 | 职责 | 不负责 |
|---|---|---|
| `ui` | 清单渲染、表单与错误提示 | 业务校验 |
| `service` | 用例编排、校验与状态迁移 | 文件 I/O |
| `domain` | 实体、枚举与排序比较器 | 外部依赖 |
| `repository` | 存储接口与原子写实现 | 业务规则 |
| `api`（可选壳） | 本地 HTTP 适配层 | 业务规则 |
| `infra` | 时钟、ID 生成与结构化日志 | 业务规则 |

### 3.2 模块依赖

`ui → service → domain`；`service → repository`；`infra` 被各层调用。

## 4 数据与接口

### 4.1 数据模型

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 主键 |
| `title` | string | 标题 |
| `status` | enum | TODO / DONE / DELETED |
"""


def _task_body(covered: list[str]) -> str:
    """造一份只承接 covered 里这些模块的任务清单（每行都带 design-section）。"""
    rows = "\n\n".join(
        f"- [ ] 实现 {name} 模块 <!-- id: T{index}; deps: ; "
        f"design-section: 3.1 模块清单与边界（{name} 行）; test-cases: TC-0{index}; "
        f"assignee: dev -->\n"
        f"  交付物：{name} 的实现与单元测试。验收：该模块用例全部通过，"
        f"并按 3.2 的依赖方向与相邻模块协作，不越层调用。"
        for index, name in enumerate(covered, start=1)
    )
    return (
        "# 开发任务\n\n"
        + rows
        + "\n\n拆分说明：每个任务只承诺一个模块的交付物，接口就绪后再并行推进下游任务；"
        "所有任务都以设计第 8 章的用例编号作为验收锚点，未列入的模块在本次拆分中不实现。"
    )


def test_task_coverage_reports_modules_without_owner():
    # 只承接 3 个（service/domain/repository），设计里非可选的 ui、infra 无人负责
    issues = validate_artifact("task", _task_body(["service", "domain", "repository"]), DESIGN)
    assert len(issues) == 1
    issue = issues[0]
    assert "设计模块未被任何任务承接" in issue
    assert "ui" in issue
    assert "infra" in issue
    assert "api" not in issue  # 「可选壳」不参与覆盖检查
    assert "service" not in issue  # 字段名（如 status）不能混进模块清单


def test_task_coverage_passes_when_all_required_modules_covered():
    issues = validate_artifact(
        "task",
        _task_body(["ui", "service", "domain", "repository", "infra"]),
        DESIGN,
    )
    assert issues == []


def test_optional_shell_module_is_exempt():
    design = """# 设计规格

## 2 模块划分

| 模块 | 职责 |
|---|---|
| `ui` | 界面与表单 |
| `api`（可选壳） | 本地 HTTP 适配层，按需启用 |
"""
    issues = validate_artifact("task", _task_body(["ui"]), design)
    assert issues == []


def test_no_design_text_keeps_legacy_behavior():
    body = _task_body(["service"])
    # 不传 design_text：老行为，只查任务 id，不判模块覆盖
    assert validate_artifact("task", body) == []
    assert validate_artifact("task", body, None) == []
    # 同一份任务配上设计就会暴露 ui/infra 断点，说明差异确实来自 design_text
    assert validate_artifact("task", body, DESIGN)


def test_requirement_inputs_include_idea_and_proposal():
    # 需求节点必须能看见用户原话（idea），否则「在电脑上使用」这类约束会物理丢失
    assert DEFAULT_INPUTS["requirement"] == ["idea", "proposal"]


def _seed_run(run_id: str) -> tuple[int, int]:
    """建一条带 workflow/node 的 run，返回 (node_id, workflow_id)。"""
    init_db()
    with session_scope() as s:
        workflow = Workflow(
            template_key=f"coverage-{uuid.uuid4().hex[:8]}",
            name="覆盖与证据测试",
            definition_json={},
        )
        s.add(workflow)
        s.flush()
        s.add(
            Run(
                id=run_id,
                workflow_id=workflow.id,
                status="running",
                idea_text="交付验证证据",
                config_json={},
            )
        )
        s.flush()
        node = Node(
            run_id=run_id,
            node_key="delivery",
            type="AGENT",
            name="交付",
            phase="delivery",
        )
        s.add(node)
        s.flush()
        return node.id, workflow.id


def test_changelog_receives_verify_result(monkeypatch):
    run_id = f"cov-{uuid.uuid4().hex[:12]}"
    node_id, _ = _seed_run(run_id)
    with session_scope() as s:
        s.add(
            Event(
                run_id=run_id,
                seq=1,
                type="node_finished",
                node_id=node_id,
                payload_json={
                    "node_key": "verify",
                    "attempt": 1,
                    "summary": "验证通过：python -m pytest -q",
                    "command": "python -m pytest -q",
                    "output": "Ran 150 tests in 1.20s\n\nOK\n[exit code: 0]\n",
                },
            )
        )

    captured: dict[str, str] = {}

    async def fake_run_agent(**kwargs):
        captured["user_prompt"] = kwargs["user_prompt"]
        return SimpleNamespace(
            content=(
                "# 交付变更记录\n\n## 本轮交付\n\n"
                "按设计第 3 章交付 ui、service、domain、repository、infra 五个模块，"
                "验证节点执行 python -m pytest -q，退出码 0，150 条用例全部通过。\n\n"
                "## 验证证据\n\n验证通过：python -m pytest -q，Ran 150 tests，[exit code: 0]。\n\n"
                "## 遗留事项\n\napi 为可选壳，本轮未实现；后续接入本地 HTTP 适配层时再补端到端用例，"
                "并复用本次的 repository 原子写实现，避免并发写入退化。\n"
            ),
            steps=1,
            stopped_by="final",
        )

    monkeypatch.setattr(runners, "run_agent", fake_run_agent)
    monkeypatch.setattr(
        runners.pool,
        "pick_node_model",
        lambda *a, **k: SimpleNamespace(context_window=32768, max_output_tokens=4096),
    )
    monkeypatch.setattr(
        docs_agent,
        "_agent_template",
        lambda role: {"system_prompt": "只输出 Markdown。", "max_steps": 2},
    )
    monkeypatch.setattr(docs_agent, "memory_block", lambda **kwargs: "")

    ctx = NodeContext(
        run_id=run_id,
        node_id=node_id,
        node_key="delivery",
        type="AGENT",
        name="交付",
        phase="delivery",
        config={"artifact": "changelog"},
        assignee={"role": "tech_writer"},
        attempt_id=0,
        attempt_no=1,
    )
    result = asyncio.run(docs_agent._run_doc_agent(ctx))

    assert result["artifact"]["kind"] == "changelog"
    prompt = captured["user_prompt"]
    assert "### verify_result" in prompt
    assert "验证通过" in prompt
    assert "exit code: 0" in prompt  # 退出码只在事件输出尾部，必须透传过去


def test_no_verify_event_adds_no_evidence(monkeypatch):
    run_id = f"cov-{uuid.uuid4().hex[:12]}"
    node_id, _ = _seed_run(run_id)
    # 没有 verify 事件：不加空条目，changelog 仍照常生成
    captured: dict[str, str] = {}

    async def fake_run_agent(**kwargs):
        captured["user_prompt"] = kwargs["user_prompt"]
        return SimpleNamespace(
            content="# 交付变更记录\n\n" + "本轮所有节点均已完成，验证节点尚未执行。" * 12,
            steps=1,
            stopped_by="final",
        )

    monkeypatch.setattr(runners, "run_agent", fake_run_agent)
    monkeypatch.setattr(
        runners.pool,
        "pick_node_model",
        lambda *a, **k: SimpleNamespace(context_window=32768, max_output_tokens=4096),
    )
    monkeypatch.setattr(
        docs_agent,
        "_agent_template",
        lambda role: {"system_prompt": "只输出 Markdown。", "max_steps": 2},
    )
    monkeypatch.setattr(docs_agent, "memory_block", lambda **kwargs: "")

    ctx = NodeContext(
        run_id=run_id,
        node_id=node_id,
        node_key="delivery",
        type="AGENT",
        name="交付",
        phase="delivery",
        config={"artifact": "changelog"},
        assignee={"role": "tech_writer"},
        attempt_id=0,
        attempt_no=1,
    )
    asyncio.run(docs_agent._run_doc_agent(ctx))
    assert "verify_result" not in captured["user_prompt"]
