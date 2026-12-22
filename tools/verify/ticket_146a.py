#!/usr/bin/env python3
"""#146a 验收：human 节点 schema、[human] 配置与图冻结。

独立 verify-author 编写（D-098），离线、确定性、可重复运行；只经包根公开
API（``se.config.load_config``、``se.orchestrator.GraphBuilder / Orchestrator``）
使用被测代码，不 import ``se.orchestrator._internal``，不依赖网络 / 模型 /
真实 claude。

覆盖 acceptance：
1. 默认配置（human.enabled=false）产出的 workflow 与 v1 旧模板逐项一致，
   不含 human 节点，coding.v1 / test-code.v1 的 playbook nodes 保持原样，
   旧 graph.json 仍可被 seal_tasks 处理。
2. 临时 se.toml 启用 [human] 后，coding.v1 / test-code.v1 在 N_dec2 与
   N_merge 之间冻结 N_human_merge（type=human，字段等于配置，timeout 含
   seconds/on_timeout/default_action/escalate_roles），连通
   N_dec2(pass)→human→N_merge(pass)、human→N_end(fail)，无 N_dec2→N_merge
   直达 pass 边，旧节点保留且 N_human_merge 为追加节点。
3. 显式 human_nodes=[{playbook, node}] 可在 doc-design.v1 的 audit 之后、
   end 之前插入并校验连通；未知字段 / 非法 approval_type / 空 actions /
   空 allowed_roles / 非法 timeout / escalate 缺 escalate_roles / 未知
   playbook / discussion.v1 均抛 ValueError。
4. 非法 [human] 配置经公开 Orchestrator.run_to_completion 启动期失败：异常
   外抛、不派任何票、留下 run 目录（state.status=failed、tickets=[]、
   manifest.sealed_at 非空、events 含 run_failed 或 config_error）。
5. 默认模板下全部旧 playbook 键与旧非 human 节点内容保持不变。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from se.config import load_config
from se.orchestrator import GraphBuilder, Orchestrator

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_DOCS = (
    ("doc-proposal.v1", "proposal", "Proposal", "pm"),
    ("doc-requirement.v1", "requirement", "Requirement", "pm"),
    ("doc-spec.v1", "spec", "Spec", "pm"),
    ("doc-design.v1", "design", "Design", "architect"),
    ("doc-test.v1", "test", "Test", "tester"),
    ("task-plan.v1", "task", "Task", "planner"),
)
_PLAYBOOK_KEYS = {
    "discussion.v1",
    "doc-goal.v1",
    "evaluation.v1",
    "doc-proposal.v1",
    "doc-requirement.v1",
    "doc-spec.v1",
    "doc-design.v1",
    "doc-test.v1",
    "task-plan.v1",
    "coding.v1",
    "test-code.v1",
}
_CODING_NODES = [
    "N_coding_verify",
    "N_code",
    "N_fix",
    "N_gate",
    "N_dec1",
    "N_review",
    "N_dec2",
    "N_merge",
]
_TEST_CODE_NODES = [
    "N_test_code_verify",
    "N_code_test",
    "N_fix_test",
    "N_gate",
    "N_dec1",
    "N_review",
    "N_dec2",
    "N_merge",
]
_VALID_HUMAN_NODE: dict[str, Any] = {
    "id": "N_design_human",
    "type": "human",
    "label": "Design human review",
    "approval_type": "approval",
    "materials": ["diff", "design_section", "review"],
    "actions": ["approve", "reject", "supplement"],
    "allowed_roles": ["operator"],
    "timeout": {
        "seconds": 60,
        "on_timeout": "escalate",
        "default_action": "reject",
        "escalate_roles": ["lead"],
    },
}


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _load_json(path: Path) -> dict[str, Any]:
    _assert(path.is_file(), f"期望文件不存在：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise AssertionError(f"文件不是合法 JSON：{path}: {exc}") from exc
    _assert(isinstance(data, dict), f"文件顶层不是 JSON 对象：{path}")
    return data


def _edge_set(workflow: dict[str, Any]) -> set[tuple[str, str, str | None]]:
    result: set[tuple[str, str, str | None]] = set()
    for edge in workflow.get("edges", []):
        _assert(isinstance(edge, dict), f"workflow.edges 项不是对象：{edge!r}")
        result.add((str(edge.get("from")), str(edge.get("to")), edge.get("condition")))
    return result


def _expected_v1_workflow() -> dict[str, Any]:
    """Current v1 template as frozen before #146a (no human node)."""
    nodes: list[dict[str, Any]] = [
        {"id": "N_start", "type": "start", "label": "Start"},
        {"id": "N_end", "type": "end", "label": "End"},
        {
            "id": "N_discussion",
            "type": "discussion",
            "label": "Discussion",
            "ticket_kind": "discussion",
        },
        {"id": "N_discussion_verify", "type": "verify", "label": "Verify discussion output"},
    ]
    edges: list[tuple[str, str, str | None]] = [
        ("N_start", "N_discussion", None),
        ("N_discussion", "N_discussion_verify", None),
        ("N_discussion_verify", "N_end", None),
    ]
    playbooks: dict[str, Any] = {
        "discussion.v1": {
            "entry": "N_discussion",
            "retry_entry": "N_discussion",
            "nodes": ["N_discussion", "N_discussion_verify"],
        }
    }
    for name, slug, label, role in _DOCS:
        verify, execute, audit = (f"N_{slug}_{part}" for part in ("verify", "execute", "audit"))
        nodes.extend(
            [
                {"id": verify, "type": "verify", "label": f"Verify {label} inputs"},
                {
                    "id": execute,
                    "type": "execute",
                    "label": label,
                    "role": role,
                    "ticket_kind": "doc",
                },
                {"id": audit, "type": "verify", "label": f"Verify {label} output"},
            ]
        )
        playbooks[name] = {
            "entry": verify,
            "retry_entry": execute,
            "nodes": [verify, execute, audit],
        }
        edges.extend(
            [
                ("N_start", verify, None),
                (verify, execute, None),
                (execute, audit, None),
                (audit, "N_end", None),
            ]
        )
    nodes.extend(
        [
            {"id": "N_goal_verify", "type": "verify", "label": "Verify Goal inputs"},
            {
                "id": "N_goal_execute",
                "type": "execute",
                "label": "Goal",
                "role": "pm",
                "ticket_kind": "doc",
            },
            {"id": "N_goal_audit", "type": "verify", "label": "Verify Goal output"},
            {"id": "N_evaluation", "type": "evaluation", "label": "Evaluation"},
            {"id": "N_evaluation_verify", "type": "verify", "label": "Verify Evaluation output"},
        ]
    )
    playbooks["doc-goal.v1"] = {
        "entry": "N_goal_verify",
        "retry_entry": "N_goal_execute",
        "nodes": ["N_goal_verify", "N_goal_execute", "N_goal_audit"],
    }
    playbooks["evaluation.v1"] = {
        "entry": "N_evaluation",
        "retry_entry": "N_evaluation",
        "nodes": ["N_evaluation", "N_evaluation_verify"],
    }
    edges.extend(
        [
            ("N_start", "N_goal_verify", None),
            ("N_goal_verify", "N_goal_execute", None),
            ("N_goal_execute", "N_goal_audit", None),
            ("N_goal_audit", "N_end", None),
            ("N_start", "N_evaluation", None),
            ("N_evaluation", "N_evaluation_verify", None),
            ("N_evaluation_verify", "N_end", None),
        ]
    )
    nodes.extend(
        [
            {"id": "N_gate", "type": "gate", "label": "Gate"},
            {"id": "N_dec1", "type": "decision", "label": "Decide after gate"},
            {
                "id": "N_review",
                "type": "review",
                "label": "Reviewer",
                "role": "reviewer",
                "ticket_kind": "doc",
            },
            {"id": "N_dec2", "type": "decision", "label": "Decide after review"},
            {"id": "N_merge", "type": "merge", "label": "Merge"},
            {"id": "N_coding_verify", "type": "verify", "label": "Verify coding inputs"},
            {
                "id": "N_code",
                "type": "execute",
                "label": "Coder",
                "role": "coder",
                "ticket_kind": "coding",
            },
            {
                "id": "N_fix",
                "type": "rework",
                "label": "Fixer",
                "role": "fixer",
                "ticket_kind": "coding",
            },
            {
                "id": "N_test_code_verify",
                "type": "verify",
                "label": "Verify test-code inputs",
            },
            {
                "id": "N_code_test",
                "type": "execute",
                "label": "Coder",
                "role": "coder",
                "ticket_kind": "test-code",
            },
            {
                "id": "N_fix_test",
                "type": "rework",
                "label": "Fixer",
                "role": "fixer",
                "ticket_kind": "test-code",
            },
        ]
    )
    edges.extend(
        [
            ("N_gate", "N_dec1", None),
            ("N_dec1", "N_review", "pass"),
            ("N_dec1", "N_end", "fail"),
            ("N_review", "N_dec2", None),
            ("N_dec2", "N_merge", "pass"),
            ("N_dec2", "N_end", "fail"),
            ("N_merge", "N_end", None),
            ("N_start", "N_coding_verify", None),
            ("N_coding_verify", "N_code", None),
            ("N_code", "N_gate", None),
            ("N_start", "N_test_code_verify", None),
            ("N_test_code_verify", "N_code_test", None),
            ("N_code_test", "N_gate", None),
        ]
    )
    playbooks["coding.v1"] = {
        "entry": "N_coding_verify",
        "retry_entry": "N_fix",
        "nodes": list(_CODING_NODES),
    }
    playbooks["test-code.v1"] = {
        "entry": "N_test_code_verify",
        "retry_entry": "N_fix_test",
        "nodes": list(_TEST_CODE_NODES),
    }
    return {
        "nodes": nodes,
        "edges": [
            {"from": src, "to": dst, **({"condition": cond} if cond else {})}
            for src, dst, cond in edges
        ],
        "playbooks": playbooks,
    }


