"""漂移度量：把"架构漂移"变成可比较的数字。

用法：
    python tools/drift_audit.py              # 表格 + 与基线比较，越界 exit 1
    python tools/drift_audit.py --markdown   # 输出 markdown 表（贴进汇报/文档）
    python tools/drift_audit.py --write      # 重新生成 specs/drift-baseline.json
    python tools/drift_audit.py --json       # 机器可读

只读、纯标准库、不 import app，因此任何环境都能跑（CI 里不需要装 backend 依赖）。

指标分四种方向：
    zero    必须降到 0（当前有值即欠账，涨了就红）
    reduce  只许降不许升（分期减少的体量）
    raise   只许升不许降（正在建立的机制，如 state 契约声明数）
    track   只记录，不判定（表数、页数这类中性事实）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "specs" / "drift-baseline.json"

# ---------------------------------------------------------------------------
# 指标定义：measure 是 ("dir", 相对路径) / ("grep", 正则, roots, include) / ("count", 说明)
# ---------------------------------------------------------------------------

INDICATORS: list[dict] = [
    {
        "key": "orchestrator_lines",
        "kind": "reduce",
        "title": "双内核①：engine/orchestrator 行数",
        "measure": ("dir", "backend/app/engine/orchestrator"),
        "note": "P0-1 选定 langgraph 侧后整体删除",
    },
    {
        "key": "runners_lines",
        "kind": "reduce",
        "title": "双内核②：engine/runners 行数",
        "measure": ("dir", "backend/app/engine/runners"),
        "note": "被 LegacyHarness 调用；P0-1 后降级为节点实现库或删除",
    },
    {
        "key": "harness_dual_files",
        "kind": "zero",
        "title": "harness 侧双实现/双跑文件数",
        "measure": ("files", "packages/py/harness/src/am_harness", ["legacy.py", "dual_run.py", "pending_store.py"]),
        "note": "双写/双跑是本次要消灭的对象",
    },
    {
        "key": "legacy_imports",
        "kind": "zero",
        "title": "backend 引用 legacy/dual_run 的次数",
        "measure": ("grep", r"am_harness\.(legacy|dual_run|pending_store)", ["backend/app"]),
        "note": "P0-1 后应无引用",
    },
    {
        "key": "agent_loop_lines",
        "kind": "reduce",
        "title": "自研 agent 栈行数（agent_loop + toolkit + llm/providers）",
        "measure": ("dirs", [
            "backend/app/engine/agent_loop.py",
            "backend/app/toolkit",
            "backend/app/llm/providers",
        ]),
        "note": "P1-5 换外部 harness 后只降不升；不许搬进 packages/py/harness 当「归位」",
    },
    {
        "key": "declared_writes",
        "kind": "raise",
        "title": "节点状态契约：writes 声明数",
        "measure": ("grep", r"^\s*[\"']?writes[\"']?\s*[:=]\s*[\[({]", ["backend/app/engine/node_types"]),
        "note": "P0-3 要把它从 0 建起来（只数 node_types 下的字面量声明；graph_spec 的导出不算）",
    },
    {
        "key": "declared_reads",
        "kind": "raise",
        "title": "节点状态契约：reads 声明数",
        "measure": ("grep", r"^\s*[\"']?reads[\"']?\s*[:=]\s*[\[({]", ["backend/app/engine/node_types"]),
        "note": "同上",
    },
    {
        "key": "direct_writes",
        "kind": "zero",
        "title": "产物直写点（write_text / open(...,'w')）",
        "measure": ("grep", r"\.write_text\(|open\([^)]*[\"']w", ["backend/app"]),
        "note": "P0-2 收敛到唯一写入口后归零",
    },
    {
        "key": "plan_bus_refs",
        "kind": "zero",
        "title": "第二事件通道 plan_bus 引用数",
        "measure": ("grep", r"plan_bus", ["backend/app"]),
        "note": "P1 统一为单一事件协议",
    },
    {
        "key": "doc_drift_refs",
        "kind": "zero",
        "title": "文档一致性维护器 doc_drift 引用数",
        "measure": ("grep", r"doc_drift", ["backend/app", "packages/py"]),
        "note": "文档必须是派生物，不能靠漂移检测维持两份一致",
    },
    {
        "key": "runtime_task_queries",
        "kind": "zero",
        "title": "运行时 Task 行读取点（query(Task) / Task( )",
        "measure": ("grep", r"query\(Task\)|\bTask\(", ["backend/app/engine"]),
        "note": "P2 的 plan_commit 复制收口",
    },
    {
        "key": "meeting_lines",
        "kind": "reduce",
        "title": "会议子系统行数",
        "measure": ("dir", "backend/app/meeting"),
        "note": "P2 降级为一个节点类型",
    },
    {
        "key": "roles_lines",
        "kind": "reduce",
        "title": "角色契约子系统行数",
        "measure": ("dir", "backend/app/engine/roles"),
        "note": "P2 收敛为六原语 + 角色参数",
    },
    {
        "key": "out_of_scope_lines",
        "kind": "reduce",
        "title": "越界模块行数（analytics/android/release/acceptance/changelog/pomodoro）",
        "measure": ("dirs", [
            "backend/app/engine/analytics.py",
            "backend/app/android",
            "backend/app/engine/release.py",
            "backend/app/engine/acceptance.py",
            "backend/app/engine/changelog.py",
            "backend/app/pomodoro",
        ]),
        "note": "P3 剥离",
    },
    {
        "key": "type_key_literals",
        "kind": "reduce",
        "title": "type_key 字面量出现次数",
        "measure": ("grep", r"type_key", ["backend/app/engine"]),
        "note": "P2 收敛节点类型；数字下降说明类型体系在收缩",
    },
    {
        "key": "tables",
        "kind": "track",
        "title": "ORM 表数",
        "measure": ("grep", r"__tablename__", ["backend/app"]),
        "note": "中性事实，只记录",
    },
    {
        "key": "frontend_pages",
        "kind": "reduce",
        "title": "顶层页面文件数",
        "measure": ("glob", "frontend/src/pages/*.tsx"),
        "note": "P3 前端收敛",
    },
    {
        "key": "contracts_langgraph_imports",
        "kind": "zero",
        "title": "契约包引用 langgraph 的次数",
        "measure": ("grep", r"langgraph", ["packages/py/contracts"]),
        "note": "契约层零运行时依赖（ADR-0002）",
    },
]

# 允许列出的文件级明细（只对 zero/reduce 指标输出前几个位置，便于动手）
DETAIL_LIMIT = 6


def _iter_files(paths: list[str], include: str | None = None):
    for rel in paths:
        p = ROOT / rel
        if not p.exists():
            continue
        if p.is_file():
            yield p
            continue
        pattern = include or "*.py"
        for f in sorted(p.rglob(pattern)):
            if "__pycache__" in f.parts:
                continue
            yield f


def _read(f: Path) -> str:
    try:
        return f.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ""


def measure(spec) -> tuple[int, list[str], int]:
    """返回 (数值, 明细, 涉及文件数)。"""
    kind = spec[0]
    if kind == "dir":
        files = list(_iter_files([spec[1]]))
        return sum(len(_read(f).split("\n")) - 1 for f in files), [], len(files)
    if kind == "dirs":
        files = []
        for rel in spec[1]:
            files.extend(_iter_files([rel], "*.py"))
        return sum(len(_read(f).split("\n")) - 1 for f in files), [], len(files)
    if kind == "files":
        base = ROOT / spec[1]
        found = [n for n in spec[2] if (base / n).exists()]
        return len(found), found, len(spec[2])
    if kind == "glob":
        files = sorted(ROOT.glob(spec[1]))
        return len(files), [f.name for f in files][:DETAIL_LIMIT], len(files)
    if kind == "grep":
        pattern, roots = spec[1], spec[2]
        include = spec[3] if len(spec) > 3 else "*.py"
        rx = re.compile(pattern)
        hits: list[str] = []
        total = 0
        files = 0
        for f in _iter_files(roots, include):
            hit_here = 0
            for i, line in enumerate(_read(f).split("\n"), 1):
                if rx.search(line):
                    total += 1
                    hit_here += 1
                    if len(hits) < DETAIL_LIMIT:
                        hits.append(f"{f.relative_to(ROOT).as_posix()}:{i}")
            if hit_here:
                files += 1
        return total, hits, files
    raise ValueError(f"unknown measure kind: {kind}")


def collect() -> dict[str, int]:
    out: dict[str, int] = {}
    for ind in INDICATORS:
        value, _, _ = measure(ind["measure"])
        out[ind["key"]] = value
    return out


def head_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def load_baseline() -> dict[str, int]:
    if not BASELINE.exists():
        return {}
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    return data.get("indicators", {})


def load_baseline_commit() -> str:
    """基线**锚点**（写基线那次的 HEAD）。别用当前 HEAD 冒充它：两者含义不同。"""
    if not BASELINE.exists():
        return "unknown"
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    return str(data.get("baseline_commit") or "unknown")


def verdict(kind: str, now: int, base: int | None) -> str:
    if base is None:
        return "NEW"
    if kind == "track":
        return "记录"
    if kind == "raise":
        return "PASS" if now >= base else "FAIL"
    return "PASS" if now <= base else "FAIL"


def main() -> int:
    ap = argparse.ArgumentParser(description="漂移度量与基线比较")
    ap.add_argument("--write", action="store_true", help="重写 specs/drift-baseline.json")
    ap.add_argument("--markdown", action="store_true", help="输出 markdown 表")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    now = collect()
    base = load_baseline()

    if args.write:
        payload = {
            "measured_by": "python tools/drift_audit.py --write",
            "baseline_commit": head_commit(),
            "note": "只由本命令生成，禁止手改。README 见 docs/refactor/03-漂移纠偏作业书.md §1.7",
            "indicators": now,
        }
        BASELINE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写入 {BASELINE.relative_to(ROOT).as_posix()}（{len(now)} 项，基线 {payload['baseline_commit']}）")
        return 0

    if args.json:
        print(json.dumps({"now": now, "baseline": base}, ensure_ascii=False, indent=2))
        return 0

    rows = []
    failed = []
    for ind in INDICATORS:
        key = ind["key"]
        value, detail, nfiles = measure(ind["measure"])
        v = verdict(ind["kind"], value, base.get(key))
        if v == "FAIL":
            failed.append((key, value, base.get(key), ind["kind"]))
        rows.append((ind, value, base.get(key), v, detail, nfiles))

    if args.markdown:
        print("| 指标 | 现值 | 基线 | 方向 | 状态 | 说明 |")
        print("|---|---:|---:|---|---|---|")
        for ind, value, b, v, _d, _n in rows:
            print(f"| {ind['title']} | {value} | {b if b is not None else '-'} | {ind['kind']} | {v} | {ind['note']} |")
    else:
        print("== 漂移度量 ==")
        for ind, value, b, v, detail, nfiles in rows:
            mark = {"PASS": "  ok ", "FAIL": " FAIL", "NEW": "  new", "记录": "  -- "}[v]
            print(f"[{mark}] {ind['key']:<26} 现 {value:>5}  基 {str(b) if b is not None else '-':>5}  {ind['kind']:<6} {ind['title']}")
            if v == "FAIL" or (ind["kind"] in ("zero", "reduce") and value):
                for d in detail:
                    print(f"          · {d}")
                if nfiles and not detail:
                    print(f"          · 涉及 {nfiles} 个文件")

    if failed:
        print(f"\n结论：{len(failed)} 项比基线更差（不许涨的涨了）")
        for key, value, b, kind in failed:
            print(f"  - {key}: {b} -> {value} ({kind})")
        return 1
    print(f"\n结论：{len(rows)} 项全部不劣于基线"
          + (f"（基线锚点 {load_baseline_commit()} ｜ 当前 HEAD {head_commit()}）" if base else "（无基线，先跑 --write）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
