"""待决门索引落盘：让 ``LangGraphHarness.resume`` 不再依赖进程内 dict。

checkpoint 只存执行进度，不知道哪个 run 的哪次尝试在等裁决；本模块把索引落到
**同一个 SQLite 文件**（给 ``checkpoint_path`` 时默认同库），表名
``harness_pending_gates`` 与 checkpointer 的 ``checkpoints`` / ``writes`` 不冲突。
``gate_id`` 是字符串主键：payload 里带就用，否则用
``f"{run_id}:{node_key}:{attempt_no}"`` 稳定键（见 ``LangGraphHarness``）；
``payload_json`` 存挂起时的完整 payload；连接用完即关，``journal_mode=WAL``。
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

__all__ = ["PendingRow", "PendingStore"]

_TABLE = "harness_pending_gates"
_BUSY_TIMEOUT_MS = 5000
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {_TABLE} (
    gate_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_key TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    thread_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_{_TABLE}_run ON {_TABLE} (run_id);
"""

_COLUMNS = "gate_id, run_id, node_key, attempt_no, thread_id, payload_json, created_at"


@dataclass(frozen=True, slots=True)
class PendingRow:
    """一条待决门记录；``gate_id`` 同时是主键与续跑时的查找键。"""

    gate_id: str
    run_id: str
    node_key: str
    attempt_no: int
    thread_id: str
    payload_json: str
    created_at: float = field(default_factory=time.time)

    @classmethod
    def from_payload(
        cls,
        *,
        gate_id: str,
        run_id: str,
        node_key: str,
        attempt_no: int,
        thread_id: str,
        payload: Mapping[str, Any],
    ) -> PendingRow:
        """把挂起 payload 序列化成行；``default=str`` 兜住不可序列化的业务字段。"""
        return cls(
            gate_id=gate_id,
            run_id=run_id,
            node_key=node_key,
            attempt_no=attempt_no,
            thread_id=thread_id,
            payload_json=json.dumps(dict(payload), ensure_ascii=False, default=str),
        )


@dataclass(frozen=True, slots=True)
class PendingStore:
    """``harness_pending_gates`` 表的全部读写；构造时建表，方法各自开关连接。"""

    path: str

    def __post_init__(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def save(self, row: PendingRow) -> None:
        """UPSERT：同一 gate 重挂起（重试/重入）只保留最新一条。"""
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO {_TABLE} ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(gate_id) DO UPDATE SET "
                "run_id=excluded.run_id, node_key=excluded.node_key, "
                "attempt_no=excluded.attempt_no, thread_id=excluded.thread_id, "
                "payload_json=excluded.payload_json, created_at=excluded.created_at",
                (
                    row.gate_id,
                    row.run_id,
                    row.node_key,
                    row.attempt_no,
                    row.thread_id,
                    row.payload_json,
                    row.created_at,
                ),
            )

    def load(self, gate_id: str | int) -> PendingRow | None:
        """按 gate_id 取一条；``int`` 会按 ``str`` 归一（契约里的 gate_id 仍是 int）。"""
        with self._connect() as conn:
            found = conn.execute(
                f"SELECT {_COLUMNS} FROM {_TABLE} WHERE gate_id = ?",
                (str(gate_id),),
            ).fetchone()
        return None if found is None else PendingRow(*found)

    def pending(self, run_id: str | None = None) -> list[PendingRow]:
        """该 run（或全部）的待决门，按挂起时间排序；recover 用它统计。"""
        sql = f"SELECT {_COLUMNS} FROM {_TABLE}"
        params: tuple[str, ...] = ()
        if run_id is not None:
            sql += " WHERE run_id = ?"
            params = (run_id,)
        sql += " ORDER BY created_at, gate_id"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [PendingRow(*row) for row in rows]

    def forget_run(self, run_id: str) -> int:
        """删掉该 run 的全部待决门，返回删除行数（run 结束/取消时清理）。"""
        return self._delete("run_id", run_id)

    def forget_gate(self, gate_id: str | int) -> int:
        """删掉单个待决门，返回删除行数（resume 成功后调用）。"""
        return self._delete("gate_id", str(gate_id))

    def _delete(self, column: str, value: str) -> int:
        if column not in ("run_id", "gate_id"):  # pragma: no cover - 内部调用点固定
            raise ValueError(f"不支持按 {column} 删除待决门")
        with self._connect() as conn:
            cursor = conn.execute(f"DELETE FROM {_TABLE} WHERE {column} = ?", (value,))
            return int(cursor.rowcount)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT_MS / 1000)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            yield conn
            conn.commit()
        finally:
            conn.close()
