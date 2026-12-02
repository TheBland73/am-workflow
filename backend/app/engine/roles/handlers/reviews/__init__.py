"""评审族角色的处理器注册表。

八个评审类角色：``critic``（技术评审）、``jqa_audit``（工程审计）、``junior_qa``、
``senior_qa``、``sqa_reviewer``、``arbiter``（分歧裁决）、``debate``（对辩）、
``review_meeting``（评审会议）。取证、模型调用与面板分别在同包的
``codescan`` / ``calls`` / ``panels`` / ``arbitration`` / ``debates`` / ``meetings`` 里。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

from .arbitration import (
    arbiter_handler,
)
from .debates import (
    debate_handler,
)
from .meetings import (
    review_meeting_handler,
)
from .panels import (
    critic_handler,
    jqa_audit_handler,
    junior_qa_handler,
    senior_qa_handler,
    sqa_reviewer_handler,
)

Handler = Callable[[RoleContext], Awaitable[RoleResult]]


# 注册表：runtime 只认 role_key →
HANDLERS: dict[str, Handler] = {
    "critic": critic_handler,
    "jqa_audit": jqa_audit_handler,
    "junior_qa": junior_qa_handler,
    "senior_qa": senior_qa_handler,
    "sqa_reviewer": sqa_reviewer_handler,
    "arbiter": arbiter_handler,
    "debate": debate_handler,
    "review_meeting": review_meeting_handler,
}

__all__ = [
    "HANDLERS",
    "Handler",
    "arbiter_handler",
    "critic_handler",
    "debate_handler",
    "jqa_audit_handler",
    "junior_qa_handler",
    "review_meeting_handler",
    "senior_qa_handler",
    "sqa_reviewer_handler",
]
