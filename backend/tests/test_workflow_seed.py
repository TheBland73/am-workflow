"""流程定义的内置投影：用户改过的定义必须活过重启。

这一组用例锁的是三条语义（对应 seed_defaults 的三条分支）：
1. 库里没有 → 插入，并记下模板指纹；
2. 指纹一致（没人改过）→ 跟随模板文件升级；
3. 指纹不一致（PUT 过）→ 完全保留，重启后仍是用户的版本。
附带覆盖老库首次迁移的两种状态（version=1 接管 / version>1 只认领基线）。
"""
from __future__ import annotations

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Workflow
from app.engine.templates import (
    definition_fingerprint,
    load_definition,
    seed_defaults,
)

KEY = "sdlc_v1"


@pytest.fixture(autouse=True)
def _fresh():
    """共享临时库里 workflows 可能被 runs 外键引用，所以只重置行内容、不删行。"""
    init_db()
    seed_defaults()
    definition = load_definition()
    _set({**definition}, version=1, builtin_hash=definition_fingerprint(definition))
    yield


def _row() -> Workflow | None:
    with session_scope() as s:
        return s.query(Workflow).filter(Workflow.template_key == KEY).one_or_none()


def _set(definition: dict, version: int, builtin_hash: str | None) -> None:
    """把库里的定义改造成指定状态（upsert，不删除行）。"""
    with session_scope() as s:
        row = s.query(Workflow).filter(Workflow.template_key == KEY).one_or_none()
        if row is None:
            s.add(
                Workflow(
                    name="自定义流程",
                    template_key=KEY,
                    definition_json=definition,
                    version=version,
                    builtin_hash=builtin_hash,
                )
            )
            return
        row.name = "自定义流程"
        row.definition_json = definition
        row.version = version
        row.builtin_hash = builtin_hash


def test_seed_inserts_with_fingerprint():
    definition = load_definition()
    seed_defaults()

    row = _row()
    assert row is not None
    assert row.builtin_hash == definition_fingerprint(definition)
    assert row.definition_json == definition
    assert row.version == 1


def test_seed_is_idempotent():
    seed_defaults()
    first = definition_fingerprint(_row().definition_json)
    seed_defaults()
    assert definition_fingerprint(_row().definition_json) == first


def test_user_edited_definition_survives_restart():
    original = load_definition()
    edited = {**original, "name": "我的流程"}
    _set(edited, version=4, builtin_hash=definition_fingerprint(original))

    seed_defaults()

    row = _row()
    assert row.definition_json["name"] == "我的流程"
    assert row.version == 4
    # 基线指针保持不变：以后模板文件再改也不能覆盖用户内容
    assert row.builtin_hash == definition_fingerprint(original)


def test_unedited_definition_follows_file_upgrade(monkeypatch):
    """没人改过时，模板文件升级应当被投影进库（这是内置定义的升级路径）。"""
    original = load_definition()
    seed_defaults()

    upgraded = {**original, "name": "SDLC v2"}
    monkeypatch.setattr("app.engine.templates.load_definition", lambda key=KEY: upgraded)
    seed_defaults()

    row = _row()
    assert row.definition_json["name"] == "SDLC v2"
    assert row.builtin_hash == definition_fingerprint(upgraded)
    # 模板升级也是一次写入：version 从 1 递增到 2，界面据此能看出「这一版从哪来」
    assert row.version == 2


def test_legacy_row_without_hash_is_adopted():
    """老库第一次启动：还没 builtin_hash、也没人 PUT 过 → 接管成模板内容。"""
    original = load_definition()
    _set({**original, "name": "旧内容"}, version=1, builtin_hash=None)

    seed_defaults()

    row = _row()
    assert row.definition_json["name"] == original.get("name")
    assert row.builtin_hash == definition_fingerprint(original)


def test_legacy_row_already_edited_only_claims_baseline():
    """老库 + 已经被 PUT 过（version>1）：只认领基线，内容一个字节都不动。"""
    original = load_definition()
    edited = {**original, "name": "用户改的"}
    _set(edited, version=3, builtin_hash=None)

    seed_defaults()

    row = _row()
    assert row.definition_json["name"] == "用户改的"
    assert row.builtin_hash == definition_fingerprint(original)
