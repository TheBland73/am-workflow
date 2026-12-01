"""编排器：拓扑波次调度、人工门挂起、失败回流、断点恢复（设计规格 §5.2–§5.5）。

编排器是程序，不是 LLM：它只负责推状态、发事件、做判定。

按职责拆成 mixin（调度 / 门 / 失败回流 / 落库 / 恢复 / 生命周期）：
每个方法只依赖 `self`，方法之间互相调用不受文件位置影响。
`with_feedback` 从 `app.engine.feedback` 引入本模块命名空间，
`failures._with_feedback()` 经本模块取名字——`tests/test_reroute_marker.py` 打桩的就是这里。
"""
from __future__ import annotations

from app.engine.events import emit as emit
from app.engine.feedback import with_feedback as with_feedback
from app.engine.runners import execute_node as execute_node

from .base import PAUSE_POLL_S as PAUSE_POLL_S
from .base import BaseMixin
from .failures import FailureMixin
from .gates import GateMixin
from .persistence import PersistenceMixin
from .recovery import RecoveryMixin
from .scheduling import SchedulingMixin


class Orchestrator(BaseMixin, GateMixin, FailureMixin, PersistenceMixin,
                  RecoveryMixin, SchedulingMixin):
    """一个进程内单例；每个 run 一个调度协程（见 `scheduling.py` 的 `_loop`）。"""


orchestrator = Orchestrator()
