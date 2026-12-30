#!/usr/bin/env python3
"""#43b 验收：evaluation-rules（D-098 非实现方独立编写）。

仅经包根公开 API ``se.evaluation``（stdlib 之外不导入任何其它模块，尤其不导入
``se.evaluation._internal``）校验 spec-evaluation §4.7–4.11、§5.1–5.6 与
E01–E12 / E15–E18：

- 公开导出 ``decide_round`` / ``build_revision_request`` /
  ``validate_review_against_request``；
- 完整性校验（缺评审、重复席位、身份/目标/计划不匹配、非法 schema/finding、
  重复 finding id、prior_finding_reviews 覆盖缺失/越席/重复/非 prior open）；
- 规则 R2–R7 全部 outcome / reason_code 组合与优先级；
- decision / revision_request 全字段经 ``validate_record`` 校验及排序；
- 输入不被修改、重复调用确定性、build_revision_request 仅 revise 可用；
- ``validate_review_against_request`` 合法通过与各类非法绑定拒绝。

基线未实现时缺少公开导出会被转成 ``AssertionError("#43b 未实现：...")``，
不会泄漏 ``AttributeError``。
"""

from __future__ import annotations

import copy
import hashlib
import json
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
    raise AssertionError(f"#43b 未实现：se.evaluation 缺少（导入失败：{exc}）") from None

REQUIRED_EXPORTS = (
    "decide_round",
    "build_revision_request",
    "validate_review_against_request",
)
SEAT_ORDER = ("requirement", "feasibility", "delivery")
SEAT_INDEX = {seat: index for index, seat in enumerate(SEAT_ORDER)}
EXPECTED_RULE_TABLE = {
    "R4": ("pass", "PASS_NO_OPEN_BLOCKING"),
    "R7": ("revise", "REVISE_BLOCKING_FINDINGS"),
    "R2": ("needs_human", "HUMAN_OWNER_DECISION"),
    "R3": ("needs_human", "HUMAN_DISPUTE_UNRESOLVED"),
    "R5": ("needs_human", "HUMAN_NO_PROGRESS"),
    "R6": ("needs_human", "HUMAN_REVISION_BUDGET_EXHAUSTED"),
}
ALLOWED_OUTCOMES = ("pass", "revise", "needs_human")
NEXT_ACTION_TYPES = {"pass": "accept", "revise": "revise", "needs_human": "needs_human"}
RESOLVED_WHEN = "原提出席位在后续轮次复核确认已解决或撤回"
OBSERVED_RULES: set[str] = set()
OBSERVED_OUTCOMES: set[str] = set()
OBSERVED_REASONS: set[str] = set()

PROPOSAL_TEXTS = {
    1: "# 建设方案\n\n## Context\n\n离线同步。\n",
    2: "# 建设方案\n\n## Context\n\n离线同步，补充冲突判定规则与恢复场景。\n",
    3: "# 建设方案\n\n## Context\n\n离线同步，补充冲突判定规则、恢复场景与验收清单。\n",
}


def _ok(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(f"#43b {message}")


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


def _with(base: Any, **updates: Any) -> Any:
    result = copy.deepcopy(base)
    result.update(updates)
    return result


def _without(base: Any, key: str) -> Any:
    result = copy.deepcopy(base)
    result.pop(key)
    return result


def _ordered_finding_ids(ids: list[str]) -> list[str]:
    return sorted(ids, key=lambda item: (SEAT_INDEX[item.split("/")[1]], item))


def _ordered_prior_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        results,
        key=lambda item: (SEAT_INDEX[item["seat"]], item["finding_id"]),
    )


def _require_api(api: Any) -> None:
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(api, name)]
    if missing:
        raise AssertionError(f"#43b 未实现：se.evaluation 缺少公开导出：{', '.join(missing)}")
    _ok(getattr(api, "__name__", None) == "se.evaluation", "导入对象必须是包根 se.evaluation")
    for name in REQUIRED_EXPORTS:
        _ok(callable(getattr(api, name)), f"#43b 未实现：se.evaluation.{name} 不可调用")
    _ok(hasattr(api, "__all__"), "se.evaluation 必须显式定义 __all__")
    all_names = api.__all__
    _ok(
        isinstance(all_names, (list, tuple)) and all(isinstance(name, str) for name in all_names),
        "__all__ 必须是字符串列表或元组",
    )
    missing_public = [name for name in REQUIRED_EXPORTS if name not in all_names]
    if missing_public:
        raise AssertionError(f"#43b 未实现：__all__ 缺少公开导出：{', '.join(missing_public)}")


def _plan_ref(api: Any, max_revisions: int = 2) -> dict[str, Any]:
    plan = api.default_evaluation_plan(max_revisions)
    return {
        "plan_id": plan["plan_id"],
        "policy_version": plan["policy_version"],
        "content_hash": _canonical_hash(plan),
    }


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
    rationale: str = "无法验证相关行为",
    missing_material: str | None = None,
    required_change: str | None = None,
    affected_goal_or_rule: str = "DC-01",
) -> dict[str, Any]:
    revision_id = f"proposal-0001-r{revision_no}"
    if category is None:
        category = "clarity" if severity == "advisory" else "missing_verification"
    if missing_material is None:
        missing_material = "缺少相关材料" if category.startswith("missing_") else ""
    if claim is None:
        claim = f"{seat} 第 {number} 项问题"
    if required_change is None:
        required_change = f"修正 {seat} 第 {number} 项问题"
    if evidence is None:
        evidence = [
            {
                "source": "proposal",
                "ref": f"{revision_id}#proposed-solution",
                "quote": "方案中的原句",
            }
        ]
    return {
        "id": f"{evaluation_id}/{seat}/F{number:02d}",
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": revision_id,
            "anchor": "## Proposed Solution",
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


def _prior_review(
    finding_id: str,
    resolution: str = "resolved",
    reason: str = "复核说明",
    *,
    revision_no: int = 2,
) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "resolution": resolution,
        "reason": reason,
        "evidence": [
            {
                "source": "proposal",
                "ref": f"proposal-0001-r{revision_no}#context",
                "quote": "复核所据方案内容",
            }
        ],
    }


def _prior_result(
    finding_id: str,
    seat: str,
    resolution: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "seat": seat,
        "resolution": resolution,
        "closed": resolution in ("resolved", "withdrawn"),
        "reason": reason,
    }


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
    status: str = "complete",
    target: dict[str, Any] | None = None,
    plan_ref: dict[str, Any] | None = None,
    review_id: str | None = None,
) -> dict[str, Any]:
    revision_id = f"proposal-0001-r{revision_no}"
    if target is None:
        target = {
            "proposal_revision_id": revision_id,
            "content_hash": _proposal_hash(revision_no),
        }
    if plan_ref is None:
        pref = _plan_ref(api, max_revisions)
        plan_ref = {"plan_id": pref["plan_id"], "content_hash": pref["content_hash"]}
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": (
            review_id if review_id is not None else f"{evaluation_id}/{seat}/R{round_no}"
        ),
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "seat": seat,
        "target": copy.deepcopy(target),
        "plan_ref": copy.deepcopy(plan_ref),
        "status": status,
        "findings": copy.deepcopy(findings) if findings is not None else [],
        "prior_finding_reviews": (
            copy.deepcopy(prior_finding_reviews) if prior_finding_reviews is not None else []
        ),
        "notes": list(notes) if notes is not None else [],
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


