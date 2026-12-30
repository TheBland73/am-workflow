"""Deterministic evaluation report renderer (spec-evaluation §3.5, §8.1–8.4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NoReturn

from .models import (
    EVALUATION_SEATS,
    POLICY_VERSION,
    REPORT_TEMPLATE_VERSION,
    SEAT_LABELS,
    EvaluationContractError,
    canonical_hash,
    content_hash,
    validate_record,
    version_of,
)
from .rules import build_revision_request


class EvaluationReportError(EvaluationContractError):
    """Raised when a report cannot be rendered; catchable as ValueError."""


OUTCOMES = {"pass": "通过", "revise": "退回修改", "needs_human": "等待人工决定"}
STATUSES = {"open": "待处理", "resolved": "已解决", "withdrawn": "撤回", "waived": "已豁免"}
RESOLUTIONS = {
    "resolved": "已解决",
    "unresolved": "仍未解决",
    "withdrawn": "撤回",
    "waived": "已豁免",
}
SEVERITIES = {"blocking": "必须修改", "advisory": "建议"}
KINDS = {"fixable": "fixable（可修改）", "owner_decision": "owner_decision（需人工取舍）"}
REASONS = {
    "PASS_NO_OPEN_BLOCKING": "三份评审有效，且没有未解决的必须修改项。",
    "REVISE_BLOCKING_FINDINGS": "存在可由作者修改的必须修改项，且自动修改预算尚未耗尽。",
    "HUMAN_OWNER_DECISION": "存在需要目标所有人作出取舍的必须修改项。",
    "HUMAN_DISPUTE_UNRESOLVED": "作者对必须修改项提出异议，原评审仍维持未解决。",
    "HUMAN_NO_PROGRESS": "返工后没有关闭任何上一轮遗留的必须修改项，判定为无进展。",
    "HUMAN_REVISION_BUDGET_EXHAUSTED": "自动修改预算已耗尽，但仍存在必须修改项。",
}
RULES = {
    "R4": "不存在未解决的阻断项，自动通过",
    "R7": "仍存在可修改的阻断项且预算未耗尽，退回修改",
    "R2": "存在需要人工取舍的 owner_decision 阻断项",
    "R3": "作者对阻断项提出异议且原评审仍未解决",
    "R5": "返工后未关闭任何旧阻断项，无进展提前交人",
    "R6": "自动修改预算耗尽仍残留阻断项",
}
NEXT_STEPS = {
    "pass": "建立接受记录，允许当前方案版本进入需求规格。",
    "revise": "按修改要求出新方案版本，并进入下一轮评价。",
    "needs_human": "等待人工决定：由负责人选择接受风险、要求再修改或终止。",
}
H31 = ("问题编号", "提出席位", "问题", "依据", "要求怎样修改", "当前状态")
H32 = ("问题编号", "提出席位", "问题", "依据", "建议怎样考虑", "当前状态")


def _fail(message: str) -> NoReturn:
    raise EvaluationReportError(message)


def _validate(kind: str, record: Any) -> None:
    try:
        validate_record(kind, record)
    except EvaluationContractError as exc:
        _fail(f"评价报告生成失败：{kind} 记录缺失、类型/格式非法或版本/哈希不一致（{exc}）")


def _check_eq(actual: Any, expected: Any, what: str) -> None:
    if actual != expected:
        _fail(f"{what} 不一致：期望 {expected!r}，实际 {actual!r}")


def _seq(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        _fail(f"{label} 必须是记录序列（list/tuple），类型非法")
    try:
        return list(value)
    except TypeError:
        _fail(f"{label} 必须是记录序列（list/tuple），类型非法")


def _meta(record: Any) -> str:
    return f"{canonical_hash(record)}（version {version_of(record)}）"


def _review_meta(review: Mapping[str, Any]) -> str:
    return f"{review['review_id']}（评审哈希 {canonical_hash(review)}）"


def _evidence_text(evidence: list[Mapping[str, Any]]) -> str:
    return "；".join(f"[{e['source']}] {e['ref']}：「{e['quote']}」" for e in evidence)


def _finding(findings: Mapping[str, Mapping[str, Any]], fid: str, ctx: str) -> Mapping[str, Any]:
    finding = findings.get(fid)
    if finding is None:
        _fail(f"{ctx} 引用了缺失的 finding：{fid}（缺少对应评审或旧问题记录）")
    return finding


def _s3_block(heading, headers, ids, findings):
    if not ids:
        return [heading, "", "无。", ""]
    lines = [
        heading,
        "",
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for fid in ids:
        f = _finding(findings, fid, "decision")
        lines.append(
            f"| {fid} | {SEAT_LABELS[f['seat']]} | {f['claim']} | "
            f"{_evidence_text(f['evidence'])} | {f['required_change']} | {STATUSES[f['status']]} |"
        )
    return lines + [""]


def _normalize_reviews(reviews: Any) -> dict[str, Mapping[str, Any]]:
    by_seat: dict[str, Mapping[str, Any]] = {}
    if isinstance(reviews, Mapping):
        keys, expected = set(reviews.keys()), set(EVALUATION_SEATS)
        if keys != expected:
            missing = sorted(expected - keys)
            extra = sorted(str(key) for key in keys - expected)
            _fail(
                "reviews mapping 映射必须恰好包含 3 个固定席位 requirement/feasibility/delivery"
                f"（缺少：{missing}；多出未知 key：{extra}）"
            )
        for seat in EVALUATION_SEATS:
            review = reviews[seat]
            if not isinstance(review, Mapping) or review.get("seat") != seat:
                _fail("reviews mapping 映射席位 key 或评审 seat/类型不一致")
            by_seat[seat] = review
        return by_seat
    if not isinstance(reviews, list) or len(reviews) != 3:
        _fail("reviews 必须是长度为 3 的 list 评审列表或 seat→review mapping 映射对象（类型非法）")
    for index, item in enumerate(reviews):
        if not isinstance(item, Mapping):
            _fail(f"reviews[{index}] 必须是 mapping 映射对象（评审类型非法）")
        seat_name = item.get("seat")
        if not isinstance(seat_name, str) or seat_name not in EVALUATION_SEATS:
            _fail(f"reviews[{index}] 评审 seat 缺失或非法（类型/枚举不一致）：{seat_name!r}")
        if seat_name in by_seat:
            _fail(f"reviews 评审席位重复：seat {seat_name!r} 出现多次，必须恰好覆盖 3 个固定席位")
        by_seat[seat_name] = item
    if set(by_seat) != set(EVALUATION_SEATS):
        _fail("reviews 评审必须恰好覆盖 3 个固定席位 requirement/feasibility/delivery")
    return by_seat


def _check_request(req: Mapping[str, Any]) -> None:
    plan, pref, prop = req["plan"], req["plan_ref"], req["proposal"]
    goal, gref = req["goal_snapshot"], req["goal_ref"]
    if (
        req["template_version"] != REPORT_TEMPLATE_VERSION
        or plan["template_version"] != req["template_version"]
    ):
        _fail("request/plan template_version 模板版本与冻结版本不一致")
    if (
        gref["goal_id"] != goal["goal_id"]
        or gref["version"] != version_of(goal)
        or gref["content_hash"] != canonical_hash(goal)
        or pref["plan_id"] != plan["plan_id"]
        or pref["content_hash"] != canonical_hash(plan)
        or prop["content_hash"] != content_hash(prop["full_text"])
    ):
        _fail("goal_ref/plan_ref/proposal 哈希或版本与冻结内容不一致")


def _check_review(review: Mapping[str, Any], seat: str, req: Mapping[str, Any]) -> None:
    if review["seat"] != seat or review["status"] != "complete":
        _fail(f"review 评审 {seat} 的 seat/status 与请求不一致")
    eid, rno = req["evaluation_id"], req["round_no"]
    _check_eq(review["evaluation_id"], eid, f"review 评审 {seat} 的 evaluation_id 与请求")
    _check_eq(review["cycle_id"], req["cycle_id"], f"review 评审 {seat} 的 cycle_id 与请求周期")
    _check_eq(review["round_no"], rno, f"review 评审 {seat} 的 round_no 与请求轮次")
    _check_eq(
        review["review_id"], f"{eid}/{seat}/R{rno}", f"review 评审 {seat} 的 review_id 与请求"
    )
    p, rp, rpref = req["proposal"], review["plan_ref"], req["plan_ref"]
    t = review["target"]
    if (t["proposal_revision_id"], t["content_hash"]) != (p["revision_id"], p["content_hash"]):
        _fail(f"review 评审 {seat} 的 target 目标 revision/hash 与请求 proposal 不一致")
    if (rp["plan_id"], rp["content_hash"]) != (rpref["plan_id"], rpref["content_hash"]):
        _fail(f"review 评审 {seat} 的 plan_ref plan 计划 plan_id/hash 与请求不一致")


def _check_decision(dec: Mapping[str, Any], req: Mapping[str, Any]) -> None:
    eid = req["evaluation_id"]
    _check_eq(dec["evaluation_id"], eid, "decision 决定 evaluation_id 与请求")
    _check_eq(dec["cycle_id"], req["cycle_id"], "decision 决定 cycle_id 与请求周期")
    _check_eq(dec["round_no"], req["round_no"], "decision 决定 round_no 与请求轮次")
    p, t = req["proposal"], dec["target"]
    if (t["proposal_revision_id"], t["content_hash"]) != (p["revision_id"], p["content_hash"]):
        _fail("decision 决定 target 目标 revision/hash 与请求 proposal 不一致")
    expected = f"evaldec-{int(str(eid).split('-', 1)[1]):04d}"
    _check_eq(dec["decision_id"], expected, "decision 决定 decision_id 派生与 evaluation_id")
    _check_eq(
        dec["policy_version"], req["policy_version"], "decision 决定 policy_version 与请求规则"
    )


def _render(request, reviews, decision, tech_failures, human_decisions, budget_adjustments) -> str:
    if not isinstance(request, Mapping):
        _fail("request 请求 必须是 mapping 映射对象（类型非法）")
    if not isinstance(decision, Mapping):
        _fail("decision 决定 必须是 mapping 映射对象（类型非法）")
    req, dec = request, decision
    _validate("evaluation_request", req)
    _check_request(req)
    reviews_by_seat = _normalize_reviews(reviews)
    for seat in EVALUATION_SEATS:
        _validate("review", reviews_by_seat[seat])
        _check_review(reviews_by_seat[seat], seat, req)
    _validate("decision", dec)
    _check_decision(dec, req)
    human_list: list[Mapping[str, Any]] = []
    for index, record in enumerate(_seq(human_decisions, "human_decisions")):
        if not isinstance(record, Mapping):
            _fail(f"human_decisions[{index}] 必须是 mapping 映射对象")
        try:
            validate_record("human_decision", record)
        except EvaluationContractError as exc:
            _fail(f"human_decisions[{index}] 记录缺失、类型/格式非法或版本不一致（{exc}）")
        human_list.append(record)
    adjustments: list[Mapping[str, Any]] = []
    for index, item in enumerate(_seq(budget_adjustments, "budget_adjustments")):
        if not isinstance(item, Mapping):
            _fail(f"budget_adjustments[{index}] 必须是 mapping 映射对象")
        hid, extra = item.get("human_decision_id"), item.get("extra_revisions")
        if not isinstance(hid, str) or not hid.strip():
            _fail(f"budget_adjustments[{index}].human_decision_id 缺失或不合法")
        if isinstance(extra, bool) or not isinstance(extra, int):
            _fail(f"budget_adjustments[{index}].extra_revisions 必须是整数")
        adjustments.append(item)
    tech_refs = [str(item) for item in _seq(tech_failures, "tech_failures")]
    reviews_list = [reviews_by_seat[seat] for seat in EVALUATION_SEATS]
    sorted_by_seat = {
        seat: sorted(reviews_by_seat[seat]["findings"], key=lambda f: f["id"])
        for seat in EVALUATION_SEATS
    }
    findings: dict[str, Mapping[str, Any]] = {}
    for finding in req["prior_blocking_findings"]:
        findings[finding["id"]] = finding
    for seat in EVALUATION_SEATS:
        for finding in sorted_by_seat[seat]:
            findings[finding["id"]] = finding

    proposal, plan, goal_ref = req["proposal"], req["plan"], req["goal_ref"]
    outcome, reason_code = dec["outcome"], dec["reason_codes"][0]
    lines: list[str] = [
        f"report_type: evaluation\nreport_version: {REPORT_TEMPLATE_VERSION}\n"
        f"evaluation_id: {req['evaluation_id']}\n\n# 多智能体评价报告\n\n"
        "## 1. 本轮评价是什么\n\n| 项目 | 内容 |\n|---|---|\n"
        f"| 运行编号 | {req['run_id']} |\n| 评价编号 | {req['evaluation_id']} |\n"
        f"| 评价周期 | {req['cycle_id']} |\n"
        f"| 轮次 | {req['round_no']}；周期开始前已用修改次数 {req['revisions_used']} |\n"
        f"| 方案名称与修订 | {proposal['proposal_id']} r{proposal['revision_no']} |\n"
        f"| 方案内容哈希 | {proposal['content_hash']} |\n"
        f"| 目标快照版本 | version {goal_ref['version']}；哈希 {goal_ref['content_hash']} |\n"
        f"| 评价计划与规则版本 | 计划 {plan['plan_id']}；规则 {plan['policy_version']}；"
        f"检查表 {plan['checklist_version']}；计划哈希 {req['plan_ref']['content_hash']} |\n"
        f"| 需求与范围评审 | {_review_meta(reviews_by_seat['requirement'])} |\n"
        f"| 技术可行性与风险评审 | {_review_meta(reviews_by_seat['feasibility'])} |\n"
        f"| 交付与验证评审 | {_review_meta(reviews_by_seat['delivery'])} |\n"
        f"| 本报告模板版本 | {req['template_version']} |\n\n"
        "## 2. 自动结论与下一步\n\n| 项目 | 内容 |\n|---|---|\n"
        f"| 自动结论 | {OUTCOMES[outcome]} |\n| 触发原因 | {reason_code}：{REASONS[reason_code]} |\n"
        f"| 下一步 | {NEXT_STEPS[outcome]} |\n| 决定编号 | {dec['decision_id']} |\n\n"
        "## 3. 需要处理的问题\n",
    ]
    open_ids, advisory_ids = dec["open_blocking_finding_ids"], dec["advisory_finding_ids"]
    lines += _s3_block("### 3.1 尚未解决的必须修改项", H31, open_ids, findings)
    lines += _s3_block("### 3.2 建议项", H32, advisory_ids, findings)
    lines += ["建议不进入自动通过或退回的计算，也不作为阻断项。\n\n## 4. 待人工决定\n"]
    if outcome != "needs_human":
        lines += ["\n无。\n"]
    else:
        open_findings = [_finding(findings, fid, "待人工决定") for fid in open_ids]
        claims = "；".join(f"{f['id']}（{f['claim']}）" for f in open_findings)
        conditions = (
            "；".join(f"{f['id']}：{f['required_change']}" for f in open_findings) or "无。"
        )
        question = f"请就以下仍开放的必须修改项作出决定：{claims}。"
        if not claims:
            question = "请决定当前方案是否进入后续阶段。"
        lines += [
            f"\n1. **要决定什么。** {question}\n"
            f"2. **为什么需要人决定。** {reason_code}（{REASONS[reason_code]}）；触发规则 {dec['rule_id']}：{RULES[dec['rule_id']]}。\n"
            "3. **可选处理。** 接受当前方案（记录豁免项、接受的风险与下游条件）；要求再修改一次（消耗一次修改预算并重新评价）；终止当前方案（停止下游派发并保留全部历史）。\n"
            f"4. **自动评价已经确定的结论。** 自动结论为“等待人工决定”，规则原因 {reason_code}；仍开放的必须修改项 {'、'.join(f['id'] for f in open_findings)} 继续记录在案，不因人工选择而改写。\n"
            f"5. **如果接受风险，要留下什么条件。** {conditions}\n\n"
        ]

    lines += ["## 5. 各评审席位的意见\n"]
    for seat_index, seat in enumerate(EVALUATION_SEATS, 1):
        lines += [f"\n### 5.{seat_index} {SEAT_LABELS[seat]}\n"]
        seat_findings = sorted_by_seat[seat]
        if not seat_findings:
            lines += ["\n无。\n"]
        for f in seat_findings:
            t = f["target"]
            q = f"；原句：{t['quote']}" if t["quote"] else ""
            loc = f"{t['revision']}；{t['anchor']}{q}"
            lines.append(
                f"\n#### {f['id']}\n\n- 类型：{SEVERITIES[f['severity']]}\n"
                f"- 问题种类：{KINDS[f['kind']]}\n- 方案位置：{loc}\n"
                f"- 观察与问题：{f['claim']}\n- 依据：{_evidence_text(f['evidence'])}\n"
                f"- 为什么是问题：{f['rationale']}\n"
                f"- 缺少的材料：{f['missing_material'] or '无。'}\n"
                f"- 要求怎样修改：{f['required_change']}\n"
                f"- 对应目标或规则：{f['affected_goal_or_rule']}\n"
                f"- 当前状态：{STATUSES[f['status']]}\n- 关联的旧问题：无。\n"
            )

    lines += ["\n## 6. 与上一轮相比\n\n### 6.1 旧问题复核\n"]
    entries = []
    for seat in EVALUATION_SEATS:
        prior = reviews_by_seat[seat]["prior_finding_reviews"]
        entries += [(seat, e) for e in sorted(prior, key=lambda x: x["finding_id"])]
    if req["round_no"] == 1 and not entries:
        lines += ["\n首次评价，无旧问题。\n"]
    elif entries:
        lines += [
            "\n| 旧问题编号 | 本轮复核结果 | 是否关闭 | 原评审席位的说明 |\n|---|---|---|---|\n"
        ]
        for _seat, e in entries:
            closed = "是" if e["resolution"] in ("resolved", "withdrawn") else "否"
            lines.append(
                f"| {e['finding_id']} | {RESOLUTIONS[e['resolution']]} | {closed} | "
                f"{e['reason']}；{_evidence_text(e['evidence'])} |\n"
            )
    else:
        lines += ["\n无。\n"]
    new_ids = [f["id"] for seat in EVALUATION_SEATS for f in sorted_by_seat[seat]]
    lines += ["\n### 6.2 本轮新发现的问题\n"]
    lines += ["\n" + "\n".join(f"- {fid}" for fid in new_ids) + "\n" if new_ids else "\n无。\n"]
    lines += ["\n### 6.3 作者异议与评审回应\n"]
    author_response = req["author_response"]
    author_items = author_response["items"] if isinstance(author_response, Mapping) else []
    disputed = [item for item in author_items if item["action"] in ("disputed", "needs_human")]
    if disputed:
        by_id = {e["finding_id"]: e for _seat, e in entries}
        for item in disputed:
            fid, reply = item["finding_id"], by_id.get(item["finding_id"])
            if reply is None:
                _fail(f"作者异议 {fid} 缺少对应原评审回应（prior_finding_reviews 缺失）")
            author_ev = _evidence_text(item["evidence"]) if item["evidence"] else "无。"
            lines.append(
                f"\n- 问题 {fid}\n  - 作者主张（{item['action']}）：{item['statement']}\n"
                f"  - 作者依据：{author_ev}\n"
                f"  - 原评审回应（{RESOLUTIONS[reply['resolution']]}）：{reply['reason']}\n"
                f"  - 原评审依据：{_evidence_text(reply['evidence'])}\n"
            )
    else:
        lines += ["\n无。\n"]
    budget = dec["budget"]
    seen_ids: set[str] = set()
    parts: list[str] = []
    for r in human_list + adjustments:
        hid = r["human_decision_id"]
        if hid not in seen_ids:
            seen_ids.add(hid)
            parts.append(f"{hid}（追加 {r['extra_revisions']} 次）")
    lines += [
        "\n### 6.4 修改次数\n\n"
        f"- 周期内已进行的方案修改：{budget['revisions_used']}\n- 默认上限：{budget['max_revisions']}\n"
        f"- 剩余：{budget['revisions_remaining']}\n"
        f"- 人工追加或调整：{'；'.join(parts) if parts else '无。'}\n"
    ]

    review_inputs = "、".join(_review_meta(review) for review in reviews_list)
    gaps = []
    for fid in open_ids:
        f = _finding(findings, fid, "证据不足")
        if (
            f["category"].startswith("missing_")
            or f["missing_material"]
            or any(ev["source"] == "missing" for ev in f["evidence"])
        ):
            gaps.append(f"{fid}：{f['missing_material'] or f['claim']}")
    author_ids = {it["finding_id"] for it in author_items}
    unanswered = [
        f"{f['id']}：作者未回应"
        for f in req["prior_blocking_findings"]
        if f["id"] in open_ids and f["id"] not in author_ids
    ]
    tech_value = "技术失败记录：" + "；".join(tech_refs) if tech_refs else "无。"
    lines += [
        "\n## 7. 决定依据与待补事项\n\n"
        f"- 规则用到的输入：三份评审：{review_inputs}；自动决定：{dec['decision_id']}"
        f"（{canonical_hash(dec)}）\n"
        f"- 规则程序版本：{POLICY_VERSION}（检查表 {req['checklist_version']}）\n"
        f"- 触发结论的规则：{dec['rule_id']}（{RULES[dec['rule_id']]}）\n"
        f"- 技术失败：{tech_value}\n"
        f"- 证据不足：{'；'.join(gaps) if gaps else '无。'}\n"
        f"- 作者未回应或材料未到：{'；'.join(unanswered) if unanswered else '无。'}\n"
    ]

    eid = req["evaluation_id"]
    if outcome == "revise":
        revision_path = str(dec["next_action"]["revision_request_ref"])
        try:
            revreq = build_revision_request(
                dec, reviews_list, prior_findings=req.get("prior_blocking_findings", []) or []
            )
        except EvaluationContractError as exc:
            _fail(f"修改要求 revision-request 无法按决定生成（记录缺失或引用不一致）：{exc}")
        revision_meta = _meta(revreq)
    else:
        revision_path = revision_meta = "不适用"
    author_record = req.get("author_response")
    if isinstance(author_record, Mapping):
        author_path = str(
            req.get("author_response_ref")
            or f"evaluations/{author_record['evaluation_id']}/author-response.json"
        )
        author_meta = _meta(author_record)
    else:
        author_path = author_meta = "不适用"
    if human_list:
        human_path = "；".join(
            f"evaluations/{r['evaluation_id']}/human-decisions/{r['human_decision_id']}.json"
            for r in human_list
        )
        human_meta = "；".join(_meta(r) for r in human_list)
    else:
        human_path = human_meta = "无。"
    calls_path = "调用记录：" + "；".join(tech_refs) if tech_refs else "无。"
    calls_meta = "不适用" if tech_refs else "无。"
    lines.append(
        "\n## 8. 去哪里核对原件\n\n| 原件 | 位置或记录编号 | 版本或哈希 |\n|---|---|---|\n"
        f"| 本轮请求 | evaluations/{eid}/request.json | {_meta(req)} |\n"
        f"| 需求与范围评审 | evaluations/{eid}/reviews/requirement.json | {_meta(reviews_by_seat['requirement'])} |\n"
        f"| 技术可行性与风险评审 | evaluations/{eid}/reviews/feasibility.json | {_meta(reviews_by_seat['feasibility'])} |\n"
        f"| 交付与验证评审 | evaluations/{eid}/reviews/delivery.json | {_meta(reviews_by_seat['delivery'])} |\n"
        f"| 自动决定 | evaluations/{eid}/decision.json | {_meta(dec)} |\n"
        f"| 修改要求 | {revision_path} | {revision_meta} |\n"
        f"| 作者回应 | {author_path} | {author_meta} |\n"
        f"| 人工决定 | {human_path} | {human_meta} |\n"
        f"| 相关调用记录 | {calls_path} | {calls_meta} |"
    )
    return "\n".join(lines) + "\n"


def render_evaluation_report(
    request: Any,
    reviews: Any,
    decision: Any,
    *,
    tech_failures: Any = (),
    human_decisions: Any = (),
    budget_adjustments: Any = (),
) -> str:
    """Render one deterministic evaluation report (spec-evaluation §8.4, E19/E20)."""
    try:
        return _render(
            request, reviews, decision, tech_failures, human_decisions, budget_adjustments
        )
    except EvaluationReportError:
        raise
    except EvaluationContractError as exc:
        raise EvaluationReportError(
            f"评价报告生成失败：记录缺失、类型/格式非法或版本/哈希不一致（{exc}）"
        ) from exc
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        raise EvaluationReportError(
            f"评价报告生成失败：输入记录缺失、类型/格式非法或引用不一致（{exc}）"
        ) from exc
