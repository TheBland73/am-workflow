"""ROLE_SPECS：按 family 顺序拼接 8 份元组，顺序与旧文件一致。"""

from __future__ import annotations

from ..spec import RoleSpec
from .specs_control import CONTROL_SPECS
from .specs_entrance import ENTRANCE_SPECS
from .specs_exec import EXEC_SPECS
from .specs_govern import GOVERN_SPECS
from .specs_human import HUMAN_SPECS
from .specs_judge import JUDGE_SPECS
from .specs_plan import PLAN_SPECS
from .specs_state import STATE_SPECS

ROLE_SPECS: tuple[RoleSpec, ...] = (
    *ENTRANCE_SPECS,
    *PLAN_SPECS,
    *EXEC_SPECS,
    *CONTROL_SPECS,
    *JUDGE_SPECS,
    *HUMAN_SPECS,
    *STATE_SPECS,
    *GOVERN_SPECS,
)
