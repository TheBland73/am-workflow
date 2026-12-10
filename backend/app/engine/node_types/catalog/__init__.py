"""内置节点类型目录（原 `catalog.py` 的对外面）。

拆分后：

- ``spec_builders.py``  ``KINDS``/``port``/``field``/``WEBHOOK_HINT``；
- ``primitives.py``     ``EXECUTORS`` 与内置原语类型字面量；
- ``roles.py``          角色驱动的类型：``ROLE_TYPES`` 与 ``ROLE_TYPE_MATRIX``；
- ``fingerprint.py``    ``canonical``/``type_fields``/``type_fingerprint``。

``BUILTIN_TYPES`` 在这里合并（原文件末尾那次 ``BUILTIN_TYPES = BUILTIN_TYPES +
ROLE_TYPES``），因此包属性与旧模块同名同值、顺序一致。
"""

from __future__ import annotations

from .fingerprint import _list, canonical, type_fields, type_fingerprint
from .primitives import BUILTIN_TYPES as _PRIMITIVE_TYPES
from .primitives import EXECUTORS
from .roles import _FAMILY_STYLE, _ROLE_TYPE_CONFIG, ROLE_TYPE_MATRIX, ROLE_TYPES, _f, _role_type
from .spec_builders import KINDS, PENDING_EXECUTORS, WEBHOOK_HINT, field, port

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
