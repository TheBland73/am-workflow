"""权级一致性检查：找那些已经被 AGENTS.md / adr-0004 推翻、却还在文档里以「现行口径」出现的句子。

背景：`docs_check.py` 只保证 `路径:行号` 指向真实位置，不保证**内容**还是当前结论。
本工具补这一层：把「已作废的度量数字」「已被取代的决策」「已废止的目录」列成规则，
命中即在 `--strict` 下失败；历史件（`docs/refactor/01`、`02`、`backlog`、`changes-*`、ADR 原文）
按规则白名单放行，因为它们本来就该保留旧说法。

用法：
    python tools/authority_check.py            # 只报告
    python tools/authority_check.py --strict   # 命中即 exit 1
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

HISTORY = (
    "docs/refactor/01-目录映射.md",
    "docs/refactor/02-执行方案.md",
    "docs/refactor/canvas-routing-v2-spec.md",
    "docs/refactor/canvas-routing-v2-acceptance.md",
    "docs/refactor/w4d-step3-task-copy-assessment.md",
    "docs/refactor/backlog/",
    "docs/changes-p0.md",
    "docs/changes-p1.md",
    "docs/changes-p2.md",
)

RULES = [
    {
        "id": "stale-exception-claim",
        "desc": "声称 PlanPage 已登记进 specs/structure-exceptions.txt（该表现在是空表）",
        "pattern": r"登记在\s*`?specs/structure-exceptions\.txt`?|已经进例外表|在例外表里",
        "allow": HISTORY + ("docs/adr/0004-纠偏期间决策权级.md",),
    },
    {
        "id": "stale-planpage-lines",
        "desc": "PlanPage 行数写成 999（实测 398）",
        "pattern": r"999\s*行|\*\*999\*\*|→\s*999|999\s*）",
        "allow": HISTORY + ("docs/adr/0004-纠偏期间决策权级.md",),
    },
    {
        "id": "stale-test-count",
        "desc": "测试基线写成 950 / 1005（specs/test-baseline.txt 是 1309）",
        "pattern": r"950\s*passed|1005\s*passed|（≥\s*950）",
        "allow": HISTORY + ("docs/adr/0004-纠偏期间决策权级.md",),
    },
    {
        "id": "superseded-dual-kernel",
        "desc": "仍以现行口径保留双实现 / 把整图接管排到最后（已被 adr-0004 第 2 条取代）",
        "pattern": r"保留[^。\n]{0,10}双实现|整图接管[^。\n]{0,14}最后",
        "allow": HISTORY + (
            "docs/adr/0002-执行内核边界.md",
            "docs/adr/0004-纠偏期间决策权级.md",
            "AGENTS.md",
        ),
    },
    {
        "id": "forbidden-domain-meetings",
        "desc": "把会议当作独立域 domains/meetings（adr-0004 第 5 条已废止）",
        "pattern": r"domains/meetings",
        "allow": ("docs/adr/0004-纠偏期间决策权级.md", "AGENTS.md", "docs/refactor/01-目录映射.md"),
    },
    {
        "id": "truth-in-db",
        "desc": "把「真相在库里 / Markdown 是派生物」写成目标（现为现状快照口径）",
        "pattern": r"真相在库里|Markdown 是派生[物]",
        "allow": ("docs/architecture/", "docs/adr/0003-文档即事实源.md",
                  "docs/adr/0004-纠偏期间决策权级.md", "AGENTS.md",
                  # 作业书 §5.5 的任务就是"去改掉 architecture/01 的这句话"，引用它是必要的
                  "docs/refactor/03-漂移纠偏作业书.md") + HISTORY,
    },
]


def iter_docs():
    for p in sorted(DOCS.rglob("*.md")):
        yield p
    agents = ROOT / "AGENTS.md"
    if agents.exists():
        yield agents


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def allowed(path: str, allow: tuple[str, ...]) -> bool:
    return any(path == a or path.startswith(a) for a in allow)


def main() -> int:
    ap = argparse.ArgumentParser(description="权级一致性检查")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    hits = []
    scanned = 0
    for p in iter_docs():
        path = rel(p)
        scanned += 1
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.split("\n"), 1):
            for rule in RULES:
                if allowed(path, rule["allow"]):
                    continue
                if re.search(rule["pattern"], line):
                    hits.append((path, i, rule["id"], rule["desc"], line.strip()[:100]))

    print(f"== 权级一致性 ==\n扫描 {scanned} 份文档 / {len(RULES)} 条规则")
    if not hits:
        print("[PASS] 未发现已作废口径（历史件按白名单放行）")
        return 0
    for path, i, rid, desc, line in hits:
        print(f"[WARN] {path}:{i}  {rid}\n       {desc}\n       {line}")
    print(f"\n结论：{len(hits)} 处需要校准（改正文，或把它登记进本规则的白名单并写明为什么它是历史件）")
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
