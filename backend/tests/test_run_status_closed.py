"""Run 状态集封闭：`RUN_STATUSES` 恰七元，api 层不得出现集合外的 run 状态。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from app.engine.analytics import RUN_STATUSES

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"

EXPECTED = ("created", "running", "paused", "waiting_human", "finished", "failed", "stopped")


def load_convention_check():
    spec = importlib.util.spec_from_file_location(
        "convention_check_under_test", TOOLS / "convention_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 在 `from __future__ import annotations` 下会回查 sys.modules。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_run_status_set_is_closed() -> None:
    assert RUN_STATUSES == EXPECTED
    result = load_convention_check().g2_status(REPO_ROOT)
    assert result.ok, "\n".join(result.problems)
