"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import se
from ..runtime import HarnessError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run --idea <text>`` in-process and print the new run-id."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        try:
            run_dir = se.run(args.idea, wait_for_control=True)
        except HarnessError as error:
            # #153: missing / incompatible harness fails before the run exists;
            # print one clear line instead of a traceback.
            print(f"错误：{error}", file=sys.stderr)
            return 1
        print(run_dir.name)
        return 0
    return 2


__all__ = ["main"]
