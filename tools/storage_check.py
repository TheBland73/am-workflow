"""存储目录功能的端到端自检（只读）。

P2-2 之后没有「一条 run 的 storage」接口：全局清单看 ``GET /storage``，单条 run 的产物看
``GET /runs/{run_id}/artifacts``。
"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.load(resp)


storage = get("/storage")
print("root      :", storage.get("root"))
print("default   :", storage.get("default_root"), "| writable:", storage.get("writable"))
print("runs      :", len(storage.get("runs") or []), "| layout:", storage.get("layout"))

# 不写死 run_id：存储根里有什么就查什么，免得数据一清就 404。
for item in (storage.get("runs") or [])[:2]:
    run_id = item.get("run_id")
    print(f"\n[{run_id}]", item.get("dir") or item.get("path") or "")
    try:
        listing = get(f"/runs/{run_id}/artifacts")
    except Exception as exc:
        print("  读不到:", exc)
        continue
    items = listing.get("items") if isinstance(listing, dict) else listing
    for row in items or []:
        print("  artifact :", row.get("kind"), row.get("name") or row.get("path"),
              row.get("size"), "bytes")
