"""纯计算层的单测：不建库、不启服务，直接给数据看结论。

这一层值得这么测的原因：图编译以前只能通过 ``POST /api/plans/{id}/compile``
间接验证，断言只能落在 HTTP 响应和库里的行上；现在形状、编号、坐标都能直接断言。

数据都是最小的：一个「空计划」、一个「三章节计划」、一个「已绑定计划」。
"""
from __future__ import annotations

import pytest

from app.engine.plan_graph import (
    COLUMN_WIDTH,
    EDGE_KINDS,
    LANE_QA_SUFFIX,
    LANE_QA_TYPE,
    LANE_TYPE,
    EdgeState,
    NodeState,
    PlanGraphError,
    TaskState,
    plan_graph,
)

FRAME_TYPES = ("entry.start", "control.merger", "judge.senior", "human.gate", "entry.end")


def three_sections() -> tuple[list[NodeState], list[TaskState]]:
    """三个章节、每章两个任务，全部未绑定。"""
    tasks = [
        TaskState(index=index, node_uid=None, design_section=section)
        for index, section in enumerate(
            ["1 需求分析", "1 需求分析", "2 架构设计", "2 架构设计", "3 接口实现", "3 接口实现"]
        )
    ]
    return [], tasks


def test_empty_plan_only_gets_frame_nodes() -> None:
    planned = plan_graph([], [], layout=False)

    assert [node.type_key for node in planned.new_nodes] == list(FRAME_TYPES)
    # 没有车道时只剩「汇合 → 判定 → 人审 → 结束」加一条驳回
    assert [edge[2] for edge in planned.managed] == ["flow", "flow", "approve", "reject"]
    assert planned.lanes == []
    assert planned.assignments == {}


def test_frame_uids_are_allocated_from_one() -> None:
    planned = plan_graph([], [], layout=False)
    assert [node.uid for node in planned.new_nodes] == ["N1", "N2", "N3", "N4", "N5"]


def test_existing_frames_are_reused_not_duplicated() -> None:
    nodes = [NodeState(uid="N1", type_key="entry.start", name="Start")]
    planned = plan_graph(nodes, [], layout=False)

    assert [node.uid for node in planned.new_nodes] == ["N2", "N3", "N4", "N5"]
    # Start 被复用：新节点里没有 entry.start，骨架边的起点都是既有的 N1
    assert "entry.start" not in {node.type_key for node in planned.new_nodes}
    # 没有车道，Start 没有出边；骨架边从既有的 N2(Merge) 开始
    assert "N1" not in {edge[0] for edge in planned.managed}


def test_three_sections_build_three_lanes_and_three_qa_gates() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks, layout=False)

    lanes = [node for node in planned.new_nodes if node.type_key == LANE_TYPE]
    qa_gates = [node for node in planned.new_nodes if node.type_key == LANE_QA_TYPE]
    assert [lane.name for lane in lanes] == ["需求分析", "架构设计", "接口实现"]
    assert [gate.name for gate in qa_gates] == [
        f"需求分析{LANE_QA_SUFFIX}",
        f"架构设计{LANE_QA_SUFFIX}",
        f"接口实现{LANE_QA_SUFFIX}",
    ]
    # 6 个未绑定任务按章节聚合成 3 条车道，每章两个任务都挂到同一条
    assert planned.assignments == {0: lanes[0].uid, 1: lanes[0].uid, 2: lanes[1].uid,
                                   3: lanes[1].uid, 4: lanes[2].uid, 5: lanes[2].uid}
    assert len(planned.lanes) == 3