def _round_input(
    api: Any,
    *,
    reviews: list[dict[str, Any]],
    evaluation_id: str = "eval-0001",
    cycle_id: str = "ecycle-0001",
    round_no: int = 1,
    revision_no: int = 1,
    max_revisions: int = 2,
    revisions_used: int = 0,
    prior_findings: list[dict[str, Any]] | None = None,
    author_response: dict[str, Any] | None = None,
    target: dict[str, Any] | None = None,
    plan_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if target is None:
        target = {
            "proposal_revision_id": f"proposal-0001-r{revision_no}",
            "content_hash": _proposal_hash(revision_no),
        }
    if plan_ref is None:
        plan_ref = _plan_ref(api, max_revisions)
    record: dict[str, Any] = {
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "target": copy.deepcopy(target),
        "plan_ref": copy.deepcopy(plan_ref),
        "reviews": copy.deepcopy(reviews),
        "budget": {"max_revisions": max_revisions, "revisions_used": revisions_used},
    }
    if prior_findings is not None:
        record["prior_findings"] = copy.deepcopy(prior_findings)
    if author_response is not None:
        record["author_response"] = copy.deepcopy(author_response)
    return record


def _clean_reviews(
    api: Any,
    *,
    evaluation_id: str = "eval-0001",
    round_no: int = 1,
    revision_no: int = 1,
    max_revisions: int = 2,
) -> list[dict[str, Any]]:
    return [
        _review(
            api,
            seat,
            evaluation_id=evaluation_id,
            round_no=round_no,
            revision_no=revision_no,
            max_revisions=max_revisions,
        )
        for seat in SEAT_ORDER
    ]


def _request(
    api: Any,
    *,
    evaluation_id: str = "eval-0001",
    round_no: int = 1,
    revision_no: int = 1,
    max_revisions: int = 2,
    revisions_used: int = 0,
    prior_findings: list[dict[str, Any]] | None = None,
    author_response: dict[str, Any] | None = None,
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
        "template_version": "se.evaluation.report.v1",
        "policy_version": "se-evaluation-policy-v1",
        "checklist_version": "se-evaluation-checks-v1",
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
        "revision_request_ref": None,
        "author_response_ref": None,
    }


def _call_decide(
    api: Any,
    round_input: dict[str, Any],
    label: str,
    *,
    repeat: bool = False,
) -> Any:
    before = copy.deepcopy(round_input)
    try:
        result = api.decide_round(round_input)
    except Exception as exc:  # noqa: BLE001 - verify must surface a red AssertionError
        raise AssertionError(
            f"#43b {label}：decide_round 抛出 {type(exc).__name__}：{exc}"
        ) from None
    _ok(round_input == before, f"{label}：decide_round 修改了输入 mapping")
    if repeat:
        try:
            again = api.decide_round(copy.deepcopy(before))
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"#43b {label}：decide_round 重复调用抛出 {type(exc).__name__}：{exc}"
            ) from None
        _ok(again == result, f"{label}：decide_round 重复调用结果不一致（非确定性）")
    return result


def _call_build_revision_request(
    api: Any,
    decision: dict[str, Any],
    reviews: list[dict[str, Any]],
    *,
    prior_findings: list[dict[str, Any]] | None = None,
    label: str,
) -> dict[str, Any]:
    decision_before = copy.deepcopy(decision)
    reviews_before = copy.deepcopy(reviews)
    prior_before = copy.deepcopy(prior_findings)
    try:
        if prior_findings is None:
            result = api.build_revision_request(decision, reviews)
        else:
            result = api.build_revision_request(decision, reviews, prior_findings=prior_findings)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：build_revision_request 抛出 {type(exc).__name__}：{exc}"
        ) from None
    _ok(
        decision == decision_before and reviews == reviews_before,
        f"{label}：build_revision_request 修改了 decision/reviews 输入",
    )
    if prior_findings is not None:
        _ok(
            prior_findings == prior_before,
            f"{label}：build_revision_request 修改了 prior_findings 输入",
        )
    return result


def _expect_contract_error(api: Any, fn: Any, label: str) -> None:
    try:
        fn()
    except api.EvaluationContractError:
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：期望 EvaluationContractError，实际抛出 {type(exc).__name__}：{exc}"
        ) from None
    raise AssertionError(f"#43b {label}：期望 EvaluationContractError，实际未抛出")


def _assert_incomplete(api: Any, result: Any, label: str) -> None:
    _ok(
        isinstance(result, dict),
        f"{label}：incomplete 结果必须是 dict，实际 {type(result).__name__}",
    )
    _ok(
        set(result) == {"execution_status", "errors"},
        f"{label}：incomplete 结果字段应为 execution_status/errors，实际 {sorted(result)}",
    )
    _ok(
        result["execution_status"] == "incomplete",
        f"{label}：execution_status 应为 incomplete，实际 {result['execution_status']!r}",
    )
    errors = result["errors"]
    _ok(
        isinstance(errors, list) and len(errors) > 0,
        f"{label}：incomplete.errors 必须是非空 list",
    )
    for index, error in enumerate(errors):
        _ok(
            isinstance(error, str) and bool(error.strip()),
            f"{label}：errors[{index}] 必须是非空字符串",
        )
    for forbidden in (
        "outcome",
        "rule_id",
        "decision_id",
        "reason_codes",
        "next_action",
        "open_blocking_finding_ids",
    ):
        _ok(forbidden not in result, f"{label}：incomplete 结果不得包含 {forbidden}")


def _assert_complete(
    api: Any,
    result: Any,
    *,
    label: str,
    rule_id: str,
    outcome: str,
    reason_code: str,
    evaluation_id: str = "eval-0001",
    cycle_id: str = "ecycle-0001",
    round_no: int = 1,
    revision_no: int = 1,
    max_revisions: int = 2,
    revisions_used: int = 0,
    open_ids: list[str],
    advisory_ids: list[str],
    prior_results: list[dict[str, Any]],
) -> dict[str, Any]:
    _ok(
        isinstance(result, dict),
        f"{label}：decide_round 必须返回 dict，实际 {type(result).__name__}",
    )
    try:
        api.validate_record("decision", result)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：decision 未通过 validate_record：{type(exc).__name__}：{exc}"
        ) from None
    expected = EXPECTED_RULE_TABLE.get(rule_id)
    _ok(expected is not None, f"{label}：测试使用了未知 rule_id {rule_id!r}")
    expected_outcome, expected_reason = expected
    if outcome != expected_outcome or reason_code != expected_reason:
        raise AssertionError(
            f"#43b {label}：测试参数与规则表不一致：{rule_id} -> "
            f"{expected_outcome}/{expected_reason}，实际传入 {outcome}/{reason_code}"
        )
    expected_decision_id = f"evaldec-{int(evaluation_id.split('-')[1]):04d}"
    expected_target = {
        "proposal_revision_id": f"proposal-0001-r{revision_no}",
        "content_hash": _proposal_hash(revision_no),
    }
    expected_budget = {
        "max_revisions": max_revisions,
        "revisions_used": revisions_used,
        "revisions_remaining": max(0, max_revisions - revisions_used),
    }
    expected_next_action: dict[str, Any] = {"type": NEXT_ACTION_TYPES[outcome]}
    if outcome == "revise":
        expected_next_action["revision_request_ref"] = (
            f"evaluations/{evaluation_id}/revision-request.json"
        )
    elif outcome == "needs_human":
        expected_next_action["evaluation_report_ref"] = f"evaluations/{evaluation_id}/evaluation.md"
    checks = {
        "schema_version": "se.evaluation.decision.v1",
        "decision_id": expected_decision_id,
        "cycle_id": cycle_id,
        "evaluation_id": evaluation_id,
        "round_no": round_no,
        "target": expected_target,
        "policy_version": "se-evaluation-policy-v1",
        "execution_status": "complete",
        "outcome": outcome,
        "reason_codes": [reason_code],
        "rule_id": rule_id,
        "open_blocking_finding_ids": open_ids,
        "advisory_finding_ids": advisory_ids,
        "prior_finding_results": prior_results,
        "budget": expected_budget,
        "next_action": expected_next_action,
    }
    for field, expected_value in checks.items():
        actual = result.get(field)
        _ok(
            actual == expected_value,
            f"{label}：decision.{field} 应为 {expected_value!r}，实际 {actual!r}",
        )
    _ok(outcome in ALLOWED_OUTCOMES, f"{label}：outcome={outcome!r} 非自动闭集")
    _ok(
        rule_id in EXPECTED_RULE_TABLE and rule_id != "R1",
        f"{label}：rule_id={rule_id!r} 非自动规则闭集",
    )
    _ok(open_ids == _ordered_finding_ids(open_ids), f"{label}：open_ids 测试期望未排序")
    _ok(advisory_ids == _ordered_finding_ids(advisory_ids), f"{label}：advisory_ids 测试期望未排序")
    _ok(
        prior_results == _ordered_prior_results(prior_results),
        f"{label}：prior_results 测试期望未排序",
    )
    OBSERVED_RULES.add(rule_id)
    OBSERVED_OUTCOMES.add(outcome)
    OBSERVED_REASONS.add(reason_code)
    return result


