"""归档。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_failures import (
    DEFAULT_ARCHIVE_KINDS,
    _as_list,
    _fail,
    _notice,
)


async def archive_handler(rc: RoleContext) -> RoleResult:
    """工件层收口：记录每种工件的最终版本号，缺件只记账不阻塞。

    归档不改工件（归档后工件不可变），只把"当时是哪一版"钉在证据里；
    draft 状态的工件算未定稿，记进 missing，别让草稿被当成交付。
    """
    kinds = _as_list(rc.cfg("kinds")) or list(DEFAULT_ARCHIVE_KINDS)
    archived: dict[str, int] = {}
    missing: list[str] = []
    drafts: list[str] = []
    artifacts: list[dict[str, Any]] = []

    for kind in kinds:
        meta = support.artifact_meta(rc.run_id, kind)
        if meta is None:
            missing.append(kind)
            continue
        status = str(meta.get("status") or "")
        version = int(meta.get("version") or 0)
        artifacts.append({
            "kind": kind,
            "version": version,
            "status": status,
            "created_by_node": meta.get("created_by_node"),
        })
        if status == "draft":
            drafts.append(kind)
            missing.append(kind)
            continue
        archived[kind] = version

    archived_at = support.now_iso()
    evidences = {
        "archived": archived,
        "missing": missing,
        "archived_at": archived_at,
        "artifacts": artifacts,
    }
    metrics = {"archived_count": len(archived), "missing_count": len(missing)}
    details = {"kinds": kinds, "drafts": drafts, "artifacts": artifacts}

    if not archived and len(missing) == len(kinds):
        await _notice(rc, "error", f"工件全缺，无法归档：{', '.join(kinds)}")
        return _fail(
            f"要归档的 {len(kinds)} 种工件一个都没有，无法归档",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(missing),
        )

    await _notice(rc, "info" if not missing else "warn",
                  f"归档 {len(archived)} 种工件，缺 {len(missing)} 种",
                  archived=archived, missing=missing)
    return RoleResult(
        verdict="pass",
        summary=(
            f"已归档 {len(archived)} 种工件"
            + (f"；缺 {len(missing)} 种：{', '.join(missing[:6])}" if missing else "")
        ),
        evidences=evidences, metrics=metrics, details=details,
    )
