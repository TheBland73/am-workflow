"""内置节点类型目录（原 `catalog.py` 的对外面）。

拆分后：

- ``common.py``      ``KINDS``/``port``/``field``/``WEBHOOK_HINT``；
- ``primitives.py``  ``EXECUTORS`` 与内置原语类型表（键即类型键，值只有参数）；
- ``roles.py``       角色驱动的类型：``ROLE_TYPES`` 与 ``ROLE_TYPE_MATRIX``；
- ``helpers.py``     ``canonical``/``type_fields``/``type_fingerprint``。

``BUILTIN_TYPES`` 在这里合并（原文件末尾那次 ``BUILTIN_TYPES = BUILTIN_TYPES +
ROLE_TYPES``），因此包属性与旧模块同名同值、顺序一致。**落库字段名只在
:func:`_row` 出现一次**：声明里的键就是类型键，不再每行重复写同一个字段名。
"""

from __future__ import annotations

from typing import Any

from .common import KINDS, PENDING_EXECUTORS, WEBHOOK_HINT, field, port
from .helpers import _list, canonical, type_fields, type_fingerprint
from .primitives import EXECUTORS, PRESET_TYPES
from .roles import _FAMILY_STYLE, _ROLE_TYPE_CONFIG, ROLE_TYPE_MATRIX, ROLE_TYPES, _f, _role_type


def _row(key: str, declaration: dict[str, Any]) -> dict[str, Any]:
    """预设声明 → 落库行：DB 列名在这里出现一次，声明侧只写键。"""
    return {"type_key": key, **declaration}


_PRIMITIVE_TYPES = tuple(_row(key, item) for key, item in PRESET_TYPES.items())

BUILTIN_TYPES = _PRIMITIVE_TYPES + ROLE_TYPES

__all__ = [
    "BUILTIN_TYPES",
    "EXECUTORS",
    "KINDS",
    "PENDING_EXECUTORS",
    "ROLE_TYPES",
    "ROLE_TYPE_MATRIX",
    "WEBHOOK_HINT",
    "_FAMILY_STYLE",
    "_ROLE_TYPE_CONFIG",
    "_f",
    "_list",
    "_role_type",
    "canonical",
    "field",
    "port",
    "type_fields",
    "type_fingerprint",
]
