"""Unit: 15e planning prompts carry system / prompt / ``{artifact, content}``.

Only the ``se.runtime`` package root is imported (CLAUDE.md #3/#4). The frozen
``tools/verify/ticket_15e.py`` covers the end-to-end dispatch and artifact
write; this test pins the request contract the provider consumes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from se.runtime import PLANNING_OUTPUT_SCHEMA, PlanningExecutor, planning_request

pytestmark = pytest.mark.unit

TASKS = {
    "P-PROPOSAL": "proposal.md",
    "P-REQUIREMENT": "requirement.md",
    "P-SPEC": "spec.md",
    "P-DESIGN": "design.md",
    "P-TEST": "test.md",
    "P-TASK": "task.md",
}

#: The fixed headings PlanningExecutor.verify (the C-domain doc gate) requires.
GATE_HEADINGS = {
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


def test_task_prompt_is_project_agnostic_and_parseable(tmp_path: Path) -> None:
    """#69: the task prompt keeps the exact line shape without a baked-in sample."""
    system = planning_request("P-TASK", idea="x", run_dir=tmp_path)["system"]
    assert "- [ ] <任务ID> <一句话任务描述> <!-- id:" in system
    assert "design-section:" in system
    assert "不含标题末尾句点" in system
    assert "test-cases:" in system
    assert "allowed-files:" in system
    assert "allowed-files 必须非空" in system
    assert "Godot 工程的 `project.godot`" in system
    assert "最早需要它的任务" in system
    assert "不得保留 <...> 占位符" in system
    assert "coding.v1" in system and "test-code.v1" in system
    assert "src/app.py" not in system
    assert "只写一个任务项" not in system
    assert "必须原样保留" not in system
    assert "逐个核对每个 TC 的 deploy_cmd/probe_cmd 实际调用的入口与功能" in system
    assert "需要后续任务才实现的功能的 TC 不得分配给前置任务" in system
    assert "若某个基础层任务没有仅依赖其产出即可通过的 TC" in system
    assert "allowed-files 必须包含该任务分配到 TC" in system
    assert "逐个 TC 说明分配到哪个任务及依据" in system
    assert "`### ` 子节标题不是合法 design-section 锚点" in system
    assert "即使其中有 `### 3.1` 子节也不得写 `3.1`" in system
    assert "恰好匹配一个 `## ` 标题" in system
    assert "`## Phase <名称>` 形状" in system
    assert "`## Phase 1 说明`" in system
    assert "不设固定阶段数、不设固定任务数上限" in system
    assert "阶段数量、阶段名称和每阶段任务数量都由本次内容决定" in system
    assert "T 后的数字必须与所属阶段编号一致" in system
    assert "1–5 个" not in system


def test_p_task_verify_rejects_malformed_phase_heading(tmp_path: Path) -> None:
    """Task planning must reject headings the execution parser will later reject."""
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "design.md").write_text("## 1. 架构总览\n", encoding="utf-8")
    task = (
        "---\ndoc_id: task\ntype: task\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [design@00000000, test@00000000]\nauthor_role: planner\n"
        "created_at: 2026-12-26T00:00:00Z\n---\n\n"
        "## Phase 1 说明\n\n"
        "- [ ] T1.1 实现入口 <!-- id: T1.1; kind: coding; deps: -; "
        "design-section: 1; test-cases: TC-01; allowed-files: project.godot; "
        "retry-limit: 3; scope: bootstrap -->\n"
    )
    (artifacts / "task.md").write_text(task, encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path) == 1
    (artifacts / "task.md").write_text(
        task.replace("## Phase 1 说明", "## Phase 1"), encoding="utf-8"
    )
    assert PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path) == 0


def test_p_task_verify_phase_ids_follow_content_driven_phases(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "design.md").write_text("## 1. 入口\n", encoding="utf-8")
    head = (
        "---\ndoc_id: task\ntype: task\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [design@00000000, test@00000000]\nauthor_role: planner\n"
        "created_at: 2026-12-26T00:00:00Z\n---\n\n"
    )
    line = (
        "- [ ] {id} 实现入口 <!-- id: {id}; kind: coding; deps: -; "
        "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
        "retry-limit: 3; scope: app -->\n"
    )

    def verified(phase: str, task_id: str) -> int:
        body = f"## Phase {phase}\n\n" + line.format(id=task_id)
        (artifacts / "task.md").write_text(head + body, encoding="utf-8")
        return PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path)

    assert verified("2", "T1.2") == 1
    assert verified("2", "T2.1") == 0
    assert verified("1", "T2.1") == 1
    assert verified("基础层", "core.1") == 0
    assert verified("2", "impl.1") == 0

    def verified_phases(phases: list[str]) -> int:
        blocks = []
        for index, phase in enumerate(phases, start=1):
            task_id = f"T{phase}.1" if phase.isdigit() else f"step{index}.1"
            blocks.append(f"## Phase {phase}\n\n" + line.format(id=task_id))
        (artifacts / "task.md").write_text(head + "\n\n".join(blocks), encoding="utf-8")
        return PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path)

    assert verified_phases(["1", "2", "3", "4", "5", "6"]) == 0
    assert verified_phases(["入口", "存储", "交付"]) == 0


