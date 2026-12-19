#!/usr/bin/env python3
"""#43c 验收：evaluation-report（D-098 非实现方独立编写）。

仅经包根公开 API ``se.evaluation``（stdlib 之外不导入任何其它模块，尤其不导入
``se.evaluation._internal``）校验 spec-evaluation §3.5、§4.1–4.13、§6.6、§8.1–8.4、
§10.1、§11.1 E19/E20 与 DESIGN §8.4.1：

- 公开导出 ``EvaluationReportError(ValueError)`` 与固定签名
  ``render_evaluation_report(request, reviews, decision, *, tech_failures=(),
  human_decisions=(), budget_adjustments=()) -> str``；
- 通过、退回修改、等待人工决定三种结论，首次评价与返工后评价（含 resolved /
  unresolved / withdrawn 旧问题复核、作者 disputed / needs_human / fixed 回应、
  人工决定与技术失败引用）均使用固定模板 ``se.evaluation.report.v1``；
- 固定 YAML 头、一级标题、八节二级标题、九个固定三级小节、固定表格列/行、
  固定字段标签、排序、空值与不适用写法、固定中文用词映射；
- 相同输入重复渲染逐字节一致、输入不被 mutate、reviews 支持 list 或 seat→review
  mapping 且顺序无关、renderer 纯函数不写文件；
- E20：缺字段、错误 schema_version、模板版本不一致、goal/plan/proposal 哈希
  不一致、评审数量/席位/绑定不一致、决定绑定/枚举/预算不合法、非 mapping 输入
  等均 raise ``EvaluationReportError`` 且错误消息非空并指出缺失或不匹配。

基线未实现时缺少公开导出会被转成 ``AssertionError("#43c 未实现：...")``，
不会泄漏 ``AttributeError``。
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import se.evaluation as evaluation  # noqa: E402
except (ImportError, ModuleNotFoundError) as exc:
    raise AssertionError(f"#43c 未实现：se.evaluation 缺少（导入失败：{exc}）") from None

REQUIRED_EXPORTS = ("EvaluationReportError", "render_evaluation_report")
SEAT_ORDER = ("requirement", "feasibility", "delivery")
SEAT_INDEX = {seat: index for index, seat in enumerate(SEAT_ORDER)}
SEAT_LABELS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
H2_HEADINGS = [
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
]
H3_HEADINGS = [
    "### 3.1 尚未解决的必须修改项",
    "### 3.2 建议项",
    "### 5.1 需求与范围",
    "### 5.2 技术可行性与风险",
    "### 5.3 交付与验证",
    "### 6.1 旧问题复核",
    "### 6.2 本轮新发现的问题",
    "### 6.3 作者异议与评审回应",
    "### 6.4 修改次数",
]
SECTION1_LABELS = [
    "运行编号",
    "评价编号",
    "评价周期",
    "轮次",
    "方案名称与修订",
    "方案内容哈希",
    "目标快照版本",
    "评价计划与规则版本",
    "需求与范围评审",
    "技术可行性与风险评审",
    "交付与验证评审",
    "本报告模板版本",
]
SECTION2_LABELS = ["自动结论", "触发原因", "下一步", "决定编号"]
SECTION8_LABELS = [
    "本轮请求",
    "需求与范围评审",
    "技术可行性与风险评审",
    "交付与验证评审",
    "自动决定",
    "修改要求",
    "作者回应",
    "人工决定",
    "相关调用记录",
]
SECTION34_HEADERS = {
    "3.1": ["问题编号", "提出席位", "问题", "依据", "要求怎样修改", "当前状态"],
    "3.2": ["问题编号", "提出席位", "问题", "依据", "建议怎样考虑", "当前状态"],
}
SECTION61_HEADER = ["旧问题编号", "本轮复核结果", "是否关闭", "原评审席位的说明"]
SECTION64_LABELS = ["周期内已进行的方案修改", "默认上限", "剩余", "人工追加或调整"]
SECTION7_LABELS = [
    "规则用到的输入",
    "规则程序版本",
    "触发结论的规则",
    "技术失败",
    "证据不足",
    "作者未回应或材料未到",
]
SECTION4_LABELS = [
    "要决定什么。",
    "为什么需要人决定。",
    "可选处理。",
    "自动评价已经确定的结论。",
    "如果接受风险，要留下什么条件。",
]
FINDING_FIELD_LABELS = [
    "类型",
    "问题种类",
    "方案位置",
    "观察与问题",
    "依据",
    "为什么是问题",
    "缺少的材料",
    "要求怎样修改",
    "对应目标或规则",
    "当前状态",
    "关联的旧问题",
]
OUTCOME_DISPLAY = {
    "pass": "通过",
    "revise": "退回修改",
    "needs_human": "等待人工决定",
}
STATUS_DISPLAY = {
    "open": ("待处理", "未解决"),
    "resolved": ("已解决",),
    "withdrawn": ("撤回",),
    "waived": ("已豁免",),
}
RESOLUTION_DISPLAY = {
    "resolved": "已解决",
    "unresolved": "仍未解决",
    "withdrawn": "撤回",
    "waived": "已豁免",
}
PROPOSAL_TEXTS = {
    1: "# 建设方案\n\n## Context\n\n离线同步方案第一版。\n",
    2: "# 建设方案\n\n## Context\n\n离线同步方案第二版，补充冲突判定规则与恢复场景。\n",
    3: "# 建设方案\n\n## Context\n\n离线同步方案第三版，补充冲突判定规则、恢复场景与验收清单。\n",
}
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
HASH_RE = re.compile(r"sha256:[0-9a-f]{64}")
FINDING_ID_RE = re.compile(r"eval-\d{4}/(?:requirement|feasibility|delivery)/F\d{2,}")


def _ok(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(f"#43c {message}")


def _text_hash(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _version(value: Any) -> str:
    return _canonical_hash(value).split(":", 1)[1][:8]


def _proposal_hash(revision_no: int) -> str:
    return _text_hash(PROPOSAL_TEXTS[revision_no])


def _require_api(api: Any) -> None:
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(api, name)]
    if missing:
        raise AssertionError(f"#43c 未实现：se.evaluation 缺少公开导出：{', '.join(missing)}")
    _ok(getattr(api, "__name__", None) == "se.evaluation", "导入对象必须是包根 se.evaluation")
    _ok(hasattr(api, "__all__"), "se.evaluation 必须显式定义 __all__")
    all_names = api.__all__
    _ok(
        isinstance(all_names, (list, tuple)) and all(isinstance(name, str) for name in all_names),
        "__all__ 必须是字符串列表或元组",
    )
    missing_public = [name for name in REQUIRED_EXPORTS if name not in all_names]
    if missing_public:
        raise AssertionError(f"#43c 未实现：__all__ 缺少公开导出：{', '.join(missing_public)}")
    error_type = getattr(api, "EvaluationReportError")
    _ok(isinstance(error_type, type), "EvaluationReportError 必须是异常类")
    _ok(
        issubclass(error_type, ValueError),
        "EvaluationReportError 必须是 ValueError 的子类",
    )
    _ok(
        callable(getattr(api, "render_evaluation_report")),
        "#43c 未实现：se.evaluation.render_evaluation_report 不可调用",
    )


def _check_signature(api: Any) -> None:
    sig = inspect.signature(api.render_evaluation_report)
    params = list(sig.parameters.values())
    expected_names = [
        "request",
        "reviews",
        "decision",
        "tech_failures",
        "human_decisions",
        "budget_adjustments",
    ]
    _ok(
        [param.name for param in params] == expected_names,
        f"render_evaluation_report 参数名/顺序应为 {expected_names}，实际 {[p.name for p in params]}",
    )
    for param in params[:3]:
        _ok(
            param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD,
            f"参数 {param.name} 必须是 positional-or-keyword",
        )
        _ok(
            param.default is inspect.Parameter.empty,
            f"参数 {param.name} 不能有默认值",
        )
    for param in params[3:]:
        _ok(
            param.kind is inspect.Parameter.KEYWORD_ONLY,
            f"参数 {param.name} 必须是 keyword-only",
        )
        _ok(
            param.default == (),
            f"参数 {param.name} 默认值必须为 ()，实际 {param.default!r}",
        )


def _goal() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.goal.v1",
        "goal_id": "goal-0001",
        "idea": "构建离线可用的知识库同步工具",
        "confirmed_goals": [
            {"id": "G-01", "statement": "离线修改可合并"},
            {"id": "G-02", "statement": "冲突可追溯"},
        ],
        "scope": {"in": ["桌面端同步"], "out": ["移动端"]},
        "constraints": [{"id": "CON-01", "statement": "必须在离线环境可用"}],
        "decision_criteria": [{"id": "DC-01", "statement": "冲突可恢复"}],
        "acceptance_expectations": [{"id": "AE-01", "statement": "断网恢复后仅一条结果"}],
        "clarifications": [
            {"question": "最大离线时长？", "decision": "7 天", "source": "用户确认"}
        ],
        "open_questions": [
            {
                "question": "是否支持多人？",
                "positions": "支持/不支持",
                "default_choice": "不支持",
                "recheck_trigger": "出现多人需求",
                "rechecker": "requirements",
            }
        ],
    }


def _plan_ref(api: Any, max_revisions: int = 2) -> dict[str, Any]:
    plan = api.default_evaluation_plan(max_revisions)
    return {
        "plan_id": plan["plan_id"],
        "policy_version": plan["policy_version"],
        "content_hash": _canonical_hash(plan),
    }


def _finding(
    *,
    evaluation_id: str = "eval-0001",
    seat: str = "feasibility",
    number: int = 1,
    severity: str = "blocking",
    kind: str = "fixable",
    category: str | None = None,
    revision_no: int = 1,
    status: str = "open",
    claim: str | None = None,
    evidence: list[dict[str, str]] | None = None,
    rationale: str | None = None,
    missing_material: str | None = None,
    required_change: str | None = None,
    affected_goal_or_rule: str = "DC-01",
    target: dict[str, str] | None = None,
) -> dict[str, Any]:
    revision_id = f"proposal-0001-r{revision_no}"
    if category is None:
        category = "clarity" if severity == "advisory" else "missing_verification"
    if missing_material is None:
        missing_material = "缺少相关材料" if category.startswith("missing_") else ""
    if claim is None:
        claim = f"{seat} 第 {number} 项问题"
    if rationale is None:
        rationale = f"无法验证 {seat} 第 {number} 项相关行为"
    if required_change is None:
        required_change = f"修正 {seat} 第 {number} 项问题"
    if evidence is None:
        evidence = [
            {
                "source": "proposal",
                "ref": f"{revision_id}#{seat}-f{number:02d}",
                "quote": f"{seat} 第 {number} 项原句",
            }
        ]
    if target is None:
        target = {
            "artifact": "proposal",
            "revision": revision_id,
            "anchor": f"## {seat}-section-{number}",
            "quote": f"{seat} 第 {number} 项方案原句",
        }
    return {
        "id": f"{evaluation_id}/{seat}/F{number:02d}",
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": copy.deepcopy(target),
        "claim": claim,
        "evidence": copy.deepcopy(evidence),
        "rationale": rationale,
        "missing_material": missing_material,
        "required_change": required_change,
        "affected_goal_or_rule": affected_goal_or_rule,
        "status": status,
    }


def _prior_review(
    finding_id: str,
    resolution: str = "resolved",
    reason: str = "复核说明",
    *,
    revision_no: int = 2,
    quote: str | None = None,
    ref: str | None = None,
) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "resolution": resolution,
        "reason": reason,
        "evidence": [
            {
                "source": "proposal",
                "ref": ref or f"proposal-0001-r{revision_no}#review-{finding_id}",
                "quote": quote or f"{finding_id} 复核依据原句",
            }
        ],
    }


def _author_item(
    finding_id: str,
    action: str,
    *,
    statement: str = "作者回应",
    evidence: list[dict[str, str]] | None = None,
    change_location: str | None = None,
) -> dict[str, Any]:
    if evidence is None:
        if action == "needs_human":
            evidence = []
        else:
            evidence = [
                {
                    "source": "goal",
                    "ref": "targets/goal.json#DC-01",
                    "quote": "冲突可恢复",
                }
            ]
    item: dict[str, Any] = {
        "finding_id": finding_id,
        "action": action,
        "statement": statement,
        "evidence": copy.deepcopy(evidence),
    }
    if change_location is not None:
        item["change_location"] = change_location
    elif action == "fixed":
        item["change_location"] = "§3.2 数据同步"
    return item


def _author_response(
    evaluation_id: str,
    round_no: int,
    revision_no: int,
    items: list[dict[str, Any]],
    *,
    cycle_id: str = "ecycle-0001",
    human_decision_id: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.author_response.v1",
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "proposal_revision_id": f"proposal-0001-r{revision_no}",
        "human_decision_id": human_decision_id,
        "items": copy.deepcopy(items),
    }


def _human_decision(
    api: Any,
    *,
    human_decision_id: str = "hd-0001",
    evaluation_id: str = "eval-0001",
    round_no: int = 1,
    revision_no: int = 1,
    decision: str = "request_revision",
    required_changes: list[str] | None = None,
    extra_revisions: int | None = None,
) -> dict[str, Any]:
    revision_id = f"proposal-0001-r{revision_no}"
    if decision == "request_revision":
        req = list(required_changes or ["补充范围边界与验收标准"])
        extra = 1 if extra_revisions is None else extra_revisions
        conditions: list[str] = []
        waivers: list[dict[str, Any]] = []
    elif decision == "accept":
        req = list(required_changes or [])
        extra = 0 if extra_revisions is None else extra_revisions
        conditions = list(req)
        waivers = []
    else:
        req = list(required_changes or [])
        extra = 0 if extra_revisions is None else extra_revisions
        conditions = []
        waivers = []
    record: dict[str, Any] = {
        "schema_version": "se.evaluation.human_decision.v1",
        "human_decision_id": human_decision_id,
        "evaluation_id": evaluation_id,
        "cycle_id": "ecycle-0001",
        "round_no": round_no,
        "proposal_revision_id": revision_id,
        "proposal_hash": _proposal_hash(revision_no),
        "decision": decision,
        "reason": "需要人工决定后续修改方向",
        "required_changes": req,
        "extra_revisions": extra,
        "waivers": waivers,
        "conditions": conditions,
        "automation_decision_id": (f"evaldec-{int(evaluation_id.split('-')[1]):04d}"),
        "command_file": "cmd-0001.json",
        "created_at": "2026-12-19T00:00:00+00:00",
    }
    api.validate_record("human_decision", record)
    return record


def _review(
    api: Any,
    seat: str,
    *,
    evaluation_id: str = "eval-0001",
    cycle_id: str = "ecycle-0001",
    round_no: int = 1,
    revision_no: int = 1,
    max_revisions: int = 2,
    findings: list[dict[str, Any]] | None = None,
    prior_finding_reviews: list[dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    revision_id = f"proposal-0001-r{revision_no}"
    pref = _plan_ref(api, max_revisions)
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": f"{evaluation_id}/{seat}/R{round_no}",
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "seat": seat,
        "target": {
            "proposal_revision_id": revision_id,
            "content_hash": _proposal_hash(revision_no),
        },
        "plan_ref": {"plan_id": pref["plan_id"], "content_hash": pref["content_hash"]},
        "status": "complete",
        "findings": copy.deepcopy(findings) if findings is not None else [],
        "prior_finding_reviews": (
            copy.deepcopy(prior_finding_reviews) if prior_finding_reviews is not None else []
        ),
        "notes": list(notes) if notes is not None else [],
    }


def _request(
    api: Any,
    *,
    evaluation_id: str,
    round_no: int,
    revision_no: int,
    revisions_used: int,
    max_revisions: int = 2,
    prior_findings: list[dict[str, Any]] | None = None,
    author_response: dict[str, Any] | None = None,
    revision_request_ref: str | None = None,
    author_response_ref: str | None = None,
) -> dict[str, Any]:
    goal = _goal()
    plan = api.default_evaluation_plan(max_revisions)
    revision_id = f"proposal-0001-r{revision_no}"
    return {
        "schema_version": "se.evaluation.request.v1",
        "run_id": "run-0001",
        "evaluation_id": evaluation_id,
        "cycle_id": "ecycle-0001",
        "round_no": round_no,
        "revisions_used": revisions_used,
        "template_version": api.REPORT_TEMPLATE_VERSION,
        "policy_version": api.POLICY_VERSION,
        "checklist_version": api.CHECKLIST_VERSION,
        "goal_ref": {
            "goal_id": goal["goal_id"],
            "version": _version(goal),
            "content_hash": _canonical_hash(goal),
            "path": "targets/goal.json",
        },
        "goal_snapshot": goal,
        "plan_ref": {
            "plan_id": plan["plan_id"],
            "policy_version": plan["policy_version"],
            "content_hash": _canonical_hash(plan),
        },
        "plan": plan,
        "proposal": {
            "proposal_id": "proposal-0001",
            "revision_id": revision_id,
            "revision_no": revision_no,
            "path": f"targets/{revision_id}.md",
            "content_hash": _proposal_hash(revision_no),
            "full_text": PROPOSAL_TEXTS[revision_no],
        },
        "seats": list(SEAT_ORDER),
        "prior_blocking_findings": copy.deepcopy(prior_findings or []),
        "author_response": copy.deepcopy(author_response),
        "discussion_open_questions": [],
        "revision_request_ref": revision_request_ref,
        "author_response_ref": author_response_ref,
    }


def _decide(api: Any, request: dict[str, Any], reviews: list[dict[str, Any]]) -> dict[str, Any]:
    proposal = request["proposal"]
    round_input = {
        "evaluation_id": request["evaluation_id"],
        "cycle_id": request["cycle_id"],
        "round_no": request["round_no"],
        "target": {
            "proposal_revision_id": proposal["revision_id"],
            "content_hash": proposal["content_hash"],
        },
        "plan_ref": copy.deepcopy(request["plan_ref"]),
        "reviews": copy.deepcopy(reviews),
        "prior_findings": copy.deepcopy(request["prior_blocking_findings"]),
        "author_response": copy.deepcopy(request["author_response"]),
        "budget": {
            "max_revisions": request["plan"]["max_revisions"],
            "revisions_used": request["revisions_used"],
        },
    }
    decision = api.decide_round(round_input)
    _ok(
        isinstance(decision, dict) and decision.get("execution_status") == "complete",
        f"夹具 decide_round 应返回 complete，实际 {decision!r}",
    )
    api.validate_record("decision", decision)
    return decision


def _build_scenarios(api: Any) -> dict[str, dict[str, Any]]:
    scenarios: dict[str, dict[str, Any]] = {}

    # 场景 1：首轮通过（R4），仅建议项；delivery 空席，用于验证空值写法。
    req_f01 = _finding(
        seat="requirement",
        number=1,
        severity="advisory",
        kind="fixable",
        category="clarity",
        claim="原始目标可补充一个示例",
        required_change="在目标中增加一个可核对示例",
        missing_material="",
    )
    req_f02 = _finding(
        seat="requirement",
        number=2,
        severity="advisory",
        kind="fixable",
        category="clarity",
        claim="范围描述可以更具体",
        required_change="补充范围边界描述",
        missing_material="",
    )
    feas_f10 = _finding(
        seat="feasibility",
        number=10,
        severity="advisory",
        kind="fixable",
        category="risk_note",
        claim="可补充已知风险提示",
        required_change="增加已知风险与缓解说明",
        missing_material="",
    )
    reviews = [
        _review(api, "requirement", findings=[req_f02, req_f01]),
        _review(api, "feasibility", findings=[feas_f10]),
        _review(api, "delivery"),
    ]
    request = _request(api, evaluation_id="eval-0001", round_no=1, revision_no=1, revisions_used=0)
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "pass" and decision["rule_id"] == "R4",
        f"pass_r1 夹具应为 R4/pass，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["pass_r1"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }

    # 场景 2：首轮退回修改（R7），多条 fixable blocking + 建议项。
    req_f01 = _finding(
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="internal_contradiction",
        claim="目标与方案描述相互矛盾",
        required_change="统一目标与方案的范围描述",
        missing_material="",
    )
    req_f02 = _finding(
        seat="requirement",
        number=2,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
        claim="范围边界没有写清楚",
        required_change="补充范围边界与排除项",
        missing_material="缺少范围边界说明",
    )
    req_f03 = _finding(
        seat="requirement",
        number=3,
        severity="advisory",
        kind="fixable",
        category="clarity",
        claim="目标措辞可以更清楚",
        required_change="调整目标措辞",
        missing_material="",
    )
    feas_f01 = _finding(
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        claim="离线冲突没有可检查的验证办法",
        required_change="补充冲突判定规则与一个可检查的恢复场景",
        missing_material="缺少离线冲突判定规则",
        evidence=[
            {
                "source": "proposal",
                "ref": "proposal-0001-r1#sync",
                "quote": "方案承诺离线也可完成关键同步",
            },
            {
                "source": "missing",
                "ref": "missing://conflict-rules",
                "quote": "缺少冲突判定规则",
            },
        ],
        rationale="断网恢复后同一数据可能出现两个结果",
    )
    deliv_f01 = _finding(
        seat="delivery",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_acceptance",
        claim="没有可检查的完成标准",
        required_change="补充可检查的完成标准",
        missing_material="缺少验收标准",
    )
    deliv_f02 = _finding(
        seat="delivery",
        number=2,
        severity="advisory",
        kind="fixable",
        category="clarity",
        claim="交付背景可以补充",
        required_change="补充交付背景说明",
        missing_material="",
    )
    reviews = [
        _review(api, "requirement", findings=[req_f02, req_f03, req_f01]),
        _review(api, "feasibility", findings=[feas_f01]),
        _review(api, "delivery", findings=[deliv_f02, deliv_f01]),
    ]
    request = _request(
        api,
        evaluation_id="eval-0001",
        round_no=1,
        revision_no=1,
        revisions_used=0,
        revision_request_ref="evaluations/eval-0001/revision-request.json",
    )
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "revise" and decision["rule_id"] == "R7",
        f"revise_r1 夹具应为 R7/revise，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["revise_r1"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }

    # 场景 3：首轮需人工取舍（R2 owner_decision）。
    owner = _finding(
        seat="requirement",
        number=1,
        severity="blocking",
        kind="owner_decision",
        category="scope_tradeoff",
        claim="是否支持多人协作需要目标所有人决定",
        required_change="明确多人协作是否纳入范围及代价",
        missing_material="",
        rationale="目标未确认多人场景但方案承诺可多人使用",
        affected_goal_or_rule="DC-01",
    )
    feas_fix = _finding(
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        claim="离线冲突恢复缺少验证",
        required_change="补充冲突恢复验证场景",
        missing_material="缺少离线冲突恢复验证",
    )
    reviews = [
        _review(api, "requirement", findings=[owner]),
        _review(api, "feasibility", findings=[feas_fix]),
        _review(api, "delivery"),
    ]
    request = _request(api, evaluation_id="eval-0001", round_no=1, revision_no=1, revisions_used=0)
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "needs_human" and decision["rule_id"] == "R2",
        f"needs_owner_r1 夹具应为 R2/needs_human，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["needs_owner_r1"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }
    hd = _human_decision(api)
    scenarios["needs_owner_r1_with_hd"] = {
        "request": copy.deepcopy(request),
        "reviews": copy.deepcopy(reviews),
        "decision": copy.deepcopy(decision),
        "kwargs": {
            "human_decisions": [hd],
            "tech_failures": ["P-EVALUATION-a1-eval-0001-feasibility-try1"],
        },
    }

    # 场景 4：返工第 2 轮 needs_human（R3 争议未消）；
    # 旧问题覆盖 resolved / unresolved / withdrawn，作者 disputed + needs_human。
    prior_req_f01 = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
        revision_no=1,
        claim="旧：范围边界不足",
        required_change="旧：补充范围边界",
        missing_material="缺少范围边界",
    )
    prior_req_f02 = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=2,
        severity="blocking",
        kind="fixable",
        category="internal_contradiction",
        revision_no=1,
        claim="旧：目标与范围矛盾",
        required_change="旧：统一目标与范围",
        missing_material="",
    )
    prior_feas_f01 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：离线冲突没有验证办法",
        required_change="旧：补充冲突恢复场景",
        missing_material="缺少离线冲突验证",
    )
    prior_feas_f02 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=2,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：数据保留期限未说明",
        required_change="旧：说明离线数据保留期限",
        missing_material="缺少离线数据保留期限",
    )
    prior_feas_f03 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=3,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：离线重试上限未说明",
        required_change="旧：说明离线重试上限",
        missing_material="缺少离线重试上限",
    )
    prior_deliv_f01 = _finding(
        evaluation_id="eval-0001",
        seat="delivery",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_acceptance",
        revision_no=1,
        claim="旧：缺少完成标准",
        required_change="旧：补充完成标准",
        missing_material="缺少验收标准",
    )
    new_req_f01 = _finding(
        evaluation_id="eval-0002",
        seat="requirement",
        number=1,
        severity="advisory",
        kind="fixable",
        category="clarity",
        revision_no=2,
        claim="新：需求描述有小瑕疵",
        required_change="新：补充说明",
        missing_material="",
    )
    new_feas_f01 = _finding(
        evaluation_id="eval-0002",
        seat="feasibility",
        number=1,
        severity="advisory",
        kind="fixable",
        category="risk_note",
        revision_no=2,
        claim="新：技术风险提示可补充",
        required_change="新：补充风险说明",
        missing_material="",
    )
    author = _author_response(
        "eval-0001",
        1,
        2,
        [
            _author_item(
                prior_feas_f02["id"],
                "needs_human",
                statement="作者认为数据保留期限应由用户决定",
                evidence=[
                    {
                        "source": "goal",
                        "ref": "targets/goal.json#G-02",
                        "quote": "冲突可追溯",
                    }
                ],
            ),
            _author_item(
                prior_req_f02["id"],
                "fixed",
                statement="已统一目标与范围描述",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#scope",
                        "quote": "范围与目标已统一",
                    }
                ],
                change_location="§1 范围",
            ),
            _author_item(
                prior_feas_f01["id"],
                "disputed",
                statement="作者认为已给出默认冲突策略，不同意仍阻断",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#conflict",
                        "quote": "默认采用最后写入优先策略",
                    }
                ],
            ),
            _author_item(
                prior_deliv_f01["id"],
                "fixed",
                statement="已撤回离线冲突合并承诺",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#delivery",
                        "quote": "方案不再承诺离线合并",
                    }
                ],
                change_location="§2 方案",
            ),
            _author_item(
                prior_req_f01["id"],
                "fixed",
                statement="已补充范围边界",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#scope-boundary",
                        "quote": "范围边界已补充",
                    }
                ],
                change_location="§1 范围",
            ),
        ],
    )
    reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_req_f01],
            prior_finding_reviews=[
                _prior_review(
                    prior_req_f02["id"],
                    "resolved",
                    "已统一目标与范围",
                    revision_no=2,
                    quote="范围与目标已统一",
                ),
                _prior_review(
                    prior_req_f01["id"],
                    "resolved",
                    "已补充范围边界",
                    revision_no=2,
                    quote="范围边界已补充",
                ),
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_feas_f01],
            prior_finding_reviews=[
                _prior_review(
                    prior_feas_f02["id"],
                    "unresolved",
                    "保留期限仍需要人决定",
                    revision_no=2,
                    quote="未说明数据保留期限",
                ),
                _prior_review(
                    prior_feas_f01["id"],
                    "unresolved",
                    "仍缺少可检查的冲突恢复场景",
                    revision_no=2,
                    quote="仍只写保证未给场景",
                ),
                _prior_review(
                    prior_feas_f03["id"],
                    "unresolved",
                    "重试上限仍未说明",
                    revision_no=2,
                    quote="未说明离线重试上限",
                ),
            ],
        ),
        _review(
            api,
            "delivery",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    prior_deliv_f01["id"],
                    "withdrawn",
                    "方案改为不承诺离线冲突合并，撤回原意见",
                    revision_no=2,
                    quote="方案不再承诺离线合并",
                )
            ],
        ),
    ]
    request = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[
            prior_req_f01,
            prior_req_f02,
            prior_feas_f01,
            prior_feas_f02,
            prior_feas_f03,
            prior_deliv_f01,
        ],
        author_response=author,
        revision_request_ref="evaluations/eval-0001/revision-request.json",
        author_response_ref="evaluations/eval-0001/author-response.json",
    )
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "needs_human" and decision["rule_id"] == "R3",
        f"rework_needs_r2 夹具应为 R3/needs_human，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["rework_needs_r2"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }

    # 场景 5：返工第 2 轮退回修改（R7）；旧问题有进展但仍有遗留阻断 + 新阻断。
    prior_req_f01 = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
        revision_no=1,
        claim="旧：范围边界不足",
        required_change="旧：补充范围边界",
        missing_material="缺少范围边界",
    )
    prior_feas_f01 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：离线冲突没有验证办法",
        required_change="旧：补充冲突恢复场景",
        missing_material="缺少离线冲突验证",
    )
    prior_deliv_f01 = _finding(
        evaluation_id="eval-0001",
        seat="delivery",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_acceptance",
        revision_no=1,
        claim="旧：缺少完成标准",
        required_change="旧：补充完成标准",
        missing_material="缺少验收标准",
    )
    new_req_f01 = _finding(
        evaluation_id="eval-0002",
        seat="requirement",
        number=1,
        severity="advisory",
        kind="fixable",
        category="clarity",
        revision_no=2,
        claim="新：可读性建议",
        required_change="新：优化表述",
        missing_material="",
    )
    new_deliv_f01 = _finding(
        evaluation_id="eval-0002",
        seat="delivery",
        number=1,
        severity="blocking",
        kind="fixable",
        category="internal_contradiction",
        revision_no=2,
        claim="新：交付阶段与范围矛盾",
        required_change="新：统一交付范围",
        missing_material="",
    )
    author = _author_response(
        "eval-0001",
        1,
        2,
        [
            _author_item(
                prior_req_f01["id"],
                "fixed",
                statement="已补充范围边界",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#scope",
                        "quote": "范围边界已补充",
                    }
                ],
                change_location="§1 范围",
            ),
            _author_item(
                prior_feas_f01["id"],
                "fixed",
                statement="已补充冲突恢复场景说明",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#recovery",
                        "quote": "补充了恢复场景",
                    }
                ],
                change_location="§3 恢复",
            ),
            _author_item(
                prior_deliv_f01["id"],
                "fixed",
                statement="已补充完成标准",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#acceptance",
                        "quote": "补充了完成标准",
                    }
                ],
                change_location="§4 验收",
            ),
        ],
    )
    reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_req_f01],
            prior_finding_reviews=[
                _prior_review(
                    prior_req_f01["id"],
                    "resolved",
                    "已补充范围边界",
                    revision_no=2,
                    quote="范围边界已补充",
                )
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    prior_feas_f01["id"],
                    "unresolved",
                    "恢复场景仍不可检查",
                    revision_no=2,
                    quote="仅写恢复场景字样",
                )
            ],
        ),
        _review(
            api,
            "delivery",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_deliv_f01],
            prior_finding_reviews=[
                _prior_review(
                    prior_deliv_f01["id"],
                    "withdrawn",
                    "完成标准已合并到新方案，撤回原意见",
                    revision_no=2,
                    quote="完成标准见新方案",
                )
            ],
        ),
    ]
    request = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[prior_req_f01, prior_feas_f01, prior_deliv_f01],
        author_response=author,
        revision_request_ref="evaluations/eval-0001/revision-request.json",
        author_response_ref="evaluations/eval-0001/author-response.json",
    )
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "revise" and decision["rule_id"] == "R7",
        f"rework_revise_r2 夹具应为 R7/revise，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["rework_revise_r2"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }
    scenarios["rework_revise_r2_with_budget"] = {
        "request": copy.deepcopy(request),
        "reviews": copy.deepcopy(reviews),
        "decision": copy.deepcopy(decision),
        "kwargs": {
            "budget_adjustments": [
                {
                    "human_decision_id": "hd-0002",
                    "extra_revisions": 1,
                    "evaluation_id": "eval-0001",
                    "at": "2026-12-19T00:00:00+00:00",
                }
            ]
        },
    }
    hd_extra = _human_decision(
        api,
        human_decision_id="hd-0002",
        evaluation_id="eval-0001",
        round_no=1,
        revision_no=2,
        decision="request_revision",
    )
    scenarios["rework_revise_r2_hd_and_budget"] = {
        "request": copy.deepcopy(request),
        "reviews": copy.deepcopy(reviews),
        "decision": copy.deepcopy(decision),
        "kwargs": {
            "human_decisions": [hd_extra],
            "budget_adjustments": [
                {
                    "human_decision_id": "hd-0002",
                    "extra_revisions": 1,
                    "evaluation_id": "eval-0001",
                    "at": "2026-12-19T00:00:00+00:00",
                }
            ],
        },
    }

    # 场景 6：返工第 2 轮通过（R4）；旧问题全部 resolved/withdrawn，无新发现。
    prior_req_f01 = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
        revision_no=1,
        claim="旧：范围边界不足",
        required_change="旧：补充范围边界",
        missing_material="缺少范围边界",
    )
    prior_feas_f01 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：离线冲突没有验证办法",
        required_change="旧：补充冲突恢复场景",
        missing_material="缺少离线冲突验证",
    )
    author = _author_response(
        "eval-0001",
        1,
        2,
        [
            _author_item(
                prior_req_f01["id"],
                "fixed",
                statement="已补充范围边界",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#scope",
                        "quote": "范围边界已补充",
                    }
                ],
                change_location="§1 范围",
            ),
            _author_item(
                prior_feas_f01["id"],
                "fixed",
                statement="补充了恢复场景与验证办法",
                evidence=[
                    {
                        "source": "proposal",
                        "ref": "proposal-0001-r2#recovery",
                        "quote": "补充了恢复场景与验证办法",
                    }
                ],
                change_location="§3 恢复",
            ),
        ],
    )
    reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    prior_req_f01["id"],
                    "resolved",
                    "已补充范围边界",
                    revision_no=2,
                    quote="范围边界已补充",
                )
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    prior_feas_f01["id"],
                    "withdrawn",
                    "方案改走简化路线，撤回原意见",
                    revision_no=2,
                    quote="方案改走简化路线",
                )
            ],
        ),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    request = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[prior_req_f01, prior_feas_f01],
        author_response=author,
        revision_request_ref="evaluations/eval-0001/revision-request.json",
        author_response_ref="evaluations/eval-0001/author-response.json",
    )
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "pass" and decision["rule_id"] == "R4",
        f"rework_pass_r2 夹具应为 R4/pass，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["rework_pass_r2"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }
    author_ref_null_request = copy.deepcopy(request)
    author_ref_null_request["author_response_ref"] = None
    api.validate_record("evaluation_request", author_ref_null_request)
    scenarios["rework_author_ref_null_r2"] = {
        "request": author_ref_null_request,
        "reviews": copy.deepcopy(reviews),
        "decision": copy.deepcopy(decision),
        "kwargs": {},
    }

    # 场景 7：返工第 2 轮退回修改；仍有开放旧阻断且作者回应为 null。
    noauth_req_f01 = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
        revision_no=1,
        claim="旧：范围边界不足",
        required_change="旧：补充范围边界",
        missing_material="缺少范围边界",
    )
    noauth_feas_f01 = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
        revision_no=1,
        claim="旧：离线冲突没有验证办法",
        required_change="旧：补充冲突恢复场景",
        missing_material="缺少离线冲突验证",
    )
    reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    noauth_req_f01["id"],
                    "resolved",
                    "已补充范围边界",
                    revision_no=2,
                    quote="范围边界已补充",
                )
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(
                    noauth_feas_f01["id"],
                    "unresolved",
                    "仍缺少冲突恢复场景",
                    revision_no=2,
                    quote="仍只写保证未给场景",
                )
            ],
        ),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    request = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[noauth_req_f01, noauth_feas_f01],
        author_response=None,
        revision_request_ref="evaluations/eval-0001/revision-request.json",
        author_response_ref=None,
    )
    api.validate_record("evaluation_request", request)
    decision = _decide(api, request, reviews)
    _ok(
        decision["outcome"] == "revise" and decision["rule_id"] == "R7",
        f"rework_no_author_r2 夹具应为 R7/revise，实际 {decision['rule_id']}/{decision['outcome']}",
    )
    scenarios["rework_no_author_r2"] = {
        "request": request,
        "reviews": reviews,
        "decision": decision,
        "kwargs": {},
    }
    return scenarios


def _split_sections(text: str) -> tuple[list[str], dict[str, str]]:
    order: list[str] = []
    buckets: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line
            order.append(line)
            buckets[current] = []
        elif current is not None:
            buckets[current].append(line)
    return order, {heading: "\n".join(lines) for heading, lines in buckets.items()}


def _split_h3(block: str) -> tuple[list[str], dict[str, str]]:
    order: list[str] = []
    buckets: dict[str, list[str]] = {}
    current: str | None = None
    for line in block.splitlines():
        if line.startswith("### "):
            current = line
            order.append(line)
            buckets[current] = []
        elif current is not None:
            buckets[current].append(line)
    return order, {heading: "\n".join(lines) for heading, lines in buckets.items()}


def _table(block: str) -> tuple[list[str] | None, list[list[str]]]:
    header: list[str] | None = None
    rows: list[list[str]] = []
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if cells and all(re.fullmatch(r":?-{2,}:?", cell.replace(" ", "")) for cell in cells):
            continue
        if header is None:
            header = cells
        else:
            rows.append(cells)
    return header, rows


def _row_labels(block: str, header_label: str = "项目") -> list[str]:
    header, rows = _table(block)
    if header is None:
        return []
    labels: list[str] = []
    for row in rows:
        if row and row[0] == header_label:
            continue
        if row:
            labels.append(row[0])
    return labels


def _row_map(block: str) -> dict[str, list[str]]:
    header, rows = _table(block)
    _ok(header is not None, "固定表格缺少表头")
    mapping: dict[str, list[str]] = {}
    for row in rows:
        if not row:
            continue
        mapping[row[0]] = row
    return mapping


def _bullet_fields(block: str) -> tuple[list[str], dict[str, str]]:
    order: list[str] = []
    fields: dict[str, str] = {}
    current: str | None = None
    for line in block.splitlines():
        match = re.match(r"^-\s*([^：:]+?)\s*[：:]\s*(.*)$", line.strip())
        if match:
            current = match.group(1).strip()
            order.append(current)
            fields[current] = match.group(2)
        elif current is not None and line.strip():
            fields[current] += "\n" + line.strip()
    return order, fields


def _field_value(block: str, label: str) -> str | None:
    for line in block.splitlines():
        match = re.match(rf"^-\s*{re.escape(label)}\s*[：:]\s*(.*)$", line.strip())
        if match:
            return match.group(1).strip()
    return None


def _has_field_label(block: str, label: str) -> bool:
    for line in block.splitlines():
        if re.match(rf"^-\s*{re.escape(label)}\s*[：:]", line.strip()):
            return True
    return False


def _finding_blocks(block: str) -> tuple[list[str], dict[str, str]]:
    order: list[str] = []
    buckets: dict[str, list[str]] = {}
    current: str | None = None
    for line in block.splitlines():
        if line.startswith("#### "):
            current = line[5:].strip()
            order.append(current)
            buckets[current] = []
        elif current is not None:
            buckets[current].append(line)
    return order, {key: "\n".join(lines) for key, lines in buckets.items()}


def _meta_values(record: Mapping[str, Any]) -> tuple[str, ...]:
    values = [_canonical_hash(record), _version(record)]
    schema_version = record.get("schema_version")
    if isinstance(schema_version, str):
        values.append(schema_version)
    return tuple(values)


def _meta_present(cell: str, record: Mapping[str, Any], *, allow_id: str | None = None) -> bool:
    if any(value and value in cell for value in _meta_values(record)):
        return True
    return bool(allow_id and allow_id in cell)


def _check_header(block: str, expected: list[str], label: str) -> list[list[str]]:
    header, rows = _table(block)
    _ok(header == expected, f"{label} 表头应为 {expected!r}，实际 {header!r}")
    for index, row in enumerate(rows):
        _ok(
            len(row) == len(expected),
            f"{label} 第 {index + 1} 行应恰有 {len(expected)} 列，实际 {row!r}",
        )
    return rows


def _row_ids(rows: list[list[str]], expected_ids: list[str], label: str) -> list[str]:
    found: list[str] = []
    for index, row in enumerate(rows):
        cell = row[0]
        matches = [finding_id for finding_id in expected_ids if finding_id in cell]
        _ok(
            len(matches) == 1,
            f"{label} 第 {index + 1} 行问题编号应唯一对应 {expected_ids!r} 之一，实际 {cell!r}",
        )
        found.append(matches[0])
    return found


def _check_status_cell(cell: str, status: str, label: str) -> None:
    tokens = STATUS_DISPLAY[status]
    _ok(any(token in cell for token in tokens), f"{label} 状态应显示为 {tokens}，实际 {cell!r}")
    _ok(status not in cell, f"{label} 状态必须显示固定中文，不得出现原始枚举 {status!r}")


def _check_section1(
    api: Any,
    block: str,
    request: dict[str, Any],
    reviews_by_seat: dict[str, dict[str, Any]],
) -> None:
    header, _rows = _table(block)
    _ok(header == ["项目", "内容"], f"第 1 节表头应为 ['项目','内容']，实际 {header!r}")
    labels = _row_labels(block)
    _ok(labels == SECTION1_LABELS, f"第 1 节固定行应为 {SECTION1_LABELS}，实际 {labels}")
    rows = _row_map(block)
    proposal = request["proposal"]

    def cell(label: str) -> str:
        row = rows.get(label)
        _ok(row is not None and len(row) >= 2, f"第 1 节缺少行或内容：{label}")
        return row[1]

    _ok(request["run_id"] in cell("运行编号"), f"运行编号应含 {request['run_id']!r}")
    _ok(request["evaluation_id"] in cell("评价编号"), "评价编号不一致")
    _ok(request["cycle_id"] in cell("评价周期"), "评价周期不一致")
    round_cell = cell("轮次")
    _ok(
        re.search(rf"(?<!\d){request['round_no']}(?!\d)", round_cell) is not None,
        f"轮次行应含 round_no={request['round_no']}，实际 {round_cell!r}",
    )
    _ok(
        re.search(rf"(?<!\d){request['revisions_used']}(?!\d)", round_cell) is not None,
        f"轮次行应含 revisions_used={request['revisions_used']}，实际 {round_cell!r}",
    )
    _ok(
        f"{proposal['proposal_id']} r{proposal['revision_no']}" in cell("方案名称与修订"),
        "方案名称与修订应含 '<proposal_id> r<revision_no>'",
    )
    _ok(proposal["content_hash"] in cell("方案内容哈希"), "方案内容哈希不一致")
    goal_ref = request["goal_ref"]
    goal_cell = cell("目标快照版本")
    _ok(goal_ref["version"] in goal_cell, "目标快照版本行缺少 version")
    _ok(goal_ref["content_hash"] in goal_cell, "目标快照版本行缺少 content_hash")
    plan_cell = cell("评价计划与规则版本")
    for expected in (
        request["plan"]["plan_id"],
        request["plan"]["policy_version"],
        request["plan"]["checklist_version"],
        request["plan_ref"]["content_hash"],
    ):
        _ok(expected in plan_cell, f"评价计划与规则版本行缺少 {expected!r}")
    for seat in SEAT_ORDER:
        review = reviews_by_seat[seat]
        row_label = f"{SEAT_LABELS[seat]}评审"
        seat_cell = cell(row_label)
        _ok(review["review_id"] in seat_cell, f"{row_label} 行缺少 review_id")
        _ok(
            _canonical_hash(review) in seat_cell,
            f"{row_label} 行缺少评审哈希 sha256:<canonical_hash(review)>",
        )
    template_cell = cell("本报告模板版本")
    _ok(
        template_cell.strip() == api.REPORT_TEMPLATE_VERSION,
        f"本报告模板版本应为 {api.REPORT_TEMPLATE_VERSION!r}，实际 {template_cell!r}",
    )


def _check_section2(block: str, decision: dict[str, Any]) -> None:
    header, _rows = _table(block)
    _ok(header == ["项目", "内容"], f"第 2 节表头应为 ['项目','内容']，实际 {header!r}")
    labels = _row_labels(block)
    _ok(labels == SECTION2_LABELS, f"第 2 节固定行应为 {SECTION2_LABELS}，实际 {labels}")
    rows = _row_map(block)

    def cell(label: str) -> str:
        row = rows.get(label)
        _ok(row is not None and len(row) >= 2, f"第 2 节缺少行或内容：{label}")
        return row[1]

    outcome = decision["outcome"]
    display = OUTCOME_DISPLAY[outcome]
    outcome_cell = cell("自动结论")
    _ok(display in outcome_cell, f"自动结论应显示 {display!r}，实际 {outcome_cell!r}")
    for other_outcome, other_display in OUTCOME_DISPLAY.items():
        if other_outcome != outcome:
            _ok(
                other_display not in outcome_cell,
                f"自动结论为 {outcome} 时不得出现 {other_display!r}",
            )
    if outcome == "needs_human":
        _ok("通过" not in block, "等待人工决定时第 2 节不得出现“通过”")
        _ok("退回修改" not in block, "等待人工决定时第 2 节不得出现“退回修改”")
    reason_cell = cell("触发原因")
    reason_code = decision["reason_codes"][0]
    _ok(reason_code in reason_cell, f"触发原因应含 reason_code {reason_code!r}")
    _ok(
        CJK_RE.search(reason_cell) is not None,
        f"触发原因应含中文解释，实际 {reason_cell!r}",
    )
    next_cell = cell("下一步")
    _ok(bool(next_cell.strip()), "下一步不得为空")
    if outcome == "pass":
        _ok("接受记录" in next_cell, f"pass 下一步应指向建立接受记录，实际 {next_cell!r}")
    elif outcome == "revise":
        _ok(
            any(token in next_cell for token in ("修改要求", "新方案", "新修订", "修改方案")),
            f"revise 下一步应指向修改要求/新方案，实际 {next_cell!r}",
        )
    else:
        _ok(
            "等待" in next_cell and any(token in next_cell for token in ("决定", "人工")),
            f"needs_human 下一步应指向等待人工决定，实际 {next_cell!r}",
        )
    _ok(decision["decision_id"] in cell("决定编号"), "决定编号不一致")


def _all_findings_by_id(
    request: dict[str, Any], reviews: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for finding in request["prior_blocking_findings"]:
        result[finding["id"]] = finding
    for review in reviews:
        for finding in review["findings"]:
            result[finding["id"]] = finding
    return result


def _check_section3(
    block: str,
    sub_sections: dict[str, str],
    decision: dict[str, Any],
    findings_by_id: dict[str, dict[str, Any]],
) -> None:
    sec31 = sub_sections["### 3.1 尚未解决的必须修改项"]
    sec32 = sub_sections["### 3.2 建议项"]
    expected31 = decision["open_blocking_finding_ids"]
    expected32 = decision["advisory_finding_ids"]

    if expected31:
        rows = _check_header(sec31, SECTION34_HEADERS["3.1"], "3.1")
        _ok(len(rows) == len(expected31), f"3.1 应列出 {len(expected31)} 行，实际 {len(rows)}")
        actual_ids = _row_ids(rows, expected31, "3.1")
        _ok(actual_ids == expected31, f"3.1 行顺序应为 {expected31}，实际 {actual_ids}")
        for row, finding_id in zip(rows, expected31, strict=True):
            finding = findings_by_id[finding_id]
            _ok(SEAT_LABELS[finding["seat"]] in row[1], f"3.1 {finding_id} 提出席位不正确")
            _ok(finding["claim"] in row[2], f"3.1 {finding_id} 问题列缺少 claim")
            _ok(bool(row[3].strip()) and row[3].strip() != "无。", f"3.1 {finding_id} 依据列为空")
            _ok(
                any(ev["ref"] in row[3] or ev["quote"] in row[3] for ev in finding["evidence"]),
                f"3.1 {finding_id} 依据列未引用对应 evidence",
            )
            _ok(
                finding["required_change"] in row[4],
                f"3.1 {finding_id} 要求怎样修改列缺少 required_change",
            )
            _check_status_cell(row[5], finding["status"], f"3.1 {finding_id}")
    else:
        _ok("无。" in sec31, "3.1 无必须修改项时必须写“无。”")
        _header, rows = _table(sec31)
        _ok(not rows, "3.1 无必须修改项时不得生成表格数据行")

    if expected32:
        rows = _check_header(sec32, SECTION34_HEADERS["3.2"], "3.2")
        _ok(len(rows) == len(expected32), f"3.2 应列出 {len(expected32)} 行，实际 {len(rows)}")
        actual_ids = _row_ids(rows, expected32, "3.2")
        _ok(actual_ids == expected32, f"3.2 行顺序应为 {expected32}，实际 {actual_ids}")
        for row, finding_id in zip(rows, expected32, strict=True):
            finding = findings_by_id[finding_id]
            _ok(SEAT_LABELS[finding["seat"]] in row[1], f"3.2 {finding_id} 提出席位不正确")
            _ok(finding["claim"] in row[2], f"3.2 {finding_id} 问题列缺少 claim")
            _ok(bool(row[3].strip()) and row[3].strip() != "无。", f"3.2 {finding_id} 依据列为空")
            _ok(
                any(ev["ref"] in row[3] or ev["quote"] in row[3] for ev in finding["evidence"]),
                f"3.2 {finding_id} 依据列未引用对应 evidence",
            )
            _ok(
                finding["required_change"] in row[4],
                f"3.2 {finding_id} 建议怎样考虑列缺少 required_change",
            )
            _check_status_cell(row[5], finding["status"], f"3.2 {finding_id}")
        _ok(
            any(
                token in sec32
                for token in ("不阻断", "不进入自动", "不参与自动", "不影响自动", "不作为阻断")
            ),
            "3.2 应注明建议项不阻断",
        )
    else:
        _ok("无。" in sec32, "3.2 无建议项时必须写“无。”")
        _header, rows = _table(sec32)
        _ok(not rows, "3.2 无建议项时不得生成表格数据行")


def _check_section4(
    block: str,
    decision: dict[str, Any],
    findings_by_id: dict[str, dict[str, Any]],
) -> None:
    if decision["outcome"] != "needs_human":
        _ok("无。" in block, "非 needs_human 且无待决事项时第 4 节应写“无。”")
        for label in SECTION4_LABELS:
            _ok(f"**{label}**" not in block, f"无待决事项时不得出现固定五项标签 {label}")
        return
    lines = [line.strip() for line in block.splitlines()]
    for index, label in enumerate(SECTION4_LABELS, start=1):
        pattern = re.compile(rf"^{index}\.\s+\*\*{re.escape(label)}\*\*")
        _ok(
            any(pattern.search(line) for line in lines),
            f"第 4 节缺少固定编号项：{index}. **{label}**",
        )
    open_ids = decision["open_blocking_finding_ids"]
    has_context = any(
        finding_id in block
        or findings_by_id[finding_id]["claim"] in block
        or findings_by_id[finding_id]["required_change"] in block
        for finding_id in open_ids
        if finding_id in findings_by_id
    )
    _ok(has_context, "第 4 节应包含需要人决定的具体问题/发现上下文")
    reason_code = decision["reason_codes"][0]
    has_reason = (
        reason_code in block
        or decision["rule_id"] in block
        or any(
            token in block
            for token in ("取舍", "争议", "异议", "分歧", "无进展", "进展", "预算", "人工")
        )
    )
    _ok(has_reason, "第 4 节应说明为什么需要人决定")


def _check_finding_block(block: str, finding: dict[str, Any], label: str) -> None:
    for field_label in FINDING_FIELD_LABELS:
        _ok(_has_field_label(block, field_label), f"{label} 缺少固定字段标签“{field_label}”")

    def value(field_label: str) -> str:
        result = _field_value(block, field_label)
        _ok(result is not None, f"{label} 字段 {field_label} 无值")
        return result

    type_value = value("类型")
    expected_type = "必须修改" if finding["severity"] == "blocking" else "建议"
    forbidden_type = "建议" if finding["severity"] == "blocking" else "必须修改"
    _ok(expected_type in type_value, f"{label} 类型应为 {expected_type}，实际 {type_value!r}")
    _ok(forbidden_type not in type_value, f"{label} 类型不得含 {forbidden_type!r}")

    kind_value = value("问题种类")
    _ok(bool(kind_value.strip()) and kind_value.strip() != "无。", f"{label} 问题种类为空")
    kind = finding["kind"]
    if kind == "fixable":
        _ok(
            "fixable" in kind_value
            or any(token in kind_value for token in ("可改", "可修改", "修复", finding["category"]))
            or (finding["severity"] == "advisory" and finding["category"] in kind_value),
            f"{label} 问题种类应表明可修改或建议项分类，实际 {kind_value!r}",
        )
    elif kind == "owner_decision":
        _ok(
            "owner_decision" in kind_value
            or any(token in kind_value for token in ("人工", "取舍", "决定")),
            f"{label} 问题种类应表明需人决定，实际 {kind_value!r}",
        )

    location = value("方案位置")
    target = finding["target"]
    _ok(target["revision"] in location, f"{label} 方案位置缺少修订号")
    _ok(target["anchor"] in location, f"{label} 方案位置缺少锚点")
    if target["quote"]:
        _ok(target["quote"] in block, f"{label} 方案位置缺少原句摘录")

    _ok(finding["claim"] in value("观察与问题"), f"{label} 观察与问题缺少 claim")
    for evidence in finding["evidence"]:
        _ok(evidence["ref"] in block, f"{label} 依据缺少引用 {evidence['ref']!r}")
        _ok(evidence["quote"] in block, f"{label} 依据缺少原句 {evidence['quote']!r}")
    _ok(finding["rationale"] in value("为什么是问题"), f"{label} 为什么是问题缺少 rationale")
    missing = finding["missing_material"]
    missing_value = value("缺少的材料")
    if missing:
        _ok(missing in missing_value, f"{label} 缺少的材料应含 {missing!r}")
    else:
        _ok("无。" in missing_value, f"{label} 不涉及缺少材料时应写“无。”")
    _ok(
        finding["required_change"] in value("要求怎样修改"),
        f"{label} 要求怎样修改缺少 required_change",
    )
    _ok(
        finding["affected_goal_or_rule"] in value("对应目标或规则"),
        f"{label} 对应目标或规则不一致",
    )
    _check_status_cell(value("当前状态"), finding["status"], label)
    _ok("无。" in value("关联的旧问题"), f"{label} 本轮新提出问题的“关联的旧问题”应写“无。”")


def _check_section5(
    sub_sections: dict[str, str],
    reviews_by_seat: dict[str, dict[str, Any]],
    request: dict[str, Any],
) -> None:
    prior_by_seat: dict[str, list[dict[str, Any]]] = {seat: [] for seat in SEAT_ORDER}
    for finding in request["prior_blocking_findings"]:
        prior_by_seat[finding["seat"]].append(finding)

    for seat in SEAT_ORDER:
        heading = f"### 5.{SEAT_INDEX[seat] + 1} {SEAT_LABELS[seat]}"
        content = sub_sections[heading]
        headers, blocks = _finding_blocks(content)
        expected_findings = sorted(reviews_by_seat[seat]["findings"], key=lambda item: item["id"])
        expected_ids = [finding["id"] for finding in expected_findings]

        if not expected_ids and not prior_by_seat[seat]:
            _ok("无。" in content, f"{heading} 无发现项时必须写“无。”")
            _ok(not headers, f"{heading} 无发现项时不得出现 finding 小节")
            continue

        for finding_id in expected_ids:
            _ok(finding_id in blocks, f"{heading} 缺少 finding 小节 #### {finding_id}")
        filtered = [finding_id for finding_id in headers if finding_id in expected_ids]
        _ok(
            filtered == expected_ids,
            f"{heading} findings 应按 finding_id 升序 {expected_ids}，实际 {filtered}",
        )
        for finding in expected_findings:
            _check_finding_block(blocks[finding["id"]], finding, f"{heading} {finding['id']}")
        other_ids = [finding["id"] for finding in expected_findings]
        for other_seat in SEAT_ORDER:
            if other_seat == seat:
                continue
            other_heading = f"### 5.{SEAT_INDEX[other_seat] + 1} {SEAT_LABELS[other_seat]}"
            other_content = sub_sections[other_heading]
            other_headers, _ = _finding_blocks(other_content)
            for finding_id in other_ids:
                _ok(
                    finding_id not in other_headers,
                    f"finding {finding_id} 不得跨席位合并到 {other_heading}",
                )


def _prior_entries_sorted(
    reviews: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    entries: list[tuple[str, dict[str, Any]]] = []
    for review in reviews:
        for entry in review["prior_finding_reviews"]:
            entries.append((review["seat"], entry))
    entries.sort(key=lambda item: (SEAT_INDEX[item[0]], item[1]["finding_id"]))
    return entries


def _check_section6(
    sub_sections: dict[str, str],
    request: dict[str, Any],
    reviews: list[dict[str, Any]],
    reviews_by_seat: dict[str, dict[str, Any]],
    decision: dict[str, Any],
    kwargs: dict[str, Any],
) -> None:
    sec61 = sub_sections["### 6.1 旧问题复核"]
    sec62 = sub_sections["### 6.2 本轮新发现的问题"]
    sec63 = sub_sections["### 6.3 作者异议与评审回应"]
    sec64 = sub_sections["### 6.4 修改次数"]

    entries = _prior_entries_sorted(reviews)
    is_first = request["round_no"] == 1 and not entries
    if is_first:
        _ok("首次评价，无旧问题。" in sec61, "首次评价 6.1 应写“首次评价，无旧问题。”")
        prior_ids = [finding["id"] for finding in request["prior_blocking_findings"]]
        for finding_id in prior_ids:
            _ok(finding_id not in sec61, "首次评价 6.1 不得列出旧问题")
    elif entries:
        rows = _check_header(sec61, SECTION61_HEADER, "6.1")
        expected_ids = [entry["finding_id"] for _seat, entry in entries]
        _ok(len(rows) == len(expected_ids), f"6.1 应有 {len(expected_ids)} 行，实际 {len(rows)}")
        actual_ids = _row_ids(rows, expected_ids, "6.1")
        _ok(actual_ids == expected_ids, f"6.1 行顺序应为 {expected_ids}，实际 {actual_ids}")
        for row, (_seat, entry) in zip(rows, entries, strict=True):
            resolution = entry["resolution"]
            display = RESOLUTION_DISPLAY[resolution]
            resolution_cell = row[1]
            _ok(display in resolution_cell, f"6.1 {entry['finding_id']} 复核结果应为 {display}")
            for other_resolution, other_display in RESOLUTION_DISPLAY.items():
                if other_resolution != resolution and other_resolution != "waived":
                    _ok(
                        other_display not in resolution_cell,
                        f"6.1 {entry['finding_id']} 复核结果不得含 {other_display}",
                    )
            closed = "是" if resolution in ("resolved", "withdrawn") else "否"
            _ok(row[2].strip() == closed, f"6.1 {entry['finding_id']} 是否关闭应为 {closed!r}")
            reason_cell = row[3]
            _ok(entry["reason"] in reason_cell, f"6.1 {entry['finding_id']} 缺少复核理由")
            for evidence in entry["evidence"]:
                _ok(
                    evidence["ref"] in reason_cell or evidence["quote"] in reason_cell,
                    f"6.1 {entry['finding_id']} 缺少复核依据",
                )

    new_ids = [finding["id"] for review in reviews for finding in review["findings"]]
    prior_ids = [finding["id"] for finding in request["prior_blocking_findings"]]
    if new_ids:
        for finding_id in new_ids:
            _ok(finding_id in sec62, f"6.2 缺少本轮新发现的问题 {finding_id}")
        for finding_id in prior_ids:
            _ok(finding_id not in sec62, f"6.2 不得包含旧问题 {finding_id}")
    else:
        _ok("无。" in sec62, "6.2 无新发现问题时应写“无。”")

    author_response = request["author_response"]
    disputed_items: list[dict[str, Any]] = []
    if isinstance(author_response, Mapping):
        disputed_items = [
            item
            for item in author_response["items"]
            if item["action"] in ("disputed", "needs_human")
        ]
    if disputed_items:
        prior_reviews_by_id: dict[str, dict[str, Any]] = {}
        for review in reviews:
            for entry in review["prior_finding_reviews"]:
                prior_reviews_by_id[entry["finding_id"]] = entry
        for item in disputed_items:
            finding_id = item["finding_id"]
            _ok(finding_id in sec63, f"6.3 缺少作者异议问题 {finding_id}")
            _ok(item["statement"] in sec63, f"6.3 {finding_id} 缺少作者主张")
            for evidence in item["evidence"]:
                _ok(
                    evidence["ref"] in sec63 or evidence["quote"] in sec63,
                    f"6.3 {finding_id} 缺少作者依据",
                )
            review_entry = prior_reviews_by_id.get(finding_id)
            _ok(review_entry is not None, f"6.3 {finding_id} 找不到原评审回应")
            _ok(review_entry["reason"] in sec63, f"6.3 {finding_id} 缺少原评审回应")
            for evidence in review_entry["evidence"]:
                _ok(
                    evidence["ref"] in sec63 or evidence["quote"] in sec63,
                    f"6.3 {finding_id} 缺少原评审回应依据",
                )
    else:
        _ok("无。" in sec63, "6.3 无异议时应写“无。”")

    order, fields = _bullet_fields(sec64)
    _ok(order == SECTION64_LABELS, f"6.4 固定四行应为 {SECTION64_LABELS}，实际 {order}")
    budget = decision["budget"]
    adjustment_pairs: list[tuple[str, Any]] = []
    for record in kwargs.get("human_decisions", ()):
        if isinstance(record, Mapping):
            adjustment_pairs.append(
                (record.get("human_decision_id"), record.get("extra_revisions"))
            )
    for adjustment in kwargs.get("budget_adjustments", ()):
        if isinstance(adjustment, Mapping):
            adjustment_pairs.append(
                (adjustment.get("human_decision_id"), adjustment.get("extra_revisions"))
            )
    unique_extra: dict[str, int] = {}
    for record_id, amount in adjustment_pairs:
        if record_id is not None and isinstance(amount, int):
            unique_extra.setdefault(str(record_id), amount)
    extra_sum = sum(unique_extra.values())
    for label, expected_number in (
        ("周期内已进行的方案修改", budget["revisions_used"]),
        ("默认上限", budget["max_revisions"]),
    ):
        first_line = fields[label].splitlines()[0].strip()
        _ok(
            first_line == str(expected_number),
            f"6.4 {label} 应为 {expected_number}，实际 {fields[label]!r}",
        )
    remaining_line = fields["剩余"].splitlines()[0].strip()
    allowed_remaining = {str(budget["revisions_remaining"])}
    if extra_sum:
        allowed_remaining.add(str(max(0, budget["revisions_remaining"] + extra_sum)))
    _ok(
        remaining_line in allowed_remaining,
        f"6.4 剩余应为 {sorted(allowed_remaining)} 之一，实际 {fields['剩余']!r}",
    )

    adjustment_value = fields["人工追加或调整"]
    if adjustment_pairs:
        _ok(adjustment_value.strip() != "无。", "6.4 有预算调整时人工追加或调整不得写“无。”")
        for record_id, amount in adjustment_pairs:
            _ok(
                record_id is None or str(record_id) in adjustment_value,
                f"6.4 人工追加或调整缺少记录编号 {record_id!r}",
            )
            if amount is not None:
                _ok(
                    re.search(rf"(?<!\d){amount}(?!\d)", adjustment_value) is not None,
                    f"6.4 人工追加或调整缺少数字 {amount!r}",
                )
        for record_id in sorted(unique_extra):
            _ok(
                adjustment_value.count(record_id) == 1,
                f"6.4 人工追加或调整记录 {record_id} 应只出现一次"
                f"（human_decisions/budget_adjustments 去重），实际 {adjustment_value!r}",
            )
    else:
        _ok("无。" in adjustment_value, "6.4 无预算调整时应写“无。”")


def _check_derived_list_field(
    field_name: str,
    value: str,
    expected: list[tuple[str, str]],
    all_ids: set[str],
    label: str,
) -> None:
    expected_ids = [finding_id for finding_id, _segment in expected]
    if expected:
        _ok(
            "无。" not in value,
            f"{label} 第 7 节 {field_name} 有内容时不得写“无。”，实际 {value!r}",
        )
        for _finding_id, segment in expected:
            _ok(
                segment in value,
                f"{label} 第 7 节 {field_name} 应包含 {segment!r}，实际 {value!r}",
            )
        found_ids = FINDING_ID_RE.findall(value)
        _ok(
            found_ids == expected_ids,
            f"{label} 第 7 节 {field_name} 只应按序列出 {expected_ids}，实际 {found_ids}",
        )
        for finding_id in sorted(all_ids - set(expected_ids)):
            _ok(
                finding_id not in value,
                f"{label} 第 7 节 {field_name} 不得列出 {finding_id}（已关闭/未满足条件）",
            )
    else:
        _ok(
            value.strip() == "无。",
            f"{label} 第 7 节 {field_name} 无内容时应恰写“无。”，实际 {value!r}",
        )


def _check_section7(
    block: str,
    request: dict[str, Any],
    reviews: list[dict[str, Any]],
    decision: dict[str, Any],
    kwargs: dict[str, Any],
    api: Any,
    label: str = "",
) -> None:
    order, fields = _bullet_fields(block)
    _ok(order == SECTION7_LABELS, f"第 7 节固定六项应为 {SECTION7_LABELS}，实际 {order}")
    inputs = fields["规则用到的输入"]
    for review in reviews:
        _ok(
            review["review_id"] in inputs or _meta_present(inputs, review),
            f"第 7 节规则用到的输入缺少 {review['review_id']} 或评审版本/哈希",
        )
    _ok(
        decision["decision_id"] in inputs
        or _canonical_hash(decision) in inputs
        or _version(decision) in inputs
        or decision["schema_version"] in inputs,
        "第 7 节规则用到的输入缺少决定编号/版本",
    )
    _ok(
        api.POLICY_VERSION in fields["规则程序版本"],
        f"第 7 节规则程序版本应含 {api.POLICY_VERSION!r}",
    )
    rule_value = fields["触发结论的规则"]
    _ok(decision["rule_id"] in rule_value, f"第 7 节触发结论的规则缺少 {decision['rule_id']}")
    _ok(
        CJK_RE.search(rule_value) is not None,
        "第 7 节触发结论的规则应含中文命中条件说明",
    )
    tech_value = fields["技术失败"]
    tech_refs = [str(item) for item in kwargs.get("tech_failures", ())]
    if tech_refs:
        _ok(tech_value.strip() != "无。", "有技术失败时不得写“无。”")
        for ref in tech_refs:
            _ok(ref in tech_value, f"第 7 节技术失败缺少引用 {ref!r}")
    else:
        _ok("无。" in tech_value, "无技术失败时第 7 节应写“无。”")
    findings_by_id = _all_findings_by_id(request, reviews)
    open_findings: list[dict[str, Any]] = []
    for finding_id in decision["open_blocking_finding_ids"]:
        finding = findings_by_id.get(finding_id)
        _ok(
            finding is not None,
            f"{label} 第 7 节找不到开放阻断项 {finding_id} 的详情",
        )
        open_findings.append(finding)
    all_ids = set(findings_by_id)

    evidence_gaps: list[tuple[str, str]] = []
    for finding in open_findings:
        has_missing = (
            finding["category"].startswith("missing_")
            or bool(finding["missing_material"].strip())
            or any(evidence["source"] == "missing" for evidence in finding["evidence"])
        )
        if has_missing:
            detail = (
                finding["missing_material"]
                if finding["missing_material"].strip()
                else finding["claim"]
            )
            evidence_gaps.append((finding["id"], f"{finding['id']}：{detail}"))
    _check_derived_list_field(
        "证据不足",
        fields["证据不足"],
        evidence_gaps,
        all_ids,
        label,
    )

    author_response = request.get("author_response")
    if isinstance(author_response, Mapping):
        responded_ids = {item["finding_id"] for item in author_response["items"]}
    else:
        responded_ids = set()
    open_id_set = set(decision["open_blocking_finding_ids"])
    unanswered = [
        finding
        for finding in request["prior_blocking_findings"]
        if finding["id"] in open_id_set and finding["id"] not in responded_ids
    ]
    unanswered_expected = [
        (finding["id"], f"{finding['id']}：作者未回应") for finding in unanswered
    ]
    _check_derived_list_field(
        "作者未回应或材料未到",
        fields["作者未回应或材料未到"],
        unanswered_expected,
        all_ids,
        label,
    )

    for line in block.splitlines():
        if line.startswith("#"):
            lowered = line.casefold()
            _ok(
                not any(token in lowered for token in ("思维链", "隐藏思考", "thinking")),
                f"报告中不得出现隐藏思考章节：{line!r}",
            )


def _check_section8(
    api: Any,
    block: str,
    request: dict[str, Any],
    reviews: list[dict[str, Any]],
    decision: dict[str, Any],
    kwargs: dict[str, Any],
    label: str = "",
) -> None:
    rows = _check_header(block, ["原件", "位置或记录编号", "版本或哈希"], "第 8 节")
    labels = [row[0] for row in rows]
    _ok(labels == SECTION8_LABELS, f"第 8 节固定行应为 {SECTION8_LABELS}，实际 {labels}")
    row_map = {row[0]: row for row in rows}

    def row(label: str) -> list[str]:
        _ok(label in row_map, f"第 8 节缺少行：{label}")
        return row_map[label]

    evaluation_id = request["evaluation_id"]
    request_path = f"evaluations/{evaluation_id}/request.json"
    request_row = row("本轮请求")
    _ok(request_path in request_row[1], f"第 8 节本轮请求路径应为 {request_path}")
    _ok(_meta_present(request_row[2], request), "第 8 节本轮请求缺少版本或哈希")

    for seat in SEAT_ORDER:
        review = next(item for item in reviews if item["seat"] == seat)
        label = f"{SEAT_LABELS[seat]}评审"
        review_row = row(label)
        expected_path = f"evaluations/{evaluation_id}/reviews/{seat}.json"
        _ok(expected_path in review_row[1], f"第 8 节 {label} 路径应为 {expected_path}")
        _ok(
            _meta_present(review_row[2], review, allow_id=review["review_id"]),
            f"第 8 节 {label} 缺少版本或哈希",
        )

    decision_path = f"evaluations/{evaluation_id}/decision.json"
    decision_row = row("自动决定")
    _ok(decision_path in decision_row[1], f"第 8 节自动决定路径应为 {decision_path}")
    _ok(_meta_present(decision_row[2], decision), "第 8 节自动决定缺少版本或哈希")

    revision_row = row("修改要求")
    outcome = decision["outcome"]
    request_rev_ref = request.get("revision_request_ref")
    expected_revision_path = f"evaluations/{evaluation_id}/revision-request.json"
    if outcome == "revise":
        next_ref = decision["next_action"].get("revision_request_ref")
        _ok(
            next_ref == expected_revision_path,
            f"{label} 第 8 节 revise 决定的 revision_request_ref 应为 "
            f"{expected_revision_path}，实际 {next_ref!r}",
        )
        _ok(
            revision_row[1].strip() == expected_revision_path,
            f"{label} 第 8 节修改要求路径必须等于 {expected_revision_path}，"
            f"实际 {revision_row[1]!r}",
        )
        if request_rev_ref and request_rev_ref != expected_revision_path:
            _ok(
                request_rev_ref not in revision_row[1],
                f"{label} 第 8 节修改要求不得使用上一轮旧路径 {request_rev_ref}",
            )
        try:
            expected_revreq = api.build_revision_request(
                decision, reviews, prior_findings=request["prior_blocking_findings"]
            )
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"#43c {label} 第 8 节无法用 build_revision_request 构造期望修改要求："
                f"{type(exc).__name__}：{exc}"
            ) from None
        expected_revision_hash = _canonical_hash(expected_revreq)
        _ok(
            expected_revision_hash in revision_row[2],
            f"{label} 第 8 节修改要求版本/哈希必须含 {expected_revision_hash}，"
            f"实际 {revision_row[2]!r}",
        )
        _ok(
            _canonical_hash(decision) not in revision_row[2],
            f"{label} 第 8 节修改要求版本/哈希不得使用决定哈希",
        )
    else:
        _ok(
            revision_row[1].strip() == "不适用",
            f"{label} 第 8 节非 revise 时修改要求路径应写“不适用”，实际 {revision_row[1]!r}",
        )
        _ok(
            revision_row[2].strip() == "不适用",
            f"{label} 第 8 节非 revise 时修改要求版本/哈希应写“不适用”，实际 {revision_row[2]!r}",
        )
        _ok(
            "revision-request" not in revision_row[1],
            f"{label} 第 8 节非 revise 时修改要求不得引用旧 revision-request 路径",
        )
        _ok(
            _canonical_hash(decision) not in revision_row[2],
            f"{label} 第 8 节非 revise 时修改要求不得使用决定哈希",
        )
        if request_rev_ref:
            _ok(
                request_rev_ref not in revision_row[1],
                f"{label} 第 8 节非 revise 时修改要求不得使用旧路径 {request_rev_ref}",
            )

    author_row = row("作者回应")
    author_record = request.get("author_response")
    author_ref = request.get("author_response_ref")
    if isinstance(author_record, Mapping):
        if author_ref:
            expected_author_path = str(author_ref)
        else:
            previous_eval_id = author_record["evaluation_id"]
            expected_author_path = f"evaluations/{previous_eval_id}/author-response.json"
            if previous_eval_id != evaluation_id:
                _ok(
                    f"evaluations/{evaluation_id}/author-response.json" not in author_row[1],
                    f"{label} 第 8 节 author_response_ref 缺失时不得用本轮 "
                    f"evaluation_id={evaluation_id} 生成作者回应路径",
                )
        _ok(
            author_row[1].strip() == expected_author_path,
            f"{label} 第 8 节作者回应路径应为 {expected_author_path}，实际 {author_row[1]!r}",
        )
        expected_author_hash = _canonical_hash(author_record)
        _ok(
            expected_author_hash in author_row[2],
            f"{label} 第 8 节作者回应版本/哈希必须含 {expected_author_hash}，"
            f"实际 {author_row[2]!r}",
        )
        _ok(
            _canonical_hash(decision) not in author_row[2],
            f"{label} 第 8 节作者回应版本/哈希不得使用决定哈希",
        )
    else:
        _ok(
            author_row[1].strip() == "不适用",
            f"{label} 第 8 节无作者回应时路径应写“不适用”，实际 {author_row[1]!r}",
        )
        _ok(
            author_row[2].strip() == "不适用",
            f"{label} 第 8 节无作者回应时版本/哈希应写“不适用”，实际 {author_row[2]!r}",
        )
        if author_ref:
            _ok(
                author_ref not in author_row[1],
                f"{label} 第 8 节无作者回应记录时不得引用 {author_ref}",
            )

    human_decisions = list(kwargs.get("human_decisions", ()))
    human_row = row("人工决定")
    if human_decisions:
        for record in human_decisions:
            hd_id = record["human_decision_id"]
            _ok(hd_id in human_row[1], f"第 8 节人工决定缺少记录编号 {hd_id}")
            _ok("human-decisions" in human_row[1], "第 8 节人工决定缺少路径")
            _ok(
                str(record["evaluation_id"]) in human_row[1],
                "第 8 节人工决定路径缺少评价编号",
            )
            _ok(
                _meta_present(human_row[2], record)
                or record.get("proposal_hash", "") in human_row[2]
                or record.get("proposal_revision_id", "") in human_row[2],
                f"第 8 节人工决定 {hd_id} 缺少版本或哈希",
            )
    else:
        _ok("无。" in human_row[1], "第 8 节无人工决定时应写“无。”")
        _ok(
            "无。" in human_row[2] or "不适用" in human_row[2],
            "第 8 节无人工决定时版本/哈希应写“无。”或“不适用”",
        )

    tech_refs = [str(item) for item in kwargs.get("tech_failures", ())]
    calls_row = row("相关调用记录")
    if tech_refs:
        _ok("无。" not in calls_row[1], "有调用记录时相关调用记录不得写“无。”")
        joined = " ".join(calls_row)
        for ref in tech_refs:
            _ok(ref in joined, f"第 8 节相关调用记录缺少 {ref!r}")
    else:
        _ok("无。" in calls_row[1], "第 8 节无调用记录时应写“无。”")
        _ok(
            "不适用" in calls_row[2] or "无。" in calls_row[2],
            "第 8 节无调用记录时版本/哈希应写“不适用”或“无。”",
        )


def _check_headings(text: str, request: dict[str, Any]) -> None:
    lines = text.splitlines()
    _ok(len(lines) >= 5, "报告输出过短")
    _ok(
        lines[0] == "report_type: evaluation",
        f"首行 YAML 应为 report_type: evaluation，实际 {lines[0]!r}",
    )
    _ok(
        lines[1] == "report_version: se.evaluation.report.v1",
        f"第二行 YAML 应为 report_version: se.evaluation.report.v1，实际 {lines[1]!r}",
    )
    _ok(
        lines[2] == f"evaluation_id: {request['evaluation_id']}",
        f"第三行 YAML 应为 evaluation_id: {request['evaluation_id']}，实际 {lines[2]!r}",
    )
    _ok(lines[3] == "", "YAML 头后应有空行")
    _ok(lines[4] == "# 多智能体评价报告", f"固定一级标题应紧随其后，实际 {lines[4]!r}")
    h2_order, _sections = _split_sections(text)
    _ok(h2_order == H2_HEADINGS, f"二级标题应为 {H2_HEADINGS}，实际 {h2_order}")
    h3_order: list[str] = []
    h1_order: list[str] = []
    for line in lines:
        if line.startswith("# "):
            h1_order.append(line)
        elif line.startswith("### "):
            h3_order.append(line)
    _ok(h1_order == ["# 多智能体评价报告"], f"一级标题应唯一，实际 {h1_order}")
    _ok(h3_order == H3_HEADINGS, f"三级标题应为 {H3_HEADINGS}，实际 {h3_order}")
    for line in lines:
        if line.startswith("#"):
            lowered = line.casefold()
            _ok(
                not any(token in lowered for token in ("思维链", "隐藏思考", "thinking")),
                f"不得出现模板之外的思考章节：{line!r}",
            )


def _check_scenario(api: Any, name: str, scenario: dict[str, Any]) -> str:
    request = scenario["request"]
    reviews = scenario["reviews"]
    decision = scenario["decision"]
    kwargs = scenario["kwargs"]

    out = _call_render(api, request, reviews, decision, name, **kwargs)
    out_again = _call_render(api, request, reviews, decision, name, **kwargs)
    _ok(out == out_again, f"{name}：重复渲染结果不是逐字节一致")
    _ok(out.encode("utf-8") == out_again.encode("utf-8"), f"{name}：UTF-8 字节不一致")

    _check_headings(out, request)
    h2_order, sections = _split_sections(out)
    _ok(h2_order == H2_HEADINGS, f"{name}：二级标题顺序异常")
    _ok(
        set(sections) == set(H2_HEADINGS),
        f"{name}：出现模板之外的二级章节：{sorted(set(sections) - set(H2_HEADINGS))}",
    )
    reviews_by_seat = {review["seat"]: review for review in reviews}
    _check_section1(api, sections["## 1. 本轮评价是什么"], request, reviews_by_seat)
    _check_section2(sections["## 2. 自动结论与下一步"], decision)

    h3_3, sub3 = _split_h3(sections["## 3. 需要处理的问题"])
    _ok(
        h3_3 == H3_HEADINGS[:2],
        f"{name}：第 3 节小节应为 {H3_HEADINGS[:2]}，实际 {h3_3}",
    )
    findings_by_id = _all_findings_by_id(request, reviews)
    _check_section3(sections["## 3. 需要处理的问题"], sub3, decision, findings_by_id)
    _check_section4(sections["## 4. 待人工决定"], decision, findings_by_id)
    h3_5, sub5 = _split_h3(sections["## 5. 各评审席位的意见"])
    _ok(
        h3_5 == H3_HEADINGS[2:5],
        f"{name}：第 5 节小节应为 {H3_HEADINGS[2:5]}，实际 {h3_5}",
    )
    _check_section5(sub5, reviews_by_seat, request)
    h3_6, sub6 = _split_h3(sections["## 6. 与上一轮相比"])
    _ok(
        h3_6 == H3_HEADINGS[5:9],
        f"{name}：第 6 节小节应为 {H3_HEADINGS[5:9]}，实际 {h3_6}",
    )
    _check_section6(sub6, request, reviews, reviews_by_seat, decision, kwargs)
    _check_section7(
        sections["## 7. 决定依据与待补事项"],
        request,
        reviews,
        decision,
        kwargs,
        api,
        label=name,
    )
    _check_section8(
        api,
        sections["## 8. 去哪里核对原件"],
        request,
        reviews,
        decision,
        kwargs,
        label=name,
    )
    return out


def _call_render(
    api: Any,
    request: dict[str, Any],
    reviews: Any,
    decision: dict[str, Any],
    label: str,
    **kwargs: Any,
) -> str:
    snapshot = copy.deepcopy((request, reviews, decision, kwargs))
    try:
        result = api.render_evaluation_report(request, reviews, decision, **kwargs)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43c {label}：render_evaluation_report 抛出 {type(exc).__name__}：{exc}"
        ) from None
    _ok(
        isinstance(result, str),
        f"{label}：render_evaluation_report 必须返回 str，实际 {type(result).__name__}",
    )
    _ok(bool(result.strip()), f"{label}：render_evaluation_report 返回空文本")
    _ok(
        (request, reviews, decision, kwargs) == snapshot,
        f"{label}：render_evaluation_report 修改了输入",
    )
    return result


def _check_layout_stability(
    api: Any, scenarios: dict[str, dict[str, Any]], outputs: dict[str, str]
) -> None:
    skeleton: tuple[Any, ...] | None = None
    for name, out in outputs.items():
        h2_order, sections = _split_sections(out)
        h3_all = [line for line in out.splitlines() if line.startswith("### ")]
        h1_all = [line for line in out.splitlines() if line.startswith("# ")]
        sec1_rows = _row_labels(sections["## 1. 本轮评价是什么"])
        sec2_rows = _row_labels(sections["## 2. 自动结论与下一步"])
        sec8_labels = [row[0] for row in _table(sections["## 8. 去哪里核对原件"])[1]]
        h3_6, sub6 = _split_h3(sections["## 6. 与上一轮相比"])
        _ok(h3_6 == H3_HEADINGS[5:9], f"{name}：第 6 节小节顺序异常")
        sec64_order, _ = _bullet_fields(sub6["### 6.4 修改次数"])
        sec7_order, _ = _bullet_fields(sections["## 7. 决定依据与待补事项"])
        current = (
            tuple(h1_all),
            tuple(h2_order),
            tuple(h3_all),
            tuple(sec1_rows),
            tuple(sec2_rows),
            tuple(sec8_labels),
            tuple(sec64_order),
            tuple(sec7_order),
        )
        if skeleton is None:
            skeleton = current
        else:
            _ok(current == skeleton, f"{name}：仅改变结论/轮次/方案时固定版式发生变化")
        _ok(sec1_rows == SECTION1_LABELS, f"{name}：第 1 节行标签漂移")
        _ok(sec2_rows == SECTION2_LABELS, f"{name}：第 2 节行标签漂移")
        _ok(sec8_labels == SECTION8_LABELS, f"{name}：第 8 节行标签漂移")
        _ok(sec64_order == SECTION64_LABELS, f"{name}：6.4 行标签漂移")
        _ok(sec7_order == SECTION7_LABELS, f"{name}：第 7 节行标签漂移")
    _ok(skeleton is not None, "缺少报告骨架")


def _check_determinism_and_mapping_orders(api: Any, scenarios: dict[str, dict[str, Any]]) -> None:
    for scenario_name in ("revise_r1", "rework_needs_r2"):
        scenario = scenarios[scenario_name]
        request = scenario["request"]
        reviews = scenario["reviews"]
        decision = scenario["decision"]
        kwargs = scenario["kwargs"]
        expected = _call_render(
            api,
            copy.deepcopy(request),
            copy.deepcopy(reviews),
            copy.deepcopy(decision),
            f"{scenario_name} list fixed order",
            **copy.deepcopy(kwargs),
        )
        by_seat = {review["seat"]: review for review in reviews}
        mapping = {
            "delivery": copy.deepcopy(by_seat["delivery"]),
            "requirement": copy.deepcopy(by_seat["requirement"]),
            "feasibility": copy.deepcopy(by_seat["feasibility"]),
        }
        from_mapping = _call_render(
            api,
            copy.deepcopy(request),
            mapping,
            copy.deepcopy(decision),
            f"{scenario_name} mapping delivery-first",
            **copy.deepcopy(kwargs),
        )
        _ok(
            from_mapping == expected,
            f"{scenario_name}：reviews mapping 与 list 固定顺序输出不一致",
        )
        mapping2 = {
            "feasibility": copy.deepcopy(by_seat["feasibility"]),
            "delivery": copy.deepcopy(by_seat["delivery"]),
            "requirement": copy.deepcopy(by_seat["requirement"]),
        }
        from_mapping2 = _call_render(
            api,
            copy.deepcopy(request),
            mapping2,
            copy.deepcopy(decision),
            f"{scenario_name} mapping feasibility-first",
            **copy.deepcopy(kwargs),
        )
        _ok(from_mapping2 == expected, f"{scenario_name}：mapping 键顺序影响输出")
        permuted_list = [
            copy.deepcopy(by_seat["delivery"]),
            copy.deepcopy(by_seat["requirement"]),
            copy.deepcopy(by_seat["feasibility"]),
        ]
        from_list = _call_render(
            api,
            copy.deepcopy(request),
            permuted_list,
            copy.deepcopy(decision),
            f"{scenario_name} list permuted",
            **copy.deepcopy(kwargs),
        )
        _ok(from_list == expected, f"{scenario_name}：reviews list 顺序影响输出")


def _check_purity(api: Any, scenarios: dict[str, dict[str, Any]]) -> None:
    scenario = scenarios["pass_r1"]
    original_cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            _call_render(
                api,
                copy.deepcopy(scenario["request"]),
                copy.deepcopy(scenario["reviews"]),
                copy.deepcopy(scenario["decision"]),
                "purity",
            )
            _ok(
                not list(Path(tmp).iterdir()),
                "render_evaluation_report 必须为纯函数，不得写入文件",
            )
        finally:
            os.chdir(original_cwd)


def _fresh(scenario: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    return (
        copy.deepcopy(scenario["request"]),
        copy.deepcopy(scenario["reviews"]),
        copy.deepcopy(scenario["decision"]),
    )


def _expect_report_error(
    api: Any,
    request: Any,
    reviews: Any,
    decision: Any,
    label: str,
    *,
    terms: tuple[str, ...] = (),
    kwargs: dict[str, Any] | None = None,
) -> None:
    extra = kwargs or {}
    try:
        result = api.render_evaluation_report(request, reviews, decision, **extra)
    except api.EvaluationReportError as exc:
        message = str(exc).strip()
        _ok(bool(message), f"{label}：EvaluationReportError 消息为空")
        _ok(isinstance(exc, ValueError), f"{label}：EvaluationReportError 必须是 ValueError 子类")
        if terms:
            lowered = message.casefold()
            _ok(
                any(term.casefold() in lowered for term in terms),
                f"{label}：错误消息应指出缺失/不匹配（期望包含 {terms!r} 之一），实际 {message!r}",
            )
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43c {label}：期望 EvaluationReportError，实际抛出 {type(exc).__name__}：{exc}"
        ) from None
    raise AssertionError(
        f"#43c {label}：期望 EvaluationReportError，实际返回 {type(result).__name__}"
    )


def _other_hash(api: Any) -> str:
    return api.canonical_hash({"other": "different"})


def _check_error_paths(api: Any, scenarios: dict[str, dict[str, Any]]) -> None:
    base = scenarios["pass_r1"]

    # 缺少字段
    request, reviews, decision = _fresh(base)
    request.pop("run_id")
    _expect_report_error(
        api, request, reviews, decision, "E20 request 缺 run_id", terms=("run_id", "missing", "缺")
    )
    request, reviews, decision = _fresh(base)
    request.pop("evaluation_id")
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 request 缺 evaluation_id",
        terms=("evaluation_id", "missing", "缺"),
    )
    request, reviews, decision = _fresh(base)
    reviews[1].pop("status")
    _expect_report_error(
        api, request, reviews, decision, "E20 review 缺 status", terms=("status", "missing", "缺")
    )
    request, reviews, decision = _fresh(base)
    decision.pop("outcome")
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 缺 outcome",
        terms=("outcome", "missing", "缺"),
    )

    # 错误 schema_version / 模板版本 / 计划模板版本
    request, reviews, decision = _fresh(base)
    request["schema_version"] = "se.evaluation.request.v2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 request 错误 schema_version",
        terms=("schema_version", "schema", "版本", "不一致"),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["schema_version"] = "se.evaluation.review.v2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review 错误 schema_version",
        terms=("schema_version", "schema", "版本", "不一致"),
    )
    request, reviews, decision = _fresh(base)
    decision["schema_version"] = "se.evaluation.decision.v2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 错误 schema_version",
        terms=("schema_version", "schema", "版本", "不一致"),
    )
    request, reviews, decision = _fresh(base)
    request["template_version"] = "se.evaluation.report.v2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 request.template_version 非冻结常量",
        terms=("template_version", "模板", "版本", "不一致"),
    )
    request, reviews, decision = _fresh(base)
    request["plan"]["template_version"] = "se.evaluation.report.v2"
    request["plan_ref"]["content_hash"] = _canonical_hash(request["plan"])
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 plan.template_version 不一致",
        terms=("template_version", "模板", "版本", "plan", "计划", "不一致"),
    )
    request, reviews, decision = _fresh(base)
    request["plan"]["schema_version"] = "se.evaluation.plan.v2"
    request["plan_ref"]["content_hash"] = _canonical_hash(request["plan"])
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 plan 错误 schema_version",
        terms=("schema_version", "schema", "版本", "plan", "计划"),
    )

    # goal_ref / plan_ref / proposal 哈希与版本不一致
    request, reviews, decision = _fresh(base)
    request["goal_ref"]["version"] = "deadbeef"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 goal_ref version 与 goal_snapshot 不一致",
        terms=("goal_ref", "goal", "目标", "version", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["goal_ref"]["content_hash"] = _other_hash(api)
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 goal_ref content_hash 与 goal_snapshot 不一致",
        terms=("goal_ref", "goal", "目标", "hash", "哈希", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["plan_ref"]["content_hash"] = _other_hash(api)
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 plan_ref content_hash 与 plan 不一致",
        terms=("plan_ref", "plan", "计划", "hash", "哈希", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["plan"]["max_revisions"] = 1
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 plan 内容变更导致 plan_ref 哈希不一致",
        terms=("plan_ref", "plan", "计划", "hash", "哈希", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["plan_ref"]["policy_version"] = "se-evaluation-policy-v2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 plan_ref policy_version 不一致",
        terms=("plan_ref", "policy_version", "policy", "规则", "版本", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["proposal"]["content_hash"] = _proposal_hash(2)
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 proposal.content_hash 与 full_text 不一致",
        terms=("proposal", "content_hash", "hash", "哈希", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["proposal"]["full_text"] = PROPOSAL_TEXTS[2]
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 proposal full_text 变更导致哈希不一致",
        terms=("proposal", "content_hash", "hash", "哈希", "不一致", "不匹配", "不符"),
    )
    request, reviews, decision = _fresh(base)
    request["proposal"]["content_hash"] = "sha256:zzzz"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 proposal content_hash 格式非法",
        terms=("proposal", "content_hash", "hash", "哈希", "schema", "格式", "不一致"),
    )

    # reviews 数量/席位/形态错误
    request, reviews, decision = _fresh(base)
    _expect_report_error(
        api,
        request,
        reviews[:2],
        decision,
        "E20 reviews 少一份",
        terms=("review", "reviews", "评审", "3", "数量", "seat", "席位"),
    )
    request, reviews, decision = _fresh(base)
    _expect_report_error(
        api,
        request,
        reviews + [copy.deepcopy(reviews[2])],
        decision,
        "E20 reviews 多一份",
        terms=("review", "reviews", "评审", "3", "数量", "seat", "席位"),
    )
    request, reviews, decision = _fresh(base)
    _expect_report_error(
        api,
        request,
        [reviews[0], copy.deepcopy(reviews[0]), reviews[2]],
        decision,
        "E20 reviews 重复席位",
        terms=("review", "reviews", "评审", "seat", "席位", "重复", "duplicate", "唯一"),
    )
    request, reviews, decision = _fresh(base)
    _expect_report_error(
        api,
        request,
        {"requirement": reviews[0], "feasibility": reviews[1]},
        decision,
        "E20 reviews mapping 缺席位",
        terms=("review", "reviews", "评审", "seat", "席位", "missing", "缺", "3"),
    )
    request, reviews, decision = _fresh(base)
    _expect_report_error(
        api,
        request,
        {
            "requirement": reviews[0],
            "feasibility": reviews[1],
            "delivery": reviews[2],
            "extra": copy.deepcopy(reviews[2]),
        },
        decision,
        "E20 reviews mapping 多出未知席位",
        terms=("review", "reviews", "评审", "seat", "席位", "extra", "key", "映射", "3"),
    )

    # review 绑定与字段错误
    request, reviews, decision = _fresh(base)
    reviews[2]["evaluation_id"] = "eval-0002"
    reviews[2]["review_id"] = "eval-0002/delivery/R1"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review evaluation_id 与 request 不一致",
        terms=("evaluation_id", "review", "评审", "不一致", "不匹配", "不符", "mismatch"),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["cycle_id"] = "ecycle-0002"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review cycle_id 与 request 不一致",
        terms=(
            "cycle_id",
            "cycle",
            "周期",
            "review",
            "评审",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["round_no"] = 2
    reviews[2]["review_id"] = "eval-0001/delivery/R2"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review round_no 与 request 不一致",
        terms=("round_no", "round", "轮", "review", "评审", "不一致", "不匹配", "不符", "mismatch"),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["target"] = {
        "proposal_revision_id": "proposal-0001-r2",
        "content_hash": _proposal_hash(2),
    }
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review target 与 request 不一致",
        terms=(
            "target",
            "目标",
            "revision",
            "hash",
            "review",
            "评审",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["target"]["content_hash"] = _proposal_hash(2)
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review target.content_hash 与 request 不一致",
        terms=(
            "target",
            "目标",
            "revision",
            "hash",
            "review",
            "评审",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["plan_ref"]["content_hash"] = _other_hash(api)
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review plan_ref 与 request 不一致",
        terms=(
            "plan_ref",
            "plan",
            "计划",
            "hash",
            "review",
            "评审",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["plan_ref"]["plan_id"] = "evalplan-0002"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review plan_ref.plan_id 与计划不一致",
        terms=(
            "plan_ref",
            "plan",
            "计划",
            "plan_id",
            "review",
            "评审",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    reviews[2]["review_id"] = "eval-0001/delivery/R9"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 review review_id 错误",
        terms=("review_id", "review", "评审", "不一致", "不匹配", "不符", "mismatch"),
    )

    # decision 绑定、枚举、规则与预算错误
    request, reviews, decision = _fresh(base)
    decision["evaluation_id"] = "eval-0002"
    decision["decision_id"] = "evaldec-0002"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision evaluation_id 与 request 不一致",
        terms=("evaluation_id", "decision", "决定", "不一致", "不匹配", "不符", "mismatch"),
    )
    request, reviews, decision = _fresh(base)
    decision["cycle_id"] = "ecycle-0002"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision cycle_id 与 request 不一致",
        terms=(
            "cycle_id",
            "cycle",
            "周期",
            "decision",
            "决定",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    decision["round_no"] = 2
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision round_no 与 request 不一致",
        terms=(
            "round_no",
            "round",
            "轮",
            "decision",
            "决定",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    decision["target"] = {
        "proposal_revision_id": "proposal-0001-r2",
        "content_hash": _proposal_hash(2),
    }
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision target 与 request 不一致",
        terms=(
            "target",
            "目标",
            "revision",
            "hash",
            "decision",
            "决定",
            "不一致",
            "不匹配",
            "不符",
            "mismatch",
        ),
    )
    request, reviews, decision = _fresh(base)
    decision["decision_id"] = "evaldec-0002"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision decision_id 与 evaluation_id 不一致",
        terms=("decision_id", "decision", "决定", "不一致", "不匹配", "不符", "mismatch"),
    )
    request, reviews, decision = _fresh(base)
    decision["outcome"] = "terminate"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 非法 outcome",
        terms=("outcome", "decision", "决定", "enum", "非法", "不合法"),
    )
    request, reviews, decision = _fresh(base)
    decision["rule_id"] = "R1"
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 非法 rule_id",
        terms=("rule_id", "rule", "规则", "decision", "决定", "enum", "非法", "不合法"),
    )
    request, reviews, decision = _fresh(base)
    decision["outcome"] = "needs_human"
    decision["reason_codes"] = ["HUMAN_OWNER_DECISION"]
    decision["rule_id"] = "R4"
    decision["next_action"] = {
        "type": "needs_human",
        "evaluation_report_ref": "evaluations/eval-0001/evaluation.md",
    }
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision outcome/rule/reason 不一致",
        terms=(
            "rule_id",
            "rule",
            "table",
            "outcome",
            "reason",
            "decision",
            "规则",
            "决定",
            "不一致",
            "不匹配",
        ),
    )
    request, reviews, decision = _fresh(base)
    decision["reason_codes"] = ["BOGUS_REASON"]
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 非法 reason_codes",
        terms=("reason_codes", "reason", "原因", "enum", "非法", "不合法"),
    )
    request, reviews, decision = _fresh(base)
    decision["budget"]["revisions_remaining"] = 99
    _expect_report_error(
        api,
        request,
        reviews,
        decision,
        "E20 decision 非法 budget",
        terms=("budget", "预算", "revisions_remaining", "不一致", "不合法"),
    )

    # 非 mapping / 类型错误必须转成 EvaluationReportError，不泄漏 TypeError/AttributeError
    malformed_cases: list[tuple[str, Any, Any, Any, tuple[str, ...]]] = [
        (
            "E20 request=None",
            None,
            base["reviews"],
            base["decision"],
            ("request", "请求", "mapping", "obj", "类型"),
        ),
        (
            "E20 request=[]",
            [],
            base["reviews"],
            base["decision"],
            ("request", "请求", "mapping", "obj", "类型"),
        ),
        (
            "E20 request='x'",
            "x",
            base["reviews"],
            base["decision"],
            ("request", "请求", "mapping", "obj", "类型"),
        ),
        (
            "E20 decision=None",
            base["request"],
            base["reviews"],
            None,
            ("decision", "决定", "mapping", "obj", "类型"),
        ),
        (
            "E20 decision=[]",
            base["request"],
            base["reviews"],
            [],
            ("decision", "决定", "mapping", "obj", "类型"),
        ),
    ]
    for label, req, revs, dec, terms in malformed_cases:
        _expect_report_error(api, req, revs, dec, label, terms=terms)
    for label, revs in (
        ("E20 reviews=None", None),
        ("E20 reviews=123", 123),
        ("E20 reviews='abc'", "abc"),
        ("E20 reviews=[review, None, review]", [base["reviews"][0], None, base["reviews"][2]]),
        (
            "E20 reviews mapping 值 None",
            {
                "requirement": base["reviews"][0],
                "feasibility": None,
                "delivery": base["reviews"][2],
            },
        ),
        ("E20 reviews 元素非 mapping", [base["reviews"][0], [], base["reviews"][2]]),
    ):
        _expect_report_error(
            api,
            copy.deepcopy(base["request"]),
            revs,
            copy.deepcopy(base["decision"]),
            label,
            terms=("review", "reviews", "评审", "mapping", "list", "obj", "类型", "3"),
        )

    # 错误路径也不得写文件。
    original_cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            request, reviews, decision = _fresh(base)
            request["proposal"]["content_hash"] = _other_hash(api)
            _expect_report_error(
                api,
                request,
                reviews,
                decision,
                "E20 错误路径纯函数",
                terms=("proposal", "hash", "哈希", "不一致"),
            )
            _ok(
                not list(Path(tmp).iterdir()),
                "E20 错误路径 render_evaluation_report 不得写入文件",
            )
        finally:
            os.chdir(original_cwd)


def main() -> None:
    api = evaluation
    _require_api(api)
    _check_signature(api)
    scenarios = _build_scenarios(api)
    outputs: dict[str, str] = {}
    for name, scenario in scenarios.items():
        outputs[name] = _check_scenario(api, name, scenario)
    _check_layout_stability(api, scenarios, outputs)
    _check_determinism_and_mapping_orders(api, scenarios)
    _check_purity(api, scenarios)
    _check_error_paths(api, scenarios)
    print(
        "OK #43c evaluation-report：E19/E20 固定模板（三结论×首轮/返工）、"
        "多视图/映射确定性、纯函数与错误路径全部通过"
    )


if __name__ == "__main__":
    main()
