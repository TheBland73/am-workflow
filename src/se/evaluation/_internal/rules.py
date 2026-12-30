"""Deterministic evaluation rule engine and review/request builders (spec-evaluation §5)."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .models import (
    EVALUATION_SEATS,
    POLICY_VERSION,
    SCHEMA_VERSIONS,
    EvaluationContractError,
    validate_record,
)

_EVAL_ID_RE = re.compile(r"eval-\d{4}")
_PROPOSAL_REV_RE = re.compile(r"proposal-\d{4}-r[1-9]\d*")
_HASH_RE = re.compile(r"sha256:[0-9a-f]{64}")
_SEAT_INDEX = {seat: index for index, seat in enumerate(EVALUATION_SEATS)}
_RESOLVED_WHEN = "原提出席位在后续轮次复核确认已解决或撤回"
_CLOSED_RESOLUTIONS = ("resolved", "withdrawn")


def _incomplete(errors: Sequence[str]) -> dict[str, Any]:
    cleaned = [error.strip() for error in errors if isinstance(error, str) and error.strip()]
    if not cleaned:
        cleaned = ["评价输入不完整"]
    return {"execution_status": "incomplete", "errors": cleaned}


def _seat_key(finding_id: str) -> tuple[int, str]:
    seat = finding_id.split("/")[1]
    return (_SEAT_INDEX.get(seat, len(EVALUATION_SEATS)), finding_id)


def _prior_finding_list(prior_findings: Any) -> list[Mapping[str, Any]]:
    if prior_findings is None:
        return []
    if not isinstance(prior_findings, (list, tuple)):
        raise EvaluationContractError("prior_findings 必须是列表")
    result: list[Mapping[str, Any]] = []
    for index, item in enumerate(prior_findings):
        if not isinstance(item, Mapping):
            raise EvaluationContractError(f"prior_findings[{index}] 必须是 mapping")
        validate_record("finding", item)
        result.append(item)
    return result


def _prior_open_blocking(
    prior_findings: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    return [
        finding
        for finding in prior_findings
        if finding["severity"] == "blocking" and finding["status"] == "open"
    ]


def _verify_prior_coverage(
    seat: str,
    entries: Sequence[Mapping[str, Any]],
    prior_open: Sequence[Mapping[str, Any]],
    context: str,
) -> None:
    prior_by_id = {finding["id"]: finding for finding in prior_open}
    expected = {fid for fid, finding in prior_by_id.items() if finding["seat"] == seat}
    seen: set[str] = set()
    for entry in entries:
        fid = entry["finding_id"]
        if fid in seen:
            raise EvaluationContractError(f"{context}: prior_finding_reviews 重复复核 {fid}")
        if fid not in prior_by_id:
            raise EvaluationContractError(
                f"{context}: prior_finding_reviews 引用了非 prior open finding：{fid}"
            )
        if prior_by_id[fid]["seat"] != seat:
            raise EvaluationContractError(f"{context}: prior_finding_reviews 不得越席复核 {fid}")
        seen.add(fid)
    missing = sorted(expected - seen)
    if missing:
        raise EvaluationContractError(
            f"{context}: prior_finding_reviews 漏写本席旧阻断复核：{'、'.join(missing)}"
        )


def _validate_review_for_target(
    review: Any,
    *,
    evaluation_id: str,
    cycle_id: str,
    round_no: int,
    target: Mapping[str, Any],
    plan_ref: Mapping[str, Any],
    prior_open: Sequence[Mapping[str, Any]],
    context: str,
    seen_ids: set[str] | None = None,
) -> Mapping[str, Any]:
    if not isinstance(review, Mapping):
        raise EvaluationContractError(f"{context}: 评审必须是 mapping")
    validate_record("review", review)
    seat = review["seat"]
    if review["status"] != "complete":
        raise EvaluationContractError(f"{context}: 评审 status 必须为 complete")
    if review["evaluation_id"] != evaluation_id:
        raise EvaluationContractError(f"{context}: evaluation_id 与输入不一致")
    if review["cycle_id"] != cycle_id:
        raise EvaluationContractError(f"{context}: cycle_id 与输入不一致")
    if review["round_no"] != round_no:
        raise EvaluationContractError(f"{context}: round_no 与输入不一致")
    if review["review_id"] != f"{evaluation_id}/{seat}/R{round_no}":
        raise EvaluationContractError(f"{context}: review_id 与输入不一致")
    if (
        review["target"]["proposal_revision_id"] != target["proposal_revision_id"]
        or review["target"]["content_hash"] != target["content_hash"]
    ):
        raise EvaluationContractError(f"{context}: target 与输入不一致")
    if (
        review["plan_ref"]["plan_id"] != plan_ref["plan_id"]
        or review["plan_ref"]["content_hash"] != plan_ref["content_hash"]
    ):
        raise EvaluationContractError(f"{context}: plan_ref 与输入不一致")
    own_seen: set[str] = set()
    for finding in review["findings"]:
        validate_record("finding", finding)
        fid = finding["id"]
        if finding["seat"] != seat:
            raise EvaluationContractError(f"{context}: finding {fid} 席位与评审不一致")
        if finding["target"]["revision"] != target["proposal_revision_id"]:
            raise EvaluationContractError(
                f"{context}: finding {fid} target.revision 与当前方案修订不一致"
            )
        if finding["status"] != "open":
            raise EvaluationContractError(f"{context}: finding {fid} status 必须为 open")
        if fid in own_seen:
            raise EvaluationContractError(f"{context}: finding id 重复：{fid}")
        if seen_ids is not None and fid in seen_ids:
            raise EvaluationContractError(f"{context}: finding id 与 prior 或其他评审重复：{fid}")
        own_seen.add(fid)
    if seen_ids is not None:
        seen_ids.update(own_seen)
    _verify_prior_coverage(seat, review["prior_finding_reviews"], prior_open, context)
    return review


def _validate_core(data: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    evaluation_id = data.get("evaluation_id")
    if not isinstance(evaluation_id, str) or _EVAL_ID_RE.fullmatch(evaluation_id) is None:
        errors.append("输入缺少合法的 evaluation_id")
    cycle_id = data.get("cycle_id")
    if not isinstance(cycle_id, str) or not cycle_id.strip():
        errors.append("输入缺少合法的 cycle_id")
    round_no = data.get("round_no")
    if isinstance(round_no, bool) or not isinstance(round_no, int) or round_no < 1:
        errors.append("输入缺少合法的 round_no")
    target = data.get("target")
    if not isinstance(target, Mapping):
        errors.append("输入缺少合法的 target")
    else:
        revision = target.get("proposal_revision_id")
        if not isinstance(revision, str) or _PROPOSAL_REV_RE.fullmatch(revision) is None:
            errors.append("输入 target.proposal_revision_id 非法")
        content_hash = target.get("content_hash")
        if not isinstance(content_hash, str) or _HASH_RE.fullmatch(content_hash) is None:
            errors.append("输入 target.content_hash 非法")
    plan_ref = data.get("plan_ref")
    if not isinstance(plan_ref, Mapping):
        errors.append("输入缺少合法的 plan_ref")
    else:
        plan_id = plan_ref.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id.strip():
            errors.append("输入 plan_ref.plan_id 非法")
        plan_hash = plan_ref.get("content_hash")
        if not isinstance(plan_hash, str) or _HASH_RE.fullmatch(plan_hash) is None:
            errors.append("输入 plan_ref.content_hash 非法")
        if "policy_version" in plan_ref and plan_ref.get("policy_version") != POLICY_VERSION:
            errors.append("输入 plan_ref.policy_version 与规则版本不一致")
    budget = data.get("budget")
    if not isinstance(budget, Mapping):
        errors.append("输入缺少合法的 budget")
    else:
        max_revisions = budget.get("max_revisions")
        revisions_used = budget.get("revisions_used")
        if isinstance(max_revisions, bool) or not isinstance(max_revisions, int):
            errors.append("budget.max_revisions 必须是非负整数")
        elif max_revisions < 0:
            errors.append("budget.max_revisions 必须是非负整数")
        if isinstance(revisions_used, bool) or not isinstance(revisions_used, int):
            errors.append("budget.revisions_used 必须是非负整数")
        elif revisions_used < 0:
            errors.append("budget.revisions_used 必须是非负整数")
    if not isinstance(data.get("reviews"), list):
        errors.append("reviews 必须是列表")
    return errors


def decide_round(round_input: Mapping[str, Any]) -> dict[str, Any]:
    """Compute the deterministic Decision for one round (spec-evaluation §5.1–5.4)."""
    if not isinstance(round_input, Mapping):
        return _incomplete(["round_input 必须是 mapping"])
    try:
        data: Any = copy.deepcopy(round_input)
    except Exception:  # pragma: no cover - defensive for non-copyable input
        return _incomplete(["round_input 无法复制"])
    core_errors = _validate_core(data)
    if core_errors:
        return _incomplete(core_errors)

    try:
        prior_list = _prior_finding_list(data.get("prior_findings", []))
    except EvaluationContractError as exc:
        return _incomplete([str(exc)])
    prior_open = _prior_open_blocking(prior_list)
    target_in = {
        "proposal_revision_id": data["target"]["proposal_revision_id"],
        "content_hash": data["target"]["content_hash"],
    }
    plan_ref_in = {
        "plan_id": data["plan_ref"]["plan_id"],
        "content_hash": data["plan_ref"]["content_hash"],
    }

    errors: list[str] = []
    author_response = data.get("author_response")
    if author_response is not None:
        try:
            if not isinstance(author_response, Mapping):
                raise EvaluationContractError("author_response 必须是 mapping")
            validate_record("author_response", author_response)
            if author_response["cycle_id"] != data["cycle_id"]:
                raise EvaluationContractError("author_response 的 cycle_id 与输入不一致")
            if data["round_no"] < 2:
                raise EvaluationContractError("第 1 轮 author_response 必须为 None")
            if author_response["round_no"] != data["round_no"] - 1:
                raise EvaluationContractError("author_response.round_no 必须等于输入 round_no - 1")
            expected_prev_eval = f"eval-{data['round_no'] - 1:04d}"
            if author_response["evaluation_id"] != expected_prev_eval:
                raise EvaluationContractError(
                    f"author_response.evaluation_id 必须为上一轮 {expected_prev_eval}"
                )
        except EvaluationContractError as exc:
            errors.append(str(exc))

    seen_ids = {finding["id"] for finding in prior_list}
    if len(data["reviews"]) != 3:
        errors.append("reviews 必须恰好 3 条")
    seats: list[str] = []
    for index, review in enumerate(data["reviews"]):
        if isinstance(review, Mapping) and isinstance(review.get("seat"), str):
            seats.append(review["seat"])
        try:
            _validate_review_for_target(
                review,
                evaluation_id=data["evaluation_id"],
                cycle_id=data["cycle_id"],
                round_no=data["round_no"],
                target=target_in,
                plan_ref=plan_ref_in,
                prior_open=prior_open,
                context=f"reviews[{index}]",
                seen_ids=seen_ids,
            )
        except EvaluationContractError as exc:
            errors.append(str(exc))
    if len(seats) != 3 or set(seats) != set(EVALUATION_SEATS):
        errors.append("三份评审必须恰好覆盖 requirement/feasibility/delivery 各一席")
    if errors:
        return _incomplete(errors)

    resolution_by_id: dict[str, Mapping[str, Any]] = {}
    for review in data["reviews"]:
        for entry in review["prior_finding_reviews"]:
            resolution_by_id[entry["finding_id"]] = entry

    prior_results: list[dict[str, Any]] = []
    for finding in prior_open:
        entry = resolution_by_id[finding["id"]]
        resolution = entry["resolution"]
        prior_results.append(
            {
                "finding_id": finding["id"],
                "seat": finding["seat"],
                "resolution": resolution,
                "closed": resolution in _CLOSED_RESOLUTIONS,
                "reason": entry["reason"],
            }
        )
    prior_results.sort(key=lambda item: _seat_key(item["finding_id"]))

    new_open: list[Mapping[str, Any]] = []
    advisory_ids: list[str] = []
    for review in data["reviews"]:
        for finding in review["findings"]:
            if finding["severity"] == "advisory":
                advisory_ids.append(finding["id"])
            elif finding["severity"] == "blocking" and finding["status"] == "open":
                new_open.append(finding)
    open_blocking: list[Mapping[str, Any]] = list(new_open)
    for finding in prior_open:
        if resolution_by_id[finding["id"]]["resolution"] == "unresolved":
            open_blocking.append(finding)
    open_ids = sorted((finding["id"] for finding in open_blocking), key=_seat_key)
    advisory_ids.sort(key=_seat_key)
    open_id_set = set(open_ids)
    closed_count = sum(
        1
        for finding in prior_open
        if resolution_by_id[finding["id"]]["resolution"] in _CLOSED_RESOLUTIONS
    )
    max_revisions = data["budget"]["max_revisions"]
    revisions_used = data["budget"]["revisions_used"]

    if any(finding["kind"] == "owner_decision" for finding in open_blocking):
        rule_id, outcome, reason_code = "R2", "needs_human", "HUMAN_OWNER_DECISION"
    elif author_response is not None and any(
        item["action"] in ("disputed", "needs_human") and item["finding_id"] in open_id_set
        for item in author_response["items"]
    ):
        rule_id, outcome, reason_code = "R3", "needs_human", "HUMAN_DISPUTE_UNRESOLVED"
    elif not open_blocking:
        rule_id, outcome, reason_code = "R4", "pass", "PASS_NO_OPEN_BLOCKING"
    elif ((data["round_no"] > 1 and len(prior_open) >= 1) or revisions_used > 0) and (
        closed_count == 0
    ):
        rule_id, outcome, reason_code = "R5", "needs_human", "HUMAN_NO_PROGRESS"
    elif revisions_used >= max_revisions:
        rule_id, outcome, reason_code = "R6", "needs_human", "HUMAN_REVISION_BUDGET_EXHAUSTED"
    else:
        rule_id, outcome, reason_code = "R7", "revise", "REVISE_BLOCKING_FINDINGS"

    evaluation_id = data["evaluation_id"]
    if outcome == "pass":
        next_action: dict[str, Any] = {"type": "accept"}
    elif outcome == "revise":
        next_action = {
            "type": "revise",
            "revision_request_ref": f"evaluations/{evaluation_id}/revision-request.json",
        }
    else:
        next_action = {
            "type": "needs_human",
            "evaluation_report_ref": f"evaluations/{evaluation_id}/evaluation.md",
        }
    decision: dict[str, Any] = {
        "schema_version": SCHEMA_VERSIONS["decision"],
        "decision_id": f"evaldec-{int(evaluation_id.split('-', 1)[1]):04d}",
        "cycle_id": data["cycle_id"],
        "evaluation_id": evaluation_id,
        "round_no": data["round_no"],
        "target": target_in,
        "policy_version": POLICY_VERSION,
        "execution_status": "complete",
        "outcome": outcome,
        "reason_codes": [reason_code],
        "rule_id": rule_id,
        "open_blocking_finding_ids": open_ids,
        "advisory_finding_ids": advisory_ids,
        "prior_finding_results": prior_results,
        "budget": {
            "max_revisions": max_revisions,
            "revisions_used": revisions_used,
            "revisions_remaining": max(0, max_revisions - revisions_used),
        },
        "next_action": next_action,
    }
    try:
        validate_record("decision", decision)
    except EvaluationContractError as exc:
        return _incomplete([f"生成的决定未通过校验：{exc}"])
    return decision


def _finding_sources(reviews: Any, prior_findings: Any) -> dict[str, Mapping[str, Any]]:
    by_id: dict[str, Mapping[str, Any]] = {}
    review_items: Any = reviews.values() if isinstance(reviews, Mapping) else reviews
    if isinstance(review_items, (list, tuple)):
        for review in review_items:
            if not isinstance(review, Mapping):
                continue
            findings = review.get("findings")
            if not isinstance(findings, list):
                continue
            for finding in findings:
                if isinstance(finding, Mapping) and isinstance(finding.get("id"), str):
                    by_id[finding["id"]] = finding
    for finding in _prior_finding_list(prior_findings):
        by_id.setdefault(finding["id"], finding)
    return by_id


def build_revision_request(
    decision: Mapping[str, Any],
    reviews: Any,
    prior_findings: Any = (),
) -> dict[str, Any]:
    """Build a RevisionRequest from a revise Decision (spec-evaluation §5.5)."""
    if not isinstance(decision, Mapping):
        raise EvaluationContractError("decision 必须是 mapping")
    validate_record("decision", decision)
    if decision["outcome"] != "revise":
        raise EvaluationContractError("仅 outcome 为 revise 的决定可生成修改要求")
    by_id = _finding_sources(reviews, prior_findings)
    items: list[dict[str, Any]] = []
    for finding_id in decision["open_blocking_finding_ids"]:
        finding = by_id.get(finding_id)
        if finding is None:
            raise EvaluationContractError(f"找不到未关闭阻断项详情：{finding_id}")
        validate_record("finding", finding)
        if finding["severity"] != "blocking" or finding["status"] != "open":
            raise EvaluationContractError(f"未关闭阻断项 {finding_id} 不是 open blocking finding")
        items.append(
            {
                "finding_id": finding["id"],
                "seat": finding["seat"],
                "severity": "blocking",
                "kind": finding["kind"],
                "summary": finding["claim"],
                "evidence": copy.deepcopy(finding["evidence"]),
                "target": copy.deepcopy(dict(finding["target"])),
                "required_change": finding["required_change"],
                "resolved_when": _RESOLVED_WHEN,
                "blocking": True,
            }
        )
    evaluation_id = decision["evaluation_id"]
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSIONS["revision_request"],
        "request_id": "revreq-" + str(evaluation_id).split("-", 1)[1],
        "evaluation_id": evaluation_id,
        "cycle_id": decision["cycle_id"],
        "round_no": decision["round_no"],
        "target": copy.deepcopy(dict(decision["target"])),
        "budget": copy.deepcopy(dict(decision["budget"])),
        "items": items,
    }
    validate_record("revision_request", record)
    return record


def validate_review_against_request(
    review: Any,
    request: Mapping[str, Any],
    prior_findings: Any = (),
) -> None:
    """Validate one seat review against the round request (spec-evaluation §5.6)."""
    if not isinstance(request, Mapping):
        raise EvaluationContractError("request 必须是 mapping")
    validate_record("evaluation_request", request)
    if prior_findings is None:
        prior_source: Any = []
    elif isinstance(prior_findings, (list, tuple)):
        prior_source = (
            prior_findings if prior_findings else request.get("prior_blocking_findings", [])
        )
    else:
        raise EvaluationContractError("prior_findings 必须是列表")
    prior_list = _prior_finding_list(prior_source)
    prior_open = _prior_open_blocking(prior_list)
    proposal = request["proposal"]
    request_plan_ref = request["plan_ref"]
    target = {
        "proposal_revision_id": proposal["revision_id"],
        "content_hash": proposal["content_hash"],
    }
    plan_ref = {
        "plan_id": request_plan_ref["plan_id"],
        "content_hash": request_plan_ref["content_hash"],
    }
    _validate_review_for_target(
        review,
        evaluation_id=request["evaluation_id"],
        cycle_id=request["cycle_id"],
        round_no=request["round_no"],
        target=target,
        plan_ref=plan_ref,
        prior_open=prior_open,
        context="review",
    )
    return None