def _assert_revision_request(
    api: Any,
    record: Any,
    decision: dict[str, Any],
    expected_findings: list[dict[str, Any]],
    *,
    label: str,
) -> dict[str, Any]:
    _ok(
        isinstance(record, dict),
        f"{label}：build_revision_request 必须返回 dict，实际 {type(record).__name__}",
    )
    try:
        api.validate_record("revision_request", record)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：revision_request 未通过 validate_record：{type(exc).__name__}：{exc}"
        ) from None
    evaluation_id = decision["evaluation_id"]
    expected_request_id = "revreq-" + evaluation_id.split("-")[1]
    expected_header = {
        "schema_version": "se.evaluation.revision_request.v1",
        "request_id": expected_request_id,
        "evaluation_id": evaluation_id,
        "cycle_id": decision["cycle_id"],
        "round_no": decision["round_no"],
        "target": decision["target"],
        "budget": decision["budget"],
    }
    for field, expected_value in expected_header.items():
        _ok(
            record.get(field) == expected_value,
            f"{label}：revision_request.{field} 应为 {expected_value!r}，实际 {record.get(field)!r}",
        )
    items = record.get("items")
    _ok(isinstance(items, list), f"{label}：revision_request.items 必须是 list")
    expected_ids = [finding["id"] for finding in expected_findings]
    actual_ids = [item.get("finding_id") for item in items if isinstance(item, Mapping)]
    _ok(
        actual_ids == expected_ids,
        f"{label}：revision_request.items finding_id 顺序应为 {expected_ids!r}，实际 {actual_ids!r}",
    )
    _ok(
        expected_ids == _ordered_finding_ids(expected_ids),
        f"{label}：revision_request 测试期望 finding 未按席序排序",
    )
    _ok(len(items) == len(expected_findings), f"{label}：revision_request.items 数量不符")
    for index, (item, finding) in enumerate(zip(items, expected_findings, strict=True)):
        _ok(isinstance(item, Mapping), f"{label}：items[{index}] 必须是 mapping")
        expected_checks = {
            "finding_id": finding["id"],
            "seat": finding["seat"],
            "severity": "blocking",
            "kind": finding["kind"],
            "summary": finding["claim"],
            "evidence": finding["evidence"],
            "required_change": finding["required_change"],
            "resolved_when": RESOLVED_WHEN,
            "blocking": True,
        }
        for field, expected_value in expected_checks.items():
            _ok(
                item.get(field) == expected_value,
                f"{label}：items[{index}].{field} 应为 {expected_value!r}，"
                f"实际 {item.get(field)!r}",
            )
        target = item.get("target")
        _ok(
            isinstance(target, Mapping),
            f"{label}：items[{index}].target 必须是 mapping",
        )
        _ok(
            target == finding["target"],
            f"{label}：items[{index}].target 应保留原 Finding.target "
            f"{finding['target']!r}，实际 {target!r}",
        )
    return record


def _validate_review(
    api: Any,
    review: dict[str, Any],
    request: dict[str, Any],
    *,
    prior_findings: list[dict[str, Any]] | None = None,
    label: str,
) -> None:
    review_before = copy.deepcopy(review)
    request_before = copy.deepcopy(request)
    try:
        if prior_findings is None:
            result = api.validate_review_against_request(review, request)
        else:
            result = api.validate_review_against_request(
                review, request, prior_findings=prior_findings
            )
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：validate_review_against_request 抛出 {type(exc).__name__}：{exc}"
        ) from None
    _ok(result is None, f"{label}：validate_review_against_request 应返回 None，实际 {result!r}")
    _ok(
        review == review_before and request == request_before,
        f"{label}：validate_review_against_request 修改了输入",
    )


_UNSET = object()


def _expect_review_rejected(
    api: Any,
    review: dict[str, Any],
    request: dict[str, Any],
    *,
    prior_findings: Any = _UNSET,
    label: str,
) -> None:
    try:
        if prior_findings is _UNSET:
            api.validate_review_against_request(review, request)
        else:
            api.validate_review_against_request(review, request, prior_findings=prior_findings)
    except api.EvaluationContractError:
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：期望 EvaluationContractError，实际抛出 {type(exc).__name__}：{exc}"
        ) from None
    raise AssertionError(f"#43b {label}：期望 EvaluationContractError，实际通过")


def _mut_incomplete(api: Any, label: str, mutate: Any) -> None:
    round_input = _round_input(api, reviews=_clean_reviews(api))
    mutate(round_input)
    result = _call_decide(api, round_input, label)
    _assert_incomplete(api, result, label)


def _check_e01_pass(api: Any) -> None:
    req_f01 = _finding(
        seat="requirement",
        number=1,
        severity="advisory",
        kind="owner_decision",
        category="scope_tradeoff",
    )
    req_f02 = _finding(seat="requirement", number=2, severity="advisory", category="clarity")
    feas_f10 = _finding(seat="feasibility", number=10, severity="advisory", category="clarity")
    deliv_f01 = _finding(seat="delivery", number=1, severity="advisory", category="clarity")
    reviews = [
        _review(api, "delivery", findings=[deliv_f01]),
        _review(api, "requirement", findings=[req_f02, req_f01]),
        _review(api, "feasibility", findings=[feas_f10]),
    ]
    round_input = _round_input(api, reviews=reviews)
    _ok("prior_findings" not in round_input, "E01 测试应省略 prior_findings 以验证默认值")
    _ok("author_response" not in round_input, "E01 测试应省略 author_response 以验证默认值")
    result = _call_decide(api, round_input, "E01 pass", repeat=True)
    advisory_ids = [req_f01["id"], req_f02["id"], feas_f10["id"], deliv_f01["id"]]
    _assert_complete(
        api,
        result,
        label="E01 pass",
        rule_id="R4",
        outcome="pass",
        reason_code="PASS_NO_OPEN_BLOCKING",
        open_ids=[],
        advisory_ids=advisory_ids,
        prior_results=[],
    )
    _ok(
        result["next_action"] == {"type": "accept"},
        f"E01：pass next_action 应仅为 accept，实际 {result['next_action']!r}",
    )
    _ok(
        req_f01["kind"] == "owner_decision",
        "E01：advisory owner_decision 不应进入 R2；测试夹具应保留该 kind",
    )


def _check_e02_revise_and_revision_request(api: Any) -> None:
    finding = _finding(
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
    )
    reviews = [
        _review(api, "requirement"),
        _review(api, "delivery"),
        _review(api, "feasibility", findings=[finding]),
    ]
    round_input = _round_input(api, reviews=reviews)
    decision = _call_decide(api, round_input, "E02 revise")
    _assert_complete(
        api,
        decision,
        label="E02 revise",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        open_ids=[finding["id"]],
        advisory_ids=[],
        prior_results=[],
    )
    _ok(
        decision["next_action"]
        == {
            "type": "revise",
            "revision_request_ref": "evaluations/eval-0001/revision-request.json",
        },
        f"E02：revise next_action 不符：{decision['next_action']!r}",
    )
    record = _call_build_revision_request(api, decision, reviews, label="E02 revision_request")
    _assert_revision_request(api, record, decision, [finding], label="E02 revision_request")


