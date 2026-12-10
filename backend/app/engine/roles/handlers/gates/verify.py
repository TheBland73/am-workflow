"""verify：结构与验收校验（criteria=ac）。"""

from __future__ import annotations

import re
from typing import Any

from app.config import settings
from app.engine import acceptance
from app.engine.roles.spec import RoleContext, RoleResult
from app.engine.verification import probes, scores

from .evidence_io import _condense, _contains, _first_artifact, _read_artifact, _unique

# ==================== 2. verify：结构与验收校验 ====================

_QUOTED_RE = re.compile(r"[\"'“”‘’「」『』]([^\"'“”‘’「」『』\n]{2,40})[\"'“”‘’「」『』]")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_TRACE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,3}[-_.]?\d+(?:\.\d+)*")
_NUMBER_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")


def _assertion_tokens(title: str) -> tuple[list[str], list[str], list[str]]:
    """从 AC 标题里抽三类可解释断言：（引用短语，编号/字段名，数字）。

    只抽这三类，是因为它们都能被"工件里到底有没有"直接回答；
    语义相似度一律不做——一旦允许"意思差不多"，这条门就退化成模型自评。
    """
    text = str(title or "")
    phrases = [item for item in _QUOTED_RE.findall(text) if item.strip()]
    tokens = _TRACE_TOKEN_RE.findall(text) + _IDENT_RE.findall(text)
    idents = [item for item in tokens if len(item) >= 2]
    numbers = _NUMBER_RE.findall(text)
    return _unique(phrases), _unique(idents), _unique(numbers)


def _schema_fields(value: Any) -> list[str]:
    """把 ``config.schema`` 规范成必填字段名列表。

    兼容四种写法：逗号串、字符串列表、``{"required": [...]}``、``{"properties": {...}}``。
    """
    if not value:
        return []
    if isinstance(value, str):
        raw: list[Any] = re.split(r"[\n,，;；\s]+", value)
    elif isinstance(value, dict):
        required = value.get("required")
        properties = value.get("properties")
        if isinstance(required, (list, tuple)) and required:
            raw = list(required)
        elif isinstance(properties, dict) and properties:
            raw = list(properties.keys())
        else:
            raw = list(value.keys())
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]

    fields: list[str] = []
    for entry in raw:
        item = entry
        if isinstance(item, dict):
            item = item.get("name") or item.get("field") or item.get("key") or ""
        text = str(item or "").strip().strip("\"'`")
        if text and text not in fields:
            fields.append(text)
    return fields


def _probe_enabled() -> str | None:
    """探针模式：off / 非法值 → None（走旧子串判定）；shadow / on 返回模式名。"""
    mode = str(getattr(settings, "verify_probe", "shadow") or "").strip().lower()
    return mode if mode in ("shadow", "on") else None


def _collect_probe(rc: RoleContext) -> dict | None:
    """按清单收判定材料：on 真跑探针，shadow 只读既有 receipt（不拖慢既有链路）。"""
    mode = _probe_enabled()
    if mode is None:
        return None
    manifest, _problems = acceptance.load_manifest(
        acceptance.DEFAULT_TEMPLATE, settings.base_dir)
    if manifest is None:
        return None
    report = probes.collect_report(
        rc.run_id, manifest, base_dir=settings.base_dir, execute=(mode == "on"))
    return {"mode": mode, "report": report, "score": scores.score_report(report["rows"])}


def _probe_result(rc: RoleContext, probe: dict) -> RoleResult:
    """on 模式：三档阈值直接决定 VERIFY 结论（硬门优先，分数只用于分档）。"""
    score = probe["score"]
    rows = [row for row in probe["report"]["rows"] if row.get("required")]
    failed = [row for row in rows if row.get("status") != "passed"]
    details = {
        "mode": probe["mode"],
        "score": score,
        "ac_results": [
            {"ac_id": row.get("ac_id"), "status": row.get("status"),
             "exit_code": row.get("exit_code"), "mapped": row.get("mapped")}
            for row in rows
        ],
    }
    evidences = {"verification": score}
    metrics = {"score_total": float(score["total"]),
               "required_passed": float(score["required_passed"]),
               "required_total": float(score["required_total"])}
    if score["tier"] == scores.TIER_PASS and not score["hard_failed"]:
        return RoleResult(
            verdict="pass",
            summary=f"验收探针通过：{score['required_passed']}/{score['required_total']} 条"
                    f"（{score['total']:.1f} 分，{score['tier']}）",
            evidences=evidences, metrics=metrics, details=details,
        )
    reason = "硬门失败 " + ",".join(score["hard_failed"]) if score["hard_failed"] else "未达到放行线"
    return RoleResult(
        verdict="fail",
        summary=f"验收探针未通过：{reason}（{score['total']:.1f} 分，{score['tier']}）",
        evidences=evidences, metrics=metrics, details=details,
        blocking=max(1, len(failed)),
        targets=[str(row.get("ac_id")) for row in failed if row.get("ac_id")],
    )


