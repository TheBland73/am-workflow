#!/usr/bin/env python3
"""#75 验收：规划提示词保证 test 探针语法合法与 task/TC 依赖分配可执行。

本脚本由不实现该票的一方独立编写（D-098）。全程离线，不联网、不读取或打印
任何真实密钥，并对宿主 ``SE_PROVIDER`` / ``SE_MODEL_PROVIDER`` / ``SE_FAKE_KEY``
/ ``SE_LIVE`` 与 ``ANTHROPIC_*`` / ``OPENAI_*`` / ``DEEPSEEK_*`` / ``API_*``
及 ``*_API_KEY`` / ``*_TOKEN`` / ``*_SECRET`` / ``*_PASSWORD`` 环境变量做隔离
（仅按变量名过滤，不输出任何值）。

校验 BACKLOG #75 验收：

1. 经公开入口 ``se.runtime.planning_request`` 取得 P-TEST / P-TASK system prompt：
   P-TEST 新增 Python 探测代码语法合法/优先单行并允许同一 TC 块内续行/统一
   python/assert 逗号禁止赋值/分号独立语句/引号括号配对等规则；P-TASK 新增分配前逐个核对 TC 调用入口与
   功能、deps 完成后可用才分配、需后续功能的 TC 不得给前置任务、每任务至少 1
   个可执行 TC、纯基础任务并入首个消费任务、allowed-files 覆盖 TC 调用入口/
   模块（如 __main__.py）、正文逐个 TC 说明归属依据。同时保留 #69 既有契约
   （frontmatter、固定标题、TC 字段、allowed-files、JSON 输出等），旧样例 token
   （src/app.py / 只写一个任务项 / 待办等）不存在。
2. 角色文件 roles/tester/prompt.md 的 P-TEST 标记块、roles/planner/prompt.md 的
   P-TASK 标记块（及 P-SPEC/P-DESIGN）与 ``planning_request`` system 逐字一致；
   ``se.roles.load_roles()`` 加载的 prompt 与 role 文件一致。
3. 解析 tools/verify/ticket_23.py 与 ticket_44a.py 的冻结 BASELINE_SHA256，断言
   与当前六个 prompt 的归一化 SHA-256 全部一致，P-PROPOSAL / P-REQUIREMENT 保持
   迁移前基线，冻结基线注释含 ``#69/#75``；tests/unit/test_planning_prompts.py
   含新增断言且保留既有 #69 断言（无 skip/xfail、无旧正向 src/app.py 断言）。
4. 只读示例一致性：P-TEST 的合法单行示例可编译，并断言同一 TC 块内多行续行
   规则与续行边界/闭合约束；点名的 ``assert cond, x=y`` 与
   stage 6 run4 失败探针 ``assert r.returncode==0,j=r.stdout`` 确为 SyntaxError；
   python3 仅出现在禁止语境；P-TASK 明确以 __main__.py/入口与 deps 就绪为归属依据。
5. 隔离环境实际运行 ``env -u SE_PROVIDER uv run pytest -q
   tests/unit/test_planning_prompts.py``、``uv run python
   tools/verify/ticket_23.py``、ticket_44a.py、ticket_69.py 均退出 0。

全部通过打印一行 ``OK #75 ...``（含六个 prompt SHA-256、pytest 摘要与回归结果）
并退出 0；失败抛带 ``#75`` 前缀的 AssertionError（退出码 1）。
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        _reconfigure(encoding="utf-8", errors="replace")

ROLES = REPO / "roles"
TEST_FILE = REPO / "tests" / "unit" / "test_planning_prompts.py"
BASELINE_FILES = (
    REPO / "tools" / "verify" / "ticket_23.py",
    REPO / "tools" / "verify" / "ticket_44a.py",
)

ALL_PROMPT_IDS = (
    "P-PROPOSAL",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
)
TASK_IDS = ("P-SPEC", "P-DESIGN", "P-TEST", "P-TASK")
TASK_ROLES = {
    "P-SPEC": "pm",
    "P-DESIGN": "architect",
    "P-TEST": "tester",
    "P-TASK": "planner",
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

#: 迁移前冻结基线；#69 与 #75 均不应改动这两个未重写的提示词。
PRE_MIGRATION_UNCHANGED = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
}
#: #69 迁移后、#75 修改前的 P-TEST / P-TASK 哈希；#75 必须让当前值偏离它们。
PRE_75_CHANGED = {
    "P-TEST": "f7e7c5c4582c4548ead41cf3090fa75b9efadf088c3f699380301a59fc27d9c3",
    "P-TASK": "b901734353004b412dd97d4947276feb13b0244594e02080fc08ee316f5d0020",
}

#: 旧提示词中的最小样例/硬编码 token（#69 起禁止重新出现）。
FORBIDDEN_SAMPLE_TOKENS = (
    "src/app.py",
    "只写一个任务项",
    "必须原样保留下面这个用例块",
    "最稳妥是直接照抄",
    "必须保留 src/app.py",
    "待办",
)

#: #69 项目无关契约：P-TEST/P-TASK 提示词与角色文件不得夹带本项目专属业务词。
FORBIDDEN_PROJECT_TERMS = (
    "schedule",
    "grade",
    "教务",
    "成绩",
    "排课",
    "导出功能",
)

#: P-TEST 规则 9 的新增硬规则关键文本。
P_TEST_NEW_TOKENS = (
    "Python 代码必须语法合法",
    '能直接由 `python -c "<代码>"` 执行',
    "统一写 `python`（不要写 `python3`",
    '优先写成单行 `python -c "..."` 分号语句',
    "在同一 TC 块内用续行写 Python 代码",
    "续行直到下一个已知字段行或下一个 `### TC-...` 标题",
    "最终引号必须闭合且整段代码语法合法",
    "续行不得以 `### ` 开头或包含另一个 TC 字段名行",
    "`assert` 语句逗号后只能是已定义的错误消息表达式",
    "禁止在 assert 逗号后写赋值或另一条语句",
    "assert cond, x=y",
    "需要变量时用分号写成独立语句",
    "r=run(...);assert r.returncode==0,r.stdout",
    "带引号的错误消息用单引号或 f-string",
    "确保引号、括号与转义配对",
    "避免在 lambda 或推导式内做赋值",
    "任何语法错误、未定义变量或未捕获异常都会使探针失败",
)

#: P-TASK 规则 10/11 的新增硬规则关键文本。
P_TASK_NEW_TOKENS = (
    "分配 test-cases 前必须逐个核对每个 TC 的 deploy_cmd/probe_cmd 实际调用的入口与功能",
    "`python -m pkg <subcommand>` 需要 __main__.py 与对应 service/查询实现",
    "只有当这些入口、文件与功能在该任务及其 deps 完成后都已存在且可用时",
    "需要后续任务才实现的功能的 TC 不得分配给前置任务",
    "仅建表与基础工具的任务不得认领需要后续任务才实现的子命令或业务功能的 TC",
    "需要后续任务才实现的子命令或业务功能",
    "每个任务至少 1 个可在本任务完成且 deps 合并后通过的 test-cases",
    "若某个基础层任务没有仅依赖其产出即可通过的 TC",
    "把它并入首个消费它的任务",
    "不要保留没有可执行 TC 的纯基础任务",
    "allowed-files 必须包含该任务分配到 TC 的 deploy_cmd/probe_cmd 所调用的入口与模块文件",
    "例如 CLI 的 __main__.py",
    "若入口文件属于后续任务，把该 TC 分配给包含该入口的任务",
    "正文中必须逐个 TC 说明分配到哪个任务及依据",
    "所依赖的命令/入口在哪个任务完成后就绪",
)

COMMON_CONTRACT_TOKENS = (
    "【你是谁】",
    "【你要产出什么】",
    "【输出形状】",
    "硬性规则：",
    "JSON",
    '{"artifact": ',
    '"content":',
) + FRONTMATTER_FIELDS

#: #69 既有 P-TEST 输出格式与契约词（不得在 #75 中被删弱）。
P_TEST_CONTRACT_TOKENS = (
    '{"artifact": "test.md", "content":',
    "test.md",
    "### TC-01",
    "requirement:",
    "preconditions:",
    "input:",
    "expected:",
    "deploy_cmd:",
    "probe_cmd:",
    "禁止空转、占位、永真断言或只检查文件是否存在",
    "spec.md 中对应接口/规则标注的 REQ 编号",
    "不得编造 spec.md 未出现的 requirement 编号",
    "至少 1 条成功路径",
    "REQ-01",
    "无缩进、无列表符号、无加粗、无代码围栏",
    "直接 argv",
    "退出码 0 表示通过",
    "不依赖 state.json、run 目录或外部网络",
    "可写多条",
    "至少一条",
    "所有 <...> 占位必须替换为真实内容",
    "真实可执行命令",
    "requirement 字段必须填写 spec.md 中对应接口/规则标注的 REQ 编号",
)

#: #69 既有 P-TASK 输出格式与契约词（不得在 #75 中被删弱）。
P_TASK_CONTRACT_TOKENS = (
    '{"artifact": "task.md", "content":',
    "task.md",
    "## Phase 1",
    "- [ ] <任务ID>",
    "<!-- id:",
    "kind:",
    "deps:",
    "design-section:",
    "test-cases:",
    "allowed-files:",
    "retry-limit:",
    "scope:",
    "playbook",
    "coding.v1",
    "test-code.v1",
    "design.md 与 test.md",
    "allowed-files / test-cases / design-section 必须真实可解析",
    "至少 1 个任务项",
    "1–5 个",
    "allowed-files 必须非空",
    "design.md",
    "真实文件路径",
    "不含标题末尾句点",
    "每个 TC 必须至少被一个任务",
    "按依赖顺序",
    "干净 worktree",
    "deploy_cmd",
    "probe_cmd",
    "deps 都已完成合并",
    "每个任务项仍然只占一行",
    "至少 400 字中文说明",
    "design-section 必须写 design.md 中某个 `## <编号>` 标题的编号本身",
)

#: #75 在 tests/unit/test_planning_prompts.py 中必须新增的断言 token。
NEW_TEST_ASSERTION_TOKENS = (
    "逐个核对每个 TC 的 deploy_cmd/probe_cmd 实际调用的入口与功能",
    "需要后续任务才实现的功能的 TC 不得分配给前置任务",
    "若某个基础层任务没有仅依赖其产出即可通过的 TC",
    "allowed-files 必须包含该任务分配到 TC",
    "逐个 TC 说明分配到哪个任务及依据",
    "Python 代码必须语法合法",
    "统一写 `python`（不要写 `python3`",
    "禁止在 assert 逗号后写赋值或另一条语句",
    "assert cond, x=y",
    "在同一 TC 块内用续行写 Python 代码",
    "语法错误、未定义变量或未捕获异常都会使探针失败",
)
#: #69 既有单测断言 token（#75 不得删弱）。
OLD_TEST_ASSERTION_TOKENS = (
    "### TC-01",
    "requirement:",
    "deploy_cmd:",
    "probe_cmd:",
    "禁止空转、占位、永真断言或只检查文件是否存在",
    "spec.md 中对应接口/规则标注的 REQ 编号",
    "不得编造 spec.md 未出现的 requirement 编号",
    "无缩进、无列表符号、无加粗、无代码围栏",
    "不依赖 state.json",
    "allowed-files 必须非空",
    "coding.v1",
    "test-code.v1",
    "不含标题末尾句点",
    "design-section:",
    "test-cases:",
    "allowed-files:",
    "不得保留 <...> 占位符",
)
OLD_NEGATIVE_ASSERTION_TARGETS = (
    "src/app.py",
    "只写一个任务项",
    "必须原样保留",
    "requirement.md",
    "最稳妥是直接照抄",
)

PYTEST_TIMEOUT_S = 240
VERIFY_TIMEOUT_S = 360
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#75"):
            text = f"#75 {text}"
        raise AssertionError(text)


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_prompt(text: str) -> str:
    """与 ticket_23 / ticket_44a / ticket_69 相同的规划提示词归一化。"""
    return "\n".join(line.rstrip() for line in _lf(text).split("\n")).strip("\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_text(path: Path, label: str) -> str:
    _ok(path.is_file(), f"缺少文件：{label}（{path}）")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssertionError(f"#75 读取 {label} 失败：{type(exc).__name__}: {exc}") from None


def _require_all(text: str, tokens: tuple[str, ...], label: str) -> None:
    missing = [token for token in tokens if token not in text]
    _ok(not missing, f"{label} 缺少必需 token：{missing!r}")


def _project_term_matches(text: str) -> list[str]:
    found: list[str] = []
    for term in FORBIDDEN_PROJECT_TERMS:
        if term.isascii():
            if re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE):
                found.append(term)
        elif term in text:
            found.append(term)
    return found


def _isolated_env() -> dict[str, str]:
    """Copy host env without provider switches or secret-like variables (names only)."""
    env: dict[str, str] = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if upper in _PROVIDER_SWITCHES or upper.startswith(_SENSITIVE_PREFIXES):
            continue
        if upper.endswith(_SENSITIVE_SUFFIXES):
            continue
        env[name] = value
    return env


def _load_prompts() -> dict[str, str]:
    try:
        from se.runtime import planning_request
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#75 未实现：se.runtime.planning_request 不可用：{exc}") from None

    systems: dict[str, str] = {}
    for task_id in ALL_PROMPT_IDS:
        try:
            request = planning_request(task_id)
        except Exception as exc:  # noqa: BLE001 - surface as a clear red assertion
            raise AssertionError(
                f"#75 planning_request({task_id!r}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        _ok(isinstance(request, dict), f"planning_request({task_id!r}) 必须返回 dict")
        system = request.get("system")
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"planning_request({task_id!r})['system'] 必须是非空字符串",
        )
        systems[task_id] = system
    return systems


def _check_p_test_rules(systems: dict[str, str]) -> None:
    system = systems["P-TEST"]
    _require_all(system, P_TEST_NEW_TOKENS, "P-TEST 新增语法可执行规则")
    _require_all(system, COMMON_CONTRACT_TOKENS, "P-TEST 输出契约")
    _require_all(system, P_TEST_CONTRACT_TOKENS, "P-TEST 既有 #69 契约")
    found = [token for token in FORBIDDEN_SAMPLE_TOKENS if token in system]
    _ok(not found, f"P-TEST 仍含旧样例硬编码 token：{found!r}")
    _ok("requirement.md" not in system, "P-TEST 不应引用 requirement.md（REQ 来自 spec.md）")


def _check_p_task_rules(systems: dict[str, str]) -> None:
    system = systems["P-TASK"]
    _require_all(system, P_TASK_NEW_TOKENS, "P-TASK 新增依赖/TC 分配规则")
    _require_all(system, COMMON_CONTRACT_TOKENS, "P-TASK 输出契约")
    _require_all(system, P_TASK_CONTRACT_TOKENS, "P-TASK 既有 #69 契约")
    found = [token for token in FORBIDDEN_SAMPLE_TOKENS if token in system]
    _ok(not found, f"P-TASK 仍含旧样例硬编码 token：{found!r}")


def _check_project_agnostic(systems: dict[str, str]) -> None:
    for task_id in ("P-TEST", "P-TASK"):
        found = _project_term_matches(systems[task_id])
        _ok(not found, f"{task_id} 的 system prompt 含项目专属词：{found!r}")
    for role in ("tester", "planner"):
        text = _read_text(ROLES / role / "prompt.md", f"roles/{role}/prompt.md")
        found = _project_term_matches(text)
        _ok(not found, f"roles/{role}/prompt.md 含项目专属词：{found!r}")


def _compile_example(source: str, label: str) -> None:
    try:
        compile(source, f"<{label}>", "exec")
    except SyntaxError as exc:
        raise AssertionError(f"#75 {label} 应语法合法却编译失败：{source!r}: {exc}") from None


def _expect_syntax_error(source: str, label: str) -> None:
    try:
        ast.parse(source)
    except SyntaxError:
        return
    raise AssertionError(f"#75 {label} 应为 SyntaxError 却通过解析：{source!r}")


def _check_prompt_examples(systems: dict[str, str]) -> None:
    test = systems["P-TEST"]
    valid_example = "r=run(...);assert r.returncode==0,r.stdout"
    _ok(valid_example in test, f"P-TEST 缺少合法单行分号示例 {valid_example!r}")
    _compile_example(valid_example, "P-TEST 合法单行示例")

    illegal_example = "assert cond, x=y"
    _ok(illegal_example in test, f"P-TEST 缺少非法 assert 赋值示例 {illegal_example!r}")
    _expect_syntax_error(illegal_example, "P-TEST 点名的非法示例")
    _expect_syntax_error(
        "assert r.returncode==0,j=r.stdout",
        "stage 6 run4 失败的 TC-01 探针片段",
    )
    _compile_example("r=run(...);assert r.returncode==0,r.stdout", "分号修正后的探针示例")

    for match in re.finditer(r"python3", test):
        window = test[max(0, match.start() - 16) : min(len(test), match.end() + 16)]
        _ok("不要写" in window, f"P-TEST 将 python3 作为推荐命令而非禁止语境：{window!r}")
    _ok(
        '能直接由 `python -c "<代码>"` 执行' in test,
        'P-TEST 未限定由 `python -c "<代码>"` 执行',
    )
    _ok(
        "如果单行过长" in test and "在同一 TC 块内用续行写 Python 代码" in test,
        "P-TEST 未说明单行过长时可在同一 TC 块内续行写 Python 代码",
    )
    _ok(
        "续行直到下一个已知字段行或下一个 `### TC-...` 标题" in test
        and "最终引号必须闭合且整段代码语法合法" in test
        and "续行不得以 `### ` 开头或包含另一个 TC 字段名行" in test,
        "P-TEST 未完整限定多行续行的边界与合法性",
    )

    task = systems["P-TASK"]
    _ok(
        task.count("__main__.py") >= 2,
        "P-TASK 应在入口归属核对与 allowed-files 两处明确 __main__.py",
    )
    _require_all(
        task,
        (
            "`python -m pkg <subcommand>`",
            "入口与功能",
            "入口文件属于后续任务",
            "把该 TC 分配给包含该入口的任务",
            "deps 完成后",
        ),
        "P-TASK 入口归属/依赖就绪依据",
    )


def _parse_baseline_sha256(path: Path) -> dict[str, str]:
    text = _read_text(path, str(path.relative_to(REPO)))
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        raise AssertionError(f"#75 解析 {path.name} 失败：{exc}") from None
    value: Any = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "BASELINE_SHA256":
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError) as exc:
                        raise AssertionError(
                            f"#75 {path.name} 的 BASELINE_SHA256 不是字面量字典：{exc}"
                        ) from None
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id == "BASELINE_SHA256" and node.value:
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError) as exc:
                    raise AssertionError(
                        f"#75 {path.name} 的 BASELINE_SHA256 不是字面量字典：{exc}"
                    ) from None
    _ok(isinstance(value, dict), f"{path.name} 缺少字面量 BASELINE_SHA256 字典")
    _ok(
        all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
        f"{path.name} 的 BASELINE_SHA256 必须是 str -> str 映射",
    )
    return {str(k): str(v) for k, v in value.items()}


def _check_frozen_baselines(systems: dict[str, str]) -> dict[str, str]:
    current = {task_id: _sha256(_normalize_prompt(systems[task_id])) for task_id in ALL_PROMPT_IDS}
    for path in BASELINE_FILES:
        text = _read_text(path, str(path.relative_to(REPO)))
        _ok(
            re.search(r"#\s*#69/#75\b", text) is not None,
            f"{path.name} 的冻结哈希基线注释未标注 #69/#75",
        )
        baseline = _parse_baseline_sha256(path)
        _ok(
            set(baseline) == set(ALL_PROMPT_IDS),
            f"{path.name} 的 BASELINE_SHA256 键必须恰为六个规划票；实际：{sorted(baseline)}",
        )
        for task_id in ALL_PROMPT_IDS:
            _ok(
                baseline[task_id] == current[task_id],
                f"{path.name} 的 {task_id} 基线哈希未与当前提示词同步："
                f"{task_id} 基线 {baseline[task_id]} != 当前 {current[task_id]}",
            )
        for task_id, frozen in PRE_MIGRATION_UNCHANGED.items():
            _ok(
                baseline[task_id] == frozen,
                f"{path.name} 的 {task_id} 未改提示词偏离迁移前基线："
                f"{baseline[task_id]} != {frozen}",
            )
        for task_id, old_sha in PRE_75_CHANGED.items():
            _ok(
                baseline[task_id] != old_sha and current[task_id] != old_sha,
                f"{task_id} 的哈希仍等于 #69 迁移后的 {old_sha}，#75 规则未反映到提示词/基线",
            )
    return current


def _check_unit_test_file() -> None:
    text = _read_text(TEST_FILE, "tests/unit/test_planning_prompts.py")
    try:
        tree = ast.parse(text, filename=str(TEST_FILE))
    except SyntaxError as exc:
        raise AssertionError(f"#75 tests/unit/test_planning_prompts.py 解析失败：{exc}") from None
    assert_sources = [
        ast.get_source_segment(text, node) or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.Assert)
    ]
    _ok(bool(assert_sources), "test_planning_prompts.py 不含任何 assert 断言")
    joined = "\n".join(assert_sources)

    missing_new = [token for token in NEW_TEST_ASSERTION_TOKENS if token not in joined]
    _ok(not missing_new, f"test_planning_prompts.py 缺少 #75 新增断言：{missing_new!r}")
    missing_old = [token for token in OLD_TEST_ASSERTION_TOKENS if token not in joined]
    _ok(not missing_old, f"test_planning_prompts.py 缺失/弱化了 #69 既有断言：{missing_old!r}")
    for token in OLD_NEGATIVE_ASSERTION_TARGETS:
        pattern = rf"assert\s+[\"']{re.escape(token)}[\"']\s+not\s+in\s+\w+"
        _ok(
            re.search(pattern, joined) is not None,
            f"test_planning_prompts.py 缺少 `{token}` 不在提示词中的负向断言",
        )
    _ok(
        re.search(r"assert\s+[\"']src/app\.py[\"']\s+in\s+", text) is None,
        "test_planning_prompts.py 仍含旧 `src/app.py` 正向断言",
    )
    _ok(
        re.search(r"pytest\.mark\.(?:skip|skipif|xfail)|pytest\.(?:skip|xfail)\s*\(", text) is None,
        "test_planning_prompts.py 含 skip/xfail 弱化标记",
    )


def _check_role_blocks(systems: dict[str, str]) -> None:
    try:
        from se.roles import load_roles
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#75 未实现：se.roles.load_roles 不可用：{exc}") from None
    try:
        loaded = load_roles()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#75 load_roles() 失败：{type(exc).__name__}: {exc}") from None
    _ok(isinstance(loaded, dict), "load_roles() 必须返回 dict")

    for task_id in TASK_IDS:
        role = TASK_ROLES[task_id]
        path = ROLES / role / "prompt.md"
        file_text = _lf(_read_text(path, f"roles/{role}/prompt.md"))
        _ok(role in loaded, f"load_roles() 缺少角色 {role!r}")
        loaded_prompt = getattr(loaded[role], "prompt", None)
        _ok(
            isinstance(loaded_prompt, str) and bool(loaded_prompt.strip()),
            f"load_roles()[{role!r}].prompt 必须是非空字符串",
        )
        _ok(
            _lf(loaded_prompt) == file_text,
            f"load_roles()[{role!r}].prompt 与 roles/{role}/prompt.md 不一致",
        )

        begin = f"<!-- se-planning-prompt: {task_id} -->\n"
        end = "<!-- /se-planning-prompt -->"
        _ok(
            file_text.count(begin) == 1,
            f"roles/{role}/prompt.md 的 {task_id} 起始标记应恰出现 1 次：{begin!r}",
        )
        start = file_text.find(begin) + len(begin)
        stop = file_text.find(end, start)
        _ok(stop >= 0, f"roles/{role}/prompt.md 的 {task_id} 缺少结束标记 {end!r}")
        block = file_text[start:stop]
        _ok(bool(block.strip()), f"roles/{role}/prompt.md 的 {task_id} 标记块为空")
        _ok(
            block == _lf(systems[task_id]),
            f"{task_id} 的 planning_request system 未逐字来自 roles/{role}/prompt.md 的标记块",
        )


def _run_isolated(cmd: list[str], label: str, timeout_s: int) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    _ok(uv is not None, "PATH 中找不到 uv，无法在隔离环境运行回归命令")
    argv = [uv, *cmd]
    try:
        proc = subprocess.run(
            argv,
            cwd=REPO,
            env=_isolated_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"#75 `{label}` 超过 {timeout_s}s 未完成") from None
    except OSError as exc:
        raise AssertionError(f"#75 无法启动 `{label}`：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        out_tail = (proc.stdout or "").strip()[-1200:]
        err_tail = (proc.stderr or "").strip()[-1200:]
        raise AssertionError(
            f"#75 `{label}` 退出码 {proc.returncode}，期望 0\n"
            f"STDOUT:\n{out_tail}\nSTDERR:\n{err_tail}"
        )
    return proc


def _run_pytest() -> str:
    proc = _run_isolated(
        ["run", "pytest", "-q", "tests/unit/test_planning_prompts.py"],
        "env -u SE_PROVIDER uv run pytest -q tests/unit/test_planning_prompts.py",
        PYTEST_TIMEOUT_S,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    _ok(bool(lines), "pytest -q 未输出摘要")
    summary = lines[-1]
    _ok("passed" in summary, f"pytest 摘要异常：{summary!r}")
    return summary


def _run_verify(script_name: str, ok_prefix: str) -> str:
    script = REPO / "tools" / "verify" / script_name
    _ok(script.is_file(), f"缺少既有 verify 脚本：tools/verify/{script_name}")
    proc = _run_isolated(
        ["run", "python", f"tools/verify/{script_name}"],
        f"uv run python tools/verify/{script_name}",
        VERIFY_TIMEOUT_S,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    ok_line = next((line for line in reversed(lines) if line.startswith(ok_prefix)), None)
    _ok(
        ok_line is not None,
        f"tools/verify/{script_name} 未打印 {ok_prefix} 通过行；"
        f"STDOUT={(proc.stdout or '')[-600:]!r}",
    )
    return ok_line


def _run() -> int:
    systems = _load_prompts()
    _check_p_test_rules(systems)
    _check_p_task_rules(systems)
    _check_project_agnostic(systems)
    _check_prompt_examples(systems)
    hashes = _check_frozen_baselines(systems)
    _check_unit_test_file()
    _check_role_blocks(systems)

    pytest_summary = _run_pytest()
    regressions = [
        ("ticket_23", _run_verify("ticket_23.py", "OK #23")),
        ("ticket_44a", _run_verify("ticket_44a.py", "OK #44a")),
        ("ticket_69", _run_verify("ticket_69.py", "OK #69")),
    ]

    hashes_text = " ".join(f"{task_id}={hashes[task_id]}" for task_id in ALL_PROMPT_IDS)
    regression_text = "; ".join(f"{name}=ok[{line}]" for name, line in regressions)
    print(
        f"OK #75 prompt_sha256=({hashes_text}) pytest=({pytest_summary}) "
        f"regressions=({regression_text}) examples=P-TEST_syntax=ok/P-TASK_entry=ok"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if str(exc).startswith("#75"):
            raise
        raise AssertionError(f"#75 {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#75 未预期异常 {type(exc).__name__}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
