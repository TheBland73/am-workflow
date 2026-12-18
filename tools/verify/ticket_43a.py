#!/usr/bin/env python3
"""#43a 验收：evaluation-models（D-098 非实现方独立编写）。

仅经包根公开 API ``se.evaluation``（stdlib 之外不导入任何其它模块，尤其不导入
``se.evaluation._internal``）校验：

- 公开常量、异常基类与公开函数存在且可调用；
- ``content_hash`` / ``canonical_hash`` / ``version_of`` 的确定性、CRLF 归一、
  键序无关与已知 SHA-256 向量；
- ``default_evaluation_plan`` 的默认/自定义预算及对 ``validate_record`` 的合法性；
- 12 类记录的合法样例（含嵌套 Finding/Evidence/prior_finding_reviews、
  author_response 三种 action、human accept 豁免、acceptance 三种 kind）、
  输入不被 mutate、JSON 往返仍合法；
- 逐项非法变异、错误 schema_version / 未知顶层字段 / 缺失字段、非 mapping
  顶层类型与未知 kind 均 raise ``EvaluationContractError``（ValueError 子类）。

未实现时（基线）导入失败会被捕获并转成 ``AssertionError("#43a 未实现：...")``，
不会泄漏 ``ImportError`` / ``ModuleNotFoundError``。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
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
    raise AssertionError(f"#43a 未实现：se.evaluation 缺少（导入失败：{exc}）") from None

REQUIRED_EXPORTS = (
    "EVALUATION_SEATS",
    "SEAT_LABELS",
    "POLICY_VERSION",
    "CHECKLIST_VERSION",
    "REPORT_TEMPLATE_VERSION",
    "MAX_REVISIONS",
    "SCHEMA_VERSIONS",
    "HUMAN_DECISION_TYPES",
    "REASON_CODES",
    "EvaluationContractError",
    "ImmutabilityError",
    "content_hash",
    "canonical_hash",
    "version_of",
    "validate_record",
    "default_evaluation_plan",
)

EXPECTED_SCHEMA_VERSIONS = {
    "goal_snapshot": "se.evaluation.goal.v1",
    "proposal_revision": "se.evaluation.proposal_revision.v1",
    "evaluation_plan": "se.evaluation.plan.v1",
    "evaluation_request": "se.evaluation.request.v1",
    "input_snapshot": "se.evaluation.input_snapshot.v1",
    "review": "se.evaluation.review.v1",
    "decision": "se.evaluation.decision.v1",
    "revision_request": "se.evaluation.revision_request.v1",
    "author_response": "se.evaluation.author_response.v1",
    "human_decision": "se.evaluation.human_decision.v1",
    "acceptance_record": "se.evaluation.acceptance_record.v1",
}
EXPECTED_SEATS = ("requirement", "feasibility", "delivery")
EXPECTED_SEAT_LABELS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
EXPECTED_HUMAN_DECISIONS = ("accept", "request_revision", "terminate", "retry_evaluation")
EXPECTED_REASON_CODES = (
    "PASS_NO_OPEN_BLOCKING",
    "REVISE_BLOCKING_FINDINGS",
    "HUMAN_OWNER_DECISION",
    "HUMAN_DISPUTE_UNRESOLVED",
    "HUMAN_NO_PROGRESS",
    "HUMAN_REVISION_BUDGET_EXHAUSTED",
)
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

PROPOSAL_TEXT_R1 = "# 建设方案\n\n## Context\n\n离线同步。\n"
PROPOSAL_TEXT_R2 = "# 建设方案\n\n## Context\n\n离线同步，补充冲突判定规则。\n"
PROPOSAL_HASH_R1 = "sha256:" + hashlib.sha256(PROPOSAL_TEXT_R1.encode("utf-8")).hexdigest()
PROPOSAL_HASH_R2 = "sha256:" + hashlib.sha256(PROPOSAL_TEXT_R2.encode("utf-8")).hexdigest()
ISO_NOW = "2026-12-19T00:00:00+00:00"


def _expected_content_hash(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _expected_canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _expected_version(value: Any) -> str:
    return _expected_canonical_hash(value).split(":", 1)[1][:8]


def _ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(f"#43a {message}")


def _expect_error(api: Any, kind: str, record: Any, label: str) -> None:
    err_cls = api.EvaluationContractError
    try:
        api.validate_record(kind, record)
    except err_cls:
        return
    except ValueError as exc:
        raise AssertionError(
            f"#43a {label}：期望 EvaluationContractError（ValueError 子类），"
            f"实际抛出 ValueError：{exc}"
        ) from None
    except Exception as exc:  # noqa: BLE001 - verify script must surface a red AssertionError
        raise AssertionError(
            f"#43a {label}：期望 EvaluationContractError，实际抛出 {type(exc).__name__}：{exc}"
        ) from None
    raise AssertionError(f"#43a {label}：非法记录未被拒绝")


def _accept(api: Any, kind: str, record: Any, label: str) -> None:
    before = copy.deepcopy(record)
    try:
        result = api.validate_record(kind, record)
    except Exception as exc:  # noqa: BLE001 - any rejection of a valid record is a red failure
        raise AssertionError(
            f"#43a 合法记录被拒绝 [{kind}] {label}：{type(exc).__name__}：{exc}"
        ) from None
    _ok(record == before, f"validate_record 修改了输入记录 [{kind}] {label}")
    _ok(result is None, f"validate_record 应返回 None [{kind}] {label}，实际返回 {result!r}")


def _accept_roundtrip(api: Any, kind: str, record: Any, label: str) -> None:
    _accept(api, kind, record, label)
    roundtripped = json.loads(json.dumps(record, ensure_ascii=False))
    _accept(api, kind, roundtripped, f"{label}（JSON 往返）")


def _with(base: Any, **updates: Any) -> Any:
    result = copy.deepcopy(base)
    result.update(updates)
    return result


def _without(base: Any, key: str) -> Any:
    result = copy.deepcopy(base)
    result.pop(key)
    return result


def _require_api(api: Any) -> None:
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(api, name)]
    if missing:
        raise AssertionError(f"#43a 未实现：se.evaluation 缺少公开导出：{', '.join(missing)}")
    _ok(getattr(api, "__name__", None) == "se.evaluation", "导入对象必须是包根 se.evaluation")
    for name in (
        "content_hash",
        "canonical_hash",
        "version_of",
        "validate_record",
        "default_evaluation_plan",
    ):
        _ok(callable(getattr(api, name)), f"se.evaluation.{name} 必须可调用")
    err_cls = api.EvaluationContractError
    _ok(
        isinstance(err_cls, type) and issubclass(err_cls, ValueError),
        "EvaluationContractError 必须是 ValueError 子类",
    )
    imm_cls = api.ImmutabilityError
    _ok(
        isinstance(imm_cls, type) and issubclass(imm_cls, (err_cls, ValueError)),
        "ImmutabilityError 必须是 EvaluationContractError 或 ValueError 子类",
    )
    _ok(hasattr(api, "__all__"), "se.evaluation 必须显式定义 __all__")
    all_names = api.__all__
    _ok(
        isinstance(all_names, (list, tuple)) and all(isinstance(name, str) for name in all_names),
        "__all__ 必须是字符串列表或元组",
    )
    _ok("annotations" not in all_names, "__all__ 不得包含 annotations")
    missing_public = [name for name in REQUIRED_EXPORTS if name not in all_names]
    _ok(
        not missing_public,
        f"__all__ 缺少公开导出：{', '.join(missing_public)}",
    )
    _ok(
        api.EVALUATION_SEATS == EXPECTED_SEATS,
        f"EVALUATION_SEATS 应为 {EXPECTED_SEATS!r}，实际 {api.EVALUATION_SEATS!r}",
    )
    _ok(isinstance(api.SEAT_LABELS, Mapping), "SEAT_LABELS 必须是映射")
    _ok(
        dict(api.SEAT_LABELS) == EXPECTED_SEAT_LABELS,
        f"SEAT_LABELS 不符：{dict(api.SEAT_LABELS)!r}",
    )
    _ok(api.POLICY_VERSION == "se-evaluation-policy-v1", "POLICY_VERSION 不符")
    _ok(api.CHECKLIST_VERSION == "se-evaluation-checks-v1", "CHECKLIST_VERSION 不符")
    _ok(
        api.REPORT_TEMPLATE_VERSION == "se.evaluation.report.v1",
        "REPORT_TEMPLATE_VERSION 不符",
    )
    _ok(api.MAX_REVISIONS == 2, f"MAX_REVISIONS 应为 2，实际 {api.MAX_REVISIONS!r}")
    _ok(isinstance(api.SCHEMA_VERSIONS, Mapping), "SCHEMA_VERSIONS 必须是映射")
    for kind, version in EXPECTED_SCHEMA_VERSIONS.items():
        _ok(
            api.SCHEMA_VERSIONS.get(kind) == version,
            f"SCHEMA_VERSIONS[{kind!r}] 应为 {version!r}，实际 {api.SCHEMA_VERSIONS.get(kind)!r}",
        )
    _ok(
        api.HUMAN_DECISION_TYPES == EXPECTED_HUMAN_DECISIONS,
        f"HUMAN_DECISION_TYPES 应为 {EXPECTED_HUMAN_DECISIONS!r}，"
        f"实际 {api.HUMAN_DECISION_TYPES!r}",
    )
    _ok(isinstance(api.REASON_CODES, (tuple, list, set, frozenset)), "REASON_CODES 必须是集合")
    _ok(
        set(api.REASON_CODES) == set(EXPECTED_REASON_CODES),
        f"REASON_CODES 应恰好包含 6 个原因代码，实际 {tuple(api.REASON_CODES)!r}",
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


def _plan() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.plan.v1",
        "plan_id": "evalplan-0001",
        "policy_version": "se-evaluation-policy-v1",
        "checklist_version": "se-evaluation-checks-v1",
        "template_version": "se.evaluation.report.v1",
        "max_revisions": 2,
        "seats": ["requirement", "feasibility", "delivery"],
        "severity_levels": ["blocking", "advisory"],
        "finding_kinds": ["fixable", "owner_decision"],
        "finding_statuses": ["open", "resolved", "withdrawn", "waived"],
        "seat_checks": {
            "requirement": [{"id": "requirement-01", "description": "检查目标覆盖"}],
            "feasibility": [{"id": "feasibility-01", "description": "检查技术风险"}],
            "delivery": [{"id": "delivery-01", "description": "检查交付验证"}],
        },
    }


def _goal_ref(goal: Mapping[str, Any] | None = None) -> dict[str, Any]:
    record = _goal() if goal is None else dict(goal)
    return {
        "goal_id": record["goal_id"],
        "version": _expected_version(record),
        "content_hash": _expected_canonical_hash(record),
        "path": "targets/goal.json",
    }


def _plan_ref(plan: Mapping[str, Any] | None = None) -> dict[str, Any]:
    record = _plan() if plan is None else dict(plan)
    return {
        "plan_id": "evalplan-0001",
        "policy_version": "se-evaluation-policy-v1",
        "content_hash": _expected_canonical_hash(record),
    }


def _proposal_revision(revision_no: int = 1) -> dict[str, Any]:
    text = PROPOSAL_TEXT_R1 if revision_no == 1 else PROPOSAL_TEXT_R2
    revision_id = f"proposal-0001-r{revision_no}"
    return {
        "schema_version": "se.evaluation.proposal_revision.v1",
        "proposal_id": "proposal-0001",
        "revision_id": revision_id,
        "revision_no": revision_no,
        "path": f"targets/{revision_id}.md",
        "content_hash": _expected_content_hash(text),
        "parent_revision_id": None if revision_no == 1 else f"proposal-0001-r{revision_no - 1}",
    }


def _evidence(
    source: str = "proposal",
    ref: str = "proposal-0001-r1#proposed-solution",
    quote: str = "方案中的原句",
) -> list[dict[str, str]]:
    return [{"source": source, "ref": ref, "quote": quote}]


def _finding(
    evaluation_id: str = "eval-0001",
    seat: str = "feasibility",
    number: int = 1,
    *,
    severity: str = "blocking",
    kind: str = "fixable",
    category: str = "missing_verification",
    target_revision: str = "proposal-0001-r1",
    anchor: str = "## Proposed Solution",
    claim: str = "缺少冲突恢复说明",
    evidence: list[dict[str, str]] | None = None,
    rationale: str = "无法验证断网恢复后的行为",
    missing_material: str = "缺少冲突判定规则",
    required_change: str = "补充冲突判定规则与恢复场景",
    affected_goal_or_rule: str = "DC-01",
    status: str = "open",
) -> dict[str, Any]:
    if evidence is None:
        evidence = _evidence("proposal", f"{target_revision}#proposed-solution", "方案中的原句")
    return {
        "id": f"{evaluation_id}/{seat}/F{number:02d}",
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": target_revision,
            "anchor": anchor,
            "quote": "方案中的原句",
        },
        "claim": claim,
        "evidence": evidence,
        "rationale": rationale,
        "missing_material": missing_material,
        "required_change": required_change,
        "affected_goal_or_rule": affected_goal_or_rule,
        "status": status,
    }


def _review(
    seat: str = "requirement",
    evaluation_id: str = "eval-0001",
    cycle_id: str = "ecycle-0001",
    round_no: int = 1,
    proposal_revision_id: str = "proposal-0001-r1",
    proposal_hash: str = PROPOSAL_HASH_R1,
    findings: list[dict[str, Any]] | None = None,
    prior_finding_reviews: list[dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": f"{evaluation_id}/{seat}/R{round_no}",
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "seat": seat,
        "target": {
            "proposal_revision_id": proposal_revision_id,
            "content_hash": proposal_hash,
        },
        "plan_ref": {
            "plan_id": "evalplan-0001",
            "content_hash": _expected_canonical_hash(_plan()),
        },
        "status": "complete",
        "findings": [] if findings is None else findings,
        "prior_finding_reviews": [] if prior_finding_reviews is None else prior_finding_reviews,
        "notes": [] if notes is None else notes,
    }


def _review_round1() -> dict[str, Any]:
    finding = _finding("eval-0001", "requirement", 1)
    return _review(seat="requirement", findings=[finding])


def _review_round2() -> dict[str, Any]:
    prior = {
        "finding_id": "eval-0001/feasibility/F01",
        "resolution": "resolved",
        "reason": "已补充冲突规则与恢复场景",
        "evidence": [
            {
                "source": "proposal",
                "ref": "proposal-0001-r2#context",
                "quote": "补充冲突判定规则",
            }
        ],
    }
    new_finding = _finding(
        "eval-0002",
        "feasibility",
        1,
        severity="advisory",
        category="clarity",
        target_revision="proposal-0001-r2",
        missing_material="",
    )
    return _review(
        seat="feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        proposal_revision_id="proposal-0001-r2",
        proposal_hash=PROPOSAL_HASH_R2,
        findings=[new_finding],
        prior_finding_reviews=[prior],
    )


def _request() -> dict[str, Any]:
    goal = _goal()
    plan = _plan()
    return {
        "schema_version": "se.evaluation.request.v1",
        "run_id": "run-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "revisions_used": 0,
        "template_version": "se.evaluation.report.v1",
        "policy_version": "se-evaluation-policy-v1",
        "checklist_version": "se-evaluation-checks-v1",
        "goal_ref": _goal_ref(goal),
        "goal_snapshot": goal,
        "plan_ref": _plan_ref(plan),
        "plan": plan,
        "proposal": {
            "proposal_id": "proposal-0001",
            "revision_id": "proposal-0001-r1",
            "revision_no": 1,
            "path": "targets/proposal-0001-r1.md",
            "content_hash": PROPOSAL_HASH_R1,
            "full_text": PROPOSAL_TEXT_R1,
        },
        "seats": ["requirement", "feasibility", "delivery"],
        "prior_blocking_findings": [],
        "author_response": None,
        "discussion_open_questions": [],
        "revision_request_ref": None,
        "author_response_ref": None,
    }


def _request_nested() -> dict[str, Any]:
    request = _request()
    request["evaluation_id"] = "eval-0002"
    request["round_no"] = 2
    request["revisions_used"] = 1
    request["proposal"] = {
        "proposal_id": "proposal-0001",
        "revision_id": "proposal-0001-r2",
        "revision_no": 2,
        "path": "targets/proposal-0001-r2.md",
        "content_hash": PROPOSAL_HASH_R2,
        "full_text": PROPOSAL_TEXT_R2,
    }
    request["prior_blocking_findings"] = [_finding("eval-0001", "feasibility", 1)]
    request["author_response"] = _author_response("fixed")
    request["discussion_open_questions"] = [
        {
            "question": "是否支持多人？",
            "positions": "支持/不支持",
            "default_choice": "不支持",
            "recheck_trigger": "出现多人需求",
            "rechecker": "requirements",
        }
    ]
    request["revision_request_ref"] = "evaluations/eval-0001/revision-request.json"
    request["author_response_ref"] = "evaluations/eval-0001/author-response.json"
    return request


def _input_snapshot_for(request: Mapping[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": "se.evaluation.input_snapshot.v1",
        "run_id": request["run_id"],
        "evaluation_id": request["evaluation_id"],
        "cycle_id": request["cycle_id"],
        "round_no": request["round_no"],
        "request_ref": f"evaluations/{request['evaluation_id']}/request.json",
        "request_hash": _expected_canonical_hash(request),
        "goal_hash": request["goal_ref"]["content_hash"],
        "plan_hash": request["plan_ref"]["content_hash"],
        "proposal_revision_id": request["proposal"]["revision_id"],
        "proposal_hash": request["proposal"]["content_hash"],
        "prior_findings_hash": _expected_canonical_hash(request["prior_blocking_findings"]),
        "author_response_hash": (
            None
            if request["author_response"] is None
            else _expected_canonical_hash(request["author_response"])
        ),
    }
    data["input_hash"] = _expected_canonical_hash(data)
    return data


RULE_TABLE = {
    "R4": ("pass", "PASS_NO_OPEN_BLOCKING", "accept"),
    "R7": ("revise", "REVISE_BLOCKING_FINDINGS", "revise"),
    "R2": ("needs_human", "HUMAN_OWNER_DECISION", "needs_human"),
    "R3": ("needs_human", "HUMAN_DISPUTE_UNRESOLVED", "needs_human"),
    "R5": ("needs_human", "HUMAN_NO_PROGRESS", "needs_human"),
    "R6": ("needs_human", "HUMAN_REVISION_BUDGET_EXHAUSTED", "needs_human"),
}


def _decision(
    rule_id: str = "R7",
    *,
    evaluation_id: str = "eval-0001",
    cycle_id: str = "ecycle-0001",
    round_no: int = 1,
    proposal_revision_id: str = "proposal-0001-r1",
    proposal_hash: str = PROPOSAL_HASH_R1,
    budget: dict[str, int] | None = None,
    open_ids: list[str] | None = None,
    advisory_ids: list[str] | None = None,
    prior_results: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    outcome, reason, action = RULE_TABLE[rule_id]
    number = int(evaluation_id.split("-")[1])
    next_action: dict[str, Any] = {"type": action}
    if action == "revise":
        next_action["revision_request_ref"] = f"evaluations/{evaluation_id}/revision-request.json"
    elif action == "needs_human":
        next_action["evaluation_report_ref"] = f"evaluations/{evaluation_id}/evaluation.md"
    if open_ids is None:
        open_ids = [] if outcome == "pass" else [f"{evaluation_id}/feasibility/F01"]
    if prior_results is None:
        if rule_id == "R3":
            prior_results = [
                {
                    "finding_id": f"{evaluation_id}/feasibility/F01",
                    "seat": "feasibility",
                    "resolution": "unresolved",
                    "closed": False,
                    "reason": "仍未解决",
                }
            ]
        else:
            prior_results = []
    if budget is None:
        budget = {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2}
    return {
        "schema_version": "se.evaluation.decision.v1",
        "decision_id": f"evaldec-{number:04d}",
        "cycle_id": cycle_id,
        "evaluation_id": evaluation_id,
        "round_no": round_no,
        "target": {
            "proposal_revision_id": proposal_revision_id,
            "content_hash": proposal_hash,
        },
        "policy_version": "se-evaluation-policy-v1",
        "execution_status": "complete",
        "outcome": outcome,
        "reason_codes": [reason],
        "rule_id": rule_id,
        "open_blocking_finding_ids": open_ids,
        "advisory_finding_ids": [] if advisory_ids is None else advisory_ids,
        "prior_finding_results": prior_results,
        "budget": budget,
        "next_action": next_action,
    }


def _revision_request() -> dict[str, Any]:
    finding = _finding("eval-0001", "feasibility", 1)
    item = {
        "finding_id": finding["id"],
        "seat": finding["seat"],
        "severity": "blocking",
        "kind": finding["kind"],
        "summary": finding["claim"],
        "evidence": copy.deepcopy(finding["evidence"]),
        "target": copy.deepcopy(finding["target"]),
        "required_change": finding["required_change"],
        "resolved_when": "原提出席位在后续轮次复核确认已解决或撤回",
        "blocking": True,
    }
    return {
        "schema_version": "se.evaluation.revision_request.v1",
        "request_id": "revreq-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "target": {
            "proposal_revision_id": "proposal-0001-r1",
            "content_hash": PROPOSAL_HASH_R1,
        },
        "budget": {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
        "items": [item],
    }


def _revision_request_cross_round() -> dict[str, Any]:
    """跨轮遗留 prior finding：保留原 finding_id 与原 Finding.target（spec §4.10）。"""
    finding = _finding("eval-0001", "feasibility", 1)
    item = {
        "finding_id": finding["id"],
        "seat": finding["seat"],
        "severity": "blocking",
        "kind": finding["kind"],
        "summary": finding["claim"],
        "evidence": copy.deepcopy(finding["evidence"]),
        "target": copy.deepcopy(finding["target"]),
        "required_change": finding["required_change"],
        "resolved_when": "原提出席位在后续轮次复核确认已解决或撤回",
        "blocking": True,
    }
    return {
        "schema_version": "se.evaluation.revision_request.v1",
        "request_id": "revreq-0002",
        "evaluation_id": "eval-0002",
        "cycle_id": "ecycle-0001",
        "round_no": 2,
        "target": {
            "proposal_revision_id": "proposal-0001-r2",
            "content_hash": PROPOSAL_HASH_R2,
        },
        "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
        "items": [item],
    }


def _author_response(
    action: str = "fixed",
    *,
    human_decision_id: str | None = None,
    proposal_revision_id: str = "proposal-0001-r2",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "finding_id": "eval-0001/feasibility/F01",
        "action": action,
        "statement": "已按评审要求处理",
    }
    if action == "fixed":
        item["evidence"] = [
            {
                "source": "proposal",
                "ref": f"{proposal_revision_id}#context",
                "quote": "补充冲突判定规则",
            }
        ]
        item["change_location"] = "§3.2 数据同步"
    elif action == "disputed":
        item["evidence"] = [
            {
                "source": "goal",
                "ref": "targets/goal.json#DC-01",
                "quote": "冲突可恢复",
            }
        ]
        item["change_location"] = ""
    elif action == "needs_human":
        item["evidence"] = []
    else:
        item["evidence"] = []
        item["change_location"] = ""
    return {
        "schema_version": "se.evaluation.author_response.v1",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "proposal_revision_id": proposal_revision_id,
        "human_decision_id": human_decision_id,
        "items": [item],
    }


def _waiver() -> dict[str, Any]:
    return {
        "finding_id": "eval-0001/feasibility/F01",
        "reason": "已知风险可接受",
        "accepted_risk": "断网恢复后可能产生重复结果",
        "conditions": ["需求阶段必须把离线冲突列为验收项"],
    }


def _human_decision_base(
    decision: str,
    human_decision_id: str,
    *,
    automation_decision_id: str | None = "evaldec-0001",
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.human_decision.v1",
        "human_decision_id": human_decision_id,
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "proposal_revision_id": "proposal-0001-r1",
        "proposal_hash": PROPOSAL_HASH_R1,
        "decision": decision,
        "reason": "人工决定理由",
        "required_changes": [],
        "extra_revisions": 0,
        "waivers": [],
        "conditions": [],
        "automation_decision_id": automation_decision_id,
        "command_file": "11111111-1111-4111-8111-111111111111.json",
        "created_at": ISO_NOW,
    }


def _hd_accept_waiver() -> dict[str, Any]:
    record = _human_decision_base("accept", "hd-0001")
    changes = ["需求阶段必须把离线冲突列为验收项"]
    record["required_changes"] = changes
    record["waivers"] = [_waiver()]
    record["conditions"] = list(changes)
    return record


def _hd_accept_plain() -> dict[str, Any]:
    record = _human_decision_base("accept", "hd-0002")
    changes = ["下游必须记录并验证离线冲突规则"]
    record["required_changes"] = changes
    record["conditions"] = list(changes)
    return record


def _hd_request_revision() -> dict[str, Any]:
    record = _human_decision_base("request_revision", "hd-0003")
    record["required_changes"] = ["补充离线冲突规则与恢复场景"]
    record["extra_revisions"] = 1
    return record


def _hd_terminate() -> dict[str, Any]:
    return _human_decision_base("terminate", "hd-0004", automation_decision_id=None)


def _hd_retry() -> dict[str, Any]:
    return _human_decision_base("retry_evaluation", "hd-0005", automation_decision_id=None)


def _acceptance(
    kind: str = "auto",
    *,
    acceptance_id: str = "acceptance-0001",
    human_decision_id: str | None = None,
    waived: list[dict[str, Any]] | None = None,
    conditions: list[str] | None = None,
    advisory: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.acceptance_record.v1",
        "acceptance_id": acceptance_id,
        "cycle_id": "ecycle-0001",
        "evaluation_id": "eval-0001",
        "decision_id": "evaldec-0001",
        "human_decision_id": human_decision_id,
        "acceptance_kind": kind,
        "proposal_revision_id": "proposal-0001-r1",
        "proposal_hash": PROPOSAL_HASH_R1,
        "proposal_path": "targets/proposal-0001-r1.md",
        "goal_ref": _goal_ref(),
        "waived_blocking_findings": [] if waived is None else waived,
        "conditions": [] if conditions is None else conditions,
        "advisory_findings": [] if advisory is None else advisory,
        "accepted_at": ISO_NOW,
    }


def _acceptance_auto() -> dict[str, Any]:
    return _acceptance(
        "auto",
        advisory=[
            {
                "finding_id": "eval-0001/requirement/F02",
                "seat": "requirement",
                "claim": "建议补充性能说明",
                "required_change": "补充性能目标",
            }
        ],
    )


def _acceptance_human() -> dict[str, Any]:
    return _acceptance(
        "human",
        acceptance_id="acceptance-0002",
        human_decision_id="hd-0002",
        conditions=["下游必须记录并验证离线冲突规则"],
    )


def _acceptance_waiver() -> dict[str, Any]:
    waived = [
        {
            "finding_id": "eval-0001/feasibility/F01",
            "seat": "feasibility",
            "claim": "缺少冲突恢复说明",
            "risk": "断网恢复后可能产生重复结果",
            "reason": "已知风险可接受",
            "conditions": ["需求阶段必须把离线冲突列为验收项"],
        }
    ]
    return _acceptance(
        "human_waiver",
        acceptance_id="acceptance-0003",
        human_decision_id="hd-0001",
        waived=waived,
        conditions=["需求阶段必须把离线冲突列为验收项"],
    )


def _check_hashing(api: Any) -> None:
    ch = api.content_hash
    expected_hello = "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    _ok(ch("hello") == expected_hello, f"content_hash('hello') 不符：{ch('hello')!r}")
    expected_a_b = "sha256:7e18f737311b2dc3b2f269dd78396b0351f14fb66efa879f768cb23181883c78"
    hash_lf = ch("a\nb")
    _ok(hash_lf == expected_a_b, f"content_hash('a\\nb') 不符：{hash_lf!r}")
    _ok(ch("a\r\nb") == hash_lf, "content_hash 未将 CRLF 归一为 LF")
    _ok(ch("a\rb") == hash_lf, "content_hash 未将 CR 归一为 LF")
    expected_unicode = "sha256:a20758305f24aa08fdd593d564de930e95c652027327bd291c5559db3d03f76c"
    _ok(ch("中文\n") == expected_unicode, f"content_hash('中文\\n') 不符：{ch('中文\\n')!r}")
    for value in ("", "hello", "a\nb", "中文\n"):
        result = ch(value)
        _ok(
            isinstance(result, str) and HASH_RE.match(result) is not None,
            "content_hash 必须返回 sha256:<64hex>",
        )
    cnh = api.canonical_hash
    expected_dict = "sha256:78d145429acf033939ca3676748013583b73c65617891b3f6f0cd3cb64fc2dfd"
    actual_dict = cnh({"b": 1, "a": "中文"})
    _ok(actual_dict == expected_dict, f"canonical_hash 字典已知向量不符：{actual_dict!r}")
    expected_list = "sha256:b1aafb0d4ee706f1fe2ea1f8a4d7d84ec4c24870a2b91d2da6f2ddb0c2249dcf"
    actual_list = cnh([1, "x"])
    _ok(actual_list == expected_list, f"canonical_hash 列表已知向量不符：{actual_list!r}")
    nested_a = {"a": 1, "b": {"y": 2, "x": 3}}
    nested_b = {"b": {"x": 3, "y": 2}, "a": 1}
    _ok(cnh(nested_a) == cnh(nested_b), "canonical_hash 必须与字典键插入顺序无关")
    _ok(cnh(nested_a) == _expected_canonical_hash(nested_a), "canonical_hash 未按规范 JSON 序列化")
    for value in ({"b": 1, "a": "中文"}, [1, "x"], [], {"z": [True, None, 1.5]}):
        result = cnh(value)
        _ok(
            isinstance(result, str) and HASH_RE.match(result) is not None,
            "canonical_hash 必须返回 sha256:<64hex>",
        )
    vo = api.version_of
    _ok(
        vo({"b": 1, "a": "中文"}) == "78d14542",
        f"version_of 字典前 8 位不符：{vo({'b': 1, 'a': '中文'})!r}",
    )
    _ok(vo([1, "x"]) == "b1aafb0d", f"version_of 列表前 8 位不符：{vo([1, 'x'])!r}")
    for value in ({"x": 1}, {"y": ["中文", 2]}):
        _ok(
            vo(value) == cnh(value).split(":", 1)[1][:8],
            "version_of 必须等于 canonical_hash 的 hex 前 8 位",
        )


def _check_default_plan(api: Any) -> None:
    plan = api.default_evaluation_plan()
    _ok(isinstance(plan, Mapping), "default_evaluation_plan() 必须返回 mapping")
    _ok(plan.get("schema_version") == "se.evaluation.plan.v1", "默认计划 schema_version 不符")
    _ok(plan.get("plan_id") == "evalplan-0001", "默认计划 plan_id 不符")
    _ok(plan.get("policy_version") == api.POLICY_VERSION, "默认计划 policy_version 不符")
    _ok(plan.get("checklist_version") == api.CHECKLIST_VERSION, "默认计划 checklist_version 不符")
    _ok(
        plan.get("template_version") == api.REPORT_TEMPLATE_VERSION,
        "默认计划 template_version 不符",
    )
    _ok(
        plan.get("max_revisions") == 2,
        f"默认计划 max_revisions 应为 2，实际 {plan.get('max_revisions')!r}",
    )
    _ok(
        plan.get("seats") == list(api.EVALUATION_SEATS),
        f"默认计划 seats 不符：{plan.get('seats')!r}",
    )
    _ok(plan.get("severity_levels") == ["blocking", "advisory"], "默认计划 severity_levels 不符")
    _ok(plan.get("finding_kinds") == ["fixable", "owner_decision"], "默认计划 finding_kinds 不符")
    _ok(
        plan.get("finding_statuses") == ["open", "resolved", "withdrawn", "waived"],
        "默认计划 finding_statuses 不符",
    )
    seat_checks = plan.get("seat_checks")
    _ok(isinstance(seat_checks, Mapping), "默认计划 seat_checks 必须是 mapping")
    _ok(
        set(seat_checks) == set(api.EVALUATION_SEATS),
        f"默认计划 seat_checks key 集合不符：{sorted(seat_checks)!r}",
    )
    for seat in api.EVALUATION_SEATS:
        checks = seat_checks[seat]
        _ok(isinstance(checks, list) and len(checks) >= 1, f"默认计划 {seat} 至少需要 1 个 check")
        for check in checks:
            _ok(isinstance(check, Mapping), f"默认计划 {seat} check 必须是 mapping")
            _ok(
                isinstance(check.get("id"), str) and check["id"].strip() != "",
                f"默认计划 {seat} check id 非空",
            )
            _ok(
                isinstance(check.get("description"), str) and check["description"].strip() != "",
                f"默认计划 {seat} check description 非空",
            )
    _accept_roundtrip(api, "evaluation_plan", plan, "default_evaluation_plan()")

    plan3 = api.default_evaluation_plan(max_revisions=3)
    _ok(
        plan3.get("max_revisions") == 3,
        f"default_evaluation_plan(3) max_revisions 不符：{plan3.get('max_revisions')!r}",
    )
    _ok(plan3.get("plan_id") == "evalplan-0001", "default_evaluation_plan(3) plan_id 不符")
    _ok(plan3.get("seats") == list(api.EVALUATION_SEATS), "default_evaluation_plan(3) seats 不符")
    _accept_roundtrip(api, "evaluation_plan", plan3, "default_evaluation_plan(max_revisions=3)")

    zero = _with(plan, max_revisions=0)
    _accept(api, "evaluation_plan", zero, "plan max_revisions=0 边界")
    for bad in (-1, -5, True, False, "2", 2.5, None):
        mutated = _with(plan, max_revisions=bad)
        _expect_error(api, "evaluation_plan", mutated, f"plan max_revisions={bad!r} 应被拒绝")


def _valid_fixtures() -> list[tuple[str, dict[str, Any], str]]:
    fixtures: list[tuple[str, dict[str, Any], str]] = [
        ("goal_snapshot", _goal(), "goal"),
        ("proposal_revision", _proposal_revision(1), "proposal r1"),
        ("proposal_revision", _proposal_revision(2), "proposal r2"),
        ("evaluation_plan", _plan(), "plan"),
        ("evaluation_request", _request(), "request r1"),
        ("evaluation_request", _request_nested(), "request r2 nested"),
        ("input_snapshot", _input_snapshot_for(_request()), "input snapshot r1"),
        ("input_snapshot", _input_snapshot_for(_request_nested()), "input snapshot r2 nested"),
        ("review", _review_round1(), "review r1 requirement"),
        ("review", _review_round2(), "review r2 feasibility"),
        ("review", _review(seat="delivery", findings=[]), "review r1 delivery empty"),
        ("finding", _finding(), "finding blocking missing_verification"),
        (
            "finding",
            _finding(
                seat="delivery",
                number=2,
                severity="advisory",
                category="clarity",
                missing_material="",
            ),
            "finding advisory",
        ),
        (
            "finding",
            _finding(
                seat="requirement",
                number=1,
                kind="owner_decision",
                category="scope_tradeoff",
                missing_material="需要所有者决定范围",
                evidence=_evidence("discussion", "artifacts/discussion.md#scope", "讨论原句"),
            ),
            "finding owner_decision",
        ),
        (
            "finding",
            _finding(
                seat="delivery",
                number=3,
                severity="advisory",
                category="missing_scope",
                missing_material="",
            ),
            "finding advisory missing_* 空 missing_material 允许",
        ),
        ("decision", _decision("R4"), "decision R4 pass"),
        ("decision", _decision("R7"), "decision R7 revise"),
        ("decision", _decision("R2"), "decision R2 owner_decision"),
        ("decision", _decision("R3"), "decision R3 dispute"),
        ("decision", _decision("R5"), "decision R5 no_progress"),
        (
            "decision",
            _decision(
                "R6",
                budget={"max_revisions": 2, "revisions_used": 2, "revisions_remaining": 0},
            ),
            "decision R6 budget exhausted",
        ),
        ("revision_request", _revision_request(), "revision_request"),
        (
            "revision_request",
            _revision_request_cross_round(),
            "revision_request cross-round prior finding",
        ),
        ("author_response", _author_response("fixed"), "author_response fixed"),
        ("author_response", _author_response("disputed"), "author_response disputed"),
        (
            "author_response",
            _author_response("needs_human", human_decision_id="hd-0001"),
            "author_response needs_human",
        ),
        ("human_decision", _hd_accept_waiver(), "human_decision accept waiver"),
        ("human_decision", _hd_accept_plain(), "human_decision accept plain"),
        ("human_decision", _hd_request_revision(), "human_decision request_revision"),
        ("human_decision", _hd_terminate(), "human_decision terminate"),
        ("human_decision", _hd_retry(), "human_decision retry_evaluation"),
        ("acceptance_record", _acceptance_auto(), "acceptance auto"),
        ("acceptance_record", _acceptance_human(), "acceptance human"),
        ("acceptance_record", _acceptance_waiver(), "acceptance human_waiver"),
    ]
    return fixtures


ALL_KINDS = (
    "goal_snapshot",
    "proposal_revision",
    "evaluation_plan",
    "evaluation_request",
    "input_snapshot",
    "review",
    "finding",
    "decision",
    "revision_request",
    "author_response",
    "human_decision",
    "acceptance_record",
)


def _check_valid_and_global(api: Any) -> None:
    fixtures = _valid_fixtures()
    for kind, record, label in fixtures:
        _accept_roundtrip(api, kind, record, label)
        if "schema_version" in record:
            bad_version = _with(record, schema_version="se.evaluation.wrong.v999")
            _expect_error(api, kind, bad_version, f"{label} 错误 schema_version")
            missing_version = _without(record, "schema_version")
            _expect_error(api, kind, missing_version, f"{label} 缺 schema_version")
        unknown = copy.deepcopy(record)
        unknown["unexpected_extra_field"] = "x"
        _expect_error(api, kind, unknown, f"{label} 未知顶层字段")
    for kind in ALL_KINDS:
        for bad_top in (None, [], "not-a-mapping", 42):
            _expect_error(api, kind, bad_top, f"{kind} 顶层非 mapping 类型 {bad_top!r}")
    for bad_kind in ("unknown_kind", "", "goal", "Finding", "goal_snapshot "):
        _expect_error(api, bad_kind, _goal(), f"未知 kind={bad_kind!r}")


def _check_goal_negatives(api: Any) -> None:
    goal = _goal()
    _expect_error(api, "goal_snapshot", _without(goal, "idea"), "goal 缺 idea")
    _expect_error(
        api, "goal_snapshot", _without(goal, "decision_criteria"), "goal 缺 decision_criteria"
    )
    _expect_error(
        api, "goal_snapshot", _with(goal, decision_criteria=[]), "goal 空 decision_criteria"
    )
    _expect_error(api, "goal_snapshot", _with(goal, confirmed_goals=[]), "goal 空 confirmed_goals")
    _expect_error(api, "goal_snapshot", _with(goal, idea=""), "goal 空 idea")
    _expect_error(api, "goal_snapshot", _with(goal, goal_id=""), "goal 空 goal_id")
    _expect_error(
        api,
        "goal_snapshot",
        _with(goal, schema_version="se.evaluation.goal.v2"),
        "goal 错误 schema_version",
    )
    for field, prefix in (
        ("confirmed_goals", "G"),
        ("constraints", "CON"),
        ("decision_criteria", "DC"),
        ("acceptance_expectations", "AE"),
    ):
        duplicated = _goal()
        item = copy.deepcopy(duplicated[field][0])
        duplicated[field] = [duplicated[field][0], item]
        _expect_error(api, "goal_snapshot", duplicated, f"goal {field} 重复 anchor id ({prefix}-)")
        invalid = _goal()
        invalid[field][0]["id"] = f"{prefix}-1"
        _expect_error(api, "goal_snapshot", invalid, f"goal {field} anchor id 格式错误")
        empty_stmt = _goal()
        empty_stmt[field][0]["statement"] = ""
        _expect_error(api, "goal_snapshot", empty_stmt, f"goal {field} 空 statement")
    for field in ("confirmed_goals", "constraints", "decision_criteria", "acceptance_expectations"):
        empty = _goal()
        empty[field][0]["statement"] = "   "
        _expect_error(api, "goal_snapshot", empty, f"goal {field} 空白 statement")
    scope_in = _goal()
    scope_in["scope"]["in"] = [""]
    _expect_error(api, "goal_snapshot", scope_in, "goal scope.in 空元素")
    scope_out = _goal()
    scope_out["scope"]["out"] = [""]
    _expect_error(api, "goal_snapshot", scope_out, "goal scope.out 空元素")
    _expect_error(api, "goal_snapshot", _with(goal, unexpected_field="x"), "goal 未知字段")


def _check_proposal_revision_negatives(api: Any) -> None:
    r1 = _proposal_revision(1)
    r2 = _proposal_revision(2)
    _expect_error(api, "proposal_revision", _with(r1, revision_no=0), "proposal revision_no=0")
    _expect_error(api, "proposal_revision", _with(r1, revision_no=-1), "proposal revision_no=-1")
    _expect_error(
        api, "proposal_revision", _with(r1, revision_no=True), "proposal revision_no=True"
    )
    _expect_error(api, "proposal_revision", _with(r1, revision_no="1"), "proposal revision_no='1'")
    _expect_error(
        api, "proposal_revision", _with(r2, parent_revision_id=None), "proposal r2 parent=null"
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r2, parent_revision_id="proposal-0001-r0"),
        "proposal r2 parent r0",
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r2, parent_revision_id="proposal-0002-r1"),
        "proposal r2 parent 不同 proposal",
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r1, parent_revision_id="proposal-0001-r1"),
        "proposal r1 parent 非 null",
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r2, revision_id="proposal-0001-r1"),
        "proposal revision_id 与 revision_no 不一致",
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r1, path="targets/proposal-0001-r2.md"),
        "proposal path 与 revision_id 不一致",
    )
    _expect_error(
        api,
        "proposal_revision",
        _with(r1, path="other/proposal-0001-r1.md"),
        "proposal path 目录错误",
    )
    _expect_error(
        api, "proposal_revision", _without(r1, "schema_version"), "proposal 缺 schema_version"
    )
    _expect_error(api, "proposal_revision", _with(r1, unexpected_field="x"), "proposal 未知字段")
    for bad_hash in ("deadbeef", "sha256:abc", "sha256:" + "A" * 64, "sha256:" + "0" * 63):
        _expect_error(
            api,
            "proposal_revision",
            _with(r1, content_hash=bad_hash),
            f"proposal content_hash 非法格式 {bad_hash!r}",
        )


def _check_plan_negatives(api: Any) -> None:
    plan = _plan()
    for bad_seats in (
        ["requirement", "feasibility", "unknown"],
        ["requirement", "feasibility"],
        ["feasibility", "requirement", "delivery"],
        ["requirement", "feasibility", "delivery", "delivery"],
    ):
        _expect_error(
            api, "evaluation_plan", _with(plan, seats=bad_seats), f"plan seats={bad_seats!r}"
        )
    missing_seat = _plan()
    del missing_seat["seat_checks"]["delivery"]
    _expect_error(api, "evaluation_plan", missing_seat, "plan seat_checks 缺 seat")
    extra_seat_check = _plan()
    extra_seat_check["seat_checks"]["security"] = [{"id": "security-01", "description": "x"}]
    _expect_error(api, "evaluation_plan", extra_seat_check, "plan seat_checks 多出 seat")
    empty_checks = _plan()
    empty_checks["seat_checks"]["delivery"] = []
    _expect_error(api, "evaluation_plan", empty_checks, "plan 某 seat 空 checks")
    empty_desc = _plan()
    empty_desc["seat_checks"]["requirement"] = [{"id": "requirement-01", "description": ""}]
    _expect_error(api, "evaluation_plan", empty_desc, "plan check 空 description")
    empty_id = _plan()
    empty_id["seat_checks"]["requirement"] = [{"id": "", "description": "x"}]
    _expect_error(api, "evaluation_plan", empty_id, "plan check 空 id")
    for bad in (-1, -5, True, False, "2", 2.5, None):
        _expect_error(
            api, "evaluation_plan", _with(plan, max_revisions=bad), f"plan max_revisions={bad!r}"
        )
    for field, bad_value in (
        ("severity_levels", ["blocking", "minor"]),
        ("finding_kinds", ["fixable", "other"]),
        ("finding_statuses", ["open", "closed"]),
    ):
        mutated = _plan()
        mutated[field] = bad_value
        _expect_error(api, "evaluation_plan", mutated, f"plan {field}={bad_value!r}")
    for field, bad_value in (
        ("template_version", "se.evaluation.report.v2"),
        ("policy_version", "se-evaluation-policy-v9"),
        ("checklist_version", "se-evaluation-checks-v9"),
    ):
        _expect_error(
            api, "evaluation_plan", _with(plan, **{field: bad_value}), f"plan {field} 不符"
        )
    _expect_error(api, "evaluation_plan", _without(plan, "seat_checks"), "plan 缺 seat_checks")
    _expect_error(api, "evaluation_plan", _with(plan, unexpected_field="x"), "plan 未知字段")


def _check_request_negatives(api: Any) -> None:
    request = _request()
    bad_goal_ref = _with(request, goal_ref=_with(request["goal_ref"], version="deadbeef"))
    _expect_error(api, "evaluation_request", bad_goal_ref, "request goal_ref.version 不一致")
    bad_goal_hash = _with(
        request,
        goal_ref=_with(request["goal_ref"], content_hash="sha256:" + "0" * 64),
    )
    _expect_error(api, "evaluation_request", bad_goal_hash, "request goal_ref.content_hash 不一致")
    bad_goal_snapshot = copy.deepcopy(request)
    bad_goal_snapshot["goal_snapshot"]["idea"] = "被改动的目标"
    _expect_error(
        api, "evaluation_request", bad_goal_snapshot, "request goal_snapshot 与 goal_ref 不一致"
    )
    bad_plan_hash = _with(
        request,
        plan_ref=_with(request["plan_ref"], content_hash="sha256:" + "1" * 64),
    )
    _expect_error(api, "evaluation_request", bad_plan_hash, "request plan_ref.content_hash 不一致")
    bad_plan_content = copy.deepcopy(request)
    bad_plan_content["plan"]["max_revisions"] = 5
    _expect_error(
        api, "evaluation_request", bad_plan_content, "request plan 内容与 plan_ref 不一致"
    )
    bad_proposal_hash = copy.deepcopy(request)
    bad_proposal_hash["proposal"]["content_hash"] = "sha256:" + "2" * 64
    _expect_error(
        api, "evaluation_request", bad_proposal_hash, "request proposal.content_hash 不一致"
    )
    bad_full_text = copy.deepcopy(request)
    bad_full_text["proposal"]["full_text"] = PROPOSAL_TEXT_R1 + "改动"
    _expect_error(
        api, "evaluation_request", bad_full_text, "request proposal.full_text 与 hash 不一致"
    )
    bad_proposal_rev = copy.deepcopy(request)
    bad_proposal_rev["proposal"]["revision_no"] = 0
    _expect_error(api, "evaluation_request", bad_proposal_rev, "request proposal.revision_no=0")
    _expect_error(api, "evaluation_request", _with(request, round_no=0), "request round_no=0")
    _expect_error(api, "evaluation_request", _with(request, round_no=-1), "request round_no=-1")
    _expect_error(
        api, "evaluation_request", _with(request, revisions_used=-1), "request revisions_used=-1"
    )
    _expect_error(
        api,
        "evaluation_request",
        _with(request, revisions_used=True),
        "request revisions_used=True",
    )
    _expect_error(
        api, "evaluation_request", _with(request, unexpected_field="x"), "request 未知字段"
    )
    for key in (
        "schema_version",
        "run_id",
        "evaluation_id",
        "cycle_id",
        "round_no",
        "revisions_used",
        "template_version",
        "policy_version",
        "checklist_version",
        "goal_ref",
        "goal_snapshot",
        "plan_ref",
        "plan",
        "proposal",
        "seats",
    ):
        _expect_error(api, "evaluation_request", _without(request, key), f"request 缺 {key}")
    nested = _request_nested()
    bad_author = copy.deepcopy(nested)
    bad_author["author_response"]["items"][0]["action"] = "unknown"
    _expect_error(api, "evaluation_request", bad_author, "request 内嵌非法 author_response")
    bad_prior = copy.deepcopy(nested)
    bad_prior["prior_blocking_findings"][0]["evidence"] = []
    _expect_error(api, "evaluation_request", bad_prior, "request 内嵌非法 prior finding")
    bad_question = copy.deepcopy(nested)
    bad_question["discussion_open_questions"][0]["question"] = ""
    _expect_error(
        api, "evaluation_request", bad_question, "request discussion_open_questions 空字段"
    )


def _check_input_snapshot_negatives(api: Any) -> None:
    snapshot = _input_snapshot_for(_request())
    _expect_error(
        api,
        "input_snapshot",
        _with(snapshot, input_hash="sha256:" + "0" * 64),
        "input_snapshot input_hash 与其它字段不一致",
    )
    stale_run = _with(snapshot, run_id="run-9999")
    _expect_error(api, "input_snapshot", stale_run, "input_snapshot 字段变化后 input_hash 过期")
    stale_proposal = copy.deepcopy(snapshot)
    stale_proposal["proposal_revision_id"] = "proposal-0001-r2"
    _expect_error(
        api,
        "input_snapshot",
        stale_proposal,
        "input_snapshot proposal_revision_id 变化后 input_hash 过期",
    )
    for bad_request_hash in ("not-a-hash", "sha256:abc", "sha256:" + "A" * 64):
        _expect_error(
            api,
            "input_snapshot",
            _with(snapshot, request_hash=bad_request_hash),
            f"input_snapshot request_hash 非法 {bad_request_hash!r}",
        )
    _expect_error(
        api,
        "input_snapshot",
        _with(snapshot, schema_version="se.evaluation.input_snapshot.v9"),
        "input_snapshot 错误 schema_version",
    )
    for key in (
        "schema_version",
        "run_id",
        "evaluation_id",
        "cycle_id",
        "round_no",
        "request_ref",
        "request_hash",
        "goal_hash",
        "plan_hash",
        "proposal_revision_id",
        "proposal_hash",
        "prior_findings_hash",
        "author_response_hash",
        "input_hash",
    ):
        _expect_error(api, "input_snapshot", _without(snapshot, key), f"input_snapshot 缺 {key}")
    _expect_error(
        api, "input_snapshot", _with(snapshot, unexpected_field="x"), "input_snapshot 未知字段"
    )


def _check_review_negatives(api: Any) -> None:
    review = _review_round1()
    for bad_seat in ("security", "", "Requirement"):
        _expect_error(api, "review", _with(review, seat=bad_seat), f"review seat={bad_seat!r}")
    for bad_review_id in (
        "eval-0001/requirement/R2",
        "eval-0001/requirement/r1",
        "eval-0001/delivery/R1",
        "eval-0001/requirement/R01",
        "eval-0002/requirement/R1",
    ):
        _expect_error(
            api,
            "review",
            _with(review, review_id=bad_review_id),
            f"review_id={bad_review_id!r} 不匹配",
        )
    for bad_status in ("pending", "incomplete", ""):
        _expect_error(
            api, "review", _with(review, status=bad_status), f"review status={bad_status!r}"
        )
    duplicate = copy.deepcopy(review)
    duplicate["findings"] = [duplicate["findings"][0], copy.deepcopy(duplicate["findings"][0])]
    _expect_error(api, "review", duplicate, "review 同席重复 finding id")
    seat_mismatch = copy.deepcopy(review)
    seat_mismatch["findings"][0]["seat"] = "delivery"
    _expect_error(api, "review", seat_mismatch, "review finding seat 与 review seat 不一致")
    id_mismatch = copy.deepcopy(review)
    id_mismatch["findings"][0]["id"] = "eval-0001/delivery/F01"
    id_mismatch["findings"][0]["seat"] = "delivery"
    _expect_error(api, "review", id_mismatch, "review 内 finding 属于其他 seat")
    eval_mismatch = copy.deepcopy(review)
    eval_mismatch["findings"][0]["id"] = "eval-0002/requirement/F01"
    _expect_error(api, "review", eval_mismatch, "review 内 finding id 的 evaluation_id 不一致")
    rev_mismatch = copy.deepcopy(review)
    rev_mismatch["findings"][0]["target"]["revision"] = "proposal-0001-r2"
    _expect_error(api, "review", rev_mismatch, "review 内 finding target.revision 与当前修订不一致")
    resolved_new = copy.deepcopy(review)
    resolved_new["findings"][0]["status"] = "resolved"
    _expect_error(api, "review", resolved_new, "review 新 finding status 非 open")
    for bad_hash in ("not-a-hash", "sha256:abc", "sha256:" + "A" * 64):
        bad_target = copy.deepcopy(review)
        bad_target["target"]["content_hash"] = bad_hash
        _expect_error(api, "review", bad_target, f"review target.content_hash 非法 {bad_hash!r}")
        bad_plan = copy.deepcopy(review)
        bad_plan["plan_ref"]["content_hash"] = bad_hash
        _expect_error(api, "review", bad_plan, f"review plan_ref.content_hash 非法 {bad_hash!r}")
    _expect_error(api, "review", _without(review, "status"), "review 缺 status")
    _expect_error(api, "review", _with(review, unexpected_field="x"), "review 未知字段")

    round2 = _review_round2()
    for bad_resolution in ("done", "closed", "", "waived"):
        mutated = copy.deepcopy(round2)
        mutated["prior_finding_reviews"][0]["resolution"] = bad_resolution
        _expect_error(
            api,
            "review",
            mutated,
            f"review prior_finding_reviews resolution={bad_resolution!r}",
        )
    missing_reason = copy.deepcopy(round2)
    del missing_reason["prior_finding_reviews"][0]["reason"]
    _expect_error(api, "review", missing_reason, "review prior_finding_reviews 缺 reason")
    empty_reason = copy.deepcopy(round2)
    empty_reason["prior_finding_reviews"][0]["reason"] = ""
    _expect_error(api, "review", empty_reason, "review prior_finding_reviews 空 reason")
    empty_evidence = copy.deepcopy(round2)
    empty_evidence["prior_finding_reviews"][0]["evidence"] = []
    _expect_error(api, "review", empty_evidence, "review prior_finding_reviews 空 evidence")
    missing_prior_id = copy.deepcopy(round2)
    del missing_prior_id["prior_finding_reviews"][0]["finding_id"]
    _expect_error(api, "review", missing_prior_id, "review prior_finding_reviews 缺 finding_id")
    bad_prior_source = copy.deepcopy(round2)
    bad_prior_source["prior_finding_reviews"][0]["evidence"][0]["source"] = "missing"
    _expect_error(
        api, "review", bad_prior_source, "review prior_finding_reviews evidence source 非法"
    )
    for key in ("ref", "quote"):
        bad_prior_ev = copy.deepcopy(round2)
        bad_prior_ev["prior_finding_reviews"][0]["evidence"][0][key] = ""
        _expect_error(
            api, "review", bad_prior_ev, f"review prior_finding_reviews evidence 空 {key}"
        )


def _check_finding_negatives(api: Any) -> None:
    finding = _finding()
    for bad_id in (
        "eval-0001/feasibility/F1",
        "eval-0001/feasibility/F01a",
        "eval-0001/other/F01",
        "eval-01/feasibility/F01",
        "eval-0001/feasibility/01",
        "feasibility/F01",
        "",
    ):
        _expect_error(api, "finding", _with(finding, id=bad_id), f"finding id={bad_id!r} 非法")
    _expect_error(api, "finding", _with(finding, seat="requirement"), "finding id 与 seat 不一致")
    for field, bad_value in (
        ("severity", "critical"),
        ("kind", "optional"),
        ("status", "pending"),
    ):
        _expect_error(
            api, "finding", _with(finding, **{field: bad_value}), f"finding {field}={bad_value!r}"
        )
    blocking_missing = _with(finding, category="missing_scope", missing_material="")
    _expect_error(
        api, "finding", blocking_missing, "finding blocking missing_* 空 missing_material"
    )
    for bad_category in ("Missing_scope", "1missing", "missing-scope", "missing scope", ""):
        _expect_error(
            api,
            "finding",
            _with(finding, category=bad_category),
            f"finding category={bad_category!r}",
        )
    empty_evidence = copy.deepcopy(finding)
    empty_evidence["evidence"] = []
    _expect_error(api, "finding", empty_evidence, "finding 空 evidence")
    for bad_source in ("web", ""):
        bad_ev_source = copy.deepcopy(finding)
        bad_ev_source["evidence"][0]["source"] = bad_source
        _expect_error(api, "finding", bad_ev_source, f"finding evidence source={bad_source!r}")
    for key in ("ref", "quote"):
        bad_ev_field = copy.deepcopy(finding)
        bad_ev_field["evidence"][0][key] = ""
        _expect_error(api, "finding", bad_ev_field, f"finding evidence 空 {key}")
    for key in ("anchor", "revision", "artifact"):
        bad_target = copy.deepcopy(finding)
        if key == "artifact":
            bad_target["target"][key] = "design"
        else:
            bad_target["target"][key] = ""
        _expect_error(api, "finding", bad_target, f"finding target.{key} 非法")
    missing_anchor = copy.deepcopy(finding)
    del missing_anchor["target"]["anchor"]
    _expect_error(api, "finding", missing_anchor, "finding target 缺 anchor")
    for field in ("claim", "rationale", "required_change", "affected_goal_or_rule"):
        _expect_error(api, "finding", _with(finding, **{field: ""}), f"finding 空 {field}")
    for key in ("id", "seat", "claim", "evidence", "target", "status"):
        _expect_error(api, "finding", _without(finding, key), f"finding 缺 {key}")
    _expect_error(api, "finding", _with(finding, unexpected_field="x"), "finding 未知字段")


def _check_decision_negatives(api: Any) -> None:
    pass_decision = _decision("R4")
    revise_decision = _decision("R7")
    owner_decision = _decision("R2")
    _expect_error(
        api,
        "decision",
        _with(pass_decision, reason_codes=["REVISE_BLOCKING_FINDINGS"]),
        "decision pass 配 REVISE_BLOCKING_FINDINGS",
    )
    _expect_error(
        api,
        "decision",
        _with(revise_decision, reason_codes=["PASS_NO_OPEN_BLOCKING"]),
        "decision revise 配 PASS_NO_OPEN_BLOCKING",
    )
    _expect_error(
        api,
        "decision",
        _with(revise_decision, outcome="pass"),
        "decision revise rule 但 outcome=pass",
    )
    _expect_error(
        api,
        "decision",
        _with(pass_decision, outcome="revise"),
        "decision pass rule 但 outcome=revise",
    )
    _expect_error(
        api,
        "decision",
        _with(owner_decision, reason_codes=["HUMAN_DISPUTE_UNRESOLVED"]),
        "decision R2 配 HUMAN_DISPUTE_UNRESOLVED",
    )
    _expect_error(api, "decision", _with(pass_decision, rule_id="R1"), "decision rule_id=R1 非法")
    _expect_error(
        api, "decision", _with(pass_decision, outcome="approved"), "decision outcome=approved 非法"
    )
    _expect_error(
        api,
        "decision",
        _with(pass_decision, reason_codes=["UNKNOWN_REASON"]),
        "decision reason 非法",
    )
    _expect_error(
        api, "decision", _with(pass_decision, reason_codes=[]), "decision reason_codes 空"
    )
    _expect_error(
        api,
        "decision",
        _with(pass_decision, reason_codes=["PASS_NO_OPEN_BLOCKING", "PASS_NO_OPEN_BLOCKING"]),
        "decision reason_codes 多于 1 项",
    )
    _expect_error(
        api,
        "decision",
        _with(revise_decision, reason_codes=["REVISE_BLOCKING_FINDINGS", "PASS_NO_OPEN_BLOCKING"]),
        "decision reason_codes 2 项",
    )
    _expect_error(
        api,
        "decision",
        _with(
            pass_decision,
            budget={"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 1},
        ),
        "decision budget revisions_remaining 与 max-used 不一致",
    )
    _expect_error(
        api,
        "decision",
        _with(
            pass_decision,
            budget={"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 2},
        ),
        "decision budget revisions_remaining 偏大",
    )
    missing_rev_ref = copy.deepcopy(revise_decision)
    del missing_rev_ref["next_action"]["revision_request_ref"]
    _expect_error(api, "decision", missing_rev_ref, "decision revise 缺 revision_request_ref")
    wrong_rev_type = copy.deepcopy(revise_decision)
    wrong_rev_type["next_action"]["type"] = "accept"
    _expect_error(api, "decision", wrong_rev_type, "decision revise next_action.type 不一致")
    empty_rev_ref = copy.deepcopy(revise_decision)
    empty_rev_ref["next_action"]["revision_request_ref"] = ""
    _expect_error(api, "decision", empty_rev_ref, "decision revise 空 revision_request_ref")
    missing_report_ref = copy.deepcopy(owner_decision)
    del missing_report_ref["next_action"]["evaluation_report_ref"]
    _expect_error(
        api, "decision", missing_report_ref, "decision needs_human 缺 evaluation_report_ref"
    )
    wrong_human_type = copy.deepcopy(owner_decision)
    wrong_human_type["next_action"]["type"] = "revise"
    _expect_error(api, "decision", wrong_human_type, "decision needs_human next_action.type 不一致")
    wrong_pass_type = copy.deepcopy(pass_decision)
    wrong_pass_type["next_action"]["type"] = "needs_human"
    _expect_error(api, "decision", wrong_pass_type, "decision pass next_action.type 不一致")
    for bad_decision_id in ("evaldec-0002", "evaldec-1", "evaldec-0000", "bad"):
        _expect_error(
            api,
            "decision",
            _with(pass_decision, decision_id=bad_decision_id),
            f"decision decision_id={bad_decision_id!r} 推导错误",
        )
    wrong_eval_id = copy.deepcopy(pass_decision)
    wrong_eval_id["evaluation_id"] = "eval-0002"
    _expect_error(api, "decision", wrong_eval_id, "decision evaluation_id 与 decision_id 不一致")
    for bad_status in ("incomplete", "failed", ""):
        _expect_error(
            api,
            "decision",
            _with(pass_decision, execution_status=bad_status),
            f"decision execution_status={bad_status!r}",
        )
    bad_target = copy.deepcopy(pass_decision)
    bad_target["target"]["content_hash"] = "not-a-hash"
    _expect_error(api, "decision", bad_target, "decision target.content_hash 非法")
    for key in (
        "decision_id",
        "outcome",
        "reason_codes",
        "rule_id",
        "budget",
        "next_action",
        "target",
        "execution_status",
    ):
        _expect_error(api, "decision", _without(pass_decision, key), f"decision 缺 {key}")
    _expect_error(api, "decision", _with(pass_decision, unexpected_field="x"), "decision 未知字段")


def _check_revision_request_negatives(api: Any) -> None:
    record = _revision_request()
    _expect_error(api, "revision_request", _with(record, items=[]), "revision_request 空 items")
    for bad_blocking in (False, 1, "true", None):
        mutated = copy.deepcopy(record)
        mutated["items"][0]["blocking"] = bad_blocking
        _expect_error(
            api,
            "revision_request",
            mutated,
            f"revision_request item blocking={bad_blocking!r}",
        )
    for bad_severity in ("advisory", "", None):
        mutated = copy.deepcopy(record)
        mutated["items"][0]["severity"] = bad_severity
        _expect_error(
            api,
            "revision_request",
            mutated,
            f"revision_request item severity={bad_severity!r}",
        )
    for key in (
        "finding_id",
        "seat",
        "severity",
        "kind",
        "summary",
        "evidence",
        "target",
        "required_change",
        "resolved_when",
        "blocking",
    ):
        mutated = copy.deepcopy(record)
        del mutated["items"][0][key]
        _expect_error(api, "revision_request", mutated, f"revision_request item 缺 {key}")
    for key in ("finding_id", "seat", "kind", "summary", "required_change", "resolved_when"):
        mutated = copy.deepcopy(record)
        mutated["items"][0][key] = ""
        _expect_error(api, "revision_request", mutated, f"revision_request item 空 {key}")
    empty_evidence = copy.deepcopy(record)
    empty_evidence["items"][0]["evidence"] = []
    _expect_error(api, "revision_request", empty_evidence, "revision_request item 空 evidence")
    bad_kind = copy.deepcopy(record)
    bad_kind["items"][0]["kind"] = "optional"
    _expect_error(api, "revision_request", bad_kind, "revision_request item kind 非法")
    bad_seat = copy.deepcopy(record)
    bad_seat["items"][0]["seat"] = "security"
    _expect_error(api, "revision_request", bad_seat, "revision_request item seat 非法")
    bad_finding_id = copy.deepcopy(record)
    bad_finding_id["items"][0]["finding_id"] = "bad-id"
    _expect_error(api, "revision_request", bad_finding_id, "revision_request item finding_id 非法")
    # spec §4.10：跨轮遗留项允许 finding_id 前缀属于更早 evaluation_id，且
    # target.revision 可保留更早方案修订；不再将二者视为非法。
    item_seat_mismatch = copy.deepcopy(record)
    item_seat_mismatch["items"][0]["seat"] = "requirement"
    _expect_error(
        api,
        "revision_request",
        item_seat_mismatch,
        "revision_request item seat 与 finding_id seat 不一致",
    )
    for bad_target_key in ("anchor", "revision"):
        mutated = copy.deepcopy(record)
        mutated["items"][0]["target"][bad_target_key] = ""
        _expect_error(
            api,
            "revision_request",
            mutated,
            f"revision_request item target 空 {bad_target_key}",
        )
    _expect_error(
        api, "revision_request", _with(record, unexpected_field="x"), "revision_request 未知字段"
    )
    extra_item_field = copy.deepcopy(record)
    extra_item_field["items"][0]["unexpected_field"] = "x"
    _expect_error(api, "revision_request", extra_item_field, "revision_request item 未知字段")
    for bad_request_id in ("revreq-0002", "revreq-1", "bad-req", ""):
        _expect_error(
            api,
            "revision_request",
            _with(record, request_id=bad_request_id),
            f"revision_request request_id={bad_request_id!r}",
        )
    _expect_error(
        api,
        "revision_request",
        _with(record, evaluation_id="eval-0002"),
        "revision_request evaluation_id 不一致",
    )
    _expect_error(
        api, "revision_request", _with(record, cycle_id=""), "revision_request 空 cycle_id"
    )
    _expect_error(api, "revision_request", _with(record, round_no=0), "revision_request round_no=0")
    _expect_error(
        api, "revision_request", _with(record, round_no=True), "revision_request round_no=True"
    )
    bad_target_hash = copy.deepcopy(record)
    bad_target_hash["target"]["content_hash"] = "bad-hash"
    _expect_error(
        api, "revision_request", bad_target_hash, "revision_request target.content_hash 非法"
    )


def _check_author_response_negatives(api: Any) -> None:
    for action in ("fixed", "disputed", "needs_human"):
        record = _author_response(action)
        _expect_error(
            api, "author_response", _with(record, items=[]), f"author_response {action} 空 items"
        )
        _expect_error(
            api, "author_response", _without(record, "items"), f"author_response {action} 缺 items"
        )
        empty_statement = copy.deepcopy(record)
        empty_statement["items"][0]["statement"] = ""
        _expect_error(
            api,
            "author_response",
            empty_statement,
            f"author_response {action} 空 statement",
        )
        _expect_error(
            api,
            "author_response",
            _with(record, unexpected_field="x"),
            f"author_response {action} 未知字段",
        )
        extra_item = copy.deepcopy(record)
        extra_item["items"][0]["unexpected_field"] = "x"
        _expect_error(
            api,
            "author_response",
            extra_item,
            f"author_response {action} item 未知字段",
        )
    fixed = _author_response("fixed")
    duplicated = copy.deepcopy(fixed)
    duplicated["items"].append(copy.deepcopy(duplicated["items"][0]))
    _expect_error(api, "author_response", duplicated, "author_response 重复 finding_id")
    for bad_action in ("accepted", "reject", ""):
        mutated = copy.deepcopy(fixed)
        mutated["items"][0]["action"] = bad_action
        _expect_error(api, "author_response", mutated, f"author_response action={bad_action!r}")
    missing_location = copy.deepcopy(fixed)
    del missing_location["items"][0]["change_location"]
    _expect_error(
        api, "author_response", missing_location, "author_response fixed 缺 change_location"
    )
    empty_location = copy.deepcopy(fixed)
    empty_location["items"][0]["change_location"] = ""
    _expect_error(
        api, "author_response", empty_location, "author_response fixed 空 change_location"
    )
    fixed_no_evidence = copy.deepcopy(fixed)
    fixed_no_evidence["items"][0]["evidence"] = []
    _expect_error(api, "author_response", fixed_no_evidence, "author_response fixed 空 evidence")
    disputed = _author_response("disputed")
    disputed_no_evidence = copy.deepcopy(disputed)
    disputed_no_evidence["items"][0]["evidence"] = []
    _expect_error(
        api, "author_response", disputed_no_evidence, "author_response disputed 空 evidence"
    )
    for field, bad_value in (("source", "missing"), ("source", "web"), ("ref", ""), ("quote", "")):
        mutated = copy.deepcopy(fixed)
        mutated["items"][0]["evidence"][0][field] = bad_value
        _expect_error(
            api,
            "author_response",
            mutated,
            f"author_response evidence {field}={bad_value!r}",
        )
    _expect_error(
        api,
        "author_response",
        _with(fixed, human_decision_id="hd-1"),
        "author_response human_decision_id 格式非法",
    )
    _expect_error(
        api,
        "author_response",
        _with(fixed, schema_version="se.evaluation.author_response.v9"),
        "author_response 错误 schema_version",
    )
    _expect_error(
        api,
        "author_response",
        _without(fixed, "schema_version"),
        "author_response 缺 schema_version",
    )


def _check_human_decision_negatives(api: Any) -> None:
    accept_waiver = _hd_accept_waiver()
    accept_plain = _hd_accept_plain()
    request_revision = _hd_request_revision()
    terminate = _hd_terminate()
    retry = _hd_retry()
    for bad_decision in ("approve", "reject", ""):
        _expect_error(
            api,
            "human_decision",
            _with(accept_waiver, decision=bad_decision),
            f"human_decision decision={bad_decision!r}",
        )
    empty_changes = copy.deepcopy(request_revision)
    empty_changes["required_changes"] = []
    _expect_error(
        api, "human_decision", empty_changes, "human_decision request_revision 空 required_changes"
    )
    missing_changes = copy.deepcopy(request_revision)
    del missing_changes["required_changes"]
    _expect_error(
        api,
        "human_decision",
        missing_changes,
        "human_decision request_revision 缺 required_changes",
    )
    blank_changes = copy.deepcopy(request_revision)
    blank_changes["required_changes"] = [""]
    _expect_error(
        api,
        "human_decision",
        blank_changes,
        "human_decision request_revision 空串 required_changes",
    )
    for bad_extra in (0, 2, -1, "1"):
        mutated = copy.deepcopy(request_revision)
        mutated["extra_revisions"] = bad_extra
        _expect_error(
            api,
            "human_decision",
            mutated,
            f"human_decision request_revision extra_revisions={bad_extra!r}",
        )
    for label, base in (
        ("accept_waiver", accept_waiver),
        ("accept_plain", accept_plain),
        ("terminate", terminate),
        ("retry_evaluation", retry),
    ):
        mutated = copy.deepcopy(base)
        mutated["extra_revisions"] = 1
        _expect_error(
            api,
            "human_decision",
            mutated,
            f"human_decision {label} extra_revisions 必须为 0",
        )
    non_accept_waiver = copy.deepcopy(request_revision)
    non_accept_waiver["waivers"] = [_waiver()]
    _expect_error(api, "human_decision", non_accept_waiver, "human_decision 非 accept 带 waivers")
    for key in ("finding_id", "reason", "accepted_risk", "conditions"):
        missing_key = copy.deepcopy(accept_waiver)
        del missing_key["waivers"][0][key]
        _expect_error(
            api,
            "human_decision",
            missing_key,
            f"human_decision accept waiver 缺 {key}",
        )
    for key in ("finding_id", "reason", "accepted_risk"):
        empty_value = copy.deepcopy(accept_waiver)
        empty_value["waivers"][0][key] = ""
        _expect_error(
            api,
            "human_decision",
            empty_value,
            f"human_decision accept waiver 空 {key}",
        )
    bad_waiver_id = copy.deepcopy(accept_waiver)
    bad_waiver_id["waivers"][0]["finding_id"] = "eval-0001/feasibility/F1"
    _expect_error(
        api, "human_decision", bad_waiver_id, "human_decision accept waiver finding_id 非法"
    )
    empty_reason = copy.deepcopy(accept_waiver)
    empty_reason["reason"] = ""
    _expect_error(api, "human_decision", empty_reason, "human_decision 空 reason")
    for key in (
        "human_decision_id",
        "decision",
        "reason",
        "required_changes",
        "extra_revisions",
        "waivers",
    ):
        _expect_error(
            api, "human_decision", _without(accept_waiver, key), f"human_decision 缺 {key}"
        )
    _expect_error(
        api,
        "human_decision",
        _with(accept_waiver, human_decision_id="hd-1"),
        "human_decision human_decision_id 格式非法",
    )
    _expect_error(
        api,
        "human_decision",
        _with(accept_waiver, unexpected_field="x"),
        "human_decision 未知字段",
    )
    for base, label in ((accept_waiver, "accept"), (terminate, "terminate")):
        bad_auto = copy.deepcopy(base)
        bad_auto["automation_decision_id"] = "evaldec-1"
        _expect_error(
            api,
            "human_decision",
            bad_auto,
            f"human_decision {label} automation_decision_id 非法",
        )


def _check_acceptance_negatives(api: Any) -> None:
    auto = _acceptance_auto()
    human = _acceptance_human()
    waiver = _acceptance_waiver()
    _expect_error(
        api,
        "acceptance_record",
        _with(auto, human_decision_id="hd-0001"),
        "acceptance auto 带 human_decision_id",
    )
    missing_human = copy.deepcopy(human)
    missing_human["human_decision_id"] = None
    _expect_error(api, "acceptance_record", missing_human, "acceptance human 缺 human_decision_id")
    deleted_human = copy.deepcopy(human)
    del deleted_human["human_decision_id"]
    _expect_error(
        api, "acceptance_record", deleted_human, "acceptance human 删除 human_decision_id"
    )
    empty_waived = copy.deepcopy(waiver)
    empty_waived["waived_blocking_findings"] = []
    _expect_error(
        api,
        "acceptance_record",
        empty_waived,
        "acceptance human_waiver 空 waived_blocking_findings",
    )
    missing_waiver_human = copy.deepcopy(waiver)
    missing_waiver_human["human_decision_id"] = None
    _expect_error(
        api,
        "acceptance_record",
        missing_waiver_human,
        "acceptance human_waiver 缺 human_decision_id",
    )
    auto_waived = copy.deepcopy(auto)
    auto_waived["waived_blocking_findings"] = copy.deepcopy(waiver["waived_blocking_findings"])
    _expect_error(
        api, "acceptance_record", auto_waived, "acceptance auto 带 waived_blocking_findings"
    )
    auto_conditions = copy.deepcopy(auto)
    auto_conditions["conditions"] = ["不应存在"]
    _expect_error(api, "acceptance_record", auto_conditions, "acceptance auto 带 conditions")
    human_waived = copy.deepcopy(human)
    human_waived["waived_blocking_findings"] = copy.deepcopy(waiver["waived_blocking_findings"])
    _expect_error(
        api, "acceptance_record", human_waived, "acceptance human 带 waived_blocking_findings"
    )
    for bad_kind in ("manual", "", None):
        _expect_error(
            api,
            "acceptance_record",
            _with(auto, acceptance_kind=bad_kind),
            f"acceptance_kind={bad_kind!r}",
        )
    for bad_hash in ("not-a-hash", "sha256:abc", "sha256:" + "A" * 64, "sha256:" + "0" * 63):
        _expect_error(
            api,
            "acceptance_record",
            _with(auto, proposal_hash=bad_hash),
            f"acceptance proposal_hash 非法 {bad_hash!r}",
        )
    for bad_path in (
        "targets/proposal-0001-r2.md",
        "other/proposal-0001-r1.md",
        "proposal-0001-r1.md",
    ):
        _expect_error(
            api,
            "acceptance_record",
            _with(auto, proposal_path=bad_path),
            f"acceptance proposal_path 不一致 {bad_path!r}",
        )
    bad_revision = copy.deepcopy(auto)
    bad_revision["proposal_revision_id"] = "proposal-0001-r2"
    _expect_error(
        api, "acceptance_record", bad_revision, "acceptance proposal_revision_id 与 path 不一致"
    )
    for key in (
        "schema_version",
        "acceptance_id",
        "acceptance_kind",
        "proposal_revision_id",
        "proposal_hash",
        "goal_ref",
    ):
        _expect_error(api, "acceptance_record", _without(auto, key), f"acceptance 缺 {key}")
    _expect_error(
        api, "acceptance_record", _with(auto, unexpected_field="x"), "acceptance 未知字段"
    )


def main() -> None:
    api = evaluation
    _require_api(api)
    _check_hashing(api)
    _check_default_plan(api)
    _check_valid_and_global(api)
    _check_goal_negatives(api)
    _check_proposal_revision_negatives(api)
    _check_plan_negatives(api)
    _check_request_negatives(api)
    _check_input_snapshot_negatives(api)
    _check_review_negatives(api)
    _check_finding_negatives(api)
    _check_decision_negatives(api)
    _check_revision_request_negatives(api)
    _check_author_response_negatives(api)
    _check_human_decision_negatives(api)
    _check_acceptance_negatives(api)
    print("OK #43a evaluation-models：公开常量/哈希/默认计划/12 类记录合法与非法校验通过")


if __name__ == "__main__":
    main()
