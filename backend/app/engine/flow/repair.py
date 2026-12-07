"""返工语义（P2-3）：verify 失败后为受影响任务开 ``fix_<task_uid>`` 节点，证据进提示词。

三条硬约束决定了这里的形状：

1. **依赖方向是「verify 依赖 fix」，不是「fix 依赖 verify」。** 调度的 ``_deps_done``
   只认 ``done`` / ``skipped``：verify 失败后只能停在 ``pending``（等返工）或 ``failed``，
   这两种状态都让挂在 verify 下面的 fix 永远不 ready，于是这一轮会落到
   ``_fail("调度死锁")``。反过来把 fix 节点挂进 verify 的 ``deps_json``，语义正好：
   verify 没跑完就还是 ``pending``，``_loop`` 不会 ``_finish``（"verify 失败后不许把 run
   标 finished"这条红线由依赖图天然守住，不需要新状态机）。
2. **回流只用既有调度语义。** fix 跑完 → ``done`` → verify 的依赖重新满足 → verify 被
   ``_loop`` 拉起来复跑，这就是「回流」。没有第二条回边实现，也没有额外的状态字段需要维护。
3. **同一 verify 节点连续 2 次失败就升级。** 第 1 次开 fix；第 2 次不再造第二个 fix，
   交给 ``failures._handle_failure`` 的升级门（``kind="escalation"``），payload 里带
   ``fix_history`` 与证据摘要（见 :func:`repair_extra`）。
"""
from __future__ import annotations

import re
from typing import Any, Protocol

from app.db.base import session_scope
from app.db.models import Node, Task
from app.engine.node_types import kinds

from .runtime import emit

#: 失败证据的固定前缀：前端与测试都按它认「这条提示是返工提示」。
EVIDENCE_HEAD = "【失败证据】"
#: 输出截断长度（字符）：证据进提示词要截断，否则一次超长日志就把上下文顶满。
OUTPUT_LIMIT = 4000
#: 固定结尾：修复范围 + 复跑义务，缺了这条 fix 节点会顺手改无关代码。
REQUIREMENT_TAIL = (
    "【要求】只修复下列失败，不要改动与失败无关的代码；修好后必须复跑同一命令并把结果贴回。"
)
#: fix 节点 key 前缀：``fix_<task_uid>``。
FIX_PREFIX = "fix_"
#: 同一 verify 节点累计失败到第几次就不再开 fix、转为升级门。
REPAIR_ESCALATE_AFTER = 2
#: 证据字段缺失时的占位文案（缺字段不崩，写占位）。
MISSING = "未提供"

_EXIT_CODE_RE = re.compile(r"退出码[：:]\s*(-?\d+)")
_DIGITS_RE = re.compile(r"\d+")


class RepairHost(Protocol):
    """``open_repair`` 需要的编排器能力：只依赖这三个方法，避免和 mixin 互相 import。"""

    def _load(self, run_id: str) -> tuple[dict | None, list[dict]]: ...

    def _update_node(self, node_id: int, *, status: str, feedback: str | None = ...,
                     clear_feedback: bool = ..., extra: dict | None = ...,
                     drop: list[str] | None = ...) -> None: ...

    def _set_run(self, run_id: str, *, status: str, error: str | None = ...) -> None: ...


def _render(value: Any, *, default: str = MISSING) -> str:
    """证据字段渲染：``None`` / 空串 / 空列表一律回落占位，不做隐式默认值。"""
    if value is None:
        return default
    if isinstance(value, (list, tuple, set)):
        items = [str(item).strip() for item in value if str(item).strip()]
        return "、".join(items) if items else default
    text = str(value).strip()
    return text or default


def error_code(message: str) -> str:
    """失败原因的稳定指纹：取首行、数字归一成 ``#``，供升级计数与门载荷共用。

    同一类失败（``Agent 在第 12 步以 max_steps 结束…`` 与 ``…第 19 步…``）必须落到同一个
    指纹上，否则「同一错误码连续升级」永远数不到 3。
    """
    first = (message or "").strip().splitlines()
    head = first[0] if first else ""
    normalized = _DIGITS_RE.sub("#", _DIGITS_RE.sub("#", head))
    code = re.sub(r"\s+", " ", normalized).strip().lower()
    return code[:80] or "unknown"


