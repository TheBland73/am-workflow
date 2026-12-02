#!/usr/bin/env python3
"""把一次运行导成 ``RunSpec`` 声明（换芯交接面 / 双跑对账输入）。

只读：打开库拿一个 session，调 ``app.engine.run_spec.build_run_spec``，不写任何东西。

用法::

    python tools/run_spec_dump.py --run 01ABC
    python tools/run_spec_dump.py --run 01ABC --json
    python tools/run_spec_dump.py --run 01ABC --out .work/run-spec.json

``--json`` 输出可直接喂给对比脚本；不带时打印人读摘要（节点/边/分层/指纹）。
运行不存在或没有节点时 exit 2——这类是调用方给错了 id，不是"报告"。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db.base import session_scope  # noqa: E402
from app.engine.run_spec import RunSpecError, build_run_spec  # noqa: E402


def _safe_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _summary(spec: dict[str, Any]) -> str:
    graph = spec["graph"]
    lines = [
        f"run_id           {spec['run_id']}",
        f"template_key     {graph['template_key']}",
        f"definition_hash  {graph['definition_hash']}",
        f"nodes            {len(graph['nodes'])}",
        f"edges            {len(graph['edges'])}",
        f"phases           {len(graph['phases'])}",
        f"params           {json.dumps(spec['params'], ensure_ascii=False, sort_keys=True)}",
        f"budget_tokens    {spec['budget_tokens']}",
        "",
    ]
    for phase in graph["phases"]:
        lines.append(f"  phase {phase['index']:>2}  {', '.join(phase['nodes'])}")
    kinds: dict[str, int] = {}
    for edge in graph["edges"]:
        kinds[edge["kind"]] = kinds.get(edge["kind"], 0) + 1
    if kinds:
        lines.append("")
        lines.append("  edge kinds   " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    parser = argparse.ArgumentParser(description="导出运行声明（RunSpec）")
    parser.add_argument("--run", required=True, help="run_id")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    parser.add_argument("--out", help="把 JSON 写到这个路径（可与 --json 同时用）")
    args = parser.parse_args(argv)

    try:
        with session_scope() as session:
            spec = build_run_spec(session, args.run)
    except RunSpecError as exc:
        print(f"[run-spec] {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload + "\n", encoding="utf-8")
        print(f"[run-spec] 已写入 {out}")
    if args.json or not args.out:
        print(payload if args.json else _summary(spec))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
