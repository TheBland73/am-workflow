"""组会 API 的公共底座：router、模板键、默认检查点与事件上限。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

router = APIRouter(tags=["group-meetings"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


GROUP_TEMPLATE_KEY = "group_meeting"


LIST_TEMPLATE_KEYS = (GROUP_TEMPLATE_KEY, "sdlc_v1")


DEFAULT_CHECKPOINTS = {"proposal": "human", "review": "auto"}


EVENT_LIMIT = 30