def fix_prompt(evidence: dict) -> str:
    """把失败证据拼成 fix 节点的提示词（固定骨架，缺字段写「未提供」而不是崩）。

    骨架顺序是契约：前缀 → 失败命令 → 退出码 / 影响任务 → ``输出（截断 4000 字）：`` +
    截断后的输出 → 固定结尾要求。测试按这四段断言，改动前先想清楚谁会读它。
    """
    command = _render(evidence.get("command"))
    exit_code = _render(evidence.get("exit_code"))
    tasks = _render(evidence.get("tasks"))
    output = _render(evidence.get("output"), default="（没有输出）")[:OUTPUT_LIMIT]
    return (
        f"{EVIDENCE_HEAD}命令：{command}\n"
        f"退出码：{exit_code}\n"
        f"影响任务：{tasks}\n"
        f"输出（截断 {OUTPUT_LIMIT} 字）：\n{output}\n"
        f"{REQUIREMENT_TAIL}"
    )


def is_verify_node(node: dict) -> bool:
    """是不是校验节点：类型、key 与 type_key 三条路都认（模板与自定义类型都在用）。"""
    if str(node.get("type") or "") == "VERIFY":
        return True
    if str(node.get("node_key") or "") == "verify":
        return True
    type_key = str((node.get("config") or {}).get("type_key") or "")
    return type_key.startswith("verify.")


def collect_evidence(node: dict, message: str, task_uids: list[str], *,
                     attempt_no: int) -> dict:
    """从失败现场收集证据：命令来自节点配置，退出码/输出尾巴从错误文案里取。

    verify 运行器把「验证命令失败：<命令>」放在首行、把输出尾巴放在其后，所以命令优先取
    ``config.command``（权威），输出取首行之后的正文。
    """
    config = dict(node.get("config") or {})
    text = message or ""
    match = _EXIT_CODE_RE.search(text)
    lines = text.splitlines()
    body = "\n".join(lines[1:]).strip() if len(lines) > 1 else ""
    return {
        "command": config.get("command"),
        "exit_code": match.group(1) if match else None,
        "output": body or text,
        "tasks": list(task_uids),
        "node_key": str(node.get("node_key") or ""),
        "attempt": int(attempt_no),
        "error_code": error_code(text),
    }


def affected_task_uids(run_id: str) -> list[str]:
    """受影响任务：优先「已判失败」的，其次「还没完成」的，最后才是全部。

    只读 Task 表：任务 uid 是 fix 节点 key 的唯一来源（``fix_<task_uid>``）。
    """
    with session_scope() as s:
        rows = (
            s.query(Task)
            .filter(Task.run_id == run_id)
            .order_by(Task.wave.asc(), Task.id.asc())
            .all()
        )
        pairs = [(str(row.task_uid), str(row.status or "")) for row in rows]
    failed = [uid for uid, status in pairs if status == "failed"]
    if failed:
        return failed
    unfinished = [uid for uid, status in pairs if status not in ("done", "skipped")]
    if unfinished:
        return unfinished
    return [uid for uid, _status in pairs]


