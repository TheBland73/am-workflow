"""请求体模型：成员、组会参数、创建组会。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.api.schemas import MaterialIn


class MemberIn(BaseModel):
    """参会成员。名单落到 rosters.participants.role_keys，后两项只作前端展示。"""

    role_key: str = Field(min_length=1, max_length=80)
    display_name: str | None = Field(default=None, max_length=120)
    persona: str | None = Field(default=None, max_length=4000)


class GroupParamsIn(BaseModel):
    """组会关心的那几个参数；其余沿用模板默认值。"""

    rounds_max: int | None = None
    closure_rule: str | None = None
    proxy_enabled: bool | None = None
    reviewers_min: int | None = None
    reviewers_max: int | None = None


class GroupMeetingIn(BaseModel):
    idea: str = Field(min_length=1, max_length=20000)
    members: list[MemberIn] = Field(default_factory=list, max_length=50)
    params: GroupParamsIn | None = None
    level: str = "L2"
    materials: list[MaterialIn] = Field(default_factory=list, max_length=50)
    budget_tokens: int | None = None