def _check_e03_one_blocking_and_ordering(api: Any) -> None:
    blocker = _finding(
        seat="requirement",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_scope",
    )
    reviews_one = [
        _review(api, "requirement", findings=[blocker]),
        _review(api, "feasibility"),
        _review(api, "delivery"),
    ]
    decision_one = _call_decide(api, _round_input(api, reviews=reviews_one), "E03 one blocking")
    _assert_complete(
        api,
        decision_one,
        label="E03 one blocking",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        open_ids=[blocker["id"]],
        advisory_ids=[],
        prior_results=[],
    )

    req_f02 = _finding(seat="requirement", number=2)
    req_f01 = _finding(seat="requirement", number=1)
    feas_f01 = _finding(seat="feasibility", number=1)
    deliv_f01 = _finding(seat="delivery", number=1)
    reviews_multi = [
        _review(api, "delivery", findings=[deliv_f01]),
        _review(api, "requirement", findings=[req_f02, req_f01]),
        _review(api, "feasibility", findings=[feas_f01]),
    ]
    decision_multi = _call_decide(api, _round_input(api, reviews=reviews_multi), "E03 ordering")
    ordered_findings = [req_f01, req_f02, feas_f01, deliv_f01]
    ordered_ids = [finding["id"] for finding in ordered_findings]
    _assert_complete(
        api,
        decision_multi,
        label="E03 ordering",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        open_ids=ordered_ids,
        advisory_ids=[],
        prior_results=[],
    )
    record = _call_build_revision_request(
        api, decision_multi, reviews_multi, label="E03 ordering revision_request"
    )
    _assert_revision_request(
        api,
        record,
        decision_multi,
        ordered_findings,
        label="E03 ordering revision_request",
    )


def _check_e04_owner_decision(api: Any) -> None:
    owner = _finding(
        seat="requirement",
        number=1,
        severity="blocking",
        kind="owner_decision",
        category="scope_tradeoff",
    )
    fixable = _finding(
        seat="feasibility",
        number=1,
        severity="blocking",
        kind="fixable",
        category="missing_verification",
    )
    reviews = [
        _review(api, "requirement", findings=[owner]),
        _review(api, "feasibility", findings=[fixable]),
        _review(api, "delivery"),
    ]
    decision = _call_decide(api, _round_input(api, reviews=reviews), "E04 owner new")
    _assert_complete(
        api,
        decision,
        label="E04 owner new",
        rule_id="R2",
        outcome="needs_human",
        reason_code="HUMAN_OWNER_DECISION",
        open_ids=[owner["id"], fixable["id"]],
        advisory_ids=[],
        prior_results=[],
    )

    prior = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        severity="blocking",
        kind="owner_decision",
        category="scope_tradeoff",
        revision_no=1,
    )
    review_round2 = _review(
        api,
        "requirement",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[
            _prior_review(prior["id"], "unresolved", "仍未作出取舍", revision_no=2)
        ],
    )
    reviews_round2 = [
        review_round2,
        _review(api, "feasibility", evaluation_id="eval-0002", round_no=2, revision_no=2),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    # author_response 属于提出修改要求的上一轮（eval-0001 / round 1）。
    author = _author_response(
        "eval-0001",
        1,
        2,
        [_author_item(prior["id"], "disputed", statement="作者认为可由默认值决定")],
    )
    round_input = _round_input(
        api,
        reviews=reviews_round2,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=2,
        prior_findings=[prior],
        author_response=author,
    )
    decision_prior = _call_decide(api, round_input, "E04 owner prior priority")
    _assert_complete(
        api,
        decision_prior,
        label="E04 owner prior priority",
        rule_id="R2",
        outcome="needs_human",
        reason_code="HUMAN_OWNER_DECISION",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=2,
        open_ids=[prior["id"]],
        advisory_ids=[],
        prior_results=[_prior_result(prior["id"], "requirement", "unresolved", "仍未作出取舍")],
    )


def _check_e05_incomplete(api: Any) -> None:
    def missing_review(ri: dict[str, Any]) -> None:
        ri["reviews"] = ri["reviews"][:2]

    def duplicate_seat(ri: dict[str, Any]) -> None:
        ri["reviews"][2] = copy.deepcopy(ri["reviews"][0])

    def extra_review(ri: dict[str, Any]) -> None:
        ri["reviews"].append(
            _review(api, "delivery", evaluation_id="eval-0001", round_no=1, revision_no=1)
        )

    def wrong_evaluation_id(ri: dict[str, Any]) -> None:
        review = ri["reviews"][0]
        review["evaluation_id"] = "eval-0002"
        review["review_id"] = "eval-0002/requirement/R1"

    def wrong_cycle_id(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["cycle_id"] = "ecycle-0002"

    def wrong_round_no(ri: dict[str, Any]) -> None:
        review = ri["reviews"][0]
        review["round_no"] = 2
        review["review_id"] = "eval-0001/requirement/R2"

    def wrong_target_revision(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["target"] = {
            "proposal_revision_id": "proposal-0001-r2",
            "content_hash": _proposal_hash(2),
        }

    def wrong_target_hash(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["target"]["content_hash"] = _proposal_hash(2)

    def wrong_plan_id(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["plan_ref"]["plan_id"] = "evalplan-0002"

    def wrong_plan_hash(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["plan_ref"]["content_hash"] = _canonical_hash({"other": 1})

    def status_incomplete(ri: dict[str, Any]) -> None:
        ri["reviews"][0]["status"] = "incomplete"

    def invalid_review_schema(ri: dict[str, Any]) -> None:
        del ri["reviews"][0]["schema_version"]

    def invalid_finding(ri: dict[str, Any]) -> None:
        finding = _finding(seat="requirement", number=1, category="missing_scope")
        finding["missing_material"] = ""
        ri["reviews"][0]["findings"] = [finding]

    def wrong_finding_seat(ri: dict[str, Any]) -> None:
        finding = _finding(seat="feasibility", number=1)
        finding["seat"] = "requirement"
        ri["reviews"][0]["findings"] = [finding]

    def wrong_finding_revision(ri: dict[str, Any]) -> None:
        finding = _finding(seat="requirement", number=1, revision_no=2)
        ri["reviews"][0]["findings"] = [finding]

    def duplicate_finding_in_review(ri: dict[str, Any]) -> None:
        finding = _finding(seat="requirement", number=1)
        ri["reviews"][0]["findings"] = [finding, copy.deepcopy(finding)]

    variants = [
        ("E05 缺一份评审", missing_review),
        ("E05 重复席位", duplicate_seat),
        ("E05 多出一份评审", extra_review),
        ("E05 错误 evaluation_id", wrong_evaluation_id),
        ("E05 错误 cycle_id", wrong_cycle_id),
        ("E05 错误 round_no", wrong_round_no),
        ("E05 错误 target revision", wrong_target_revision),
        ("E05 错误 target hash", wrong_target_hash),
        ("E05 错误 plan_ref id", wrong_plan_id),
        ("E05 错误 plan_ref hash", wrong_plan_hash),
        ("E05 status 非 complete", status_incomplete),
        ("E05 非法 review schema", invalid_review_schema),
        ("E05 非法 finding", invalid_finding),
        ("E05 finding seat 错误", wrong_finding_seat),
        ("E05 finding target revision 错误", wrong_finding_revision),
        ("E05 review 内重复 finding id", duplicate_finding_in_review),
    ]
    for label, mutate in variants:
        _mut_incomplete(api, label, mutate)

    prior = _finding(
        evaluation_id="eval-0002",
        seat="requirement",
        number=1,
        revision_no=1,
    )
    new = _finding(
        evaluation_id="eval-0002",
        seat="requirement",
        number=1,
        revision_no=2,
    )
    req_review = _review(
        api,
        "requirement",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        findings=[new],
        prior_finding_reviews=[_prior_review(prior["id"], "unresolved", "仍未解决", revision_no=2)],
    )
    reviews_dup = [
        req_review,
        _review(api, "feasibility", evaluation_id="eval-0002", round_no=2, revision_no=2),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    dup_input = _round_input(
        api,
        reviews=reviews_dup,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_findings=[prior],
    )
    dup_result = _call_decide(api, dup_input, "E05 finding id 与 prior 重复")
    _assert_incomplete(api, dup_result, "E05 finding id 与 prior 重复")

    e16_rev = _round_input(
        api,
        reviews=[_review(api, seat, revision_no=2) for seat in SEAT_ORDER],
        target={
            "proposal_revision_id": "proposal-0001-r1",
            "content_hash": _proposal_hash(1),
        },
    )
    e16_rev_result = _call_decide(api, e16_rev, "E16 输入 target 与评审 target 不一致")
    _assert_incomplete(api, e16_rev_result, "E16 输入 target 与评审 target 不一致")

    e16_hash = _round_input(
        api,
        reviews=_clean_reviews(api),
        target={
            "proposal_revision_id": "proposal-0001-r1",
            "content_hash": _proposal_hash(2),
        },
    )
    e16_hash_result = _call_decide(api, e16_hash, "E16 输入 target hash 与评审不一致")
    _assert_incomplete(api, e16_hash_result, "E16 输入 target hash 与评审不一致")


def _check_e07_prior_closed(api: Any) -> None:
    for resolution, reason in (
        ("resolved", "已补充规则与恢复场景"),
        ("withdrawn", "作者改走其他路径，撤回原意见"),
    ):
        prior = _finding(
            evaluation_id="eval-0001",
            seat="feasibility",
            number=1,
            revision_no=1,
        )
        reviews = [
            _review(api, "requirement", evaluation_id="eval-0002", round_no=2, revision_no=2),
            _review(
                api,
                "feasibility",
                evaluation_id="eval-0002",
                round_no=2,
                revision_no=2,
                prior_finding_reviews=[
                    _prior_review(prior["id"], resolution, reason, revision_no=2)
                ],
            ),
            _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
        ]
        round_input = _round_input(
            api,
            reviews=reviews,
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=1,
            prior_findings=[prior],
        )
        label = f"E07 prior {resolution}"
        decision = _call_decide(api, round_input, label)
        _assert_complete(
            api,
            decision,
            label=label,
            rule_id="R4",
            outcome="pass",
            reason_code="PASS_NO_OPEN_BLOCKING",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=1,
            open_ids=[],
            advisory_ids=[],
            prior_results=[_prior_result(prior["id"], "feasibility", resolution, reason)],
        )
        _expect_contract_error(
            api,
            lambda d=decision, r=reviews: api.build_revision_request(d, r),
            f"{label}：build_revision_request 对 pass 必须抛出",
        )
        _expect_contract_error(
            api,
            lambda d=decision, r=reviews, p=[prior]: api.build_revision_request(
                d, r, prior_findings=p
            ),
            f"{label}：build_revision_request(pass, prior_findings) 必须抛出",
        )


def _check_e08_progress_new_blocking(api: Any) -> None:
    prior_req = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        revision_no=1,
        category="missing_scope",
    )
    prior_feas = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    new_deliv = _finding(
        evaluation_id="eval-0002",
        seat="delivery",
        number=1,
        revision_no=2,
    )
    reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(prior_req["id"], "unresolved", "范围仍未补充", revision_no=2)
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(prior_feas["id"], "resolved", "已补充验证办法", revision_no=2)
            ],
        ),
        _review(
            api,
            "delivery",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_deliv],
        ),
    ]
    round_input = _round_input(
        api,
        reviews=reviews,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        prior_findings=[prior_req, prior_feas],
    )
    decision = _call_decide(api, round_input, "E08 progress + new blocking")
    expected_open = [prior_req["id"], new_deliv["id"]]
    expected_prior = [
        _prior_result(prior_req["id"], "requirement", "unresolved", "范围仍未补充"),
        _prior_result(prior_feas["id"], "feasibility", "resolved", "已补充验证办法"),
    ]
    _assert_complete(
        api,
        decision,
        label="E08 progress + new blocking",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        open_ids=expected_open,
        advisory_ids=[],
        prior_results=expected_prior,
    )
    # 跨轮遗留项：round2 (eval-0002) 引用 eval-0001 的旧阻断；build_revision_request
    # 生成的 item 保留原 finding_id 与原 Finding.target（revision proposal-0001-r1），
    # 且 validate_record("revision_request") 通过（spec §4.10 跨轮遗留项）。
    cross_closed = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        revision_no=1,
        category="missing_scope",
    )
    cross_open = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    cross_reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(cross_closed["id"], "resolved", "已补充范围", revision_no=2)
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(cross_open["id"], "unresolved", "验证仍缺", revision_no=2)
            ],
        ),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    cross_input = _round_input(
        api,
        reviews=cross_reviews,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        prior_findings=[cross_closed, cross_open],
    )
    cross_decision = _call_decide(api, cross_input, "E08 cross-round build decide")
    _assert_complete(
        api,
        cross_decision,
        label="E08 cross-round build decide",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        open_ids=[cross_open["id"]],
        advisory_ids=[],
        prior_results=[
            _prior_result(cross_closed["id"], "requirement", "resolved", "已补充范围"),
            _prior_result(cross_open["id"], "feasibility", "unresolved", "验证仍缺"),
        ],
    )
    cross_record = _call_build_revision_request(
        api,
        cross_decision,
        cross_reviews,
        prior_findings=[cross_closed, cross_open],
        label="E08 cross-round revision_request",
    )
    _assert_revision_request(
        api,
        cross_record,
        cross_decision,
        [cross_open],
        label="E08 cross-round revision_request",
    )
    cross_item = cross_record["items"][0]
    _ok(
        cross_item["finding_id"] == "eval-0001/feasibility/F01",
        f"E08：跨轮 item 应保留原 finding_id，实际 {cross_item['finding_id']!r}",
    )
    _ok(
        cross_item["target"] == cross_open["target"],
        f"E08：跨轮 item 应保留原 Finding.target，实际 {cross_item['target']!r}",
    )
    _ok(
        cross_item["target"]["revision"] == "proposal-0001-r1",
        f"E08：跨轮 item target.revision 应为 proposal-0001-r1，实际 {cross_item['target']!r}",
    )


