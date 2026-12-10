#!/usr/bin/env python3
"""OpenAPI 路径快照守卫：锁住「对外有哪些路径 + 方法」，不锁 schema。

用法：
    python tools/openapi_snapshot.py --write   # 重新生成 specs/openapi.json
    python tools/openapi_snapshot.py --check   # 与快照比对，不一致 exit 1

只比较路径与 HTTP 方法：schema 会随 docstring / 模型注释变动，天天变红没有意义。
快照结构（键排序、UTF-8 无 BOM、缩进 2）：

    {"paths": {"/api/foo": ["get", "post"]}, "path_count": 1}

退出码：
    0  快照已写入 / 与快照一致
    1  快照缺失、JSON 损坏或与当前应用不一致
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SNAPSHOT = ROOT / "specs" / "openapi.json"

HTTP_METHODS = {
    "get", "put", "post", "delete", "options", "head", "patch", "trace",
}


def load_app_snapshot() -> dict:
    """在 backend/ 下 import app，把 openapi() 压成路径 + 方法。"""
    if not (BACKEND / "app" / "main.py").is_file():
        raise SystemExit(f"[openapi] 找不到 {BACKEND / 'app' / 'main.py'}")

    # FastAPI 应用可能按 cwd 读取配置 / 相对路径，先切到 backend 再 import。
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    from app.main import app  # noqa: PLC0415  (必须在 chdir 之后)

    spec = app.openapi()
    paths: dict[str, list[str]] = {}
    for raw_path, operations in spec.get("paths", {}).items():
        methods = sorted(
            key.lower() for key in operations if key.lower() in HTTP_METHODS
        )
        paths[raw_path] = methods
    return {
        "paths": {p: paths[p] for p in sorted(paths)},
        "path_count": len(paths),
    }


def dump_snapshot(snapshot: dict) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_snapshot(snapshot: dict) -> None:
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    with SNAPSHOT.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(dump_snapshot(snapshot))
    print(f"[openapi] 已写入 {SNAPSHOT.relative_to(ROOT).as_posix()}"
          f"（{snapshot['path_count']} 条 path）")


def read_snapshot() -> dict:
    if not SNAPSHOT.is_file():
        print(f"[openapi] 快照不存在：{SNAPSHOT.relative_to(ROOT).as_posix()}；"
              f"先运行 --write", file=sys.stderr)
        raise SystemExit(1)
    try:
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[openapi] 快照无法解析：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    if not isinstance(data, dict) or not isinstance(data.get("paths"), dict):
        print("[openapi] 快照缺少 paths 对象", file=sys.stderr)
        raise SystemExit(1)
    normalized: dict[str, list[str]] = {}
    for path, methods in data["paths"].items():
        if not isinstance(methods, list):
            print(f"[openapi] {path} 的方法不是数组", file=sys.stderr)
            raise SystemExit(1)
        normalized[path] = sorted(str(m).lower() for m in methods)
    if data.get("path_count") != len(normalized):
        print(
            f"[openapi] 快照 path_count={data.get('path_count')!r} 与实际 "
            f"{len(normalized)} 条 path 不符；先运行 --write",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return {
        "paths": {p: normalized[p] for p in sorted(normalized)},
        "path_count": len(normalized),
    }


def diff_snapshots(expected: dict, actual: dict) -> list[str]:
    """返回人类可读差异；空列表表示一致。守卫自测直接调这个函数。"""
    problems: list[str] = []
    exp_paths, act_paths = expected["paths"], actual["paths"]

    removed = sorted(set(exp_paths) - set(act_paths))
    added = sorted(set(act_paths) - set(exp_paths))
    for path in removed:
        problems.append(f"  - 删除路径 {path}  [{', '.join(exp_paths[path])}]")
    for path in added:
        problems.append(f"  + 新增路径 {path}  [{', '.join(act_paths[path])}]")

    for path in sorted(set(exp_paths) & set(act_paths)):
        old, new = set(exp_paths[path]), set(act_paths[path])
        for method in sorted(old - new):
            problems.append(f"  - {path} 删除方法 {method}")
        for method in sorted(new - old):
            problems.append(f"  + {path} 新增方法 {method}")
    return problems


def check_snapshot(snapshot: dict) -> int:
    expected = read_snapshot()
    problems = diff_snapshots(expected, snapshot)
    if problems:
        print(f"[openapi] 不一致：快照 {expected['path_count']} 条 / 当前 "
              f"{snapshot['path_count']} 条 path")
        for line in problems:
            print(line)
        print("[openapi] 若变更是有意的，运行 --write 并提交 specs/openapi.json。")
        return 1
    print(f"[openapi] 一致：{snapshot['path_count']} 条 path，"
          f"方法与快照完全匹配。")
    return 0


def configure_root(root: Path) -> None:
    """把模块级 ROOT / BACKEND / SNAPSHOT 指向指定仓库根。"""
    global ROOT, BACKEND, SNAPSHOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    BACKEND = ROOT / "backend"
    SNAPSHOT = ROOT / "specs" / "openapi.json"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="OpenAPI 路径与方法快照（不比较 schema）",
        epilog="退出码：0 = 一致 / 已写入；1 = 不一致或快照不可用。",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="生成 specs/openapi.json")
    mode.add_argument("--check", action="store_true", help="比对快照，不一致 exit 1")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    snapshot = load_app_snapshot()
    if args.write:
        write_snapshot(snapshot)
        return 0
    return check_snapshot(snapshot)


if __name__ == "__main__":
    sys.exit(main())
