"""模板装载：默认工作流与角色模板落库（设计规格 §4.3）。"""
from __future__ import annotations

import hashlib
import json

from app.config import settings
from app.db.base import session_scope
from app.db.models import AgentTemplate, Node, Workflow
from app.engine.graph import compute_waves
from app.engine.node_types import kinds
from app.engine.roles.seed import ROLES

WORKFLOW_FILES = {
    "sdlc_v1": "sdlc_workflow.json",
    "sdlc_v1_release": "sdlc_workflow_release.json",
    "group_meeting": "group_meeting.json",
}

# 参与「内置指纹」的字段：用户可通过 PATCH /agent-templates/{id} 编辑，
# 变化即视为自定义。default_model_id 是本机模型绑定、created_at 是行元数据，
# 二者不参与指纹，升级时永远原样保留。
BUILTIN_FIELDS = (
    "name",
    "system_prompt",
    "tools_json",
    "memory_scope",
    "max_steps",
    "stop_condition",
    "meta_json",
)

# 不再内置的角色：启动时清理没被用户改过的；改过的和旧库里没有指纹的保留为自定义角色
RETIRED_ROLES = ("discuss_pro", "discuss_con", "discuss_mod", "proposal")


def load_definition(template_key: str = "sdlc_v1") -> dict:
    filename = WORKFLOW_FILES.get(template_key)
    if not filename:
        raise ValueError(f"未知工作流模板：{template_key}")
    path = settings.templates_dir / filename
    if not path.exists():
        raise FileNotFoundError(f"模板文件缺失：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical_json(data: dict) -> str:
    """稳定序列化：键排序 + 紧凑分隔符 + 保留中文，同一份内容必得同一串。"""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def builtin_fingerprint(fields: dict) -> str:
    """七个可编辑字段的 sha256 指纹（规范化 JSON 的 UTF-8 字节）。"""
    return hashlib.sha256(_canonical_json(fields).encode("utf-8")).hexdigest()


def definition_fingerprint(definition: dict) -> str:
    """整份流程定义的指纹：用来判断「库里这份还是不是模板原件」。"""
    return hashlib.sha256(_canonical_json(definition).encode("utf-8")).hexdigest()



def legacy_template_fingerprint(row: AgentTemplate) -> str:
    """旧版算法（六个字段、不含 meta_json）的指纹，用来识别升级前的未修改行。"""
    fields = template_fields(row)
    fields.pop("meta_json", None)
    return builtin_fingerprint(fields)


#: 角色四席：参与讨论 / 参与评审 / 可任核对 / 可任质量。
#: 既是 ``meta.seats`` 的键，也是 ``meta.meeting_roles`` 里由角色编辑页掌管的四个取值。
SEAT_KEYS: tuple[str, ...] = ("discussion", "review", "checker", "quality")


def meeting_roles_from_seats(seats: object, fallback: object = None) -> list[str]:
    """四席勾选 → ``meta.meeting_roles``（派生规则的唯一真源）。

    - ``seats`` 是字典：按 :data:`SEAT_KEYS` 顺序收起勾上的席位；四个都没勾就是 ``[]``
      —— 空数组表示「哪类会都不适合」，与字段缺失（不受限）是两回事；
    - ``seats`` 不是字典（升级前的旧角色、或字段被写坏）：原样返回 ``fallback`` 的副本，
      不替用户新增任何限制。这就是「没有 seats 的角色行为完全不变」的落点。
    """
    if not isinstance(seats, dict):
        return list(fallback) if isinstance(fallback, list) else []
    return [seat for seat in SEAT_KEYS if seats.get(seat) is True]


def seats_from_meeting_roles(meta: object) -> dict[str, bool]:
    """``meta.meeting_roles`` → 四席勾选，供旧数据在界面上显示勾选状态。

    只有这四个取值算席位，``chair`` / ``proxy`` / ``author`` 这类历史标记直接忽略。
    没有 ``meeting_roles``（不受限）与空数组（哪类会都不适合）都得到四个 ``False``：
    界面只表达「勾了哪几席」，是否受限仍由 ``meeting_roles`` 自己表达。
    """
    roles = meta.get("meeting_roles") if isinstance(meta, dict) else None
    if not isinstance(roles, list):
        return {seat: False for seat in SEAT_KEYS}
    return {seat: seat in roles for seat in SEAT_KEYS}


def seats_of(meta: object) -> dict[str, bool]:
    """读口：永远给出四个布尔。有 ``seats`` 就用它（缺键按未勾选），没有就反向推导。"""
    data = meta if isinstance(meta, dict) else {}
    seats = data.get("seats")
    if isinstance(seats, dict):
        return {seat: seats.get(seat) is True for seat in SEAT_KEYS}
    return seats_from_meeting_roles(data)


def sync_meeting_roles(meta: dict) -> dict:
    """把 ``meta.seats`` 派生进 ``meta.meeting_roles``，返回新字典（不改入参）。

    - 没有 ``seats``（升级前的旧数据）：原样复制，一个字段都不动；
    - 有 ``seats``：四个席位一律以 ``seats`` 为准，``chair`` / ``proxy`` 这类非席位
      标记原样保留 —— 编辑一次角色不该把它们抹掉。

    种子与 PATCH 两条写入路径都过这里，于是读的人（校验、协议、前端）都不用再分支。
    """
    result = dict(meta)
    seats = result.get("seats")
    if not isinstance(seats, dict):
        return result
    derived = meeting_roles_from_seats(seats)
    legacy = result.get("meeting_roles")
    extras = [
        item for item in legacy
        if item not in SEAT_KEYS and item not in derived
    ] if isinstance(legacy, list) else []
    result["meeting_roles"] = derived + extras
    return result


def role_fields(role: dict) -> dict:
    """内置角色定义 → 落库字段；默认值与建新行时的取值保持一致。

    种子里 ``seats`` 与 ``meeting_roles`` 都手写了一份，这里再同步一次：两边一旦写岔，
    以 ``seats`` 为准落库，内置指纹也按派生后的 meta 算，不会因为种子手误漂移。
    """
    return {
        "name": role["name"],
        "system_prompt": role["system_prompt"],
        "tools_json": list(role.get("tools_json") or []),
        "memory_scope": role.get("memory_scope", "agent"),
        "max_steps": int(role.get("max_steps") or 3),
        "stop_condition": list(role.get("stop_condition") or []),
        "meta_json": sync_meeting_roles(dict(role.get("meta") or {})),
    }


def template_fields(row: AgentTemplate) -> dict:
    """DB 行 → 同样的七个字段（JSON 列已反序列化为 Python 对象，可直接哈希）。"""
    return {
        "name": row.name,
        "system_prompt": row.system_prompt,
        "tools_json": list(row.tools_json or []),
        "memory_scope": row.memory_scope,
        "max_steps": int(row.max_steps or 0),
        "stop_condition": list(row.stop_condition or []),
        "meta_json": dict(row.meta_json or {}),
    }


def role_fingerprint(role: dict) -> str:
    return builtin_fingerprint(role_fields(role))


def template_fingerprint(row: AgentTemplate) -> str:
    """按行当前字段重算指纹；与 row.builtin_hash 不等即说明用户改过。"""
    return builtin_fingerprint(template_fields(row))


def _refresh_builtin_fields(row: AgentTemplate, fields: dict) -> None:
    for name in BUILTIN_FIELDS:
        setattr(row, name, fields[name])


def _sync_builtin_row(row: AgentTemplate, role: dict) -> None:
    """把已有行升级到当前内置定义，三种判定（幂等）：

    a) ``builtin_hash is None``：旧库（本列引入前落库）无法区分「用户改动」与
       「旧内置定义」，只能接受一次性覆盖——刷新七字段并写入当前指纹；
    b) ``template_fingerprint(row) == row.builtin_hash``：用户没改过，内置定义
       变了就刷新字段并更新指纹；
    c) 其余：用户经 PATCH 改过，完全不动（含 system_prompt 与 builtin_hash）。

    任何分支都不碰 default_model_id（本机模型绑定）与 created_at。
    """
    fields = role_fields(role)
    target = builtin_fingerprint(fields)
    if row.builtin_hash is None:
        _refresh_builtin_fields(row, fields)
        row.builtin_hash = target
        return
    if row.builtin_hash == legacy_template_fingerprint(row):
        # 旧版算法写下、字段没改过：按未修改处理，升级到七字段指纹
        _refresh_builtin_fields(row, fields)
        row.builtin_hash = target
        return
    if template_fingerprint(row) != row.builtin_hash:
        return
    if row.builtin_hash != target:
        _refresh_builtin_fields(row, fields)
        row.builtin_hash = target


def _sync_workflow_row(s, definition: dict) -> None:
    """把一个模板定义同步进 ``workflows``（三条规则见 ``seed_defaults``）。

    调用方负责开事务与 flush：种子逻辑一次事务里要处理多份模板。
    """
    target = definition_fingerprint(definition)
    row = s.query(Workflow).filter(Workflow.template_key == definition["key"]).one_or_none()
    if row is None:
        s.add(Workflow(name=definition.get("name", definition["key"]),
                       template_key=definition["key"], definition_json=definition,
                       builtin_hash=target))
    elif row.builtin_hash is None:
        if int(row.version or 1) > 1:
            row.builtin_hash = target
        else:
            row.name = definition.get("name", row.name)
            row.definition_json = definition
            row.builtin_hash = target
    elif (
        definition_fingerprint(dict(row.definition_json or {})) == row.builtin_hash
        and row.builtin_hash != target
    ):
        row.name = definition.get("name", row.name)
        row.definition_json = definition
        row.builtin_hash = target
        # 模板升级也是一次定义变更：version 记「被写入过的次数」，
        # 不区分是界面 PUT 还是代码升级 —— 否则看不出这一版从哪来。
        row.version = int(row.version or 1) + 1


def seed_defaults() -> None:
    """启动时确保内置工作流（``WORKFLOW_FILES`` 里每一份）与角色模板存在。

    工作流定义的三条规则（与角色模板的内置指纹同一套思路）：
    1. 库里没有 → 连同 ``builtin_hash`` 一起插入；
    2. 指纹与 ``builtin_hash`` 一致（用户没动过）→ 跟随模板文件升级；
    3. 指纹不一致（用户通过 PUT 改过）→ 完全保留，只字不覆盖。
    老库首次迁移时 ``builtin_hash`` 为空：``version`` 仍为 1 视为未改并接管，
    已经被 PUT 过（version > 1）则只认领基线、不动内容。
    """
    with session_scope() as s:
        for template_key in WORKFLOW_FILES:
            _sync_workflow_row(s, load_definition(template_key))
        for role_key in RETIRED_ROLES:
            retired = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).first()
            if retired is None:
                continue
            unmodified = bool(retired.builtin_hash) and (
                template_fingerprint(retired) == retired.builtin_hash
                or legacy_template_fingerprint(retired) == retired.builtin_hash)
            if unmodified and retired.default_model_id is None:
                s.delete(retired)                # 没改过、也没绑模型：清理
                continue
            retired.builtin_hash = None          # 改过、绑过模型，或旧库没有指纹：保留为自定义角色
        s.flush()
        existing = {r.role_key: r for r in s.query(AgentTemplate).all()}
        for role in ROLES:
            template = existing.get(role["role_key"])
            if template is None:
                s.add(AgentTemplate(
                    role_key=role["role_key"],
                    builtin_hash=role_fingerprint(role),
                    **role_fields(role),
                ))
            else:
                _sync_builtin_row(template, role)


