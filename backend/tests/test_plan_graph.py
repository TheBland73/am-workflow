"""纯计算层的单测：不建库、不启服务，直接给数据看结论。

这一层值得这么测的原因：图编译以前只能通过 ``POST /api/plans/{id}/compile``
间接验证，断言只能落在 HTTP 响应和库里的行上；现在形状、编号、坐标都能直接断言。

数据都是最小的：一个「空计划」、一个「三章节计划」、一个「已绑定计划」。

新形状（N = 开发节点数）恒为：

    Start ─并行→ Dev_1..N ─交付→ QA ─校验→ Guard ─裁决→ Gate ─通过→ End
                  ↑                  │                     │
                  └──── 返工 ────────┘                     └── 驳回 ─→ QA
"""
from __future__ import annotations

import pytest

from app.engine.plan_graph import (
    COLUMN_WIDTH,
    DEV_TYPE,
    EDGE_KINDS,
    GATE_TYPE,
    GUARD_TYPE,
    STAGE_TYPE,
    EdgeState,
    NodeState,
    PlanGraphError,
    TaskState,
    plan_graph,
)

FRAME_TYPES = ("entry.start", DEV_TYPE, STAGE_TYPE, GUARD_TYPE, GATE_TYPE, "entry.end")


def three_sections() -> tuple[list[NodeState], list[TaskState]]:
    """三个章节、每章两个任务，全部未绑定。"""
    tasks = [
        TaskState(index=index, node_uid=None, design_section=section)
        for index, section in enumerate(
            ["1 需求分析", "1 需求分析", "2 架构设计", "2 架构设计", "3 接口实现", "3 接口实现"]
        )
    ]
    return [], tasks


def _kinds(planned) -> dict[str, int]:
    kinds = dict.fromkeys(EDGE_KINDS, 0)
    for edge in planned.managed:
        kinds[edge[2]] += 1
    return kinds


def test_empty_plan_gets_one_node_per_type() -> None:
    planned = plan_graph([], [], layout=False)

    assert [node.type_key for node in planned.new_nodes] == list(FRAME_TYPES)
    # 空计划也走同一条形状：并行 + 交付 + 校验 + 裁决 + 通过 + 驳回 + 返工
    assert [edge[2] for edge in planned.managed] == [
        "parallel",
        "flow",
        "flow",
        "flow",
        "approve",
        "reject",
        "rework",
    ]
    assert planned.lanes != []
    assert [node.name for node in planned.new_nodes] == [
        "开始",
        "开发",
        "校验",
        "复核",
        "验收门",
        "结束",
    ]


def test_frame_uids_are_allocated_from_one() -> None:
    planned = plan_graph([], [], layout=False)
    assert [node.uid for node in planned.new_nodes] == ["N1", "N2", "N3", "N4", "N5", "N6"]


def test_existing_frames_are_reused_not_duplicated() -> None:
    nodes = [NodeState(uid="N1", type_key="entry.start", name="Start")]
    planned = plan_graph(nodes, [], layout=False)

    assert [node.uid for node in planned.new_nodes] == ["N2", "N3", "N4", "N5", "N6"]
    assert "entry.start" not in {node.type_key for node in planned.new_nodes}
    # 旧英文名改回类型名（force 编译时落地）
    assert planned.renames.get("N1") == "开始"
    # 复用后 Start 仍有出边：并行扇出到开发节点
    assert "N1" in {edge[0] for edge in planned.managed}


def test_default_group_by_type_mounts_every_task_on_one_dev_node() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks, layout=False)

    devs = [node for node in planned.new_nodes if node.type_key == DEV_TYPE]
    assert [dev.name for dev in devs] == ["开发"]
    # 所有任务都挂同一个开发节点：节点数是 6，不是 13
    assert planned.assignments == {index: devs[0].uid for index in range(6)}
    assert planned.lanes == [devs[0].uid]
    assert len(planned.new_nodes) == 6


def test_group_by_section_builds_one_dev_node_per_section() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks, layout=False, group_by="section")

    devs = [node for node in planned.new_nodes if node.type_key == DEV_TYPE]
    assert [dev.name for dev in devs] == ["开发 · 需求分析", "开发 · 架构设计", "开发 · 接口实现"]
    assert planned.assignments == {
        0: devs[0].uid,
        1: devs[0].uid,
        2: devs[1].uid,
        3: devs[1].uid,
        4: devs[2].uid,
        5: devs[2].uid,
    }
    assert len(planned.lanes) == 3


def test_edge_counts_follow_three_n_plus_four() -> None:
    for group_by, devs in (("type", 1), ("section", 3)):
        nodes, tasks = three_sections()
        planned = plan_graph(nodes, tasks, layout=False, group_by=group_by)
        assert len(planned.managed) == 3 * devs + 4
        kinds = _kinds(planned)
        assert kinds["parallel"] == devs
        assert kinds["flow"] == devs + 2  # 交付 N + 校验 1 + 裁决 1
        assert kinds["rework"] == devs
        assert kinds["reject"] == 1
        assert kinds["approve"] == 1
        # 不再有 join 与第二套回退：旧图的 4N+4 里有两条回退扇出
        assert kinds["join"] == 0


def test_every_edge_has_a_runtime_meaning() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks, layout=False)
    labels = {edge[3] for edge in planned.managed}
    assert labels == {"并行", "交付", "校验", "裁决", "通过", "驳回", "返工"}
    # 条件只在需要判定的回退/放行边上出现
    conditioned = {edge[2] for edge in planned.managed if edge[4]}
    assert conditioned == {"approve", "reject", "rework"}


