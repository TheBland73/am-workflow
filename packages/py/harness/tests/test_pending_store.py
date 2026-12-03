"""``PendingStore`` 的用例：UPSERT、按 run/gate 清理、WAL 连写、与 checkpoint 表共存。

只碰标准库与 ``am_harness``；不依赖 langgraph，CI 的 contracts job 也能跑。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from am_harness.pending_store import PendingRow, PendingStore


def _row(
    *,
    gate_id: str = "g1",
    run_id: str = "r1",
    node_key: str = "gate_a",
    attempt_no: int = 1,
    payload: dict[str, object] | None = None,
) -> PendingRow:
    return PendingRow.from_payload(
        gate_id=gate_id,
        run_id=run_id,
        node_key=node_key,
        attempt_no=attempt_no,
        thread_id=f"{run_id}:{node_key}:{attempt_no}",
        payload=payload if payload is not None else {"gate_id": gate_id, "run_id": run_id},
    )


def _count(db: Path, sql: str, params: tuple[object, ...] = ()) -> int:
    conn = sqlite3.connect(db)
    try:
        row = conn.execute(sql, params).fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row[0])


def test_save_load_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "pending.sqlite"
    store = PendingStore(str(db))
    row = _row(payload={"gate_id": "g1", "questions": ["q1", "q2"]})

    store.save(row)
    loaded = store.load("g1")

    assert loaded is not None
    assert (loaded.gate_id, loaded.run_id, loaded.node_key) == ("g1", "r1", "gate_a")
    assert (loaded.attempt_no, loaded.thread_id) == (1, "r1:gate_a:1")
    assert "q1" in loaded.payload_json and loaded.created_at > 0


def test_load_missing_returns_none(tmp_path: Path) -> None:
    store = PendingStore(str(tmp_path / "pending.sqlite"))
    assert store.load("nope") is None
    assert store.pending() == []


def test_save_same_gate_upserts(tmp_path: Path) -> None:
    store = PendingStore(str(tmp_path / "pending.sqlite"))
    store.save(_row(attempt_no=1, payload={"mark": "old"}))
    store.save(_row(attempt_no=2, payload={"mark": "new"}))

    loaded = store.load("g1")
    assert loaded is not None
    assert loaded.attempt_no == 2
    assert "new" in loaded.payload_json and "old" not in loaded.payload_json
    assert _count(tmp_path / "pending.sqlite", "SELECT count(*) FROM harness_pending_gates") == 1


def test_forget_gate_only_removes_that_gate(tmp_path: Path) -> None:
    store = PendingStore(str(tmp_path / "pending.sqlite"))
    store.save(_row(gate_id="g1"))
    store.save(_row(gate_id="g2", node_key="gate_b"))

    assert store.forget_gate("g1") == 1
    assert store.load("g1") is None
    assert store.load("g2") is not None


def test_forget_run_only_removes_that_run(tmp_path: Path) -> None:
    store = PendingStore(str(tmp_path / "pending.sqlite"))
    store.save(_row(gate_id="g1", run_id="r1"))
    store.save(_row(gate_id="g2", run_id="r1", node_key="gate_b"))
    store.save(_row(gate_id="g3", run_id="r2"))

    assert store.forget_run("r1") == 2
    assert [row.gate_id for row in store.pending()] == ["g3"]


def test_pending_filters_by_run(tmp_path: Path) -> None:
    store = PendingStore(str(tmp_path / "pending.sqlite"))
    store.save(_row(gate_id="g1", run_id="r1"))
    store.save(_row(gate_id="g2", run_id="r1", node_key="gate_b"))
    store.save(_row(gate_id="g3", run_id="r2"))

    assert len(store.pending()) == 3
    assert {row.gate_id for row in store.pending("r1")} == {"g1", "g2"}
    assert [row.gate_id for row in store.pending("r2")] == ["g3"]


def test_two_consecutive_saves_do_not_lock_and_use_wal(tmp_path: Path) -> None:
    db = tmp_path / "pending.sqlite"
    store = PendingStore(str(db))

    store.save(_row(gate_id="g1"))
    store.save(_row(gate_id="g2", node_key="gate_b"))  # 连续写不 busy

    assert store.load("g1") is not None and store.load("g2") is not None
    conn = sqlite3.connect(db)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()
    finally:
        conn.close()
    assert mode is not None and str(mode[0]).lower() == "wal"


def test_coexists_with_checkpoint_tables(tmp_path: Path) -> None:
    """同一 db 文件里已有 checkpoints/writes 时，自建表不能撞名、也不能动它们。"""
    db = tmp_path / "checkpoints.sqlite"
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE checkpoints (thread_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE writes (thread_id TEXT, idx INTEGER)")
        conn.execute("INSERT INTO checkpoints VALUES ('r1:gate_a:1')")
        conn.commit()
    finally:
        conn.close()

    store = PendingStore(str(db))
    store.save(_row())

    assert store.load("g1") is not None
    conn = sqlite3.connect(db)
    try:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master").fetchall()}
        kept = conn.execute("SELECT count(*) FROM checkpoints").fetchone()
    finally:
        conn.close()
    assert "harness_pending_gates" in names and "checkpoints" in names
    assert kept is not None and int(kept[0]) == 1
