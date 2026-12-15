"""CLI entry point for filtering ISO-8601 log files."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def filter_lines(
    lines: Sequence[str], *, level: str | None = None, since: datetime | None = None
) -> list[str]:
    """Return matching log lines."""
    matched: list[str] = []
    want_level = level.upper() if level is not None else None
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) < 3:
            continue
        ts = parse_timestamp(parts[0])
        entry_level = parts[1].upper()
        if want_level is not None and entry_level != want_level:
            continue
        if since is not None and ts < since:
            continue
        matched.append(line)
    return matched


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="logfilter")
    parser.add_argument("logfile")
    parser.add_argument("--level")
    parser.add_argument("--since")
    args = parser.parse_args(argv)
    since_dt: datetime | None = None
    if args.since:
        try:
            since_dt = parse_timestamp(args.since)
        except ValueError as exc:
            print(f"invalid --since timestamp: {exc}", file=sys.stderr)
            return 2
    lines = Path(args.logfile).read_text(encoding="utf-8").splitlines()
    for line in filter_lines(lines, level=args.level, since=since_dt):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
