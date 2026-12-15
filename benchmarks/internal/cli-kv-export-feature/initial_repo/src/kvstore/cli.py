"""Key-value store CLI supporting set and get."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path


def load_store(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in data.items()}


def save_store(path: Path, store: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kvstore")
    parser.add_argument("--store", required=True)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_set = sub.add_parser("set")
    p_set.add_argument("key")
    p_set.add_argument("value")
    p_get = sub.add_parser("get")
    p_get.add_argument("key")
    args = parser.parse_args(argv)

    path = Path(args.store)
    store = load_store(path)
    if args.cmd == "set":
        store[args.key] = args.value
        save_store(path, store)
        print(args.key)
        return 0
    if args.key not in store:
        return 1
    print(store[args.key])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
