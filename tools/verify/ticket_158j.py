#!/usr/bin/env python3
"""#158j 独立验收：治理文档与 ADR（D-098 独立 Verify Author）。

覆盖 BACKLOG 158j A1–A5：

- A1 ``docs/retention-budget.md``：保留策略/保护规则与 skip reason 闭集/报告
  schema/CLI/归档恢复/审计目录/自动清理，以及预算 scopes/口径/三态/宽限/
  reject/账本/对账/adapter/恢复手册/可选 usage/明确不做；
- A2 ``docs/DECISIONS.md`` D-110 ~ D-117 连续、字段齐全、D-085 例外与各边界；
- A3 ``docs/glossary.md`` G-101 ~ G-109 连续且与实现术语一致；
- A4 spec-infra / spec-runtime / F-observability / spec-ui / README / CONTEXT
  同步 + ``doc_check`` 0 ERROR；
- A5 BACKLOG 158a–158k 齐全且 done、PROGRESS 158a–158k 行、DEVLOG 158 段
  （实现/verify/门禁/变异/QA/行数）与 issue #158 四条验收对照表。
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Any

import _governance_158_helper as H

DOC = "docs/retention-budget.md"
TICKETS = [f"158{ch}" for ch in "abcdefghijk"]
SKIP_REASONS = [
    "manifest-unreadable",
    "unsealed",
    "sealed-at-invalid",
    "state-unreadable",
    "status-not-terminal",
    "needs-human",
    "pinned",
    "protected",
    "kept-recent",
    "within-ttl",
    "retained",
    "symlink",
    "hidden",
]
AUDIT_EVENTS = [
    "retention.pin",
    "retention.unpin",
    "retention.delete",
    "retention.archive",
    "retention.failed",
    "retention.restore",
    "gc.delete",
    "gc.failed",
    "budget.warn",
    "budget.exceeded",
    "budget.pause",
    "budget.reject",
    "budget.grace",
    "budget.reconcile",
]
SCHEMAS = [
    "retention-plan/1",
    "ops-audit/1",
    "ops-pins/1",
    "budget-spend/1",
    "budget-status/1",
    "budget-reconcile/1",
]


def _text(rel: str) -> str:
    path = H.REPO / rel
    H.check(path.is_file(), f"文档不存在：{rel}")
    return path.read_text(encoding="utf-8")


def _must_contain(text: str, label: str, words: list[str]) -> None:
    missing = [word for word in words if word not in text]
    H.check(not missing, f"{label} 缺少内容：{missing!r}")


def _section(text: str, prefix: str) -> str:
    """Return the body of the first markdown heading starting with *prefix*."""
    lines = text.splitlines()
    start = None
    level = 0
    for idx, line in enumerate(lines):
        if line.startswith(prefix):
            start = idx
            level = len(line) - len(line.lstrip("#"))
            break
    if start is None:
        return ""
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        stripped = lines[idx].lstrip("#")
        if lines[idx].startswith("#") and (len(lines[idx]) - len(stripped)) <= level:
            end = idx
            break
    return "\n".join(lines[start:end])


# --------------------------------------------------------------------------- #
# A1: 治理指南
# --------------------------------------------------------------------------- #
def _scenario_guide() -> None:
    text = _text(DOC)
    H.check(len(text) > 8000, f"A1 {DOC} 内容过短（{len(text)} 字符），疑似占位")
    headings = [line for line in text.splitlines() if line.startswith("#")]
    H.check(len(headings) >= 12, f"A1 {DOC} 应有完整章节结构，实际仅 {len(headings)} 个标题")
    _must_contain(
        text,
        "A1 保留策略",
        [
            "RetentionPolicy",
            "[retention]",
            "max_age_days",
            "failed_max_age_days",
            "max_runs",
            "max_bytes",
            "keep_recent",
            "archive",
            "enabled",
            "failed_max_age_days",
        ],
    )
    _must_contain(text, "A1 skip reason 闭集", SKIP_REASONS)
    _must_contain(
        text,
        "A1 报告/schema",
        [
            "retention-plan/1",
            "eligible",
            "skipped",
            "totals",
            "over_capacity",
            "age_days",
            "reasons",
            "dry_run",
        ],
    )
    _must_contain(
        text,
        "A1 se gc / se retention 用法",
        [
            "se gc",
            "--older-than",
            "--all-sealed",
            "--dry-run",
            "--yes",
            "--json",
            "se retention plan",
            "se retention apply",
            "se retention pin",
            "unpin",
            "pins",
            "restore",
            "audit",
        ],
    )
    _must_contain(text, "A1 归档恢复", [".se/archive", "restore_archive", "restore"])
    _must_contain(text, "A1 审计事件目录", AUDIT_EVENTS + ["ops-audit/1", ".se/audit.jsonl"])
    _must_contain(
        text,
        "A1 自动清理边界",
        ["自动清理", "protect", "actor", "auto", "当前 run", "异常", "enabled=true"],
    )
    _must_contain(
        text,
        "A1 预算字段/scopes",
        [
            "run_tokens",
            "run_cost_usd",
            "ticket_tokens",
            "ticket_cost_usd",
            "role_tokens",
            "role_cost_usd",
            "global_tokens",
            "global_cost_usd",
            "warn_percent",
            "on_exceed",
            "BudgetPolicy",
        ],
    )
    _must_contain(
        text,
        "A1 预算三态/宽限/reject",
        [
            "warn",
            "pause",
            "reject",
            "宽限",
            "budget.grace",
            "resume",
            "NEEDS_HUMAN",
            "config_error",
        ],
    )
    _must_contain(
        text,
        "A1 账本/对账",
        [
            "budget-spend/1",
            "ledger.jsonl",
            "record_spend",
            "reconcile_statement",
            "jsonl_statement_adapter",
            "csv_statement_adapter",
            "adapter",
            "matched",
            "reconciled",
            "ledger_only_providers",
            "statement_only_providers",
            "ledger_cost_unknown_records",
            "budget-reconcile/1",
        ],
    )
    _must_contain(text, "A1 口径/可选 usage", ["tokens.total", "cost.usd", "usage", "outcome"])
    _must_contain(text, "A1 恢复手册", ["恢复"])
    _must_contain(text, "A1 明确不做", ["不做"])
    _must_contain(text, "A1 schema 常量", SCHEMAS)
    _must_contain(text, "A1 决策编号", ["D-110", "D-117", "G-101", "G-109"])
    # 路径与实现一致（不得残留早期笔误 .se/ops/audit.jsonl / .se/ops/pins.json）。
    H.check(
        ".se/ops/audit" not in text, "A1 文档不应残留 .se/ops/audit 路径（应为 .se/audit.jsonl）"
    )
    H.check(".se/ops/pins" not in text, "A1 文档不应残留 .se/ops/pins 路径（应为 .se/pins.json）")
    H.check(
        ".se/pins.json" in text and ".se/budget/ledger.jsonl" in text,
        "A1 文档应写明 .se/pins.json 与 .se/budget/ledger.jsonl",
    )
    # 章节覆盖：保留策略、保护、执行、gc、CLI、审计、自动清理、预算、闸门、对账、验收对照。
    for needle in (
        "保留策略",
        "保护",
        "se gc",
        "CLI",
        "审计",
        "自动清理",
        "预算",
        "闸门",
        "对账",
        "验收对照",
    ):
        H.check(needle in text, f"A1 {DOC} 应覆盖主题 {needle!r}")
    # 关键默认值表：retention 与 budget 的默认 0/false 应出现。
    H.check(
        "enabled=false" in text or "enabled = false" in text or "`false`" in text,
        "A1 文档应写明默认 enabled=false",
    )
    H.check("0" in text and "默认" in text, "A1 文档应写明数值 0 = 关闭 / 默认值")
    # issue #158 四条验收对照表。
    table = _section(text, "## 12.")
    H.check(bool(table), f"A1 {DOC} 应有「## 12. 验收对照」章节")
    for phrase in (
        "策略可配置并有 dry-run 报告",
        "预算阈值可触发告警与可控暂停/拒绝",
        "清理与预算操作有审计事件",
        "封存只读与 v1 现有目录契约保持兼容",
        "ADR",
    ):
        H.check(phrase in table, f"A1 验收对照表应覆盖 issue #158 条目 {phrase!r}：{table[:800]!r}")
    rows = [
        line for line in table.splitlines() if line.strip().startswith("|") and "---" not in line
    ]
    H.check(
        len(rows) >= 5, f"A1 验收对照表应有表头 + ≥4 条（issue #158 四条），实际 {len(rows)} 行"
    )


# --------------------------------------------------------------------------- #
# A2: DECISIONS D-110 ~ D-117
# --------------------------------------------------------------------------- #
def _adr_blocks(text: str) -> dict[int, str]:
    matches = list(re.finditer(r"^## D-(\d+)\b.*$", text, re.M))
    blocks: dict[int, str] = {}
    for idx, match in enumerate(matches):
        number = int(match.group(1))
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        blocks[number] = text[match.start() : end]
    return blocks


def _scenario_adr() -> None:
    text = _text("docs/DECISIONS.md")
    blocks = _adr_blocks(text)
    H.check(
        117 in blocks,
        f"A2 最新 ADR 编号应为 D-117（doc_check 口径），实际最大 {max(blocks) if blocks else None}",
    )
    for number in range(110, 118):
        H.check(number in blocks, f"A2 DECISIONS.md 缺 ADR D-{number}")
        body = blocks[number]
        for label in ("日期：", "域：", "决策：", "背景：", "放弃方案：", "影响：", "状态："):
            H.check(label in body, f"A2 D-{number} 缺少字段 {label}")
        H.check(
            "状态：accepted" in body or "状态：已接受" in body, f"A2 D-{number} 状态应为 accepted"
        )
        H.check(
            re.search(r"日期：\s*\d{4}-\d{2}-\d{2}", body) is not None,
            f"A2 D-{number} 日期应为 YYYY-MM-DD",
        )
        H.check(len(body) > 300, f"A2 D-{number} 内容过短（{len(body)} 字符）")
        H.check(re.search(r"放弃方案：.+", body) is not None, f"A2 D-{number} 放弃方案不应为空")
    numbers = sorted(n for n in blocks if n >= 110)
    H.check(numbers == list(range(110, 118)), f"A2 D-110~D-117 应连续且无多余：{numbers}")

    block = "\n".join(blocks[n] for n in range(110, 118))
    _must_contain(
        block,
        "A2 ADR 内容",
        [
            "D-085",
            "例外",
            "既有事件表",
            "13 键",
            "se gc",
            "usage",
            "宽限",
            "budget.grace",
            "adapter",
            "archive",
            "restore",
            "budget.pause",
            "budget.reject",
        ],
    )
    H.check(
        "不按文件" in block and ("例外" in block or "supersed" in block.lower()),
        "A2 ADR 应说明 D-085「不按文件清理」的例外/取代关系",
    )
    H.check("spec-infra" in block, "A2 ADR 应说明与 spec-infra 的边界")
    H.check("spec-ui" in block, "A2 ADR 应说明与 spec-ui 的边界")
    H.check("spec-runtime" in block, "A2 ADR 应说明与 spec-runtime 的边界（acceptance 要求）")
    H.check("无" in block and "usage" in block, "A2 ADR 应说明无 usage 不误判/可选 usage")
    H.check("可插拔" in block or "adapter" in block, "A2 ADR 应说明对账可插拔")
    H.check("归档" in block and "恢复" in block, "A2 ADR 应说明归档/恢复语义")
    # 历史行/ADR 列表同步。
    H.check("D-110" in text and "D-117" in text, "A2 D-110~D-117 应入 DECISIONS")


# --------------------------------------------------------------------------- #
# A3: glossary G-101 ~ G-109
# --------------------------------------------------------------------------- #
def _glossary_rows(text: str) -> dict[int, str]:
    rows: dict[int, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\|\s*G-(\d+)\s*\|", line)
        if match:
            rows[int(match.group(1))] = line
    return rows


def _scenario_glossary() -> None:
    text = _text("docs/glossary.md")
    rows = _glossary_rows(text)
    H.check(max(rows) == 109, f"A3 最新术语应为 G-109（doc_check 口径），实际最大 {max(rows)}")
    for number in range(101, 110):
        H.check(number in rows, f"A3 glossary 缺术语 G-{number}")
        row = rows[number]
        H.check(row.count("|") >= 7, f"A3 G-{number} 行结构不完整：{row[:200]!r}")
        H.check("已定" in row, f"A3 G-{number} 应为「已定」状态：{row[-60:]!r}")
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        H.check(
            len(cells) >= 7 and all(cells[:3]),
            f"A3 G-{number} 编号/中文名/英文名不应为空：{cells[:3]!r}",
        )
    numbers = sorted(n for n in rows if n >= 101)
    H.check(numbers == list(range(101, 110)), f"A3 G-101~G-109 应连续且无多余：{numbers}")
    block = "\n".join(rows[n] for n in range(101, 110))
    _must_contain(
        block,
        "A3 术语覆盖",
        [
            "RetentionPolicy",
            "retention-plan/1",
            "pin",
            "pinned_at",
            "archive",
            "restore",
            "se gc",
            "ops-audit/1",
            "BudgetPolicy",
            "spend ledger",
            "on_exceed",
            "warn",
            "exceeded",
            "宽限",
            "budget.grace",
            "reconcile",
            "budget-reconcile/1",
            "ops-pins/1",
            "budget-spend/1",
            "既有事件表",
        ],
    )
    # 术语与实现一致：常量/类名确在源码公开面。
    import se.budget as budget
    import se.ops as ops
    import se.retention as retention

    H.check(
        retention.RETENTION_PLAN_SCHEMA_VERSION == "retention-plan/1",
        "A3 术语 retention-plan/1 与实现常量不一致",
    )
    H.check(retention.PINS_SCHEMA_VERSION == "ops-pins/1", "A3 术语 ops-pins/1 与实现常量不一致")
    H.check(ops.AUDIT_SCHEMA_VERSION == "ops-audit/1", "A3 术语 ops-audit/1 与实现常量不一致")
    H.check(
        budget.SPEND_SCHEMA_VERSION == "budget-spend/1", "A3 术语 budget-spend/1 与实现常量不一致"
    )
    H.check(
        budget.RECONCILE_SCHEMA_VERSION == "budget-reconcile/1",
        "A3 术语 budget-reconcile/1 与实现常量不一致",
    )
    H.check(
        hasattr(retention, "RetentionPolicy") and hasattr(budget, "BudgetPolicy"),
        "A3 术语类名与实现不一致",
    )


# --------------------------------------------------------------------------- #
# A4: spec 同步 + doc_check
# --------------------------------------------------------------------------- #
def _scenario_specs_and_doc_check() -> None:
    infra = _text("docs/spec-infra.md")
    _must_contain(
        infra,
        "A4 spec-infra 默认值表",
        [
            "retention.enabled",
            "retention.max_age_days",
            "retention.failed_max_age_days",
            "retention.max_runs",
            "retention.max_bytes",
            "retention.keep_recent",
            "retention.archive",
            "budget.enabled",
            "budget.on_exceed",
            "budget.warn_percent",
            "budget.run_tokens",
            "budget.run_cost_usd",
            "budget.ticket_tokens",
            "budget.ticket_cost_usd",
            "budget.role_tokens",
            "budget.role_cost_usd",
            "budget.global_tokens",
            "budget.global_cost_usd",
        ],
    )
    _must_contain(
        infra,
        "A4 spec-infra CLI/树/边界",
        [
            "se retention",
            "se budget",
            "se gc",
            "src/se/ops",
            "src/se/retention",
            "src/se/budget",
            ".se/audit.jsonl",
            "pins.json",
            ".se/archive",
            "budget/ledger.jsonl",
            "D-085",
            "ops-audit/1",
            "parse_duration",
        ],
    )
    # §2.1 包边界应列出新增三包公开符号。
    pkg = _section(infra, "### 2.1")
    for name in (
        "ops_dir",
        "append_audit",
        "read_audit",
        "write_json_atomic",
        "RetentionPolicy",
        "plan_retention",
        "apply_retention",
        "gc_runs",
        "restore_archive",
        "pin_run",
        "BudgetPolicy",
        "record_spend",
        "evaluate_budget",
        "reconcile_statement",
    ):
        H.check(name in pkg, f"A4 spec-infra §2.1 包边界应列出 {name}")

    runtime = _text("docs/spec-runtime.md")
    H.check("4.14" in runtime, "A4 spec-runtime 应有 §4.14 预算闸门/保留治理")
    sec = _section(runtime, "### 4.14")
    _must_contain(
        sec,
        "A4 spec-runtime §4.14",
        [
            "budget.pause",
            "budget.grace",
            "budget.reject",
            "NEEDS_HUMAN",
            "config_error",
            "13 键",
            "既有事件表",
            "resume",
            "宽限",
            "outcome",
            "usage",
            "reject",
            "pause",
            "warn",
        ],
    )
    H.check("D-110" in runtime and "D-117" in runtime, "A4 spec-runtime 应同步 D-110~D-117 索引")
    H.check(
        "state.json" in sec and "manifest" in sec,
        "A4 spec-runtime §4.14 应说明 state/manifest 不变量",
    )

    obs = _text("docs/F-observability.md")
    _must_contain(
        obs,
        "A4 F-observability",
        ["audit.jsonl", "治理侧车", "ops-audit", "pins.json", "budget/ledger.jsonl", "不新增"],
    )
    H.check(
        "F 读取清单" in obs or "读取清单" in obs,
        "A4 F-observability 应说明治理侧车不在 F 读取清单内",
    )

    ui = _text("docs/spec-ui.md")
    _must_contain(
        ui,
        "A4 spec-ui",
        ["治理侧车", "audit.jsonl", "pins.json", "budget/ledger.jsonl", "只读", "不新增"],
    )
    H.check("不在" in ui and "读取白名单" in ui, "A4 spec-ui 应说明治理侧车不在读取白名单内")

    readme = _text("docs/README.md")
    H.check("retention-budget.md" in readme, "A4 docs/README.md 应索引 retention-budget.md")
    ctx = _text("docs/CONTEXT.md")
    H.check("retention-budget.md" in ctx, "A4 docs/CONTEXT.md 应索引 retention-budget.md")
    H.check(
        "ops/" in ctx and "retention/" in ctx and "budget/" in ctx,
        "A4 docs/CONTEXT.md 应列出 ops/retention/budget 模块",
    )
    _must_contain(ctx, "A4 CONTEXT CLI", ["retention", "budget", "gc"])

    # doc_check：0 ERROR。
    proc = subprocess.run(
        [sys.executable, str(H.REPO / "tools" / "doc_check.py")],
        cwd=str(H.REPO),
        env=H.cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    H.check(
        proc.returncode == 0, f"A4 doc_check 应 exit 0，实际 {proc.returncode}\n{output[-1500:]}"
    )
    H.check("0 个 ERROR" in output, f"A4 doc_check 应输出 0 个 ERROR：{output[-600:]!r}")
    H.check("ERROR · 必须修" not in output, f"A4 doc_check 不应有 ERROR 段：{output[-600:]!r}")
    H.check("Traceback" not in output, "A4 doc_check 不应出现 traceback")


# --------------------------------------------------------------------------- #
# A5: BACKLOG / PROGRESS / DEVLOG / 验收对照表
# --------------------------------------------------------------------------- #
def _devlog_158(text: str) -> str:
    """Return the #158 section of DEVLOG (last top-level heading mentioning 158)."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("## ") and "158" in line]
    if not starts:
        starts = [i for i, line in enumerate(lines) if line.startswith("#") and "158" in line]
    if starts:
        return "\n".join(lines[starts[-1] :])
    index = text.rfind("#158")
    return text[index:] if index >= 0 else ""


