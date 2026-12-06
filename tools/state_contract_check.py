"""状态契约的静态校验（P0-3 S4，ADR-0009 §5）。

把 `templates/*.json` 里的三份内置工作流当成图，对一遍类型声明，把
`E-UNDECLARED-READ / E-READ-BEFORE-WRITE / E-WRITE-NOBODY-READS / E-ROUTE-NOT-EXPORTED /
E-EDGE-CONDITION-UNKNOWN / E-MIXED-EDGE / E-UNREACHABLE / E-NO-EXIT` 逐条报出来。

跑法（仓库根）：

    .venv\\Scripts\\python.exe tools/state_contract_check.py            # 只报告，永不 exit 1
    .venv\\Scripts\\python.exe tools/state_contract_check.py --strict   # 有 error 就 exit 1（CI）
    .venv\\Scripts\\python.exe tools/state_contract_check.py --plan PLAN_ID  # 校验已编译的运行图
    .venv\\Scripts\\python.exe tools/state_contract_check.py --list     # 打印每份模板的节点/边数

为什么吃 json 而不是数据库：门 A 要能在任何一台机器上跑，模板是仓库里的文件，
类型声明在 `catalog/` 里，两者都不需要起服务、不需要建库。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
TEMPLATES = ROOT / "templates"

for path in (str(BACKEND),):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.db.base import session_scope  # noqa: E402
from app.db.models import Plan  # noqa: E402
from app.engine.node_types.catalog import BUILTIN_TYPES  # noqa: E402
from app.engine.state_contract import Issue, check  # noqa: E402
from app.engine.state_keys import REGISTRY  # noqa: E402
from app.graph import document as graph_doc  # noqa: E402


def _declarations() -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for item in BUILTIN_TYPES:
        key = str(item.get("type_key") or "")
        if key:
            out[key] = {
                "reads": list(item.get("reads") or []),
                "writes": list(item.get("writes") or []),
                "routes": list(item.get("routes") or []),
            }
    return out


def _document(definition: dict) -> dict:
    """把工作流定义折成图文档的形状：`deps` 就是边。

    模板里没有显式边表，`deps: ["idea", "discuss"]` 表示这两条前驱各拉一条边到本节点；
    模板也不带 `condition`，所以分支条件在这一层看不到（那正是 D8/红线 3 要收敛的东西）。
    """
    nodes = []
    edges = []
    for node in definition.get("nodes") or []:
        key = str(node.get("key") or "")
        if not key:
            continue
        nodes.append(
            {
                "uid": key,
                "type_key": str(node.get("type_key") or ""),
                "reads": node.get("reads"),
                "writes": node.get("writes"),
            }
        )
        for prev in node.get("deps") or []:
            edges.append({"from": str(prev), "to": key, "condition": ""})
    return {"nodes": nodes, "edges": edges}


def _print(template: str, issues: list[Issue]) -> None:
    errors = [item for item in issues if item.level == "error"]
    warnings = [item for item in issues if item.level == "warning"]
    print(f"== {template}：{len(errors)} error / {len(warnings)} warning")
    for item in issues:
        print(f"  [{item.level}] {item}")
        if item.hint:
            print(f"          提示：{item.hint}")


def main() -> int:
    parser = argparse.ArgumentParser(description="对模板图做状态契约静态校验")
    parser.add_argument("--strict", action="store_true", help="有 error 就 exit 1（CI 用）")
    parser.add_argument("--list", action="store_true", help="打印每份模板的节点/边数")
    parser.add_argument(
        "--plan",
        default="",
        help="对一个已编译的计划做校验（模板视图看不到编译期注入的条件边）",
    )
    parser.add_argument(
        "--min-coverage",
        type=int,
        default=0,
        help="声明覆盖率下限（门 A 用这个口径：覆盖率只许升）",
    )
    args = parser.parse_args()

    types = _declarations()
    # 登记表里写了「有谁消费」的 key，即使图上没有节点读它也不算死写
    consumers = {entry.key for entry in REGISTRY.values() if entry.consumed_by}
    if args.plan:
        # 运行图才是真话：条件边在 ``plan_graph._shape()`` 里编译期注入，
        # 模板视图永远看不到它们（见 backlog P0-3 S5 的更正）。
        with session_scope() as session:
            plan = session.get(Plan, args.plan)
            if plan is None:
                print(f"[FAIL] 没有这个计划：{args.plan}")
                return 1
            document = graph_doc.load_document(session, plan)
        issues = check(document, types, consumers)
        _print(f"plan:{args.plan}（运行图）", issues)
        errors = [item for item in issues if item.level == "error"]
        if errors and args.strict:
            print("[FAIL] 运行时契约不过")
            return 1
        print(f"[PASS] 运行图检查完成：error {len(errors)} 条")
        return 0

    print("[说明] 模板视图：条件边在编译期由 plan_graph 注入，本视图的"
          " E-ROUTE-NOT-EXPORTED 只说明「模板没写分支」，不代表运行图缺分支；"
          "要看运行图请用 --plan PLAN_ID。")
    files = sorted(TEMPLATES.glob("*.json"))
    if not files:
        print(f"[FAIL] 没找到模板：{TEMPLATES}")
        return 1

    total_errors = 0
    for path in files:
        definition = json.loads(path.read_text(encoding="utf-8"))
        document = _document(definition)
        issues = check(document, types, consumers)
        if args.list:
            print(f"{path.name}: nodes={len(document['nodes'])} edges={len(document['edges'])}")
        _print(path.stem, issues)
        total_errors += len([item for item in issues if item.level == "error"])

    # 声明覆盖率本身也是事实：62 个类型没声明时，静态校验几乎什么都看不见
    declared = sum(1 for value in types.values() if value["reads"] or value["writes"])
    print(f"\n声明覆盖率：{declared}/{len(types)} 个类型带声明；error 合计 {total_errors} 条")
    if declared < args.min_coverage:
        print(f"[FAIL] 声明覆盖率 {declared} 低于下限 {args.min_coverage}")
        return 1
    if total_errors and args.strict:
        print("[FAIL] 静态契约不过")
        return 1
    print(
        f"[PASS] 声明覆盖率达标（{declared}/{len(types)} ≥ {args.min_coverage}）；"
        f"error 合计 {total_errors} 条，只报不拦（`--strict` 才拦）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