def _check_e09_no_progress(api: Any) -> None:
    prior = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    variants = [
        ("E09 无进展 used1<max2", 1, 2, 1),
        ("E09 R5 优先于 R6", 2, 2, 0),
        ("E09 round_no>1 优先条件", 0, 2, 2),
    ]
    for label, revisions_used, max_revisions, remaining in variants:
        reviews = [
            _review(api, "requirement", evaluation_id="eval-0002", round_no=2, revision_no=2),
            _review(
                api,
                "feasibility",
                evaluation_id="eval-0002",
                round_no=2,
                revision_no=2,
                prior_finding_reviews=[
                    _prior_review(prior["id"], "unresolved", "仍未解决", revision_no=2)
                ],
            ),
            _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
        ]
        round_input = _round_input(
            api,
            reviews=reviews,
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=max_revisions,
            revisions_used=revisions_used,
            prior_findings=[prior],
        )
        decision = _call_decide(api, round_input, label)
        _assert_complete(
            api,
            decision,
            label=label,
            rule_id="R5",
            outcome="needs_human",
            reason_code="HUMAN_NO_PROGRESS",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=max_revisions,
            revisions_used=revisions_used,
            open_ids=[prior["id"]],
            advisory_ids=[],
            prior_results=[_prior_result(prior["id"], "feasibility", "unresolved", "仍未解决")],
        )
        _ok(
            decision["budget"]["revisions_remaining"] == remaining,
            f"{label}：budget.revisions_remaining 应为 {remaining}",
        )