def test_test_prompt_requires_real_spec_acceptance_probes(tmp_path: Path) -> None:
    """#69: TCs are real behavioral probes tied to spec/REQ, not a file-exists stub."""
    system = planning_request("P-TEST", idea="x", run_dir=tmp_path)["system"]
    assert "### TC-01" in system
    assert "requirement:" in system
    assert "deploy_cmd:" in system
    assert "probe_cmd:" in system
    assert "禁止空转、占位、永真断言或只检查文件是否存在" in system
    assert "spec.md 中对应接口/规则标注的 REQ 编号" in system
    assert "不得编造 spec.md 未出现的 requirement 编号" in system
    assert "无缩进、无列表符号、无加粗、无代码围栏" in system
    assert "不依赖 state.json" in system
    assert "Python 代码必须语法合法" in system
    assert "统一写 `python`（不要写 `python3`" in system
    assert "禁止在 assert 逗号后写赋值或另一条语句" in system
    assert "assert cond, x=y" in system
    assert "分号后禁止直接接 `def`" in system
    assert "复杂逻辑改用合法多行续行或辅助脚本" in system
    assert "在同一 TC 块内用续行写 Python 代码" in system
    assert "语法错误、未定义变量或未捕获异常都会使探针失败" in system
    assert "subprocess.Popen" in system
    assert "multiprocessing.Process" in system
    assert "asyncio.create_subprocess_exec" in system
    assert "asyncio.create_subprocess_shell" in system
    assert "禁止留下任何后台进程" in system
    assert "服务只能在 probe_cmd 内启动" in system
    assert "finally" in system and "atexit" in system
    assert "禁止写死任何本地端口" in system
    assert "('127.0.0.1', 0)" in system
    assert "--port 8171" in system and "port=8171" in system
    assert "只能导入 Python 标准库顶层模块" in system
    assert "sys.stdlib_module_names" in system
    assert "sys.builtin_module_names" in system
    assert "__future__" in system
    assert "禁止相对导入" in system
    assert "from http import cookiejar" in system
    assert "import http.cookiejar" in system
    assert "不得写 `import cookiejar`" in system
    assert "requirement.md" not in system
    assert "src/app.py" not in system
    assert "必须原样保留" not in system
    assert "最稳妥是直接照抄" not in system


def test_spec_and_design_prompts_require_runnable_interface(tmp_path: Path) -> None:
    """#69: spec defines a concrete entrypoint and design maps it to real files."""
    spec = planning_request("P-SPEC", idea="x", run_dir=tmp_path)["system"]
    design = planning_request("P-DESIGN", idea="x", run_dir=tmp_path)["system"]
    assert "启动命令" in spec
    assert "标注其对应的 REQ 编号" in spec
    assert "spec.md" in design and "allowed-files" in design
    assert "src/app.py" not in design
    assert "`project.godot`" in design
    assert "漏掉运行入口" in design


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


def test_task_verify_rejects_subsection_anchor(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    design = (
        "## 1. 架构总览\n\n### 1.1 分层\n\n## 2. 模块划分与依赖\n\n"
        "## 3. 核心数据结构\n\n### 3.1 数据库表结构\n"
    )
    task = (
        "---\ndoc_id: task\ntype: task\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [design@00000000, test@00000000]\nauthor_role: planner\n"
        "created_at: 2026-12-20T00:00:00Z\n---\n\n## Phase 1\n\n"
        "- [ ] T1.1 实现模块 <!-- id: T1.1; kind: coding; deps: -; "
        "design-section: 3.1; test-cases: TC-01; allowed-files: app.py; "
        "retry-limit: 3; scope: core -->\n"
    )
    (artifacts / "design.md").write_text(design, encoding="utf-8")
    (artifacts / "task.md").write_text(task, encoding="utf-8")

    assert PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path) == 1

    (artifacts / "task.md").write_text(
        task.replace("design-section: 3.1;", "design-section: 3;"), encoding="utf-8"
    )
    assert PlanningExecutor.verify({"task_id": "P-TASK"}, tmp_path) == 0


