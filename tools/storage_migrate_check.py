"""验证切换存储根目录 + 搬迁（最后一定搬回默认位置）。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:8099/api"
TARGET = r"D:\Project\SoftwareProj\TeamWk\am-store-live"


def call(path: str, body: dict | None = None, method: str = "GET"):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


before = call("/storage")
print("before :", before["root"], "| runs", len(before["runs"]))

moved = call("/storage", {"root": TARGET, "migrate": True}, "PUT")
print("switch :", moved["root"], "| runs", len(moved["runs"]), "| writable", moved["writable"])

listing = call("/storage")
print("at new :", listing["root"], "| runs", len(listing["runs"]),
      "| bytes", sum(item["bytes"] for item in listing["runs"]))

back = call("/storage", {"root": before["default_root"], "migrate": True}, "PUT")
print("back   :", back["root"], "| runs", len(back["runs"]), "| writable", back["writable"])

final = call("/storage")
print("final  :", final["root"], "| runs", len(final["runs"]),
      "| bytes", sum(item["bytes"] for item in final["runs"]))
assert final["root"] == before["root"], "没回到默认目录"
assert len(final["runs"]) == len(before["runs"]), "run 数量对不上"
print("OK: 搬迁往返后 run 数量与位置都回来了")
