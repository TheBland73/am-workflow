"""组会 API 的公共底座：router、模板键、默认检查点与事件上限。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

router = APIRouter(tags=["group-meetings"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


GROUP_TEMPLATE_KEY = "group_meeting"


LIST_TEMPLATE_KEYS = (GROUP_TEMPLATE_KEY, "sdlc_v1")


#: 等级预设（``definition["automation_levels"]``）读不到时的兜底，只作占位。
#: 这里不能再硬写 proposal/review：``automation.checkpoints`` 的语义是「显式覆盖」，
#: 写死一份等于把等级预设整个盖掉 —— L1 的 review=human、L3 的 proposal=auto
#: 曾经就是这样失效的。空表表示「判定者完全交给 automation.level 的预设」。
DEFAULT_CHECKPOINTS: dict[str, str] = {}


EVENT_LIMIT = 30