def test_p_test_verify_rejects_inline_python_syntax_errors(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    path = artifacts / "test.md"
    valid = 'python -c "import sys; sys.exit(0)"'
    multiline = 'python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\n"'

    def document(deploy: str, probe: str) -> str:
        return (
            "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [spec@00000000]\nauthor_role: tester\n"
            "created_at: 2026-12-20T00:00:00Z\n---\n\n"
            "### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
            f"expected: ok\ndeploy_cmd: {deploy}\nprobe_cmd: {probe}\n"
        )

    for deploy, probe in (
        ('python -c "x=1; def deploy(): return 1"', valid),
        ('python -c "print(1"', valid),
        (valid, 'python -c "x=1; def post(): return 1"'),
        ('python -c "\nif True:\n    x = 1\n  y = 2\n"', valid),
    ):
        path.write_text(document(deploy, probe), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1

    path.write_text(document(valid, multiline), encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 0


def test_p_test_verify_rejects_background_deploy_and_fixed_ports(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    path = artifacts / "test.md"
    valid = 'python -c "import sys; sys.exit(0)"'
    dynamic_probe = (
        'python -c "\n'
        "import socket,subprocess,sys\n"
        "s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()\n"
        "p=subprocess.Popen([sys.executable,'app.py','--port',str(port)])\n"
        "try:\n"
        "    url=f'http://127.0.0.1:{port}/health'\n"
        "finally:\n"
        "    p.terminate(); p.wait()\n"
        '"'
    )

    def document(deploy: str, probe: str) -> str:
        return (
            "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [spec@00000000]\nauthor_role: tester\n"
            "created_at: 2026-12-20T00:00:00Z\n---\n\n"
            "### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
            f"expected: ok\ndeploy_cmd: {deploy}\nprobe_cmd: {probe}\n"
        )

    deploy_bad = (
        'python -c "import subprocess,sys; '
        "subprocess.Popen([sys.executable,'app.py','--port','8171'])\""
    )
    for deploy, probe in (
        (deploy_bad, "python -c \"base='http://127.0.0.1:8171'\""),
        (valid, "python -c \"base='http://127.0.0.1:8172'\""),
    ):
        path.write_text(document(deploy, probe), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1

    path.write_text(document(valid, dynamic_probe), encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 0


def test_p_test_verify_rejects_non_stdlib_inline_imports(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    path = artifacts / "test.md"
    valid = 'python -c "import sys; sys.exit(0)"'

    def document(deploy: str, probe: str) -> str:
        return (
            "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [spec@00000000]\nauthor_role: tester\n"
            "created_at: 2026-12-20T00:00:00Z\n---\n\n"
            "### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
            f"expected: ok\ndeploy_cmd: {deploy}\nprobe_cmd: {probe}\n"
        )

    for deploy, probe in (
        (valid, 'python -c "import cookiejar"'),
        ('python -c "from cookiejar import CookieJar"', valid),
        (valid, 'python -c "import json,os,myproject"'),
    ):
        path.write_text(document(deploy, probe), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1

    for probe in (
        'python -c "from http import cookiejar; assert cookiejar.CookieJar()"',
        'python -c "import http.cookiejar; assert http.cookiejar.CookieJar()"',
    ):
        path.write_text(document(valid, probe), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 0


def test_p_test_verify_enforces_test_doc_contract(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    path = artifacts / "test.md"
    front = (
        "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [spec@00000000]\nauthor_role: tester\n"
        "created_at: 2026-12-20T00:00:00Z\n---\n\n"
    )
    command = 'python -c "import sys; sys.exit(0)"'
    fields = {
        "requirement": "REQ-01",
        "preconditions": "none",
        "input": "call health endpoint",
        "expected": "200 ok",
        "deploy_cmd": command,
        "probe_cmd": command,
    }

    def block(values: dict[str, str]) -> str:
        return "".join(f"{key}: {value}\n" for key, value in values.items())

    def document(values: dict[str, str], extra: str = "") -> str:
        return f"{front}### TC-01\n\n{block(values)}\n{extra}"

    path.write_text(document(fields), encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 0

    for field in fields:
        missing = {key: value for key, value in fields.items() if key != field}
        path.write_text(document(missing), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1
        empty = {**fields, field: ""}
        path.write_text(document(empty), encoding="utf-8")
        assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1

    malformed = "requirement: REQ-01\npreconditions: none\ninput: first\ninput: second\n"
    path.write_text(f"{front}### TC-01\n\n{malformed}", encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1
    unknown = (
        f"{front}### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: x\n"
        f"mystery: x\nexpected: ok\ndeploy_cmd: {command}\nprobe_cmd: {command}\n"
    )
    path.write_text(unknown, encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1
    duplicate = f"{front}### TC-01\n\n{block(fields)}### TC-01\n\n{block(fields)}"
    path.write_text(duplicate, encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1
    path.write_text(f"{front}no test cases\n", encoding="utf-8")
    assert PlanningExecutor.verify({"task_id": "P-TEST"}, tmp_path) == 1


def test_unknown_task_id_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(KeyError, match="不是规划票"):
        planning_request("T1.1", idea="x", run_dir=tmp_path)
    with pytest.raises(KeyError, match="不是规划票"):
        planning_request("P-DISCUSSION", idea="x", run_dir=tmp_path)
