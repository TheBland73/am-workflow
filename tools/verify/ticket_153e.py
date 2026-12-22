#!/usr/bin/env python3
"""#153e 验收：harness 指南、四条接入验收清单与配套文档（只读检查，不联网）。

独立 Verify Author 编写（D-098），实现方只读。读取仓库 docs/ 并运行
``tools/doc_check.py``；不调用任何真实 harness、不修改文档。

覆盖（对应 BACKLOG 153e acceptance）：

1. 新增 ``docs/harness-adapters.md`` 且登记进 docs/README.md：四条接入验收、
   claude/pi/dsh 三适配器对照（argv/能力映射/模型/日志/版本基线/PATHEXT）、
   HarnessSpec 新增步骤、not_installed / version_incompatible / launch_failed
   错误分类与 manifest/run_started 版本字段、live 验收与无真实 harness 的 CI；
2. 同步文档：spec-runtime §4.1（注册表/版本基线/版本写入位置）、spec-execution
   （注册表/能力映射/错误分类）、spec-infra §1.3（dsh_bin / dsh_args 与默认值）、
   spec-ui §1.2（run_started 可选 harness 字段）、CONTEXT（注册表/指南指针）；
3. glossary.md 新增 G-102.. 顺序术语（注册表 / 前检 / 最低兼容版本 / 适配器错误），
   DECISIONS.md 新增 D-111.. 顺序决策（注册表 / 能力映射 / 前检与版本 / 真实基线）；
4. ``python tools/doc_check.py`` 退出 0、无 ERROR。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

REPO = H.REPO
DOCS = REPO / "docs"
GUIDE = DOCS / "harness-adapters.md"


def _lower(text: str) -> str:
    return text.lower()


def _has(text: str, *words: str) -> bool:
    lowered = _lower(text)
    return any(word.lower() in lowered for word in words)


def _missing_groups(text: str, groups: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    return [group for group in groups if not _has(text, *group)]


def _section(text: str, heading_prefix: str) -> str:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith(heading_prefix):
            start = index
            break
    if start is None:
        raise AssertionError(f"找不到章节 {heading_prefix!r}")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if re.match(r"^#{2,3} ", lines[index]):
            end = index
            break
    return "\n".join(lines[start:end])


def _assert_groups(text: str, groups: list[tuple[str, ...]], label: str) -> None:
    missing = _missing_groups(text, groups)
    if missing:
        readable = "；".join(" / ".join(group) for group in missing)
        raise AssertionError(f"{label} 缺关键内容：{readable}")


# --------------------------------------------------------------------------- #
# 1. docs/harness-adapters.md
# --------------------------------------------------------------------------- #


def _check_guide() -> None:
    H._assert(GUIDE.is_file(), f"缺新指南：{GUIDE}")
    guide = GUIDE.read_text(encoding="utf-8")
    H._assert(len(guide.strip()) >= 1200, f"指南过短（{len(guide.strip())} 字符），像占位")

    # ① four access-acceptance checklist items, each with a reproducible way.
    _assert_groups(
        guide,
        [
            ("非交互",),
            ("一条命令", "单条命令", "单命令", "一个命令"),
            ("cwd", "工作目录"),
            ("退出码", "exit code"),
            ("最终结果", "结果信封", "result.json", "envelope", "最终输出"),
            ("日志",),
            ("logs/", "日志路径", "日志目录", "指定路径"),
            ("验收",),
            ("四条", "清单"),
            ("可复现", "复现", "验证方式", "验证命令"),
        ],
        "docs/harness-adapters.md 四条接入验收清单",
    )

    # ② the three adapters, as table rows (or at least sections) with their flags.
    lines = guide.splitlines()
    for name in ("claude", "pi", "dsh"):
        H._assert(
            any(line.strip().startswith("|") and name in line for line in lines),
            f"指南缺 {name} 的适配器对照表行",
        )
    _assert_groups(
        guide,
        [
            ("--output-format",),
            ("--allowedTools",),
            ("--mode",),
            ("--no-mcp",),
            ("--tools",),
            ("--profile",),
            ("--approval-policy",),
            ("--permission-mode",),
            ("workspace-write",),
            ("read-only",),
            ("--session-dir",),
            ("--add-dir",),
            ("PATHEXT",),
            (".cmd",),
            ("Windows",),
            ("2.0.0",),
            ("1.8.0",),
            ("0.3.0",),
        ],
        "docs/harness-adapters.md 三适配器对照（argv/能力/版本/Windows）",
    )

    # ③ adding a harness: HarnessSpec fields + mapping/parsing/version/env/run args/tests/docs.
    _assert_groups(
        guide,
        [
            ("HarnessSpec",),
            ("新增 harness", "如何新增", "新增一个 harness", "添加 harness", "新增 harness 的步骤"),
            ("能力映射", "capability", "capabilities"),
            ("输出解析", "parse_stdout", "stdout 解析"),
            ("最低兼容版本", "最低版本", "min_version", "版本基线", "最低支持版本"),
            ("环境",),
            ("动态参数", "run_args", "--session-dir", "--add-dir"),
            ("测试",),
            ("文档",),
        ],
        "docs/harness-adapters.md 新增 harness 步骤",
    )

    # ④ error taxonomy + manifest/run_started version fields.
    _assert_groups(
        guide,
        [
            ("not_installed",),
            ("version_incompatible",),
            ("launch_failed",),
            ("HarnessError",),
            ("manifest",),
            ("versions",),
            ("run_started",),
            ("dsh_bin",),
            ("dsh_args",),
        ],
        "docs/harness-adapters.md 错误分类与版本字段",
    )

    # ⑤ live acceptance + how a CI without real harnesses regresses.
    _assert_groups(
        guide,
        [
            ("live",),
            ("假 harness", "fake harness", "脚本化假", "假 claude"),
            ("CI",),
            ("SE_LIVE_HARNESS", "--live"),
        ],
        "docs/harness-adapters.md live 验收 / CI 回归",
    )

    # ⑥ B1 模型命名空间 / role.harness；B2 stdout 收紧；DSH_PERMISSION_MODE.
    _assert_groups(
        guide,
        [
            ("模型命名空间", "role.harness"),
            ("role.harness", "role.yaml.harness", "角色声明的 harness"),
            ("role.model.cli", "model.cli"),
            ("不注入", "不会注入", "不传", "不追加"),
            ("DSH_PERMISSION_MODE",),
            ("Node v22", "运行时 banner", "banner"),
            ("四键", "四个信封键"),
            ("最后一条 assistant", "最后一条 assistant 消息"),
            ("final",),
            ("部分信封", "partial"),
        ],
        "docs/harness-adapters.md 模型命名空间 / stdout 四键 / DSH_PERMISSION_MODE",
    )

    # §7 must be its own numbered section: live steps + CI regression.
    section7 = _section(guide, "## 7")
    _assert_groups(
        section7,
        [
            ("live",),
            ("CI",),
            ("假 harness", "fake harness", "脚本化假", "假 claude"),
            ("SE_LIVE_HARNESS", "--live"),
            ("DEEPSEEK_API_KEY",),
            ("ticket_153f.py",),
        ],
        "docs/harness-adapters.md §7 live 验收步骤与 CI 回归",
    )
    print(
        "  guide: 4 acceptance items, 3-adapter table + flags, HarnessSpec steps, "
        "error kinds, manifest/run_started, §7 live+CI, model namespace/role.harness, "
        "four-key stdout, DSH_PERMISSION_MODE"
    )


# --------------------------------------------------------------------------- #
# 2. synced specs / README / CONTEXT
# --------------------------------------------------------------------------- #


def _check_synced_docs() -> None:
    readme = (DOCS / "README.md").read_text(encoding="utf-8")
    H._assert("harness-adapters.md" in readme, "docs/README.md 未登记 harness-adapters.md 链接")

    infra = (DOCS / "spec-infra.md").read_text(encoding="utf-8")
    infra_13 = _section(infra, "### 1.3")
    for key in ("dsh_bin", "dsh_args"):
        H._assert(key in infra_13, f"spec-infra §1.3 缺配置键 {key}")
    dsh_bin_line = next((line for line in infra_13.splitlines() if "dsh_bin" in line), "")
    dsh_args_line = next((line for line in infra_13.splitlines() if "dsh_args" in line), "")
    H._assert("dsh" in dsh_bin_line, f"spec-infra §1.3 dsh_bin 行未写默认值 dsh：{dsh_bin_line!r}")
    H._assert(
        "[]" in dsh_args_line or "空" in dsh_args_line or "empty" in dsh_args_line.lower(),
        f"spec-infra §1.3 dsh_args 行未写默认空数组：{dsh_args_line!r}",
    )

    runtime = (DOCS / "spec-runtime.md").read_text(encoding="utf-8")
    runtime_41 = _section(runtime, "### 4.1")
    _assert_groups(
        runtime_41,
        [
            ("harness",),
            ("注册表", "HarnessSpec", "registry", "适配器"),
            ("版本",),
            ("manifest", "run_started", "versions", "events"),
            ("2.0.0", "1.8.0", "0.3.0"),
            ("D-115", "role.harness", "模型命名空间"),
            ("D-116", "四键", "最后一条"),
        ],
        "spec-runtime §4.1（注册表/版本基线/版本写入位置）",
    )

    execution = (DOCS / "spec-execution.md").read_text(encoding="utf-8")
    _assert_groups(
        execution,
        [
            ("harness",),
            ("注册表", "HarnessSpec", "registry", "适配器"),
            ("能力映射", "capabilities_to_harness_args"),
            ("HarnessError", "not_installed", "version_incompatible", "错误分类"),
            ("--tools", "--permission-mode", "--allowedTools"),
        ],
        "spec-execution（harness 注册表/能力映射/错误分类）",
    )

    ui = (DOCS / "spec-ui.md").read_text(encoding="utf-8")
    ui_12 = _section(ui, "### 1.2")
    H._assert("run_started" in ui_12, "spec-ui §1.2 缺 run_started 事件")
    H._assert("harness" in ui_12, "spec-ui §1.2 缺 run_started 可选 harness 字段")
    H._assert(
        "可选" in ui_12 or "optional" in ui_12.lower() or "?" in ui_12,
        "spec-ui §1.2 未说明 harness 字段可选",
    )

    context = (DOCS / "CONTEXT.md").read_text(encoding="utf-8")
    H._assert(
        "harness-adapters" in context, "docs/CONTEXT.md 缺 harness 指南指针（harness-adapters）"
    )
    H._assert(
        "注册表" in context or "HarnessSpec" in context or "harness" in context.lower(),
        "docs/CONTEXT.md 运行时端口行未补注册表说明",
    )
    print(
        "  synced: README link; spec-infra dsh_bin/dsh_args; runtime §4.1; execution; ui §1.2; CONTEXT"
    )


# --------------------------------------------------------------------------- #
# 3. glossary + decisions numbering and content
# --------------------------------------------------------------------------- #


def _rows_with_id(text: str, prefix: str) -> list[tuple[int, str]]:
    rows: list[tuple[int, str]] = []
    pattern = re.compile(rf"^\|\s*{prefix}-(\d+)\s*\|.*$", re.M)
    for match in pattern.finditer(text):
        rows.append((int(match.group(1)), match.group(0)))
    return rows


def _check_glossary_and_decisions() -> None:
    glossary = (DOCS / "glossary.md").read_text(encoding="utf-8")
    rows = _rows_with_id(glossary, "G")
    ids = sorted(number for number, _ in rows)
    H._assert(ids, "glossary.md 没解析到任何 G-nn 词条")
    new_ids = [number for number in ids if number > 101]
    H._assert(new_ids, "glossary.md 未新增 G-102 之后的词条")
    H._assert(
        new_ids == list(range(102, 102 + len(new_ids))),
        f"glossary 新术语编号不连续或未从 G-102 续号：{new_ids!r}",
    )
    H._assert(len(new_ids) >= 4, f"glossary 新术语少于 4 条：{new_ids!r}")
    new_rows = "\n".join(row for number, row in rows if number > 101)
    _assert_groups(
        new_rows,
        [
            ("注册表",),
            ("前检",),
            ("最低兼容版本", "最低版本", "最低支持版本"),
            ("HarnessError", "not_installed", "适配器错误", "错误"),
        ],
        "glossary 新增术语",
    )

    decisions = (DOCS / "DECISIONS.md").read_text(encoding="utf-8")
    boundaries = list(re.finditer(r"^## (D-\d+)\b.*$", decisions, re.M))
    H._assert(boundaries, "DECISIONS.md 没解析到任何 D-nnn 决策标题")
    parsed: list[tuple[int, str]] = []
    for index, match in enumerate(boundaries):
        number = int(match.group(1).split("-")[1])
        end = boundaries[index + 1].start() if index + 1 < len(boundaries) else len(decisions)
        parsed.append((number, decisions[match.start() : end]))
    new_decisions = [(number, body) for number, body in parsed if number >= 111]
    H._assert(new_decisions, "DECISIONS.md 未新增 D-111 之后的决策")
    new_numbers = [number for number, _ in new_decisions]
    H._assert(
        new_numbers == list(range(111, 111 + len(new_numbers))),
        f"DECISIONS 新决策编号不连续或未从 D-111 续号：{new_numbers!r}",
    )
    H._assert(len(new_numbers) >= 4, f"DECISIONS 新决策少于 4 条：{new_numbers!r}")
    new_text = "\n".join(body for _, body in new_decisions)
    _assert_groups(
        new_text,
        [
            ("注册表",),
            ("能力映射",),
            ("前检",),
            ("版本",),
            ("DSH", "dsh"),
            ("pi",),
        ],
        "DECISIONS 新增决策（D-111..）",
    )
    print(f"  glossary new={new_ids}; decisions new={new_numbers}")


# --------------------------------------------------------------------------- #
# 4. doc_check
# --------------------------------------------------------------------------- #


def _check_doc_check() -> None:
    completed = subprocess.run(
        [sys.executable, str(REPO / "tools" / "doc_check.py")],
        cwd=str(REPO),
        env=H.cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    stdout = completed.stdout
    H._assert(
        completed.returncode == 0,
        f"doc_check 退出 {completed.returncode}：\n{stdout[-2000:]}\n{completed.stderr[-500:]}",
    )
    H._assert("ERROR · 必须修" not in stdout, f"doc_check 报告 ERROR：\n{stdout[-2000:]}")
    H._assert(
        re.search(r"结论：0 个 ERROR", stdout) is not None,
        f"doc_check 结论非 0 ERROR：\n{stdout[-800:]}",
    )
    summary = [
        line.strip()
        for line in stdout.splitlines()
        if "结论" in line or "D 决策号" in line or "G 术语号" in line
    ]
    print(f"  doc_check: exit=0; {' | '.join(summary[-3:])}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print("#153e verify: harness-adapters guide + synced docs (read-only, doc_check)")
    _check_guide()
    _check_synced_docs()
    _check_glossary_and_decisions()
    _check_doc_check()
    print(
        "OK 153e harness-adapters guide (4 acceptance items, 3-adapter table, HarnessSpec steps, "
        "error kinds, live/CI); README/specs/CONTEXT synced; glossary G-102.. + decisions D-111..; "
        "doc_check exit 0 / 0 ERROR"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
