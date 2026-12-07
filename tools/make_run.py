# -*- coding: utf-8 -*-
"""用 UTF-8 安全的方式开一条 run（PowerShell 内联中文 body 会变问号）。

P2-2 之后「组会」不再是产品面：建 run 走 ``POST /runs``，参数只有模板、预算与运行级配置
（``automation`` / ``params`` / ``rosters``）。会议由 ``discussion`` 节点在运行中自己开。

用法:
    .\\.venv\\Scripts\\python.exe tools\\make_run.py "做一个简单的记账小程序"
    .\\.venv\\Scripts\\python.exe tools\\make_run.py "…" --template sdlc_v1 --config '{"rosters": {"participants": {"count": 2}}}'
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
    ap.add_argument("--template", default="sdlc_v1")
    ap.add_argument("--budget", type=int, default=None)
    ap.add_argument("--config", default="{}", help="运行级配置 JSON：automation/params/rosters")
    args = ap.parse_args()

    body = {
        "idea": args.idea,
        "template_key": args.template,
        "budget_tokens": args.budget,
        "config": json.loads(args.config),
    }
    out = post("/runs", body)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
