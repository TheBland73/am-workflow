"""席位预览面：建会之前先看四席够不够人。

与 create.py 的区别只有三点：不校验建会语义、不落库、不 create_run。
推演本身全部交给 engine/seats.py（唯一真源），这里只做请求体复用与响应建模。
"""

from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.engine.seats import build_seat_plan, explain, seat_gaps, summary
from app.engine.templates import workflow_definition

from .common import GROUP_TEMPLATE_KEY, router
from .create import _build_config
from .models import GroupMeetingIn


class SeatGapOut(BaseModel):
    """一处席位缺口：这一席要几人、现有几人、建议补谁。"""

    seat: str
    need: int
    have: int
    fix: list[str] = Field(default_factory=list)


class DiscussionSeatOut(BaseModel):
    """讨论席：下限与已入选成员。"""

    min: int
    members: list[str] = Field(default_factory=list)


class ReviewSeatOut(BaseModel):
    """评审席：下限、成员，以及来源（planned / inherited / empty）。"""

    min: int
    members: list[str] = Field(default_factory=list)
    source: str


class ConfirmSeatOut(BaseModel):
    """确认环节的三个角色位；缺人时为 None。"""

    chair: str | None = None
    checker: str | None = None
    quality: str | None = None


class SeatPlanOut(BaseModel):
    """engine/seats.py 产出的席位契约，字段与 ``build_seat_plan`` 一一对应。"""

    version: int
    discussion: DiscussionSeatOut
    review: ReviewSeatOut
    confirm: ConfirmSeatOut
    gaps: list[SeatGapOut] = Field(default_factory=list)


class SeatCardOut(BaseModel):
    """前端四格卡片：这一席现有几人、需要几人、够不够、都是谁。"""

    seat: str
    label: str
    have: int
    need: int
    ok: bool
    members: list[str] = Field(default_factory=list)


class SeatPreviewOut(BaseModel):
    """预览响应：``ok`` 是总闸，``hint`` 是给人看的一句话缺口说明。"""

    ok: bool
    plan: SeatPlanOut
    gaps: list[SeatGapOut]
    seats: list[SeatCardOut]
    hint: str


@router.post("/group-meetings/seat-plan/preview", response_model=SeatPreviewOut)
async def preview_seat_plan(payload: GroupMeetingIn) -> SeatPreviewOut:
    """按请求里的名单与参数推演四席，返回缺口与补人建议。

    名单为空也照常返回（四席全缺），不做 400：预览的意义就是把缺口摆出来。
    """
    try:
        definition = workflow_definition(GROUP_TEMPLATE_KEY)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    config = _build_config(payload)
    plan = build_seat_plan(config, definition)
    gaps = seat_gaps(plan)
    return SeatPreviewOut(
        ok=not gaps,
        plan=SeatPlanOut.model_validate(plan),
        gaps=[SeatGapOut.model_validate(gap) for gap in gaps],
        seats=[SeatCardOut.model_validate(row) for row in summary(plan)],
        hint=explain(plan),
    )
