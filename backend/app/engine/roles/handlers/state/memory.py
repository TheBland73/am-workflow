"""记忆落库。"""

from __future__ import annotations

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_failures import (
    _as_list,
    _dedupe,
    _fail,
    _notice,
)


async def memory_write_handler(rc: RoleContext) -> RoleResult:
    """把本次 run 可复用的经验落成长期记忆（证据文件即记忆载体）。

    只写"事实与判据"，不写过程叙事；同一节点重复进入时若经验没变，
    覆盖写同一份文件即可（内容相同，等价于幂等）。
    """
    lessons = _as_list(rc.cfg("lessons"))
    source = "config" if lessons else ""
    if not lessons:
        collected: list[str] = []
        feedback = str(rc.feedback or "").strip()
        if feedback:
            collected.append(f"上一轮反馈：{feedback[:200]}")
        run = support.run_row(rc.run_id) or {}
        run_error = str(run.get("error") or "").strip()
        if run_error:
            collected.append(f"run 级错误：{run_error[:200]}")
        for node in support.node_rows(rc.run_id):
            if str(node.get("status")) != "failed":
                continue
            collected.append(
                f"节点 {node.get('node_key')}（{node.get('name')}）执行失败，"
                "下次运行前需确认输入完整与验证命令可用"
            )
        lessons = _dedupe([item.strip() for item in collected if item.strip()])
        source = "feedback+failed_nodes" if lessons else ""

    lessons = _dedupe([str(item).strip() for item in lessons if str(item).strip()])
    if not lessons:
        return _fail("没有可写入的经验", details={"source": source or "empty"})

    scope = str(rc.cfg("scope", "run"))
    tags = _as_list(rc.cfg("tags"))
    payload = {
        "lessons": lessons,
        "scope": scope,
        "tags": tags,
        "run_id": rc.run_id,
        "node_key": rc.node_key,
        "attempt": rc.attempt_no,
        "source": source or "config",
        "created_at": support.now_iso(),
    }
    memory_name = f"memory-{rc.node_key}"
    previous = support.load_evidence(rc.run_id, memory_name)
    reused = bool(previous) and list(previous.get("lessons") or []) == lessons
    try:
        memory_id = support.save_evidence(rc.run_id, memory_name, payload)
    except Exception as exc:
        return _fail(f"记忆写入失败：{exc}", details={"memory_name": memory_name})

    evidences = {
        "memory_id": memory_id,
        "lesson_count": len(lessons),
        "tags": tags,
        "scope": scope,
        "lessons": lessons,
        "reused": reused,
    }
    metrics = {"lesson_count": len(lessons)}
    details = {"source": source, "memory_name": memory_name, "reused": reused}
    await _notice(rc, "info", f"写入 {len(lessons)} 条经验（scope={scope}）",
                  memory_id=memory_id)
    return RoleResult(
        verdict="pass",
        summary=f"已写入 {len(lessons)} 条经验到 {memory_id}",
        evidences=evidences, metrics=metrics, details=details,
    )
