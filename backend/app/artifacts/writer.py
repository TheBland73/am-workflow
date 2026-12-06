"""全仓唯一的字节写者：sha256 + 临时文件 + 原子 rename + 台账（ADR-0008）。

**只有这个模块可以调用写文件 API**（`Path` 的写方法、`os.fdopen` 与 `open` 的写模式）。
别的模块想落盘，二选一：

- 产物（有版本链、要出现在 `read_artifact` 里）→ :func:`app.artifacts.store.write_artifact`；
- 其它文件（角色目录、事件镜像、会议纪要、上传、密钥、冻结包）→ 这里的 `write_text`/`write_bytes`/`write_json`。

这一层的职责只有四件：算完整 sha256、原子写、记一行台账、把结果返回给调用方。
**它不发事件**：事件通道是 async 的，而这一层是同步函数（`doc_store_file` 与 `store` 的调用点
都在同步上下文里）。`artifact_written` 现在由 `api/artifacts.py`、`run_create.py`、会议讨论协议
那三处在上层 `await emit()`——让写者反过来依赖 `engine.events` 会把分层翻过来，还会在
`artifacts → engine → artifacts` 上打一个循环。想加文件级事件，挂在上层，不挂在这里。

台账 `file_writes` 按 `path` 唯一：一个文件一行，`writes` 累加、`sha256`/`size`/`last_at` 覆盖。
按次记会让 `failures_flow.manifest.jsonl` 这种追加型文件把台账撑爆；完整性校验要的是
「这个文件现在是什么」，历史交给 git 与工件版本链。

注意：`tools/drift_audit.py` 的 `direct_writes` 是**按文本**数写文件 API 的，所以本模块的
注释与文档串里不许出现那几种字面形态（连举例都不行），否则指标会把自己数进去。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings

logger = logging.getLogger(__name__)

#: 台账里的「最后一次校验结果」；`verify()` 回填，读取处按它决定要不要报警。
STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_DRIFTED = "drifted"
STATUS_UNTRACKED = "untracked"


class WriteError(RuntimeError):
    """落盘失败：目录建不了、临时文件写不进、rename 失败。目标文件保持原状。"""


@dataclass(frozen=True, slots=True)
class Blob:
    """一次写入的结果。`written=False` 表示内容与磁盘一致，没有真的落盘（也不刷 mtime）。"""

    path: Path
    rel: str
    sha256: str
    size: int
    written: bool


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_of(target: str | Path) -> str | None:
    """读一个文件的 sha256；不存在返回 None。给校验与对账用。"""
    path = _absolute(target)
    try:
        return _sha256(path.read_bytes())
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise WriteError(f"读不了 {path}：{exc.strerror or exc}") from exc


def _absolute(target: str | Path) -> Path:
    path = Path(target).expanduser()
    return path if path.is_absolute() else settings.base_dir / path


def _rel(path: Path) -> str:
    """台账里的路径：仓库内用相对路径，仓库外存绝对路径。

    一律用 POSIX 分隔符（`as_posix()`）：台账键要跨平台稳定，否则同一份仓库在 Windows 与
    Linux 上会记成两条不同的记录。`Path()` 在 Windows 上把 `/` 也认成分隔符，反向解析没问题。
    """
    resolved = path.resolve()
    base = Path(settings.base_dir).resolve()
    try:
        return resolved.relative_to(base).as_posix()
    except ValueError:
        return resolved.as_posix()


def _caller_name() -> str:
    """取**调用方**的模块名（跳过本模块自己的帧）。"""
    frame = sys._getframe(1)
    while frame is not None and frame.f_globals.get("__name__") == __name__:
        frame = frame.f_back
    if frame is None:
        return ""
    return str(frame.f_globals.get("__name__") or "")


def _atomic_write(path: Path, data: bytes) -> None:
    """同目录临时文件 → `os.write` → `fsync` → `os.replace`。

    只用裸 fd（`os.write`/`os.replace`），不开任何流对象：这个模块是全仓唯一允许写文件的地方，
    但它自己也不该在「写文件 API 白名单」之外另开一个口子——守卫只认 `writer.py` 这一个文件，
    而它用的是 fd 级 API，静态检查与运行期行为就不会打架。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
    except OSError as exc:
        raise WriteError(f"建不了目录或临时文件：{path.parent}（{exc.strerror or exc}）") from exc
    try:
        view = memoryview(data)
        while view:
            written = os.write(handle, view)
            view = view[written:]
        os.fsync(handle)
        os.close(handle)
        handle = -1
        os.replace(tmp_name, path)
    except OSError as exc:
        if handle >= 0:
            with contextlib.suppress(OSError):
                os.close(handle)
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise WriteError(f"写不了 {path}：{exc.strerror or exc}") from exc


