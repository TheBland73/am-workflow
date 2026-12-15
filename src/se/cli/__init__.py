"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

import se
from se.config import load_config
from se.contracts import check_rules


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")
    rules_command = commands.add_parser(
        "check-rules", help="校验项目按需启用的 A1–A7 / B1–B5 规矩文件（D-105）"
    )
    rules_command.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
    rules_command.add_argument("--config", default=None, help="显式 se.toml 配置路径")
    rules_command.add_argument("--json", action="store_true", help="输出结构化 JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch ``se`` subcommands (``run``, ``check-rules``)."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea)
        print(run_dir.name)
        return 0
    if args.command == "check-rules":
        config = load_config(args.config) if args.config is not None else None
        result = check_rules(args.root, config=config)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False))
        elif result.ok:
            print(f"OK checked={len(result.checked)} skipped={len(result.skipped)}")
        else:
            for issue in result.errors:
                print(f"{issue.file}:{issue.path} [{issue.rule}] {issue.message}")
        return 0 if result.ok else 1
    return 2


__all__ = ["main"]