def _check_e10_budget_exhausted(api: Any) -> None:
    prior_req = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        revision_no=1,
    )
    prior_feas = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    base_reviews = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0003",
            round_no=3,
            revision_no=3,
            prior_finding_reviews=[
                _prior_review(prior_req["id"], "resolved", "已解决范围", revision_no=3)
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0003",
            round_no=3,
            revision_no=3,
            prior_finding_reviews=[
                _prior_review(prior_feas["id"], "unresolved", "验证仍缺", revision_no=3)
            ],
        ),
        _review(api, "delivery", evaluation_id="eval-0003", round_no=3, revision_no=3),
    ]
    expected_prior = [
        _prior_result(prior_req["id"], "requirement", "resolved", "已解决范围"),
        _prior_result(prior_feas["id"], "feasibility", "unresolved", "验证仍缺"),
    ]
    for label, revisions_used in (
        ("E10 budget exhausted", 2),
        ("E10 budget exceeded clamp", 3),
    ):
        round_input = _round_input(
            api,
            reviews=base_reviews,
            evaluation_id="eval-0003",
            round_no=3,
            revision_no=3,
            max_revisions=2,
            revisions_used=revisions_used,
            prior_findings=[prior_req, prior_feas],
        )
        decision = _call_decide(api, round_input, label)
        _assert_complete(
            api,
            decision,
            label=label,
            rule_id="R6",
            outcome="needs_human",
            reason_code="HUMAN_REVISION_BUDGET_EXHAUSTED",
            evaluation_id="eval-0003",
            round_no=3,
            revision_no=3,
            max_revisions=2,
            revisions_used=revisions_used,
            open_ids=[prior_feas["id"]],
            advisory_ids=[],
            prior_results=expected_prior,
        )
        _ok(
            decision["budget"]["revisions_remaining"] == 0,
            f"{label}：budget.revisions_remaining 应被夹到 0",
        )

    blocking = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    reviews_zero = [
        _review(api, "requirement", round_no=1, revision_no=1, max_revisions=0),
        _review(
            api,
            "feasibility",
            round_no=1,
            revision_no=1,
            max_revisions=0,
            findings=[blocking],
        ),
        _review(api, "delivery", round_no=1, revision_no=1, max_revisions=0),
    ]
    round_zero = _round_input(
        api,
        reviews=reviews_zero,
        evaluation_id="eval-0001",
        round_no=1,
        revision_no=1,
        max_revisions=0,
        revisions_used=0,
    )
    decision_zero = _call_decide(api, round_zero, "E10 max_revisions=0 round1 blocking")
    _assert_complete(
        api,
        decision_zero,
        label="E10 max_revisions=0 round1 blocking",
        rule_id="R6",
        outcome="needs_human",
        reason_code="HUMAN_REVISION_BUDGET_EXHAUSTED",
        max_revisions=0,
        revisions_used=0,
        open_ids=[blocking["id"]],
        advisory_ids=[],
        prior_results=[],
    )


def _check_e11_dispute(api: Any) -> None:
    def build_case(
        action: str,
        resolution: str,
        *,
        revisions_used: int,
        max_revisions: int,
        reason: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        prior = _finding(
            evaluation_id="eval-0001",
            seat="feasibility",
            number=1,
            revision_no=1,
        )
        reviews = [
            _review(api, "requirement", evaluation_id="eval-0002", round_no=2, revision_no=2),
            _review(
                api,
                "feasibility",
                evaluation_id="eval-0002",
                round_no=2,
                revision_no=2,
                prior_finding_reviews=[
                    _prior_review(prior["id"], resolution, reason, revision_no=2)
                ],
            ),
            _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
        ]
        # author_response 属于提出修改要求的上一轮（eval-0001 / round 1）。
        author = _author_response(
            "eval-0001",
            1,
            2,
            [_author_item(prior["id"], action, statement="作者逐条回应")],
        )
        round_input = _round_input(
            api,
            reviews=reviews,
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=max_revisions,
            revisions_used=revisions_used,
            prior_findings=[prior],
            author_response=author,
        )
        return prior, reviews, round_input

    for action in ("disputed", "needs_human"):
        prior, _reviews, round_input = build_case(
            action,
            "unresolved",
            revisions_used=2,
            max_revisions=2,
            reason="原评审仍维持意见",
        )
        label = f"E11 {action} + unresolved"
        decision = _call_decide(api, round_input, label)
        _assert_complete(
            api,
            decision,
            label=label,
            rule_id="R3",
            outcome="needs_human",
            reason_code="HUMAN_DISPUTE_UNRESOLVED",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=2,
            open_ids=[prior["id"]],
            advisory_ids=[],
            prior_results=[
                _prior_result(prior["id"], "feasibility", "unresolved", "原评审仍维持意见")
            ],
        )

    for resolution, reason in (
        ("resolved", "已解决争议"),
        ("withdrawn", "作者撤回相关需求"),
    ):
        prior, _reviews, round_input = build_case(
            "disputed",
            resolution,
            revisions_used=1,
            max_revisions=2,
            reason=reason,
        )
        label = f"E11 disputed + {resolution}"
        decision = _call_decide(api, round_input, label)
        _assert_complete(
            api,
            decision,
            label=label,
            rule_id="R4",
            outcome="pass",
            reason_code="PASS_NO_OPEN_BLOCKING",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=1,
            open_ids=[],
            advisory_ids=[],
            prior_results=[_prior_result(prior["id"], "feasibility", resolution, reason)],
        )


def _check_author_response_binding(api: Any) -> None:
    round1_author = _author_response(
        "eval-0001",
        1,
        1,
        [_author_item("eval-0001/requirement/F01", "disputed", statement="作者回应")],
    )
    round1_input = _round_input(api, reviews=_clean_reviews(api), author_response=round1_author)
    round1_result = _call_decide(api, round1_input, "E11 author_response 第 1 轮非 None 拒绝")
    _assert_incomplete(api, round1_result, "E11 author_response 第 1 轮非 None 拒绝")

    prior = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    reviews = [
        _review(api, "requirement", evaluation_id="eval-0002", round_no=2, revision_no=2),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(prior["id"], "unresolved", "仍未解决", revision_no=2)
            ],
        ),
        _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
    ]
    item = _author_item(prior["id"], "disputed", statement="作者逐条回应")

    def round2_input(author: dict[str, Any]) -> dict[str, Any]:
        return _round_input(
            api,
            reviews=reviews,
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=1,
            prior_findings=[prior],
            author_response=author,
        )

    cases = [
        (
            "E11 author_response 同轮 eval-0002/round2 拒绝",
            _author_response("eval-0002", 2, 2, [item]),
        ),
        (
            "E11 author_response 错误 cycle_id 拒绝",
            _author_response("eval-0001", 1, 2, [item], cycle_id="ecycle-0002"),
        ),
        (
            "E11 author_response 错误 round_no 拒绝",
            _author_response("eval-0001", 2, 2, [item]),
        ),
    ]
    for label, author in cases:
        result = _call_decide(api, round2_input(author), label)
        _assert_incomplete(api, result, label)


