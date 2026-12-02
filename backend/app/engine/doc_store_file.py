"""task.md 的落盘层：把 :mod:`app.engine.doc_store` 的纯函数落到 ``<run>/records/task.md``。

只干三件事——找路径、原子写、乐观锁。patch 的语义一律留在纯函数层，这里不重复实现一遍，
否则"文档只由 patch 生成"就出现了第二个解释器。

- **路径**：一律走 :mod:`app.storage`（``run_dir`` 判存在、``records_dir`` 拿子目录），不自己拼。
- **原子写**：临时文件 + ``os.replace``。读的人要么看到旧内容，要么看到新内容，不会读到半截。
- **乐观锁**：写入前比对"调用方持有的 hash"与"磁盘当前 hash"，不一致就抛
  :class:`DocConflictError`，让人重读再改，而不是把别人的改动覆盖掉（ADR 0003 硬约束 6）。

当前**没有调用方**：task.md 仍由 agent 旁路直写，接线是 W4 第 2 步的后半。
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

#: task.md 在 ``records/`` 下的文件名。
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
    """``<run>/records/task.md`` 的唯一写者。构造参数只为测试换个文件名。"""

    def __init__(self, filename: str = TASK_FILENAME) -> None:
        self.filename = filename

    def path(self, run_id: str) -> Path:
        """task.md 的绝对路径。运行目录不存在就报清楚，绝不顺手新建一个空 run。"""
        root = storage.run_dir(run_id)
        if not root.is_dir():
            raise DocStoreError(f"运行目录不存在：{root}（run_id={run_id}），无法读写 {self.filename}")
        return storage.records_dir(run_id) / self.filename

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
    "TASK_FILENAME",
    "DocConflictError",
    "DocPatchResult",
    "DocStoreError",
    "FileDocStore",
]
