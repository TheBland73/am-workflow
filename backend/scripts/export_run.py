"""导出一次运行的 git bundle（工作区仓库的完整快照）。

用法（在 backend 目录）：
    ..\\.venv\\Scripts\\python.exe scripts\\export_run.py <run_id>
    ..\\.venv\\Scripts\\python.exe scripts\\export_run.py <run_id> --out D:\\tmp\\run.bundle

不起服务：直接调 ``app.engine.workspace_git.export_bundle``。数据目录与库路径沿用后端
同一套配置（``AM_DATA_DIR`` / ``AM_RUNS_DIR`` / ``AM_DATABASE_URL``），因此必须在与后端
一致的环境里执行。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 直接 python scripts\export_run.py 时 sys.path[0] 是 scripts/，要让 `import app` 生效。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import init_db
from app.engine.runners.base import NodeFailureError
from app.engine.workspace_git import export_bundle


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="导出一次运行的工作区 git bundle")
    parser.add_argument("run_id", help="运行 id（runs 目录下的目录名）")
    parser.add_argument(
        "--out", type=Path, default=None,
        help="bundle 输出路径；默认 runs/<run_id>/export.bundle",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # 存储根目录存在 app_settings 表里：先建表/补列，再解析 runs/<run_id>/workspace 路径。
    init_db()
    try:
        target = export_bundle(args.run_id, args.out)
    except NodeFailureError as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    size = target.stat().st_size
    print(f"bundle: {target}")
    print(f"大小: {size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
