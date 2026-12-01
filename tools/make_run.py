# -*- coding: utf-8 -*-
"""用 UTF-8 安全的方式开一条组会 run（PowerShell 内联中文 body 会变问号）。

用法:
    .\\.venv\\Scripts\\python.exe tools\\make_run.py "做一个简单的记账小程序" [--level L1]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def post(path: str, body: dict) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("idea")
    ap.add_argument("--level", default="L1")
    ap.add_argument("--members", default="architect,ux,qa,dev")
    ap.add_argument("--rounds", type=int, default=2)
    args = ap.parse_args()

    body = {
        "idea": args.idea,
        "level": args.level,
        "members": [m.strip() for m in args.members.split(",") if m.strip()],
        "params": {
            "rounds_max": args.rounds,
            "closure_rule": "no_objection",
            "reviewers_min": 2,
            "reviewers_max": 3,
        },
    }
    out = post("/group-meetings", body)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