def _make_builder(run_dir: Path, **kwargs: Any) -> GraphBuilder:
    try:
        return GraphBuilder(run_dir, **kwargs)
    except TypeError as exc:
        raise AssertionError(
            f"GraphBuilder 未接受公开参数 {sorted(kwargs)}（#146a 能力尚未实现或签名不符）: {exc}"
        ) from exc


def _write_human_toml(path: Path, **overrides: Any) -> Path:
    values: dict[str, Any] = {
        "enabled": True,
        "approval_type": "approval",
        "materials": ["diff", "design_section", "review"],
        "actions": ["approve", "reject", "supplement"],
        "allowed_roles": ["operator", "reviewer"],
        "timeout_s": 60,
        "on_timeout": "escalate",
        "default_action": "reject",
        "escalate_roles": ["lead"],
    }
    values.update(overrides)
    lines = ["[human]"]
    for key, value in values.items():
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, str):
            rendered = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, list):
            rendered = "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in value) + "]"
        else:
            rendered = str(value)
        lines.append(f"{key} = {rendered}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def check_default_template_v1(tmp: Path) -> None:
    missing = tmp / "missing-se.toml"
    cfg = load_config(missing)
    human = getattr(cfg, "human", None)
    _assert(human is not None, "默认配置缺少 human 配置节（应默认 human.enabled=false）")
    _assert(
        getattr(human, "enabled", None) is False,
        f"默认配置 human.enabled 应为 false，实际 {getattr(human, 'enabled', None)!r}",
    )

    plain_dir = tmp / "a-default" / "run-plain"
    config_dir = tmp / "a-default" / "run-config"
    plain_path = GraphBuilder(plain_dir).freeze_template()
    config_path = _make_builder(config_dir, config=cfg).freeze_template()
    plain = _load_json(plain_path)["workflow"]
    configured = _load_json(config_path)["workflow"]
    _assert(
        plain == configured,
        "默认配置 GraphBuilder(config=load_config(缺失文件)) 产出的 workflow 与 GraphBuilder(run_dir) 不一致",
    )

    expected = _expected_v1_workflow()
    _assert(
        plain["nodes"] == expected["nodes"],
        f"默认模板 nodes 与 v1 不一致：实际 {plain['nodes']!r}",
    )
    _assert(
        _edge_set(plain) == _edge_set(expected) and len(plain["edges"]) == len(expected["edges"]),
        "默认模板 edges 与 v1 不一致",
    )
    _assert(
        plain["playbooks"] == expected["playbooks"],
        f"默认模板 playbooks 与 v1 不一致：实际 {plain['playbooks']!r}",
    )
    _assert(
        all(node.get("type") != "human" for node in plain["nodes"]),
        "默认模板（human.enabled=false）不得包含 type=human 节点",
    )
    _assert(
        plain["playbooks"]["coding.v1"]["nodes"] == _CODING_NODES,
        f"coding.v1 playbook nodes 被改动：{plain['playbooks']['coding.v1']['nodes']!r}",
    )
    _assert(
        plain["playbooks"]["test-code.v1"]["nodes"] == _TEST_CODE_NODES,
        f"test-code.v1 playbook nodes 被改动：{plain['playbooks']['test-code.v1']['nodes']!r}",
    )
    node_types = {node["id"]: node.get("type") for node in plain["nodes"]}
    _assert(
        not any(
            edge.get("from") == "N_dec2"
            and edge.get("condition") == "pass"
            and node_types.get(edge.get("to")) == "human"
            for edge in plain["edges"]
        ),
        "默认模板不应存在 N_dec2(pass) 指向 human 节点的边",
    )

    task = {
        "id": "T1.1",
        "phase": "P1",
        "kind": "coding",
        "playbook": "coding.v1",
        "deps": ["P-TASK"],
        "allowed_files": ["src/app.py"],
        "anchors": {"design_section": "1"},
    }
    sealed_path = GraphBuilder(plain_dir).seal_tasks([task])
    sealed = _load_json(sealed_path)
    _assert(
        [item["id"] for item in sealed.get("tasks", [])][-1:] == ["T1.1"],
        f"旧格式 graph.json seal_tasks 未追加 T1.1：{sealed.get('tasks')!r}",
    )
    _assert(
        isinstance(sealed.get("task_graph_sealed_at"), str)
        and bool(sealed["task_graph_sealed_at"].strip()),
        f"旧格式 graph.json seal_tasks 未写入 task_graph_sealed_at：{sealed.get('task_graph_sealed_at')!r}",
    )


def check_human_enabled_graph(tmp: Path) -> None:
    toml_path = _write_human_toml(tmp / "b-human" / "se.toml")
    try:
        cfg = load_config(toml_path)
    except Exception as exc:
        raise AssertionError(
            f"load_config 未能加载合法 [human] 配置：{type(exc).__name__}: {exc}"
        ) from exc
    human = getattr(cfg, "human", None)
    _assert(human is not None, "load_config 未产出 human 配置对象")
    _assert(
        getattr(human, "enabled", None) is True,
        f"[human] enabled=true 未生效：{getattr(human, 'enabled', None)!r}",
    )

    run_dir = tmp / "b-human" / "run"
    graph_path = _make_builder(run_dir, config=cfg).freeze_template()
    workflow = _load_json(graph_path)["workflow"]
    node_map = {node.get("id"): node for node in workflow["nodes"]}
    human_node = node_map.get("N_human_merge")
    _assert(
        isinstance(human_node, dict) and human_node.get("type") == "human",
        f"启用 [human] 后缺少 id=N_human_merge、type=human 的节点：{node_map.keys()!r}",
    )
    _assert(
        human_node.get("approval_type") == "approval",
        f"N_human_merge.approval_type 不符：{human_node.get('approval_type')!r}",
    )
    for field, expected_value in (
        ("materials", ["diff", "design_section", "review"]),
        ("actions", ["approve", "reject", "supplement"]),
        ("allowed_roles", ["operator", "reviewer"]),
    ):
        value = human_node.get(field)
        _assert(isinstance(value, list), f"N_human_merge.{field} 应为 list，实际 {value!r}")
        _assert(value == expected_value, f"N_human_merge.{field} 与配置不符：{value!r}")
    timeout = human_node.get("timeout")
    _assert(isinstance(timeout, dict), f"N_human_merge.timeout 应为对象，实际 {timeout!r}")
    _assert(timeout.get("seconds") == 60, f"timeout.seconds 应为 60：{timeout!r}")
    _assert(
        timeout.get("on_timeout") == "escalate",
        f"timeout.on_timeout 应为 escalate：{timeout!r}",
    )
    _assert(
        timeout.get("default_action") == "reject",
        f"timeout.default_action 应为 reject：{timeout!r}",
    )
    escalate_roles = timeout.get("escalate_roles")
    _assert(
        isinstance(escalate_roles, list) and escalate_roles == ["lead"],
        f"timeout.escalate_roles 应为 ['lead']：{timeout!r}",
    )

    expected = _expected_v1_workflow()
    old_ids = {node["id"] for node in expected["nodes"]}
    _assert(
        old_ids <= set(node_map),
        f"启用 [human] 后旧节点丢失：{sorted(old_ids - set(node_map))!r}",
    )
    old_preserved = [node for node in workflow["nodes"] if node.get("id") != "N_human_merge"]
    _assert(
        old_preserved == expected["nodes"],
        "启用 [human] 后旧节点内容 / 顺序发生变化",
    )
    _assert(
        len(workflow["nodes"]) == len(expected["nodes"]) + 1,
        f"启用 [human] 后应只追加 N_human_merge 一个节点，实际节点数 {len(workflow['nodes'])}",
    )

    for playbook_name, old_nodes in (
        ("coding.v1", _CODING_NODES),
        ("test-code.v1", _TEST_CODE_NODES),
    ):
        playbook = workflow["playbooks"].get(playbook_name)
        _assert(isinstance(playbook, dict), f"缺少 playbook {playbook_name}")
        nodes = playbook.get("nodes", [])
        _assert(
            nodes.count("N_human_merge") == 1,
            f"{playbook_name} playbook nodes 未包含 N_human_merge：{nodes!r}",
        )
        _assert(
            "N_dec2" in nodes and "N_merge" in nodes,
            f"{playbook_name} playbook nodes 缺少 N_dec2/N_merge：{nodes!r}",
        )
        idx_dec2, idx_human, idx_merge = (
            nodes.index("N_dec2"),
            nodes.index("N_human_merge"),
            nodes.index("N_merge"),
        )
        _assert(
            idx_dec2 < idx_human < idx_merge,
            f"{playbook_name} 中 N_human_merge 应位于 N_dec2 与 N_merge 之间：{nodes!r}",
        )
        _assert(
            [node for node in nodes if node != "N_human_merge"] == old_nodes,
            f"{playbook_name} 旧 playbook nodes 未保持原样：{nodes!r}",
        )

    edges = _edge_set(workflow)
    for edge in (
        ("N_dec2", "N_human_merge", "pass"),
        ("N_human_merge", "N_merge", "pass"),
        ("N_human_merge", "N_end", "fail"),
    ):
        _assert(edge in edges, f"启用 [human] 后缺少边 {edge!r}；现有边：{sorted(edges)!r}")
    _assert(
        ("N_dec2", "N_merge", "pass") not in edges,
        "启用 [human] 后仍存在 N_dec2→N_merge(pass) 直达边",
    )


def _expect_value_error(tmp: Path, name: str, human_nodes: list[dict[str, Any]]) -> None:
    run_dir = tmp / "c-invalid" / name
    try:
        builder = GraphBuilder(run_dir, human_nodes=human_nodes)
        builder.freeze_template()
    except ValueError:
        return
    except TypeError as exc:
        raise AssertionError(
            f"GraphBuilder 拒绝非法 human 定义 {name} 时抛 TypeError 而非 ValueError"
            f"（或 human_nodes 参数尚未实现）: {exc}"
        ) from exc
    raise AssertionError(f"GraphBuilder 未拒绝非法 human 定义 {name}（期望 ValueError）")


def check_explicit_human_nodes(tmp: Path) -> None:
    run_dir = tmp / "c-explicit" / "run-valid"
    human_nodes = [{"playbook": "doc-design.v1", "node": copy.deepcopy(_VALID_HUMAN_NODE)}]
    graph_path = _make_builder(run_dir, human_nodes=human_nodes).freeze_template()
    workflow = _load_json(graph_path)["workflow"]
    node_map = {node.get("id"): node for node in workflow["nodes"]}
    human_node = node_map.get("N_design_human")
    _assert(
        isinstance(human_node, dict),
        f"显式 human_nodes 未在 workflow.nodes 中插入 N_design_human：{node_map.keys()!r}",
    )
    for key, expected_value in _VALID_HUMAN_NODE.items():
        _assert(
            human_node.get(key) == expected_value,
            f"显式 human 节点字段 {key} 不符：实际 {human_node.get(key)!r}，期望 {expected_value!r}",
        )
    design = workflow["playbooks"].get("doc-design.v1")
    _assert(isinstance(design, dict), "缺少 doc-design.v1 playbook")
    nodes = design.get("nodes", [])
    for old_node in ("N_design_verify", "N_design_execute", "N_design_audit"):
        _assert(old_node in nodes, f"doc-design.v1 旧节点 {old_node} 丢失：{nodes!r}")
    _assert(
        "N_design_human" in nodes,
        f"doc-design.v1 playbook nodes 未包含 N_design_human：{nodes!r}",
    )
    _assert(
        nodes.index("N_design_audit") < nodes.index("N_design_human"),
        f"N_design_human 应位于 N_design_audit 之后：{nodes!r}",
    )
    edges = _edge_set(workflow)
    _assert(
        any(
            src == "N_design_audit" and dst == "N_design_human" and cond in (None, "pass")
            for src, dst, cond in edges
        ),
        f"doc-design.v1 缺少 N_design_audit→N_design_human 边：{sorted(edges)!r}",
    )
    _assert(
        any(
            src == "N_design_human" and dst == "N_end" and cond in (None, "pass")
            for src, dst, cond in edges
        ),
        f"doc-design.v1 缺少 N_design_human→N_end 边：{sorted(edges)!r}",
    )

    def variant(mutator: Any) -> dict[str, Any]:
        node = copy.deepcopy(_VALID_HUMAN_NODE)
        mutator(node)
        return node

    cases: list[tuple[str, str, dict[str, Any]]] = []

    def add_case(name: str, playbook: str, node: dict[str, Any]) -> None:
        cases.append((name, playbook, node))

    add_case(
        "unknown-field",
        "doc-design.v1",
        variant(lambda node: node.__setitem__("bogus", "x")),
    )
    add_case(
        "bad-approval-type",
        "doc-design.v1",
        variant(lambda node: node.__setitem__("approval_type", "bogus")),
    )
    add_case(
        "empty-actions",
        "doc-design.v1",
        variant(lambda node: node.__setitem__("actions", [])),
    )
    add_case(
        "empty-allowed-roles",
        "doc-design.v1",
        variant(lambda node: node.__setitem__("allowed_roles", [])),
    )
    add_case(
        "bad-timeout-seconds",
        "doc-design.v1",
        variant(lambda node: node["timeout"].__setitem__("seconds", 0)),
    )
    add_case(
        "bad-on-timeout",
        "doc-design.v1",
        variant(lambda node: node["timeout"].__setitem__("on_timeout", "bogus")),
    )
    add_case(
        "escalate-empty-roles",
        "doc-design.v1",
        variant(lambda node: node["timeout"].__setitem__("escalate_roles", [])),
    )

    def remove_escalate(node: dict[str, Any]) -> None:
        node["timeout"].pop("escalate_roles", None)

    add_case("escalate-missing-roles", "doc-design.v1", variant(remove_escalate))
    add_case("unknown-playbook", "unknown.v1", copy.deepcopy(_VALID_HUMAN_NODE))
    discussion_node = copy.deepcopy(_VALID_HUMAN_NODE)
    discussion_node["id"] = "N_discussion_human"
    add_case("discussion-unsupported", "discussion.v1", discussion_node)

    for name, playbook, node in cases:
        _expect_value_error(tmp, name, [{"playbook": playbook, "node": node}])


class _FakeExecutor:
    """最小本地 fake executor（启动期失败不应调用它）。"""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    def run(self, ticket: Any, run_dir: Path, *, on_start: Any = None) -> dict[str, Any]:
        del run_dir, on_start
        self.calls.append(ticket)
        return {}


def _check_invalid_config_case(
    tmp: Path,
    name: str,
    *,
    replace_human: dict[str, Any] | None = None,
    **overrides: Any,
) -> None:
    case_dir = tmp / "d-invalid" / name
    toml_path = _write_human_toml(case_dir / "se.toml", **overrides)
    try:
        cfg = load_config(toml_path)
    except (ValueError, TypeError) as exc:
        if replace_human is None:
            raise AssertionError(
                f"非法 [human] 配置 {name} 应在 Orchestrator.run_to_completion 启动期失败并"
                f"留下 failed/sealed run，不应在 load_config 阶段直接拒绝: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        # 该非法值可能已被 load_config 的类型/范围校验更早拦截；改用合法配置
        # + dataclasses.replace 构造同一非法配置对象，覆盖 Orchestrator 启动期校验。
        valid = load_config(_write_human_toml(case_dir / "se-valid.toml"))
        cfg = dataclasses.replace(valid, human=dataclasses.replace(valid.human, **replace_human))

    runs_dir = case_dir / "runs"
    fake = _FakeExecutor()
    probe_calls: list[Any] = []

    def probe(ticket: Any, run_dir: Path) -> int:
        probe_calls.append((ticket, run_dir))
        return 0

    try:
        orchestrator = Orchestrator(runs_dir, config=cfg, executor=fake, probe=probe)
    except TypeError as exc:
        raise AssertionError(f"Orchestrator 不接受 config/executor/probe 公开参数: {exc}") from exc

    raised: Exception | None = None
    try:
        orchestrator.run_to_completion("idea")
    except Exception as exc:
        raised = exc
    _assert(
        raised is not None,
        f"非法 [human] 配置 {name} 经 Orchestrator.run_to_completion 未抛异常（异常不得被吞掉）",
    )

    run_dirs = (
        [
            item
            for item in sorted(runs_dir.iterdir())
            if item.is_dir() and (item / "state.json").is_file()
        ]
        if runs_dir.is_dir()
        else []
    )
    _assert(
        len(run_dirs) == 1,
        f"非法 [human] 配置 {name} 启动失败后应留下 1 个 run 目录，实际 {len(run_dirs)} 个："
        f"{[item.name for item in run_dirs]!r}",
    )
    run_dir = run_dirs[0]
    state = _load_json(run_dir / "state.json")
    _assert(
        state.get("status") == "failed",
        f"非法 [human] 配置 {name} 启动失败后 state.status 应为 failed，实际 {state.get('status')!r}",
    )
    _assert(
        state.get("tickets") == [],
        f"非法 [human] 配置 {name} 启动失败前不得派票：{state.get('tickets')!r}",
    )
    manifest = _load_json(run_dir / "manifest.json")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"非法 [human] 配置 {name} 启动失败后 manifest.sealed_at 应非空：{sealed_at!r}",
    )
    events_path = run_dir / "events.jsonl"
    _assert(events_path.is_file(), f"缺少 events.jsonl：{events_path}")
    event_names: set[str] = set()
    for line_no, line in enumerate(events_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"{events_path}:{line_no} 不是合法 JSON：{exc}") from exc
        if isinstance(event, dict):
            event_names.add(str(event.get("event")))
    _assert(
        "run_failed" in event_names or "config_error" in event_names,
        f"非法 [human] 配置 {name} 启动失败后 events.jsonl 缺少 run_failed/config_error："
        f"{sorted(event_names)!r}",
    )
    _assert(not fake.calls, f"非法 [human] 配置 {name} 不得调用 executor：{fake.calls!r}")
    _assert(not probe_calls, f"非法 [human] 配置 {name} 不得调用 probe：{probe_calls!r}")


def check_invalid_config_startup_failure(tmp: Path) -> None:
    _check_invalid_config_case(tmp, "bad-approval-type", approval_type="bogus")
    _check_invalid_config_case(
        tmp,
        "non-positive-timeout",
        replace_human={"timeout_s": -5},
        timeout_s=-5,
    )


def check_default_playbooks_preserved(tmp: Path) -> None:
    run_dir = tmp / "e-default" / "run"
    graph_path = GraphBuilder(run_dir).freeze_template()
    workflow = _load_json(graph_path)["workflow"]
    expected = _expected_v1_workflow()
    playbook_keys = set(workflow.get("playbooks", {}))
    _assert(
        _PLAYBOOK_KEYS <= playbook_keys,
        f"默认模板缺少旧 playbook 键：{sorted(_PLAYBOOK_KEYS - playbook_keys)!r}",
    )
    _assert(
        playbook_keys == _PLAYBOOK_KEYS,
        f"默认模板 playbook 集合与 v1 不一致：多出 {sorted(playbook_keys - _PLAYBOOK_KEYS)!r}",
    )
    for name, old_playbook in expected["playbooks"].items():
        _assert(
            workflow["playbooks"].get(name) == old_playbook,
            f"默认模板 playbook {name} 内容发生变化：{workflow['playbooks'].get(name)!r}",
        )
    node_map = {node.get("id"): node for node in workflow["nodes"]}
    for old_node in expected["nodes"]:
        _assert(
            node_map.get(old_node["id"]) == old_node,
            f"默认模板非 human 节点 {old_node['id']} 内容发生变化："
            f"{node_map.get(old_node['id'])!r}",
        )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="verify-146a-") as raw_tmp:
        tmp = Path(raw_tmp)
        check_default_template_v1(tmp)
        check_human_enabled_graph(tmp)
        check_explicit_human_nodes(tmp)
        check_invalid_config_startup_failure(tmp)
        check_default_playbooks_preserved(tmp)
    print(
        "OK #146a human 节点 schema、[human] 配置加载、图冻结隔离与启动期失败验收通过",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError:
        raise
