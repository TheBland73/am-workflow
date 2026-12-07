# -*- coding: utf-8 -*-
"""盯一条 run，把该人处理的门自动批掉（澄清答「按假设继续」，其余交给系统裁决）。

用法:
    .\\.venv\\Scripts\\python.exe tools\\drive_run.py <run_id> [--minutes 25] [--every 10]

P2-2 之后没有「组会详情」接口：进度看 ``GET /runs/{run_id}``（节点状态 + 门列表），
门的动作走 ``POST /gates/{id}/{approve,delegate}``。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8099/api"

TERMINAL_RUN_STATUS = ("finished", "failed", "stopped")


def call(path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:400]
        return {"_error": exc.code, "_body": body}
    except Exception as exc:
        return {"_error": str(exc)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--minutes", type=int, default=25)
    ap.add_argument("--every", type=int, default=10)
    args = ap.parse_args()
    run_id = args.run_id
    deadline = time.time() + args.minutes * 60
    seen: set[int] = set()
    last_signature = None

    while time.time() < deadline:
        detail = call(f"/runs/{run_id}")
        if "_error" in detail:
            print("detail error", detail)
            time.sleep(args.every)
            continue
        run = detail.get("run") or {}
        nodes = detail.get("nodes") or []
        gates = detail.get("gates") or []
        open_gates = [g for g in gates if g.get("status") in (None, "open")]
        done = sum(1 for n in nodes if n.get("status") in {"done", "skipped"})
        signature = (run.get("status"), done, len(open_gates))
        stamp = time.strftime("%H:%M:%S")
        if signature != last_signature:
            print(f"[{stamp}] status={run.get('status')} nodes={done}/{len(nodes)} "
                  f"open={len(open_gates)} tokens={(detail.get('usage') or {}).get('total')}")
            for node in nodes:
                if node.get("status") not in ("pending", None):
                    print(f"    {node.get('node_key', '?'):<12} {node.get('status', ''):<10} "
                          f"phase={node.get('phase') or '-'}")
            last_signature = signature

        for gate in open_gates:
            gid = gate.get("id")
            kind = gate.get("kind") or "work"
            if gid in seen:
                continue
            seen.add(gid)
            if kind == "clarify":
                res = call(f"/gates/{gid}/approve", "POST",
                           {"feedback": "", "data": {"answers": []}, "decided_by": "user"})
            else:
                res = call(f"/gates/{gid}/delegate", "POST", {})
                if "_error" in res:
                    res = call(f"/gates/{gid}/approve", "POST",
                               {"feedback": "", "data": {}, "decided_by": "user"})
            print(f"[{stamp}] gate#{gid} kind={kind} -> {res}")

        if run.get("status") in TERMINAL_RUN_STATUS:
            print("run finished:", run.get("status"))
            break
        time.sleep(args.every)
    return 0


if __name__ == "__main__":
    sys.exit(main())
