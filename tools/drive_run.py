# -*- coding: utf-8 -*-
"""盯一条组会 run，把该人处理的门自动批掉（澄清答「按假设继续」，其余直接通过）。

用法:
    .\\.venv\\Scripts\\python.exe tools\\drive_run.py <run_id> [--minutes 25]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def call(path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"}, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return {"_error": exc.code, "_body": exc.read().decode("utf-8", "replace")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--minutes", type=int, default=25)
    args = ap.parse_args()
    run_id = args.run_id
    deadline = time.time() + args.minutes * 60
    seen: set[int] = set()
    last_stage = None
    last_signature = None

    while time.time() < deadline:
        detail = call(f"/group-meetings/{run_id}")
        if "_error" in detail:
            print("detail error", detail)
            time.sleep(10)
            continue
        stage = detail.get("stage")
        gates = detail.get("gates") or []
        open_gates = [g for g in gates if g.get("status") == "open"]
        turns = detail.get("turns") or []
        signature = (stage, len(turns), len(open_gates))
        stamp = time.strftime("%H:%M:%S")
        if signature != last_signature:
            print(f"[{stamp}] stage={stage} turns={len(turns)} open={len(open_gates)}")
            for node in detail.get("stages") or []:
                if node.get("state") != "pending":
                    print(f"    {node['key']:<12} {node['state']:<8} {node.get('label','')}")
            last_signature = signature
            last_stage = stage

        for gate in open_gates:
            gid = gate.get("id")
            kind = gate.get("kind") or "work"
            if gid in seen:
                continue
            seen.add(gid)
            if kind == "clarify":
                res = call(f"/gates/{gid}/approve", "POST", {"feedback": "", "data": {"answers": []}, "decided_by": "user"})
            else:
                res = call(f"/gates/{gid}/delegate", "POST")
                if "_error" in res:
                    res = call(f"/gates/{gid}/approve", "POST", {"feedback": "", "data": {}, "decided_by": "user"})
            print(f"[{stamp}] gate#{gid} kind={kind} -> {res}")

        if detail.get("stage") in ("done",) or detail.get("run", {}).get("status") in ("finished", "failed"):
            print("run finished:", detail.get("run", {}).get("status"), "stage", detail.get("stage"))
            break
        time.sleep(10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
