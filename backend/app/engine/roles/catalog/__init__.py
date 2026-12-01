"""节点角色目录（原 `roles/catalog.py` 的对外面）。

角色是**位置**，不是任务：一个节点上画了 ``gate``，意思是"这里允许一个布尔判据"，
具体要做的事来自挂载的任务集（``task_slots``）。命名约定：``role_key`` 用
snake_case，与 ``node_types.type_key``（族.动作）解耦；``delegates`` 记录它内部真正
干活的执行原语；``legacy_types`` 记录迁移期旧 type 的对应关系。

拆分后：

- ``slots.py``          7 个可复用任务槽 ``SLOT_*``；
- ``specs_*.py``        按 family 连续段的 8 份 ``RoleSpec`` 元组，顺序即旧文件顺序；
- ``specs.py``          拼成 ``ROLE_SPECS``；
- ``tables.py``         ``ROLES`` / ``_ALIASES`` / ``_LEGACY_ROLE`` / ``_TYPE_ROLE`` / ``DEFAULT_ROLE``；
- ``lookup.py``         反查与目录载荷。
"""

from __future__ import annotations

from .lookup import (
    catalog_payload,
    get_role,
    is_human_node,
    normalize_role_key,
    role_for_legacy,
    role_for_type_key,
    role_of_node,
    roles_by_family,
)
from .slots import (
    SLOT_AC,
    SLOT_EVAL,
    SLOT_FIX,
    SLOT_IMPL,
    SLOT_REVIEW,
    SLOT_TRACE,
    SLOT_VERIFY,
)
from .specs import ROLE_SPECS
from .tables import _ALIASES, _LEGACY_ROLE, _TYPE_ROLE, DEFAULT_ROLE, ROLES

__all__ = [
    "DEFAULT_ROLE",
    "ROLES",
    "ROLE_SPECS",
    "SLOT_AC",
    "SLOT_EVAL",
    "SLOT_FIX",
    "SLOT_IMPL",
    "SLOT_REVIEW",
    "SLOT_TRACE",
    "SLOT_VERIFY",
    "_ALIASES",
    "_LEGACY_ROLE",
    "_TYPE_ROLE",
    "catalog_payload",
    "get_role",
    "is_human_node",
    "normalize_role_key",
    "role_for_legacy",
    "role_for_type_key",
    "role_of_node",
    "roles_by_family",
]