async def open_repair(host: RepairHost, run_id: str, node: dict, *, attempt_id: int,
                      attempt_no: int, message: str, used_attempts: int) -> dict | None:
    """verify 失败后的返工入口：开 fix 节点、写证据，并把 verify 挂回调度。

    返回 ``None`` 表示「这一轮不该由返工接管」：要么已经是连续第 2 次失败（交给升级门），
    要么这条 run 里根本没有可定位的任务（没有 ``task_uid`` 就没有 ``fix_<task_uid>``）。
    此时调用方继续走原来的重试 / 升级路径，语义不变。

    一个事务内完成：建/刷新 fix 节点、把 fix 节点挂进 verify 的 deps、把 verify 置回
    ``pending``、写入 ``repair_history``。进程在事务外中断时不会留下「fix 已建、verify 没挂」
    的半截图。
    """
    if used_attempts >= REPAIR_ESCALATE_AFTER:
        return None
    task_uids = affected_task_uids(run_id)
    if not task_uids:
        return None

    evidence = collect_evidence(node, message, task_uids, attempt_no=attempt_no)
    prompt = fix_prompt(evidence)
    verify_key = str(node.get("node_key") or "")

    with session_scope() as s:
        verify = s.get(Node, node["id"])
        if verify is None:
            return None
        config = dict(verify.config_json or {})
        history = list(config.get("repair_history") or [])
        round_no = len(history) + 1
        base_deps = [str(key) for key in (verify.deps_json or []) if str(key) != verify_key]
        fix_keys: list[str] = []
        for uid in task_uids:
            key = f"{FIX_PREFIX}{uid}"
            fix_type = "agent.task"
            fix_config = kinds.with_key({
                "task_uid": uid,
                "description": prompt,
                "prompt": prompt,
                "repair_of": verify_key,
                "repair_round": round_no,
                "evidence": evidence,
                "feedback_kind": "repair",
            }, fix_type)
            fix = (
                s.query(Node)
                .filter(Node.run_id == run_id, Node.node_key == key)
                .one_or_none()
            )
            if fix is None:
                fix = Node(
                    run_id=run_id, node_key=key, type=kinds.kind_for(fix_type),
                    name=f"返工 {uid}（{node.get('name') or verify_key}）",
                    phase=str(verify.phase or "execution"), status="pending",
                    assignee_json={"role": "dev"}, deps_json=list(base_deps),
                    config_json=fix_config, max_attempts=2,
                    order_index=int(verify.order_index or 0), wave=verify.wave,
                )
                s.add(fix)
            else:
                fix.config_json = {**dict(fix.config_json or {}), **fix_config}
                fix.deps_json = list(base_deps)
                fix.status = "pending"
            fix_keys.append(key)
        entry = {
            "round": round_no,
            "attempt": int(attempt_no),
            "attempt_id": int(attempt_id),
            "fix_nodes": list(fix_keys),
            "error_code": str(evidence.get("error_code") or ""),
            "command": evidence.get("command"),
            "tasks": list(task_uids),
            "message": (message or "")[:300],
        }
        verify.deps_json = list(dict.fromkeys(base_deps + fix_keys))
        verify.status = "pending"
        verify.config_json = {
            **config,
            "repair_round": round_no,
            "repair_pending": True,
            "repair_prompt": prompt,
            "repair_history": [*history, entry][-10:],
        }
        s.flush()

    await emit(run_id, "repair_requested", node["id"], {
        "verify": verify_key,
        "round": round_no,
        "fix_nodes": fix_keys,
        "tasks": task_uids,
        "error_code": str(evidence.get("error_code") or ""),
        "attempt": int(attempt_no),
        "prompt_chars": len(prompt),
    })
    await emit(run_id, "node_log", node["id"], {
        "level": "warn",
        "message": (
            f"第 {attempt_no} 次验证失败：已开 {', '.join(fix_keys)} 返工，"
            f"修好后回流复跑（第 {round_no} 轮）"
        ),
    })
    return {"round": round_no, "fix_nodes": fix_keys, "prompt": prompt}


def repair_extra(node: dict) -> dict:
    """升级门的附加材料：fix 历史 + 最近一次证据摘要。

    第二次验证失败走升级门时，人要看到的不只是「又失败了」，而是「上一轮 fix 让你修的是
    哪条命令、哪几个任务」。没有返工历史时返回空 dict，调用方原样合进 payload 即可。
    """
    config = dict(node.get("config") or {})
    history = list(config.get("repair_history") or [])
    if not history:
        return {}
    latest = dict(history[-1])
    return {
        "repair_round": int(config.get("repair_round") or len(history)),
        "fix_history": history[-5:],
        "evidence": {
            "command": latest.get("command") or MISSING,
            "error_code": latest.get("error_code") or error_code(str(latest.get("message") or "")),
            "tasks": latest.get("tasks") or [],
            "output": str(latest.get("message") or "")[:500],
        },
    }