def workflow_definition(template_key: str) -> dict:
    with session_scope() as s:
        row = s.query(Workflow).filter(Workflow.template_key == template_key).one_or_none()
        if row is None:
            return load_definition(template_key)
        return dict(row.definition_json or {})


def phase_names(definition: dict) -> dict[str, str]:
    return {p["key"]: p.get("name", p["key"]) for p in definition.get("phases", [])}


def role_library() -> list[dict]:
    """角色库：每个角色的键、名称、提示词与元数据。主持人挑名单、前端列角色都用它。"""
    with session_scope() as s:
        return [
            {"role_key": r.role_key, "name": r.name, "system_prompt": r.system_prompt,
             "meta": dict(r.meta_json or {}), "builtin": bool(r.builtin_hash),
             "default_model_id": r.default_model_id}
            for r in s.query(AgentTemplate).order_by(AgentTemplate.id.asc()).all()
        ]


def role_suits_meeting(role: dict, meeting: str) -> bool:
    """这个角色能不能参加这类会议（meeting 是会议类型键：参会者看 "discussion"，评审者看 "review"）。

    元数据里标了"适合的会议角色"就必须包含这类会议；没标（用户自建、没填）不受限。
    接口的名单校验与三个协议的点名分支共用这条规则。
    """
    roles = (role.get("meta") or {}).get("meeting_roles")
    if roles is None:
        return True
    if not isinstance(roles, list):
        return False            # 元数据坏了（如被 PATCH 成字符串）：按不适合处理，不做子串匹配
    return meeting in roles