async def verify_handler(rc: RoleContext) -> RoleResult:
    """结构与验收校验（criteria=ac）。

    默认 ``AM_VERIFY_PROBE=shadow``：仍按旧子串判定，但把探针分数附在证据里；
    ``on`` 时改用探针退出码 + junit 三态判分；``off`` 完全退回旧行为。
    """
    probe = _collect_probe(rc)
    if probe is not None and probe["mode"] == "on":
        return _probe_result(rc, probe)
    result = await _verify_legacy(rc)
    if probe is not None:
        result.details.setdefault("verification_score", probe["score"])
        result.evidences.setdefault("verification", probe["score"])
    return result


async def _verify_legacy(rc: RoleContext) -> RoleResult:
    """结构与验收校验（criteria=ac）：把 AC 条目逐条对到工件正文上。

    没挂任何 ac 任务时直接失败：空校验会制造"已经验过了"的假象。
    ``require_all`` 为真时任一未命中即 fail；为假时只要有一条命中就算过（缺字段仍记录）。
    """
    ac_tasks = rc.tasks_of("ac")
    if not ac_tasks:
        return RoleResult(
            verdict="fail",
            summary="没有可校验的验收条目（空校验按失败处理）",
            evidences={"ac_results": [], "passed": 0, "failed": 0},
            details={"reason": "empty_ac", "slots": {key: len(rows) for key, rows in rc.slots.items()}},
            blocking=1,
        )

    configured = str(rc.cfg("artifact") or "")
    if configured:
        # 配了工件就认它：类型写错当场报出来，不许悄悄退回 task 工件糊弄过去。
        body, error = _read_artifact(rc.run_id, configured)
        if error:
            return RoleResult(
                verdict="fail",
                summary=f"工件类型不可用：{configured}（{error}）",
                evidences={"ac_results": [], "passed": 0, "failed": 0},
                details={"reason": "bad_artifact_config", "artifact": configured},
                blocking=1,
            )
        kind = configured
        if not body.strip():
            kind, body, error = _first_artifact(
                rc.run_id, [item for item in ("task", "design") if item != configured]
            )
    else:
        kind, body, error = _first_artifact(rc.run_id, ["task", "design"])

    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"目标工件为空，无法校验：{error or '工件正文为空'}",
            evidences={"ac_results": [], "passed": 0, "failed": 0},
            details={"reason": "empty_artifact", "artifact": configured or "task"},
            blocking=1,
        )

    schema_fields = _schema_fields(rc.cfg("schema", []))
    missing_fields = [field for field in schema_fields if not _contains(body, field)]
    require_all = bool(rc.cfg("require_all", True))
    condensed_body = _condense(body)

    results: list[dict[str, Any]] = []
    passed_count = 0
    targets: list[str] = []
    for task in ac_tasks:
        uid = str(task.get("task_uid") or "")
        title = str(task.get("title") or "").strip()
        phrases, idents, numbers = _assertion_tokens(title)
        needles = _unique(phrases + idents + numbers)
        missing: list[str] = []
        if needles:
            missing = [needle for needle in needles if not _contains(body, needle)]
            checked = needles[:12]
        else:
            # 抽不出断言时退回整句比对：命中即通过，否则按"无法核对"记失败。
            sentence = _condense(title)
            hit = bool(sentence) and sentence in condensed_body
            missing = [] if hit else [sentence or "<标题里没有可核对的断言>"]
            checked = [sentence] if sentence else []

        ok = not missing
        if ok:
            passed_count += 1
        elif uid:
            targets.append(uid)
        results.append({
            "task_uid": uid,
            "title": title,
            "status": "pass" if ok else "fail",
            "checked": checked,
            "missing": missing[:12],
        })

    total = len(results)
    failed_count = total - passed_count
    ok = failed_count == 0 and not missing_fields if require_all else passed_count >= 1

    evidences = {"ac_results": results, "passed": passed_count, "failed": failed_count}
    metrics = {
        "ac_total": float(total),
        "ac_passed": float(passed_count),
        "schema_missing": float(len(missing_fields)),
    }
    details: dict[str, Any] = {
        "artifact": kind,
        "require_all": require_all,
        "schema_fields": schema_fields,
        "schema_missing": missing_fields,
        "artifact_chars": len(body),
    }

    if ok:
        summary = f"验收校验通过：{passed_count}/{total} 条命中（工件 {kind}）"
        if missing_fields:
            details["note"] = "require_all=false：缺字段只记录，不作为拦截条件"
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    blocking = failed_count + len(missing_fields)
    summary = f"验收校验未通过：{failed_count}/{total} 条未命中"
    if missing_fields:
        summary += f"，缺必填字段 {len(missing_fields)} 个"
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=max(1, blocking),
        targets=targets,
    )
