"""把旧库迁移到当前 schema 版本（P1-4 起补列不再发生在启动路径）。

用法（在 ``backend/`` 下）：

    ..\\.venv\\Scripts\\python.exe scripts\\migrate_legacy_schema.py
    ..\\.venv\\Scripts\\python.exe scripts\\migrate_legacy_schema.py --db D:\\path\\to\\app.db

退出码：0 = 已是最新或本次迁移成功；1 = 迁移失败（异常原样打印）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import models  # noqa: E402,F401  确保 metadata 注册齐全
from app.db.migrate_legacy import SCHEMA_VERSION, applied_versions, apply  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="对旧库做一次性、带版本号的迁移")
    parser.add_argument("--db", default=None, help="sqlite 文件路径；缺省用 settings.db_url")
    args = parser.parse_args()

    if args.db:
        path = Path(args.db).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path.as_posix()}"
    else:
        settings.ensure_dirs()
        url = settings.db_url

    engine = create_engine(url, future=True)
    try:
        before = applied_versions(engine)
        ran = apply(engine)
    finally:
        engine.dispose()

    print(f"[migrate] 目标版本 {SCHEMA_VERSION}；执行前已登记 {sorted(before) or '[]'}")
    if ran == 0:
        print("[migrate] 已是最新，无需迁移（可重入空操作）。")
    else:
        print(f"[migrate] 已执行 {ran} 条迁移并登记版本 {SCHEMA_VERSION}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
