"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

import se


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")
    replay = commands.add_parser("replay", help="精确重放指定 run 的票（Issue #145）")
    replay.add_argument("run_id")
    replay.add_argument("--ticket", required=True)
    replay.add_argument("--attempt", type=int)
    replay.add_argument("--runs-dir")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run`` / ``se replay`` in-process and print JSON / the run-id."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea)
        print(run_dir.name)
        return 0
    if args.command == "replay":
        try:
            result = se.replay_ticket(
                args.run_id, args.ticket, attempt=args.attempt, runs_dir=args.runs_dir
            )
        except se.ReplayError as error:
            error_body = {"code": error.code, "message": error.message, "details": error.details}
            print(json.dumps({"ok": False, "error": error_body}, ensure_ascii=False))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0
    return 2


__all__ = ["main"]