def role_template(role_key: str) -> dict | None:
    """取一个角色；不存在时返回 None。"""
    with session_scope() as s:
        row = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).first()
        if row is None:
            return None
        return {"role_key": row.role_key, "name": row.name, "system_prompt": row.system_prompt,
                "meta": dict(row.meta_json or {}), "default_model_id": row.default_model_id}


def instantiate_nodes(run_id: str, definition: dict) -> int:
    nodes_def = definition.get("nodes", [])
    deps_map = {n["key"]: list(n.get("deps") or []) for n in nodes_def}
    waves = compute_waves(deps_map)
    with session_scope() as s:
        for index, item in enumerate(nodes_def):
            # 类型只有一处来源：定义写类型键，kind 由 kinds 投影（P1-4）。
            # 旧定义只写了旧 type 时才按兼容表反推键，补回 config 供执行侧解析。
            key = str(item.get("type_key") or "").strip()
            kind = kinds.kind_for(key, fallback=str(item.get("type") or ""))
            config = dict(item.get("config") or {})
            if not key:
                key = kinds.key_for(kind)
            if key:
                config.setdefault("type_key", key)
            s.add(Node(
                run_id=run_id,
                node_key=item["key"],
                type=kind,
                name=item.get("name", item["key"]),
                phase=item.get("phase", ""),
                status="pending",
                assignee_json=dict(item.get("assignee") or {}),
                deps_json=list(item.get("deps") or []),
                max_attempts=int(item.get("max_attempts") or 3),
                config_json=config,
                order_index=index,
                wave=waves[item["key"]],
            ))
    return len(nodes_def)
