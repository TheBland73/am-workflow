"""spec_integrity_guard 与 traceability_check：入口/出口两侧的规格追溯（criteria=trace）。"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .common import _MAX_ITEMS, _log, _read_artifact, _trace_ids, _unique

# ==================== 7. spec_integrity_guard：规格完整性 ====================

_R_ID_RE = re.compile(r"(?<![A-Za-z0-9])R[-_.]?(\d+(?:\.\d+)*)")
_SECTION_REF_RE = re.compile(r"design[-_ ]?section\s*[:：]\s*([0-9][0-9.]*)", re.I)
_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])T[-_.]?(\d+(?:\.\d+)*)")
# 验收提示词：要么是 Gherkin 三连，要么「验收」带标签/冒号/标题的形态。
# 特意不认"正文里随便提到验收两个字"——「这里没有验收」不该算已写验收。
_AC_HINT_RE = re.compile(
    r"(?i)(?<![a-z])(given|when|then)(?![a-z])"
    r"|验收\s*[:：]"
    r"|验收(?:标准|条件|条目|要点|场景|用例|范围)"
    r"|acceptance[\s_-]*criteria"
    r"|(?<![a-z])ac[-_.]?\d"
)


def _has_ac_hint(chunk: str) -> bool:
    """需求片段里是否写了验收：三连/标签命中，或「验收」作为标题/列表项出现。"""
    text = str(chunk or "")
    if _AC_HINT_RE.search(text):
        return True
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") and "验收" in stripped:
            return True
        if re.match(r"^[-*+]\s*验收", stripped):
            return True
    return False


def _requirement_blocks(text: str) -> dict[str, str]:
    """把需求正文按 R 编号切块：每个编号从首次出现到下一个新编号之前。"""
    blocks: dict[str, str] = {}
    matches = list(_R_ID_RE.finditer(str(text or "")))
    for index, match in enumerate(matches):
        ident = f"R{match.group(1)}"
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[ident] = blocks.get(ident, "") + str(text)[match.start():end]
    return blocks


def _section_number(value: Any) -> str:
    """从 design_section 里抽章节号：``3.1 接口设计`` → ``3.1``。"""
    match = re.match(r"\s*(\d+(?:\.\d+)*)", str(value or ""))
    return match.group(1) if match else ""


def _task_section_refs(rows: Iterable[dict], task_text: str) -> list[dict[str, Any]]:
    """收集任务对设计章节的引用：任务行的 design_section + 任务工件里的 ``design-section:``。

    任务行是权威来源，任务工件是补充：同一 (任务, 章节) 只报一次，否则一处断链会在
    行与工件里各报一遍，blocking 数字虚高。
    """
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    row_sections: set[str] = set()
    for row in rows:
        uid = str(row.get("task_uid") or "")
        section = _section_number(row.get("design_section"))
        if section:
            row_sections.add(section)
            if (uid, section) not in seen:
                seen.add((uid, section))
                refs.append({"task_uid": uid, "section": section, "source": "task_row"})
    for number, line in enumerate(str(task_text or "").splitlines(), start=1):
        uid_match = _TASK_ID_RE.search(line)
        uid = f"T{uid_match.group(1)}" if uid_match else ""
        for match in _SECTION_REF_RE.finditer(line):
            section = match.group(1).rstrip(".")
            if not section or (uid, section) in seen:
                continue
            if not uid and section in row_sections:
                # 行里已经声明过这个章节，工件里再写一遍不构成新引用。
                continue
            seen.add((uid, section))
            refs.append({
                "task_uid": uid,
                "section": section,
                "source": "task_artifact",
                "line": number,
            })
    return refs


async def spec_integrity_guard_handler(rc: RoleContext) -> RoleResult:
    """规格完整性守卫（criteria=trace）：开跑前确认规格自洽，断链就不许开工。

    三类断链各算一条 blocking：
    ① 需求没写验收标准（找不到 Given/When/Then 或「验收」）；
    ② 设计引用了不存在的需求编号（幽灵引用）；
    ③ 任务引用的设计章节在设计标题里找不到（断链）。
    外加 ``require_task_link``：任务完全没引用设计章节也算断链。
    只判断"有没有对上"，不判断"内容对不对"——质量留给评审。
    """
    requirement, req_error = _read_artifact(rc.run_id, "requirement")
    design, design_error = _read_artifact(rc.run_id, "design")

    missing: list[str] = []
    if not requirement.strip():
        missing.append(f"requirement（{req_error or '正文为空'}）")
    if not design.strip():
        missing.append(f"design（{design_error or '正文为空'}）")
    if missing:
        return RoleResult(
            verdict="fail",
            summary="缺少工件：" + "、".join(missing),
            evidences={"spec_fingerprint": "", "broken_links": [], "declared_sections": []},
            details={
                "reason": "missing_artifact",
                "missing": [item.split("（")[0] for item in missing],
            },
            blocking=len(missing),
        )

    task_text, _task_error = _read_artifact(rc.run_id, "task")
    rows = rc.tasks or support.task_rows(rc.run_id)
    require_ac = bool(rc.cfg("require_ac", True))
    require_design_link = bool(rc.cfg("require_design_link", True))
    require_task_link = bool(rc.cfg("require_task_link", True))

    req_ids = _trace_ids(requirement, ("R",)).get("R", [])
    design_ids = _trace_ids(design, ("R",)).get("R", [])
    sections = support.headings(design)
    section_refs = _task_section_refs(rows, task_text)

    broken: list[dict[str, Any]] = []

    # ① 需求 ↔ 验收：每条需求附近必须有 AC，否则下游拿不到"怎样算做完"。
    if require_ac:
        if not req_ids:
            broken.append({
                "code": "requirement_ids_missing",
                "severity": "blocking",
                "message": "需求正文里没有任何 R 编号，无法建立追溯链",
            })
        for ident, chunk in _requirement_blocks(requirement).items():
            if not _has_ac_hint(chunk):
                broken.append({
                    "code": "requirement_without_ac",
                    "severity": "blocking",
                    "ref": ident,
                    "message": f"需求 {ident} 没有 Given/When/Then 或验收标准",
                })

    # ② 设计 ↔ 需求：引用了不存在的需求编号就是幽灵引用。
    if require_design_link:
        req_set = set(req_ids)
        for ident in design_ids:
            if ident not in req_set:
                broken.append({
                    "code": "design_ghost_requirement",
                    "severity": "blocking",
                    "ref": ident,
                    "message": f"设计引用了不存在的需求 {ident}",
                })

    # ③ 任务 ↔ 设计：章节号必须能在设计标题里找到。
    known_sections = set(sections)
    if section_refs and not known_sections:
        broken.append({
            "code": "design_headings_missing",
            "severity": "blocking",
            "message": "设计中没有任何编号标题，任务的 design-section 无从对上",
        })
    for ref in section_refs:
        if known_sections and ref["section"] not in known_sections:
            broken.append({
                "code": "task_section_missing",
                "severity": "blocking",
                "task_uid": ref["task_uid"],
                "ref": ref["section"],
                "source": ref["source"],
                "message": (
                    f"任务 {ref['task_uid'] or '（未署名）'} 引用的设计章节 "
                    f"{ref['section']} 不存在"
                ),
            })

    # ④ 任务必须能指回设计章节，否则它就是一个没有来源的孤立任务。
    if require_task_link:
        referenced = {ref["task_uid"] for ref in section_refs if ref["task_uid"]}
        for row in rows:
            uid = str(row.get("task_uid") or "")
            if uid and uid not in referenced:
                broken.append({
                    "code": "task_without_section",
                    "severity": "blocking",
                    "task_uid": uid,
                    "message": f"任务 {uid} 没有引用任何设计章节",
                })

    fingerprint = support.spec_fingerprint(requirement + "\n" + design)
    targets = _unique(
        [str(item.get("task_uid")) for item in broken if item.get("task_uid")]
    )
    evidences = {
        "spec_fingerprint": fingerprint,
        "broken_links": broken[:_MAX_ITEMS],
        "declared_sections": sections[:_MAX_ITEMS],
    }
    metrics = {
        "requirements": float(len(req_ids)),
        "sections": float(len(sections)),
        "tasks": float(len(rows)),
        "broken_links": float(len(broken)),
    }
    details: dict[str, Any] = {
        "requirement_ids": req_ids[:_MAX_ITEMS],
        "design_requirement_refs": design_ids[:_MAX_ITEMS],
        "task_section_refs": section_refs[:_MAX_ITEMS],
        "task_count": len(rows),
        "checks": {
            "require_ac": require_ac,
            "require_design_link": require_design_link,
            "require_task_link": require_task_link,
        },
    }

    if broken:
        codes = _unique([str(item.get("code")) for item in broken])
        summary = f"规格断链 {len(broken)} 处（{'、'.join(codes[:4])}），不允许开工"
        await _log(rc, "error", summary)
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(broken),
            targets=targets,
        )

    summary = (
        f"规格自洽：{len(req_ids)} 条需求有验收、{len(design_ids)} 处设计引用有效、"
        f"{len(section_refs)} 处任务章节引用均能对上"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 8. traceability_check：出口侧可追溯 ====================


def _cases(value: Any) -> list[Any]:
    """把 test_cases_json 规范成列表：空值、``[]``、字符串化 JSON 都算"没有用例"。"""
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text in ("[]", "null", "None"):
            return []
        try:
            parsed = json.loads(text)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


_FALSE_WORDS = frozenset({"", "0", "false", "no", "off", "none", "null"})


def _as_bool(value: Any, default: bool = True) -> bool:
    """配置布尔化：``rc.cfg`` 不做类型转换，字符串 "false" 用 bool() 会变成 True。

    与 ``roles/handlers/control/values.py:25 _truthy`` 保持同一套假值，
    只是这里需要显式默认值（配置缺省时按调用点语义决定）。
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() not in _FALSE_WORDS


