"""存储目录功能的端到端自检（只读 + 导出一次）。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:8099/api"


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.load(resp)


def post(path: str):
    req = urllib.request.Request(BASE + path, data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


storage = get("/storage")
print("root      :", storage["root"])
print("default   :", storage["default_root"], "| writable:", storage["writable"])
print("runs      :", len(storage["runs"]), "| layout:", storage["layout"])

for run_id in ("41c7794e9660", "7594d5fd400c"):
    try:
        info = get(f"/group-meetings/{run_id}/storage")
    except Exception as exc:  # noqa: BLE001
        print(run_id, "读不到:", exc)
        continue
    print(f"\n[{run_id}]", info["dir"])
    print("  records  :", [item["name"] for item in info["records"]])
    print("  artifacts:", [item["name"] for item in info["artifacts"]])
    print("  bytes    :", info["bytes"])

exported = post("/group-meetings/41c7794e9660/records/export")
print("\nexport    :", len(exported["records"]), "个记录文件")
readme = get("/group-meetings/41c7794e9660/records/README.md")
print("README 前 5 行:")
for line in readme["content"].splitlines()[:5]:
    print("   ", line)