def _check_e12_prior_review_completeness(api: Any) -> None:
    prior = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )

    def expect_incomplete(
        label: str,
        *,
        prior_findings: list[dict[str, Any]],
        feasibility_reviews: list[dict[str, Any]],
        requirement_reviews: list[dict[str, Any]] | None = None,
    ) -> None:
        reviews = [
            _review(
                api,
                "requirement",
                evaluation_id="eval-0002",
                round_no=2,
                revision_no=2,
                prior_finding_reviews=requirement_reviews,
            ),
            _review(
                api,
                "feasibility",
                evaluation_id="eval-0002",
                round_no=2,
                revision_no=2,
                prior_finding_reviews=feasibility_reviews,
            ),
            _review(api, "delivery", evaluation_id="eval-0002", round_no=2, revision_no=2),
        ]
        round_input = _round_input(
            api,
            reviews=reviews,
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            max_revisions=2,
            revisions_used=1,
            prior_findings=prior_findings,
        )
        result = _call_decide(api, round_input, label)
        _assert_incomplete(api, result, label)

    expect_incomplete(
        "E12 漏写本席旧阻断复核",
        prior_findings=[prior],
        feasibility_reviews=[],
    )
    resolved = _prior_review(prior["id"], "resolved", "已解决", revision_no=2)
    expect_incomplete(
        "E12 外席也复核旧阻断（外席无效）",
        prior_findings=[prior],
        feasibility_reviews=[resolved],
        requirement_reviews=[copy.deepcopy(resolved)],
    )
    expect_incomplete(
        "E12 仅外席复核旧阻断（不能替原席关闭）",
        prior_findings=[prior],
        feasibility_reviews=[],
        requirement_reviews=[copy.deepcopy(resolved)],
    )
    expect_incomplete(
        "E12 未知 resolution",
        prior_findings=[prior],
        feasibility_reviews=[_prior_review(prior["id"], "done", "非法结论", revision_no=2)],
    )
    expect_incomplete(
        "E12 重复 prior_finding_reviews 条目",
        prior_findings=[prior],
        feasibility_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
        ],
    )
    expect_incomplete(
        "E12 条目引用非 prior finding",
        prior_findings=[prior],
        feasibility_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review("eval-0001/feasibility/F99", "resolved", "不存在", revision_no=2),
        ],
    )
    prior_waived = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=2,
        revision_no=1,
        status="waived",
    )
    expect_incomplete(
        "E12 条目引用非 open prior finding",
        prior_findings=[prior, prior_waived],
        feasibility_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review(prior_waived["id"], "resolved", "已豁免", revision_no=2),
        ],
    )
    prior_advisory = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=3,
        revision_no=1,
        severity="advisory",
        category="clarity",
    )
    expect_incomplete(
        "E12 条目引用 advisory prior finding",
        prior_findings=[prior, prior_advisory],
        feasibility_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review(prior_advisory["id"], "resolved", "建议已处理", revision_no=2),
        ],
    )


def _check_determinism_priority_e18(api: Any) -> None:
    req_f01 = _finding(seat="requirement", number=1)
    req_f02 = _finding(seat="requirement", number=2, severity="advisory", category="clarity")
    feas_f01 = _finding(seat="feasibility", number=1)
    deliv_f01 = _finding(seat="delivery", number=1)
    deliv_f02 = _finding(seat="delivery", number=2, severity="advisory", category="clarity")
    reviews_a = [
        _review(api, "delivery", findings=[deliv_f01, deliv_f02]),
        _review(api, "requirement", findings=[req_f01, req_f02]),
        _review(api, "feasibility", findings=[feas_f01]),
    ]
    reviews_b = [
        copy.deepcopy(reviews_a[2]),
        copy.deepcopy(reviews_a[0]),
        copy.deepcopy(reviews_a[1]),
    ]
    expected_open = [req_f01["id"], feas_f01["id"], deliv_f01["id"]]
    expected_advisory = [req_f02["id"], deliv_f02["id"]]
    result_a = _call_decide(
        api, _round_input(api, reviews=reviews_a), "E15/E17 repeat", repeat=True
    )
    result_b = _call_decide(api, _round_input(api, reviews=reviews_b), "E15/E17 permuted reviews")
    _ok(result_a == result_b, "E15/E17：评审输入顺序变化导致决定结果不一致")
    _assert_complete(
        api,
        result_a,
        label="E15/E17 determinism",
        rule_id="R7",
        outcome="revise",
        reason_code="REVISE_BLOCKING_FINDINGS",
        open_ids=expected_open,
        advisory_ids=expected_advisory,
        prior_results=[],
    )
    record_one = _call_build_revision_request(
        api, result_a, reviews_a, label="E17 revision_request repeat 1"
    )
    record_two = _call_build_revision_request(
        api, result_a, reviews_a, label="E17 revision_request repeat 2"
    )
    _ok(record_one == record_two, "E17：build_revision_request 重复调用结果不一致")
    _assert_revision_request(
        api,
        record_one,
        result_a,
        [req_f01, feas_f01, deliv_f01],
        label="E17 revision_request",
    )

    prior_req = _finding(
        evaluation_id="eval-0001",
        seat="requirement",
        number=1,
        revision_no=1,
    )
    prior_feas = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    new_deliv = _finding(
        evaluation_id="eval-0002",
        seat="delivery",
        number=1,
        revision_no=2,
    )
    reviews_r3 = [
        _review(
            api,
            "requirement",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(prior_req["id"], "unresolved", "仍未补充范围", revision_no=2)
            ],
        ),
        _review(
            api,
            "feasibility",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            prior_finding_reviews=[
                _prior_review(prior_feas["id"], "resolved", "已补充验证", revision_no=2)
            ],
        ),
        _review(
            api,
            "delivery",
            evaluation_id="eval-0002",
            round_no=2,
            revision_no=2,
            findings=[new_deliv],
        ),
    ]
    author = _author_response(
        "eval-0001",
        1,
        2,
        [_author_item(prior_req["id"], "disputed", statement="作者不同意范围意见")],
    )
    round_r3 = _round_input(
        api,
        reviews=reviews_r3,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        prior_findings=[prior_req, prior_feas],
        author_response=author,
    )
    decision_r3 = _call_decide(api, round_r3, "E15 R3 优先于 R7")
    _assert_complete(
        api,
        decision_r3,
        label="E15 R3 优先于 R7",
        rule_id="R3",
        outcome="needs_human",
        reason_code="HUMAN_DISPUTE_UNRESOLVED",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        max_revisions=2,
        revisions_used=1,
        open_ids=[prior_req["id"], new_deliv["id"]],
        advisory_ids=[],
        prior_results=[
            _prior_result(prior_req["id"], "requirement", "unresolved", "仍未补充范围"),
            _prior_result(prior_feas["id"], "feasibility", "resolved", "已补充验证"),
        ],
    )

    clean_zero = [_review(api, seat, max_revisions=0) for seat in SEAT_ORDER]
    round_r4 = _round_input(
        api,
        reviews=clean_zero,
        max_revisions=0,
        revisions_used=0,
    )
    decision_r4 = _call_decide(api, round_r4, "E15 R4 优先于 R6")
    _assert_complete(
        api,
        decision_r4,
        label="E15 R4 优先于 R6",
        rule_id="R4",
        outcome="pass",
        reason_code="PASS_NO_OPEN_BLOCKING",
        max_revisions=0,
        revisions_used=0,
        open_ids=[],
        advisory_ids=[],
        prior_results=[],
    )

    pass_reviews = _clean_reviews(api)
    pass_decision = _call_decide(
        api, _round_input(api, reviews=pass_reviews), "E18 pass for build raise"
    )
    _assert_complete(
        api,
        pass_decision,
        label="E18 pass for build raise",
        rule_id="R4",
        outcome="pass",
        reason_code="PASS_NO_OPEN_BLOCKING",
        open_ids=[],
        advisory_ids=[],
        prior_results=[],
    )
    _expect_contract_error(
        api,
        lambda: api.build_revision_request(pass_decision, pass_reviews),
        "E18 build_revision_request(pass) 必须抛出",
    )
    _expect_contract_error(
        api,
        lambda: api.build_revision_request(pass_decision, pass_reviews, prior_findings=[]),
        "E18 build_revision_request(pass, prior_findings=[]) 必须抛出",
    )

    owner = _finding(
        seat="requirement",
        number=1,
        severity="blocking",
        kind="owner_decision",
        category="scope_tradeoff",
    )
    human_reviews = [
        _review(api, "requirement", findings=[owner]),
        _review(api, "feasibility"),
        _review(api, "delivery"),
    ]
    human_decision = _call_decide(
        api, _round_input(api, reviews=human_reviews), "E18 needs_human for build raise"
    )
    _assert_complete(
        api,
        human_decision,
        label="E18 needs_human for build raise",
        rule_id="R2",
        outcome="needs_human",
        reason_code="HUMAN_OWNER_DECISION",
        open_ids=[owner["id"]],
        advisory_ids=[],
        prior_results=[],
    )
    _expect_contract_error(
        api,
        lambda: api.build_revision_request(human_decision, human_reviews),
        "E18 build_revision_request(needs_human) 必须抛出",
    )
    _ok(
        "terminate" not in str(human_decision["outcome"]) and human_decision["rule_id"] != "R1",
        "E18：自动规则不得输出 terminate 或规则 R1",
    )


