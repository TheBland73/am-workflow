# -*- coding: utf-8 -*-
"""轮询一条组会 run 的阶段推进，用来肉眼确认链路是否打通。

用法:
    .\\.venv\\Scripts\\python.exe tools\\pipeline_check.py <run_id> [--every 10] [--once]

只读接口，不写库。输出每段的 state / 节点状态 / 待处理门数量。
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
    detail = get(f"/group-meetings/{run_id}")
    run = detail["run"]
    gates = [g for g in detail.get("gates") or [] if g.get("status") == "open"]
    meeting = detail.get("meeting") or {}
    parts = [
        f"run={run_id} status={run['status']} stage={detail.get('stage')}",
        f"turns={meeting.get('turn_count', 0)} phase={meeting.get('phase') or '-'}",
        f"open_gates={len(gates)}",
        "-" * 62,
    ]
    for item in detail.get("stages") or []:
        parts.append(
            f"{item['key']:<12} {item['state']:<8} node={str(item.get('node_status') or '-'):<14} "
            f"owner={item.get('owner')} label={item.get('label')}"
        )
    for gate in gates:
        parts.append(f"  ! gate#{gate['id']} kind={gate.get('kind')} {gate.get('title') or ''}")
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
        except Exception as exc:  # noqa: BLE001 - 探针脚本，报出来就行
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
