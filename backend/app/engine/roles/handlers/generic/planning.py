"""想法到设计：采集、规划、需求与设计撰写。"""

from __future__ import annotations

import re

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_clone import (
    _artifact_version,
    _doc_agent,
)


async def intake_handler(rc: RoleContext) -> RoleResult:
    """把一句话想法整理成结构化变更单。判据：五个字段是否都在（schema）。"""
    instruction = (
        "把输入整理成结构化变更单，必须包含以下小节：背景、目标、非目标、约束、成功标准、影响面。"
        "不要做技术选型，不要写实现方案；把不确定的点列成待澄清问题。"
    )
    data, failed = await _doc_agent(rc, "idea", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "idea")
    required = ("背景", "目标", "非目标", "约束", "成功标准")
    missing = [word for word in required if word not in body]
    core_missing = [word for word in ("背景", "目标") if word in missing]
    verdict = "fail" if core_missing or len(missing) >= 3 else "pass"
    summary = (
        f"变更单已生成（v{_artifact_version(data)}，{len(body)} 字）"
        if verdict == "pass"
        else f"变更单缺少关键字段：{'、'.join(missing)}"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={
            "change_request": {
                "artifact": "idea",
                "version": _artifact_version(data),
                "sections": list(required),
                "missing": missing,
            }
        },
        metrics={"body_chars": len(body)},
        details={"missing": missing},
        blocking=1 if verdict == "fail" else 0,
    )

async def planner_handler(rc: RoleContext) -> RoleResult:
    """建设方案。判据：至少两个可比较的选项 + 取舍说明，只给一个方案视为不完整。"""
    instruction = (
        "基于输入写出建设方案：至少两个可比较的选项（各自的成本、风险、影响面），"
        "明确说明被否选项与否决理由，最后给出推荐与主要风险。不要写实现细节。"
    )
    data, failed = await _doc_agent(rc, "proposal", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "proposal")
    options = set(re.findall(r"方案\s*[一二三四ABC1-4]|选项\s*[一二三四1-4]|##+\s*方案", body))
    has_tradeoff = any(word in body for word in ("取舍", "否决", "不选", "放弃"))
    verdict = "pass" if len(options) >= 2 and has_tradeoff else "fail"
    if verdict == "fail":
        reason = "只给出了一个方案" if len(options) < 2 else "没有说明取舍与否决理由"
        summary = f"建设方案不完整：{reason}"
    else:
        summary = f"建设方案已生成（v{_artifact_version(data)}，{len(options)} 个选项）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"proposal": {"artifact": "proposal", "version": _artifact_version(data),
                                "options": sorted(options), "has_tradeoff": has_tradeoff}},
        metrics={"option_count": float(len(options))},
        blocking=1 if verdict == "fail" else 0,
    )

async def requirement_writer_handler(rc: RoleContext) -> RoleResult:
    """需求规格。判据：每条需求有编号 + 有验收标准（trace/schema）。"""
    instruction = (
        "把方案固化成需求：每条需求一个编号（R1、R2…），用 EARS 句式（当…时，系统应当…），"
        "并为每条需求写出 Given/When/Then 验收标准。没有验收标准的需求不要写进来。"
    )
    data, failed = await _doc_agent(rc, "requirement", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "requirement")
    ids = support.trace_ids(body).get("R", [])
    has_ac = any(word in body for word in ("验收", "Given", "AC"))
    verdict = "pass" if ids and has_ac else "fail"
    if not ids:
        summary = "需求缺少编号，无法被设计与任务引用"
    elif not has_ac:
        summary = "需求没有验收标准，不许进设计阶段"
    else:
        summary = f"需求已生成（v{_artifact_version(data)}，{len(ids)} 条编号需求）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"requirement": {"artifact": "requirement", "version": _artifact_version(data),
                                   "has_ac": has_ac},
                   "requirement_ids": ids},
        metrics={"requirement_count": float(len(ids))},
        blocking=1 if verdict == "fail" else 0,
    )

async def design_writer_handler(rc: RoleContext) -> RoleResult:
    """设计规格。判据：章节必须编号（否则任务无法引用 design-section）。"""
    instruction = (
        "把需求落成设计：每个章节用数字编号（如 ## 3.1 xxx），写清接口、数据、异常与回滚方式，"
        "并在每章开头标注它实现的编号需求（如 R1）。任务会引用这些章节号。"
    )
    data, failed = await _doc_agent(rc, "design", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "design")
    sections = support.headings(body)
    verdict = "pass" if sections else "fail"
    summary = (
        f"设计规格已生成（v{_artifact_version(data)}，{len(sections)} 个编号章节）"
        if verdict == "pass"
        else "设计规格没有编号章节，任务无法引用，视为不完整"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"design": {"artifact": "design", "version": _artifact_version(data)},
                   "design_sections": sections},
        metrics={"section_count": float(len(sections))},
        blocking=1 if verdict == "fail" else 0,
    )
