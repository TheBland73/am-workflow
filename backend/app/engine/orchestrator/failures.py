"""失败与回流：节点失败、评审驳回、角色升级、回看返工。"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from datetime import timedelta
from pathlib import Path

from app.config import settings
from app.db.base import session_scope
from app.db.models import Meeting, Message, Node, NodeAttempt, Run, Task
from app.engine import changelog
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.gates import GateError
from app.engine.runners import NodeContext, lesson_for
from app.storage import run_dir, workspace_dir

from . import repair as repair_flow
from .base import _now
from .runtime import emit

# 进程重启 / 运行取消留下的收据不是"真实执行"：它们没有回执、也没烧 token。
# 重试预算只数真正跑过的尝试，否则一次热重启就能白吃一格 max_attempts。
_VOID_ERROR_PREFIXES = ("进程重启", "运行被取消")

# 恢复环防护（P2-4）：同一 error_code 连续升级到这个次数就熔断、冻结现场，不再开门。
_ESCALATION_LIMIT = 3
# 冻结现场的口径：工作区里单文件超过这个大小就不抄正文（只记清单），总量超过
# _FREEZE_TOTAL 就停止抄新文件——冻结是为了留证，不是为了把磁盘抄满。
_FREEZE_FILE_LIMIT = 256 * 1024
_FREEZE_TOTAL = 8 * 1024 * 1024
_FREEZE_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest-tmp"}


def _attempts_used(node_id: int, baseline: int = 0) -> int:
    """这个节点真正执行过的尝试次数（failed/done，且不是重启/取消留下的空转收据）。

    ``baseline`` 是人工放行时记下的起点：那之前的尝试已经由人处理过，
    不该继续占着重试预算的名额。
    """
    with session_scope() as s:
        rows = (
            s.query(NodeAttempt)
            .filter(NodeAttempt.node_id == node_id,
                    NodeAttempt.status.in_(("failed", "done")))
            .all()
        )
    used = 0
    for row in rows:
        error = str(row.error or "")
        if error.startswith(_VOID_ERROR_PREFIXES):
            continue
        used += 1
    return max(0, used - max(0, baseline))


def _behaviour_hint(attempt_id: int) -> str:
    """上一次尝试的工具直方图：重试时要让下一次看见"上次是怎么失败的"。

    每次尝试都是干净上下文，模型看不到上一次的对话，唯一的通道就是 feedback。
    只重复错误信息（"超过最大步数"）它下一轮还是同一个走法；把"读了 19 次、写了 0 次"
    摆出来，才有机会改变策略。
    """
    with session_scope() as s:
        rows = s.query(Message).filter(Message.attempt_id == attempt_id).all()
        payloads = [(row.role, dict(row.content_json or {})) for row in rows]
    counts: Counter[str] = Counter()
    for role, payload in payloads:
        if role != "assistant":
            continue    # 只数模型发起的工具调用，tool 结果行只是回声
        for call in payload.get("tool_calls") or []:
            name = str((call or {}).get("name") or "")
            if name:
                counts[name] += 1
    if not counts:
        return ""
    total = sum(counts.values())
    parts = "、".join(f"{name}×{n}" for name, n in counts.most_common(5))
    hints = [f"上次共 {total} 次工具调用：{parts}"]
    if not counts.get("write_file"):
        hints.append("一个文件都没写——本次前 4 步内必须先 write_file 落盘")
    if not counts.get("finish"):
        hints.append("没有调用 finish——收尾必须 finish，否则本轮仍判未完成")
    if counts.get("run_command") and not counts.get("write_file"):
        hints.append("先写再跑：测试跑得再多也补不上没写的文件")
    return "；".join(hints) + "。"


def _with_hint(message: str, attempt_id: int) -> str:
    """错误原文 + 行为统计；统计取不到时保持原文，别为了一段建议把反馈搞坏。"""
    try:
        hint = _behaviour_hint(attempt_id)
    except Exception:      # 诊断是附加信息，查询失败不该让重试流程中断
        hint = ""
    return f"{message}\n调整建议（依据上次尝试）：{hint}" if hint else message


def _freeze_stem(node_key: str) -> str:
    """冻结文件名的主干：node_key 里的 ``:``/``/`` 换成 ``_``，免得落盘时被当成路径。"""
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in (node_key or "node"))
    return safe or "node"


def _freeze_name(node_key: str, attempt_no: int) -> str:
    """冻结目录名：``<node_key>-attempt<n>``。"""
    return f"{_freeze_stem(node_key)}-attempt{int(attempt_no)}"


def _freeze_workspace(source: Path, target: Path) -> dict:
    """把失败现场的工作区抄一份到 ``target``：清单全抄，正文有上限。

    口径（体积大时只复制清单 + 关键文件）：
    - 跳过 ``.git`` / ``node_modules`` / ``__pycache__`` / 虚拟环境 / 测试临时目录；
    - 单文件 ≤ ``_FREEZE_FILE_LIMIT`` 才抄正文，超了只在清单里记大小；
    - 累计正文 ≤ ``_FREEZE_TOTAL``，到顶后只记清单（``MANIFEST.jsonl`` 里标 ``copied:false``）。
    清单落在 ``target/MANIFEST.jsonl``（每行一个文件），缺什么一眼能看出来。
    """
    target.mkdir(parents=True, exist_ok=True)
    manifest = target / "MANIFEST.jsonl"
    copied = 0
    total = 0
    files = 0
    rows: list[str] = []
    if not source.exists():
        manifest.write_text("", encoding="utf-8")
        return {"path": str(target), "files": 0, "copied": 0, "bytes": 0, "manifest": str(manifest)}
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source)
        # 只看工作区内部的分量：工作区本身可能就躺在 .pytest-tmp / node_modules 下面，
        # 拿绝对路径去比会把整个现场都跳过去。
        if any(part in _FREEZE_SKIP_DIRS for part in rel.parts):
            continue
        files += 1
        try:
            size = path.stat().st_size
        except OSError:
            continue
        keep = size <= _FREEZE_FILE_LIMIT and total + size <= _FREEZE_TOTAL
        if keep:
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(path, dest)
                copied += 1
                total += size
            except OSError:
                keep = False
        rows.append(json.dumps({"path": str(rel).replace("\\", "/"), "bytes": size,
                                "copied": keep}, ensure_ascii=False))
    manifest.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    return {"path": str(target), "files": files, "copied": copied, "bytes": total,
            "manifest": str(manifest)}


def _freeze_scene(run_id: str, node_key: str, attempt_no: int, *, message: str,
                  code: str, count: int) -> dict:
    """冻结现场：工作区快照 + 最后一次输出 + 失败原因，返回把落点（供事件与库记录）。

    目录是 ``runs/<run_id>/frozen/<node_key>-attempt<n>/``，最后一次输出单独落
    ``runs/<run_id>/frozen/<node_key>-last-output.txt``（按节点 key 命名，不跟 attempt 走，
    所以永远是最新的那份）。两次写都吞自己的 OSError：冻结是取证，不能反过来把流程再炸一次，
    但失败原因里会写明缺哪些文件（``frozen["errors"]``）。
    """
    frozen_dir = Path(run_dir(run_id)) / "frozen"
    target = frozen_dir / _freeze_name(node_key, attempt_no)
    info = _freeze_workspace(Path(workspace_dir(run_id)), target)
    errors: list[str] = []
    output_file = frozen_dir / f"{_freeze_stem(node_key)}-last-output.txt"
    try:
        frozen_dir.mkdir(parents=True, exist_ok=True)
        output_file.write_text(message or "", encoding="utf-8")
    except OSError as exc:
        errors.append(f"last-output: {exc}")
    try:
        (target / "FREEZE.json").write_text(json.dumps({
            "node_key": node_key, "attempt": int(attempt_no), "error_code": code,
            "streak": int(count), "frozen_at": _now().isoformat(), "message": message,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        errors.append(f"FREEZE.json: {exc}")
    return {**info, "output": str(output_file), "errors": errors}


def _bump_escalation_streak(node_id: int, code: str) -> int:
    """把"同一 error_code 连续升级"的计数 +1 并落库，返回加完后的次数（P2-4）。

    计数存 ``Node.config_json["escalation_streak"] = {"error_code": code, "count": n}``：
    就是 JSON 列里追加一个键，进程重启后仍在（不新开列，也不放内存）。

    **连续**只按 error_code 认：换了码从 1 重新数。人工点「通过」不清零——清零的话
    「同因失败 → 点通过 → 同因失败 → 点通过」这种无出口的恢复环永远数不到 3，
    这条防护就白写了。真正让人有出口的是 ``_escalation_repeated`` 与升级门本身。
    """
    with session_scope() as s:
        node = s.get(Node, node_id)
        if node is None:
            return 1
        config = dict(node.config_json or {})
        streak = dict(config.get("escalation_streak") or {})
        count = int(streak.get("count") or 0)
        if streak.get("error_code") != code:
            count = 0
        count += 1
        node.config_json = {
            **config,
            "escalation_streak": {
                "error_code": code, "count": count,
                "updated_at": _now().isoformat(),
            },
        }
        s.flush()
    return count


def _escalation_payload(node: dict, message: str, **extra) -> dict:
    """失败转人工门的载荷：标题/描述/反馈/目标节点，前端不用再猜这扇门在等什么。"""
    return {
        "title": f"{node['name']}：需要你决定",
        "description": message,
        "feedback": message,
        "targets": [node["node_key"]],
        **extra,
    }


def _doc_first_status(run_id: str) -> dict[str, str]:
    """文档优先的任务状态表：文档写了 ``status`` 就是它，没写才回落库（legacy run 即库值）。"""
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
    return {str(row["task_uid"]): str(row["status"]) for row in task_rows(run_id, rows)}


def _revert_tasks(run_id: str, task_uids: list[str], status: str = "pending") -> list[str]:
    """把任务打回去：库与文档都改，返回真正动过的 uid。

    要不要动手由文档说了算（``_doc_first_status``）：只比 ``Task.status`` 时，「文档说 done、
    库说 pending」会被当成「已经回退过」而漏改，评审报告接着按 done 读。
    写序先库后文档（同 ``runners.common._mark_task``）：回退动作不能被文档写失败挡住，
    文档写回是尽力而为的投影，失败只 warning。
    """
    current = _doc_first_status(run_id)
    changed = [uid for uid in task_uids if current.get(uid) not in (None, status)]
    if not changed:
        return []
    with session_scope() as s:
        for uid in changed:
            row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == uid).one_or_none()
            if row is not None:
                row.status = status
    from app.engine.runners.common import _write_status_back

    for uid in changed:
        _write_status_back(run_id, uid, status)
    return changed


def _node_keys(run_id: str) -> dict[str, str]:
    """任务 uid → 承载它的节点 key：文档写了 ``node-key`` 就用文档的，没写才回落库。

    空串一律保留（调用方靠它判断"这行没指定节点"），不做默认值归一。
    """
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
        keys = {str(row.task_uid): str(row.node_key or "") for row in rows}
    for task in read_task_doc(run_id).tasks:
        node_key = str(task.get("node_key") or "").strip()
        if node_key:
            keys[str(task.get("task_uid") or "")] = node_key
    return keys


def _round_ceiling(configured: int) -> int:
    """返工轮数的运维上限（`AM_MAX_REWORK_ROUNDS`）：节点 config 只能往下调。

    人显式放行的 `extra_round` 不受它约束——那是人的决定，不是配置的默认值。
    """
    return max(1, min(int(configured), int(settings.max_rework_rounds)))


def _with_feedback(config: dict | None, feedback: str | None,
                   kind: str | None = None) -> dict:
    """经包入口取 `with_feedback`：`tests/test_reroute_marker.py` 打桩的是
    `app.engine.orchestrator.with_feedback`，直接 import 会让补丁失效。"""
    from app.engine import orchestrator as pkg

    return pkg.with_feedback(config, feedback, kind)


class FailureMixin:
    """失败回流：驳回级联、返工、角色升级、回看。"""

    async def _circuit_open(self, run_id: str, node: dict, message: str,
                            attempt_no: int = 0) -> bool:
        """同一 error_code 连续第 3 次升级：冻结现场、直接判死，不再开门（P2-4）。

        必须在 ``request_gate`` **之前**调用：这里返回 True 就表示"这一轮不许再开升级门"，
        调用方立刻 return，于是同一错误码反复升级的环被切断在门口。

        返回 False 时说明还没到上限，计数已经 +1 落库（``escalation_streak``），
        进程重启后接着数。
        """
        code = repair_flow.error_code(message)
        count = _bump_escalation_streak(node["id"], code)
        if count < _ESCALATION_LIMIT:
            return False
        frozen = _freeze_scene(run_id, str(node["node_key"]), attempt_no,
                               message=message, code=code, count=count)
        reason = f"同一错误码连续 {_ESCALATION_LIMIT} 次升级，已冻结现场：{code}"
        self._update_node(node["id"], status="failed", feedback=reason,
                          drop=["retry_at", "feedback_kind"],
                          extra={"escalation": True, "escalation_reason": message,
                                 "escalation_streak": {"error_code": code, "count": count},
                                 "frozen_scene": frozen.get("path"),
                                 "frozen_output": frozen.get("output")})
        self._set_run(run_id, status="failed", error=reason)
        await emit(run_id, "scene_frozen", node["id"], {
            "node_key": node["node_key"], "error_code": code, "count": count,
            "attempt": int(attempt_no), "path": frozen.get("path"),
            "output": frozen.get("output"), "files": frozen.get("files"),
            "copied_files": frozen.get("copied"),
            "errors": list(frozen.get("errors") or []),
        })
        await emit(run_id, "node_log", node["id"], {"level": "error", "message": reason})
        await emit(run_id, "run_error", None, {"error": reason})
        changelog.note_node(node, "failed", f"节点「{node['name']}」熔断：{reason}",
                            run_id=run_id,
                            detail=f"第 {attempt_no} 次尝试；现场冻结在 {frozen.get('path')}")
        return True

    async def _handle_failure(self, run_id: str, node: dict, attempt_id: int,
                              attempt_no: int, message: str, fatal: bool) -> None:
        """一次尝试失败后的流：有预算就带反馈重试；预算用完转人工，人处理过同因才判死。

        顺序是硬约定：``retry`` 判定在前，``_escalation_repeated`` 在后。人工 approve
        会写 ``last_human_retry_at`` 并重置 ``retry_baseline``，所以 approve 之后的同因
        失败先走完整一轮重试（同因失败一次只够触发重试）；预算再次用完时只会再转一次
        人工，而不是当场终止——"点同意"必须真的买到机会（缺陷 run df1209a8dff3）。
        """
        self._fail_attempt(attempt_id, message)
        # 预算按"真实执行过的尝试"算：attempt_no 会被热重启留下的空转收据推高，
        # 拿它跟 max_attempts 比会把只跑了两次的节点误判成"达到最大重试"。
        # 人工放行时记的基线从这里扣掉，否则点一次「通过」只买到一次机会。
        baseline = int((node["config"] or {}).get("retry_baseline") or 0)
        used = _attempts_used(node["id"], baseline)
        # VERIFY 不走原地重试（P2-3）：同一条验证命令在同一个工作区上重跑，产物没变、
        # 结果就不会变，只会白烧预算。修复交给 fix_<task_uid> 节点，verify 的第一次机会
        # 由返工产出换来；没有任务可改时下面的返工入口会返回 None，退回原来的重试路径。
        retry = (not fatal) and not repair_flow.is_verify_node(node) and used < node["max_attempts"]
        await emit(run_id, "node_failed", node["id"], {
            "node_key": node["node_key"], "attempt": attempt_no, "error": message,
            "will_retry": retry,
        })
        if retry:
            delay = self._retry_delay(attempt_no)
            seq = int((node["config"] or {}).get("feedback_seq") or 0)
            extra: dict = {"retry_count": attempt_no, "feedback_kind": "auto_retry",
                           "feedback_seq": seq + 1}
            if delay > 0:
                extra["retry_at"] = (_now() + timedelta(seconds=delay)).isoformat()
            feedback = _with_hint(message, attempt_id)
            self._update_node(node["id"], status="pending", feedback=feedback, extra=extra)
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": (
                    f"第 {attempt_no}/{node['max_attempts']} 次尝试失败，"
                    f"{delay:.1f}s 后带反馈重试：{feedback[:300]}"
                ),
            })
            if delay > 0:
                await emit(run_id, "node_retry_scheduled", node["id"], {
                    "node_key": node["node_key"], "attempt": attempt_no,
                    "delay_s": round(delay, 3), "next_attempt": attempt_no + 1,
                })
            return

        # 返工语义（P2-3）：第一次验证失败不开门、不判死，先给受影响任务开 fix 节点。
        # 依赖方向是「verify 依赖 fix」：fix 跑完 → verify 重新 ready → 复跑同一命令。
        # 第 2 次失败时这里返回 None，落到下面的升级门，payload 里带 fix 历史与证据摘要。
        if not fatal and repair_flow.is_verify_node(node):
            opened = await repair_flow.open_repair(
                self, run_id, node, attempt_id=attempt_id, attempt_no=attempt_no,
                message=message, used_attempts=used,
            )
            if opened is not None:
                return

        from app.engine.gates import request_gate

        # 恢复环防护（P2-4）：同一 error_code 连续第 3 次升级时冻结现场直接判死，
        # 这里返回 True 就意味着不再 request_gate——先检查计数，再谈开门。
        if await self._circuit_open(run_id, node, message, attempt_no):
            return

        if self._escalation_repeated(node["id"], message):
            # 同一节点、同一条原因，人在**上一次要求重跑之前**已经点过「同意/驳回」，
            # 还凑不齐就只能认账：再开一扇一模一样的门，用户只会觉得「点同意没用」。
            # 判据里的时间过滤保证 approve 本身不算证据——人工放行后的第一轮不会到这里。
            reason = (f"同一原因已由人工处理过，仍然无法推进：{message[:400]}"
                      f"（要让这一步继续，先改配置或补组员，再点重试）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": message,
                                     "escalation_repeated": True})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": reason[:300]})
            await emit(run_id, "run_error", None, {"error": reason[:500]})
            changelog.note_node(node, "failed", f"节点「{node['name']}」失败，运行终止",
                                run_id=run_id,
                                detail=f"第 {attempt_no} 次尝试；同一原因已被人处理过：{message[:400]}")
            return

        self._update_node(node["id"], status="waiting_human", feedback=message,
                          drop=["retry_at", "feedback_kind"],
                          extra={"escalation": True, "escalation_reason": message})
        gate = request_gate(run_id, node["id"], feedback=message, kind="escalation",
                            payload=_escalation_payload(
                                node, message, attempt=attempt_no,
                                **repair_flow.repair_extra(node)))
        self._set_run(run_id, status="waiting_human")
        lesson_for(NodeContext(
            run_id=run_id, node_id=node["id"], node_key=node["node_key"], type=node["type"],
            name=node["name"], phase=node["phase"], config=node["config"] or {},
            assignee=node["assignee"] or {}, attempt_id=attempt_id, attempt_no=attempt_no,
        ), message)
        await emit(run_id, "gate_requested", node["id"], {
            **gate, "reason": "达到最大重试次数，转人工", "escalation": True,
        })
        changelog.note_node(node, "failed", f"节点「{node['name']}」转人工（第 {attempt_no} 次尝试失败）",
                            run_id=run_id, detail=message[:400])

    async def _handle_reroute(self, run_id: str, node: dict, instruction: dict) -> None:
        """把指令里的节点定点重开并带反馈（不级联），当前节点轮次加一；轮次用尽转人工。

        评审、确认这类循环靠它承载：评审会议依赖讨论会议，所以讨论会议重跑完成之前，
        评审会议不会被调度。extra_round 为真表示人已同意再评一轮：轮次和上限一起加一。
        """
        config = dict(node["config"] or {})
        try:
            round_no = max(1, int(config.get("round") or 1))
            max_rounds = _round_ceiling(int(config.get("max_rounds") or 3))
        except (TypeError, ValueError):
            round_no, max_rounds = 1, _round_ceiling(3)
        targets = [str(key) for key in (instruction.get("targets") or [])]
        feedback = str(instruction.get("feedback") or "")
        extra_round = bool(instruction.get("extra_round"))

        if round_no >= max_rounds and not extra_round:
            reason = f"回流已达 {max_rounds} 轮：{feedback[:500]}"
            self._update_node(node["id"], status="waiting_human", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": reason})
            from app.engine.gates import request_gate

            if await self._circuit_open(run_id, node, reason, round_no):
                return
            gate = request_gate(run_id, node["id"], feedback=reason, kind="escalation",
                                payload=_escalation_payload(node, reason, targets=targets,
                                                            round=round_no))
            self._set_run(run_id, status="waiting_human")
            await emit(run_id, "node_rerouted", node["id"], {
                "from": node["node_key"], "targets": targets, "round": round_no,
                "max_rounds": max_rounds, "escalated": True})
            await emit(run_id, "gate_requested", node["id"],
                       {**gate, "reason": "回流轮次用尽，转人工", "escalation": True})
            return

        bump = {"round": round_no + 1}
        if extra_round:
            bump["max_rounds"] = max(max_rounds, round_no + 1)
        self_feedback = str(instruction.get("self_feedback") or "").strip()
        # 发起节点、目标节点与"已回流"标记放进同一个事务：进程级中断不会留下
        # "轮次已加、目标没重开"或"目标对同一反馈重复返工"的半截状态。
        reset: list[str] = []
        with session_scope() as s:
            initiator = s.get(Node, node["id"])
            if initiator is not None:
                cfg = dict(initiator.config_json or {})
                if self_feedback:
                    updated = _with_feedback(cfg, self_feedback, "reroute_self")
                    cfg = {**updated, **bump}
                    cfg.pop("retry_at", None)
                else:
                    cfg = {**cfg, **bump}
                    cfg.pop("retry_at", None)
                    cfg.pop("feedback", None)
                    cfg.pop("feedback_kind", None)
                initiator.config_json = cfg
                initiator.status = "pending"
            rows = (
                s.query(Node)
                .filter(Node.run_id == run_id)
                .order_by(Node.order_index.asc(), Node.id.asc())
                .all()
            )
            for other in rows:
                if other.node_key in targets and other.status != "running":
                    updated = _with_feedback(dict(other.config_json or {}), feedback, "reroute")
                    cfg = {**updated}
                    cfg.pop("retry_at", None)
                    cfg.pop("retry_count", None)
                    other.config_json = cfg
                    other.status = "pending"
                    reset.append(other.node_key)
            # "已回流"的标记在目标节点确实重开之后才写（目标正在运行被跳过时不写）：
            # 协议不再提前写，这样进程在编排器接受回流之前中断时，重入的协议会重新发起回流而不是空等返工。
            if reset:
                meeting = (
                    s.query(Meeting)
                    .filter(Meeting.node_id == node["id"])
                    .order_by(Meeting.id.desc())
                    .first()
                )
                if meeting is not None:
                    meeting.state_json = {**(meeting.state_json or {}), "rework_pending": True}
        await emit(run_id, "node_rerouted", node["id"], {
            "from": node["node_key"], "targets": reset, "round": round_no + 1,
            "max_rounds": bump.get("max_rounds", max_rounds), "escalated": False})
        skipped = [key for key in targets if key not in reset]
        if skipped:
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": f"回流目标未重置（正在运行或不存在）：{'、'.join(skipped)}"})

    async def _handle_review_block(self, run_id: str, node: dict, attempt_id: int,
                                   attempt_no: int, result: dict) -> None:
        """评审阻塞：回退对应 dev 任务并重跑 verify/review；轮次用尽则转人工门。"""
        config = dict(node.get("config") or {})
        round_no = int(config.get("round") or 1)
        max_rounds = _round_ceiling(int(config.get("max_rounds") or 2))
        summary = str(result.get("summary") or "评审未通过")
        _, nodes = self._load(run_id)
        dev_nodes = {
            n["node_key"][4:]: n for n in nodes if n["node_key"].startswith("dev_")
        }
        targets = [str(uid) for uid in (result.get("targets") or [])]
        targets = [uid for uid in targets if uid in dev_nodes]
        if not targets:
            targets = [uid for uid, n in dev_nodes.items() if n["status"] == "done"]
        message = summary
        if result.get("blocking"):
            message = f"{summary}（{result.get('blocking')} 个阻塞项）"

        if round_no >= max_rounds:
            reject = f"评审连续 {round_no} 轮未通过，返工轮次已用尽：{summary}"
            self._update_node(
                node["id"], status="waiting_human", feedback=reject, drop=["retry_at"],
                extra={"escalation": True, "escalation_reason": reject},
            )
            from app.engine.gates import request_gate

            if await self._circuit_open(run_id, node, reject, round_no):
                return
            gate = request_gate(run_id, node["id"], feedback=reject, kind="escalation",
                                payload=_escalation_payload(node, reject, targets=targets,
                                                            round=round_no))
            self._set_run(run_id, status="waiting_human")
            await emit(run_id, "review_blocked", node["id"], {
                "round": round_no, "max_rounds": max_rounds, "targets": targets,
                "summary": summary[:500], "escalated": True,
            })
            await emit(run_id, "gate_requested", node["id"], {
                **gate, "reason": "评审阻塞且返工轮次用尽", "escalation": True,
            })
            lesson_for(NodeContext(
                run_id=run_id, node_id=node["id"], node_key=node["node_key"],
                type=node["type"], name=node["name"], phase=node["phase"],
                config=config, assignee=node.get("assignee") or {},
                attempt_id=attempt_id, attempt_no=attempt_no,
            ), reject)
            return

        # 回退：dev 目标 + verify + review 自身（review 轮次 +1）。
        self._update_node(node["id"], status="pending", feedback=message,
                          extra={"round": round_no + 1}, drop=["retry_at"])
        for other in nodes:
            if other["node_key"] == "verify" and other["status"] in ("done", "failed", "running"):
                self._update_node(other["id"], status="pending", drop=["retry_at"])
        _revert_tasks(run_id, targets)
        for uid in targets:
            self._update_node(dev_nodes[uid]["id"], status="pending",
                              feedback=message, drop=["retry_at"])
        await emit(run_id, "review_blocked", node["id"], {
            "round": round_no, "max_rounds": max_rounds, "targets": targets,
            "issues": int(result.get("issues") or 0),
            "blocking": int(result.get("blocking") or 0),
            "summary": summary[:500], "escalated": False,
        })
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": (
                f"评审第 {round_no}/{max_rounds} 轮发现阻塞，已回退 "
                f"{', '.join(targets) or '（无目标）'} 并重跑验证"
            ),
        })

    def _nodes_for_targets(self, run_id: str, targets: list[str],
                           nodes: list[dict]) -> list[str]:
        """任务 uid → 承载它的节点 key。

        角色层只认任务（"T3 不合格"），编排器只认节点（"dev_T3 要重跑"），这里做桥接。
        顺序：任务行的 node_key（文档优先） → 旧模板的 dev_<uid> → 同名节点。
        """
        by_key = {n["node_key"]: n for n in nodes}
        wanted: list[str] = []
        keys = _node_keys(run_id)
        for uid in targets:
            key = str(uid or "").strip()
            if not key:
                continue
            candidates = []
            if keys.get(key, "").strip():
                candidates.append(keys[key])
            candidates.extend([f"dev_{key}", key])
            for candidate in candidates:
                if candidate in by_key and candidate not in wanted:
                    wanted.append(candidate)
                    break
        return wanted

    async def _escalate_role(self, run_id: str, node: dict, attempt_id: int,
                             attempt_no: int, reason: str, result: dict,
                             event: str) -> None:
        from app.engine.gates import request_gate

        # 供应商掉线、配置写错这类问题，人点一百次同意也没用：同一原因已经处理过一次，
        # 说明再开一扇同款门只会把页面变成「点同意 → 又报错」的死循环，直接停下来。
        if self._escalation_repeated(node["id"], reason):
            message = (f"同一原因已经处理过一次，仍然失败：{reason[:300]}"
                       f"（先修好供应商或配置，再在这一步点重试）")
            self._update_node(node["id"], status="failed", feedback=reason,
                              drop=["retry_at", "feedback_kind"],
                              extra={"escalation": True, "escalation_reason": reason,
                                     "escalation_repeated": True})
            self._set_run(run_id, status="failed")
            await emit(run_id, "node_log", node["id"], {
                "level": "error", "message": message[:300]})
            await emit(run_id, "run_error", None, {"error": message[:500]})
            return

        if await self._circuit_open(run_id, node, reason, attempt_no):
            return
        self._update_node(node["id"], status="waiting_human", feedback=reason,
                          drop=["retry_at"],
                          extra={"escalation": True, "escalation_reason": reason})
        gate = request_gate(run_id, node["id"], feedback=reason, kind="escalation",
                            payload=_escalation_payload(node, reason,
                                                        round=result.get("round")))
        self._set_run(run_id, status="waiting_human")
        lesson_for(NodeContext(
            run_id=run_id, node_id=node["id"], node_key=node["node_key"], type=node["type"],
            name=node["name"], phase=node["phase"], config=dict(node["config"] or {}),
            assignee=node.get("assignee") or {}, attempt_id=attempt_id, attempt_no=attempt_no,
        ), reason)
        await emit(run_id, event, node["id"], {
            "round": result.get("round"), "targets": result.get("targets") or [],
            "summary": str(result.get("summary") or "")[:500], "escalated": True,
        })
        await emit(run_id, "gate_requested", node["id"], {
            **gate, "reason": reason, "escalation": True,
        })

    async def _handle_role_rework(self, run_id: str, node: dict, attempt_id: int,
                                  attempt_no: int, result: dict) -> None:
        """角色判定 block/rework：按任务定位节点，重置目标与下游，判据节点轮次 +1。"""
        from app.engine.roles import support as role_support

        config = dict(node.get("config") or {})
        round_no = int(config.get("round") or 1)
        max_rounds = _round_ceiling(int(config.get("max_rounds") or 2))
        summary = str(result.get("summary") or "角色判定未通过")
        blocking = int(result.get("blocking") or 0)
        message = f"{summary}（{blocking} 个阻塞项）" if blocking else summary
        targets = [str(uid) for uid in (result.get("targets") or [])]

        _, nodes = self._load(run_id)
        target_keys = self._nodes_for_targets(run_id, targets, nodes)
        target_keys = [key for key in target_keys if key != node["node_key"]]

        if not target_keys:
            # 没有可定位的目标就不许"全量重跑"糊过去：那是掩盖定位失败。
            reason = f"{summary}（未给出可定位的返工目标，需人工指定）"
            await self._escalate_role(run_id, node, attempt_id, attempt_no, reason, result,
                                      "role_blocked")
            return

        if round_no >= max_rounds:
            reason = f"返工 {round_no} 轮仍未通过，轮次已用尽：{summary}"
            result = {**result, "round": round_no}
            await self._escalate_role(run_id, node, attempt_id, attempt_no, reason, result,
                                      "role_blocked")
            return

        for key in target_keys:
            role_support.invalidate_downstream(run_id, key, include_self=True)
            target = next((n for n in nodes if n["node_key"] == key), None)
            if target is not None:
                self._update_node(target["id"], status="pending", feedback=message,
                                  drop=["retry_at", "retry_count"])
        self._update_node(node["id"], status="pending", feedback=message,
                          extra={"round": round_no + 1}, drop=["retry_at"])
        await emit(run_id, "role_blocked", node["id"], {
            "role": str(result.get("role") or ""),
            "round": round_no, "max_rounds": max_rounds,
            "targets": target_keys, "blocking": blocking,
            "summary": summary[:500], "escalated": False,
        })
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": (
                f"第 {round_no}/{max_rounds} 轮未通过，已回退 "
                f"{', '.join(target_keys)} 并重跑下游"
            ),
        })

    async def _handle_restore_result(self, run_id: str, node: dict,
                                     attempt_no: int, result: dict) -> None:
        """回滚节点返回 restore_to：把目标及其下游作废回 pending，回滚节点自身不再重跑。

        三种出口，节点状态由这里自己负责（调用方不再补 done）：
        - 目标不存在：只告警，节点算完成（回滚请求无效不该让整条图反复重跑）；
        - 超过 max_restores：升级人工，节点 waiting_human；
        - 正常：作废目标与下游，节点 done 并记 restore_count。
        """
        from app.engine.roles import support as role_support

        config = dict(node.get("config") or {})
        used = int(config.get("restore_count") or 0) + 1
        max_restores = max(1, int(config.get("max_restores") or 2))
        key = str(result.get("restore_to") or "").strip()
        _, nodes = self._load(run_id)
        by_key = {n["node_key"]: n for n in nodes}
        if key not in by_key:
            await emit(run_id, "node_log", node["id"], {
                "level": "warn",
                "message": f"回滚目标 {key or '（未指定）'} 不在本次运行里，未作废任何节点",
            })
            self._update_node(node["id"], status="done", clear_feedback=True,
                              drop=["retry_at", "retry_count"])
            return
        if used > max_restores:
            reason = f"回滚次数已达上限 {max_restores} 次，需人工判断是否放弃或改建计划"
            await self._escalate_role(run_id, node, 0, attempt_no, reason,
                                      {**result, "round": used}, "nodes_restored")
            return

        victims = role_support.invalidate_downstream(run_id, key, include_self=True)
        # 回滚节点自身会被一起作废（按 order_index），随后立刻改回 done；
        # 对外只报真正的"被作废对象"，否则界面上会看到回滚节点自己回滚自己。
        reported = [v for v in victims if v != node["node_key"]]
        await emit(run_id, "nodes_restored", node["id"], {
            "restore_to": key, "attempt": attempt_no, "restore_count": used,
            "invalidated": reported,
            "targets": list(result.get("targets") or []),
            "summary": str(result.get("summary") or "")[:500],
        })
        # 回滚节点自身保持完成：否则它会把自己刚作废的下游再回滚一遍。
        self._update_node(node["id"], status="done", clear_feedback=True,
                          extra={"restore_count": used}, drop=["retry_at", "retry_count"])
        await emit(run_id, "node_log", node["id"], {
            "level": "warn",
            "message": f"第 {used}/{max_restores} 次回滚：{key} 及其下游已重置（{len(reported)} 个节点）",
        })

    async def rework_review(self, run_id: str, task_uids: list[str],
                            feedback: str | None = None) -> dict:
        """人工从评审报告回退指定任务（评审面板的「回退选中任务」）。"""
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise GateError("运行不存在")
            if run.status not in ("waiting_human", "failed"):
                raise GateError("只有等待人工处理或失败的运行才能回退任务")
        _, nodes = self._load(run_id)
        dev_nodes = {
            n["node_key"][4:]: n for n in nodes if n["node_key"].startswith("dev_")
        }
        wanted = [str(uid).strip().upper() for uid in task_uids if str(uid).strip().upper() in dev_nodes]
        if not wanted:
            raise GateError("没有可回退的任务")
        review = next((n for n in nodes if n["type"] == "REVIEW"), None)
        verify = next((n for n in nodes if n["node_key"] == "verify"), None)
        message = (feedback or "").strip() or "人工依据评审意见回退，请修复后重新提交验证。"
        for uid in wanted:
            self._update_node(dev_nodes[uid]["id"], status="pending",
                              feedback=message, drop=["retry_at", "retry_count"])
        if verify is not None:
            self._update_node(verify["id"], status="pending", drop=["retry_at", "retry_count"])
        if review is not None:
            config = dict(review.get("config") or {})
            round_no = int(config.get("round") or 1)
            self._update_node(review["id"], status="pending", feedback=message,
                              extra={"round": round_no + 1}, drop=["retry_at"])
        _revert_tasks(run_id, wanted)
        self._set_run(run_id, status="running")
        await emit(run_id, "review_rework", review["id"] if review else None, {
            "targets": wanted, "feedback": message[:500],
        })
        self.kick(run_id)
        return {"run_id": run_id, "targets": wanted, "feedback": message}

