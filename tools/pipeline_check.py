# -*- coding: utf-8 -*-
"""轮询一条 run 的节点推进，用来肉眼确认链路是否打通。

读的是 ``GET /runs/{run_id}``：组会视角的 ``stage`` 已随 P2-2 取消，改成看节点状态与待处理门。

用法:
    .\\.venv\\Scripts\\python.exe tools\\pipeline_check.py <run_id> [--every 10] [--once]

只读接口，不写库。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def snapshot(run_id: str) -> str:
    detail = get(f"/runs/{run_id}")
    run = detail["run"]
    nodes = detail.get("nodes") or []
    gates = [g for g in detail.get("gates") or [] if g.get("status") == "open"]
    usage = detail.get("usage") or {}
    parts = [
        f"run={run_id} status={run.get('status')} "
        f"nodes={run.get('nodes_done')}/{run.get('nodes_total')} "
        f"tokens={usage.get('total')}/{usage.get('budget')}",
        f"open_gates={len(gates)}",
        "-" * 70,
    ]
    for node in nodes:
        attempt = node.get("attempt") or {}
        error = (attempt.get("error") or "").strip().splitlines()
        parts.append(
            f"{node.get('node_key', '?'):<12} {node.get('status', ''):<10} "
            f"phase={str(node.get('phase') or '-'):<10} tries={node.get('attempts', 0)} "
            f"{error[0][:40] if error else ''}"
        )
    for gate in gates:
        parts.append(f"  ! gate#{gate.get('id')} kind={gate.get('kind')} {gate.get('title') or ''}")
    return "\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--every", type=int, default=15)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    last = None
    while True:
        try:
            text = snapshot(args.run_id)
        except Exception as exc:
            print(f"[{time.strftime('%H:%M:%S')}] 读取失败: {exc}", flush=True)
        else:
            if text != last:
                print(f"[{time.strftime('%H:%M:%S')}]\n{text}\n", flush=True)
                last = text
        if args.once:
            return 0
        time.sleep(args.every)


if __name__ == "__main__":
    sys.exit(main())
