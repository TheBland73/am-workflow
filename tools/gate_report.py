# -*- coding: utf-8 -*-
"""看某条 run 的门里到底写了什么（payload/feedback），并按节点聚合。"""
from __future__ import annotations

import argparse
import io
import json
import sqlite3
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ap = argparse.ArgumentParser()
ap.add_argument("run_id")
args = ap.parse_args()
con = sqlite3.connect("data/am.db")
cols = [row[1] for row in con.execute("PRAGMA table_info(gates)")]
print("gate columns:", cols)
rows = list(
    con.execute(
        "select id, node_id, kind, status, coalesce(feedback,''), coalesce(payload_json,'{}') "
        "from gates where run_id=? order by id",
        (args.run_id,),
    )
)
for gid, node_id, kind, status, feedback, payload in rows:
    try:
        parsed = json.loads(payload)
    except Exception:
        parsed = payload
    text = json.dumps(parsed, ensure_ascii=False)[:220] if not isinstance(parsed, str) else parsed[:220]
    print(f"#{gid} node={node_id} kind={kind} {status}\n   feedback={feedback[:200]}\n   payload={text}")
