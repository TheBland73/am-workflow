#!/usr/bin/env python3
"""#69 验收：generic-planning-prompts（D-098 非实现方独立编写）。

仅经包根公开入口 ``se.runtime.planning_request`` / ``se.roles.load_roles``
与仓库文件校验 BACKLOG #69 验收：

1. P-SPEC / P-DESIGN / P-TEST / P-TASK 四个 system prompt 不含旧的最小样例
   硬编码 token（``src/app.py``、“只写一个任务项”、“必须原样保留下面这个
   用例块”、“最稳妥是直接照抄”、“必须保留 src/app.py”），也不含“待办”样例词。
2. 输出契约保持完整：artifact 名、frontmatter 七字段、``{"artifact": ...,
   "content": ...}`` JSON 输出要求、固定标题（P-SPEC/P-DESIGN 各三个 ``##``、
   P-TEST ``### TC-01``、P-TASK ``## Phase 1``）。
3. 通用化要求真实存在：P-SPEC 要可执行启动命令/入口并标注对应 REQ 编号
   （沿用 requirement.md）；P-DESIGN 要文件路径与 spec 一致且可运行（不联网装
   第三方依赖）；P-TEST 要可追溯 spec.md 中标注的 REQ 编号（不得编造）、真实行为
   断言、禁止空转/占位/永真/只检查文件存在、deploy/probe 真实可执行且直接
   argv/不依赖外部网络、规范字段行（顶格/无缩进/无加粗/无代码围栏）、可多条 TC；
   P-TASK 允许 1..N 任务（按依赖拆成多个）、allowed-files 非空且来自 design
   真实路径、design-section 写不含末尾句点的标题编号、test-cases 非空且锚点真实、
   每个 TC 至少被一个任务引用、playbook 仅 coding.v1/test-code.v1、deps 顺序与
   每任务 gate 语义。
4. ``tests/unit/test_planning_prompts.py`` 已同步为通用契约断言（不含旧
   ``src/app.py`` 正断言或旧骨架行断言），并实际运行
   ``uv run pytest -q tests/unit/test_planning_prompts.py`` 退出 0。
5. 历史冻结基线同步：用与 ticket_23/ticket_44a 相同的归一化计算当前六个规划
   system 的 SHA-256，解析两个脚本中的 ``BASELINE_SHA256`` 字典并逐项核对；
   P-PROPOSAL / P-REQUIREMENT 仍等于迁移前基线值。
6. 四个 prompt 的 ``<!-- se-planning-prompt: ... -->`` 标记块存在于对应
   ``roles/*/prompt.md``，且与 ``planning_request`` 返回的 system 归一化一致。

失败抛 ``AssertionError("#69 ...")``（退出码 1）；全部通过打印
``OK #69 ...`` 并退出 0。不访问真实模型 API，不读取/打印任何密钥。
"""

from __future__ import annotations

import ast
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        _reconfigure(encoding="utf-8", errors="replace")

ROLES = ROOT / "roles"
TEST_FILE = ROOT / "tests" / "unit" / "test_planning_prompts.py"
BASELINE_FILES = (
    ROOT / "tools" / "verify" / "ticket_23.py",
    ROOT / "tools" / "verify" / "ticket_44a.py",
)

TASK_IDS = ("P-SPEC", "P-DESIGN", "P-TEST", "P-TASK")
ALL_PROMPT_IDS = (
    "P-PROPOSAL",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
)
TASK_ARTIFACTS = {
    "P-SPEC": ("spec.md", ("## 1. 接口定义", "## 2. 业务状态机与规则", "## 3. 边界条件与错误码")),
    "P-DESIGN": ("design.md", ("## 1. 架构总览", "## 2. 模块划分与依赖", "## 3. 核心数据结构")),
    "P-TEST": ("test.md", ("### TC-01",)),
    "P-TASK": ("task.md", ("## Phase 1",)),
}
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

#: 旧提示词中的最小样例/硬编码 token（#69 acceptance 1）。
FORBIDDEN_SAMPLE_TOKENS = (
    "src/app.py",
    "只写一个任务项",
    "必须原样保留下面这个用例块",
    "最稳妥是直接照抄",
    "必须保留 src/app.py",
    "待办",
)