def _assert_request_valid(api: Any, request: dict[str, Any], label: str) -> None:
    try:
        api.validate_record("evaluation_request", request)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#43b {label}：测试夹具 evaluation_request 未通过 validate_record："
            f"{type(exc).__name__}：{exc}"
        ) from None


def _check_validate_review_against_request(api: Any) -> None:
    request1 = _request(api)
    _assert_request_valid(api, request1, "validate_review request1")
    review1 = _review(api, "requirement")
    _validate_review(api, review1, request1, label="validate_review 合法 r1（默认 prior_findings）")

    prior = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=1,
        revision_no=1,
    )
    request2 = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[prior],
    )
    _assert_request_valid(api, request2, "validate_review request2")
    review2 = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[_prior_review(prior["id"], "resolved", "已解决", revision_no=2)],
    )
    _validate_review(
        api,
        review2,
        request2,
        prior_findings=[prior],
        label="validate_review 合法 r2（含 prior 覆盖）",
    )

    def expect_r1_rejected(label: str, review: dict[str, Any]) -> None:
        _expect_review_rejected(api, review, request1, label=label)

    wrong_eval = _with(review1, evaluation_id="eval-0002", review_id="eval-0002/requirement/R1")
    expect_r1_rejected("validate_review 错误 evaluation_id", wrong_eval)
    expect_r1_rejected("validate_review 错误 cycle_id", _with(review1, cycle_id="ecycle-0002"))
    expect_r1_rejected(
        "validate_review 错误 round_no",
        _with(review1, round_no=2, review_id="eval-0001/requirement/R2"),
    )
    for bad_seat in ("security", ""):
        expect_r1_rejected(
            f"validate_review 错误 seat {bad_seat!r}",
            _with(
                review1,
                seat=bad_seat,
                review_id=f"eval-0001/{bad_seat}/R1",
            ),
        )
    expect_r1_rejected(
        "validate_review 错误 target revision",
        _with(
            review1,
            target={
                "proposal_revision_id": "proposal-0001-r2",
                "content_hash": _proposal_hash(2),
            },
        ),
    )
    expect_r1_rejected(
        "validate_review 错误 target hash",
        _with(
            review1,
            target={
                "proposal_revision_id": "proposal-0001-r1",
                "content_hash": _proposal_hash(2),
            },
        ),
    )
    expect_r1_rejected(
        "validate_review 错误 plan_ref id",
        _with(
            review1,
            plan_ref={
                "plan_id": "evalplan-0002",
                "content_hash": review1["plan_ref"]["content_hash"],
            },
        ),
    )
    expect_r1_rejected(
        "validate_review 错误 plan_ref hash",
        _with(
            review1,
            plan_ref={
                "plan_id": review1["plan_ref"]["plan_id"],
                "content_hash": _canonical_hash({"other": 1}),
            },
        ),
    )
    expect_r1_rejected(
        "validate_review 非法 review schema",
        _without(review1, "schema_version"),
    )
    bad_anchor = _finding(seat="requirement", number=1)
    bad_anchor["target"]["anchor"] = ""
    expect_r1_rejected(
        "validate_review finding anchor 为空",
        _review(api, "requirement", findings=[bad_anchor]),
    )
    bad_rev = _finding(seat="requirement", number=1, revision_no=2)
    expect_r1_rejected(
        "validate_review finding target revision 不符",
        _review(api, "requirement", findings=[bad_rev]),
    )
    bad_owner = _finding(seat="feasibility", number=1)
    bad_owner["seat"] = "requirement"
    expect_r1_rejected(
        "validate_review finding 归属席位不一致",
        _review(api, "requirement", findings=[bad_owner]),
    )
    stray_prior = _review(
        api,
        "requirement",
        prior_finding_reviews=[
            _prior_review("eval-0001/requirement/F01", "resolved", "无对应 prior", revision_no=1)
        ],
    )
    expect_r1_rejected("validate_review 默认 prior_findings 为空时杂项复核应拒绝", stray_prior)

    missing_cover = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
    )
    _expect_review_rejected(
        api,
        missing_cover,
        request2,
        prior_findings=[prior],
        label="validate_review 漏写本席 prior 复核",
    )
    foreign = _review(
        api,
        "requirement",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[_prior_review(prior["id"], "resolved", "越席关闭", revision_no=2)],
    )
    _expect_review_rejected(
        api,
        foreign,
        request2,
        prior_findings=[prior],
        label="validate_review 外席复核 prior finding",
    )
    duplicate = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
        ],
    )
    _expect_review_rejected(
        api,
        duplicate,
        request2,
        prior_findings=[prior],
        label="validate_review prior 复核重复条目",
    )
    unknown = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[_prior_review(prior["id"], "done", "非法结论", revision_no=2)],
    )
    _expect_review_rejected(
        api,
        unknown,
        request2,
        prior_findings=[prior],
        label="validate_review 未知 resolution",
    )
    non_prior = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review("eval-0001/feasibility/F99", "resolved", "不存在", revision_no=2),
        ],
    )
    _expect_review_rejected(
        api,
        non_prior,
        request2,
        prior_findings=[prior],
        label="validate_review 复核条目引用非 prior finding",
    )
    prior_waived = _finding(
        evaluation_id="eval-0001",
        seat="feasibility",
        number=2,
        revision_no=1,
        status="waived",
    )
    request_waived = _request(
        api,
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        revisions_used=1,
        prior_findings=[prior, prior_waived],
    )
    _assert_request_valid(api, request_waived, "validate_review request waived")
    waived_entry = _review(
        api,
        "feasibility",
        evaluation_id="eval-0002",
        round_no=2,
        revision_no=2,
        prior_finding_reviews=[
            _prior_review(prior["id"], "resolved", "已解决", revision_no=2),
            _prior_review(prior_waived["id"], "resolved", "已豁免", revision_no=2),
        ],
    )
    _expect_review_rejected(
        api,
        waived_entry,
        request_waived,
        prior_findings=[prior, prior_waived],
        label="validate_review 复核条目引用非 open prior",
    )


def main() -> None:
    api = evaluation
    _require_api(api)
    _check_e01_pass(api)
    _check_e02_revise_and_revision_request(api)
    _check_e03_one_blocking_and_ordering(api)
    _check_e04_owner_decision(api)
    _check_e05_incomplete(api)
    _check_e07_prior_closed(api)
    _check_e08_progress_new_blocking(api)
    _check_e09_no_progress(api)
    _check_e10_budget_exhausted(api)
    _check_e11_dispute(api)
    _check_author_response_binding(api)
    _check_e12_prior_review_completeness(api)
    _check_determinism_priority_e18(api)
    _check_validate_review_against_request(api)
    _ok(
        OBSERVED_RULES == set(EXPECTED_RULE_TABLE),
        f"规则覆盖不完整：已观察 {sorted(OBSERVED_RULES)!r}，期望 {sorted(EXPECTED_RULE_TABLE)!r}",
    )
    _ok(
        OBSERVED_OUTCOMES == set(ALLOWED_OUTCOMES),
        f"outcome 覆盖不完整：已观察 {sorted(OBSERVED_OUTCOMES)!r}",
    )
    _ok(
        OBSERVED_REASONS == set(api.REASON_CODES),
        f"reason_code 覆盖不完整：已观察 {sorted(OBSERVED_REASONS)!r}，"
        f"期望 {sorted(api.REASON_CODES)!r}",
    )
    print(
        "OK #43b evaluation-rules：E01–E12/E15–E18 完整性、规则 R2–R7、"
        "排序/确定性、revision_request、validate_review_against_request 通过"
    )


if __name__ == "__main__":
    main()
