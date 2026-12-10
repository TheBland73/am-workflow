"""guardrail：内容边界护栏（criteria=rules）。"""

from __future__ import annotations

import re
from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

from .evidence_io import (
    _MAX_ITEMS,
    _TEXT_SUFFIXES,
    _as_list,
    _compile,
    _log,
    _pattern_text,
    _read_artifact,
)

# ==================== 3. guardrail：内容边界 ====================

_PATH_RE = re.compile(r"[A-Za-z0-9_.\-/\\]+")


def _extract_paths(text: str) -> list[str]:
    """抽正文里"像工程路径"的片段：带分隔符且有已知后缀，避免把普通斜杠词当路径。"""
    found: list[str] = []
    for raw in _PATH_RE.findall(str(text or "")):
        candidate = raw.strip("`'\"()[]<>，。；：、")
        if "/" not in candidate and "\\" not in candidate:
            continue
        last = candidate.replace("\\", "/").rsplit("/", 1)[-1]
        suffix = f".{last.rsplit('.', 1)[-1].lower()}" if "." in last else ""
        looks_absolute = candidate.startswith(("./", "../")) or re.match(r"^[A-Za-z]:", candidate)
        if suffix not in _TEXT_SUFFIXES and not looks_absolute:
            continue
        if len(candidate) < 3 or candidate in found:
            continue
        found.append(candidate[:200])
    return found[:_MAX_ITEMS]


async def guardrail_handler(rc: RoleContext) -> RoleResult:
    """护栏（criteria=rules）：禁止项 / 必须项 / 路径白名单，命中即 tripwire。

    与 verify 的分工：verify 管"够不够"，护栏只管"许不许"。所以命中禁止项给 ``block``
    （语义是立刻停手，不是再试一次）；缺必须项给 ``fail``（这是"不够"，可以补）。
    ``config.on_trip == "fail"`` 时把 block 降级为 fail，交给重试链路。
    """
    forbid = _as_list(getattr(rc, "forbid", None) or rc.cfg("forbid", []))
    require = _as_list(rc.cfg("require", []))
    allowed_paths = [
        str(item).replace("\\", "/").strip()
        for item in _as_list(rc.cfg("paths", []))
        if str(item).strip()
    ]
    target_kind = str(rc.cfg("target") or rc.cfg("artifact") or "task")
    on_trip = str(rc.cfg("on_trip", "block") or "block").lower()

    body, error = _read_artifact(rc.run_id, target_kind)
    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"护栏目标工件为空：{target_kind}（{error or '正文为空'}）",
            evidences={"violations": [], "tripped": False},
            details={"reason": "empty_target", "artifact": target_kind},
            blocking=1,
        )

    violations: list[dict[str, Any]] = []
    for item in forbid:
        pattern = _compile(item)
        for number, line in enumerate(body.splitlines(), start=1):
            if pattern.search(line):
                # 同一条禁止项只报第一处：报告要能指位置，不是要刷行数。
                violations.append({
                    "rule": "forbid",
                    "pattern": _pattern_text(item),
                    "line": number,
                    "snippet": line.strip()[:200],
                })
                break

    missing_require: list[dict[str, Any]] = []
    for item in require:
        if not _compile(item).search(body):
            missing_require.append({"rule": "require", "pattern": _pattern_text(item)})

    out_of_scope: list[dict[str, Any]] = []
    if allowed_paths:
        for path in _extract_paths(body):
            normalized = path.replace("\\", "/")
            if not any(normalized.startswith(prefix) for prefix in allowed_paths):
                out_of_scope.append({"rule": "paths", "path": path})

    tripped_count = len(violations) + len(out_of_scope)
    tripped = tripped_count > 0

    evidences = {
        "violations": (violations + out_of_scope)[:_MAX_ITEMS],
        "tripped": tripped,
    }
    metrics = {
        "violations": float(len(violations)),
        "missing_require": float(len(missing_require)),
        "paths_out_of_scope": float(len(out_of_scope)),
    }
    details: dict[str, Any] = {
        "artifact": target_kind,
        "on_trip": on_trip,
        "tripped": tripped,
        "forbid_rules": len(forbid),
        "require_rules": len(require),
        "path_scope": allowed_paths[:_MAX_ITEMS],
        "out_of_scope": out_of_scope[:_MAX_ITEMS],
        "missing_require": missing_require[:_MAX_ITEMS],
        "body_chars": len(body),
    }

    if tripped:
        verdict = "fail" if on_trip == "fail" else "block"
        if verdict == "block":
            summary = f"护栏命中 {tripped_count} 项禁止内容，已短路"
        else:
            summary = f"护栏命中 {tripped_count} 项禁止内容（按 on_trip=fail 降级为不通过）"
        await _log(rc, "warn", summary)
        return RoleResult(
            verdict=verdict,
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=tripped_count,
        )

    if missing_require:
        summary = f"护栏缺少 {len(missing_require)} 项必须内容"
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(missing_require),
        )

    if not forbid and not require and not allowed_paths:
        # 什么都没配的护栏等于没装：让它过，但必须把"这次没拦任何东西"写进证据。
        details["note"] = "未配置 forbid / require / paths，本次未执行任何边界检查"
        await _log(rc, "warn", "护栏未配置任何规则，本次未拦截任何内容")

    summary = (
        f"护栏通过：{len(forbid)} 条禁止项、{len(require)} 条必须项、"
        f"{len(allowed_paths)} 条路径前缀均满足"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )
