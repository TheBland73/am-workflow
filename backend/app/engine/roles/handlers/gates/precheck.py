"""pre_qa_selfcheck：预检自检（criteria=ac，纯确定性）。"""

from __future__ import annotations

import re
from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

from .evidence_io import _MAX_ITEMS, _as_list, _first_artifact, _number_gaps, _trace_ids

# ==================== 6. pre_qa_selfcheck：预检自检 ====================

_EMPTY_IMPL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TODO", re.compile(r"\bTODO\b")),
    ("pass  #", re.compile(r"\bpass\s+#")),
    ("NotImplementedError", re.compile(r"\bNotImplementedError\b")),
    ("<placeholder>", re.compile(r"<\s*placeholder\s*>", re.I)),
)


def _empty_impl_hits(text: str) -> list[dict[str, Any]]:
    """空实现痕迹：写到一半的工件比没写更危险，因为它看起来是完整的。"""
    hits: list[dict[str, Any]] = []
    for label, pattern in _EMPTY_IMPL_PATTERNS:
        for number, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                # 每类只报第一处，够定位就行。
                hits.append({"pattern": label, "line": number, "snippet": line.strip()[:160]})
                break
    return hits


async def pre_qa_selfcheck_handler(rc: RoleContext) -> RoleResult:
    """预检自检（criteria=ac，纯确定性）：便宜的门先拦，绝不调模型。

    四类检查：①必需章节/关键词 ②编号连续性 ③空实现痕迹 ④正文过短。
    分级取舍：四类问题都只记 warning，不单独拦截；只有「空实现痕迹」与「编号跳号」
    会让本节点不通过——前者说明工件没写完，后者说明条目被删过，两者都会让下游读到
    假的完整度。缺章节、正文过短只写进 details，交给评审，不在这里拦。
    """
    candidates = [item for item in dict.fromkeys(
        [str(rc.cfg("artifact") or ""), "task", "design"]
    ) if item]
    kind, body, error = _first_artifact(rc.run_id, candidates)
    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"预检目标工件为空：{error or '工件正文为空'}",
            evidences={"checked": [], "missing": ["目标工件为空"]},
            details={"reason": "empty_target", "candidates": candidates},
            blocking=1,
        )

    rules = [str(item).strip() for item in _as_list(rc.cfg("rules", [])) if str(item).strip()]
    if not rules:
        rules = ["验收", "测试"]

    missing_sections = [keyword for keyword in rules if keyword not in body]
    gaps = _number_gaps(_trace_ids(body))
    empty_hits = _empty_impl_hits(body)
    chars = len(re.sub(r"\s+", "", body))
    too_short = chars < 200

    hard = len(gaps) + len(empty_hits)
    warnings = len(missing_sections) + (1 if too_short else 0)

    checks = [
        {
            "name": "required_sections",
            "label": "必需章节/关键词",
            "status": "warn" if missing_sections else "ok",
            "detail": (
                "缺：" + "、".join(missing_sections) if missing_sections
                else f"{len(rules)} 个关键词齐全"
            ),
        },
        {
            "name": "numbering",
            "label": "编号连续性",
            "status": "error" if gaps else "ok",
            "detail": (
                "；".join(f"{gap['scope']} 从 {gap['from']} 跳到 {gap['to']}" for gap in gaps[:8])
                if gaps else "未发现跳号"
            ),
        },
        {
            "name": "empty_impl",
            "label": "空实现痕迹",
            "status": "error" if empty_hits else "ok",
            "detail": (
                "；".join(f"{hit['pattern']}（第 {hit['line']} 行）" for hit in empty_hits)
                if empty_hits else "未发现空实现"
            ),
        },
        {
            "name": "length",
            "label": "正文长度",
            "status": "warn" if too_short else "ok",
            "detail": f"{chars} 字" + ("（过短）" if too_short else ""),
        },
    ]

    missing: list[str] = list(missing_sections)
    missing.extend(
        f"编号跳号 {gap['scope']} {gap['from']}→{gap['to']}" for gap in gaps[:_MAX_ITEMS]
    )
    missing.extend(f"空实现 {hit['pattern']}（第 {hit['line']} 行）" for hit in empty_hits)
    if too_short:
        missing.append(f"正文过短（{chars} 字）")

    evidences = {
        "checked": [check["name"] for check in checks],
        "missing": missing[:_MAX_ITEMS],
    }
    details = {
        "artifact": kind,
        "rules": rules,
        "checks": checks,
        "gaps": gaps[:_MAX_ITEMS],
        "empty_impl": empty_hits,
        "text_chars": chars,
        "warnings": warnings,
    }
    metrics = {
        "text_chars": float(chars),
        "gaps": float(len(gaps)),
        "empty_impl": float(len(empty_hits)),
        "warnings": float(warnings),
    }

    if hard:
        summary = (
            f"预检未通过：编号跳号 {len(gaps)} 处、空实现痕迹 {len(empty_hits)} 处"
            f"（工件 {kind}）"
        )
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=hard,
        )

    summary = f"预检通过：{len(checks)} 项检查，{warnings} 条警告（工件 {kind}）"
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )
