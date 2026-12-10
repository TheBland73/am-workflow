"""调度循环：按依赖就绪推进波次，占住并发槽，管超时与重试退避。"""

from __future__ import annotations

import asyncio
import random
import traceback
from datetime import UTC, datetime

from app.config import settings
from app.db.base import session_scope
from app.db.models import Run
from app.engine import harness_adapter, judge
from app.engine.roles import catalog as role_catalog
from app.engine.runners import NodeContext, classify_failure
from app.engine.usage import BudgetExceededError, BudgetExtensionRequiredError

from .base import TERMINAL, _now
from .runtime import emit, execute_node, pause_poll_s


class SchedulingMixin:
    """调度循环：拓扑就绪、并发槽、超时与重试退避。"""

    async def _loop(self, run_id: str) -> None:
        stall = 0
        try:
            while True:
                run, nodes = self._load(run_id)
                if run is None or run["status"] in TERMINAL:
                    return
                if run["status"] == "stopped":
                    return

                # 暂停只发生在节点边界：上面这一轮 gather 已经把上一批节点跑完，
                # 此刻正在执行的节点不会被强杀，只是不再起新批。
                if run["status"] == "paused":
                    if not await self._wait_while_paused(run_id):
                        return
                    continue

                if self._open_gate(run_id):
                    self._set_run(run_id, status="waiting_human")
                    return
                if any(n["status"] == "waiting_human" for n in nodes):
                    self._set_run(run_id, status="waiting_human")
                    return

                now = _now()
                ready = [
                    n for n in nodes
                    if n["status"] in ("pending", "ready")
                    and self._deps_done(n, nodes)
                    and self._retry_ready(n, now)
                ]
                if not ready:
                    # 有节点处于退避等待：睡到最早的重试点，而不是空转或误判死锁。
                    wait = self._next_retry_wait(nodes, now)
                    if wait is not None:
                        await asyncio.sleep(wait)
                        continue
                    if all(n["status"] in ("done", "skipped") for n in nodes):
                        await self._finish(run_id)
                    elif any(n["status"] == "failed" for n in nodes):
                        await self._fail(run_id, "存在失败节点，且没有可重试路径")
                    else:
                        # 有节点正在跑（attempt 心跳新鲜）就没有死锁：本轮没有可启动的节点，
                        # 只是因为上游还在跑。真机上见过「评审回流把讨论会议重开、评审自己等它
                        # 跑完」的瞬间，按卡死判死会把一条正常运行的运行整条杀掉。
                        live = self._live_node_keys(run_id)
                        if live:
                            stall = 0
                            await asyncio.sleep(1.0)
                            continue
                        # 没有就绪节点、也没有在跑的节点：先自愈几轮再判死。
                        # 真机上见过「回流把上游重置成 pending，但同一轮里下游仍等着它」的瞬间，
                        # 粗暴判死会把一次可恢复的讨论判成失败；这里把卡住的节点名与缺的依赖写进日志，
                        # 连撞 5 轮才认死，且退避期间会清掉过早的 retry_at。
                        stalled = [
                            n["node_key"] for n in nodes
                            if n["status"] in ("pending", "ready") and not self._deps_done(n, nodes)
                        ]
                        stall += 1
                        if stall <= 5:
                            await emit(run_id, "node_log", None, {
                                "level": "warn",
                                "message": "本轮没有就绪节点，等待回流收敛："
                                           + ("、".join(stalled) or "（无 pending 节点）")
                                           + f"；第 {stall}/5 次",
                            })
                            for n in nodes:
                                if n["status"] in ("pending", "ready") and self._deps_done(n, nodes):
                                    self._update_node(n["id"], drop=["retry_at"])
                            await asyncio.sleep(1.0)
                            continue
                        await self._fail(
                            run_id,
                            "调度停滞：存在依赖未满足的节点（"
                            + ("、".join(stalled) or "无 pending 节点")
                            + "）",
                        )
                    return

                self._set_run(run_id, status="running")
                wave = min(n["wave"] if n["wave"] is not None else 0 for n in ready)
                batch = [n for n in ready if (n["wave"] if n["wave"] is not None else 0) == wave]
                slots = self._slots()
                await asyncio.gather(*(self._run_node(run_id, n, slots) for n in batch))
                stall = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 编排器自身异常：标记失败，保留堆栈到事件
            await emit(run_id, "run_error", None,
                       {"error": f"编排器异常：{exc}", "trace": traceback.format_exc()[-4000:]})
            self._set_run(run_id, status="failed", error=f"编排器异常：{exc}")
        finally:
            self._running.discard(run_id)

    async def _wait_while_paused(self, run_id: str) -> bool:
        """在节点边界等暂停解除；返回 False 表示 run 已结束，调度器该退出。

        直接读库而不是靠进程内 Event：pause/resume 由别的请求写进来，
        轮询数据库在多 worker、进程重启后同样成立，也不会丢唤醒。
        """
        while True:
            with session_scope() as s:
                run = s.get(Run, run_id)
                if run is None:
                    return False
                status = run.status
            if status in TERMINAL:
                return False
            if status != "paused":
                return True
            # 暂停期间不空转烧 CPU：0.5s 一轮，恢复 / 停止最迟一个轮询间隔被看到。
            await asyncio.sleep(pause_poll_s())

    async def _run_node(self, run_id: str, node: dict,
                        slots: asyncio.Semaphore | None = None) -> None:
        # 人工节点由角色声明决定，而不是 type 字符串：human=true 的角色无论挂什么类型都要等人。
        if role_catalog.is_human_node(node):
            decider = judge.gate_decider(run_id, dict(node.get("config") or {}),
                                         node["node_key"])
            if decider == "auto":
                await self._auto_pass_gate(run_id, node)
            elif decider == "model":
                await self._judge_gate(run_id, node)
            else:
                await self._open_human_gate(run_id, node)
            return
        # 闸门放在建 attempt 之前：排队中的节点不应显示 running，也不应吃掉超时预算。
        async with (slots or self._slots()):
            await self._run_attempt(run_id, node)

    def _slots(self) -> asyncio.Semaphore:
        """事件循环级的全局并发闸门（同一进程内多个 run 共享 AM_NODE_CONCURRENCY）。

        挂在 loop 对象上而不是模块全局：既不跨 loop 复用（测试/多 loop 安全），
        也能在设置变更后按新上限重建。
        """
        loop = asyncio.get_running_loop()
        size = max(1, settings.node_concurrency)
        try:
            sem = getattr(loop, "_am_node_slots", None)
            if sem is None or getattr(loop, "_am_node_slots_size", None) != size:
                sem = asyncio.Semaphore(size)
                loop._am_node_slots = sem
                loop._am_node_slots_size = size
            return sem
        except AttributeError:
            # uvloop 等不允许给 loop 挂属性的实现：退化为本次调用一个闸门，仍限制本 run 的并发。
            return asyncio.Semaphore(size)

    async def _run_attempt(self, run_id: str, node: dict) -> None:
        attempt_no = self._next_attempt_no(node["id"])
        attempt_id = self._create_attempt(node["id"], attempt_no)
        self._update_node(node["id"], status="running", drop=["retry_at"])
        await self._enter_phase(run_id, node)
        await emit(run_id, "node_started", node["id"], {
            "node_key": node["node_key"], "type": node["type"],
            "name": node["name"], "attempt": attempt_no,
        })
        ctx = NodeContext(
            run_id=run_id, node_id=node["id"], node_key=node["node_key"],
            type=node["type"], name=node["name"], phase=node["phase"],
            config=dict(node["config"] or {}), assignee=dict(node["assignee"] or {}),
            attempt_id=attempt_id, attempt_no=attempt_no,
            feedback=(node["config"] or {}).get("feedback"),
            idea=self._idea(run_id),
            type_key=str((node["config"] or {}).get("type_key") or ""),
        )
        timeout = self._timeout_for(node)
        heartbeat = asyncio.create_task(self._heartbeat(attempt_id))
        # 灰度接线：legacy 仍走包级 execute_node（16 处测试打桩点就在它身上），
        # 其它内核交给桥。两条路都产出同一种 result dict，下面的分流一行不改。
        if harness_adapter.harness_name(run_id) == harness_adapter.LEGACY:
            runner = execute_node(ctx)
        else:
            runner = harness_adapter.run_via_bridge(ctx)
        try:
            if timeout > 0:
                result = await asyncio.wait_for(runner, timeout)
            else:
                result = await runner
        except asyncio.CancelledError:
            # stop() / 进程退出：留下可诊断的 attempt 收据，节点回到可重入的 pending。
            self._fail_attempt(attempt_id, "运行被取消，attempt 未回执", reason_code="cancelled")
            self._update_node(node["id"], status="pending")
            raise
        except TimeoutError:
            await self._handle_failure(
                run_id, node, attempt_id, attempt_no,
                f"节点执行超时（{timeout:g}s，可用节点 config.timeout_s 覆盖）", False,
            )
            return
        except BudgetExtensionRequiredError as exc:
            # 美元预算超限不是失败：开门让人决定追加额度，run 停在 waiting_human。
            await self._open_budget_extension(run_id, node, attempt_id, exc)
            return
        except Exception as exc:
            message, fatal = classify_failure(exc)
            await self._handle_failure(
                run_id, node, attempt_id, attempt_no, message, fatal,
                reason_code="budget" if isinstance(exc, BudgetExceededError) else None,
            )
            return
        finally:
            heartbeat.cancel()

        if not self._finish_attempt(attempt_id, result):
            # 本次执行已被判死（恢复流程 / 另一个调度器接手）：结果不入账，节点状态归别人。
            # 这里再往前走一步就会把别人写的 done / pending 改写回来。
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": (f"{node['node_key']} 第 {attempt_no} 次执行的收据已被作废，"
                            f"结果不再入账（执行权已易主）"),
            })
            return
        verdict = str(result.get("verdict") or "")
        if result.get("suspended"):
            # 会议在确认点挂起：门、节点与运行的状态已由会议运行器置好，这里只补一条事件。
            # 挂起中的节点被多余调度时（already_waiting）不重复发，事件流不刷屏。
            if not result.get("already_waiting"):
                checkpoint = result.get("checkpoint") or {}
                await emit(run_id, "meeting_suspended", node["id"], {
                    "meeting_id": result.get("meeting_id"), "gate_id": checkpoint.get("id"),
                    "kind": checkpoint.get("kind")})
            return
        if result.get("reroute"):
            await self._handle_reroute(run_id, node, result["reroute"])
            return
        if node["type"] == "REVIEW" and verdict == "block":
            await self._handle_review_block(run_id, node, attempt_id, attempt_no, result)
            return
        # 角色层的 block / rework 与 REVIEW 的 block 走同一条回流语义：
        # 定位目标 → 重置目标与下游 → 判据节点自身轮次 +1；轮次用尽转人工。
        if verdict in ("block", "rework"):
            await self._handle_role_rework(run_id, node, attempt_id, attempt_no, result)
            return
        if result.get("restore_to"):
            # 回滚分支自己决定节点状态（可能升级人工），不再落到下面的 done。
            await self._handle_restore_result(run_id, node, attempt_no, result)
            return
        self._update_node(node["id"], status="done", clear_feedback=True,
                          drop=["retry_at", "retry_count"])
        await emit(run_id, "node_finished", node["id"], {
            "node_key": node["node_key"], "attempt": attempt_no, **result,
        })

    def _deps_done(self, node: dict, nodes: list[dict]) -> bool:
        status = {n["node_key"]: n["status"] for n in nodes}
        return all(status.get(dep) in ("done", "skipped") for dep in node["deps"])

    def _timeout_for(self, node: dict) -> float:
        raw = (node.get("config") or {}).get("timeout_s")
        try:
            configured = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            configured = None
        # 显式 config 优先；AM_RETRY_MATRIX=on 时按节点类型取矩阵（S14 · 02 C8）。
        return settings.timeout_for(node.get("type"), configured)

    def _retry_delay(self, attempt_no: int) -> float:
        """指数退避 + equal jitter（Temporal/Airflow 的 retry policy 简化版）。"""
        base = max(0.0, float(settings.retry_base_s))
        if base <= 0:
            return 0.0
        cap = max(base, float(settings.retry_max_s))
        ceiling = min(base * (2 ** max(0, attempt_no - 1)), cap)
        return round(random.uniform(ceiling / 2, ceiling), 3)

    def _retry_ready(self, node: dict, now: datetime) -> bool:
        raw = (node.get("config") or {}).get("retry_at")
        if not raw:
            return True
        due = self._parse_dt(raw)
        return due is None or due <= now

    def _next_retry_wait(self, nodes: list[dict], now: datetime) -> float | None:
        due: list[datetime] = []
        for n in nodes:
            if n["status"] not in ("pending", "ready") or not self._deps_done(n, nodes):
                continue
            raw = (n.get("config") or {}).get("retry_at")
            dt = self._parse_dt(raw)
            if dt is not None and dt > now:
                due.append(dt)
        if not due:
            return None
        delta = (min(due) - now).total_seconds()
        # 上限 5s：兼顾退避精度与停机/门决策的响应速度。
        return max(0.05, min(delta, 5.0))

    @staticmethod
    def _parse_dt(raw) -> datetime | None:
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(str(raw))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