def test_tasks_already_bound_to_a_dev_node_are_reused() -> None:
    nodes = [NodeState(uid="N6", type_key=DEV_TYPE, name="开发")]
    tasks = [TaskState(index=0, node_uid="N6", design_section="支付模块")]
    planned = plan_graph(nodes, tasks, layout=False)

    assert planned.lanes == ["N6"]
    assert planned.assignments == {}
    # 骨架补齐：开始 / 校验 / 复核 / 验收门 / 结束
    assert [node.type_key for node in planned.new_nodes] == [
        "entry.start",
        STAGE_TYPE,
        GUARD_TYPE,
        GATE_TYPE,
        "entry.end",
    ]


def test_legacy_section_named_dev_node_is_renamed_to_its_type() -> None:
    nodes = [NodeState(uid="N2", type_key=DEV_TYPE, name="2 模块划分（ui 行）", role_key="dev")]
    tasks = [TaskState(index=0, node_uid="N2", design_section="2 模块划分（ui 行）")]
    planned = plan_graph(nodes, tasks, layout=False)

    assert planned.lanes == ["N2"]
    assert planned.renames == {"N2": "开发"}


def test_legacy_lane_gates_and_merge_are_retired() -> None:
    nodes = [
        NodeState(uid="N1", type_key="entry.start", name="Start"),
        NodeState(uid="N2", type_key=DEV_TYPE, name="开发"),
        NodeState(uid="N3", type_key=STAGE_TYPE, name="模块划分（ui 行）· QA Gate"),
        NodeState(uid="N4", type_key="control.merger", name="Merge"),
        NodeState(uid="N5", type_key=GUARD_TYPE, name="Spec Integrity Guard"),
        NodeState(uid="N6", type_key=GATE_TYPE, name="Acceptance Gate"),
        NodeState(uid="N7", type_key="entry.end", name="End"),
    ]
    planned = plan_graph(nodes, [], layout=False)

    # 旧的 QA 门被复用成唯一的「校验」节点（按类型复用优先于退休）；Merge 不在新形状里 → 退休
    assert set(planned.retire) == {"N4"}
    assert planned.renames.get("N3") == "校验"
    assert {node.uid for node in planned.nodes if node.uid not in planned.retire} == {
        "N1",
        "N2",
        "N3",
        "N5",
        "N6",
        "N7",
    }
    assert planned.renames.get("N5") == "复核"
    assert planned.renames.get("N6") == "验收门"


def test_plan_graph_is_deterministic() -> None:
    nodes, tasks = three_sections()
    first = plan_graph(nodes, tasks)
    second = plan_graph(nodes, tasks)

    assert first.managed == second.managed
    assert first.positions == second.positions
    assert [node.uid for node in first.new_nodes] == [node.uid for node in second.new_nodes]


def test_layout_puts_each_stage_in_its_own_column() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks)
    by_type = {node.type_key: node.uid for node in planned.new_nodes}

    columns = {uid: planned.positions[uid][0] for uid in by_type.values()}
    # 开始 → 开发 → 校验 → 复核 → 验收门 → 结束，一列一个阶段
    assert [
        columns[by_type[key]]
        for key in ("entry.start", DEV_TYPE, STAGE_TYPE, GUARD_TYPE, GATE_TYPE, "entry.end")
    ] == [0.0, COLUMN_WIDTH, 2 * COLUMN_WIDTH, 3 * COLUMN_WIDTH, 4 * COLUMN_WIDTH, 5 * COLUMN_WIDTH]
    assert planned.positions[by_type["entry.start"]][1] == 0.0
    assert all(x % COLUMN_WIDTH == 0 for x, _y in planned.positions.values())


def test_unknown_group_by_is_rejected() -> None:
    with pytest.raises(PlanGraphError, match="group_by"):
        plan_graph([], [], layout=False, group_by="module")


def test_manual_edges_are_kept_and_not_repeated() -> None:
    manual = EdgeState(
        index=0, from_node="N1", to_node="N2", kind="flow", label="手加", condition="x == 1"
    )
    planned = plan_graph([], [], [manual], layout=False)

    assert [edge.index for edge in planned.manual] == [0]
    assert "m" not in {edge[3] for edge in planned.managed}
    assert manual.as_tuple() not in planned.managed


def test_self_loop_is_rejected() -> None:
    loop = EdgeState(index=0, from_node="N2", to_node="N2", kind="flow")
    with pytest.raises(PlanGraphError, match="self-loop"):
        plan_graph([], [], [loop], layout=False)


def test_unknown_edge_kind_is_rejected() -> None:
    bogus = EdgeState(index=0, from_node="N2", to_node="N3", kind="teleport")
    with pytest.raises(PlanGraphError, match="unsupported edge kind"):
        plan_graph([], [], [bogus], layout=False)


def test_forward_cycle_is_rejected() -> None:
    # 形状里已有 N1→N2→N3；再手加一条 N3→N1 就成环
    back = EdgeState(index=0, from_node="N3", to_node="N1", kind="flow")
    with pytest.raises(PlanGraphError, match="cycle"):
        plan_graph([], [], [back], layout=False)


def test_duplicate_manual_edge_is_rejected() -> None:
    first = EdgeState(index=0, from_node="N1", to_node="N3", kind="parallel")
    second = EdgeState(index=1, from_node="N1", to_node="N3", kind="parallel")
    with pytest.raises(PlanGraphError, match="duplicate"):
        plan_graph([], [], [first, second], layout=False)
