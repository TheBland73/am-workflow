"""工件链落盘：YAML front-matter + 版本（设计规格 §5.6）。"""
from __future__ import annotations

import contextlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func

from app import storage
from app.config import settings
from app.db.base import session_scope
from app.db.models import Artifact

ARTIFACT_KINDS = [
    "idea",
    "discussion",
    "proposal",
    "review",
    "requirement",
    "design",
    "task",
    "test",
    "changelog",
    # 发布阶段（P0-3/P1-2）：交付清单、验收映射、APK 清单、成本摘要
    "delivery_manifest",
    "acceptance_map",
    "apk_manifest",
    "cost_summary",
]

_META_KEYS = ("id", "kind", "status", "version", "inputs", "created")


def run_dir(run_id: str) -> Path:
    """一条 run 的落盘目录：存储根目录可在界面上改（见 app.storage）。"""
    return storage.run_dir(run_id)


def artifacts_dir(run_id: str) -> Path:
    return storage.artifacts_dir(run_id)


def workspace_dir(run_id: str) -> Path:
    return storage.workspace_dir(run_id)


def render_front_matter(meta: dict, body: str) -> str:
    lines = ["---"]
    for key in _META_KEYS:
        value = meta.get(key)
        if key == "inputs":
            items = value or []
            lines.append(f"inputs: [{', '.join(str(i) for i in items)}]")
        else:
            lines.append(f"{key}: {value}")
    # 工件自己的附加字段（如评审报告的 review_type）跟在固定键之后
    for key, value in meta.items():
        if key not in _META_KEYS and value is not None:
            lines.append(f"{key}: {value}")
    lines.append("---")
    return "\n".join(lines) + "\n\n" + body.strip() + "\n"


def parse_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta: dict = {}
    for line in parts[1].strip().splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if key.strip() == "inputs":
            value = [v.strip() for v in value.strip("[]").split(",") if v.strip()]
        elif key.strip() == "version":
            with contextlib.suppress(ValueError):
                value = int(value)
        elif key.strip() == "status":
            value = value or "draft"
        meta[key.strip()] = value
    return meta, parts[2].lstrip("\n")


def _record(row: Artifact) -> dict:
    return {
        "kind": row.kind,
        "path": row.path,
        "version": row.version,
        "status": row.status,
        "created_by_node": row.created_by_node,
    }


def latest_artifact(run_id: str, kind: str) -> dict | None:
    with session_scope() as s:
        row = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == kind)
            .order_by(Artifact.version.desc())
            .first()
        )
        return _record(row) if row else None


def artifact_version(run_id: str, kind: str, version: int) -> dict | None:
    """某一版的工件记录；没有这一版返回 None。"""
    with session_scope() as s:
        row = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == kind, Artifact.version == version)
            .first()
        )
        return _record(row) if row else None


def read_record(record: dict | None) -> str | None:
    """读一条工件记录指向的正文；没有记录或文件不存在返回 None。"""
    if not record:
        return None
    path = Path(record["path"])
    if not path.is_absolute():
        path = settings.base_dir / path
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8")


def read_artifact(run_id: str, kind: str) -> str | None:
    return read_record(latest_artifact(run_id, kind))


def write_artifact(run_id: str, kind: str, body: str, *, created_by: str | None = None,
                   inputs: list[str] | None = None, status: str = "draft",
                   extra_meta: dict | None = None) -> dict:
    """写一个新版本。extra_meta 是工件自己的附加字段，写进 front-matter，不能覆盖固定的六个键。

    ``task`` 是唯一例外：它归 ``DocStore`` 单写（见 `docs/adr/0003-文档即事实源.md`）。
    这里仍然接受调用，但**不再自己拼 front-matter、不再写 ``task.vN.md``**——正文交给
    ``FileDocStore`` 落到同一个 ``artifacts/task.md``，本条路径只补一行索引。
    这样即使某个 agent 节点被配上 ``config.artifact: task``，也不会在磁盘上造出第二份
    带 front-matter 的副本，把 DocStore 的乐观锁与逐字节往返悄悄绕过去。
    """
    if kind not in ARTIFACT_KINDS:
        raise ValueError(f"未知工件类型：{kind}")
    if kind == "task":
        return _write_task_via_docstore(run_id, body, created_by=created_by)
    with session_scope() as s:
        current = (
            s.query(func.max(Artifact.version))
            .filter(Artifact.run_id == run_id, Artifact.kind == kind)
            .scalar()
            or 0
        )
        version = current + 1
        rows = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == kind,
                    Artifact.status == "active")
            .all()
        )
        for row in rows:
            row.status = "superseded"
        meta = {
            "id": f"{run_id}-{kind}",
            "kind": kind,
            "status": status,
            "version": version,
            "inputs": inputs or [],
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        meta.update({key: value for key, value in (extra_meta or {}).items() if key not in meta})
        text = render_front_matter(meta, body)
        directory = artifacts_dir(run_id)
        versioned = directory / f"{kind}.v{version}.md"
        versioned.write_text(text, encoding="utf-8")
        (directory / f"{kind}.md").write_text(text, encoding="utf-8")
        rel_path = str(versioned.relative_to(settings.base_dir))
        row = Artifact(run_id=run_id, kind=kind, path=rel_path, version=version,
                       created_by_node=created_by, status="active")
        s.add(row)
        s.flush()
        return {"kind": kind, "version": version, "path": rel_path,
                "created_by_node": created_by, "status": status}


def write_json_artifact(run_id: str, kind: str, data: dict, *,
                        created_by: str | None = None, status: str = "draft") -> dict:
    """把一份结构化数据落成工件：正文是**合法 JSON 文本**，机器可直接反序列化。

    专给发布阶段这类"工件本身就是数据"的场景用（``delivery_manifest``、
    ``acceptance_map``、``apk_manifest``、``cost_summary``）：调用方拿到 dict 就写，
    不用自己序列化，也不用担心手工拼字符串写出半截 JSON。

    实现上仍然走 :func:`write_artifact`，所以版本号、superseded 翻转、索引行、
    DocStore 例外（``task``）等规则完全一致；正文用 ``ensure_ascii=False`` + 两空格缩进，
    中文可读，``parse_front_matter`` 按 ``---`` 切三段的解析方式对 JSON 正文同样安全
    （JSON 里不会出现裸的 ``---`` 单行分隔符，除非它本身在字符串里且独占一行——这种
    正文请先自己转义成 ``\\n``，本函数只负责序列化）。
    """
    if not isinstance(data, dict):
        raise ValueError(f"JSON 工件的正文必须是 dict，收到 {type(data).__name__}")
    body = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False)
    return write_artifact(run_id, kind, body, created_by=created_by, status=status)


def adopt_artifact(run_id: str, kind: str, *, created_by: str | None = None,
                   status: str = "draft") -> dict:
    """接管一份**已经由别人写好**的正文：只补索引行，不动文件。

    给 DocStore 用：``artifacts/task.md`` 的正文由 ``FileDocStore`` 写（单一写者），
    但 ``read_artifact`` 只认 Artifact 表的索引，所以这里登记一行指向那份 canonical 文件，
    版本号照常递增、把旧 active 置 superseded，文件本身一个字都不改。
    """
    if kind not in ARTIFACT_KINDS:
        raise ValueError(f"未知工件类型：{kind}")
    canonical = artifacts_dir(run_id) / f"{kind}.md"
    if not canonical.is_file():
        raise FileNotFoundError(f"没有可接管的 {kind} 正文：{canonical}")
    rel_path = str(canonical.relative_to(settings.base_dir))
    with session_scope() as s:
        current = (
            s.query(func.max(Artifact.version))
            .filter(Artifact.run_id == run_id, Artifact.kind == kind)
            .scalar()
            or 0
        )
        version = current + 1
        rows = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == kind,
                    Artifact.status == "active")
            .all()
        )
        for row in rows:
            row.status = "superseded"
        s.add(Artifact(run_id=run_id, kind=kind, path=rel_path, version=version,
                       created_by_node=created_by, status="active"))
        s.flush()
    return {"kind": kind, "version": version, "path": rel_path,
            "created_by_node": created_by, "status": status}


def _write_task_via_docstore(run_id: str, body: str, *,
                             created_by: str | None = None) -> dict:
    """``task`` 的写入口：正文交给 ``FileDocStore``，此处只补索引行。"""
    from app.engine.doc_store_file import FileDocStore

    FileDocStore().write(run_id, body)
    return adopt_artifact(run_id, "task", created_by=created_by, status="draft")


def set_status(run_id: str, kind: str, status: str) -> dict | None:
    """只改当前 active 版本的状态（审批通过用），不产生新版本。

    `task` 的正文由 `FileDocStore` 独占：它的 canonical 文件没有 front-matter，
    在这里重写会把一段元信息塞进去，DocStore 的乐观锁（原文 hash）当场失配。
    所以 task 的状态只落库、不碰文件。
    """
    record = latest_artifact(run_id, kind)
    if not record:
        return None
    if kind == "task":
        return _set_status_in_db(run_id, kind, status)
    path = Path(record["path"])
    if not path.is_absolute():
        path = settings.base_dir / path
    if not path.exists():
        return None
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    meta["status"] = status
    text = render_front_matter(meta, body)
    path.write_text(text, encoding="utf-8")
    canonical = artifacts_dir(run_id) / f"{kind}.md"
    if canonical.exists() and canonical != path:
        canonical.write_text(text, encoding="utf-8")
    record["status"] = status
    return record


def _set_status_in_db(run_id: str, kind: str, status: str) -> dict | None:
    """DocStore 独占正文的工件（task）：状态只改数据库那一行。"""
    with session_scope() as s:
        row = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == kind)
            .order_by(Artifact.version.desc())
            .first()
        )
        if row is None:
            return None
        row.status = status
        s.flush()
        return _record(row)


def list_artifacts(run_id: str) -> list[dict]:
    with session_scope() as s:
        rows = (
            s.query(Artifact)
            .filter(Artifact.run_id == run_id)
            .order_by(Artifact.kind.asc(), Artifact.version.desc())
            .all()
        )
        return [
            {
                "kind": r.kind,
                "path": r.path,
                "version": r.version,
                "status": r.status,
                "created_by_node": r.created_by_node,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]


_FENCE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```\s*$", re.S)


def strip_outer_fence(text: str) -> str:
    """去掉模型常见的整篇 ```markdown 包裹。"""
    text = text.strip()
    match = _FENCE.match(text)
    return match.group(1).strip() if match else text