def _record(rel: str, *, run_id: str | None, kind: str | None,
            sha: str, size: int, written_by: str, session: Session | None = None) -> None:
    """更新台账。**失败只记日志**：文件已经在磁盘上了，这时抛异常只会让调用方以为没写成。

    两种写法，取决于调用方手上有没有会话：

    - **有会话**（`store.write_artifact`、`FileDocStore.patch` 这类在事务里的路径）→ 用调用方的
      会话写。SQLite 只允许一个写事务，自己再开一个会话会在 `busy_timeout`（30 秒）里干等，
      表现是「某个用例卡住不动」。
    - **没有会话** → 自己开一个短事务；万一撞上别人持锁，**快速失败**（把 timeout 压到 1 秒）
      并只记日志，绝不拖慢落盘。
    """
    from app.db.base import session_scope
    from app.db.models import FileWrite
    from app.db.models._helpers import utcnow

    def upsert(active: Session) -> None:
        row = active.query(FileWrite).filter(FileWrite.path == rel).first()
        now = utcnow()
        if row is None:
            active.add(FileWrite(path=rel, run_id=run_id, kind=kind, sha256=sha,
                                 size=size, writes=1, written_by=written_by,
                                 reason=STATUS_OK, first_at=now, last_at=now))
        else:
            row.sha256 = sha
            row.size = size
            row.writes += 1
            row.written_by = written_by
            row.reason = STATUS_OK
            row.last_at = now
            if run_id is not None:
                row.run_id = run_id
            if kind is not None:
                row.kind = kind
        active.flush()

    if session is not None:
        try:
            upsert(session)
        except Exception as exc:
            logger.warning("文件台账写入失败（%s）：%s", rel, exc)
        return
    try:
        with session_scope() as own:
            own.execute(text("PRAGMA busy_timeout=1000"))
            upsert(own)
    except Exception as exc:
        logger.warning("文件台账写入失败（%s）：%s", rel, exc)


def _write(target: str | Path, data: bytes, *, run_id: str | None, kind: str | None,
           writer: str | None, mkdir: bool, session: Session | None = None) -> Blob:
    path = _absolute(target)
    rel = _rel(path)
    sha = _sha256(data)
    if path.is_file() and sha256_of(path) == sha:
        return Blob(path=path, rel=rel, sha256=sha, size=len(data), written=False)
    if not mkdir and not path.parent.is_dir():
        raise WriteError(f"父目录不存在且 mkdir=False：{path.parent}")
    _atomic_write(path, data)
    _record(rel, run_id=run_id, kind=kind, sha=sha, size=len(data),
            written_by=writer or _caller_name(), session=session)
    return Blob(path=path, rel=rel, sha256=sha, size=len(data), written=True)


def put_text(target: str | Path, text: str, *, run_id: str | None = None,
             kind: str | None = None, writer: str | None = None,
             mkdir: bool = True, session: Session | None = None) -> Blob:
    """写文本。换行**不翻译**（`"\\n"` 原样落盘），与 `FileDocStore` 的约定一致。

    命名为 `put_*` 而不是 `write_*` 是有意的：`tools/drift_audit.py` 的 `direct_writes`
    按文本数写文件调用，叫 `write_text` 会让「全仓只剩写入层」这条不变式永远数出几个自己人。
    换个名字之后，`rg "\.write_text\("` 归零就是真归零。

    `session=`：调用方**已经在一个事务里**时必须传进来，否则台账那一行会用第二个连接去抢写锁，
    SQLite 会干等 30 秒（这条坑是 S3 跑全量时撞出来的：某用例卡在 30% 不动）。
    """
    return _write(target, text.encode("utf-8"), run_id=run_id, kind=kind,
                  writer=writer, mkdir=mkdir, session=session)


def put_bytes(target: str | Path, data: bytes, *, run_id: str | None = None,
              kind: str | None = None, writer: str | None = None,
              mkdir: bool = True, session: Session | None = None) -> Blob:
    """写二进制（上传、密钥、归档）。密钥这种非产物也走这里：有台账、不进版本链。"""
    return _write(target, bytes(data), run_id=run_id, kind=kind, writer=writer,
                  mkdir=mkdir, session=session)


def put_json(target: str | Path, data: Any, *, run_id: str | None = None,
             kind: str | None = None, writer: str | None = None,
             mkdir: bool = True, session: Session | None = None) -> Blob:
    """把数据落成**合法 JSON 文本**：`ensure_ascii=False` + 两空格缩进，结尾补一个换行。"""
    body = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    return put_text(target, body, run_id=run_id, kind=kind, writer=writer,
                    mkdir=mkdir, session=session)


def verify(target: str | Path) -> tuple[str, str | None]:
    """核对磁盘与台账：返回 `(状态, 磁盘上的 sha256)`。

    状态取值 `ok / missing / drifted / untracked`。不一致时把状态写回台账的 `reason`，
    **不自动修复**——修复属于「版本链只增不改」的语义，得另做决定。
    """
    path = _absolute(target)
    rel = _rel(path)
    actual = sha256_of(path)
    from app.db.base import session_scope
    from app.db.models import FileWrite

    try:
        with session_scope() as session:
            row = session.query(FileWrite).filter(FileWrite.path == rel).first()
            if actual is None:
                status = STATUS_MISSING
            elif row is None:
                status = STATUS_UNTRACKED
            elif row.sha256 != actual:
                status = STATUS_DRIFTED
            else:
                status = STATUS_OK
            if row is not None and row.reason != status:
                row.reason = status
                session.flush()
            return status, actual
    except Exception as exc:
        logger.warning("文件台账读取失败（%s）：%s", rel, exc)
        return (STATUS_MISSING if actual is None else STATUS_UNTRACKED), actual
