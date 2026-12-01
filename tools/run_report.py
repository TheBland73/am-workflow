# -*- coding: utf-8 -*-
"""回看某条 run 的所有门与节点状态（列名自适应，别猜 schema）。"""
from __future__ import annotations

import argparse
import io
import sqlite3
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ap = argparse.ArgumentParser()
ap.add_argument("run_id")
args = ap.parse_args()
con = sqlite3.connect("data/am.db")


def dump(table: str, where: str, only: list[str]) -> None:
    cols = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
    keep = [c for c in only if c in cols]
    print(f"— {table} —")
    for row in con.execute(
        f"select {', '.join(keep)} from {table} where {where} order by id", (args.run_id,)
    ):
        record = dict(zip(keep, row))
        print("  " + " | ".join(f"{k}={str(v)[:110]}" for k, v in record.items()))


dump("nodes", "run_id=?", ["key", "node_key", "status", "kind", "attempt", "extra_json", "last_error"])
dump("gates", "run_id=?", ["id", "kind", "status", "node_id", "feedback", "decided_by"])
dump("artifacts", "run_id=?", ["kind", "version", "status", "path"])
