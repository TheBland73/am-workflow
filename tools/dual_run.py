"""双跑对账 CLI：同一张图交给两个内核，打印差异并按结果退出。"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _src in (ROOT / "packages/py/harness/src", ROOT / "packages/py/contracts/src"):
    if str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

from am_contracts import HarnessError, NodeResult, NodeStatus  # noqa: E402
from am_harness.dual_run import DualRunReport, dual_run  # noqa: E402


async def _stub(node: Mapping[str, Any]) -> NodeResult:
    uid = str(node.get("uid") or node.get("node_key") or "node")
    kind = str(node.get("type_key") or node.get("type") or "artifact")
    return NodeResult(
        status=NodeStatus.DONE, summary=f"{uid} ok", artifact_kind=kind, tokens=len(uid) + 1
    )


def _safe_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None) is not None:
            with contextlib.suppress(AttributeError, OSError, TypeError, ValueError):
                stream.reconfigure(encoding="utf-8", errors="replace")


def _load(args: argparse.Namespace) -> dict[str, Any]:
    if args.spec:
        return json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
    backend = str(ROOT / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from sqlalchemy.exc import SQLAlchemyError  # noqa: PLC0415

    from app.db.base import session_scope  # noqa: PLC0415
    from app.engine.run_spec import RunSpecError, build_run_spec  # noqa: PLC0415

    try:
        with session_scope() as session:
            return build_run_spec(session, args.run)
    except RunSpecError as exc:
        print(f"dual-run: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except SQLAlchemyError as exc:
        print(f"dual-run: 数据库不可用：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _report_dict(report: DualRunReport) -> dict[str, Any]:
    return {
        "ok": report.ok,
        "same_order": report.same_order,
        "missing": list(report.missing),
        "extra": list(report.extra),
        "result_diffs": [list(item) for item in report.result_diffs],
        "per_node": list(report.per_node),
        "digest_legacy": report.digest_legacy,
        "digest_langgraph": report.digest_langgraph,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同跑一张图，对账两个执行内核")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--spec", help="run spec JSON 文件")
    source.add_argument("--run", help="run_id（走 build_run_spec）")
    parser.add_argument("--json", action="store_true", help="输出机读 JSON")
    args = parser.parse_args(argv)
    _safe_console()
    try:
        report = asyncio.run(dual_run(_load(args), _stub))
    except (HarnessError, OSError, ValueError) as exc:
        print(f"dual-run: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(_report_dict(report), ensure_ascii=False, indent=2))
    else:
        print(report.summary())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
