#!/usr/bin/env python3
"""#76 验收：任务锚点只接受 design.md 的 ## 标题并让 P-TASK 文档门禁全量校验。

本脚本由不实现该票的一方独立编写（D-098）。全程离线，不联网、不读取或打印
任何真实密钥，并仅按变量名过滤宿主 ``SE_PROVIDER`` / ``SE_MODEL_PROVIDER`` /
``SE_FAKE_KEY`` / ``SE_LIVE`` 与 ``ANTHROPIC_*`` / ``OPENAI_*`` / ``DEEPSEEK_*``
/ ``API_*`` 及 ``*_API_KEY`` / ``*_TOKEN`` / ``*_SECRET`` / ``*_PASSWORD``
环境变量（不输出任何值）。

校验 BACKLOG #76 验收：

1. 经公开入口 ``se.runtime.planning_request('P-TASK')`` 断言新增规则文本存在：
   只有行首 ``## `` 标题编号合法、``### `` 子节标题不是合法 design-section
   锚点、即使 design.md 含 ``### 3.1`` 子节也不得写 ``3.1``、写前逐行核对并
   确保编号恰好匹配一个 ``## `` 标题；同时保留 #69/#75 既有 P-TASK 规则
   （design-section 写法、TC/依赖分配、allowed-files、占位符、每个 TC 被引用、
   playbook、至少 1 个任务项、正文 400 字等），旧样例硬编码 token 不存在。
2. 经公开 ``se.runtime.PlanningExecutor.verify({'task_id': 'P-TASK'}, tmp_path)``
   对临时 ``artifacts/design.md`` + ``task.md`` 做行为矩阵：多任务合法 ``2``/``3``
   通过；``3.1``（含作为第二个任务、首个锚点合法时）拒绝；重复 ``## 3.`` 标题、
   不存在的 ``## 4``、无任何 design-section、缺少任一 frontmatter 字段均拒绝；
   ``## 3.1`` 不得被 ``3`` 前缀命中、顶层 ``## 1.2`` 可被 ``1.2`` 命中；
   P-DISCUSSION 既有校验不受影响。
3. ``roles/planner/prompt.md`` 的 P-TASK 标记块与 planning_request system 逐字
   一致且 ``se.roles.load_roles()`` 的 planner prompt 与文件一致；解析
   ticket_23/44a 的 ``BASELINE_SHA256`` 及 ticket_72/73 的冻结哈希字典，确认
   六个提示词与当前归一化 SHA-256 一致、P-TASK == 期望值、P-PROPOSAL /
   P-REQUIREMENT 保持迁移前基线；tests/unit/test_planning_prompts.py 含新断言
   与 verify 行为测试。
4. 隔离环境实际运行 ``env -u SE_PROVIDER uv run pytest -q
   tests/unit/test_planning_prompts.py`` 与 ``uv run python
   tools/verify/ticket_23.py``、ticket_44a.py、ticket_69.py、ticket_75.py
   均退出 0。

全部通过打印一行 ``OK #76 ...``（含矩阵结果、pytest 摘要与回归结果）并退出 0；
失败抛带 ``#76`` 前缀的 AssertionError（退出码 1）。
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
HASH_DICT_FILES = (
    ("ticket_23.py", ("BASELINE_SHA256",)),
    ("ticket_44a.py", ("BASELINE_SHA256",)),
    ("ticket_72.py", ("PLANNING_PROMPT_HASHES",)),
    ("ticket_73.py", ("FROZEN_PLANNING_SHA256",)),
)
ALL_PROMPT_IDS = (
    "P-PROPOSAL",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
)
EXPECTED_P_TASK_SHA256 = "c36aec86f4b884fc989fa90dd3f8d9247d3bf514c95a7aff30d5be3e0f9d4fb8"
PRE_MIGRATION_UNCHANGED = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
}

#: #76 在 P-TASK 规则 6 中新增的锚点约束关键文本。
P_TASK_NEW_RULE_TOKENS = (
    "`### ` 子节标题不是合法 design-section 锚点",
    "即使其中有 `### 3.1` 子节也不得写 `3.1`",
    "恰好匹配一个 `## ` 标题",
    "只有行首 `## ` 的标题编号合法",
    "逐行核对 design.md 的 `## ` 标题",
)

#: #69/#75 既有 P-TASK 规则（#76 不得删弱）。
P_TASK_EXISTING_TOKENS = (
    "design-section 必须写 design.md 中某个 `## <编号>` 标题的编号本身",
    "不要带标题末尾的句点",
    "test-cases 必须非空且全部是 test.md 中真实存在的 TC 编号",
    "test.md 中的每个 TC 必须至少被一个任务的 test-cases 引用",
    "allowed-files 必须非空",
    "不得保留 <...> 占位符",
    "coding.v1",
    "test-code.v1",
    "## Phase 1",
    "至少 1 个任务项",
    "1–5 个",
    "按依赖顺序",
    "干净 worktree",
    "deploy_cmd",
    "probe_cmd",
    "deps 都已完成合并",
    "每个任务项仍然只占一行",
    "至少 400 字中文说明",
    "分配 test-cases 前必须逐个核对每个 TC 的 deploy_cmd/probe_cmd 实际调用的入口与功能",
    "需要后续任务才实现的功能的 TC 不得分配给前置任务",
    "每个任务至少 1 个可在本任务完成且 deps 合并后通过的 test-cases",
    "若某个基础层任务没有仅依赖其产出即可通过的 TC",
    "allowed-files 必须包含该任务分配到 TC 的 deploy_cmd/probe_cmd 所调用的入口与模块文件",
    "逐个 TC 说明分配到哪个任务及依据",
    "kind: coding",
    "design-section:",
    "test-cases:",
    "allowed-files:",
    "retry-limit:",
    "scope:",
)

#: 旧提示词中的最小样例/硬编码 token（#69 起禁止重新出现）。
FORBIDDEN_SAMPLE_TOKENS = (
    "src/app.py",
    "只写一个任务项",
    "必须原样保留下面这个用例块",
    "最稳妥是直接照抄",
    "必须保留 src/app.py",
    "待办",
)

#: #76 在 tests/unit/test_planning_prompts.py 中必须新增的断言文本。
UNIT_TEST_PROMPT_TOKENS = (
    "`### ` 子节标题不是合法 design-section 锚点",
    "即使其中有 `### 3.1` 子节也不得写 `3.1`",
    "恰好匹配一个 `## ` 标题",
)
UNIT_TEST_FUNCTION = "test_task_verify_rejects_subsection_anchor"

TASK_FRONTMATTER = (
    "---\n"
    "doc_id: task\n"
    "type: task\n"
    "doc_status: draft\n"
    "version: 00000000\n"
    "depends_on: [design@00000000, test@00000000]\n"
    "author_role: planner\n"
    "created_at: 2026-12-20T00:00:00Z\n"
    "---\n\n"
    "## Phase 1\n\n"
)
TASK_FRONTMATTER_FIELDS = (
    "doc_id",
    "type",
    "doc_status",
    "version",
    "depends_on",
    "author_role",
)

#: 与 stage 6 run5 现场一致：design.md 只有 ## 1./2./3. 顶层标题与 ### 子节。
BASE_DESIGN = (
    "## 1. 架构总览\n\n### 1.1 分层\n\n"
    "## 2. 模块划分与依赖\n\n### 2.1 模块职责\n\n"
    "## 3. 核心数据结构\n\n### 3.1 数据库表结构\n"
)

DISCUSSION_TEXT = (
    "---\n"
    "doc_id: discussion\n"
    "type: discussion\n"
    "doc_status: draft\n"
    "version: 11111111\n"
    "depends_on: []\n"
    "author_role: orchestrator\n"
    "created_at: 2026-12-20T00:00:00Z\n"
    "---\n\n"
    "### pm-R1\n"
    "claim: 推进最小闭环\n"
    "evidence: docs/spec.md\n"
    'risk: ""\n'
    "response_to: null\n"
    "stop: false\n\n"
    "## open_questions\n\n"
    "- 无\n"
)

PYTEST_TIMEOUT_S = 240
VERIFY_TIMEOUT_S = 360
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#76"):
            text = f"#76 {text}"
        raise AssertionError(text)


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_prompt(text: str) -> str:
    """与 ticket_23 / ticket_44a / ticket_69 / ticket_72 / ticket_73 相同的归一化。"""
    return "\n".join(line.rstrip() for line in _lf(text).split("\n")).strip("\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_text(path: Path, label: str) -> str:
    _ok(path.is_file(), f"缺少文件：{label}（{path}）")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssertionError(f"#76 读取 {label} 失败：{type(exc).__name__}: {exc}") from None


def _require_all(text: str, tokens: tuple[str, ...], label: str) -> None:
    missing = [token for token in tokens if token not in text]
    _ok(not missing, f"{label} 缺少必需 token：{missing!r}")


def _load_prompts() -> dict[str, str]:
    try:
        from se.runtime import planning_request
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#76 未实现：se.runtime.planning_request 不可用：{exc}") from None

    systems: dict[str, str] = {}
    for task_id in ALL_PROMPT_IDS:
        try:
            request = planning_request(task_id)
        except Exception as exc:  # noqa: BLE001 - surface as a clear red assertion
            raise AssertionError(
                f"#76 planning_request({task_id!r}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        _ok(isinstance(request, dict), f"planning_request({task_id!r}) 必须返回 dict")
        system = request.get("system")
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"planning_request({task_id!r})['system'] 必须是非空字符串",
        )
        systems[task_id] = system
    return systems


def _check_p_task_prompt(system: str) -> None:
    _require_all(system, P_TASK_NEW_RULE_TOKENS, "P-TASK 新增 design-section 锚点规则")
    _require_all(system, P_TASK_EXISTING_TOKENS, "P-TASK 既有 #69/#75 规则")
    found = [token for token in FORBIDDEN_SAMPLE_TOKENS if token in system]
    _ok(not found, f"P-TASK 仍含旧样例硬编码 token：{found!r}")


def _check_marker_block(system: str) -> None:
    path = ROLES / "planner" / "prompt.md"
    text = _lf(_read_text(path, "roles/planner/prompt.md"))
    begin = "<!-- se-planning-prompt: P-TASK -->\n"
    end = "<!-- /se-planning-prompt -->"
    _ok(
        text.count(begin) == 1,
        f"roles/planner/prompt.md 的 P-TASK 起始标记应恰出现 1 次：{begin!r}",
    )
    start = text.find(begin) + len(begin)
    stop = text.find(end, start)
    _ok(stop >= 0, f"roles/planner/prompt.md 的 P-TASK 缺少结束标记 {end!r}")
    block = text[start:stop]
    _ok(bool(block.strip()), "roles/planner/prompt.md 的 P-TASK 标记块为空")
    _ok(
        block == _lf(system),
        "P-TASK 的 planning_request system 与 roles/planner/prompt.md 标记块未逐字一致",
    )
    try:
        from se.roles import load_roles
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#76 未实现：se.roles.load_roles 不可用：{exc}") from None
    try:
        loaded = load_roles()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#76 load_roles() 失败：{type(exc).__name__}: {exc}") from None
    _ok(isinstance(loaded, dict) and "planner" in loaded, "load_roles() 缺少 planner 角色")
    loaded_prompt = getattr(loaded["planner"], "prompt", None)
    _ok(
        isinstance(loaded_prompt, str) and _lf(loaded_prompt) == text,
        "load_roles()['planner'].prompt 与 roles/planner/prompt.md 不一致",
    )


def _check_unit_test_file() -> None:
    text = _read_text(TEST_FILE, "tests/unit/test_planning_prompts.py")
    try:
        tree = ast.parse(text, filename=str(TEST_FILE))
    except SyntaxError as exc:
        raise AssertionError(f"#76 tests/unit/test_planning_prompts.py 解析失败：{exc}") from None
    functions = {
        node.name: ast.get_source_segment(text, node) or ""
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    _ok(
        UNIT_TEST_FUNCTION in functions,
        f"tests/unit/test_planning_prompts.py 缺少测试函数 {UNIT_TEST_FUNCTION}",
    )
    body = functions[UNIT_TEST_FUNCTION]
    _ok("PlanningExecutor.verify" in body, "新测试未调用公开 PlanningExecutor.verify")
    _ok('"P-TASK"' in body or "'P-TASK'" in body, "新测试未校验 P-TASK")
    _require_all(
        body,
        ("design-section: 3.1;", "design-section: 3;"),
        "新测试的 design-section 正反例",
    )
    _ok("== 1" in body and "== 0" in body, "新测试缺少 == 1（拒绝）与 == 0（接受）断言")
    _require_all(text, UNIT_TEST_PROMPT_TOKENS, "test_planning_prompts.py 的 #76 提示词断言")
    _ok(
        re.search(r"pytest\.mark\.(?:skip|skipif|xfail)|pytest\.(?:skip|xfail)\s*\(", text) is None,
        "test_planning_prompts.py 含 skip/xfail 弱化标记",
    )


def _parse_hash_dict(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    text = _read_text(path, str(path.relative_to(REPO)))
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        raise AssertionError(f"#76 解析 {path.name} 失败：{exc}") from None
    value: Any = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError) as exc:
                        raise AssertionError(
                            f"#76 {path.name} 的 {target.id} 不是字面量字典：{exc}"
                        ) from None
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id in names and node.value is not None:
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError) as exc:
                    raise AssertionError(
                        f"#76 {path.name} 的 {target.id} 不是字面量字典：{exc}"
                    ) from None
    _ok(isinstance(value, dict), f"{path.name} 缺少字面量哈希字典（{'/'.join(names)}）")
    _ok(
        all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
        f"{path.name} 的哈希字典必须是 str -> str 映射",
    )
    return {str(k): str(v) for k, v in value.items()}


def _check_baselines(systems: dict[str, str]) -> str:
    current = {task_id: _sha256(_normalize_prompt(systems[task_id])) for task_id in ALL_PROMPT_IDS}
    _ok(
        current["P-TASK"] == EXPECTED_P_TASK_SHA256,
        f"P-TASK 当前规范化哈希异常：{current['P-TASK']} != {EXPECTED_P_TASK_SHA256}",
    )
    checked: list[str] = []
    for filename, names in HASH_DICT_FILES:
        path = REPO / "tools" / "verify" / filename
        baseline = _parse_hash_dict(path, names)
        _ok(
            set(baseline) == set(ALL_PROMPT_IDS),
            f"{filename} 的哈希字典键必须恰为六个规划票；实际：{sorted(baseline)}",
        )
        for task_id in ALL_PROMPT_IDS:
            _ok(
                baseline[task_id] == current[task_id],
                f"{filename} 的 {task_id} 冻结哈希与当前提示词不一致："
                f"{baseline[task_id]} != {current[task_id]}",
            )
        for task_id, frozen in PRE_MIGRATION_UNCHANGED.items():
            _ok(
                baseline[task_id] == frozen,
                f"{filename} 的 {task_id} 偏离迁移前基线：{baseline[task_id]} != {frozen}",
            )
        _ok(
            baseline["P-TASK"] == EXPECTED_P_TASK_SHA256,
            f"{filename} 的 P-TASK 基线不是 {EXPECTED_P_TASK_SHA256}：{baseline['P-TASK']}",
        )
        checked.append(filename)
    return f"{len(checked)}/4"


def _task_item(item_id: str, section: str | None) -> str:
    fields = [f"id: {item_id}", "kind: coding", "deps: -"]
    if section is not None:
        fields.append(f"design-section: {section}")
    fields.extend(
        [
            "test-cases: TC-01",
            "allowed-files: app.py",
            "retry-limit: 3",
            "scope: core",
        ]
    )
    return f"- [ ] {item_id} 实现模块 <!-- {'; '.join(fields)} -->\n"


def _task_doc(*items: str) -> str:
    return TASK_FRONTMATTER + "".join(items)


def _check_matrix(root: Path) -> str:
    try:
        from se.runtime import PlanningExecutor
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#76 未实现：se.runtime.PlanningExecutor 不可用：{exc}") from None

    results: list[str] = []

    def check(name: str, design: str, task: str, expected: int) -> None:
        run_dir = root / name
        artifacts = run_dir / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "design.md").write_text(design, encoding="utf-8")
        (artifacts / "task.md").write_text(task, encoding="utf-8")
        actual = PlanningExecutor.verify({"task_id": "P-TASK"}, run_dir)
        _ok(actual == expected, f"行为矩阵 {name}：verify 返回 {actual!r}，期望 {expected}")
        results.append(f"{name}={actual}")

    check(
        "valid_two_tasks",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", "2"), _task_item("T1.2", "3")),
        0,
    )
    check(
        "subsection_3.1",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", "3.1")),
        1,
    )
    check(
        "second_task_3.1",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", "2"), _task_item("T1.2", "3.1")),
        1,
    )
    check(
        "first_task_3.1",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", "3.1"), _task_item("T1.2", "2")),
        1,
    )
    check(
        "duplicate_heading_3",
        "## 1. 架构总览\n\n## 2. 模块\n\n## 3. 数据\n\n## 3. 重复\n",
        _task_doc(_task_item("T1.1", "3")),
        1,
    )
    check(
        "missing_heading_4",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", "4")),
        1,
    )
    check(
        "no_design_section",
        BASE_DESIGN,
        _task_doc(_task_item("T1.1", None)),
        1,
    )
    for field_name in TASK_FRONTMATTER_FIELDS:
        prefix = f"{field_name}:"
        field_line = next(
            line for line in TASK_FRONTMATTER.splitlines(keepends=True) if line.startswith(prefix)
        )
        broken = TASK_FRONTMATTER.replace(field_line, "", 1)
        _ok(broken != TASK_FRONTMATTER, f"未能从 frontmatter 移除 {prefix}")
        check(f"missing_{field_name}", BASE_DESIGN, broken + _task_item("T1.1", "3"), 1)
    check(
        "prefix_3_vs_3.1",
        "## 1. 架构总览\n\n## 3.1 数据表\n",
        _task_doc(_task_item("T1.1", "3")),
        1,
    )
    check(
        "top_level_1.2",
        "## 1. 架构总览\n\n## 1.2 子模块划分\n",
        _task_doc(_task_item("T1.1", "1.2")),
        0,
    )

    discussion_dir = root / "discussion"
    artifacts = discussion_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "discussion.md").write_text(DISCUSSION_TEXT, encoding="utf-8")
    valid = PlanningExecutor.verify({"task_id": "P-DISCUSSION"}, discussion_dir)
    _ok(valid == 0, f"行为矩阵 P-DISCUSSION 合法样本：verify 返回 {valid!r}，期望 0")
    (artifacts / "discussion.md").write_text(
        DISCUSSION_TEXT.replace("claim: 推进最小闭环\n", "", 1), encoding="utf-8"
    )
    invalid = PlanningExecutor.verify({"task_id": "P-DISCUSSION"}, discussion_dir)
    _ok(invalid == 1, f"行为矩阵 P-DISCUSSION 缺 claim 字段：verify 返回 {invalid!r}，期望 1")
    results.append(f"discussion_valid={valid}")
    results.append(f"discussion_invalid={invalid}")
    return ",".join(results)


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


def _run_isolated(cmd: list[str], label: str, timeout_s: int) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    if uv is None:
        raise AssertionError("#76 PATH 中找不到 uv，无法在隔离环境运行回归命令")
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
        raise AssertionError(f"#76 `{label}` 超过 {timeout_s}s 未完成") from None
    except OSError as exc:
        raise AssertionError(f"#76 无法启动 `{label}`：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        out_tail = (proc.stdout or "").strip()[-1200:]
        err_tail = (proc.stderr or "").strip()[-1200:]
        raise AssertionError(
            f"#76 `{label}` 退出码 {proc.returncode}，期望 0\n"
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
    ok_line = next((line for line in lines if line.startswith(ok_prefix)), None)
    _ok(
        ok_line is not None,
        f"tools/verify/{script_name} 未打印 {ok_prefix} 通过行；"
        f"STDOUT={(proc.stdout or '')[-600:]!r}",
    )
    return ok_line


def _run() -> int:
    systems = _load_prompts()
    system = systems["P-TASK"]
    _check_p_task_prompt(system)
    _check_marker_block(system)
    _check_unit_test_file()
    baseline_summary = _check_baselines(systems)
    with tempfile.TemporaryDirectory(prefix="se-verify-76-") as raw_tmp:
        matrix_summary = _check_matrix(Path(raw_tmp))
    pytest_summary = _run_pytest()
    regressions: list[str] = []
    for script_name, ok_prefix in (
        ("ticket_23.py", "OK #23"),
        ("ticket_44a.py", "OK #44a"),
        ("ticket_69.py", "OK #69"),
        ("ticket_75.py", "OK #75"),
    ):
        _run_verify(script_name, ok_prefix)
        regressions.append(f"{script_name.removesuffix('.py')}=ok")

    print(
        f"OK #76 prompt_rules=ok marker_block=verbatim "
        f"baselines={baseline_summary} P-TASK={EXPECTED_P_TASK_SHA256} "
        f"unit_test_assertions=ok matrix=({matrix_summary}) "
        f"pytest=({pytest_summary}) regressions=({','.join(regressions)})"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if str(exc).startswith("#76"):
            raise
        raise AssertionError(f"#76 {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#76 未预期异常 {type(exc).__name__}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
