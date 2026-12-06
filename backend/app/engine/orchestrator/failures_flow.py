"""失败处理底座：重试预算、行为诊断、恢复环熔断与失败后分流。

从 `failures.py` 拆出（行为零变化）：这里只有"失败本身"的判定与取证（尝试次数、
上次行为直方图、现场冻结、升级计数、升级门载荷），以及 ``_handle_failure`` 这条主分流。
轮次与回流（reroute / review / role rework）留在 `failures.py`，按包入口仍可访问。
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import timedelta
from pathlib import Path

from app.artifacts import writer
from app.db.base import session_scope
from app.db.models import Message, Node, NodeAttempt
from app.engine import changelog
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


def _freeze_workspace(source: Path, target: Path, *, run_id: str = "") -> dict:
    """把失败现场的工作区抄一份到 ``target``：清单全抄，正文有上限。

    口径（体积大时只复制清单 + 关键文件）：
    - 跳过 ``.git`` / ``node_modules`` / ``__pycache__`` / 虚拟环境 / 测试临时目录；
    - 单文件 ≤ ``_FREEZE_FILE_LIMIT`` 才抄正文，超了只在清单里记大小；
    - 累计正文 ≤ ``_FREEZE_TOTAL``，到顶后只记清单（``MANIFEST.jsonl`` 里标 ``copied:false``）。
    清单落在 ``target/MANIFEST.jsonl``（每行一个文件），缺什么一眼能看出来。
    """
    manifest = target / "MANIFEST.jsonl"
    copied = 0
    total = 0
    files = 0
    rows: list[str] = []
    if not source.exists():
        writer.put_text(manifest, "", run_id=run_id, kind="freeze", writer="freeze")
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
            try:
                writer.put_bytes(dest, path.read_bytes(), kind="freeze", writer="freeze")
                copied += 1
                total += size
            except (OSError, writer.WriteError):
                keep = False
        rows.append(json.dumps({"path": str(rel).replace("\\", "/"), "bytes": size,
                                "copied": keep}, ensure_ascii=False))
    writer.put_text(manifest, "\n".join(rows) + ("\n" if rows else ""), run_id=run_id, kind="freeze", writer="freeze")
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
    info = _freeze_workspace(Path(workspace_dir(run_id)), target, run_id=run_id)
    errors: list[str] = []
    output_file = frozen_dir / f"{_freeze_stem(node_key)}-last-output.txt"
    try:
        writer.put_text(output_file, message or "", run_id=run_id, kind="freeze_output", writer="failures_flow")
    except (OSError, writer.WriteError) as exc:
        errors.append(f"last-output: {exc}")
    try:
        writer.put_json(target / "FREEZE.json", {
            "node_key": node_key, "attempt": int(attempt_no), "error_code": code,
            "streak": int(count), "frozen_at": _now().isoformat(), "message": message,
        }, run_id=run_id, kind="freeze_manifest", writer="failures_flow")
    except (OSError, writer.WriteError) as exc:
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


class FailureFlowMixin:
    """失败主分流：熔断判定与"重试还是转人工"。"""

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
