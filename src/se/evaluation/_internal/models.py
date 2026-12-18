"""Evaluation domain constants, hashing and record validation (spec-evaluation §3.2, §4)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, NoReturn

EVALUATION_SEATS = ("requirement", "feasibility", "delivery")
SEAT_LABELS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
POLICY_VERSION = "se-evaluation-policy-v1"
CHECKLIST_VERSION = "se-evaluation-checks-v1"
REPORT_TEMPLATE_VERSION = "se.evaluation.report.v1"
MAX_REVISIONS = 2
_SCHEMA_TEXT = """
goal_snapshot=goal.v1 proposal_revision=proposal_revision.v1 evaluation_plan=plan.v1
evaluation_request=request.v1 input_snapshot=input_snapshot.v1 review=review.v1
decision=decision.v1 revision_request=revision_request.v1
author_response=author_response.v1 human_decision=human_decision.v1
acceptance_record=acceptance_record.v1
"""
SCHEMA_VERSIONS = {
    name: f"se.evaluation.{suffix}"
    for name, suffix in (item.split("=") for item in _SCHEMA_TEXT.split())
}
HUMAN_DECISION_TYPES = ("accept", "request_revision", "terminate", "retry_evaluation")
_RULES = {
    "R4": ("pass", "PASS_NO_OPEN_BLOCKING"),
    "R7": ("revise", "REVISE_BLOCKING_FINDINGS"),
    "R2": ("needs_human", "HUMAN_OWNER_DECISION"),
    "R3": ("needs_human", "HUMAN_DISPUTE_UNRESOLVED"),
    "R5": ("needs_human", "HUMAN_NO_PROGRESS"),
    "R6": ("needs_human", "HUMAN_REVISION_BUDGET_EXHAUSTED"),
}
REASON_CODES = tuple(reason for _, reason in _RULES.values())
_NEXT_ACTION = {"pass": "accept", "revise": "revise", "needs_human": "needs_human"}
_PATTERN_TEXT = r"""
hash=sha256:[0-9a-f]{64} version=[0-9a-f]{8} eval_id=eval-\d{4} hd_id=hd-\d{4}
evaldec_id=evaldec-\d{4} acceptance_id=acceptance-\d{4} proposal_id=proposal-\d{4}
proposal_rev_id=proposal-\d{4}-r[1-9]\d* category=[a-z][a-z0-9_]*
finding_id=eval-\d{4}/(?:requirement|feasibility|delivery)/F\d{2,}
request_ref=evaluations/eval-\d{4}/request\.json
revision_request_ref=evaluations/eval-\d{4}/revision-request\.json
author_response_ref=evaluations/eval-\d{4}/author-response\.json
"""
_PATTERNS = dict(item.split("=", 1) for item in _PATTERN_TEXT.split())
_SHAPE_TEXT = """
SCOPE in:[text] out:[text];; CLAR question:text decision:text source:text;;
OPEN_Q question:text positions:text default_choice:text recheck_trigger:text rechecker:text;;
EVID source:?proposal|goal|plan|discussion|missing ref:text quote:text;;
EVIDK source:?proposal|goal|plan|discussion ref:text quote:text;;
TARGET artifact:=proposal revision:proposal_rev_id anchor:text quote:str;;
BOUND proposal_revision_id:proposal_rev_id content_hash:hash;;
GOAL_REF goal_id:text version:version content_hash:hash path:=targets/goal.json;;
PLAN_REF_REVIEW plan_id:=evalplan-0001 content_hash:hash;;
PLAN_REF_REQ plan_id:=evalplan-0001 policy_version:=se-evaluation-policy-v1 content_hash:hash;;
BUDGET max_revisions:int0 revisions_used:int0 revisions_remaining:int0;;
FINDING_BASE id:finding_id seat:?requirement|feasibility|delivery severity:?blocking|advisory kind:?fixable|owner_decision category:category target:@TARGET claim:text evidence:[@EVID;1] rationale:text missing_material:str required_change:text affected_goal_or_rule:text status:?open|resolved|withdrawn|waived;;
PRIOR_REVIEW finding_id:finding_id resolution:?resolved|unresolved|withdrawn reason:text evidence:[@EVIDK;1];;
AUTHOR_ITEM finding_id:finding_id action:?fixed|disputed|needs_human statement:text evidence:[@EVIDK] -change_location:str;;
WAIVER finding_id:finding_id reason:text accepted_risk:text conditions:[text];;
ACC_WAIVER finding_id:finding_id seat:?requirement|feasibility|delivery claim:text risk:text reason:text conditions:[text];;
ACC_ADVISORY finding_id:finding_id seat:?requirement|feasibility|delivery claim:text required_change:text;;
REQUEST_PROPOSAL proposal_id:proposal_id revision_id:text revision_no:int1 path:text content_hash:hash full_text:str;;
REVISION_ITEM finding_id:finding_id seat:?requirement|feasibility|delivery severity:=blocking kind:?fixable|owner_decision summary:text evidence:[@EVID;1] target:@TARGET required_change:text resolved_when:text blocking:true;;
PRIOR_RESULT finding_id:finding_id seat:?requirement|feasibility|delivery resolution:?resolved|unresolved|withdrawn closed:bool reason:text;;
GOAL schema_version:=se.evaluation.goal.v1 goal_id:text idea:text confirmed_goals:^G:1 scope:@SCOPE constraints:^CON decision_criteria:^DC:1 acceptance_expectations:^AE clarifications:[@CLAR] open_questions:[@OPEN_Q];;
PROPOSAL_REV schema_version:=se.evaluation.proposal_revision.v1 proposal_id:proposal_id revision_id:text revision_no:int1 path:text content_hash:hash parent_revision_id:~text;;
PLAN schema_version:=se.evaluation.plan.v1 plan_id:=evalplan-0001 policy_version:=se-evaluation-policy-v1 checklist_version:=se-evaluation-checks-v1 template_version:=se.evaluation.report.v1 max_revisions:int0 seats:!requirement|feasibility|delivery severity_levels:!blocking|advisory finding_kinds:!fixable|owner_decision finding_statuses:!open|resolved|withdrawn|waived seat_checks:@SEAT_CHECKS;;
REVIEW schema_version:=se.evaluation.review.v1 review_id:text evaluation_id:eval_id cycle_id:text round_no:int1 seat:?requirement|feasibility|delivery target:@BOUND plan_ref:@PLAN_REF_REVIEW status:=complete findings:[@FINDING] prior_finding_reviews:[@PRIOR_REVIEW] notes:[str];;
AUTHOR_BASE schema_version:=se.evaluation.author_response.v1 evaluation_id:eval_id cycle_id:text round_no:int1 proposal_revision_id:proposal_rev_id human_decision_id:~hd_id items:[@AUTHOR_ITEM;1];;
HUMAN schema_version:=se.evaluation.human_decision.v1 human_decision_id:hd_id evaluation_id:eval_id cycle_id:text round_no:int1 proposal_revision_id:proposal_rev_id proposal_hash:hash decision:?accept|request_revision|terminate|retry_evaluation reason:text required_changes:[text] extra_revisions:extra waivers:[@WAIVER] conditions:[text] automation_decision_id:~evaldec_id command_file:text created_at:iso;;
ACCEPTANCE schema_version:=se.evaluation.acceptance_record.v1 acceptance_id:acceptance_id cycle_id:text evaluation_id:eval_id decision_id:evaldec_id human_decision_id:~hd_id acceptance_kind:?auto|human|human_waiver proposal_revision_id:proposal_rev_id proposal_hash:hash proposal_path:text goal_ref:@GOAL_REF waived_blocking_findings:[@ACC_WAIVER] conditions:[text] advisory_findings:[@ACC_ADVISORY] accepted_at:iso;;
REQUEST schema_version:=se.evaluation.request.v1 run_id:text evaluation_id:eval_id cycle_id:text round_no:int1 revisions_used:int0 template_version:=se.evaluation.report.v1 policy_version:=se-evaluation-policy-v1 checklist_version:=se-evaluation-checks-v1 goal_ref:@GOAL_REF goal_snapshot:@GOAL plan_ref:@PLAN_REF_REQ plan:@PLAN proposal:@REQUEST_PROPOSAL seats:!requirement|feasibility|delivery prior_blocking_findings:[@FINDING] author_response:~@AUTHOR discussion_open_questions:[@OPEN_Q] revision_request_ref:~revision_request_ref author_response_ref:~author_response_ref;;
INPUT schema_version:=se.evaluation.input_snapshot.v1 run_id:text evaluation_id:eval_id cycle_id:text round_no:int1 request_ref:request_ref request_hash:hash goal_hash:hash plan_hash:hash proposal_revision_id:proposal_rev_id proposal_hash:hash prior_findings_hash:hash author_response_hash:~hash input_hash:hash;;
DECISION schema_version:=se.evaluation.decision.v1 decision_id:text cycle_id:text evaluation_id:eval_id round_no:int1 target:@BOUND policy_version:=se-evaluation-policy-v1 execution_status:=complete outcome:?pass|revise|needs_human reason_codes:[?PASS_NO_OPEN_BLOCKING|REVISE_BLOCKING_FINDINGS|HUMAN_OWNER_DECISION|HUMAN_DISPUTE_UNRESOLVED|HUMAN_NO_PROGRESS|HUMAN_REVISION_BUDGET_EXHAUSTED;1] rule_id:?R2|R3|R4|R5|R6|R7 open_blocking_finding_ids:[finding_id] advisory_finding_ids:[finding_id] prior_finding_results:[@PRIOR_RESULT] budget:@BUDGET next_action:mapping;;
REVISION_REQUEST schema_version:=se.evaluation.revision_request.v1 request_id:text evaluation_id:eval_id cycle_id:text round_no:int1 target:@BOUND budget:@BUDGET items:[@REVISION_ITEM;1];;
"""
_SHAPES: dict[str, str] = {}
for _chunk in _SHAPE_TEXT.split(";;"):
    _chunk = " ".join(_chunk.split())
    if _chunk:
        _shape_key, _, _rest = _chunk.partition(" ")
        _SHAPES[_shape_key] = _rest


class EvaluationContractError(ValueError):
    """Raised when an evaluation record violates spec-evaluation."""


class ImmutabilityError(EvaluationContractError):
    """Raised when an attempt is made to overwrite a frozen record."""


def content_hash(text: str) -> str:
    """Hash normalized text (CRLF/CR -> LF, UTF-8) as sha256:<64hex>."""
    if not isinstance(text, str):
        raise EvaluationContractError("content_hash 需要字符串输入")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def canonical_hash(value: Any) -> str:
    """Hash canonical compact JSON (sorted keys, UTF-8) as sha256:<64hex>."""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def version_of(value: Any) -> str:
    """Return the first 8 hex digits of canonical_hash(value)."""
    return canonical_hash(value).split(":", 1)[1][:8]


def default_evaluation_plan(max_revisions: int = 2) -> dict[str, Any]:
    """Build the default EvaluationPlan (spec-evaluation §4.4)."""
    if isinstance(max_revisions, bool) or not isinstance(max_revisions, int) or max_revisions < 0:
        raise EvaluationContractError("max_revisions 必须是非负整数")
    return {
        "schema_version": SCHEMA_VERSIONS["evaluation_plan"],
        "plan_id": "evalplan-0001",
        "policy_version": POLICY_VERSION,
        "checklist_version": CHECKLIST_VERSION,
        "template_version": REPORT_TEMPLATE_VERSION,
        "max_revisions": max_revisions,
        "seats": list(EVALUATION_SEATS),
        "severity_levels": ["blocking", "advisory"],
        "finding_kinds": ["fixable", "owner_decision"],
        "finding_statuses": ["open", "resolved", "withdrawn", "waived"],
        "seat_checks": {
            seat: [{"id": f"{seat}-01", "description": f"{SEAT_LABELS[seat]}检查"}]
            for seat in EVALUATION_SEATS
        },
    }


Validator = Callable[[Any, str], None]


def _fail(path: str, message: str) -> NoReturn:
    raise EvaluationContractError(f"{path}: {message}")


def _need(condition: Any, path: str, message: str) -> None:
    if not condition:
        _fail(path, message)


def _budget_ok(obj: Mapping[str, Any]) -> bool:
    return obj["revisions_remaining"] == max(0, obj["max_revisions"] - obj["revisions_used"])


def _parse_spec(raw: str) -> Any:
    if raw.startswith("@"):
        return ("ref", raw[1:])
    if raw.startswith("="):
        return ("const", raw[1:])
    if raw.startswith("?"):
        return ("enum", tuple(raw[1:].split("|")))
    if raw.startswith("!"):
        return ("literal", raw[1:].split("|"))
    if raw.startswith("~"):
        return ("nullable", _parse_spec(raw[1:]))
    if raw.startswith("["):
        item, _, minimum = raw[1:-1].partition(";")
        return ("list", _parse_spec(item), int(minimum) if minimum else 0)
    if raw.startswith("^"):
        prefix, _, minimum = raw[1:].partition(":")
        return ("anchors", prefix, int(minimum) if minimum else 0)
    if raw.startswith("int"):
        return ("int", int(raw[3:] or "0"))
    return raw


_SHAPE_CACHE: dict[str, Any] = {}


def _shape(name: str) -> Any:
    if name not in _SHAPE_CACHE:
        fields: dict[str, Any] = {}
        optional: list[str] = []
        for token in _SHAPES[name].split():
            key, raw = token.split(":", 1)
            if key.startswith("-"):
                optional.append(key[1:])
                key = key[1:]
            fields[key] = _parse_spec(raw)
        _SHAPE_CACHE[name] = ("obj", fields, tuple(optional))
    return _SHAPE_CACHE[name]


def _check(value: Any, spec: Any, path: str) -> Any:
    if callable(spec):
        spec(value, path)
        return value
    if isinstance(spec, str):
        if spec == "text":
            _need(isinstance(value, str) and bool(value.strip()), path, "text")
        elif spec == "str":
            _need(isinstance(value, str), path, "str")
        elif spec == "bool":
            _need(isinstance(value, bool), path, "bool")
        elif spec == "true":
            _need(value is True, path, "true")
        elif spec == "extra":
            _need(type(value) is int and value in (0, 1), path, "extra")
        elif spec == "mapping":
            _need(isinstance(value, Mapping), path, "mapping")
        elif spec == "iso":
            try:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError
                datetime.fromisoformat(value)
            except ValueError:
                _fail(path, "ISO-8601 时间")
        elif spec in _PATTERNS:
            _need(
                isinstance(value, str)
                and bool(value.strip())
                and re.fullmatch(_PATTERNS[spec], value) is not None,
                path,
                "pattern",
            )
        else:
            raise RuntimeError(f"未知 schema 类型 {spec!r}")
        return None
    kind, *args = spec
    if kind == "obj":
        _need(isinstance(value, Mapping), path, "obj")
        fields = args[0]
        optional = args[1] if len(args) > 1 else ()
        extra = set(value) - set(fields)
        _need(not extra, path, f"extra {sorted(map(str, extra))}")
        for key, field_spec in fields.items():
            if key not in value:
                _need(key in optional, path, f"missing {key}")
                continue
            _check(value[key], field_spec, f"{path}.{key}")
        return value
    if kind == "ref":
        name = args[0]
        if name in _SHAPES:
            return _check(value, _shape(name), path)
        _CUSTOM[name](value, path)
        return None
    if kind == "list":
        _need(isinstance(value, list), path, "list")
        minimum = args[1] if len(args) > 1 else 0
        _need(len(value) >= minimum, path, "minItems")
        for index, element in enumerate(value):
            _check(element, args[0], f"{path}[{index}]")
        return value
    if kind == "enum":
        _need(isinstance(value, str) and value in args[0], path, "enum")
        return None
    if kind == "const":
        _need(isinstance(value, str) and value == args[0], path, "const")
        return None
    if kind == "literal":
        _need(isinstance(value, list) and value == args[0], path, "literal")
        return None
    if kind == "int":
        _need(type(value) is int and value >= args[0], path, "int")
        return None
    if kind == "nullable":
        if value is not None:
            _check(value, args[0], path)
        return None
    if kind == "anchors":
        regex = re.compile(rf"{args[0]}-\d{{2}}")
        minimum = args[1] if len(args) > 1 else 0
        _need(isinstance(value, list) and len(value) >= minimum, path, "anchors")
        seen: set[str] = set()
        for index, element in enumerate(value):
            obj = _check(element, ("obj", {"id": "text", "statement": "text"}), f"{path}[{index}]")
            anchor = obj["id"]
            _need(regex.fullmatch(anchor) is not None and anchor not in seen, path, "anchor")
            seen.add(anchor)
        return value
    raise RuntimeError(f"未知 schema 标签 {kind!r}")


def _order(ids: list[Any], path: str) -> None:
    keys = [(EVALUATION_SEATS.index(item.split("/")[1]), item) for item in ids]
    _need(keys == sorted(keys) and len(set(ids)) == len(ids), path, "order")


def _seat_checks(value: Any, path: str) -> None:
    item = ("list", ("obj", {"id": "text", "description": "text"}), 1)
    _check(value, ("obj", {seat: item for seat in EVALUATION_SEATS}), path)


def _finding(value: Any, path: str) -> None:
    o = _check(value, ("ref", "FINDING_BASE"), path)
    _need(o["seat"] == o["id"].split("/")[1], path, "seat")
    missing = o["severity"] == "blocking" and o["category"].startswith("missing_")
    _need(not missing or bool(o["missing_material"].strip()), path, "missing_material")


def _proposal_revision(value: Any, path: str) -> None:
    o = _check(value, ("ref", "PROPOSAL_REV"), path)
    pid, no, rid = o["proposal_id"], o["revision_no"], o["revision_id"]
    _need(rid == f"{pid}-r{no}" and o["path"] == f"targets/{rid}.md", path, "revision id/path")
    _need(o["parent_revision_id"] == (None if no == 1 else f"{pid}-r{no - 1}"), path, "parent")


def _review(value: Any, path: str) -> None:
    o = _check(value, ("ref", "REVIEW"), path)
    eid, seat, rno = o["evaluation_id"], o["seat"], o["round_no"]
    _need(o["review_id"] == f"{eid}/{seat}/R{rno}", path, "review_id")
    trev, seen = o["target"]["proposal_revision_id"], set()
    for index, finding in enumerate(o["findings"]):
        fp, fid = f"{path}.findings[{index}]", finding["id"]
        _need(finding["seat"] == seat and fid.startswith(f"{eid}/"), fp, "finding owner")
        _need(finding["target"]["revision"] == trev, fp, "finding revision")
        _need(finding["status"] == "open", fp, "finding status")
        _need(fid not in seen, fp, "duplicate finding")
        seen.add(fid)


def _author_response(value: Any, path: str) -> None:
    o = _check(value, ("ref", "AUTHOR_BASE"), path)
    seen: set[str] = set()
    for index, item in enumerate(o["items"]):
        ip, act, fid = f"{path}.items[{index}]", item["action"], item["finding_id"]
        _need(fid not in seen, ip, "duplicate finding_id")
        seen.add(fid)
        _need(act == "needs_human" or bool(item["evidence"]), ip, "evidence")
        _need(act != "fixed" or bool(item.get("change_location", "").strip()), ip, "loc")


def _human_decision(value: Any, path: str) -> None:
    o = _check(value, ("ref", "HUMAN"), path)
    dec, req = o["decision"], o["required_changes"]
    if dec == "request_revision":
        _need(bool(req) and o["extra_revisions"] == 1, path, "request_revision")
    else:
        _need(o["extra_revisions"] == 0, path, "extra_revisions")
    _need(dec == "accept" or not o["waivers"], path, "waivers")
    if dec == "accept":
        _need(o["conditions"] == req, path, "conditions")
    else:
        _need(not o["conditions"], path, "conditions")


def _acceptance_record(value: Any, path: str) -> None:
    o = _check(value, ("ref", "ACCEPTANCE"), path)
    eid, rid = o["evaluation_id"], o["proposal_revision_id"]
    _need(o["decision_id"] == f"evaldec-{eid.split('-', 1)[1]}", path, "decision_id")
    _need(o["proposal_path"] == f"targets/{rid}.md", path, "proposal_path")
    for item in o["waived_blocking_findings"]:
        _need(item["seat"] == item["finding_id"].split("/")[1], path, "waiver seat")
    kind = o["acceptance_kind"]
    human, waived = o["human_decision_id"], o["waived_blocking_findings"]
    if kind == "auto":
        _need(human is None and not waived and not o["conditions"], path, "auto")
    elif kind == "human":
        _need(human is not None and not waived, path, "human")
    else:
        _need(human is not None and bool(waived), path, "human_waiver")


def _evaluation_request(value: Any, path: str) -> None:
    o = _check(value, ("ref", "REQUEST"), path)
    p = o["proposal"]
    rid = f"{p['proposal_id']}-r{p['revision_no']}"
    _need(p["revision_id"] == rid and p["path"] == f"targets/{rid}.md", path, "proposal")
    goal, gref = o["goal_snapshot"], o["goal_ref"]
    _need(
        gref["goal_id"] == goal["goal_id"]
        and gref["version"] == version_of(goal)
        and gref["content_hash"] == canonical_hash(goal),
        path,
        "goal_ref",
    )
    plan, pref = o["plan"], o["plan_ref"]
    _need(
        pref["plan_id"] == plan["plan_id"]
        and pref["policy_version"] == plan["policy_version"]
        and pref["content_hash"] == canonical_hash(plan),
        path,
        "plan_ref",
    )
    _need(p["content_hash"] == content_hash(p["full_text"]), path, "proposal hash")


def _input_snapshot(value: Any, path: str) -> None:
    o = _check(value, ("ref", "INPUT"), path)
    _need(o["request_ref"] == f"evaluations/{o['evaluation_id']}/request.json", path, "request_ref")
    body = {key: item for key, item in o.items() if key != "input_hash"}
    _need(o["input_hash"] == canonical_hash(body), path, "input_hash")


def _decision(value: Any, path: str) -> None:
    o = _check(value, ("ref", "DECISION"), path)
    eid, codes = o["evaluation_id"], o["reason_codes"]
    _need(o["decision_id"] == f"evaldec-{eid.split('-', 1)[1]}", path, "decision_id")
    _need(len(codes) == 1, path, "reason_codes")
    _need((o["outcome"], codes[0]) == _RULES[o["rule_id"]], path, "rule table")
    _order(o["open_blocking_finding_ids"], path + ".open")
    _order(o["advisory_finding_ids"], path + ".advisory")
    pp, prior = path + ".prior", o["prior_finding_results"]
    for item in prior:
        _need(item["seat"] == item["finding_id"].split("/")[1], pp, "seat")
        _need(item["closed"] == (item["resolution"] != "unresolved"), pp, "closed")
    _order([item["finding_id"] for item in prior], pp)
    _need(_budget_ok(o["budget"]), path, "budget")
    action, outcome = o["next_action"], o["outcome"]
    ref = "revision_request_ref" if outcome == "revise" else "evaluation_report_ref"
    keys_ok = set(action) == ({"type"} if outcome == "pass" else {"type", ref})
    _need(keys_ok and action.get("type") == _NEXT_ACTION[outcome], path, "next_action")
    if outcome == "revise":
        _need(action.get(ref) == f"evaluations/{eid}/revision-request.json", path, "revision ref")
    if outcome == "needs_human":
        _need(action.get(ref) == f"evaluations/{eid}/evaluation.md", path, "report ref")


def _revision_request(value: Any, path: str) -> None:
    o = _check(value, ("ref", "REVISION_REQUEST"), path)
    eid = o["evaluation_id"]
    _need(o["request_id"] == "revreq-" + eid.split("-", 1)[1], path, "request_id")
    _need(_budget_ok(o["budget"]), path, "budget")
    trev = o["target"]["proposal_revision_id"]
    for item in o["items"]:
        fid = item["finding_id"]
        _need(fid.startswith(eid + "/"), path, "item evaluation_id")
        _need(item["seat"] == fid.split("/")[1], path, "item seat")
        _need(item["target"]["revision"] == trev, path, "item revision")
    _order([item["finding_id"] for item in o["items"]], path + ".items")


_CUSTOM: dict[str, Validator] = {
    "FINDING": _finding,
    "AUTHOR": _author_response,
    "SEAT_CHECKS": _seat_checks,
}
_VALIDATORS: dict[str, Validator | str] = {
    "goal_snapshot": "GOAL",
    "proposal_revision": _proposal_revision,
    "evaluation_plan": "PLAN",
    "evaluation_request": _evaluation_request,
    "input_snapshot": _input_snapshot,
    "review": _review,
    "finding": _finding,
    "decision": _decision,
    "revision_request": _revision_request,
    "author_response": _author_response,
    "human_decision": _human_decision,
    "acceptance_record": _acceptance_record,
}


def validate_record(kind: str, record: Any) -> None:
    """Validate one evaluation record by kind; raise EvaluationContractError on violation."""
    target = _VALIDATORS.get(kind) if isinstance(kind, str) else None
    if target is None:
        raise EvaluationContractError(f"未知记录 kind：{kind!r}")
    if isinstance(target, str):
        _check(record, ("ref", target), kind)
    else:
        target(record, kind)
