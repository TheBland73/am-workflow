#!/usr/bin/env python3
"""#157f 独立验收（D-098）：用量观测文档、ADR、术语与 spec 同步。

A. ``docs/usage-observability.md`` 存在（README 索引）且覆盖 8 大主题：
   契约字段/单位/封闭枚举/版本/示例；数据来源与解析；聚合与查询；脱敏策略；
   保留策略；性能与降级；OTLP 映射；已知限制；G-71 说明。
B. 最终集成编号：主线 D-111..D-126 / G-102..G-119 保留，usage 提案重映射为
   D-127..D-132 / G-120..G-127（定义号唯一且全局连续，无重复覆盖）。六个 ADR
   分别覆盖旁路、提取、契约、脱敏/保留、降级、最终只读 UI 模块；八条术语分别
   对应用量账本/记录/摘要/上报/降级/工具统计/保留/成本。
C. ``tools/doc_check.py`` 0 ERROR；D/G 定义号本身连续无缺号（不拿正文引用代定义）。
D. spec 同步：F-observability（F5 修订、读取清单、脱敏保留、§10 不做清单）、
   spec-runtime（§4.14 用量上报、Out of Scope 旧句修订）、spec-ui（§2.1 读取路径 +
   §8 最终 run 模块/API）、spec-infra（§1.3 [usage] 配置表 + §2.1 se.usage 符号 +
   目录）、README、CONTEXT；当前规范引用新号，旧号只允许历史记录/映射说明。
E. BACKLOG 157a–157h 齐全；PROGRESS/DEVLOG 有 157 证据；文档字段/枚举/默认值/
   命令与 ``se.usage`` 实现一致（行为对照：load_config 默认值 + schema 字段）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

DOCS = H.REPO / "docs"


def _doc(name: str) -> str:
    path = DOCS / name
    H.check(path.is_file(), f"docs/{name} 不存在")
    return path.read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    H.check(start in text, f"缺少章节标记 {start!r}")
    tail = text.split(start, 1)[1]
    return tail.split(end, 1)[0] if end in tail else tail


def _require(text: str, needles: list[str], label: str) -> None:
    missing = [needle for needle in needles if needle not in text]
    H.check(not missing, f"{label} 缺关键词：{missing}")


def _require_any(text: str, options: list[str], label: str) -> None:
    H.check(any(option in text for option in options), f"{label} 缺任一关键词：{options}")


# --------------------------------------------------------------------------- #
# A. usage-observability.md
# --------------------------------------------------------------------------- #


def scenario_usage_doc_topics() -> None:
    text = _doc("usage-observability.md")
    lines = text.splitlines()
    H.check(
        len(lines) >= 150, f"usage-observability.md 仅 {len(lines)} 行（验收预期约 150–220 行）"
    )
    headings = [line for line in lines if line.startswith("## ") or line.startswith("### ")]
    H.check(
        len([line for line in lines if line.startswith("## ")]) >= 6,
        f"usage-observability.md 章节过少：{len(headings)}",
    )
    H.check(text.count("```") >= 4, "usage-observability.md 缺 JSON/代码示例块")
    # 版本化 + record/summary 示例。
    _require(text, ["usage-record/1", "usage-summary/1", '"schema_version"'], "契约/版本/示例")
    _require(text, ['usage-record/1"', 'usage-summary/1"'], "JSON 示例中的版本字面量")
    _require(text, ["token", "USD", "ISO-8601", "UTC", "ms"], "单位/口径")

    # 1) 契约字段 + 封闭枚举（与 se.usage 实现对照）。
    usage = H.require_usage()
    record_schema = usage.USAGE_RECORD_SCHEMA
    missing_fields = [name for name in record_schema["properties"] if name not in text]
    H.check(not missing_fields, f"文档缺 usage-record 字段：{missing_fields}")
    for enum_name in ("executor", "status", "reporter"):
        values = record_schema["properties"][enum_name]["enum"]
        missing = [value for value in values if str(value) not in text]
        H.check(not missing, f"文档缺 {enum_name} 枚举值：{missing}")
    missing_codes = [code for code in H.ERROR_CODES if code not in text]
    H.check(not missing_codes, f"文档缺 error_code 枚举值：{missing_codes}")
    _require(text, ["reported", "unavailable"], "status 语义")
    _require(text, ["additionalProperties", "未知键"], "未知键拒绝说明")
    _require(text, ["cost_complete", "cost_usd", "reported", "none"], "成本口径")
    _require(text, ["requests", "tool_calls", "by_name", "duration_ms", "error_code"], "聚合字段")
    _require(
        text,
        ["degraded", "by_executor", "by_harness", "by_model", "by_ticket", "retention"],
        "summary 聚合结构",
    )
    _require(text, ["cost_complete", "unavailable"], "cost_complete 新口径说明")

    # 2) 数据来源与解析。
    _require(
        text,
        [
            "claude",
            "pi",
            "DSH",
            "output-format json",
            "mode json",
            "message_end",
            "tool_execution_start",
            "tool_execution_end",
            "step_end",
            "tool_call",
            "tool_result",
            "total_cost_usd",
            "num_turns",
            "cacheRead",
            "cacheWrite",
            "inputTokens",
            "prompt_tokens",
            "cached_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
            "anthropic",
            "openai",
            "argv",
            "不重复计数",
        ],
        "数据来源与解析",
    )

    # 3) 聚合与查询命令。
    _require(
        text,
        [
            "se usage show",
            "se usage export",
            "se usage prune",
            "--json",
            "--records",
            "--apply",
            "dry-run",
        ],
        "查询/导出/保留清理命令",
    )

    # 4) 脱敏策略。
    _require(
        text,
        [
            "脱敏",
            "allow-list",
            "白名单",
            "prompt",
            "stdout",
            "stderr",
            "截断",
            "other",
            "additionalProperties",
        ],
        "脱敏策略",
    )
    _require(text, ["tool", "model"], "tool/model 脱敏")
    _require(text, ["32", "80"], "by_name 上限与 model 长度上限")

    # 5) 保留策略 + #158 边界。
    _require(
        text,
        ["retention_days", "expires_at", "封存", "dry-run", "apply", "#158", "幂等"],
        "保留策略",
    )
    _require_any(text, ["[usage]", "usage.enabled"], "usage 配置节")
    _require_any(text, ["只删", "只删除", "只清理"], "prune 只删 usage 侧车")

    # 6) 性能与降级。
    _require(text, ["性能", "降级", "每次执行", "吞掉", "开销"], "性能/降级")
    _require_any(
        text,
        ["无逐 token", "不是逐 token", "无逐 token / 逐事件明细", "逐事件明细"],
        "无逐 token 明细说明",
    )
    _require_any(text, ["异常", "失败"], "失败不阻断")

    # 7) OTLP / 外部字段映射。
    _require(
        text,
        ["OTLP", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "span", "metric"],
        "OTLP 映射",
    )
    H.check(text.count("gen_ai.") >= 4, f"OTLP 映射表 gen_ai.* 条目过少：{text.count('gen_ai.')}")
    H.check(
        text.count("se.usage.") >= 4, f"OTLP 映射表 se.usage.* 条目过少：{text.count('se.usage.')}"
    )

    # 8) 已知限制 + G-71。
    _require(text, ["不估算", "不采样", "实时", "#158", "G-71"], "已知限制 / G-71 说明")
    _require_any(text, ["已知限制", "已知限制与后续"], "已知限制章节")
    _require(
        text,
        ["F-observability.md", "spec-runtime.md", "spec-ui.md", "spec-infra.md"],
        "相关文档链接",
    )
    H.check(
        "G-71" in text and "schemas/" in text,
        "文档未说明 G-71（schemas 生成器未落地、包内常量单源）",
    )


# --------------------------------------------------------------------------- #
# B. DECISIONS ADR + glossary
# --------------------------------------------------------------------------- #


def _d_blocks(text: str) -> dict[int, str]:
    blocks: dict[int, str] = {}
    # 文件开头的 ``` 模板区也写了占位标题 "## D-001 <一句话决策>"，它不是定义。
    definition_text = re.sub(r"```.*?```", "", text, flags=re.S)
    matches = list(re.finditer(r"(?m)^## D-(\d{3})\b", definition_text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(definition_text)
        blocks[int(match.group(1))] = definition_text[match.start() : end]
    return blocks


def scenario_decisions_adr() -> None:
    text = _doc("DECISIONS.md")
    definition_text = re.sub(r"```.*?```", "", text, flags=re.S)
    heading_numbers = [int(value) for value in re.findall(r"(?m)^## D-(\d{3})\b", definition_text)]
    H.check(heading_numbers, "DECISIONS.md 未解析到 D 定义标题")
    duplicates = sorted({number for number in heading_numbers if heading_numbers.count(number) > 1})
    H.check(not duplicates, f"D 决策定义号重复：{duplicates}")
    numbers = sorted(set(heading_numbers))
    top = numbers[-1]
    missing = [number for number in range(1, top + 1) if number not in numbers]
    H.check(not missing, f"D 定义编号不连续，缺号：{missing}")
    H.check(top == 132, f"最终 D 定义应连续到 132（主线到 126，usage 重映射 127..132），实际 {top}")
    blocks = _d_blocks(text)
    new_numbers = list(range(127, 133))
    H.check(
        all(number in blocks for number in new_numbers),
        f"缺少重映射后的 usage ADR 块：{new_numbers}",
    )
    adr_text = "\n".join(blocks[number] for number in new_numbers)
    H.check(len(adr_text) >= 1000, f"新增 ADR 内容过短：{len(adr_text)} 字符")
    H.check("用法" in adr_text or "usage" in adr_text.lower(), "新增 ADR 未谈 usage 用量观测")
    # 旧提案号已被主线占用，不能再作为 usage ADR 的落地标题。
    H.check("## D-111 " not in text or "PASS" not in blocks[111], "D-111 不应是 usage 的通过哨兵")
    expected_topics: dict[int, tuple[str, ...]] = {
        127: ("旁路账本", "usage.jsonl", "usage.json", "判定真源"),
        128: ("claude", "pi", "DSH", "direct", 'outcome["usage"]'),
        129: ("usage-record/1", "usage-summary/1", "只计", "reported"),
        130: ("脱敏", "allow-list", "retention_days", "se usage prune"),
        131: ("[usage] enabled", "unavailable", "异常", "早退"),
        132: ("usage.cost", "HttpRunDataPort", "workbenchRunModules", "只读"),
    }
    for number, needles in expected_topics.items():
        block = blocks[number]
        for needle in needles:
            H.check(
                needle in block,
                f"D-{number} usage ADR 缺主题证据 {needle!r}（可能仍指向旧号/旧 UI）",
            )

    # a) 旁路账本独立于 state/events/manifest 判定真源。
    _require_any(adr_text, ["state", "events", "manifest"], "ADR(a) state/events/manifest")
    _require_any(adr_text, ["旁路", "账本", "ledger", "真源"], "ADR(a) 旁路账本/真源")
    H.check(
        "state.json" in adr_text and "events.jsonl" in adr_text,
        "ADR(a) 未点名 state.json / events.jsonl",
    )
    # b) 采集来源与自动识别 + 降级。
    _require_any(adr_text, ["自动识别", "识别", "解析", "提取"], "ADR(b) 自动识别/解析")
    _require_any(adr_text, ["降级", "degrad", "unavailable", "无报告"], "ADR(b) 降级")
    _require_any(adr_text, ["claude", "pi", "DSH"], "ADR(b) 来源")
    # c) 契约/版本/成本口径。
    _require(adr_text, ["usage-record/1", "usage-summary/1"], "ADR(c) 契约版本")
    _require_any(adr_text, ["成本", "cost", "USD"], "ADR(c) 成本口径")
    _require_any(adr_text, ["reported", "报告值", "不估算"], "ADR(c) 只记报告值")
    # d) 脱敏与保留。
    _require(adr_text, ["脱敏"], "ADR(d) 脱敏")
    _require_any(adr_text, ["allow-list", "allowlist", "白名单"], "ADR(d) allow-list")
    _require_any(adr_text, ["保留", "retention", "prune"], "ADR(d) 保留")
    # e) 与 #158 边界与 UI 只读。
    _require(adr_text, ["#158"], "ADR(e) #158 边界")
    _require_any(adr_text, ["UI", "只读", "面板"], "ADR(e) UI 只读")
    H.check("只读" in adr_text or "read-only" in adr_text.lower(), "ADR(e) 未说明 UI 只读")
    # Decision record section formatting and accepted status.
    H.check("状态：accepted" in adr_text or "accepted" in adr_text, "新增 ADR 缺 accepted 状态")


def scenario_glossary() -> None:
    text = _doc("glossary.md")
    rows: list[tuple[int, str]] = []
    for line in text.splitlines():
        match = re.match(r"^\|\s*G-(\d+)\s*\|", line)
        if match:
            rows.append((int(match.group(1)), line))
    numbers = [number for number, _line in rows]
    H.check(numbers, "glossary.md 未解析到 G 术语表行")
    duplicates = sorted({number for number in numbers if numbers.count(number) > 1})
    H.check(not duplicates, f"G 术语定义号重复：{duplicates}")
    top = max(numbers)
    missing = [number for number in range(1, top + 1) if number not in numbers]
    H.check(not missing, f"G 术语编号不连续，缺号：{missing}")
    H.check(top == 127, f"最终 G 术语应连续到 127（主线到 119，usage 重映射 120..127），实际 {top}")
    new_rows = [line for number, line in rows if 120 <= number <= 127]
    H.check(
        [number for number, _line in rows if 120 <= number <= 127] == list(range(120, 128)),
        "缺少重映射后的 G-120..G-127 术语行",
    )
    H.check(
        len(new_rows) == 8,
        f"usage 术语应为 8 条（账本/记录/摘要/上报/降级/工具调用统计/保留/成本观测），实际 {len(new_rows)}",
    )
    joined = "\n".join(new_rows)
    for keyword in ("用量", "账本", "记录", "摘要", "上报", "降级", "工具", "保留", "成本"):
        H.check(keyword in joined, f"新增术语缺关键词：{keyword!r}")
    H.check(
        re.search(r"D-127", joined) is not None and re.search(r"D-13[0-2]", joined) is not None,
        "新增术语行未引用新 usage 决策号 D-127..D-132",
    )
    H.check(
        "D-111" not in joined and "D-112" not in joined, "usage 术语行仍误引主线旧号 D-111/D-112"
    )
    H.check(
        re.search(r"G-10[2-9]", joined) is None,
        "usage 术语行不应把主线 G-102..G-109 当作 usage 引用",
    )
    # Each new row looks like a real table row with at least name + definition.
    for line in new_rows:
        H.check(line.count("|") >= 6, f"新增术语行表格列数不足：{line[:120]}")


# --------------------------------------------------------------------------- #
# C. doc_check
# --------------------------------------------------------------------------- #


def scenario_doc_check() -> None:
    code, out, err = H.run_subprocess(
        [sys.executable, str(H.REPO / "tools" / "doc_check.py")], timeout=120
    )
    text = out + err
    H.check(code == 0, f"tools/doc_check.py 非 0 退出（rc={code}）：\n{text[-1200:]}")
    H.check("0 个 ERROR" in text, f"doc_check 未报告 0 个 ERROR：\n{text[-800:]}")
    H.check("Traceback" not in text, "doc_check 出现 traceback")
    tail = [line.strip() for line in text.splitlines() if line.strip()][-1:]
    print(f"  [157f] doc_check: {' | '.join(tail)}")


# --------------------------------------------------------------------------- #
# D. spec sync
# --------------------------------------------------------------------------- #


def scenario_spec_sync() -> None:
    # F-observability.md
    f_doc = _doc("F-observability.md")
    _require(
        f_doc, ["usage.jsonl", "usage.json", "usage-observability.md", "D-127"], "F-observability"
    )
    _require(f_doc, ["脱敏", "保留", "usage"], "F-observability 脱敏/保留")
    _require(
        f_doc,
        ["usage.cost", "HttpRunDataPort", "/api/runs/<run-id>/data/usage.json"],
        "F-observability 最终 usage UI 接线",
    )
    H.check(
        "不做 tool / token 级观测契约" not in f_doc,
        "F-observability 仍保留旧的『不做 tool / token 级观测契约』句（§10 未修订）",
    )
    f5_rows = [line for line in f_doc.splitlines() if line.startswith("| F5 |")]
    H.check(f5_rows, "F-observability 缺 F5 行")
    H.check(
        any("usage" in line or "用量" in line for line in f5_rows),
        f"F5 未增补 usage 观测粒度：{f5_rows}",
    )
    f10 = _section(f_doc, "## 10. 不做", "## 11.")
    H.check(
        "usage" in f10 or "旁路" in f10, "F-observability §10 不做清单未更新（未提 usage 旁路）"
    )
    _require(f10, ["D-129", "D-132"], "F-observability §10 的新 D 号")

    # spec-runtime.md
    r_doc = _doc("spec-runtime.md")
    _require(
        r_doc,
        [
            "usage.jsonl",
            "usage.json",
            'outcome["usage"]',
            "message_end",
            "step_end",
            "total_cost_usd",
            "D-127",
        ],
        "spec-runtime",
    )
    H.check("### 4.14" in r_doc, "spec-runtime 缺 §4.14 用量上报小节")
    H.check(
        "不提供 tool / token 级观测" not in r_doc,
        "spec-runtime Out of Scope 仍保留旧句『不提供 tool / token 级观测』",
    )
    oos = _section(r_doc, "## 6. Out of Scope", "## 7.")
    H.check("usage" in oos.lower(), "spec-runtime Out of Scope 未提及 usage 修订")
    _require(oos, ["D-127", "D-128"], "spec-runtime Out of Scope 的新 D 号")
    r_doc14 = (
        _section(r_doc, "### 4.14", "### 4.15")
        if "### 4.15" in r_doc
        else r_doc.split("### 4.14", 1)[1].split("## 5.", 1)[0]
    )
    _require(
        r_doc14,
        ["usage-record/1", "usage-summary/1", "unavailable", "cost", "token"],
        "spec-runtime §4.14",
    )
    _require(
        r_doc,
        ["D-127", "D-128", "D-129", "D-130", "D-131", "D-132"],
        "spec-runtime 决策索引 D-127..D-132",
    )

    # spec-ui.md
    u_doc = _doc("spec-ui.md")
    s21 = _section(u_doc, "### 2.1", "### 2.2")
    _require(s21, ["usage.json", "usage.jsonl"], "spec-ui §2.1 允许读取路径")
    _require(
        u_doc,
        [
            "/api/runs/<runId>/data/usage.json",
            "/data/usage.json",
            "/data/usage.jsonl",
            "HttpRunDataPort",
            "workbenchRunModules",
            "runModules",
            "UsageBoundary",
            "用量与成本面板",
            "未上报",
            "不完整",
            "无 usage 记录",
        ],
        "spec-ui 用量面板与最终模块化接线",
    )
    H.check("## 8." in u_doc, "spec-ui 缺 §8 用量与成本面板小节")
    s8 = (
        u_doc.split("## 8.", 1)[1].split("## 9.", 1)[0]
        if "## 9." in u_doc
        else u_doc.split("## 8.", 1)[1]
    )
    _require(
        s8,
        [
            "/api/runs/<runId>/data/usage.json",
            "HttpRunDataPort",
            "/data/usage.json",
            "runModules",
            "workbenchRunModules",
            "usage.cost",
            "cost",
            "tokens",
            "retention",
            "by_executor",
            "by_ticket",
            "只读",
        ],
        "spec-ui §8",
    )
    H.check(
        "28 个事件" in u_doc or "28 事件" in u_doc or "28 条" in u_doc,
        "spec-ui 事件表应为既有 28 条",
    )
    H.check("usage" in u_doc and "不新增" in u_doc, "spec-ui 未说明 usage 不新增事件")
    _require(u_doc, ["D-132"], "spec-ui 的最终 D-132 决策索引")

    # spec-infra.md
    i_doc = _doc("spec-infra.md")
    s13 = _section(i_doc, "### 1.3", "### 1.4")
    _require(
        s13, ["usage.enabled", "usage.retention_days", "`true`", "`30`"], "spec-infra §1.3 配置表"
    )
    s21i = _section(i_doc, "### 2.1", "### 2.2")
    _require(
        s21i,
        [
            "src/se/usage",
            "USAGE_RECORD_SCHEMA",
            "summarize_usage",
            "load_usage",
            "record_usage",
            "prune_usage",
        ],
        "spec-infra §2.1 公开 API",
    )
    _require(
        i_doc,
        ["se usage show/export/prune", "usage.jsonl", "usage.json", "D-127", "D-130", "D-131"],
        "spec-infra CLI/目录",
    )
    H.check("usage/" in i_doc, "spec-infra 目录树缺 src/se/usage/")

    # README / CONTEXT
    readme = _doc("README.md")
    _require(
        readme,
        ["usage-observability.md", "D-127", "D-132", "G-120", "G-127", "usage.cost"],
        "docs/README.md 索引（新号 + 最终 UI）",
    )
    # usage-observability 是契约正文，必须与最终编号和当前接线一致；仅允许开头/结尾
    # 的明确映射说明提到原号。
    usage_doc = _doc("usage-observability.md")
    _require(
        usage_doc,
        [
            "D-127",
            "D-128",
            "D-129",
            "D-130",
            "D-131",
            "D-132",
            "G-120",
            "G-121",
            "G-122",
            "G-123",
            "G-124",
            "G-125",
            "G-126",
            "G-127",
        ],
        "usage-observability 最终映射编号",
    )
    _require(
        usage_doc,
        ["modules/usage", "HttpRunDataPort", "workbenchRunModules", "UsageBoundary"],
        "usage-observability 最终 UI 接线",
    )
    for line in usage_doc.splitlines():
        if re.search(r"D-11[1-6]\b|G-10[2-9]\b", line):
            H.check(
                any(marker in line for marker in ("原", "映射", "重编号", "历史", "集成", "旧号")),
                f"usage-observability 正文仍把旧号当现行引用（须改为 D-127..132 / G-120..127）：{line[:180]}",
            )
    context = _doc("CONTEXT.md")
    _require(
        context, ["src/se/usage", "usage.jsonl", "usage.json", "prune_usage"], "docs/CONTEXT.md"
    )
    H.check("usage" in context, "CONTEXT 未新增 usage 模块行")
    _require(
        context,
        ["src/ui/src/modules/usage", "usage.cost", "HttpRunDataPort", "workbenchRunModules"],
        "CONTEXT 最终 UI usage 模块",
    )


# --------------------------------------------------------------------------- #
# E. BACKLOG / PROGRESS / DEVLOG / behavior consistency
# --------------------------------------------------------------------------- #


def scenario_backlog_and_evidence() -> None:
    backlog = H.read_json(H.REPO / "BACKLOG.json")
    tickets = backlog["tickets"] if isinstance(backlog, dict) else backlog
    by_no = {str(ticket.get("no")): ticket for ticket in tickets}
    for letter in "abcdefgh":
        number = f"157{letter}"
        H.check(number in by_no, f"BACKLOG.json 缺工单 {number}")
        ticket = by_no[number]
        expected = f"uv run python tools/verify/ticket_{number}.py"
        H.check(
            ticket.get("verify") == expected,
            f"{number}.verify={ticket.get('verify')!r}，期望 {expected!r}",
        )
        H.check(
            isinstance(ticket.get("acceptance"), list) and ticket["acceptance"],
            f"{number} 缺 acceptance",
        )
        H.check(ticket.get("deps") is not None, f"{number} 缺 deps")
    # 157a..h landed in this branch's verify dir.
    for letter in "abcdefgh":
        H.check(
            (H.REPO / "tools" / "verify" / f"ticket_157{letter}.py").is_file(),
            f"缺 tools/verify/ticket_157{letter}.py",
        )

    # PROGRESS.md / DEVLOG.md live at the repo root (not under docs/).
    for name in ("PROGRESS.md", "DEVLOG.md"):
        path = H.REPO / name
        H.check(path.is_file(), f"{name} 不存在（应为仓库根）")
        text = path.read_text(encoding="utf-8")
        H.check("157" in text, f"{name} 未记录 #157 实现/验证证据")
    devlog = (H.REPO / "DEVLOG.md").read_text(encoding="utf-8")
    H.check(
        "157" in devlog and ("usage" in devlog.lower() or "用量" in devlog),
        "DEVLOG 缺 #157 用量观测证据",
    )
    progress = (H.REPO / "PROGRESS.md").read_text(encoding="utf-8")
    H.check(
        "157" in progress and ("usage" in progress.lower() or "用量" in progress),
        "PROGRESS 缺 #157 用量观测证据",
    )


def scenario_docs_match_implementation() -> None:
    """Documented defaults / enums / fields agree with the live public contract."""
    usage = H.require_usage()
    from se.config import load_config

    config = load_config(H.REPO / "does-not-exist-157f.toml")
    H.check(config.usage.enabled is True, "实现默认 usage.enabled 不是 True")
    H.check(config.usage.retention_days == 30, "实现默认 usage.retention_days 不是 30")
    text = _doc("usage-observability.md")
    H.check(
        "`usage.enabled = true`" in text or "usage.enabled` | `true`" in _doc("spec-infra.md"),
        "文档未写 usage.enabled 默认 true",
    )
    H.check("retention_days" in text and "30" in text, "文档未写 retention_days 默认 30")

    # Documented record fields/enums equal the live schema's sets.
    record_schema = usage.USAGE_RECORD_SCHEMA
    for field in record_schema["required"]:
        H.check(field in text, f"文档契约表缺 record 字段 {field}")
    for code in usage.USAGE_ERROR_CODES:
        H.check(code in text, f"文档错误码枚举缺 {code}")
    for reporter in usage.USAGE_REPORTERS:
        H.check(reporter in text, f"文档 reporter 枚举缺 {reporter}")
    for value in usage.USAGE_STATUSES:
        H.check(value in text, f"文档 status 枚举缺 {value}")
    for value in usage.USAGE_EXECUTORS:
        H.check(value in text, f"文档 executor 枚举缺 {value}")
    H.check(usage.USAGE_RECORD_SCHEMA_VERSION in text, "文档缺 record 版本字面量")
    H.check(usage.USAGE_SUMMARY_SCHEMA_VERSION in text, "文档缺 summary 版本字面量")

    # Summary bucket fields documented (matches summarizer output).
    summary = usage.summarize_usage(
        [
            {
                "schema_version": "usage-record/1",
                "run_id": "r",
                "seq": 1,
                "recorded_at": "2026-01-01T00:00:00Z",
                "ticket": "t",
                "task_id": "T",
                "attempt": 1,
                "node": "N",
                "kind": "doc",
                "role": "pm",
                "executor": "direct",
                "harness": None,
                "status": "reported",
                "reporter": "anthropic",
                "model": "m",
                "tokens": {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0, "total": 2},
                "cost": {"usd": None, "source": "none"},
                "requests": 1,
                "tool_calls": None,
                "duration_ms": 1,
                "error_code": None,
            }
        ],
        run_id="r",
        generated_at="2026-01-02T00:00:00Z",
    )
    for field in summary["totals"]:
        H.check(field in text, f"文档缺 summary bucket 字段 {field}")
    for field in (
        "records",
        "reported_records",
        "unavailable_records",
        "by_executor",
        "by_harness",
        "by_model",
        "by_ticket",
        "degraded",
        "retention",
    ):
        H.check(field in text, f"文档缺 summary 字段 {field}")

    # The commands documented exist on the live CLI parser (via --help output).
    for argv in (
        ["usage", "--help"],
        ["usage", "show", "--help"],
        ["usage", "export", "--help"],
        ["usage", "prune", "--help"],
    ):
        code, out, err = H.run_cli(argv)
        H.check(code == 0, f"se {' '.join(argv)} 失败 rc={code}: {err[:200]}")
    code, out, err = H.run_cli(["usage", "--help"])
    for word in ("show", "export", "prune"):
        H.check(word in out, f"se usage --help 缺子命令 {word}")


SCENARIOS = [
    ("A1 usage-observability.md 存在、8 大主题/字段/枚举/示例", scenario_usage_doc_topics),
    (
        "B1 DECISIONS 主线不动，usage 重映射 D-127..132 定义唯一连续且覆盖六项主题",
        scenario_decisions_adr,
    ),
    ("B2 glossary 主线不动，usage 重映射 G-120..127 定义唯一连续且恰为八条术语", scenario_glossary),
    ("C1 tools/doc_check.py 0 ERROR", scenario_doc_check),
    (
        "D1 现行 docs 同步新号并指向 modules/usage + HttpRunDataPort，不再把旧 UI/旧号当现行",
        scenario_spec_sync,
    ),
    ("E1 BACKLOG 157a–h 齐全 + PROGRESS/DEVLOG 证据", scenario_backlog_and_evidence),
    ("E2 文档字段/枚举/默认值/命令与实现一致（行为对照）", scenario_docs_match_implementation),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157f",
        SCENARIOS,
        "用量观测文档/ADR/术语/spec 同步/doc_check 全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
