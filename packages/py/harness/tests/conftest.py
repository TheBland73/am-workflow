"""测试统一从当前工作树的 src 导入 am_harness，避开主工作树的 editable 安装。"""
from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
