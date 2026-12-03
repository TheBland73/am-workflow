"""任务图人工维护 API（设计规格 §5.5、§5.6）。

W4 第 4 步：三个直写端点改走 ``task.md`` 的 op（``AddTask`` / ``AddDep`` /
``RemoveDep`` / ``RenameTask`` / ``SetAcceptance`` / ``SetStatus`` / ``DeleteTask``），
``Task`` 表不再是第二套写者。写序是**先文档、后库**：

1. 先 ``read_task_doc`` 拿 ``content_hash``——它是唯一能察觉「别人刚改过文档」的信号；
   反过来先写库，这个信号就丢了，两边谁覆盖谁全靠运气。
2. ``FileDocStore.patch`` 成功后才动 ``Task`` 表；库写失败（含依赖图校验）就把 ops 的
   逆操作打回去（``DocPatchResult.inverses``），不会留下「文档多一行、库里没有」的半成品。
3. 乐观锁冲突重读一次、用新快照重建 ops（行号可能已经被别人改掉，复用旧 index 会写错行），
   第二次仍冲突回 409——不覆盖别人的改动。

文档装不下的列不静默丢：``wave`` 给文档填 0（``task_rows`` 约定 0 为「文档没说」，
读侧回落库），其余列只写库，并通过响应头 ``X-Doc-Ops-Skipped``、事件的 ``doc_skipped``
与一条 warning 说清楚。三个端点的返回体键集合一个字都没改。
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Response

from app.api.schemas import TaskIn, TaskPatch
from app.db.base import session_scope
from app.db.models import Run, Task
from app.engine.doc_lines import DocPatchError
from app.engine.doc_read import TaskDocSnapshot, read_task_doc, task_rows
from app.engine.doc_store import (
    AddDep,
    AddTask,
    DeleteTask,
    DocOp,
    RemoveDep,
    RenameTask,
    SetAcceptance,
    SetStatus,
)
from app.engine.doc_store_file import DocConflictError, DocPatchResult, DocStoreError, FileDocStore
from app.engine.events import emit
from app.engine.graph import GraphError, compute_waves
from app.engine.orchestrator import orchestrator

router = APIRouter(tags=["tasks"])
doc_logger = logging.getLogger("am-workflow.docstore")

#: 这次没能进文档的字段（逗号分隔）；空则不设这个响应头。
_DOC_OPS_NOTE_HEADER = "X-Doc-Ops-Skipped"


def _task_dict(t: Task) -> dict:
    return {
        "task_uid": t.task_uid, "title": t.title, "deps": list(t.deps_json or []),
        "design_section": t.design_section, "test_cases": list(t.test_cases_json or []),
        "assignee": t.assignee_json or {}, "wave": t.wave, "status": t.status,
    }


def _rewave(s, run_id: str) -> None:
    """重算波次：**依赖按文档优先的视图算**，``wave`` 列仍然只写库（文档装不下它）。

    写序是「先文档、后库」：文档刚改了依赖、库行还是旧值的那一瞬间，按库算波次会把
    并行排成串行（或反过来），而读侧随后看到的是文档的依赖图。
    """
    rows = s.query(Task).filter(Task.run_id == run_id).all()
    if not rows:
        return
    deps_map = {str(row["task_uid"]): list(row["deps"]) for row in task_rows(run_id, rows)}
    waves = compute_waves(deps_map)
    for row in rows:
        row.wave = waves.get(row.task_uid, row.wave)


def _doc_index(snapshot: TaskDocSnapshot, task_uid: str) -> int | None:
    """任务在文档里的行号；``None`` = 文档里没有这一行（legacy 行或部分文档）。"""
    for index, task in enumerate(snapshot.tasks):
        if str(task.get("task_uid") or "") == task_uid:
            return index
    return None


def _doc_positions(snapshot: TaskDocSnapshot) -> dict[str, int]:
    return {str(task.get("task_uid") or ""): index for index, task in enumerate(snapshot.tasks)}


def _patch_doc(run_id: str, build: Callable[[TaskDocSnapshot], list[DocOp]]) -> DocPatchResult | None:
    """读 hash → 建 ops → patch；冲突重读重试一次，第二次冲突回 409。

    ``build`` 每次都拿刚读到的那份快照重建 ops：重试时别人可能已经插删过行，复用上一轮的
    ``index`` 会写到错行上。返回 ``None`` 表示这次没有要进文档的东西（legacy run 没有
    ``task.md``，或这一改动文档装不下，只写了库）。
    """
    store = FileDocStore()
    for attempt in (0, 1):
        snapshot = read_task_doc(run_id)
        if not snapshot.exists:
            return None
        ops = build(snapshot)
        if not ops:
            return None
        try:
            return store.patch(run_id, ops, expected_hash=snapshot.content_hash)
        except DocConflictError:
            if attempt == 0:
                doc_logger.warning("task.md 乐观锁冲突，重读后重试一次：run_id=%s", run_id)
                continue
            raise HTTPException(409, "task.md 刚被别的写者改过，请刷新后重试") from None
        except DocPatchError as exc:
            raise HTTPException(400, f"文档拒绝了这次改动：{exc}") from exc
        except DocStoreError as exc:
            raise HTTPException(500, f"task.md 写入失败：{exc}") from exc
    return None  # pragma: no cover - 循环里必然 return 或 raise


def _revert_doc(run_id: str, result: DocPatchResult | None) -> None:
    """库写失败时把文档退回原样：op 自带逆操作，逆序打回去即可。"""
    if result is None:
        return
    ops = [op for op in reversed(result.inverses) if op is not None]
    if not ops:
        return
    try:
        FileDocStore().patch(run_id, ops, expected_hash=result.content_hash)
    except (DocPatchError, DocStoreError) as exc:  # DocConflictError 是 DocStoreError 的子类
        doc_logger.warning("task.md 回滚失败，文档可能与库不一致：run_id=%s（%s）", run_id, exc)


def _event(action: str, body: dict, skipped: list[str]) -> dict:
    """端点事件载荷；有字段没进文档时额外带一个 ``doc_skipped``。"""
    payload = {"action": action, **body}
    names = list(dict.fromkeys(skipped))
    if names:
        payload["doc_skipped"] = names
    return payload


def _note_skipped(response: Response | None, skipped: list[str]) -> None:
    """把「只写了库」的字段亮出来：响应头 + warning，绝不静默。"""
    names = list(dict.fromkeys(skipped))
    if not names:
        return
    if response is not None:
        response.headers[_DOC_OPS_NOTE_HEADER] = ",".join(names)
    doc_logger.warning("这些字段没有对应 op，只写了库：%s", ",".join(names))


def _create_ops(snapshot: TaskDocSnapshot, payload: TaskIn, skipped: list[str]) -> list[DocOp]:
    """一次创建翻成 ``AddTask`` + 逐条 ``AddDep``。

    两种情况下整条都不写文档——写进去只会让文档说错话，宁可留在库行里等漂移报告：
    ``assignee`` 不是 ``dev``（``AddTask`` 硬编码 dev），依赖里有 uid 在文档中不存在
    （``AddDep`` 按行号指，指不到就会渲染出一份「没有依赖」的假行）。
    """
    if _doc_index(snapshot, payload.task_uid) is not None:
        raise HTTPException(400, "任务 id 已存在")
    deps = [str(uid) for uid in (payload.deps or [])]
    positions = _doc_positions(snapshot)
    missing = [uid for uid in deps if uid not in positions]
    role = str(payload.assignee or "dev")
    if missing:
        skipped.append("deps")
    if role != "dev":
        skipped.append("assignee")
    if missing or role != "dev":
        doc_logger.warning(
            "这次创建只写库（缺依赖行号或缺 assignee op）：run_id=%s, task=%s", snapshot.run_id, payload.task_uid,
        )
        return []
    index = len(snapshot.tasks)
    ops: list[DocOp] = [
        AddTask(index, payload.title, payload.design_section or "", list(payload.test_cases or []), 0, "pending", ""),
    ]
    ops.extend(AddDep(index, positions[uid]) for uid in deps)
    return ops


def _dep_ops(snapshot: TaskDocSnapshot, index: int, wanted: list[str], skipped: list[str]) -> list[DocOp]:
    """依赖用 ``RemoveDep`` / ``AddDep`` 按行号增删，只动真正变了的那几条。"""
    positions = _doc_positions(snapshot)
    missing = [uid for uid in wanted if uid not in positions]
    if missing:
        skipped.append("deps")
        doc_logger.warning(
            "依赖里有 uid 不在 task.md，依赖只写库：run_id=%s（%s）", snapshot.run_id, ",".join(missing),
        )
        return []
    current = [str(uid) for uid in (snapshot.tasks[index].get("deps") or [])]
    ops: list[DocOp] = [RemoveDep(index, positions[uid]) for uid in current if uid not in wanted]
    ops.extend(AddDep(index, positions[uid]) for uid in wanted if uid not in current)
    return ops


def _update_ops(snapshot: TaskDocSnapshot, task_uid: str, data: dict, skipped: list[str]) -> list[DocOp]:
    """一次 PATCH 拆成 ``RenameTask`` / ``SetAcceptance`` / ``SetStatus`` 与依赖增删。"""
    index = _doc_index(snapshot, task_uid)
    if index is None:
        if data:
            skipped.append("all")
        doc_logger.warning("task.md 里找不到任务 %s，这次只写库：run_id=%s", task_uid, snapshot.run_id)
        return []
    ops: list[DocOp] = []
    if data.get("title") is not None:
        ops.append(RenameTask(index, str(data["title"])))
    if data.get("test_cases") is not None:
        ops.append(SetAcceptance(index, [str(item) for item in data["test_cases"]]))
    if data.get("status") is not None:
        ops.append(SetStatus(index, str(data["status"])))
    if data.get("deps") is not None:
        ops.extend(_dep_ops(snapshot, index, [str(uid) for uid in data["deps"]], skipped))
    for name in ("assignee", "design_section", "wave"):
        if data.get(name) is not None:
            skipped.append(name)
    return ops


def _delete_ops(snapshot: TaskDocSnapshot, task_uid: str) -> list[DocOp]:
    """删除翻成 ``DeleteTask``；文档里没有这一行就没什么可写。"""
    index = _doc_index(snapshot, task_uid)
    return [] if index is None else [DeleteTask(index)]


def _row_dict(row: dict) -> dict:
    """把 `doc_read.task_rows` 拍平的行还原成端点返回体（键集合与 `_task_dict` 一致）。"""
    return {
        "task_uid": row.get("task_uid", ""), "title": row.get("title", ""),
        "deps": list(row.get("deps") or []), "design_section": row.get("design_section"),
        "test_cases": list(row.get("test_cases") or []),
        "assignee": row.get("assignee") or {}, "wave": row.get("wave", 0),
        "status": row.get("status", ""),
    }


@router.get("/runs/{run_id}/tasks")
def list_tasks(run_id: str) -> dict:
    # 读侧文档优先：文档有的行整行信文档，文档缺失（legacy run）或某行没有时回落库行。
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).order_by(Task.wave, Task.id).all()
        merged = task_rows(run_id, rows)
    return {"items": [_row_dict(row) for row in merged]}


@router.post("/runs/{run_id}/tasks", status_code=201)
async def create_task(run_id: str, payload: TaskIn, response: Response) -> dict:
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "run 不存在")
        if s.query(Task).filter(Task.run_id == run_id, Task.task_uid == payload.task_uid).first():
            raise HTTPException(400, "任务 id 已存在")
    skipped: list[str] = []
    patched = _patch_doc(run_id, lambda snap: _create_ops(snap, payload, skipped))
    try:
        with session_scope() as s:
            row = Task(
                run_id=run_id, task_uid=payload.task_uid, title=payload.title,
                deps_json=list(payload.deps or []), design_section=payload.design_section,
                test_cases_json=list(payload.test_cases or []),
                assignee_json={"role_key": payload.assignee or "dev"},
                wave=payload.wave or 0, status="pending",
            )
            s.add(row)
            try:
                s.flush()
                _rewave(s, run_id)
            except GraphError as exc:
                raise HTTPException(400, f"依赖非法：{exc}") from exc
            s.flush()
            result = _task_dict(row)
    except Exception:
        _revert_doc(run_id, patched)
        raise
    _note_skipped(response, skipped)
    await emit(run_id, "task_updated", None, _event("created", result, skipped))
    return result


@router.patch("/runs/{run_id}/tasks/{task_uid}")
async def update_task(run_id: str, task_uid: str, payload: TaskPatch, response: Response) -> dict:
    with session_scope() as s:
        if s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first() is None:
            raise HTTPException(404, "任务不存在")
    data = payload.model_dump(exclude_unset=True)
    skipped: list[str] = []
    patched = _patch_doc(run_id, lambda snap: _update_ops(snap, task_uid, data, skipped))
    try:
        with session_scope() as s:
            row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first()
            if row is None:
                raise HTTPException(404, "任务不存在")
            changes = dict(data)
            if "deps" in changes and changes["deps"] is not None:
                row.deps_json = list(changes.pop("deps"))
            if "test_cases" in changes and changes["test_cases"] is not None:
                row.test_cases_json = list(changes.pop("test_cases"))
            if "assignee" in changes and changes["assignee"] is not None:
                row.assignee_json = {"role_key": changes.pop("assignee")}
            for key, value in changes.items():
                if value is not None:
                    setattr(row, key, value)
            try:
                _rewave(s, run_id)
            except GraphError as exc:
                raise HTTPException(400, f"依赖非法：{exc}") from exc
            s.flush()
            result = _task_dict(row)
    except Exception:
        _revert_doc(run_id, patched)
        raise
    _note_skipped(response, skipped)
    await emit(run_id, "task_updated", None, _event("updated", result, skipped))
    return result


@router.delete("/runs/{run_id}/tasks/{task_uid}")
async def delete_task(run_id: str, task_uid: str) -> dict:
    with session_scope() as s:
        row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first()
        if row is None:
            raise HTTPException(404, "任务不存在")
        dependents = [
            t.task_uid for t in s.query(Task).filter(Task.run_id == run_id).all()
            if task_uid in (t.deps_json or [])
        ]
        if dependents:
            raise HTTPException(400, f"任务被依赖，不能删除：{', '.join(dependents)}")
    patched = _patch_doc(run_id, lambda snap: _delete_ops(snap, task_uid))
    try:
        with session_scope() as s:
            row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == task_uid).first()
            if row is not None:
                s.delete(row)
    except Exception:
        _revert_doc(run_id, patched)
        raise
    await emit(run_id, "task_updated", None, {"action": "deleted", "task_uid": task_uid})
    orchestrator.kick(run_id)
    return {"task_uid": task_uid, "deleted": True}
