"""规格整合与合并预演。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_failures import (
    MERGE_PREVIEW_LIMIT,
    _fail,
    _notice,
)


def _entries(text: str) -> dict[str, str]:
    """按行抽编号条目：``编号 → 归一化后的整行正文``（同编号取首次出现）。"""
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        ids = support.trace_ids(line)
        flat = [ident for bucket in ids.values() for ident in bucket]
        if not flat:
            continue
        body = " ".join(line.split())
        for ident in flat:
            found.setdefault(ident, body)
    return found

def _merge_block(changes: list[dict[str, Any]], conflicts: list[dict[str, Any]]) -> str:
    """生成追加式合并段落：冲突条目单独成节、不合入正文。"""
    lines: list[str] = [
        "",
        "## 变更合并提案",
        "",
        "> 由规格合并角色自动生成：只追加、不覆盖；冲突条目待人工门裁决后落地。",
        "",
    ]
    for title, kind in (("新增条目", "new"), ("修改条目", "modified")):
        rows = [item for item in changes if item["kind"] == kind]
        if not rows:
            continue
        lines.append(f"### {title}")
        for item in rows:
            lines.append(f"- {item['text'] or item['id']}")
        lines.append("")
    if conflicts:
        lines.append("### 待裁决冲突（未合入）")
        for item in conflicts:
            lines.append(
                f"- {item['id']}：现行规格「{item['spec_text'][:80]}」"
                f" vs delta「{item['text'][:80]}」"
            )
        lines.append("")
    return "\n".join(lines)

async def spec_integrator_handler(rc: RoleContext) -> RoleResult:
    """把本次 delta 追加式合回总规格，只产出**合并提案**，不覆盖主规格文件。

    落地权在人工门：本角色写出的 ``merged_preview`` 是审阅对象，
    主规格文件在批准前一个字都不动，否则"图纸漂移"会发生在审查之前。
    """
    spec_kind = str(rc.cfg("spec_artifact") or rc.cfg("target_artifact") or "requirement")
    delta_kind = str(rc.cfg("delta_artifact") or "requirement")
    delta_text = str(rc.cfg("delta") or "").strip()
    delta_source = "config"
    if not delta_text:
        try:
            delta_text = (support.artifact_text(rc.run_id, delta_kind) or "").strip()
        except Exception as exc:
            return _fail(f"读取 delta 工件 {delta_kind} 失败：{exc}", details={"delta_artifact": delta_kind})
        delta_source = f"artifact:{delta_kind}"
    if not delta_text:
        return _fail("没有可合并的 delta", details={"delta_artifact": delta_kind,
                                                 "delta_source": delta_source})

    try:
        spec_text = support.artifact_text(rc.run_id, spec_kind) or ""
    except Exception as exc:
        return _fail(f"读取主规格工件 {spec_kind} 失败：{exc}", details={"spec_artifact": spec_kind})

    spec_entries = _entries(spec_text)
    delta_entries = _entries(delta_text)

    changes: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for ident, body in delta_entries.items():
        current = spec_entries.get(ident)
        if current is None:
            changes.append({"id": ident, "kind": "new", "text": body, "same_text": False})
        elif current == body:
            # 编号已在主规格里、正文一致：合并动作是"确认既有条目"，不是冲突
            changes.append({"id": ident, "kind": "modified", "text": body, "same_text": True})
        else:
            conflicts.append({"id": ident, "kind": "conflict", "text": body,
                              "spec_text": current})

    block = _merge_block(changes, conflicts)
    merged = (spec_text.rstrip() + "\n" + block).strip() + "\n"
    merged_preview = merged[:MERGE_PREVIEW_LIMIT]
    spec_fp = support.spec_fingerprint(spec_text)

    evidences = {
        "changes": changes,
        "conflicts": conflicts,
        "merged_preview": merged_preview,
        "spec_fingerprint": spec_fp,
    }
    metrics = {
        "change_count": len(changes),
        "conflict_count": len(conflicts),
    }
    details = {
        "spec_artifact": spec_kind,
        "delta_source": delta_source,
        "delta_artifact": delta_kind,
        "merged_fingerprint": support.spec_fingerprint(merged),
        "appended_block": block[-1200:],
        "spec_length": len(spec_text),
        "merged_length": len(merged),
        "same_artifact": delta_source == f"artifact:{spec_kind}",
    }
    if details["same_artifact"]:
        details["note"] = "delta 与主规格同源，本次仅做一致性核对，未产生新条目"

    if conflicts:
        await _notice(rc, "error",
                      f"合并提案有 {len(conflicts)} 处冲突，需人工裁决",
                      conflicts=[item["id"] for item in conflicts][:20])
        return RoleResult(
            verdict="block",
            summary=f"合并提案有 {len(conflicts)} 处编号冲突，未落地，等人工裁决",
            evidences=evidences, metrics=metrics, details=details,
            blocking=len(conflicts),
        )

    await _notice(rc, "info",
                  f"合并提案就绪：新增/确认 {len(changes)} 条，无冲突",
                  spec_fingerprint=spec_fp)
    return RoleResult(
        verdict="pass",
        summary=f"合并提案就绪：{len(changes)} 条变更，待人工门批准后落地",
        evidences=evidences, metrics=metrics, details=details,
    )