def _scenario_evidence() -> None:
    backlog = H.read_json(H.REPO / "BACKLOG.json")
    H.check(isinstance(backlog, list), "A5 BACKLOG.json 应为数组")
    entries: dict[str, dict[str, Any]] = {}
    for item in backlog:
        no = str(item.get("no"))
        if no.startswith("158"):
            entries[no] = item
    H.check(
        set(entries) == set(TICKETS), f"A5 BACKLOG.json 应恰有 158a–158k 11 张票：{sorted(entries)}"
    )
    bad_status = {
        no: entries[no].get("status")
        for no in TICKETS
        if str(entries[no].get("status", "")).lower() != "done"
    }
    H.check(not bad_status, f"A5 BACKLOG.json 158a–158k 状态应全为 done：{bad_status}")
    for no in TICKETS:
        item = entries[no]
        H.check(
            item.get("verify") == f"uv run python tools/verify/ticket_{no}.py",
            f"A5 {no} verify 命令应为 uv run python tools/verify/ticket_{no}.py：{item.get('verify')!r}",
        )
        H.check(
            isinstance(item.get("acceptance"), list) and item["acceptance"],
            f"A5 {no} 应有 acceptance",
        )
        H.check(
            (H.REPO / "tools" / "verify" / f"ticket_{no}.py").is_file(),
            f"A5 {no} 的 verify 脚本不存在",
        )

    progress = _text("PROGRESS.md")
    rows: dict[str, list[list[str]]] = {}
    for line in progress.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0] in TICKETS:
            rows.setdefault(cells[0], []).append(cells)
    missing = [no for no in TICKETS if no not in rows]
    H.check(not missing, f"A5 PROGRESS.md 缺 158 行：{missing}")
    for no in TICKETS:
        last = rows[no][-1]
        status = last[1].upper()
        evidence = " | ".join(last[3:]) if len(last) > 3 else ""
        H.check(status == "DONE", f"A5 PROGRESS.md {no} 最后一行状态应为 DONE，实际 {status!r}")
        H.check(
            len(evidence) > 10 and evidence != "-",
            f"A5 PROGRESS.md {no} 应有真实证据摘要：{evidence!r}",
        )
        low = evidence.lower()
        H.check(
            "verify" in low or f"ticket_{no}" in low or "ticket_158" in low,
            f"A5 PROGRESS.md {no} 证据应含 verify 输出摘要：{evidence[:120]!r}",
        )
        H.check(
            "pass" in low
            or "ok" in low
            or "绿" in evidence
            or "exit 0" in low
            or "通过" in evidence,
            f"A5 PROGRESS.md {no} 证据应含通过结论：{evidence[:120]!r}",
        )

    devlog_all = _text("DEVLOG.md")
    devlog = _devlog_158(devlog_all)
    H.check(bool(devlog), "A5 DEVLOG.md 应有 #158 段（顶级标题含 158）")
    H.check("158a" in devlog and "158k" in devlog, "A5 DEVLOG 的 #158 段应覆盖 158a–158k")
    _must_contain(
        devlog,
        "A5 DEVLOG 158 证据",
        ["D-098", "变异", "门禁", "QA", "verify", "sha256", "ruff", "pytest", "doc_check"],
    )
    H.check(("红" in devlog and "绿" in devlog), "A5 DEVLOG 应记录变异验证打红/回绿")
    H.check(
        "改坏" in devlog or "改回" in devlog or "恢复" in devlog,
        "A5 DEVLOG 应记录变异后恢复（改坏→改回/恢复）",
    )
    for no in TICKETS:
        H.check(no in devlog, f"A5 DEVLOG 158 段应覆盖 {no}（实现/verify 证据与行数）")
    # 行数/文件数上限证据（单票 ≤5 src .py、≤500 行）。
    H.check("500" in devlog, "A5 DEVLOG 应记录单票 ≤500 行约束/实际行数")
    H.check(
        "src" in devlog and ("行" in devlog or "lines" in devlog.lower()),
        "A5 DEVLOG 应记录 src 文件行数",
    )
    H.check(
        "≤5" in devlog or "5 个" in devlog or "5 文件" in devlog or "≤ 5" in devlog,
        "A5 DEVLOG 应记录单票 ≤5 个 src .py 文件",
    )
    # issue #158 四条验收对照表也应在 DEVLOG 或文档中可检索（文档 §12 已测）。
    H.check(
        "策略可配置并有 dry-run 报告" in devlog or "验收对照" in devlog,
        "A5 DEVLOG 应记录 issue #158 验收对照",
    )


SCENARIOS = [
    (
        "A1 docs/retention-budget.md 主题/闭集/schema/CLI/审计/预算/恢复/不做/对照表",
        _scenario_guide,
    ),
    ("A2 DECISIONS D-110~D-117 连续、字段齐全、D-085 例外、边界与语义", _scenario_adr),
    ("A3 glossary G-101~G-109 连续、术语覆盖、与实现常量一致", _scenario_glossary),
    (
        "A4 spec-infra/runtime/F-observability/spec-ui/README/CONTEXT + doc_check 0 ERROR",
        _scenario_specs_and_doc_check,
    ),
    ("A5 BACKLOG done + PROGRESS 158 行 + DEVLOG 158 证据/行数/变异", _scenario_evidence),
]


def main() -> int:
    return H.run_scenarios("#158j", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
