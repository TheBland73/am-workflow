"""状态 key 登记处（P0-3 S2）的纯函数用例：不需要数据库。"""

from __future__ import annotations

import pytest

from app.engine import state_keys as sk


def test_registry_covers_the_two_channels_only() -> None:
    keys = [entry.key for entry in sk.entries()]
    assert len(keys) == 28, "登记表只收「下游真的会读」的键（S1 盘点 18 条 + S3 会议三协议收尾 10 条）"
    assert all(key.startswith((sk.ARTIFACT_PREFIX, sk.RESULT_PREFIX)) for key in keys)
    assert sum(1 for key in keys if key.startswith(sk.ARTIFACT_PREFIX)) == 6
    assert sum(1 for key in keys if key.startswith(sk.RESULT_PREFIX)) == 22


def test_builders_are_the_only_way_to_compose_keys() -> None:
    assert sk.kind("review") == "artifact:review"
    assert sk.result("verdict") == "result:verdict"
    assert sk.resolve("artifact:review").name == "review"
    assert sk.resolve("artifact:review").kind == "review"
    assert sk.resolve("result:verdict").is_artifact is False


def test_builders_reject_double_prefix_and_empty() -> None:
    with pytest.raises(sk.UndeclaredKey):
        sk.kind("")
    with pytest.raises(sk.UndeclaredKey):
        sk.result("artifact:review")


def test_unknown_namespace_is_rejected_with_a_hint() -> None:
    with pytest.raises(sk.UndeclaredKey) as caught:
        sk.resolve("status")
    assert "两条通道" in caught.value.hint


def test_unregistered_but_well_formed_key_gets_a_placeholder() -> None:
    """登记表不是白名单：少录一条不能把正常写入打死，拦截交给声明比对。"""
    entry = sk.resolve("result:whatever_new")
    assert entry.declared is False
    assert entry.reducer == "replace"


def test_reducers_are_declared_per_key() -> None:
    assert sk.reducer_of("result:issues") == "append"
    assert sk.reducer_of("result:rounds") == "max"
    assert sk.reducer_of("result:checkpoint") == "firstWrite"
    assert sk.reducer_of("artifact:review") == "replace"


def test_error_codes_are_stable() -> None:
    assert sk.UndeclaredKey.code == "key_undeclared"
    assert sk.UndeclaredRead.code == "read_undeclared"
    assert sk.UndeclaredWrite.code == "write_undeclared"
    assert sk.UnroutedBranch.code == "branch_unrouted"
    assert issubclass(sk.UndeclaredWrite, sk.StateContractError)


def test_internal_result_keys_are_not_state() -> None:
    """执行层回填的键不算状态，声明里写它们没有意义。"""
    for internal in ("summary", "tokens", "elapsed_s"):
        assert sk.result(internal) not in sk.REGISTRY
        assert internal in sk.INTERNAL_RESULT_KEYS
