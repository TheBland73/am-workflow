"""Manifest 写入侧：把节点尝试的账本落进 `manifests` 表（ADR 0002）。

契约层的 `Manifest` / `Snapshot` / `input_fingerprint()` 在
`packages/py/contracts/src/am_contracts/versions.py`，backend 没有安装 am-contracts，
这里只实现等价的持久化写入：`content_hash()` 与契约层同算法（sha256 前 16 位十六
进制），`record()` 按唯一键 `(run_id, node_key, attempt)` upsert 一行。

账本是可观测性数据：`record()` 永不抛。任何坏值（snapshot 不是二元组、segments 不
可序列化、session 已经坏掉……）都只写一条 warning 然后放弃，不写坏行、不影响运行。
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Manifest

_LOGGER = logging.getLogger("am-workflow.manifest")


def content_hash(payload: str | bytes) -> str:
    """sha256 前 16 位十六进制，与 `am_contracts.versions.content_hash` 同算法同长度。"""
    raw = payload.encode("utf-8") if isinstance(payload, str) else payload
    return hashlib.sha256(raw).hexdigest()[:16]


def record(
    session: Session,
    *,
    run_id: str,
    node_key: str,
    attempt: int,
    inputs_hash: str | None = None,
    outputs_hash: str | None = None,
    snapshot: tuple[str | None, str | None] | None = None,
    env_ref: str | None = None,
    verdict: str | None = None,
    reason_code: str | None = None,
    segments: list[Any] | None = None,
) -> None:
    """写入或按唯一键更新一次尝试的 Manifest。永不抛。

    `snapshot` 传 `(uri, rev)` 二元组或 None；`segments` 传可 JSON 序列化的列表，
    以 JSON 文本存进 `segments_json`。坏值只会让这次落账被丢弃并记一条 warning。
    """
    try:
        snapshot_uri, snapshot_rev = _snapshot_parts(snapshot)
        values: dict[str, Any] = {
            "run_id": _required_text(run_id, "run_id"),
            "node_key": _required_text(node_key, "node_key"),
            "attempt": _required_int(attempt),
            "inputs_hash": _optional_text(inputs_hash),
            "outputs_hash": _optional_text(outputs_hash),
            "snapshot_uri": snapshot_uri,
            "snapshot_rev": snapshot_rev,
            "env_ref": _optional_text(env_ref),
            "verdict": _optional_text(verdict),
            "reason_code": _optional_text(reason_code),
            "segments_json": _segments_text(segments),
        }
        _upsert(session, values)
    except Exception as exc:
        _LOGGER.warning(
            "manifest 落账失败，已忽略：run_id=%s node_key=%s attempt=%s err=%s",
            run_id,
            node_key,
            attempt,
            exc,
        )


def _upsert(session: Session, values: dict[str, Any]) -> None:
    """按唯一键 upsert；savepoint 让失败回滚成"没写过"，不污染调用方事务。"""
    with session.begin_nested():
        row = session.execute(
            select(Manifest).where(
                Manifest.run_id == values["run_id"],
                Manifest.node_key == values["node_key"],
                Manifest.attempt == values["attempt"],
            )
        ).scalar_one_or_none()
        if row is None:
            session.add(Manifest(**values))
            session.flush()
        else:
            for key, value in values.items():
                setattr(row, key, value)
            session.flush()


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} 必须是非空字符串")
    return value


def _required_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("attempt 必须是整数")
    return value


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"字段必须是字符串或 None，收到 {type(value).__name__}")
    return value


def _snapshot_parts(snapshot: Any) -> tuple[str | None, str | None]:
    if snapshot is None:
        return None, None
    if not isinstance(snapshot, (tuple, list)) or len(snapshot) != 2:
        raise ValueError("snapshot 必须是 (uri, rev) 二元组或 None")
    uri, rev = snapshot
    return _optional_text(uri), _optional_text(rev)


def _segments_text(segments: Any) -> str:
    if segments is None:
        return "[]"
    if not isinstance(segments, list):
        raise ValueError("segments 必须是列表或 None")
    text = json.dumps(segments, ensure_ascii=False)
    json.loads(text)
    return text
