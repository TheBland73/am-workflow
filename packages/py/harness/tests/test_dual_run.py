from __future__ import annotations

import asyncio
import importlib.util
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from am_contracts import HarnessError, NodeResult, NodeStatus
from am_harness.dual_run import dual_run


def _spec(
    uids: tuple[str, ...],
    edges: tuple[tuple[str, str, str], ...] = (),
    *,
    run_id: str = "run-dual",
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "graph": {
            "template_key": "t",
            "nodes": [{"uid": uid, "type_key": f"exec.{uid}"} for uid in uids],
            "edges": [{"from": src, "to": dst, "kind": kind} for src, dst, kind in edges],
            "phases": [],
            "definition_hash": "hash",
        },
        "params": {},
        "budget_tokens": 0,
    }


def _diamond() -> dict[str, Any]:
    return _spec(
        ("a", "b", "c", "d"),
        (("a", "b", "flow"), ("a", "c", "flow"), ("b", "d", "join"), ("c", "d", "join")),
    )


def _impl(prefix: str = "", fail: str | None = None):
    async def run(node: Mapping[str, Any]) -> NodeResult:
        uid = str(node["uid"])
        if uid == fail:
            return NodeResult(status=NodeStatus.FAILED, summary=f"{prefix}{uid} boom")
        return NodeResult(
            status=NodeStatus.DONE,
            summary=f"{prefix}{uid}",
            artifact_kind=f"kind-{uid}",
            tokens=len(uid) + len(prefix),
        )

    return run


def test_diamond_matches() -> None:
    report = asyncio.run(dual_run(_diamond(), _impl()))
    assert report.ok
    assert report.same_order
    assert report.missing == ()
    assert report.extra == ()
    assert report.result_diffs == ()
    assert [row["uid"] for row in report.per_node] == ["a", "b", "c", "d"]
    assert all(row["match"] for row in report.per_node)
    assert len(report.digest_legacy) == 8
    assert report.digest_legacy == report.digest_langgraph


def test_single_node_matches() -> None:
    report = asyncio.run(dual_run(_spec(("only",)), _impl()))
    assert report.ok
    assert report.per_node[0]["legacy"]["artifact_kind"] == "kind-only"
    assert report.per_node[0]["langgraph"]["digest"] == report.per_node[0]["legacy"]["digest"]


def test_max_parallel_one_and_four_agree() -> None:
    one = asyncio.run(dual_run(_diamond(), _impl(), max_parallel=1))
    four = asyncio.run(dual_run(_diamond(), _impl(), max_parallel=4))
    assert one.ok and four.ok
    assert one.same_order == four.same_order
    assert one.per_node == four.per_node
    assert one.digest_legacy == four.digest_legacy
    assert one.digest_langgraph == four.digest_langgraph


def test_failure_stops_both_at_same_node() -> None:
    report = asyncio.run(
        dual_run(_spec(("a", "b", "c"), (("a", "b", "flow"), ("b", "c", "flow"))), _impl(fail="b"))
    )
    assert report.ok
    assert report.same_order
    assert [row["uid"] for row in report.per_node] == ["a", "b"]
    assert all(row["legacy"]["status"] == "failed" for row in report.per_node[1:])
    assert all(row["langgraph"]["status"] == "failed" for row in report.per_node[1:])


def test_summary_drift_reports_diff() -> None:
    report = asyncio.run(
        dual_run(
            _spec(("a", "b"), (("a", "b", "flow"),)),
            (_impl("L-"), _impl("R-")),
        )
    )
    assert not report.ok
    assert report.same_order
    assert {uid for uid, _ in report.result_diffs} == {"a", "b"}
    assert all("!=" in detail for _, detail in report.result_diffs)
    assert all(not row["match"] for row in report.per_node)


def test_empty_graph_matches() -> None:
    report = asyncio.run(dual_run(_spec(()), _impl()))
    assert report.ok
    assert report.same_order
    assert report.per_node == ()
    assert report.digest_legacy == report.digest_langgraph


def test_dangling_edge_raises() -> None:
    spec = _spec(("a",), (("a", "ghost", "flow"),))
    with pytest.raises(HarnessError, match="边指向不存在的节点"):
        asyncio.run(dual_run(spec, _impl()))


def test_summary_text_has_key_fields() -> None:
    text = asyncio.run(dual_run(_diamond(), _impl())).summary()
    for key in (
        "same_order:",
        "digest_legacy:",
        "langgraph:",
        "missing:",
        "extra:",
        "result_diffs:",
        "result: PASS",
    ):
        assert key in text
    assert "a: legacy=done langgraph=done" in text


def test_checkpoint_path_matches(tmp_path: Path) -> None:
    checkpoint = tmp_path / "dual-run.sqlite"
    report = asyncio.run(dual_run(_diamond(), _impl(), checkpoint_path=str(checkpoint)))
    assert report.ok
    assert checkpoint.exists()


def test_duplicate_uid_raises() -> None:
    spec = _spec(("a", "a"))
    with pytest.raises(HarnessError, match="存在重复 uid"):
        asyncio.run(dual_run(spec, _impl()))


def test_self_loop_raises() -> None:
    spec = _spec(("a",), (("a", "a", "flow"),))
    with pytest.raises(HarnessError, match="节点自环"):
        asyncio.run(dual_run(spec, _impl()))


def test_extra_node_detected() -> None:
    spec = _spec(("a", "b", "c"), (("a", "b", "flow"), ("b", "c", "flow")))
    report = asyncio.run(dual_run(spec, (_impl(fail="b"), _impl())))
    assert not report.ok
    assert report.missing == ()
    assert report.extra == ("c",)
    assert not report.same_order


def test_cli_spec_exit_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_diamond()), encoding="utf-8")
    cli_path = Path(__file__).resolve().parents[4] / "tools" / "dual_run.py"
    module_spec = importlib.util.spec_from_file_location("dual_run_cli", cli_path)
    assert module_spec is not None and module_spec.loader is not None
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    assert module.main(["--spec", str(spec_path)]) == 0
    out = capsys.readouterr().out
    assert "result: PASS" in out
    assert "same_order: True" in out
