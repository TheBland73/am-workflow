"""AM-Workflow 执行内核边界。

对外只暴露三件事：怎么取实现、有哪些实现、契约长什么样。
"""

from am_contracts import Harness
from am_harness.langgraph import LangGraphHarness
from am_harness.legacy import LegacyHarness
from am_harness.pending_store import PendingRow, PendingStore
from am_harness.registry import available, get_harness, harness_for_run, register

register("legacy", LegacyHarness)
register("langgraph", LangGraphHarness)

__all__ = [
    "Harness",
    "LangGraphHarness",
    "LegacyHarness",
    "PendingRow",
    "PendingStore",
    "available",
    "get_harness",
    "harness_for_run",
    "register",
]
