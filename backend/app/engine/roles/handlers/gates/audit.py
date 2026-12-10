"""audit：安全审计（criteria=rules）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .evidence_io import (
    _MAX_AUDIT_FILES,
    _MAX_FILE_BYTES,
    _MAX_ITEMS,
    _SKIP_DIRS,
    _TEXT_SUFFIXES,
    _as_list,
    _compile,
    _first_artifact,
    _log,
)
from .severity_rank import _SEVERITY_RANK

# ==================== 4. audit：安全审计 ====================

_AUDIT_RULES: dict[str, dict[str, Any]] = {
    "secrets": {
        "label": "疑似密钥/凭据",
        "severity": "blocker",
        "patterns": [
            r"(?i)api[_-]?key\s*[:=]",
            r"(?i)access[_-]?token\s*[:=]",
            r"(?i)(?:secret|password|passwd)\s*[:=]",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        ],
    },
    "dangerous": {
        "label": "危险调用",
        "severity": "major",
        "patterns": [
            r"(?<![A-Za-z0-9_.])eval\s*\(",
            r"(?<![A-Za-z0-9_.])exec\s*\(",
            r"os\.system\s*\(",
            r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True",
            r"pickle\.loads\s*\(",
        ],
    },
    "broad_perms": {
        "label": "权限过宽",
        "severity": "major",
        "patterns": [
            r"chmod\s+(?:-R\s+)?0?777",
            r"(?i)(?:mode|permission|权限)[^\n]{0,20}777",
        ],
    },
    "todo": {
        "label": "TODO/FIXME 残留",
        "severity": "minor",
        "patterns": [r"\b(?:TODO|FIXME|XXX)\b"],
    },
}


def _read_text_file(path: Path) -> str:
    """读文本文件；二进制、超大、读不到一律返回空串（审计不能因为读文件失败而中断）。"""
    if path.suffix.lower() not in _TEXT_SUFFIXES:
        return ""
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _collect_audit_targets(rc: RoleContext) -> tuple[list[tuple[str, str]], list[str], str]:
    """收集待审计正文：（位置，正文）列表、跳过项、主工件的读取错误。"""
    configured = str(rc.cfg("artifact") or "design")
    kind, body, error = _first_artifact(rc.run_id, [configured, "task"])
    targets: list[tuple[str, str]] = []
    if body.strip():
        targets.append((kind, body))

    skipped: list[str] = []
    workspace = support.workspace(rc.run_id)
    workspace_resolved = workspace.resolve()
    for item in _as_list(rc.cfg("paths", [])):
        raw = str(item).strip()
        if not raw:
            continue
        try:
            resolved = (workspace / raw).resolve()
        except OSError:
            skipped.append(f"{raw}（无法解析）")
            continue
        # 只读工作区内的东西：越界路径一律跳过，不跟着配置去翻宿主机。
        if workspace_resolved not in resolved.parents and resolved != workspace_resolved:
            skipped.append(f"{raw}（越界）")
            continue
        if resolved.is_dir():
            files = [path for path in sorted(resolved.rglob("*")) if path.is_file()]
            for path in files[:_MAX_AUDIT_FILES]:
                if any(part in _SKIP_DIRS for part in path.parts):
                    continue
                text = _read_text_file(path)
                if text:
                    targets.append((path.relative_to(workspace_resolved).as_posix(), text))
        elif resolved.is_file():
            text = _read_text_file(resolved)
            if text:
                targets.append((raw, text))
            else:
                skipped.append(f"{raw}（二进制或为空）")
        else:
            skipped.append(f"{raw}（不存在）")
    return targets, skipped, error


async def audit_handler(rc: RoleContext) -> RoleResult:
    """安全审计（criteria=rules）：内置规则集扫工件与工作区文件，按严重度分流。

    严重度是分流的唯一依据：blocker 拦、major 在阈值是 major 时拦、minor 只记账。
    阈值可以在配置里放宽，但放宽的事实会写进证据——事后必须能看出"这次是放过的"。
    """
    configured_rules = [str(item).strip().lower() for item in _as_list(rc.cfg("rules", []))]
    rule_names = configured_rules or list(_AUDIT_RULES)
    known = [name for name in rule_names if name in _AUDIT_RULES]
    unknown = [name for name in rule_names if name not in _AUDIT_RULES]
    threshold = str(rc.cfg("severity_threshold", "major") or "major").lower()
    if threshold not in _SEVERITY_RANK:
        threshold = "major"

    targets, skipped, artifact_error = _collect_audit_targets(rc)
    if not targets:
        return RoleResult(
            verdict="fail",
            summary="没有可审计的内容（工件为空且 paths 未提供可读文件）",
            evidences={"findings": [], "severity_counts": {"blocker": 0, "major": 0, "minor": 0}},
            details={
                "reason": "empty_target",
                "artifact_error": artifact_error,
                "skipped_paths": skipped[:_MAX_ITEMS],
            },
            blocking=1,
        )

    findings: list[dict[str, Any]] = []
    counts: dict[str, int] = {"blocker": 0, "major": 0, "minor": 0}
    for location, text in targets:
        for name in known:
            rule = _AUDIT_RULES[name]
            severity = str(rule["severity"])
            for raw_pattern in rule["patterns"]:
                pattern = _compile(raw_pattern)
                for number, line in enumerate(text.splitlines(), start=1):
                    if not pattern.search(line):
                        continue
                    counts[severity] = counts.get(severity, 0) + 1
                    if len(findings) < _MAX_ITEMS:
                        findings.append({
                            "rule": name,
                            "label": rule["label"],
                            "severity": severity,
                            "location": location,
                            "line": number,
                            "snippet": line.strip()[:200],
                        })

    rank = _SEVERITY_RANK[threshold]
    hit = sum(count for severity, count in counts.items() if _SEVERITY_RANK[severity] >= rank)
    total = sum(counts.values())

    evidences = {"findings": findings, "severity_counts": counts}
    metrics = {
        "findings": float(total),
        "above_threshold": float(hit),
        "blocker": float(counts["blocker"]),
        "major": float(counts["major"]),
        "minor": float(counts["minor"]),
    }
    details: dict[str, Any] = {
        "rules": known,
        "unknown_rules": unknown,
        "severity_threshold": threshold,
        "scanned": [location for location, _ in targets][:_MAX_ITEMS],
        "skipped_paths": skipped[:_MAX_ITEMS],
        "audit_tasks": rc.task_uids("audit"),
    }
    if artifact_error:
        details["artifact_error"] = artifact_error

    if hit == 0:
        summary = (
            f"安全审计通过：{total} 条 findings 全部低于阈值 {threshold}"
            if total
            else f"安全审计通过：未发现问题（阈值 {threshold}）"
        )
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    summary = (
        f"安全审计未通过：{hit} 条达到 {threshold} 及以上"
        f"（blocker {counts['blocker']} / major {counts['major']} / minor {counts['minor']}）"
    )
    await _log(rc, "warn", summary)
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=hit,
    )
