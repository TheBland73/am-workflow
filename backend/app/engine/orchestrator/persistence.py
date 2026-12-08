"""调度状态的读写收口：attempt 收据、节点与 run 状态、阶段进出。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, timedelta

from app.config import settings
from app.db.base import session_scope
from app.db.models import Node, NodeAttempt, Run, Workflow
from app.engine import harness_adapter
from app.engine.manifest import content_hash, record
from app.engine.run_status import set_run_status
from app.engine.templates import phase_names

from .base import TERMINAL, _now
from .runtime import emit


def _artifact_versions(node: Node, result: dict | None) -> dict[str, str]:
    """从 runner 结果里抽 artifact_kind -> version；结果里没有产物信息就返回空。"""
    if not isinstance(result, dict):
        return {}
    artifact = result.get("artifact")
    if isinstance(artifact, dict) and artifact.get("kind") is not None:
        version = artifact.get("version")
        return {str(artifact["kind"]): str(version)} if version is not None else {}
    version = result.get("artifact_version")
    if version is not None:
        return {node.type.lower(): str(version)}
    return {}


class PersistenceMixin:
    """读写：把调度状态落库，attempt 收据与节点状态。"""

    def _load(self, run_id: str) -> tuple[dict | None, list[dict]]:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                return None, []
            nodes = (
                s.query(Node)
                .filter(Node.run_id == run_id)
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            run_dict = {
                "id": run.id, "status": run.status, "current_phase": run.current_phase,
                "budget_tokens": run.budget_tokens, "error": run.error,
            }
            return run_dict, [
                {
                    "id": n.id, "node_key": n.node_key, "type": n.type, "name": n.name,
                    "phase": n.phase, "status": n.status, "assignee": n.assignee_json or {},
                    "deps": list(n.deps_json or []), "config": n.config_json or {},
                    "max_attempts": n.max_attempts, "wave": n.wave,
                }
                for n in nodes
            ]

    def _definition(self, run_id: str) -> dict:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                return {}
            wf = s.get(Workflow, run.workflow_id)
            return dict(wf.definition_json or {}) if wf else {}

    def _idea(self, run_id: str) -> str:
        with session_scope() as s:
            run = s.get(Run, run_id)
            return (run.idea_text or "") if run else ""

    def _next_attempt_no(self, node_id: int) -> int:
        with session_scope() as s:
            last = (
                s.query(NodeAttempt)
                .filter(NodeAttempt.node_id == node_id)
                .order_by(NodeAttempt.attempt_no.desc())
                .first()
            )
            return (last.attempt_no + 1) if last else 1

    def _create_attempt(self, node_id: int, attempt_no: int) -> int:
        with session_scope() as s:
            row = NodeAttempt(node_id=node_id, attempt_no=attempt_no, status="running",
                              heartbeat_at=_now())
            s.add(row)
            s.flush()
            return row.id

    async def _heartbeat(self, attempt_id: int) -> None:
        interval = max(1.0, float(settings.heartbeat_s))
        while True:
            await asyncio.sleep(interval)
            self._touch_attempt(attempt_id)

    def _touch_attempt(self, attempt_id: int) -> None:
        with session_scope() as s:
            row = s.get(NodeAttempt, attempt_id)
            if row and row.status == "running":
                row.heartbeat_at = _now()

    def _live_node_keys(self, run_id: str) -> list[str]:
        """这个运行里「心跳还新鲜的在跑节点」：说明执行者活着，只是这一轮还没收口。

        判据只看 `NodeAttempt.heartbeat_at`：没有心跳的执行记录（旧数据、测试夹具、
        已经被判死的 attempt）一律不算活着，恢复流程与死锁判定照旧当陈旧收据处理。
        心跳时间在 Python 侧比，避免 SQLite 存的无时区字符串与时区感知值比较失真。
        """
        cutoff = _now() - timedelta(seconds=max(1.0, float(settings.attempt_stale_s)))
        with session_scope() as s:
            rows = (
                s.query(Node.node_key, NodeAttempt.heartbeat_at)
                .join(Node, Node.id == NodeAttempt.node_id)
                .filter(Node.run_id == run_id, NodeAttempt.status == "running")
                .all()
            )
        live: set[str] = set()
        for key, heartbeat in rows:
            if heartbeat is None:
                continue
            seen = heartbeat if heartbeat.tzinfo else heartbeat.replace(tzinfo=UTC)
            if seen > cutoff:
                live.add(str(key))
        return sorted(live)

    def _has_live_attempt(self, run_id: str) -> bool:
        return bool(self._live_node_keys(run_id))

    def _attempt_taken(self, attempt_id: int) -> bool:
        """收据是否已经被别的执行者接手（存在，但不再是 running）。

        行不存在时返回 False：历史数据、或直接调 `_handle_failure` 这类没有收据可查的路径，
        按"仍归本次执行"处理，保持从前的落库行为。
        """
        with session_scope() as s:
            row = s.get(NodeAttempt, attempt_id)
            return row is not None and row.status != "running"

    def _finish_attempt(self, attempt_id: int, result: dict | None = None) -> bool:
        """给这次尝试落 done 收据；返回本执行者是否还拥有它。

        另一个执行者（旧进程、恢复流程）已经把这条 attempt 判死后，本次执行就是僵尸：
        它必须停手，不能再改节点状态，否则 done/pending 会被无声改写。
        """
        with session_scope() as s:
            row = s.get(NodeAttempt, attempt_id)
            if row is None or row.status != "running":
                return False
            row.status = "done"
            row.finished_at = _now()
            self._record_manifest(s, row, verdict="done", result=result)
            return True

    def _fail_attempt(self, attempt_id: int, error: str, *,
                      reason_code: str | None = None) -> bool:
        """给这次尝试落 failed 收据；返回本执行者是否还拥有它（已被判死的不要二次覆盖）。"""
        with session_scope() as s:
            row = s.get(NodeAttempt, attempt_id)
            if row is None or row.status != "running":
                return False
            row.status = "failed"
            row.error = error[:2000]
            row.finished_at = _now()
            self._record_manifest(s, row, verdict="failed", reason_code=reason_code)
            return True

    def _record_manifest(self, s, row: NodeAttempt, *, verdict: str,
                         reason_code: str | None = None, result: dict | None = None) -> None:
        """给一次尝试落 Manifest 账本（ADR 0002）。只追加，不改 attempt 自身的状态。

        账本不参与调度：`record()` 自己吞异常，这里也把取值过程包住，任何坏数据都只
        丢这一次写入，不能让一次运行因此失败。
        """
        node = s.get(Node, row.node_id)
        if node is None or not node.run_id:
            return
        inputs_hash = None
        outputs_hash = None
        try:
            inputs_hash = content_hash(json.dumps(
                {
                    "node_key": node.node_key,
                    "type": node.type,
                    "assignee": node.assignee_json or {},
                    "deps": sorted(node.deps_json or []),
                    "config": node.config_json or {},
                },
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ))
            versions = _artifact_versions(node, result)
            if versions:
                outputs_hash = content_hash(json.dumps(versions, sort_keys=True, ensure_ascii=False))
        except Exception:
            inputs_hash = None
            outputs_hash = None
        record(
            s,
            run_id=node.run_id,
            node_key=node.node_key,
            attempt=row.attempt_no,
            inputs_hash=inputs_hash,
            outputs_hash=outputs_hash,
            verdict=verdict,
            reason_code=reason_code,
        )

    def _update_node(self, node_id: int, *, status: str, feedback: str | None = None,
                     clear_feedback: bool = False, extra: dict | None = None,
                     drop: list[str] | None = None) -> None:
        with session_scope() as s:
            node = s.get(Node, node_id)
            if node is None:
                return
            node.status = status
            config = dict(node.config_json or {})
            if feedback is not None:
                config["feedback"] = feedback
            if clear_feedback:
                config.pop("feedback", None)
            if extra:
                config.update(extra)
            for key in drop or ():
                config.pop(key, None)
            node.config_json = config

    def _set_run(self, run_id: str, *, status: str, error: str | None = None) -> None:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None or run.status in TERMINAL:
                return
            # 暂停位优先交给带条件的 UPDATE：批次收尾写 running / waiting_human 不能把
            # paused 抹掉，终止态（finished/failed/stopped）仍然照写。
            set_run_status(s, run_id, status, error=error)

    async def _enter_phase(self, run_id: str, node: dict) -> None:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None or run.current_phase == node["phase"]:
                return
            run.current_phase = node["phase"]
        definition = self._definition(run_id)
        names = phase_names(definition)
        await emit(run_id, "phase_entered", node["id"], {
            "phase": node["phase"], "name": names.get(node["phase"], node["phase"]),
        })

    async def _finish(self, run_id: str) -> None:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None or run.status in TERMINAL:
                return
            run.status = "finished"
            run.finished_at = _now()
        await emit(run_id, "run_finished", None, {"status": "finished"})
        harness_adapter.forget(run_id)  # 终态清理执行内核实例；异常在适配层吞掉

    async def _fail(self, run_id: str, reason: str) -> None:
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None or run.status in TERMINAL:
                return
            run.status = "failed"
            run.error = reason
            run.finished_at = _now()
        await emit(run_id, "run_error", None, {"error": reason})
        harness_adapter.forget(run_id)  # 失败也是终态，同样丢掉内核实例
