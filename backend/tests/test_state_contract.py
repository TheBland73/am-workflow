"""状态契约的静态校验：八个错误码逐条钉住（P0-3 S4，ADR-0009 §5）。"""

from __future__ import annotations

from typing import Any

from app.engine.state_contract import (
    EDGE_CONDITION_UNKNOWN,
    MIXED_EDGE,
    NO_EXIT,
    OPEN_VOCAB,
    READ_BEFORE_WRITE,
    ROUTE_NOT_EXPORTED,
    UNDECLARED_READ,
    UNREACHABLE,
    WARNING_CODES,
    WRITE_NOBODY_READS,
    Issue,
    check,
)

T1 = "core.prompt"
T2 = "agent.task"
T3 = "branch.condition"


def types() -> dict[str, dict[str, Any]]:
    return {
        T1: {"reads": ["artifact:idea"], "writes": ["result:note"], "routes": []},
        T2: {"reads": ["artifact:design"], "writes": ["result:verdict", "result:issues"], "routes": []},
        T3: {"reads": ["result:verdict"], "writes": ["result:route"], "routes": ["pass", "block"]},
    }


def doc(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"nodes": nodes, "edges": edges}


def codes(issues: list[Issue]) -> list[str]:
    return [item.code for item in issues]


def test_clean_chain_has_no_issues() -> None:
    # a 无条件进 b；b 按 pass/block 两条条件边都汇到 c（分支都导出、只有一个出口）
    document = doc(
        [{"uid": "a", "type_key": T1}, {"uid": "b", "type_key": T3}, {"uid": "c", "type_key": T1}],
        [
            {"from": "a", "to": "b", "condition": ""},
            {"from": "b", "to": "c", "condition": "pass"},
            {"from": "b", "to": "c", "condition": "block"},
        ],
    )
    issues = check(document, types(), consumers={"result:note", "result:route", "result:issues"})
    assert issues == []


def test_instance_read_must_be_declared_by_type() -> None:
    document = doc(
        [{"uid": "a", "type_key": T1, "reads": ["artifact:requirement"]}],
        [],
    )
    issues = check(document, types(), consumers={"result:note"})
    assert UNDECLARED_READ in codes(issues)
    assert "artifact:requirement" in str(issues[0])


def test_read_before_write() -> None:
    # b 读 design，但写 design 的 c 在 b 的下游
    document = doc(
        [
            {"uid": "a", "type_key": T1},
            {"uid": "b", "type_key": T2, "reads": ["artifact:design"]},
            {"uid": "c", "type_key": T1, "writes": ["artifact:design"]},
        ],
        [{"from": "a", "to": "b", "condition": ""}, {"from": "b", "to": "c", "condition": ""}],
    )
    table = types()
    table[T1] = {"reads": [], "writes": ["result:note"], "routes": []}
    issues = check(document, table, consumers={"result:note", "result:verdict", "result:issues"})
    assert READ_BEFORE_WRITE in codes(issues)
    detail = next(item for item in issues if item.code == READ_BEFORE_WRITE)
    assert "artifact:design" in str(detail)


def test_write_nobody_reads_is_only_a_warning() -> None:
    document = doc([{"uid": "a", "type_key": T1}], [])
    issues = check(document, types(), consumers=set())
    orphan = [item for item in issues if item.code == WRITE_NOBODY_READS]
    assert orphan and all(item.level == "warning" for item in orphan)
    assert WRITE_NOBODY_READS in WARNING_CODES


def test_consumers_suppress_orphan_warning() -> None:
    document = doc([{"uid": "a", "type_key": T1}], [])
    issues = check(document, types(), consumers={"result:note"})
    assert WRITE_NOBODY_READS not in codes(issues)


def test_declared_routes_must_be_exported() -> None:
    document = doc([{"uid": "a", "type_key": T3}], [])
    issues = check(document, types(), consumers={"result:route"})
    assert ROUTE_NOT_EXPORTED in codes(issues)
    assert "pass" in str(issues[0]) and "block" in str(issues[0])


def test_edge_condition_must_be_declared() -> None:
    document = doc(
        [{"uid": "a", "type_key": T3}, {"uid": "b", "type_key": T1}, {"uid": "c", "type_key": T1}],
        [
            {"from": "a", "to": "b", "condition": "boom"},
            {"from": "a", "to": "c", "condition": "pass"},
        ],
    )
    issues = check(document, types(), consumers={"result:route", "result:note"})
    assert EDGE_CONDITION_UNKNOWN in codes(issues)
    detail = next(item for item in issues if item.code == EDGE_CONDITION_UNKNOWN)
    assert "boom" in str(detail)


def test_open_vocabulary_skips_condition_check() -> None:
    table = types()
    table[T3] = {"reads": [], "writes": ["result:route"], "routes": [OPEN_VOCAB]}
    document = doc(
        [{"uid": "a", "type_key": T3}, {"uid": "b", "type_key": T1}],
        [{"from": "a", "to": "b", "condition": "的任何值"}],
    )
    assert codes(check(document, table, consumers={"result:note", "result:route"})) == []


def test_empty_routes_rejects_any_condition() -> None:
    document = doc(
        [{"uid": "a", "type_key": T1}, {"uid": "b", "type_key": T1}],
        [{"from": "a", "to": "b", "condition": "pass"}],
    )
    assert EDGE_CONDITION_UNKNOWN in codes(check(document, types(), consumers={"result:note"}))


def test_mixed_edge_is_a_warning() -> None:
    document = doc(
        [{"uid": "a", "type_key": T1}, {"uid": "b", "type_key": T1}, {"uid": "c", "type_key": T1}],
        [
            {"from": "a", "to": "b", "condition": ""},
            {"from": "a", "to": "c", "condition": ""},
        ],
    )
    issues = check(document, types(), consumers={"result:note"})
    assert MIXED_EDGE not in codes(issues)  # 两条都无条件，不算混边

    document = doc(
        [{"uid": "a", "type_key": T3}, {"uid": "b", "type_key": T1}],
        [
            {"from": "a", "to": "b", "condition": "pass"},
            {"from": "a", "to": "b", "condition": ""},
        ],
    )
    issues = check(document, types(), consumers={"result:route", "result:note"})
    assert MIXED_EDGE in codes(issues)
    detail = next(item for item in issues if item.code == MIXED_EDGE)
    assert detail.level == "warning"  # 混边是味道，不是已证实的错


def test_unreachable_nodes() -> None:
    # 入度 0 的节点算入口；这里 a、b 互相成环，谁都不是入口 → 谁也走不到
    document = doc(
        [{"uid": "a", "type_key": T1}, {"uid": "b", "type_key": T1}],
        [{"from": "a", "to": "b", "condition": ""}, {"from": "b", "to": "a", "condition": ""}],
    )
    issues = check(document, types(), consumers={"result:note"})
    assert [item.node_uid for item in issues if item.code == UNREACHABLE] == ["a", "b"]


def test_two_exits_are_reported() -> None:
    document = doc(
        [{"uid": "a", "type_key": T1}, {"uid": "b", "type_key": T1}, {"uid": "c", "type_key": T1}],
        [{"from": "a", "to": "b", "condition": ""}, {"from": "a", "to": "c", "condition": ""}],
    )
    issues = check(document, types(), consumers={"result:note"})
    assert [item.node_uid for item in issues if item.code == NO_EXIT] == ["b", "c"]


def test_issue_str_carries_code_and_node() -> None:
    item = Issue(UNDECLARED_READ, "n1", "读了没声明的 key", "补声明")
    assert UNDECLARED_READ in str(item) and "n1" in str(item)
    assert item.level == "error"
