"""状态族处理器注册表。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

from .archive import (
    archive_handler,
)
from .checkpoints import (
    checkpoint_handler,
    restore_dev_handler,
    restore_handler,
)
from .compensate import (
    compensate_handler,
)
from .integrator import (
    spec_integrator_handler,
)
from .memory import (
    memory_write_handler,
)
from .patching import (
    state_patch_handler,
)

Handler = Callable[[RoleContext], Awaitable[RoleResult]]


# 注册表：runtime 只认 role_key →
HANDLERS: dict[str, Handler] = {
    "checkpoint": checkpoint_handler,
    "restore": restore_handler,
    "restore_dev": restore_dev_handler,
    "compensate": compensate_handler,
    "archive": archive_handler,
    "spec_integrator": spec_integrator_handler,
    "state_patch": state_patch_handler,
    "memory_write": memory_write_handler,
}

__all__ = [
    "HANDLERS",
    "Handler",
    "archive_handler",
    "checkpoint_handler",
    "compensate_handler",
    "memory_write_handler",
    "restore_dev_handler",
    "restore_handler",
    "spec_integrator_handler",
    "state_patch_handler",
]
