"""AM_MAX_REWORK_ROUNDS 作为返工轮数上限的回归用例。

端到端行为（轮次用尽转人工）已由 `tests/test_review.py` 与 `tests/test_review_protocol.py`
覆盖；这里只钉住"上限接在哪、怎么算"这一层。
"""

from __future__ import annotations

import pathlib

from app.config import settings
from app.engine.orchestrator import failures as failures_mod
from app.engine.orchestrator.failures import _round_ceiling


def test_ceiling_caps_configured_rounds(monkeypatch) -> None:
    monkeypatch.setattr(settings, "max_rework_rounds", 3)
    assert _round_ceiling(5) == 3
    assert _round_ceiling(2) == 2
    assert _round_ceiling(0) == 1


def test_ceiling_is_read_at_call_time(monkeypatch) -> None:
    monkeypatch.setattr(settings, "max_rework_rounds", 1)
    assert _round_ceiling(3) == 1
    monkeypatch.setattr(settings, "max_rework_rounds", 9)
    assert _round_ceiling(3) == 3


def test_ceiling_defaults_come_from_env(monkeypatch) -> None:
    from app.config import Settings

    monkeypatch.setenv("AM_MAX_REWORK_ROUNDS", "5")
    assert Settings().max_rework_rounds == 5


def test_all_reroute_paths_go_through_the_ceiling() -> None:
    source = pathlib.Path(failures_mod.__file__).read_text(encoding="utf-8")
    assert source.count("_round_ceiling(") == 5  # 定义 1 处 + 调用 4 处
    assert 'int(config.get("max_rounds") or 3)' in source
    assert source.count('int(config.get("max_rounds") or 2)') == 2
