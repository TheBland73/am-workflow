"""AM-Workflow 执行内核边界。

对外只暴露三件事：怎么取实现、有哪些实现、契约长什么样。

两套注册表各管一段，不要混：
``register``/``get_kernel``  → 图执行内核（``legacy`` / ``langgraph``）；
``providers``               → 外部 agent 执行者（``pi`` / ``mock``，P1-5）。
"""

from am_contracts import Harness
from am_harness.langgraph import LangGraphHarness
from am_harness.legacy import LegacyHarness
from am_harness.pending_store import PendingRow, PendingStore
from am_harness.providers import DEFAULT_PROVIDER, PROVIDER_ENV, get_provider, provider_name
from am_harness.providers import available as providers_available
from am_harness.registry import (
    DEFAULT_KERNEL,
    KERNEL_ENV,
    available,
    get_harness,
    get_kernel,
    kernel_name,
    register,
)

register("legacy", LegacyHarness)
register("langgraph", LangGraphHarness)

__all__ = [
    "DEFAULT_KERNEL",
    "DEFAULT_PROVIDER",
    "KERNEL_ENV",
    "PROVIDER_ENV",
    "Harness",
    "LangGraphHarness",
    "LegacyHarness",
    "PendingRow",
    "PendingStore",
    "available",
    "get_harness",
    "get_kernel",
    "get_provider",
    "kernel_name",
    "provider_name",
    "providers_available",
    "register",
]
