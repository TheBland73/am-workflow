"""角色层 × 节点类型层的矩阵：55 个角色、71 个内置类型、40 条专属对应。

这一层要守住的不变量只有一句话：**角色是位置，类型是声明，两者必须一一对得上**。
用例分成七组：

1. 总数与唯一性：71 = 16 个旧类型 + 55 个角色类型；type_key 全局唯一，且每个都过
   `registry.validate`（否则内置目录落库时会在启动阶段炸）；
2. 角色覆盖：每个 `role_key` 都至少有一个专属类型（`executor_key="role"` 且
   `config.role_key` 的默认值等于它），否则这个角色在画布上没有落点；
3. 一一对应：`ROLE_TYPE_MATRIX` 40 条，(type_key, role_key) 必须与 `_TYPE_ROLE` 一致；
4. 配置默认值：角色类型的 `role_key` 字段默认值必须等于 `_TYPE_ROLE[type_key]`，
   且字段名用的是 `registry.py` 里 `field()` 实际写入的 `default`（不是 `defaultValue`）；
5. 旧类型未被改动：`core.pass` / `agent.task` / `verify.command` / `gate.human`
   的执行原语保持不变，旧图行为才不会改道；
6. 分发冒烟：把 `roles.runtime.run` 换成 `AsyncMock`，断言角色类型真的被分派到角色层，
   而不是落到「未知原语」；
7. kind 合法性：每个 kind 都在 `catalog.KINDS` 里，且等待/展开/子流程的语义没被写错。

关于第 2 组的口径：角色类型一共 55 个 —— 矩阵里 40 个新类型 + 改造前就存在的 15 个
角色类型（`gate.verify` / `judge.qa` / `hub.join` …）。那 15 个老角色类型同样带
`role_key` 默认值，因此 55 个角色**每个**都有专属类型；只是其中 40 个落在矩阵里，
15 个落在改造前的那批类型上。下面的用例把这两块分开断言，避免把「矩阵只有 40 条」
误读成「少了 15 个角色」。
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.db.base import init_db
from app.engine.node_types import seed_builtin_types
from app.engine.node_types.catalog import (
    BUILTIN_TYPES,
    KINDS,
    ROLE_TYPE_MATRIX,
    ROLE_TYPES,
)
from app.engine.node_types.dispatch import dispatch
from app.engine.node_types.registry import validate
from app.engine.roles import catalog as role_catalog
from app.engine.roles import runtime as role_runtime
from app.engine.runners import NodeContext

# 旧类型（改造前就有、靠执行原语直接执行的那一批）
LEGACY_TYPE_KEYS = (
    "agent.task",
    "agent.review",
    "verify.command",
    "gate.human",
    "wait.timer",
    "notify.webhook",
    "http.request",
    "fanout.tasks",
    "branch.condition",
    "loop.until",
    "subflow.run",
    "group.stage",
    "core.pass",
    "core.decision",
    "core.taskgraph",
    "core.checkpoint",
)

# 旧类型的执行原语：改一个都会让旧图跑法变样，这里逐条钉死
LEGACY_EXECUTORS = {
    "core.pass": "noop",
    "agent.task": "prompt",
    "verify.command": "command",
    "gate.human": "manual",
}

# 分发冒烟的抽样：一个判定类型 + 入口 / 展开 / 人工 / 状态 / 治理各一个
SMOKE_TYPE_KEYS = (
    "judge.gate",
    "entry.start",
    "control.fanout",
    "human.gate",
    "state.patch",
    "gov.timer",
)

# kind 语义：人工与定时都是等待，并行分发是 fanout，子图是 subflow
EXPECTED_KINDS = {
    "human.gate": "wait",
    "human.proxy": "wait",
    "gov.timer": "wait",
    "control.fanout": "fanout",
    "control.subflow": "subflow",
}

TYPES_BY_KEY = {item["type_key"]: item for item in BUILTIN_TYPES}
ROLE_TYPE_ITEMS = tuple(item for item in BUILTIN_TYPES if item["executor_key"] == "role")
MATRIX_TYPE_KEYS = tuple(row[0] for row in ROLE_TYPE_MATRIX)


@pytest.fixture(autouse=True)
def _seeded():
    """分发要走 registry.resolve_executor（查库），所以先落内置目录。"""
    init_db()
    seed_builtin_types()
    yield


def _ctx(**over) -> NodeContext:
    base = dict(
        run_id="run-matrix",
        node_id=1,
        node_key="n1",
        type="PASS",
        name="节点",
        phase="idea",
        config={},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )
    base.update(over)
    return NodeContext(**base)


def _role_key_field(item: dict) -> dict:
    """取出角色类型的 role_key 配置字段；没有就直接失败并指名类型。"""
    fields = [f for f in item["config"] if f.get("key") == "role_key"]
    assert fields, f"{item['type_key']} 缺少 role_key 配置字段"
    assert len(fields) == 1, f"{item['type_key']} 的 role_key 字段重复"
    return fields[0]


def _field_default(item: dict, field: dict):
    """读字段默认值；registry.py 的 field() 写的是 `default`，这里顺带钉死键名。"""
    assert "default" in field, f"{item['type_key']} 的 role_key 字段没有 default 键：{sorted(field)}"
    return field.get("default", field.get("defaultValue"))


# ---------------- 1. 总数与唯一性 ----------------

def test_builtin_type_count_is_72():
    """16 个旧类型 + 55 个角色类型 + 会议类型 = 72；数字本身就是这条矩阵的契约。"""
    assert len(LEGACY_TYPE_KEYS) == 16
    assert len(ROLE_TYPE_ITEMS) == 55
    assert len(ROLE_TYPES) == 55
    assert len(BUILTIN_TYPES) == 16 + 55 + 1 == 72


def test_type_keys_are_globally_unique():
    keys = [item["type_key"] for item in BUILTIN_TYPES]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    assert duplicates == [], f"type_key 重复：{duplicates}"
    assert len(set(keys)) == len(keys) == 72


def test_every_builtin_type_passes_registry_validation():
    """内置目录会被 seed_builtin_types() 逐条 validate；这里提前把同一道关卡跑一遍。"""
    errors: list[tuple[str, str]] = []
    for item in BUILTIN_TYPES:
        try:
            fields = validate(item, builtin=True)
        except Exception as exc:  # noqa: BLE001 - 记录完整信息，最后一起报
            errors.append((item["type_key"], repr(exc)))
            continue
        assert fields["name"] == item["name"]
        assert fields["kind"] == item["kind"]
        assert fields["executor_key"] == item["executor_key"]
        assert fields["config"] == item["config"]
    assert errors == [], f"内置类型校验失败：{errors}"


# ---------------- 2. 角色覆盖 ----------------

def test_type_role_map_covers_every_role():
    """`_TYPE_ROLE` 的取值集合必须正好是 55 个 role_key，不多不少。"""
    covered = set(role_catalog._TYPE_ROLE.values())
    assert covered == set(role_catalog.ROLES)
    assert len(covered) == len(role_catalog.ROLE_SPECS) == 55


def test_every_role_has_a_dedicated_type():
    """每个角色至少有一个专属类型：executor_key=="role" 且 role_key 默认值等于它。"""
    defaults: dict[str, list[str]] = {}
    for item in ROLE_TYPE_ITEMS:
        default_role = _field_default(item, _role_key_field(item))
        defaults.setdefault(default_role, []).append(item["type_key"])

    missing = sorted(set(role_catalog.ROLES) - set(defaults))
    assert missing == [], f"这些角色没有专属类型：{missing}"
    for role_key, type_keys in defaults.items():
        assert type_keys, role_key
        assert len(type_keys) == 1, f"{role_key} 有多个专属类型：{type_keys}"

    # 40 个角色落在矩阵里，另外 15 个落在改造前那批角色类型上
    matrix_roles = {row[2] for row in ROLE_TYPE_MATRIX}
    legacy_role_types = {
        item["type_key"] for item in ROLE_TYPE_ITEMS if item["type_key"] not in MATRIX_TYPE_KEYS
    }
    legacy_roles = {
        _field_default(TYPES_BY_KEY[key], _role_key_field(TYPES_BY_KEY[key]))
        for key in legacy_role_types
    }
    assert len(matrix_roles) == 40
    assert len(legacy_role_types) == 15
    assert set(defaults) == matrix_roles | legacy_roles


def test_every_role_type_declares_role_key_first():
    """role_key 必须是第一个配置字段：画布最先要回答「这是谁的位置」。"""
    for item in ROLE_TYPE_ITEMS:
        assert item["config"][0]["key"] == "role_key", item["type_key"]
        assert item["executor_key"] == "role", item["type_key"]


# ---------------- 3. 一一对应 ----------------

def test_role_matrix_has_forty_unique_entries():
    assert len(ROLE_TYPE_MATRIX) == 40
    assert len(set(MATRIX_TYPE_KEYS)) == 40, "矩阵里 type_key 重复"
    for row in ROLE_TYPE_MATRIX:
        assert len(row) == 6, row
        type_key, name, role_key, description, kind, family = row
        assert type_key and name and description and kind and family, type_key
        assert role_key, type_key


def test_role_matrix_roles_exist_in_catalog():
    unknown = [
        (type_key, role_key)
        for type_key, _name, role_key, *_rest in ROLE_TYPE_MATRIX
        if role_key not in role_catalog.ROLES
    ]
    assert unknown == [], f"矩阵引用了不存在的角色：{unknown}"


def test_role_matrix_matches_type_role_map():
    """矩阵里的 (type_key, role_key) 与 `_TYPE_ROLE` 必须逐条一致，否则两处真相打架。"""
    mismatched = [
        (type_key, role_key, role_catalog._TYPE_ROLE.get(type_key))
        for type_key, _name, role_key, *_rest in ROLE_TYPE_MATRIX
        if role_catalog._TYPE_ROLE.get(type_key) != role_key
    ]
    assert mismatched == [], f"矩阵与 _TYPE_ROLE 不一致：{mismatched}"


# ---------------- 4. 配置默认值 ----------------

def test_role_type_config_defaults_follow_type_role_map():
    """每个角色类型的 role_key 默认值 = `_TYPE_ROLE[type_key]`，字段名的键是 default。"""
    mismatched = []
    for item in ROLE_TYPE_ITEMS:
        field = _role_key_field(item)
        actual = _field_default(item, field)
        expected = role_catalog._TYPE_ROLE.get(item["type_key"])
        if expected is None or actual != expected:
            mismatched.append((item["type_key"], actual, expected))
        assert field.get("type") == "text", item["type_key"]
        assert field.get("label"), item["type_key"]
    assert mismatched == [], f"role_key 默认值与 _TYPE_ROLE 不一致：{mismatched}"


def test_role_type_config_fields_are_unique_per_type():
    """registry.validate 会拦重复 key；这里提前把每一份 config 的键名摊开检查。"""
    duplicates: list[tuple[str, list[str]]] = []
    for item in ROLE_TYPE_ITEMS:
        keys = [f["key"] for f in item["config"]]
        repeated = sorted({key for key in keys if keys.count(key) > 1})
        if repeated:
            duplicates.append((item["type_key"], repeated))
    assert duplicates == [], f"配置字段重复：{duplicates}"


# ---------------- 5. 旧类型未被改动 ----------------

@pytest.mark.parametrize("type_key,executor_key", sorted(LEGACY_EXECUTORS.items()))
def test_legacy_type_keeps_its_executor(type_key: str, executor_key: str):
    assert TYPES_BY_KEY[type_key]["executor_key"] == executor_key


def test_legacy_types_are_not_role_types():
    """旧类型保留 prompt / command / noop / manual：角色只是补语义，不换执行方式。"""
    for type_key in LEGACY_TYPE_KEYS:
        item = TYPES_BY_KEY[type_key]
        assert item["executor_key"] in {"prompt", "command", "noop", "manual", "http",
                                        "timer", "fanout", "condition", "loop", "subflow"}
        assert item["type_key"] not in MATRIX_TYPE_KEYS
    assert TYPES_BY_KEY["core.pass"]["kind"] == "control"
    assert TYPES_BY_KEY["gate.human"]["kind"] == "wait"


# ---------------- 6. 分发冒烟 ----------------

@pytest.mark.parametrize("type_key", SMOKE_TYPE_KEYS)
def test_dispatch_routes_role_type_to_role_runtime(monkeypatch, type_key: str):
    """角色类型必须分派到 roles.runtime.run；没进库、走错原语都会在这里露出来。"""
    fake_run = AsyncMock(return_value={"summary": "ok"})
    monkeypatch.setattr(role_runtime, "run", fake_run)

    ctx = _ctx(type_key=type_key)
    result = asyncio.run(dispatch(ctx))

    assert result == {"summary": "ok"}
    assert fake_run.await_count == 1
    passed_ctx = fake_run.await_args.args[0]
    assert passed_ctx is ctx
    assert passed_ctx.type_key == type_key


def test_dispatch_smoke_covers_every_role_family():
    """抽样不能只落在一个家族：入口 / 控制 / 判定 / 人工 / 状态 / 治理各有一个。"""
    families = {family for type_key, _n, _r, _d, _k, family in ROLE_TYPE_MATRIX}
    sampled = {
        family
        for type_key, _n, _r, _d, _k, family in ROLE_TYPE_MATRIX
        if type_key in SMOKE_TYPE_KEYS
    }
    assert sampled == {"entrance", "control", "judge", "human", "state", "govern"}
    assert sampled <= families


# ---------------- 7. kind 合法性 ----------------

def test_every_type_has_a_known_kind():
    unknown = [(item["type_key"], item["kind"]) for item in BUILTIN_TYPES if item["kind"] not in KINDS]
    assert unknown == [], f"未知 kind：{unknown}"


@pytest.mark.parametrize("type_key,kind", sorted(EXPECTED_KINDS.items()))
def test_special_type_kinds(type_key: str, kind: str):
    assert TYPES_BY_KEY[type_key]["kind"] == kind


def test_role_types_keep_their_declared_kind():
    """矩阵里声明的 kind 必须原样落到类型上（wait / fanout / subflow 的意义就在这）。"""
    mismatched = [
        (type_key, kind, TYPES_BY_KEY[type_key]["kind"])
        for type_key, _name, _role, _desc, kind, _family in ROLE_TYPE_MATRIX
        if TYPES_BY_KEY[type_key]["kind"] != kind
    ]
    assert mismatched == [], f"矩阵声明的 kind 与类型不一致：{mismatched}"
