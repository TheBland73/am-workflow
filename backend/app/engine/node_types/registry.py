"""节点类型注册表：内置目录落库 + 用户自建类型的校验与读写。

一句话规则：**类型是声明，实例是引用**。
- 内置类型由 `catalog.BUILTIN_TYPES` 提供，落库只是投影；用户改过的行用 builtin_hash 区分，升级不覆盖。
- 用户自建类型同样存 `node_types` 表，但 executor_key 必须落在 `catalog.EXECUTORS` 白名单里 ——
  允许扩展“类型”，不允许扩展“执行能力”，避免界面变成任意代码入口。
- **解析顺序**（`resolve`，P2-1）：预设 → 六原语名 → 库里的自建类型 → 报错。预设是代码里的
  声明（`presets.PRESETS`），库里那行只用来读 enabled/edited 覆盖，所以旧库没种全也能跑。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from app.db.base import session_scope
from app.db.models import NodeType
from app.engine.node_types.catalog import (
    BUILTIN_TYPES,
    EXECUTORS,
    KINDS,
    PENDING_EXECUTORS,
    canonical,
    type_fields,
    type_fingerprint,
)
from app.engine.node_types.presets import (
    PRESETS,
    PRIMITIVE_DEFAULTS,
    is_primitive,
    preset,
)
from app.engine.state_keys import is_state_key

TYPE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$")
RESERVED_PREFIXES = ("sys.", "internal.")


class NodeTypeError(ValueError):
    """注册表校验失败：调用方应把它转成 400。"""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def _as_list(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _as_keys(value: Any, *, field: str, state: bool = True) -> list[str]:
    """把 `reads`/`writes`/`routes` 归一化成 `list[str]`（去空、去重、保序）。

    P0-3：`reads`/`writes` 必须写成状态 key 的形状（`artifact:<kind>` / `result:<key>`），
    写错形状在这里就报错，而不是等到运行时对不上。`routes` 是**出边条件名**
    （`pass` / `block` / `true` / `false` / `done` …），不是状态 key，只校验形状。
    """
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise NodeTypeError("state_decl_invalid", f"{field} 必须是数组", "例如 reads: ['artifact:review']")
    out: list[str] = []
    for raw in value:
        item = raw.get("key") if isinstance(raw, dict) else raw
        key = str(item or "").strip()
        if not key or key in out:
            continue
        if state and not is_state_key(key):
            raise NodeTypeError(
                "state_key_invalid",
                f"{field} 里的 {key!r} 不是状态 key",
                "只有两条通道：artifact:<kind> 与 result:<key>（状态 key 的登记处见 engine/state_keys.py）。",
            )
        if not state and is_state_key(key):
            raise NodeTypeError(
                "state_key_invalid",
                f"{field} 里的 {key!r} 是状态 key，不是出边条件名",
                "routes 写出边条件取值：pass / block / true / false / done / exhausted 之类。",
            )
        out.append(key)
    return out


def validate(definition: dict[str, Any], *, builtin: bool) -> dict[str, Any]:
    """校验一份类型声明，返回归一化后的字段（不含 type_key 与来源标记）。"""
    name = str(definition.get("name") or "").strip()
    if not name or len(name) > 80:
        raise NodeTypeError("name_invalid", "名称必填且不超过 80 字", "例如「安全扫描」「数据导出」。")
    kind = str(definition.get("kind") or "exec")
    if kind not in KINDS:
        raise NodeTypeError("kind_invalid", f"未知的执行类别：{kind}", f"可选：{', '.join(KINDS)}")
    executor_key = str(definition.get("executor_key") or "")
    if executor_key not in EXECUTORS:
        raise NodeTypeError(
            "executor_invalid",
            f"未知的执行原语：{executor_key or '(空)'}",
            f"可选：{', '.join(EXECUTORS)}。用户自建类型只能引用已有原语。",
        )
    inputs = _as_list(definition.get("inputs"))
    outputs = _as_list(definition.get("outputs"))
    config = _as_list(definition.get("config"))
    for item in inputs + outputs:
        if not str(item.get("key") or "").strip():
            raise NodeTypeError("port_invalid", "端口缺少 key", "端口形如 {key:'in', label:'上游输入'}。")
    seen: set[str] = set()
    for item in config:
        key = str(item.get("key") or "").strip()
        if not key:
            raise NodeTypeError("field_invalid", "配置字段缺少 key", "字段形如 {key:'command', label:'命令'}。")
        if key in seen:
            raise NodeTypeError("field_duplicate", f"配置字段重复：{key}")
        seen.add(key)
    ui = definition.get("ui") if isinstance(definition.get("ui"), dict) else {}
    return {
        "name": name,
        "kind": kind,
        "executor_key": executor_key,
        "description": str(definition.get("description") or "")[:400],
        "inputs": inputs,
        "outputs": outputs,
        "config": config,
        "ui": ui,
        # P0-3 状态契约：声明随类型走，运行期由 dispatch() 强制（见 ADR-0009 §3）。
        "reads": _as_keys(definition.get("reads"), field="reads"),
        "writes": _as_keys(definition.get("writes"), field="writes"),
        "routes": _as_keys(definition.get("routes"), field="routes", state=False),
    }


def _type_key(definition: dict[str, Any], *, builtin: bool) -> str:
    key = str(definition.get("type_key") or "").strip()
    if builtin:
        return key
    if not key:
        raise NodeTypeError("type_key_missing", "自建类型必须给一个 type_key", "例：team.security_scan")
    if not TYPE_KEY_RE.match(key):
        raise NodeTypeError(
            "type_key_invalid",
            f"type_key 不合法：{key}",
            "小写字母开头，允许数字与下划线，可带一个点，如 team.security_scan。",
        )
    if key.startswith(RESERVED_PREFIXES):
        raise NodeTypeError("type_key_reserved", f"该前缀为系统保留：{key}")
    return key


def _apply(row: NodeType, fields: dict[str, Any]) -> None:
    row.name = fields["name"]
    row.kind = fields["kind"]
    row.executor_key = fields["executor_key"]
    row.description = fields["description"]
    row.inputs_json = fields["inputs"]
    row.outputs_json = fields["outputs"]
    row.config_schema_json = fields["config"]
    row.ui_json = fields["ui"]
    row.reads_json = fields["reads"]
    row.writes_json = fields["writes"]
    row.routes_json = fields["routes"]


def _row_fingerprint(row: NodeType) -> str:
    return type_fingerprint(
        {
            "name": row.name,
            "kind": row.kind,
            "executor_key": row.executor_key,
            "description": row.description,
            "inputs": row.inputs_json or [],
            "outputs": row.outputs_json or [],
            "config": row.config_schema_json or [],
            "ui": row.ui_json or {},
            "reads": row.reads_json or [],
            "writes": row.writes_json or [],
            "routes": row.routes_json or [],
        }
    )


def seed_builtin_types() -> dict[str, int]:
    """把内置目录同步进库：新增 / 未改动则升级 / 用户改过则完全不动。"""
    created = updated = kept = 0
    with session_scope() as session:
        existing = {row.type_key: row for row in session.query(NodeType).all()}
        for item in BUILTIN_TYPES:
            key = item["type_key"]
            fields = validate(item, builtin=True)
            target = type_fingerprint(fields)
            row = existing.get(key)
            if row is None:
                row = NodeType(
                    type_key=key,
                    builtin_key=key,
                    builtin_hash=target,
                    enabled=True,
                    source="builtin",
                    version=1,
                )
                _apply(row, fields)
                session.add(row)
                created += 1
                continue
            if row.builtin_hash == target:
                kept += 1
                continue
            if row.reads_json is None or row.writes_json is None or row.routes_json is None:
                # P0-3：这三列是后补的，NULL 说明行来自旧库（ALTER TABLE 之前），
                # 指纹也对不上，直接按目录重投影一次；新库不会走到这里。
                _apply(row, fields)
                row.builtin_key = key
                row.builtin_hash = target
                row.source = "builtin"
                updated += 1
                continue
            if row.builtin_hash is None or _row_fingerprint(row) == row.builtin_hash:
                _apply(row, fields)
                row.builtin_key = key
                row.builtin_hash = target
                row.source = "builtin"
                updated += 1
                continue
            # 用户改过：只补来源标记，不动内容
            row.builtin_key = key
            kept += 1
    return {"created": created, "updated": updated, "kept": kept}


def type_dict(row: NodeType) -> dict[str, Any]:
    edited = row.source == "builtin" and row.builtin_hash is not None and _row_fingerprint(row) != row.builtin_hash
    return {
        "id": row.id,
        "type_key": row.type_key,
        "name": row.name,
        "kind": row.kind,
        # P2-1：kind 就是六原语之一，`primitive` 是它的对外名字；`preset` 说明这行
        # 是内置预设（有固定参数）还是用户自建类型（参数自己填）。
        "primitive": row.kind,
        "preset": row.type_key in PRESETS,
        "executor_key": row.executor_key,
        "description": row.description,
        "inputs": row.inputs_json or [],
        "outputs": row.outputs_json or [],
        "config": row.config_schema_json or [],
        "ui": row.ui_json or {},
        "reads": row.reads_json or [],
        "writes": row.writes_json or [],
        "routes": row.routes_json or [],
        "source": row.source,
        "enabled": bool(row.enabled),
        "version": row.version,
        "edited": edited,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_types(*, kind: str | None = None, include_disabled: bool = False) -> list[dict[str, Any]]:
    with session_scope() as session:
        query = session.query(NodeType)
        if not include_disabled:
            query = query.filter(NodeType.enabled.is_(True))
        if kind:
            query = query.filter(NodeType.kind == kind)
        rows = query.order_by(NodeType.source.desc(), NodeType.type_key.asc()).all()
        return [type_dict(row) for row in rows]


def get_type(type_key: str) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.query(NodeType).filter(NodeType.type_key == type_key).one_or_none()
        return type_dict(row) if row else None


# ---------------- 解析：预设 → 原语 → 自建类型（P2-1） ----------------


def _preset_dict(key: str, item: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    """预设的解析结果：库里那行只做覆盖（enabled/edited/version），缺行就用声明本身。

    「缺行也能解析」是硬要求：老库、没跑过 seed 的临时库、只跑了一半迁移的库，都必须
    照旧跑完存量流程。预设的字段是代码里的声明，不是数据。
    """
    primitive, spec = item
    row = get_type(key)
    if row is None:
        return {
            "id": None,
            "type_key": key,
            "name": spec["name"],
            "kind": primitive,
            "primitive": primitive,
            "executor_key": spec["executor_key"],
            "description": spec.get("description") or "",
            "inputs": spec.get("inputs") or [],
            "outputs": spec.get("outputs") or [],
            "config": spec.get("config") or [],
            "ui": spec.get("ui") or {},
            "reads": spec.get("reads") or [],
            "writes": spec.get("writes") or [],
            "routes": spec.get("routes") or [],
            "source": "builtin",
            "enabled": True,
            "version": 0,
            "edited": False,
            "created_at": None,
            "preset": True,
        }
    if not row["enabled"]:
        raise NodeTypeError("disabled", f"类型已停用：{key}")
    return {**row, "primitive": row["kind"], "preset": True}


def _primitive_dict(key: str) -> dict[str, Any]:
    """六原语名直接当类型用：没有参数，一切差异写节点 config。"""
    meta = PRIMITIVE_DEFAULTS[key]
    return {
        "id": None,
        "type_key": key,
        "name": meta["name"],
        "kind": key,
        "primitive": key,
        "executor_key": meta["executor_key"],
        "description": meta["description"],
        "inputs": [],
        "outputs": [],
        "config": [],
        "ui": {"group": "原语"},
        "reads": [],
        "writes": [],
        "routes": [],
        "source": "primitive",
        "enabled": True,
        "version": 0,
        "edited": False,
        "created_at": None,
        "preset": False,
    }


def resolve(type_key: str) -> dict[str, Any]:
    """解析一个类型键，返回与 :func:`type_dict` 同形的字典（多 ``primitive``/``preset``）。

    顺序是硬约定（P2-1）：

    1. **预设**：72 个内置键（``presets.PRESETS``），老模板 / 老计划行 / 老节点全靠它；
    2. **原语名**：``exec`` / ``control`` / ``wait`` / ``fanout`` / ``subflow`` / ``group``
       可直接当类型写，差异只走节点参数——这是「六原语 + 预设」的收敛口；
    3. **库里的自建类型**；
    4. 都没有：``not_found``（未知类型仍按现状报错，不静默放行）。
    """
    key = str(type_key or "").strip()
    if not key:
        raise NodeTypeError(
            "not_found",
            "类型键为空",
            "节点必须写 type_key：内置预设名（如 agent.task）或六原语之一（exec/wait/…）。",
        )
    hit = preset(key)
    if hit is not None:
        return _preset_dict(key, hit)
    if is_primitive(key):
        return _primitive_dict(key)
    item = get_type(key)
    if item is None:
        raise NodeTypeError(
            "not_found",
            f"类型不存在：{key}",
            "可选预设见 GET /node-types；也可以直接用六原语名：" + ", ".join(PRIMITIVE_DEFAULTS),
        )
    if not item["enabled"]:
        raise NodeTypeError("disabled", f"类型已停用：{key}")
    return item


def create_type(payload: dict[str, Any]) -> dict[str, Any]:
    fields = validate(payload, builtin=False)
    key = _type_key(payload, builtin=False)
    if is_primitive(key):
        # 原语名是执行能力本身，不是类型；允许占用就等于让用户给「第六个原语」起名字。
        raise NodeTypeError(
            "type_key_reserved",
            f"六原语名不能作为自建类型：{key}",
            "原语名已可直接当类型用，差异写节点参数；要固化一套参数就提一个内置预设。",
        )
    with session_scope() as session:
        if session.query(NodeType).filter(NodeType.type_key == key).one_or_none():
            raise NodeTypeError("type_key_taken", f"type_key 已被占用：{key}", "换一个前缀，如 team.xxx")
        row = NodeType(
            type_key=key,
            builtin_key=None,
            builtin_hash=None,
            enabled=True,
            source="user",
            version=1,
        )
        _apply(row, fields)
        session.add(row)
        session.flush()
        return type_dict(row)


def update_type(type_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as session:
        row = session.query(NodeType).filter(NodeType.type_key == type_key).one_or_none()
        if row is None:
            raise NodeTypeError("not_found", f"类型不存在：{type_key}")
        merged = {
            "name": payload.get("name", row.name),
            "kind": payload.get("kind", row.kind),
            "executor_key": payload.get("executor_key", row.executor_key),
            "description": payload.get("description", row.description),
            "inputs": payload.get("inputs", row.inputs_json),
            "outputs": payload.get("outputs", row.outputs_json),
            "config": payload.get("config", row.config_schema_json),
            "ui": payload.get("ui", row.ui_json),
        }
        fields = validate(merged, builtin=row.source == "builtin")
        _apply(row, fields)
        row.version += 1
        if "enabled" in payload:
            row.enabled = bool(payload["enabled"])
        return type_dict(row)


def delete_type(type_key: str) -> None:
    with session_scope() as session:
        row = session.query(NodeType).filter(NodeType.type_key == type_key).one_or_none()
        if row is None:
            raise NodeTypeError("not_found", f"类型不存在：{type_key}")
        if row.source == "builtin":
            raise NodeTypeError(
                "builtin_locked",
                "内置类型不能删除",
                "可以停用（PATCH enabled=false），这样画布上不再出现，但历史流程仍能解析。",
            )
        session.delete(row)


def palette() -> dict[str, Any]:
    """给前端的调色板：按 UI 分组聚合，附带执行原语与类别说明。

    执行原语还没实现的类型（``catalog.PENDING_EXECUTORS``）不进分组——
    否则用户能选到、一跑就报"执行器尚未实现"。这些类型仍是 enabled，
    历史流程照旧能解析，只是不该出现在"新建节点"的选项里。它们连同原因
    放在 ``unavailable`` 里，前端可以据此解释"为什么没有"。

    P2-1：顶层多一份 ``primitives``（恒 6 条）。它是"一屏"的抓手——预设再多，
    用户先选六个原语之一，再在预设里挑一套参数；每个 item 也带上 ``primitive``，
    前端可以按原语折叠，不必再按 72 个类型铺开。
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    unavailable: list[dict[str, Any]] = []
    counts = {key: 0 for key in PRIMITIVE_DEFAULTS}
    for item in list_types():
        executor = str(item["executor_key"])
        if executor in PENDING_EXECUTORS:
            unavailable.append(
                {
                    "type_key": item["type_key"],
                    "name": item["name"],
                    "primitive": item["primitive"],
                    "executor_key": executor,
                    "reason": f"{PENDING_EXECUTORS[executor]}（执行原语尚未实现）",
                }
            )
            continue
        counts[str(item["primitive"])] = counts.get(str(item["primitive"]), 0) + 1
        group = str((item.get("ui") or {}).get("group") or "其他")
        groups.setdefault(group, []).append(
            {
                "type_key": item["type_key"],
                "name": item["name"],
                "kind": item["kind"],
                "primitive": item["primitive"],
                "preset": item["preset"],
                "executor_key": executor,
                "description": item["description"],
                "icon": (item.get("ui") or {}).get("icon"),
                "color": (item.get("ui") or {}).get("color"),
                "source": item["source"],
            }
        )
    return {
        "groups": [{"group": name, "items": items} for name, items in groups.items()],
        "unavailable": unavailable,
        "primitives": [
            {
                "key": key,
                "label": label,
                "executor_key": PRIMITIVE_DEFAULTS[key]["executor_key"],
                "count": counts.get(key, 0),
            }
            for key, label in KINDS.items()
        ],
        "executors": [{"key": key, **meta} for key, meta in EXECUTORS.items()],
        "kinds": [{"key": key, "label": label} for key, label in KINDS.items()],
    }


def resolve_executor(type_key: str) -> str:
    """实例化时用：拿到类型对应的执行原语键（预设 → 原语 → 自建类型）。"""
    return str(resolve(type_key)["executor_key"])


def export_canonical(rows: Iterable[NodeType]) -> str:
    """调试用：把若干行序列化成稳定字符串（测试里比对指纹）。"""
    return canonical([type_fields({**(type_dict(row))}) for row in rows])
