"""Manifest 表与写入侧的单元测试。

不跑真实 orchestration：直接用临时库建表、用 `record()` 手工落账，再用一个只继承
`PersistenceMixin` 的空类验证两个终态函数各追加一次账本写入。
"""

from __future__ import annotations

import json
import re
import uuid

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.db.base import engine, init_db, session_scope
from app.db.models import Manifest, Node, NodeAttempt, Run, Workflow
from app.engine.manifest import content_hash, record
from app.engine.orchestrator.persistence import PersistenceMixin


class _Probe(PersistenceMixin):
    """只借 `_finish_attempt` / `_fail_attempt`，不启动调度器。"""


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    init_db()


def _seed_attempt() -> tuple[str, str, int]:
    """建 run/node/attempt 三件套，返回 (run_id, node_key, attempt_id)。"""
    run_id = _uid("run")
    node_key = _uid("node")
    with session_scope() as s:
        wf = Workflow(name="manifest fixture", template_key=_uid("wf"), definition_json={})
        s.add(wf)
        s.flush()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="fixture"))
        s.flush()
        node = Node(
            run_id=run_id, node_key=node_key, type="AGENT", name="fixture",
            phase="execution", status="running", order_index=1,
            assignee_json={"role": "dev"}, config_json={"inputs": ["design"]},
        )
        s.add(node)
        s.flush()
        row = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(row)
        s.flush()
        return run_id, node_key, row.id


def _manifest_rows(run_id: str) -> list[Manifest]:
    with session_scope() as s:
        return list(s.execute(select(Manifest).where(Manifest.run_id == run_id)).scalars())


def test_manifest_table_shape() -> None:
    insp = inspect(engine)
    assert "manifests" in insp.get_table_names()
    columns = {c["name"] for c in insp.get_columns("manifests")}
    assert columns == {
        "id", "run_id", "node_key", "attempt", "inputs_hash", "outputs_hash",
        "snapshot_uri", "snapshot_rev", "env_ref", "verdict", "reason_code",
        "segments_json", "created_at",
    }
    indexes = insp.get_indexes("manifests")
    unique = [i for i in indexes if i["unique"]]
    assert ["run_id", "node_key", "attempt"] in [i["column_names"] for i in unique]
    assert ["run_id"] in [i["column_names"] for i in indexes if not i["unique"]]


def test_content_hash_is_stable_and_short() -> None:
    first = content_hash("payload")
    assert first == content_hash("payload") == content_hash(b"payload")
    assert re.fullmatch(r"[0-9a-f]{16}", first)
    assert first != content_hash("payload2")


def test_record_inserts_row_with_snapshot_and_segments() -> None:
    run_id, node_key, _ = _seed_attempt()
    segments = [{"seg": "intro", "hash": "abc"}, {"seg": "body", "hash": "def"}]
    with session_scope() as s:
        record(
            s, run_id=run_id, node_key=node_key, attempt=1,
            inputs_hash="0123456789abcdef", outputs_hash="fedcba9876543210",
            snapshot=("s3://bucket/runs/1", "rev-7"), env_ref="env-1",
            verdict="done", segments=segments,
        )
    rows = _manifest_rows(run_id)
    assert len(rows) == 1
    row = rows[0]
    assert (row.node_key, row.attempt, row.snapshot_uri, row.snapshot_rev) == (
        node_key, 1, "s3://bucket/runs/1", "rev-7")
    assert (row.env_ref, row.verdict, row.reason_code) == ("env-1", "done", None)
    assert json.loads(row.segments_json) == segments


def test_record_upsert_is_idempotent_on_unique_key() -> None:
    run_id, node_key, _ = _seed_attempt()
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1, verdict="running")
        s.flush()
        created_at = s.execute(
            select(Manifest).where(Manifest.run_id == run_id)).scalar_one().created_at
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1,
               verdict="failed", reason_code="test_failure")
    rows = _manifest_rows(run_id)
    assert len(rows) == 1
    assert rows[0].verdict == "failed"
    assert rows[0].reason_code == "test_failure"
    assert rows[0].created_at == created_at


def test_record_defaults_empty_segments() -> None:
    run_id, node_key, _ = _seed_attempt()
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1)
    row = _manifest_rows(run_id)[0]
    assert row.segments_json == "[]"
    assert row.snapshot_uri is None and row.verdict is None


def test_record_ignores_bad_snapshot() -> None:
    run_id, node_key, _ = _seed_attempt()
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1, snapshot="not-a-tuple")
    assert _manifest_rows(run_id) == []


def test_record_ignores_unserializable_segments() -> None:
    run_id, node_key, _ = _seed_attempt()
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1, segments=[object()])
    assert _manifest_rows(run_id) == []


def test_record_bad_update_leaves_existing_row_intact() -> None:
    run_id, node_key, _ = _seed_attempt()
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1, verdict="done")
    with session_scope() as s:
        record(s, run_id=run_id, node_key=node_key, attempt=1,
               verdict="failed", snapshot=("only-uri",))
    row = _manifest_rows(run_id)[0]
    assert row.verdict == "done"
    assert row.snapshot_uri is None


def test_record_never_raises_on_broken_session() -> None:
    # 未绑定引擎的 Session：内部查询一定失败，record 必须吞掉。
    record(Session(), run_id="run-broken", node_key="node-broken", attempt=1)
    assert _manifest_rows("run-broken") == []


def test_failed_attempt_records_reason_code() -> None:
    run_id, node_key, attempt_id = _seed_attempt()
    _Probe()._fail_attempt(attempt_id, "boom", reason_code="test_failure")
    row = _manifest_rows(run_id)[0]
    assert (row.node_key, row.attempt, row.verdict) == (node_key, 1, "failed")
    assert row.reason_code == "test_failure"
    assert row.inputs_hash is not None and len(row.inputs_hash) == 16
    assert row.outputs_hash is None


def test_finished_attempt_records_outputs_hash() -> None:
    run_id, _, attempt_id = _seed_attempt()
    _Probe()._finish_attempt(attempt_id, {"artifact": {"kind": "design", "version": 3}})
    row = _manifest_rows(run_id)[0]
    assert row.verdict == "done"
    assert row.outputs_hash is not None and len(row.outputs_hash) == 16
    assert row.outputs_hash != row.inputs_hash
