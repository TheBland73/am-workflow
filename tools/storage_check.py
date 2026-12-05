"""存储目录功能的端到端自检（只读）。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.load(resp)


storage = get("/storage")
print("root      :", storage["root"])
print("default   :", storage["default_root"], "| writable:", storage["writable"])
print("runs      :", len(storage["runs"]), "| layout:", storage["layout"])

# 不写死 run_id：存储根里有什么就查什么，免得数据一清就 404。
for item in storage["runs"][:2]:
    run_id = item["run_id"]
    try:
        info = get(f"/group-meetings/{run_id}/storage")
    except Exception as exc:
        print(run_id, "读不到:", exc)
        continue
    print(f"\n[{run_id}]", info["dir"])
    print("  records  :", [f["name"] for f in info["records"]])
    print("  artifacts:", [f["name"] for f in info["artifacts"]])
    print("  bytes    :", info["bytes"])
