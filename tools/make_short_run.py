# -*- coding: utf-8 -*-
"""开一条尽量短的 run（2 名参会者、1 名评审），用来快速打通 idea→…→delivery 的链路。

P2-2 之后不再有「建组会」接口：会议是 ``discussion`` 节点的行为，名单从运行级 ``config.rosters``
读。这里把名额压到最小，跑通的是同一条 run 流水线。

用法:
    .\\.venv\\Scripts\\python.exe tools\\make_short_run.py ["一句话需求"]
"""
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
    "template_key": "sdlc_v1",
    "config": {
        "rosters": {"participants": {"count": 2}, "reviewers": {"count": 1}},
        "params": {"rounds_max": 1},
    },
}
out = post("/runs", body)
run = out.get("run") or {}
print(json.dumps({"run_id": run.get("id"), "status": run.get("status")}, ensure_ascii=False))
