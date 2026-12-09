"""门决策账本：对象哈希、幂等键与 ``gate_decisions`` 追加写（S13 · 02 C1）。

设计要点（02 §3.1）：

* ``gates`` 表保留给既有前端与事件；决策另立账本，一门对多决策，只追加不更新；
* ``target_hash`` 是被审对象的规范化 sha256（run / node / kind / payload / artifact /
  epoch），``idempotency_key`` 默认由 ``gate|target_hash|action|actor`` 算出；
* 重放先重算对象哈希：与门打开时登记的哈希不一致 → 409 ``stale_target``；
* ``AM_GATE_LEDGER=off`` 完全退回旧行为，表保留不删；``shadow`` 照写账本但判定仍由
  旧 ``gates`` 逻辑给出；``on`` 与 shadow 的读写路径一致（后续批次可继续收紧）。

本模块不 ``await``、不自己开事务：调用方传入 ``session_scope()`` 的 Session。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.db.base import session_scope
from app.db.models import Artifact, Gate, GateDecision, Node, Run
from app.engine import gate_actions

LEDGER_MODES = ("off", "shadow", "on")
DEFAULT_MODE = "shadow"
_EMPTY_ARTIFACT = {"kind": None, "version": None, "sha256": None}


class GateConflictError(ValueError):
    """可重试但没有生效的冲突（HTTP 409）。"""

    status_code = 409

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# 兼容旧名（S13 内部短名，外部统一用 Error 后缀）。
GateConflict = GateConflictError


def ledger_mode() -> str:
    """读开关（每次读 settings，测试可 monkeypatch）。非法值退回默认 shadow。"""
    value = str(getattr(settings, "gate_ledger", DEFAULT_MODE) or "").strip().lower()
    return value if value in LEDGER_MODES else DEFAULT_MODE


def canonical_target(*, run_id: str, node_key: str, kind: str, payload: dict | None,
                     artifact: dict | None, epoch: int) -> dict:
    """被审对象的规范形：字段固定、payload 原样、artifact 只留 kind/version/sha256。"""
    return {
        "run_id": str(run_id),
        "node_key": str(node_key or ""),
        "kind": str(kind or ""),
        "payload": payload or {},
        "artifact": artifact or _EMPTY_ARTIFACT,
        "epoch": int(epoch or 0),
    }


def hash_target(canon: dict) -> str:
    encoded = json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def target_hash(*, run_id: str, node_key: str, kind: str, payload: dict | None,
                artifact: dict | None, epoch: int) -> str:
    return hash_target(canonical_target(
        run_id=run_id, node_key=node_key, kind=kind, payload=payload,
        artifact=artifact, epoch=epoch))


def run_epoch(s: Session, run_id: str) -> int:
    """运行代次（S14）。老库补列前读作 0。"""
    run = s.get(Run, run_id)
    return int(getattr(run, "epoch", 0) or 0) if run is not None else 0


def bump_run_epoch(s: Session, run_id: str) -> int:
    """回滚时代次 +1：旧门决策的 target_hash 随之失效。调用方负责在同一事务里落账。"""
    run = s.get(Run, run_id)
    if run is None:
        return 0
    run.epoch = int(run.epoch or 0) + 1
    return run.epoch


def idempotency_key(gate_id: int, target: str, action: str, actor: str) -> str:
    raw = f"{gate_id}|{target}|{action}|{actor}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sha256_path(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def artifact_descriptor(s: Session, run_id: str, kind: str | None) -> dict:
    """最新一版工件的 kind/version/sha256；没有工件时返回全 None 的稳定形状。"""
    if not kind:
        return dict(_EMPTY_ARTIFACT)
    row = (s.query(Artifact)
           .filter(Artifact.run_id == run_id, Artifact.kind == kind)
           .order_by(Artifact.version.desc())
           .first())
    if row is None:
        return {"kind": kind, "version": None, "sha256": None}
    path = Path(row.path)
    if not path.is_absolute():
        path = Path(settings.base_dir) / path
    return {"kind": row.kind, "version": row.version, "sha256": _sha256_path(path)}


def _artifact_kind(gate: Gate, node: Node | None) -> str | None:
    """会议内确认点不拿工件做锚点：会议过程会持续改工件，否则每次判定都判 stale。"""
    if gate.kind:
        return None
    config = dict((node.config_json if node is not None else None) or {})
    payload = dict(gate.payload_json or {})
    value = config.get("artifact") or payload.get("artifact")
    return str(value) if isinstance(value, str) and value.strip() else None


def _target_identity(gate: Gate, node: Node | None, artifact: dict) -> tuple[str, str]:
    if artifact.get("kind"):
        return "artifact", f"{artifact['kind']}@{artifact.get('version') or 0}"
    if gate.kind:
        return "gate", f"{gate.kind}@{gate.id}"
    return "node", (node.node_key if node is not None else f"node@{gate.node_id}")


def gate_target_hash(s: Session, gate: Gate, node: Node | None = None) -> str:
    node = node or s.get(Node, gate.node_id)
    artifact = artifact_descriptor(s, gate.run_id, _artifact_kind(gate, node))
    return target_hash(
        run_id=gate.run_id,
        node_key=node.node_key if node is not None else "",
        kind=gate.kind or "",
        payload=dict(gate.payload_json or {}),
        artifact=artifact,
        # 代次以 run 为准（S14）：回滚 +1 后，旧门登记过的哈希全部不再匹配。
        # 兼容 S13 的门级 epoch：取两者较大值，老库上已 +1 过的门不会因升级误判 stale。
        epoch=max(run_epoch(s, gate.run_id), int(gate.epoch or 0)),
    )


def bind_gate(s: Session, gate: Gate, node: Node | None = None) -> None:
    """门打开/复用登记当前对象哈希与动作白名单。"""
    node = node or s.get(Node, gate.node_id)
    gate.epoch = run_epoch(s, gate.run_id)
    gate.target_hash = gate_target_hash(s, gate, node)
    config = dict((node.config_json if node is not None else None) or {})
    gate.requested_actions = gate_actions.requested_actions_for(
        gate_kind=gate.kind, node_config=config)


def _replay_payload(row: GateDecision) -> dict:
    payload = dict(row.result_json or {})
    payload.update({
        "replay": True,
        "decision_id": row.id,
        "action": row.action,
        "idempotency_key": row.idempotency_key,
        "target_hash": row.target_hash,
    })
    return payload


def prepare(s: Session, gate: Gate, *, action: str, actor: str,
            supplied_key: str | None = None,
            expected_hash: str | None = None) -> dict:
    """判定前的幂等/陈旧检查。

    返回 ``{"target_hash": str|None, "idempotency_key": str|None, "replay": dict|None}``。
    ``replay`` 非空表示同一幂等键已经落过账，调用方直接返回它，不再做状态迁移。
    """
    mode = ledger_mode()
    if mode == "off":
        return {"target_hash": None, "idempotency_key": None, "replay": None}
    current = expected_hash or gate_target_hash(s, gate)
    if gate.target_hash and gate.target_hash != current:
        raise GateConflictError(
            "stale_target",
            "被审对象已变更（工件版本或门载荷变化），请重新打开确认点后再裁决",
        )
    key = supplied_key or idempotency_key(gate.id, current, action, actor)
    # shadow 下只有客户端显式带 Idempotency-Key 才改变行为；否则重复提交仍按旧语义报错
    # （「门已处理」），保证灰度开关关掉新语义时既有调用方语义不变。on 才默认幂等。
    if supplied_key is None and mode != "on":
        return {"target_hash": current, "idempotency_key": key, "replay": None}
    existing = (s.query(GateDecision)
                .filter(GateDecision.gate_id == gate.id,
                        GateDecision.idempotency_key == key)
                .first())
    return {"target_hash": current, "idempotency_key": key,
            "replay": _replay_payload(existing) if existing is not None else None}


def record(s: Session, gate: Gate, *, action: str, actor: str, target_hash_value: str,
           key: str, payload: dict | None, result: dict | None,
           parent_id: int | None = None) -> GateDecision | None:
    """追加一条决策；``off`` 时不写。调用方负责在同一事务里完成状态迁移。"""
    if ledger_mode() == "off":
        return None
    node = s.get(Node, gate.node_id)
    artifact = artifact_descriptor(s, gate.run_id, _artifact_kind(gate, node))
    target_kind, target_id = _target_identity(gate, node, artifact)
    row = GateDecision(
        gate_id=gate.id,
        run_id=gate.run_id,
        node_id=gate.node_id,
        action=action,
        actor=actor,
        target_kind=target_kind,
        target_id=target_id,
        target_hash=target_hash_value,
        idempotency_key=key,
        parent_id=parent_id,
        epoch=int(gate.epoch or 0),
        payload_json=payload or {},
        result_json=result or {},
    )
    s.add(row)
    s.flush()
    gate.decision_id = row.id
    return row


def record_control(*, gate_id: int, action: str, actor: str, parent_id: int | None = None,
                   payload: dict | None = None, result: dict | None = None) -> dict | None:
    """控制动作留痕（reopen_gate 等）；不改变门/节点状态，只追加一行。"""
    if ledger_mode() == "off":
        return None
    with session_scope() as s:
        gate = s.get(Gate, gate_id)
        if gate is None:
            return None
        current = gate_target_hash(s, gate)
        key = idempotency_key(gate.id, current, action, actor)
        row = record(s, gate, action=action, actor=actor, target_hash_value=current,
                     key=key, payload=payload, result=result, parent_id=parent_id)
        s.flush()
        return _replay_payload(row) if row is not None else None


def preflight(gate_id: int, action: str, actor: str,
              supplied_key: str | None = None) -> dict:
    """事务外的轻量预检：编排器在写工件之前先判断是不是重放。

    返回 ``{"target_hash": str|None, "replay": dict|None}``；``off`` 时两者都空。
    """
    if ledger_mode() == "off":
        return {"target_hash": None, "replay": None}
    with session_scope() as s:
        gate = s.get(Gate, gate_id)
        if gate is None:
            return {"target_hash": None, "replay": None}
        prepared = prepare(s, gate, action=action, actor=actor,
                           supplied_key=supplied_key)
        return {"target_hash": prepared["target_hash"], "replay": prepared["replay"]}


def decisions_of_run(run_id: str) -> list[dict]:
    """导出用：按 id 升序返回一条 run 的全部决策。"""
    with session_scope() as s:
        rows = (s.query(GateDecision)
                .filter(GateDecision.run_id == run_id)
                .order_by(GateDecision.id.asc())
                .all())
        return [
            {
                "id": row.id,
                "gate_id": row.gate_id,
                "node_id": row.node_id,
                "action": row.action,
                "actor": row.actor,
                "target_kind": row.target_kind,
                "target_id": row.target_id,
                "target_hash": row.target_hash,
                "idempotency_key": row.idempotency_key,
                "parent_id": row.parent_id,
                "epoch": row.epoch,
                "payload": dict(row.payload_json or {}),
                "result": dict(row.result_json or {}),
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
