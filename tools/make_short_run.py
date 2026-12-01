# -*- coding: utf-8 -*-
"""开一条尽量短的 L1 组会（2 人、1 轮），用来快速打通 idea→…→delivery 的链路。"""
from __future__ import annotations

import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def post(path: str, body: dict) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print("HTTP", exc.code, exc.read().decode("utf-8", "replace"))
        raise


idea = sys.argv[1] if len(sys.argv) > 1 else (
    "做一个命令行小工具：读一个目录里的 .md 文件，统计每个文件的字数和一级标题，"
    "输出一张按字数排序的表格，支持 --top N 只看前 N 个。"
)

body = {
    "idea": idea,
    "level": "L1",
    "members": [{"role_key": "architect"}, {"role_key": "dev"}],
    "params": {
        "rounds_max": 1,
        "closure_rule": "facilitator_rules",
        "reviewers_min": 1,
        "reviewers_max": 2,
    },
}
out = post("/group-meetings", body)
print(json.dumps({k: out.get(k) for k in ("run_id", "status", "stage", "meeting_id")}, ensure_ascii=False))
