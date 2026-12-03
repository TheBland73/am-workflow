"""同跑一张图的执行内核对账尺：左 run_graph，右 LangGraphHarness 逐节点；零后端依赖。"""
from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from am_contracts import GraphSpec, HarnessError, NodeInvocation, NodeResult, NodeStatus
from am_harness.langgraph import LangGraphHarness
from am_harness.langgraph_graph import HALT_STATUSES, dependencies, run_graph, uid_of, waves

NodeImpl = Callable[[Mapping[str, Any]], Awaitable[NodeResult]]
_STOP = HALT_STATUSES | {NodeStatus.WAITING_HUMAN}


@dataclass(frozen=True, slots=True)
class DualRunReport:
    same_order: bool
    missing: tuple[str, ...]
    extra: tuple[str, ...]
    result_diffs: tuple[tuple[str, str], ...]
    per_node: tuple[dict[str, Any], ...]
    digest_legacy: str
    digest_langgraph: str

    @property
    def ok(self) -> bool:
        return (
            self.same_order and not self.missing and not self.extra
            and not self.result_diffs and self.digest_legacy == self.digest_langgraph
        )

    def summary(self) -> str:
        lines = [
            f"same_order: {self.same_order}",
            f"digest_legacy: {self.digest_legacy} langgraph: {self.digest_langgraph}",
            f"missing: {list(self.missing)} extra: {list(self.extra)}",
            f"result_diffs: {len(self.result_diffs)}",
        ]
        lines += [f"  diff {uid}: {detail}" for uid, detail in self.result_diffs]
        for row in self.per_node:
            left, right = row["legacy"], row["langgraph"]
            ls = "-" if left is None else left["status"]
            rs = "-" if right is None else right["status"]
            lines.append(f"  {row['uid']}: legacy={ls} langgraph={rs}")
        return "\n".join([*lines, "result: " + ("PASS" if self.ok else "FAIL")])


def _digest(result: NodeResult) -> str:
    raw = "\x00".join(
        (result.status.value, result.artifact_kind or "", result.summary[:120], str(result.tokens))
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _graph_digest(results: Mapping[str, NodeResult]) -> str:
    raw = "\n".join(f"{uid}:{_digest(results[uid])}" for uid in sorted(results))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _side(result: NodeResult | None, digest: str | None) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "status": result.status.value, "summary": result.summary,
        "artifact_kind": result.artifact_kind, "tokens": result.tokens, "digest": digest,
    }


def _to_graph(spec: Mapping[str, Any]) -> tuple[GraphSpec, str]:
    raw = spec.get("graph")
    graph: Mapping[str, Any] = raw if isinstance(raw, Mapping) else spec
    graph_spec = GraphSpec(
        template_key=str(graph.get("template_key") or ""),
        nodes=tuple(graph.get("nodes") or ()), edges=tuple(graph.get("edges") or ()),
        phases=tuple(graph.get("phases") or ()),
        definition_hash=str(graph.get("definition_hash") or ""),
    )
    return graph_spec, str(spec.get("run_id") or "dual-run")


def _invocation(run_id: str, node: Mapping[str, Any]) -> NodeInvocation:
    uid = uid_of(node)
    config, assignee = node.get("config"), node.get("assignee")
    return NodeInvocation(
        run_id=run_id, node_id=1, node_key=uid, type=str(node.get("type") or ""),
        type_key=str(node.get("type_key") or node.get("type") or ""),
        name=str(node.get("name") or uid), phase=str(node.get("phase") or ""),
        attempt_no=1, config=dict(config) if isinstance(config, Mapping) else {},
        assignee=dict(assignee) if isinstance(assignee, Mapping) else {},
    )


async def _drive(
    spec: GraphSpec,
    run_id: str,
    nodes: Mapping[str, Mapping[str, Any]],
    impl: NodeImpl,
    checkpoint_path: str | None,
) -> tuple[dict[str, NodeResult], tuple[tuple[str, ...], ...]]:
    uids, deps = [uid_of(node) for node in spec.nodes], dependencies(spec)

    async def call(invocation: NodeInvocation) -> NodeResult:
        return await impl(nodes[invocation.node_key])

    harness = LangGraphHarness(node_impl=call, checkpoint_path=checkpoint_path)
    results: dict[str, NodeResult] = {}
    batches: list[tuple[str, ...]] = []
    while len(results) < len(uids):
        ready = [u for u in uids if u not in results and all(d in results for d in deps[u])]
        if not ready:
            break
        batches.append(tuple(sorted(ready)))
        for uid in ready:
            results[uid] = await harness.execute(_invocation(run_id, nodes[uid]))
        if any(results[uid].status in _STOP for uid in ready):
            break
    if len(results) < len(uids) and not any(r.status in _STOP for r in results.values()):
        raise HarnessError("右内核未能推进：存在未满足依赖")
    return results, tuple(batches)


async def dual_run(
    spec: dict[str, Any],
    node_impl: NodeImpl | tuple[NodeImpl, NodeImpl],
    *,
    max_parallel: int = 4,
    checkpoint_path: str | None = None,
) -> DualRunReport:
    """同跑一张图并对账；node_impl 可传 (legacy, langgraph) 二元组。"""
    left_impl, right_impl = node_impl if isinstance(node_impl, tuple) else (node_impl, node_impl)
    graph_spec, run_id = _to_graph(spec)
    layers = waves(graph_spec)  # 先验重复/悬空/自环/成环
    nodes = {uid_of(node): node for node in graph_spec.nodes}
    left = await run_graph(graph_spec, left_impl, max_parallel=max_parallel)
    right, right_batches = await _drive(graph_spec, run_id, nodes, right_impl, checkpoint_path)
    left_batches = tuple(
        batch for layer in layers if (batch := tuple(sorted(u for u in layer if u in left.results)))
    )
    missing = tuple(sorted(set(left.results) - set(right)))
    extra = tuple(sorted(set(right) - set(left.results)))
    diffs: list[tuple[str, str]] = []
    rows: list[dict[str, Any]] = []
    for uid in sorted(set(left.results) | set(right)):
        left_result, right_result = left.results.get(uid), right.get(uid)
        ld = _digest(left_result) if left_result is not None else None
        rd = _digest(right_result) if right_result is not None else None
        if left_result is not None and right_result is not None and ld != rd:
            detail = f"{left_result.status.value}/{ld} != {right_result.status.value}/{rd}"
            diffs.append((uid, detail))
        rows.append({
            "uid": uid, "legacy": _side(left_result, ld), "langgraph": _side(right_result, rd),
            "match": ld is not None and ld == rd,
        })
    return DualRunReport(
        same_order=left_batches == right_batches,
        missing=missing, extra=extra, result_diffs=tuple(diffs), per_node=tuple(rows),
        digest_legacy=_graph_digest(left.results), digest_langgraph=_graph_digest(right),
    )
