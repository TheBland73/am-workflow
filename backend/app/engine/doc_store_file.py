"""task.md 的落盘层：把 :mod:`app.engine.doc_store` 的纯函数落到 ``<run>/artifacts/task.md``。

只干三件事——找路径、原子写、乐观锁。patch 的语义一律留在纯函数层，这里不重复实现一遍，
否则"文档只由 patch 生成"就出现了第二个解释器。

- **路径**：一律走 :mod:`app.storage`（``run_dir`` 判存在），落在 ``artifacts/``——与
  ``read_artifact(run_id, "task")``、:mod:`app.engine.runners.taskgraph`、:mod:`app.engine.doc_drift`
  读的是同一个文件。旧的 ``records/task.md`` 位置已废弃（那里没有消费者，漂移检测也看不到）。
- **原子写**：临时文件 + ``os.replace``。读的人要么看到旧内容，要么看到新内容，不会读到半截。
- **乐观锁**：写入前比对"调用方持有的 hash"与"磁盘当前 hash"，不一致就抛
  :class:`DocConflictError`，让人重读再改，而不是把别人的改动覆盖掉（ADR 0003 硬约束 6）。

调用方约定（W4 第 2 步的落点）：计划提交后由 :func:`app.engine.plan_commit.materialize_task_doc`
**首次**渲染并写入，此后只有走本类的 ``patch`` 才会改它；agent 的 ``write_artifact`` 旁路留待
第 3 步反转读路径时收掉。
"""
from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from app import storage
from app.engine.doc_store import DocOp, apply_all, content_hash

#: task.md 在运行目录下的子目录名。与 :func:`app.storage.artifacts_dir` 同一个目录，
#: 这里不走 ``artifacts_dir`` 是因为那个函数会 ``mkdir``——``path()`` 读的时候不该建目录。
DOC_DIRECTORY = "artifacts"
#: task.md 的文件名。
TASK_FILENAME = "task.md"


class DocStoreError(ValueError):
    """落盘失败：运行目录不存在、task.md 不存在、读不动写不进。"""


class DocConflictError(DocStoreError):
    """乐观锁失败：调用方持有的 hash 与磁盘上的不一致。"""


@dataclass(frozen=True, slots=True)
class DocPatchResult:
    """一次 patch 的结果。``inverses`` 按应用顺序排列，撤销时反着来。"""

    text: str
    content_hash: str
    applied: int
    inverses: tuple[DocOp, ...]


def _atomic_write(path: Path, text: str) -> None:
    """临时文件 + ``os.replace``，并 ``fsync``，保证换行原样（``newline=""``）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    except OSError as exc:
        raise DocStoreError(f"建不了目录或临时文件：{path.parent}（{exc.strerror or exc}）") from exc
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise DocStoreError(f"写不了 {path}：{exc.strerror or exc}") from exc


class FileDocStore:
    """``<run>/artifacts/task.md`` 的唯一写者。构造参数只为测试换文件名/子目录。

    ``directory`` 默认 ``artifacts``；别的值只给测试用，正式代码里 task.md 只待在一个地方。
    """

    def __init__(self, filename: str = TASK_FILENAME, directory: str = DOC_DIRECTORY) -> None:
        if not filename or "/" in filename or "\\" in filename:
            raise DocStoreError(f"文件名只能是纯文件名：{filename!r}")
        self.filename = filename
        self.directory = directory

    def path(self, run_id: str) -> Path:
        """task.md 的绝对路径。运行目录不存在就报清楚，绝不顺手新建一个空 run。"""
        root = storage.run_dir(run_id)
        if not root.is_dir():
            raise DocStoreError(f"运行目录不存在：{root}（run_id={run_id}），无法读写 {self.filename}")
        target = root / self.directory / self.filename
        if target.exists() and not target.is_file():
            raise DocStoreError(f"{target} 不是普通文件（run_id={run_id}），拒绝读写")
        return target

    def exists(self, run_id: str) -> bool:
        """task.md 是否已经落盘。运行目录不存在就当没有，不抛异常。"""
        try:
            return self.path(run_id).is_file()
        except DocStoreError:
            return False

    def read(self, run_id: str) -> str:
        """读回正文，换行不翻译（CRLF 保持 CRLF）。"""
        path = self.path(run_id)
        try:
            with path.open("r", encoding="utf-8", newline="") as stream:
                return stream.read()
        except FileNotFoundError:
            raise DocStoreError(f"还没有 {self.filename}：{path}（run_id={run_id}）") from None
        except OSError as exc:
            raise DocStoreError(f"读不了 {path}：{exc.strerror or exc}") from exc

    def write(self, run_id: str, text: str) -> str:
        """整份覆盖写，返回新内容的 hash（sha256 前 16 位）。"""
        path = self.path(run_id)
        _atomic_write(path, text)
        return content_hash(text)

    def patch(
        self, run_id: str, ops: Iterable[DocOp], *, expected_hash: str | None = None
    ) -> DocPatchResult:
        """读 → 校验乐观锁 → 应用 ops → 原子写回。

        ``ops`` 里任何一条不合法都会在**写盘之前**抛 :class:`DocPatchError`，文件保持原样；
        内容没有实际变化时不写盘，免得无谓地刷新 mtime。
        """
        current = self.read(run_id)
        actual = content_hash(current)
        if expected_hash is not None and expected_hash != actual:
            raise DocConflictError(
                f"{self.filename} 已被改动：调用方持有 {expected_hash}，磁盘上是 {actual}"
                f"（run_id={run_id}），请重新读取后再改"
            )
        sequence = list(ops)
        new_text, inverses = apply_all(current, sequence)
        if new_text == current:
            return DocPatchResult(
                text=current, content_hash=actual, applied=len(sequence), inverses=tuple(inverses)
            )
        return DocPatchResult(
            text=new_text,
            content_hash=self.write(run_id, new_text),
            applied=len(sequence),
            inverses=tuple(inverses),
        )

    def current_hash(self, run_id: str) -> str:
        """磁盘上 task.md 的当前 hash，给调用方当 ``expected_hash`` 用。"""
        return content_hash(self.read(run_id))


__all__ = [
    "DOC_DIRECTORY",
    "TASK_FILENAME",
    "DocConflictError",
    "DocPatchResult",
    "DocStoreError",
    "FileDocStore",
]