def test_edge_shape_and_counts_match_the_documented_graph() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks, layout=False)

    kinds = dict.fromkeys(EDGE_KINDS, 0)
    for edge in planned.managed:
        kinds[edge[2]] += 1

    # 3 车道：3 扇出 + 3 REVIEW + 3 JOIN + 3 门回退 + 3 判定回退
    # 固定部分：汇合→判定、判定→人审、人审→结束（approve）、人审→判定（reject）
    assert kinds == {"flow": 5, "parallel": 3, "join": 3, "rework": 6, "reject": 1, "approve": 1}
    assert len(planned.managed) == 19
    assert len(planned.new_nodes) == 11  # 5 骨架 + 3 车道 + 3 QA 门


def test_tasks_already_bound_to_nodes_reuse_them() -> None:
    nodes = [NodeState(uid="N6", type_key="agent.task", name="支付模块")]
    tasks = [TaskState(index=0, node_uid="N6", design_section="支付模块")]
    planned = plan_graph(nodes, tasks, layout=False)

    # 只剩骨架 + 给这条车道配的一个 QA 门，没有新车道
    assert [node.type_key for node in planned.new_nodes] == [*FRAME_TYPES, LANE_QA_TYPE]
    assert planned.lanes == ["N6"]
    # 已经绑好的任务不再回填
    assert planned.assignments == {}


def test_same_section_name_reuses_existing_node() -> None:
    nodes = [NodeState(uid="N1", type_key=LANE_TYPE, name="接口实现", role_key="dev")]
    tasks = [TaskState(index=0, node_uid=None, design_section="3 接口实现")]
    planned = plan_graph(nodes, tasks, layout=False)

    # 序号前缀被 clean_name 去掉后同名 → 复用 N1，不再造第二条车道
    assert planned.lanes == ["N1"]
    assert planned.assignments == {0: "N1"}


def test_plan_graph_is_deterministic() -> None:
    nodes, tasks = three_sections()
    first = plan_graph(nodes, tasks)
    second = plan_graph(nodes, tasks)

    assert first.managed == second.managed
    assert first.positions == second.positions
    assert [node.uid for node in first.new_nodes] == [node.uid for node in second.new_nodes]


def test_layout_puts_start_left_of_merge() -> None:
    nodes, tasks = three_sections()
    planned = plan_graph(nodes, tasks)

    start = next(node for node in planned.new_nodes if node.type_key == "entry.start")
    merge = next(node for node in planned.new_nodes if node.type_key == "control.merger")
    end = next(node for node in planned.new_nodes if node.type_key == "entry.end")

    assert planned.positions[start.uid][0] == 0.0
    assert planned.positions[merge.uid][0] > planned.positions[start.uid][0]
    # End 通过 approve 边连过去，必须排在 Merge 右边，不能被排到第 0 列
    assert planned.positions[end.uid][0] > planned.positions[merge.uid][0]
    assert planned.positions[start.uid][1] == 0.0
    assert all(x % COLUMN_WIDTH == 0 for x, _y in planned.positions.values())


def test_manual_edges_are_kept_and_not_repeated() -> None:
    manual = EdgeState(
        index=0, from_node="N1", to_node="N2", kind="flow", label="手加", condition="x == 1"
    )
    planned = plan_graph([], [], [manual], layout=False)

    assert [edge.index for edge in planned.manual] == [0]
    assert "m" not in {edge[3] for edge in planned.managed}
    # 手加边参与校验，但不会进 managed（不会被覆盖标签）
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
    # 骨架里已有 N2(Merge) → N3(判定)；再手加一条 N3 → N2 就成环
    back = EdgeState(index=0, from_node="N3", to_node="N2", kind="flow")
    with pytest.raises(PlanGraphError, match="cycle"):
        plan_graph([], [], [back], layout=False)


def test_duplicate_manual_edge_is_rejected() -> None:
    # 两条一模一样的手加边：库里有唯一键兜底，这里也要在写库前拦住
    first = EdgeState(index=0, from_node="N2", to_node="N3", kind="parallel")
    second = EdgeState(index=1, from_node="N2", to_node="N3", kind="parallel")
    with pytest.raises(PlanGraphError, match="duplicate"):
        plan_graph([], [], [first, second], layout=False)