async def traceability_check_handler(rc: RoleContext) -> RoleResult:
    """可追溯校验（criteria=trace，出口侧）：需求 ↔ 设计 ↔ 任务 ↔ 测试是否闭合。

    三类问题：孤立任务（没有 design-section）、孤儿需求（没有任何设计章节引用）、
    无测试用例的任务。``strict`` 为真时任一非空即不通过；否则只把覆盖率写进 details。
    """
    requirement, req_error = _read_artifact(rc.run_id, "requirement")
    design, design_error = _read_artifact(rc.run_id, "design")

    missing: list[str] = []
    if not requirement.strip():
        missing.append(f"requirement（{req_error or '正文为空'}）")
    if not design.strip():
        missing.append(f"design（{design_error or '正文为空'}）")
    if missing:
        return RoleResult(
            verdict="fail",
            summary="缺少工件：" + "、".join(missing) + "，无法计算覆盖率",
            evidences={"broken_links": [], "coverage": {}},
            details={"reason": "missing_artifact",
                     "missing": [item.split("（")[0] for item in missing]},
            blocking=len(missing),
        )

    task_text, _task_error = _read_artifact(rc.run_id, "task")
    rows = rc.tasks or support.task_rows(rc.run_id)
    strict = _as_bool(rc.cfg("strict", True))

    req_ids = _trace_ids(requirement, ("R",)).get("R", [])
    design_ids = set(_trace_ids(design, ("R",)).get("R", []))
    orphan_requirements = [ident for ident in req_ids if ident not in design_ids]

    refs = _task_section_refs(rows, task_text)
    linked = {ref["task_uid"] for ref in refs if ref["task_uid"]}

    isolated: list[str] = []
    untested: list[str] = []
    cases_total = 0
    uids: list[str] = []
    for row in rows:
        uid = str(row.get("task_uid") or "")
        if not uid:
            continue
        uids.append(uid)
        cases = _cases(row.get("test_cases_json"))
        cases_total += len(cases)
        if uid not in linked:
            isolated.append(uid)
        if not cases:
            untested.append(uid)

    notes: list[str] = []
    if not rows and str(task_text or "").strip() and not refs:
        notes.append("任务工件里没有任何 design-section 引用")
        isolated.append("task 工件（未解析出 design-section）")

    broken: list[dict[str, Any]] = []
    broken.extend(
        {"code": "orphan_requirement", "ref": ident,
         "message": f"需求 {ident} 没有被任何设计章节引用"}
        for ident in orphan_requirements
    )
    broken.extend(
        {"code": "isolated_task", "task_uid": uid,
         "message": f"任务 {uid} 没有 design-section，来源不明"}
        for uid in isolated
    )
    broken.extend(
        {"code": "task_without_test", "task_uid": uid,
         "message": f"任务 {uid} 没有测试用例"}
        for uid in untested
    )

    task_total = len(uids)
    linked_total = task_total - len([uid for uid in isolated if uid in uids])
    tested_total = task_total - len([uid for uid in untested if uid in uids])

    def _rate(part: int, whole: int) -> float:
        return round(part / whole, 4) if whole else 0.0

    coverage = {
        "requirements": len(req_ids),
        "requirements_covered": len(req_ids) - len(orphan_requirements),
        "design_requirement_refs": len(design_ids),
        "tasks": task_total,
        "tasks_linked": linked_total,
        "tasks_tested": tested_total,
        "test_cases": cases_total,
        "orphan_requirements": orphan_requirements[:_MAX_ITEMS],
        "isolated_tasks": isolated[:_MAX_ITEMS],
        "untested_tasks": untested[:_MAX_ITEMS],
        "counts": {
            "orphan_requirements": len(orphan_requirements),
            "isolated_tasks": len(isolated),
            "untested_tasks": len(untested),
        },
    }
    if notes:
        coverage["notes"] = notes

    evidences = {"broken_links": broken[:_MAX_ITEMS], "coverage": coverage}
    metrics = {
        "requirement_coverage": _rate(len(req_ids) - len(orphan_requirements), len(req_ids)),
        "task_link_coverage": _rate(linked_total, task_total),
        "task_test_coverage": _rate(tested_total, task_total),
        "problems": float(len(broken)),
    }
    details: dict[str, Any] = {
        "strict": strict,
        "coverage": coverage,
        "task_section_refs": refs[:_MAX_ITEMS],
    }

    if broken and strict:
        summary = (
            f"可追溯校验未通过：孤儿需求 {len(orphan_requirements)} 条、"
            f"孤立任务 {len(isolated)} 个、无用例任务 {len(untested)} 个"
        )
        await _log(rc, "warn", summary)
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(broken),
            # 返工目标按任务原始顺序给出，便于人工按清单从上往下过。
            targets=[uid for uid in uids if uid in set(isolated) | set(untested)],
        )

    if broken:
        details["note"] = "strict=false：覆盖率缺口只记录，不拦截"
        summary = f"可追溯校验完成（strict=false）：记录 {len(broken)} 处覆盖缺口"
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    summary = (
        f"可追溯校验通过：{len(req_ids)} 条需求全部被设计覆盖，"
        f"{task_total} 个任务均有章节来源与测试用例"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )
