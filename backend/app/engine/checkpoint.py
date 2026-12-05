"""节点检查点：把「工作区在节点前后是否变了」记到 attempt 上，重启后据此决定是否复用。

一次 checkpoint 落在 ``node_attempts.checkpoint_json``（老库由 ``db/base.py`` 的
``_ensure_columns()`` 补列，补列前的行是 NULL，读取处一律兜底成空 dict）：

- ``begin(ctx)``：节点开始前记 ``workspace_digest`` / ``attempt_no`` / ``node_key``；
- ``finish(ctx)``：节点结束后补 ``end_digest`` 与 ``changed``；
- ``can_reuse(ctx)``：重启后当前工作区摘要 == 最近一次成功 attempt 的摘要，且节点确实
  成功过 → 直接复用，不重跑。

摘要口径：复用比对**结束摘要**（``end_digest``），缺失时回落到开始摘要。成功 attempt
结束时工作区停在「那次成功之后」的样子，重启后工作区没再动过就应当命中；如果拿开始
摘要比，凡是真的写过文件的节点（end ≠ begin）都永远无法命中，复用逻辑等于作废。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.artifacts.store import workspace_dir
from app.db.base import session_scope
from app.db.models import NodeAttempt
from app.engine.runners.base import NodeContext, NodeFailureError

#: 与 verify.py 的 ``_SKIP_DIRS`` 保持同一套语义（这里独立维护，不 import 私有函数）：
#: 依赖目录/构建产物/缓存不属于「节点产出的工作区内容」，它们变了不该判定产物变了。
_SKIP_DIRS: frozenset[str] = frozenset({
    ".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".idea", ".vscode",
})

#: 单个文件最多读这么多字节进内容摘要：再大的文件（二进制、模型权重）按「大小 + 头部」判等，
#: 避免一次 checkpoint 把几百 MB 读进内存。
_MAX_FILE_BYTES = 2 * 1024 * 1024


def _rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _iter_files(root: Path) -> list[Path]:
    """按相对路径排序的工作区文件；跳过依赖/缓存目录。"""
    files: list[Path] = []
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if path.is_file():
            files.append(path)
    return sorted(files, key=lambda item: _rel_posix(item, root))


def digest_workspace(path: Path, *, max_files: int = 16) -> str:
    """工作区内容摘要（sha256 十六进制）。

    先混「全部文件的相对路径 + 大小」的清单，再混前 ``max_files`` 个文件的内容哈希：
    清单保证「新增/删除/改名/改大小」一定改变摘要，内容哈希保证同尺寸的改写也能被发现。
    与 ``runners/verify.py::_workspace_digest`` 是同一套思路，但这里独立实现（verify 的
    版本是为提示词预算写的，截断内容、按 .py 优先排序，不能直接拿来判等）。
    """
    root = Path(path)
    hasher = hashlib.sha256()
    if not root.exists():
        hasher.update(b"workspace-missing")
        return hasher.hexdigest()

    files = _iter_files(root)
    for file in files:
        stat = file.stat()
        hasher.update(_rel_posix(file, root).encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(str(stat.st_size).encode("ascii"))
        hasher.update(b"\n")
    hasher.update(b"--content--\n")
    for file in files[: max(0, int(max_files))]:
        hasher.update(_rel_posix(file, root).encode("utf-8"))
        hasher.update(b"\x00")
        try:
            with file.open("rb") as handle:
                data = handle.read(_MAX_FILE_BYTES)
        except OSError:
            hasher.update(b"<unreadable>")
            continue
        hasher.update(hashlib.sha256(data).digest())
    return hasher.hexdigest()


def _attempt_id(ctx: NodeContext) -> int:
    attempt_id = int(getattr(ctx, "attempt_id", 0) or 0)
    if attempt_id <= 0:
        raise NodeFailureError(
            f"节点 {getattr(ctx, 'node_key', '')} 没有 attempt 记录，无法读写 checkpoint", fatal=True
        )
    return attempt_id


def begin(ctx: NodeContext) -> dict:
    """节点开始前记一次摘要，返回写进 attempt 的那份记录。"""
    attempt_id = _attempt_id(ctx)
    record = {
        "workspace_digest": digest_workspace(workspace_dir(ctx.run_id)),
        "attempt_no": int(ctx.attempt_no),
        "node_key": str(ctx.node_key),
    }
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        if row is None:
            raise NodeFailureError(f"attempt 不存在，无法写 checkpoint：{attempt_id}", fatal=True)
        data = dict(row.checkpoint_json or {})
        data.update(record)
        row.checkpoint_json = data
    return record


def finish(ctx: NodeContext, *, skipped: bool = False) -> dict:
    """节点结束后再算一次摘要，写回 ``end_digest`` 与 ``changed``。"""
    attempt_id = _attempt_id(ctx)
    record: dict = {}
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        if row is None:
            raise NodeFailureError(f"attempt 不存在，无法完成 checkpoint：{attempt_id}", fatal=True)
        data = dict(row.checkpoint_json or {})
        start = str(data.get("workspace_digest") or "")
        if not start:
            # 没有起始摘要就判不出「变没变」；宁可硬失败，也不写一个看起来正常的假结论。
            raise NodeFailureError(
                f"节点 {ctx.node_key} 的 attempt {attempt_id} 上没有起始摘要，无法判定工作区是否变化",
                fatal=True,
            )
        end = digest_workspace(workspace_dir(ctx.run_id))
        data.update({
            "end_digest": end,
            "changed": end != start,
            "skipped": bool(skipped),
        })
        data.setdefault("attempt_no", int(ctx.attempt_no))
        data.setdefault("node_key", str(ctx.node_key))
        row.checkpoint_json = data
        record = {
            "workspace_digest": start,
            "end_digest": end,
            "changed": bool(data["changed"]),
            "skipped": bool(skipped),
        }
    return record


def successful_attempt(ctx: NodeContext) -> dict | None:
    """该节点最近一次成功 attempt 上的 checkpoint；没有（历史数据/未接 checkpoint）返回 None。"""
    with session_scope() as s:
        row = (
            s.query(NodeAttempt)
            .filter(NodeAttempt.node_id == int(ctx.node_id), NodeAttempt.status == "done")
            .order_by(NodeAttempt.attempt_no.desc())
            .first()
        )
        data = dict(row.checkpoint_json or {}) if row is not None else {}
    return data or None


def reusable_checkpoint(ctx: NodeContext) -> dict | None:
    """命中复用就返回那份成功 checkpoint，否则 None。

    条件是「节点成功过」+「工作区自那次成功结束后没再变」。两者都满足时重跑只会
    重复产出同样结果（还可能把已经写好的文件再改一遍），直接复用更安全。
    """
    data = successful_attempt(ctx)
    if not data:
        return None
    expected = str(data.get("end_digest") or data.get("workspace_digest") or "")
    if not expected:
        return None
    if digest_workspace(workspace_dir(ctx.run_id)) != expected:
        return None
    return data


def can_reuse(ctx: NodeContext) -> bool:
    """重启后能否直接复用上次结果（不重跑该节点）。"""
    return reusable_checkpoint(ctx) is not None