#: 迁移前冻结的基线值；#69 不应改动这两个未重写的提示词（acceptance 3）。
PRE_MIGRATION_UNCHANGED = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
}

#: #69 迁移前（main 上）四个被重写提示词的哈希；当前值必须确实发生变化。
PRE_MIGRATION_CHANGED = {
    "P-SPEC": "6fe1c98a67d7d22b196ec3223112096b3efd96414e0a531e843a860295dd85ac",
    "P-DESIGN": "a2da6530fba49b170fd3e0d32d50a5ffa3558b924c97a4468affa4562e1c20ed",
    "P-TEST": "1b998203c9e80c5b2402c962636fe0b0f4167b13f0d954bab542995633f674c6",
    "P-TASK": "5a0fd4f9dd2728f1aa8074be6408aec12c0e6b9a5a08311a038c69dd20e39a2f",
}

PYTEST_TIMEOUT_S = 180


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#69"):
            text = f"#69 {text}"
        raise AssertionError(text)


def _normalize(text: str) -> str:
    """与 tools/verify/ticket_23.py / ticket_44a.py 相同的归一化。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip("\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_text(path: Path, label: str) -> str:
    _ok(path.is_file(), f"缺少文件：{label}（{path}）")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssertionError(f"#69 读取 {label} 失败：{type(exc).__name__}: {exc}") from None


def _require_any(text: str, options: tuple[str, ...], label: str) -> None:
    _ok(
        any(option in text for option in options),
        f"{label} 缺少关键词之一 {options!r}",
    )


def _require_all(text: str, tokens: tuple[str, ...], label: str) -> None:
    missing = [token for token in tokens if token not in text]
    _ok(not missing, f"{label} 缺少必需 token：{missing!r}")


def _load_planning_prompts() -> dict[str, str]:
    try:
        from se.runtime import planning_request
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#69 未实现：se.runtime.planning_request 不可用：{exc}") from None

    systems: dict[str, str] = {}
    for task_id in ALL_PROMPT_IDS:
        try:
            request = planning_request(task_id)
        except Exception as exc:  # noqa: BLE001 - surface as clear red assertion
            raise AssertionError(
                f"#69 planning_request({task_id!r}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        _ok(isinstance(request, dict), f"planning_request({task_id!r}) 必须返回 dict")
        system = request.get("system")
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"planning_request({task_id!r})['system'] 必须是非空字符串",
        )
        systems[task_id] = system
    return systems


def _check_no_hardcoded_samples(systems: dict[str, str]) -> None:
    for task_id in TASK_IDS:
        system = systems[task_id]
        found = [token for token in FORBIDDEN_SAMPLE_TOKENS if token in system]
        _ok(
            not found,
            f"{task_id} 的 system prompt 仍含旧样例硬编码 token：{found!r}",
        )
    print("OK #69 四个 system prompt 均无硬编码样例 token")


def _check_output_contract(systems: dict[str, str]) -> None:
    for task_id in TASK_IDS:
        system = systems[task_id]
        artifact, headings = TASK_ARTIFACTS[task_id]
        _ok(artifact in system, f"{task_id} 的 system prompt 缺少 artifact 名 {artifact!r}")
        _require_all(system, FRONTMATTER_FIELDS, f"{task_id} 的 frontmatter 契约")
        _ok("JSON" in system, f"{task_id} 的 system prompt 缺少 JSON 输出要求")
        _ok(
            '{"artifact": ' in system and '"content":' in system,
            f'{task_id} 的 system prompt 缺少 `{{"artifact": ..., "content": ...}}` 输出要求',
        )
        _ok(
            f'{{"artifact": "{artifact}", "content":' in system,
            f"{task_id} 的 system prompt 缺少 artifact={artifact!r} 的 JSON 输出形状",
        )
        for heading in headings:
            _ok(heading in system, f"{task_id} 的 system prompt 缺少固定标题 {heading!r}")
        _require_all(
            system,
            ("【你是谁】", "【你要产出什么】", "【输出形状】", "硬性规则："),
            f"{task_id} 的 system prompt 结构",
        )
    _ok(
        len(TASK_ARTIFACTS["P-SPEC"][1]) == 3 and len(TASK_ARTIFACTS["P-DESIGN"][1]) == 3,
        "验收定义要求 P-SPEC/P-DESIGN 各有三个固定 ## 标题",
    )
    print("OK #69 输出契约（artifact/frontmatter/JSON/固定标题）完整")


def _check_generalization_requirements(systems: dict[str, str]) -> None:
    spec = systems["P-SPEC"]
    _ok("spec.md" in spec, "P-SPEC 的 system prompt 缺少 spec.md")
    _require_all(spec, ("启动命令", "入口"), "P-SPEC 启动入口要求")
    _require_any(
        spec,
        ("可执行的启动命令", "真实可执行的启动命令", "可执行启动命令"),
        "P-SPEC 可执行启动命令要求",
    )
    _require_all(spec, ("第三方依赖", "联网"), "P-SPEC 运行时/离线约束")
    _require_any(spec, ("无需联网", "不依赖联网", "不依赖网络", "离线"), "P-SPEC 离线约束")
    _require_all(
        spec,
        ("标注其对应的 REQ 编号", "沿用上游 requirement.md", "REQ-01"),
        "P-SPEC 标注对应 REQ 编号要求（沿用 requirement.md）",
    )

    design = systems["P-DESIGN"]
    _ok("design.md" in design, "P-DESIGN 的 system prompt 缺少 design.md")
    _require_all(design, ("文件路径", "spec.md"), "P-DESIGN 文件路径与 spec 一致性要求")
    _require_any(design, ("启动入口", "启动方式"), "P-DESIGN 启动入口要求")
    _require_any(design, ("一致", "对应"), "P-DESIGN 与 spec 一致性措辞")
    _require_all(design, ("第三方依赖", "联网"), "P-DESIGN 运行时/离线约束")
    _require_any(design, ("不依赖联网", "无需联网", "不依赖网络", "离线"), "P-DESIGN 离线约束")

    test = systems["P-TEST"]
    _ok("test.md" in test, "P-TEST 的 system prompt 缺少 test.md")
    _require_all(test, ("spec.md", "requirement"), "P-TEST 可追溯 requirement/spec 要求")
    _ok(
        "requirement.md" not in test,
        "P-TEST 不应再引用上游不存在的 requirement.md（REQ 编号来自 spec.md）",
    )
    _require_all(
        test,
        ("spec.md 中对应接口/规则标注的 REQ 编号", "requirement 字段必须填写", "REQ-01"),
        "P-TEST requirement 字段填 spec.md 标注的 REQ 编号",
    )
    _require_all(
        test,
        ("不得编造 spec.md 未出现的 requirement 编号",),
        "P-TEST 不得编造 spec.md 未出现的 requirement 编号",
    )
    _require_all(
        test,
        ("顶格", "无缩进", "无列表符号", "无加粗", "无代码围栏", "英文半角"),
        "P-TEST 字段行规范（顶格/无缩进/无加粗/无代码围栏）",
    )
    _require_any(
        test,
        ("真实行为断言", "真实断言 spec 行为"),
        "P-TEST 真实行为断言要求",
    )
    _require_all(
        test, ("空转", "占位", "永真", "只检查文件存在"), "P-TEST 禁止空转/占位/永真/只查文件"
    )
    _require_all(test, ("deploy_cmd", "probe_cmd"), "P-TEST deploy/probe 命令字段")
    _require_any(
        test,
        ("真实可执行命令", "必须真实可执行", "真实可执行"),
        "P-TEST deploy/probe 真实可执行要求",
    )
    _require_all(test, ("argv",), "P-TEST deploy/probe 直接 argv 要求")
    _require_all(test, ("外部网络", "state.json"), "P-TEST 不依赖外部网络/state.json 要求")
    _require_any(test, ("可写多条", "多条用例", "TC-02"), "P-TEST 可写多条 TC 要求")
    _require_any(test, ("至少一条", "至少 1 条", "至少一条用例"), "P-TEST 至少一条用例要求")

    task = systems["P-TASK"]
    _ok("task.md" in task, "P-TASK 的 system prompt 缺少 task.md")
    _require_all(task, ("至少 1 个任务项",), "P-TASK 至少 1 个任务项要求")
    _require_all(
        task,
        ("按依赖拆成多个", "多个任务项", "1–5 个"),
        "P-TASK 允许按依赖拆成多个（1–5 个）任务",
    )
    _ok("allowed-files 必须非空" in task, "P-TASK 缺少 allowed-files 必须非空约束")
    _require_all(
        task,
        ("design.md", "真实文件路径", "路径必须来自 design.md"),
        "P-TASK allowed-files 来自 design 真实路径要求",
    )
    _require_all(
        task,
        ("design-section", "design.md", "标题编号", "写 `1`", "写 `1.2`"),
        "P-TASK design-section 写 design.md 标题编号本身",
    )
    _require_all(
        task,
        ("不含标题末尾句点", "不要带标题末尾的句点"),
        "P-TASK design-section 不含标题末尾句点",
    )
    _require_all(
        task,
        ("test-cases", "test-cases 必须非空", "真实存在的 TC 编号", "test.md"),
        "P-TASK test-cases 非空且锚点真实",
    )
    _require_all(
        task,
        ("playbook", "仅允许", "coding.v1", "test-code.v1"),
        "P-TASK playbook 合法取值（coding.v1 / test-code.v1）",
    )
    _require_any(
        task,
        ("每个 TC 必须至少被一个任务", "每个 TC 必须至少被一个任务的 test-cases 引用"),
        "P-TASK 每个 TC 至少被一个任务引用要求",
    )
    _require_any(task, ("按依赖顺序", "deps 保证顺序", "依赖顺序"), "P-TASK deps 顺序要求")
    _require_all(
        task,
        ("deps", "干净 worktree", "deploy_cmd", "probe_cmd", "deps 都已完成合并"),
        "P-TASK 每任务 gate 语义",
    )
    print("OK #69 四个 prompt 的通用化契约要求均存在")


def _check_unit_test_file() -> None:
    text = _read_text(TEST_FILE, "tests/unit/test_planning_prompts.py")
    # 旧示例的“正断言”/旧骨架行必须消失（负断言 `"src/app.py" not in system` 允许保留）。
    positive_src_app = re.search(r"assert\s+[\"']src/app\.py[\"']\s+in\b", text)
    _ok(
        positive_src_app is None,
        "test_planning_prompts.py 仍含旧的正向 `src/app.py` 断言",
    )
    old_skeleton_tokens = (
        "实现最小流程",
        "- [ ] T1.1",
        "test_task_skeleton_is_parseable",
        "test_test_skeleton_has_executable_commands",
        "allowed-files 不能为空",
        '"deploy_cmd: python -c"',
        '"probe_cmd: python -c"',
        "真实存在的 TC 编号",
    )
    found_old = [token for token in old_skeleton_tokens if token in text]
    _ok(
        not found_old,
        f"test_planning_prompts.py 仍含旧骨架断言 token：{found_old!r}",
    )
    _ok(
        re.search(r"[\"']src/app\.py[\"']\s+not\s+in\s+system", text) is not None,
        "test_planning_prompts.py 缺少 `src/app.py` 不再出现的负向断言",
    )
    _require_all(
        text,
        (
            "启动命令",
            "标注其对应的 REQ 编号",
            "不得编造",
            "无缩进、无列表符号、无加粗、无代码围栏",
            "不含标题末尾句点",
            "coding.v1",
            "test-code.v1",
            "allowed-files 必须非空",
            "not in system",
        ),
        "test_planning_prompts.py 通用契约断言",
    )

    uv = shutil.which("uv")
    _ok(uv is not None, "PATH 中找不到 uv，无法运行 tests/unit/test_planning_prompts.py")
    cmd = [uv, "run", "pytest", "-q", "tests/unit/test_planning_prompts.py"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PYTEST_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(
            f"#69 `uv run pytest -q tests/unit/test_planning_prompts.py` "
            f"超过 {PYTEST_TIMEOUT_S}s 未完成"
        ) from None
    except OSError as exc:
        raise AssertionError(f"#69 无法启动 uv run pytest：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        out_tail = (proc.stdout or "").strip()[-800:]
        err_tail = (proc.stderr or "").strip()[-800:]
        raise AssertionError(
            "#69 `uv run pytest -q tests/unit/test_planning_prompts.py` "
            f"退出码 {proc.returncode}\nstdout:\n{out_tail}\nstderr:\n{err_tail}"
        )
    summary = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    summary_tail = summary[-1] if summary else "(no stdout)"
    print(f"OK #69 test_planning_prompts.py updated; pytest exit=0 ({summary_tail})")


def _parse_baseline_sha256(path: Path) -> dict[str, str]:
    text = _read_text(path, str(path.relative_to(ROOT)))
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        raise AssertionError(f"#69 解析 {path.name} 失败：{exc}") from None
    value: Any = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "BASELINE_SHA256":
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError) as exc:
                        raise AssertionError(
                            f"#69 {path.name} 的 BASELINE_SHA256 不是字面量字典：{exc}"
                        ) from None
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id == "BASELINE_SHA256" and node.value:
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError) as exc:
                    raise AssertionError(
                        f"#69 {path.name} 的 BASELINE_SHA256 不是字面量字典：{exc}"
                    ) from None
    _ok(isinstance(value, dict), f"{path.name} 缺少字面量 BASELINE_SHA256 字典")
    _ok(
        all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
        f"{path.name} 的 BASELINE_SHA256 必须是 str -> str 映射",
    )
    return value


def _check_frozen_baselines(systems: dict[str, str]) -> None:
    current = {task_id: _sha256(_normalize(systems[task_id])) for task_id in ALL_PROMPT_IDS}
    for path in BASELINE_FILES:
        text = _read_text(path, str(path.relative_to(ROOT)))
        _ok(
            "#69" in text,
            f"{path.name} 的冻结哈希基线缺少 #69 更新注释说明",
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
        for task_id, old_sha in PRE_MIGRATION_CHANGED.items():
            _ok(
                current[task_id] != old_sha and baseline[task_id] != old_sha,
                f"{task_id} 的哈希仍等于 #69 迁移前的 {old_sha}，提示词未更新",
            )
        print(
            f"OK #69 {path.name} BASELINE_SHA256 与当前 6 个提示词一致"
            f"（P-PROPOSAL/P-REQUIREMENT 保持迁移前基线）"
        )


def _check_marker_blocks(systems: dict[str, str]) -> None:
    try:
        from se.roles import load_roles
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#69 未实现：se.roles.load_roles 不可用：{exc}") from None
    try:
        loaded = load_roles()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#69 load_roles() 失败：{type(exc).__name__}: {exc}") from None
    _ok(isinstance(loaded, dict), "load_roles() 必须返回 dict")

    for task_id in TASK_IDS:
        role = TASK_ROLES[task_id]
        prompt_path = ROLES / role / "prompt.md"
        text = _read_text(prompt_path, f"roles/{role}/prompt.md")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        begin = f"<!-- se-planning-prompt: {task_id} -->\n"
        end = "<!-- /se-planning-prompt -->"
        start = text.find(begin)
        _ok(
            start >= 0,
            f"roles/{role}/prompt.md 缺少 {task_id} 起始标记 {begin.strip()!r}",
        )
        start += len(begin)
        stop = text.find(end, start)
        _ok(
            stop >= 0,
            f"roles/{role}/prompt.md 的 {task_id} 块缺少结束标记 {end!r}",
        )
        block = text[start:stop]
        _ok(bool(block.strip()), f"roles/{role}/prompt.md 的 {task_id} 标记块为空")
        _ok(
            _normalize(block) == _normalize(systems[task_id]),
            f"{task_id} 的 planning_request system 与 roles/{role}/prompt.md 标记块不一致",
        )
        _ok(role in loaded, f"load_roles() 缺少角色 {role!r}")
        loaded_prompt = getattr(loaded[role], "prompt", None)
        _ok(
            isinstance(loaded_prompt, str) and _normalize(loaded_prompt) == _normalize(text),
            f"load_roles()[{role!r}].prompt 与 roles/{role}/prompt.md 不一致",
        )
    print("OK #69 四个 planning prompt 标记块存在且可被 planning_request 提取")


def main() -> int:
    systems = _load_planning_prompts()
    _check_no_hardcoded_samples(systems)
    _check_output_contract(systems)
    _check_generalization_requirements(systems)
    _check_unit_test_file()
    _check_frozen_baselines(systems)
    _check_marker_blocks(systems)
    print("OK #69 generic planning prompts (P-SPEC/P-DESIGN/P-TEST/P-TASK) verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
