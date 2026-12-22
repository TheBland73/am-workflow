#!/usr/bin/env python3
"""#56 contracts-schema-evaluation 独立验证（D-098，仅标准库 + 公开 API）。

通过包根唯一公开入口 ``from se.contracts import check_schema`` 做黑盒验证，
覆盖 spec-doc-contracts.md §11.1–§11.3 与 spec-evaluation.md §3.1/§3.5/§4/§8：

1. ``targets/``、``evaluations/<eval-id>/``、``acceptances/`` 路径与命名白名单
   （全小写、``proposal-NNNN-rN.md``、``eval-NNNN``、三席评审、``hd-NNNN``、``acceptance-NNNN``）；
2. 10 类正式 JSON 记录（goal_snapshot / evaluation_plan / evaluation_request /
   input_snapshot / review / decision / revision_request / author_response /
   human_decision / acceptance_record）通过 ``se.evaluation.validate_record``，
   含嵌入 Finding 规则、非法字段/枚举/版本/跨字段约束、损坏 JSON、非对象 JSON；
3. ``evaluation.md`` 固定 ``se.evaluation.report.v1`` YAML 头（起始位置/顺序/值，
   ``evaluation_id`` 匹配目录）与 ``# 多智能体评价报告`` + 固定八节 H2；
4. ``human-decisions/hd-NNNN.md`` 固定标题 ``# 人工决定报告`` 与固定五节 H2；
5. 两者不套用 artifacts frontmatter W1–W4；
6. 完整合法夹具返回 ``[]``，非法/缺失输入产生 finding 而非崩溃；
7. findings 形状 ``{file, rule, path, message}``、重复调用确定、run 目录只读；
8. 既有 artifacts 白名单/frontmatter 检查不回归。

仅使用公开 ``se.contracts.check_schema`` 做断言；``se.evaluation`` 公开 API 只用于
构建并自检已知合法的夹具。所有夹具建在系统临时目录，不写仓库文件、不访问网络。
初始（#56 未实现）时评价目录检查相关的用例会失败并退出 1。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

try:
    from se.contracts import check_schema
except Exception as exc:  # noqa: BLE001 - import failure is the ticket red state
    print(
        f"FAIL #56 无法从包根导入 se.contracts.check_schema：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

try:
    from se.evaluation import (
        CHECKLIST_VERSION,
        EVALUATION_SEATS,
        POLICY_VERSION,
        REPORT_TEMPLATE_VERSION,
        SCHEMA_VERSIONS,
        canonical_hash,
        content_hash,
        default_evaluation_plan,
        validate_record,
        version_of,
    )
except Exception as exc:  # noqa: BLE001 - fixture builder dependency
    print(
        f"FAIL #56 无法导入 se.evaluation 公开夹具 API：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

REQUIRED_FINDING_KEYS = ("file", "rule", "path", "message")
CREATED_AT = "2026-12-20T00:00:00Z"
RUN_ID = "run-0001"
CYCLE_ID = "ecycle-0001"

REPORT_TITLE = "# 多智能体评价报告"
REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)
HD_TITLE = "# 人工决定报告"
HD_HEADINGS = (
    "## 决定",
    "## 理由",
    "## 豁免的问题与接受的风险",
    "## 下游约束",
    "## 对应自动评价",
)

PROPOSAL_BODY = """## Context

验证评价记录契约检查器。

## Proposed Solution

在 contracts 包内校验评价目录与模板。

## ROI

一次检查覆盖全部评价记录。

## 决策依据

按 spec-doc-contracts §11 与 spec-evaluation §4/§8 实现。"""

REQUIREMENT_REVIEW_NOTES: list[str] = []


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, value: Any) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _render_document(
    *,
    doc_id: str,
    doc_type: str,
    author_role: str,
    body: str,
    depends_on: list[str] | None = None,
) -> str:
    lines = [
        "---",
        f"doc_id: {doc_id}",
        f"type: {doc_type}",
        "doc_status: frozen",
        "version: __VERSION__",
        f"depends_on: [{', '.join(depends_on or [])}]",
        f"author_role: {author_role}",
        f"created_at: {CREATED_AT}",
        "---",
        "",
        *body.split("\n"),
    ]
    without_version = "\n".join(line.rstrip() for line in lines if not line.startswith("version:"))
    digest = hashlib.sha256(without_version.encode("utf-8")).hexdigest()[:8]
    return "\n".join(
        f"version: {digest}" if line == "version: __VERSION__" else line for line in lines
    )


def _render_report(evaluation_id: str) -> str:
    sections = []
    for index, heading in enumerate(REPORT_HEADINGS, start=1):
        sections.append(f"{heading}\n\n第 {index} 节内容。")
    return (
        "report_type: evaluation\n"
        f"report_version: {REPORT_TEMPLATE_VERSION}\n"
        f"evaluation_id: {evaluation_id}\n\n"
        f"{REPORT_TITLE}\n\n" + "\n\n".join(sections) + "\n"
    )


def _render_hd_md() -> str:
    sections = []
    for index, heading in enumerate(HD_HEADINGS, start=1):
        sections.append(f"{heading}\n\n第 {index} 节内容。")
    return f"{HD_TITLE}\n\n" + "\n\n".join(sections) + "\n"


def _assert_fixture_valid(kind: str, record: Any) -> None:
    """Self-check a known-good fixture record via the public schema validator."""
    try:
        validate_record(kind, record)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"夹具自身不符合 {kind}: {type(exc).__name__}: {exc}") from exc


def _record(
    kind: str,
    record: dict[str, Any],
) -> dict[str, Any]:
    _assert_fixture_valid(kind, record)
    return record


def _finding(
    finding_id: str,
    seat: str,
    revision: str,
    *,
    severity: str = "blocking",
    kind: str = "fixable",
    category: str = "missing_verification",
    missing_material: str = "验证步骤",
) -> dict[str, Any]:
    return {
        "id": finding_id,
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": revision,
            "anchor": "## Proposed Solution",
            "quote": "在 contracts 包内校验评价目录与模板。",
        },
        "claim": "缺少可复核的验证步骤",
        "evidence": [
            {
                "source": "proposal",
                "ref": f"{revision}#solution",
                "quote": "在 contracts 包内校验评价目录与模板。",
            }
        ],
        "rationale": "没有验证步骤时无法确认契约成立",
        "missing_material": missing_material,
        "required_change": "补充可执行的验证步骤",
        "affected_goal_or_rule": "DC-01",
        "status": "open",
    }


def _make_fixture_records() -> dict[str, Any]:
    goal = _record(
        "goal_snapshot",
        {
            "schema_version": SCHEMA_VERSIONS["goal_snapshot"],
            "goal_id": "goal-0001",
            "idea": "验证评价记录契约",
            "confirmed_goals": [{"id": "G-01", "statement": "目标一"}],
            "scope": {"in": ["评价记录契约"], "out": []},
            "constraints": [{"id": "CON-01", "statement": "约束一"}],
            "decision_criteria": [{"id": "DC-01", "statement": "可复核的验证步骤"}],
            "acceptance_expectations": [{"id": "AE-01", "statement": "非法输入产生 finding"}],
            "clarifications": [],
            "open_questions": [],
        },
    )
    plan = _record("evaluation_plan", default_evaluation_plan(2))
    goal_ref = {
        "goal_id": goal["goal_id"],
        "version": version_of(goal),
        "content_hash": canonical_hash(goal),
        "path": "targets/goal.json",
    }
    plan_ref = {
        "plan_id": plan["plan_id"],
        "policy_version": plan["policy_version"],
        "content_hash": canonical_hash(plan),
    }

    proposal_r1 = _render_document(
        doc_id="proposal-0001-r1",
        doc_type="proposal",
        author_role="pm",
        body=PROPOSAL_BODY,
    )
    proposal_r2 = _render_document(
        doc_id="proposal-0001-r2",
        doc_type="proposal",
        author_role="pm",
        body=PROPOSAL_BODY + "\n\n补充修订二：增加验证步骤。",
    )
    hash_r1 = content_hash(proposal_r1)
    hash_r2 = content_hash(proposal_r2)

    def build_request(
        evaluation_id: str,
        round_no: int,
        revisions_used: int,
        revision_id: str,
        revision_no: int,
        text: str,
    ) -> dict[str, Any]:
        proposal_hash = content_hash(text)
        return _record(
            "evaluation_request",
            {
                "schema_version": SCHEMA_VERSIONS["evaluation_request"],
                "run_id": RUN_ID,
                "evaluation_id": evaluation_id,
                "cycle_id": CYCLE_ID,
                "round_no": round_no,
                "revisions_used": revisions_used,
                "template_version": REPORT_TEMPLATE_VERSION,
                "policy_version": POLICY_VERSION,
                "checklist_version": CHECKLIST_VERSION,
                "goal_ref": goal_ref,
                "goal_snapshot": goal,
                "plan_ref": plan_ref,
                "plan": plan,
                "proposal": {
                    "proposal_id": "proposal-0001",
                    "revision_id": revision_id,
                    "revision_no": revision_no,
                    "path": f"targets/{revision_id}.md",
                    "content_hash": proposal_hash,
                    "full_text": text,
                },
                "seats": list(EVALUATION_SEATS),
                "prior_blocking_findings": [],
                "author_response": None,
                "discussion_open_questions": [],
                "revision_request_ref": None,
                "author_response_ref": None,
            },
        )

    def build_input(rq: dict[str, Any]) -> dict[str, Any]:
        body = {
            "schema_version": SCHEMA_VERSIONS["input_snapshot"],
            "run_id": rq["run_id"],
            "evaluation_id": rq["evaluation_id"],
            "cycle_id": rq["cycle_id"],
            "round_no": rq["round_no"],
            "request_ref": f"evaluations/{rq['evaluation_id']}/request.json",
            "request_hash": canonical_hash(rq),
            "goal_hash": rq["goal_ref"]["content_hash"],
            "plan_hash": rq["plan_ref"]["content_hash"],
            "proposal_revision_id": rq["proposal"]["revision_id"],
            "proposal_hash": rq["proposal"]["content_hash"],
            "prior_findings_hash": canonical_hash(rq["prior_blocking_findings"]),
            "author_response_hash": (
                None if rq["author_response"] is None else canonical_hash(rq["author_response"])
            ),
        }
        body["input_hash"] = canonical_hash(body)
        return _record("input_snapshot", body)

    finding_1 = _finding("eval-0001/feasibility/F01", "feasibility", "proposal-0001-r1")
    req_1 = build_request("eval-0001", 1, 0, "proposal-0001-r1", 1, proposal_r1)
    snap_1 = build_input(req_1)

    def build_review(
        evaluation_id: str,
        round_no: int,
        seat: str,
        revision_id: str,
        proposal_hash: str,
        findings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return _record(
            "review",
            {
                "schema_version": SCHEMA_VERSIONS["review"],
                "review_id": f"{evaluation_id}/{seat}/R{round_no}",
                "evaluation_id": evaluation_id,
                "cycle_id": CYCLE_ID,
                "round_no": round_no,
                "seat": seat,
                "target": {
                    "proposal_revision_id": revision_id,
                    "content_hash": proposal_hash,
                },
                "plan_ref": {
                    "plan_id": plan["plan_id"],
                    "content_hash": canonical_hash(plan),
                },
                "status": "complete",
                "findings": findings,
                "prior_finding_reviews": [],
                "notes": list(REQUIREMENT_REVIEW_NOTES) if seat == "requirement" else [],
            },
        )

    reviews_1 = [
        build_review("eval-0001", 1, "requirement", "proposal-0001-r1", hash_r1, []),
        build_review("eval-0001", 1, "feasibility", "proposal-0001-r1", hash_r1, [finding_1]),
        build_review("eval-0001", 1, "delivery", "proposal-0001-r1", hash_r1, []),
    ]
    budget_1 = {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2}
    decision_1 = _record(
        "decision",
        {
            "schema_version": SCHEMA_VERSIONS["decision"],
            "decision_id": "evaldec-0001",
            "cycle_id": CYCLE_ID,
            "evaluation_id": "eval-0001",
            "round_no": 1,
            "target": {
                "proposal_revision_id": "proposal-0001-r1",
                "content_hash": hash_r1,
            },
            "policy_version": POLICY_VERSION,
            "execution_status": "complete",
            "outcome": "revise",
            "reason_codes": ["REVISE_BLOCKING_FINDINGS"],
            "rule_id": "R7",
            "open_blocking_finding_ids": ["eval-0001/feasibility/F01"],
            "advisory_finding_ids": [],
            "prior_finding_results": [],
            "budget": budget_1,
            "next_action": {
                "type": "revise",
                "revision_request_ref": "evaluations/eval-0001/revision-request.json",
            },
        },
    )
    revision_request = _record(
        "revision_request",
        {
            "schema_version": SCHEMA_VERSIONS["revision_request"],
            "request_id": "revreq-0001",
            "evaluation_id": "eval-0001",
            "cycle_id": CYCLE_ID,
            "round_no": 1,
            "target": {
                "proposal_revision_id": "proposal-0001-r1",
                "content_hash": hash_r1,
            },
            "budget": budget_1,
            "items": [
                {
                    "finding_id": "eval-0001/feasibility/F01",
                    "seat": "feasibility",
                    "severity": "blocking",
                    "kind": "fixable",
                    "summary": "缺少可复核的验证步骤",
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": "proposal-0001-r1#solution",
                            "quote": "在 contracts 包内校验评价目录与模板。",
                        }
                    ],
                    "target": {
                        "artifact": "proposal",
                        "revision": "proposal-0001-r1",
                        "anchor": "## Proposed Solution",
                        "quote": "在 contracts 包内校验评价目录与模板。",
                    },
                    "required_change": "补充可执行的验证步骤",
                    "resolved_when": "原提出席位复核确认已解决",
                    "blocking": True,
                }
            ],
        },
    )
    author_response = _record(
        "author_response",
        {
            "schema_version": SCHEMA_VERSIONS["author_response"],
            "evaluation_id": "eval-0001",
            "cycle_id": CYCLE_ID,
            "round_no": 1,
            "proposal_revision_id": "proposal-0001-r2",
            "human_decision_id": None,
            "items": [
                {
                    "finding_id": "eval-0001/feasibility/F01",
                    "action": "fixed",
                    "statement": "已补充验证步骤。",
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": "proposal-0001-r2#solution",
                            "quote": "补充修订二：增加验证步骤。",
                        }
                    ],
                    "change_location": "§Proposed Solution",
                }
            ],
        },
    )

    finding_2 = _finding(
        "eval-0002/requirement/F01",
        "requirement",
        "proposal-0001-r2",
        kind="owner_decision",
        category="scope_choice",
        missing_material="",
    )
    req_2 = build_request("eval-0002", 2, 1, "proposal-0001-r2", 2, proposal_r2)
    snap_2 = build_input(req_2)
    reviews_2 = [
        build_review("eval-0002", 2, "requirement", "proposal-0001-r2", hash_r2, [finding_2]),
        build_review("eval-0002", 2, "feasibility", "proposal-0001-r2", hash_r2, []),
        build_review("eval-0002", 2, "delivery", "proposal-0001-r2", hash_r2, []),
    ]
    decision_2 = _record(
        "decision",
        {
            "schema_version": SCHEMA_VERSIONS["decision"],
            "decision_id": "evaldec-0002",
            "cycle_id": CYCLE_ID,
            "evaluation_id": "eval-0002",
            "round_no": 2,
            "target": {
                "proposal_revision_id": "proposal-0001-r2",
                "content_hash": hash_r2,
            },
            "policy_version": POLICY_VERSION,
            "execution_status": "complete",
            "outcome": "needs_human",
            "reason_codes": ["HUMAN_OWNER_DECISION"],
            "rule_id": "R2",
            "open_blocking_finding_ids": ["eval-0002/requirement/F01"],
            "advisory_finding_ids": [],
            "prior_finding_results": [],
            "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
            "next_action": {
                "type": "needs_human",
                "evaluation_report_ref": "evaluations/eval-0002/evaluation.md",
            },
        },
    )
    human_decision = _record(
        "human_decision",
        {
            "schema_version": SCHEMA_VERSIONS["human_decision"],
            "human_decision_id": "hd-0001",
            "evaluation_id": "eval-0002",
            "cycle_id": CYCLE_ID,
            "round_no": 2,
            "proposal_revision_id": "proposal-0001-r2",
            "proposal_hash": hash_r2,
            "decision": "accept",
            "reason": "已知风险可接受，按条件进入需求阶段",
            "required_changes": ["补充验收项"],
            "extra_revisions": 0,
            "waivers": [
                {
                    "finding_id": "eval-0002/requirement/F01",
                    "reason": "范围取舍风险可控",
                    "accepted_risk": "少量边界场景延后处理",
                    "conditions": ["补充验收项"],
                }
            ],
            "conditions": ["补充验收项"],
            "automation_decision_id": "evaldec-0002",
            "command_file": "command-0001.json",
            "created_at": CREATED_AT,
        },
    )
    acceptance = _record(
        "acceptance_record",
        {
            "schema_version": SCHEMA_VERSIONS["acceptance_record"],
            "acceptance_id": "acceptance-0001",
            "cycle_id": CYCLE_ID,
            "evaluation_id": "eval-0002",
            "decision_id": "evaldec-0002",
            "human_decision_id": "hd-0001",
            "acceptance_kind": "human_waiver",
            "proposal_revision_id": "proposal-0001-r2",
            "proposal_hash": hash_r2,
            "proposal_path": "targets/proposal-0001-r2.md",
            "goal_ref": goal_ref,
            "waived_blocking_findings": [
                {
                    "finding_id": "eval-0002/requirement/F01",
                    "seat": "requirement",
                    "claim": "范围取舍需要人决定",
                    "risk": "少量边界场景延后处理",
                    "reason": "已知风险可接受",
                    "conditions": ["补充验收项"],
                }
            ],
            "conditions": ["补充验收项"],
            "advisory_findings": [],
            "accepted_at": CREATED_AT,
        },
    )

    return {
        "goal": goal,
        "plan": plan,
        "proposal_r1": proposal_r1,
        "proposal_r2": proposal_r2,
        "requests": {"eval-0001": req_1, "eval-0002": req_2},
        "snapshots": {"eval-0001": snap_1, "eval-0002": snap_2},
        "reviews": {"eval-0001": reviews_1, "eval-0002": reviews_2},
        "decisions": {"eval-0001": decision_1, "eval-0002": decision_2},
        "revision_request": revision_request,
        "author_response": author_response,
        "human_decision": human_decision,
        "acceptance": acceptance,
        "artifact_proposal": _render_document(
            doc_id="proposal",
            doc_type="proposal",
            author_role="pm",
            body=PROPOSAL_BODY,
        ),
    }


def write_full_fixture(run_dir: Path, records: dict[str, Any] | None = None) -> None:
    data = records or _make_fixture_records()
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    _write(run_dir / "artifacts" / "proposal.md", data["artifact_proposal"])
    _write_json(run_dir / "targets" / "goal.json", data["goal"])
    _write(run_dir / "targets" / "proposal-0001-r1.md", data["proposal_r1"])
    _write(run_dir / "targets" / "proposal-0001-r2.md", data["proposal_r2"])
    for eval_id in ("eval-0001", "eval-0002"):
        eval_dir = run_dir / "evaluations" / eval_id
        _write_json(eval_dir / "plan.json", data["plan"])
        _write_json(eval_dir / "request.json", data["requests"][eval_id])
        _write_json(eval_dir / "input-snapshot.json", data["snapshots"][eval_id])
        for seat, review in zip(EVALUATION_SEATS, data["reviews"][eval_id], strict=True):
            _write_json(eval_dir / "reviews" / f"{seat}.json", review)
        _write_json(eval_dir / "decision.json", data["decisions"][eval_id])
        _write(eval_dir / "evaluation.md", _render_report(eval_id))
    eval1 = run_dir / "evaluations" / "eval-0001"
    _write_json(eval1 / "revision-request.json", data["revision_request"])
    _write_json(eval1 / "author-response.json", data["author_response"])
    eval2 = run_dir / "evaluations" / "eval-0002"
    _write_json(eval2 / "human-decisions" / "hd-0001.json", data["human_decision"])
    _write(eval2 / "human-decisions" / "hd-0001.md", _render_hd_md())
    _write_json(run_dir / "acceptances" / "acceptance-0001.json", data["acceptance"])


def write_minimal_fixture(run_dir: Path) -> None:
    data = _make_fixture_records()
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    _write_json(run_dir / "targets" / "goal.json", data["goal"])
    eval_dir = run_dir / "evaluations" / "eval-0001"
    _write_json(eval_dir / "plan.json", data["plan"])
    _write(eval_dir / "evaluation.md", _render_report("eval-0001"))
    _write(eval_dir / "human-decisions" / "hd-0001.md", _render_hd_md())


def write_valid_artifacts_only(run_dir: Path) -> None:
    data = _make_fixture_records()
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    _write(run_dir / "artifacts" / "proposal.md", data["artifact_proposal"])


# ---------------------------------------------------------------------------
# assertion helpers
# ---------------------------------------------------------------------------


def _validate_findings(result: Any, context: str) -> list[dict[str, Any]]:
    if not isinstance(result, list):
        raise AssertionError(f"{context}: 返回值应为 list，实际为 {type(result).__name__}")
    for index, item in enumerate(result):
        if not isinstance(item, dict):
            raise AssertionError(f"{context}: findings[{index}] 应为 dict，实际为 {item!r}")
        missing = [key for key in REQUIRED_FINDING_KEYS if key not in item]
        if missing:
            raise AssertionError(
                f"{context}: findings[{index}] 缺少键 {missing!r}，实际键 {sorted(item)}"
            )
        for key in REQUIRED_FINDING_KEYS:
            if not isinstance(item[key], str):
                raise AssertionError(
                    f"{context}: findings[{index}][{key!r}] 应为 str，实际为 {item[key]!r}"
                )
        if not item["file"].strip() or not item["rule"].strip() or not item["message"].strip():
            raise AssertionError(f"{context}: findings[{index}] 的 file/rule/message 不得为空")
    return result


def _norm(value: str) -> str:
    return value.replace("\\", "/").lower()


def _findings_for(findings: list[dict[str, Any]], file_needle: str) -> list[dict[str, Any]]:
    needle = _norm(file_needle)
    matched = []
    for finding in findings:
        combined = " ".join(str(finding.get(key, "")) for key in ("file", "path", "message"))
        if needle in _norm(str(finding["file"])) or needle in _norm(combined):
            matched.append(finding)
    return matched


def _assert_finding(
    findings: list[dict[str, Any]],
    *,
    context: str,
    file_needle: str,
) -> None:
    if not _findings_for(findings, file_needle):
        raise AssertionError(
            f"{context}: 期望针对 {file_needle!r} 的 finding，实际 findings={findings!r}"
        )


def _assert_no_finding_for(
    findings: list[dict[str, Any]],
    *,
    context: str,
    file_needle: str,
) -> None:
    matched = _findings_for(findings, file_needle)
    if matched:
        raise AssertionError(f"{context}: 不应针对 {file_needle!r} 报 finding，实际 {matched!r}")


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    snapshot: dict[str, tuple[Any, ...]] = {}
    root_stat = root.stat()
    snapshot["."] = ("dir", root_stat.st_mtime_ns)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        stat = path.stat()
        if path.is_dir():
            snapshot[rel] = ("dir", stat.st_mtime_ns)
        else:
            snapshot[rel] = ("file", path.read_bytes(), stat.st_mtime_ns)
    return snapshot


def _check_findings(root: Path, context: str) -> list[dict[str, Any]]:
    before = _snapshot(root)
    first = _validate_findings(check_schema(root), f"{context} (call 1)")
    middle = _snapshot(root)
    second = _validate_findings(check_schema(root), f"{context} (call 2)")
    after = _snapshot(root)
    if before != middle or before != after:
        raise AssertionError(f"{context}: check_schema 修改了 run 目录（只读契约违约）")
    if first != second:
        raise AssertionError(f"{context}: 重复调用结果不确定：{first!r} != {second!r}")
    return first


def _fresh(base: Path, cases_root: Path, name: str) -> Path:
    destination = cases_root / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(base, destination)
    return destination


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"夹具编辑失败：{path} 中找不到 {old!r}")
    _write(path, text.replace(old, new, 1))


def _edit_json(path: Path, transform: Callable[[Any], Any]) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    updated = transform(data)
    if updated is not None:
        data = updated
    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _rename_file(path: Path, new_name: str) -> Path:
    text = path.read_text(encoding="utf-8")
    path.unlink()
    target = path.parent / new_name
    _write(target, text)
    return target


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    passed = 0
    failed: list[str] = []

    def record_case(name: str, func: Callable[[], None]) -> None:
        nonlocal passed
        try:
            func()
        except Exception as exc:  # noqa: BLE001 - continue collecting failures
            failed.append(name)
            print(f"FAIL #56 {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS #56 {name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="ticket56-verify-") as temp_name:
        temp_root = Path(temp_name)
        cases_root = temp_root / "cases"
        base = temp_root / "base_full"
        write_full_fixture(base)
        minimal = temp_root / "base_minimal"
        write_minimal_fixture(minimal)
        artifacts_only = temp_root / "base_artifacts_only"
        write_valid_artifacts_only(artifacts_only)

        # --- valid fixtures -------------------------------------------------
        def check_valid_full() -> None:
            findings = _check_findings(base, "valid-full")
            if findings:
                raise AssertionError(f"合法完整夹具应返回 []，实际 {findings!r}")
            for needle in ("evaluation.md", "hd-0001.md"):
                _assert_no_finding_for(findings, context="valid-full", file_needle=needle)

        record_case("valid-full-eleven-record-fixture", check_valid_full)

        def check_valid_minimal() -> None:
            findings = _check_findings(minimal, "valid-minimal")
            if findings:
                raise AssertionError(f"合法最小夹具应返回 []，实际 {findings!r}")

        record_case("valid-minimal-fixture", check_valid_minimal)

        def check_valid_artifacts_only() -> None:
            findings = _check_findings(artifacts_only, "valid-artifacts-only")
            if findings:
                raise AssertionError(f"合法 artifacts-only 夹具应返回 []，实际 {findings!r}")

        record_case("valid-artifacts-only-fixture", check_valid_artifacts_only)

        def check_empty_run_with_artifacts() -> None:
            empty = temp_root / "empty-artifacts-run"
            (empty / "artifacts").mkdir(parents=True)
            findings = _check_findings(empty, "empty-run")
            if findings:
                raise AssertionError(f"空 artifacts 且无评价目录应返回 []，实际 {findings!r}")

        record_case("valid-empty-artifacts-no-eval-dirs", check_empty_run_with_artifacts)

        # --- generic mutation helper for full fixture ------------------------
        def mutate_case(
            name: str,
            *,
            edit: Callable[[Path], None] | None = None,
            expect_file: str | None = None,
            extra_assert: Callable[[list[dict[str, Any]]], None] | None = None,
        ) -> None:
            run_dir = _fresh(base, cases_root, name)
            if edit is not None:
                edit(run_dir)
            findings = _check_findings(run_dir, name)
            if expect_file is not None:
                _assert_finding(findings, context=name, file_needle=expect_file)
            if extra_assert is not None:
                extra_assert(findings)

        # --- targets/ whitelist ---------------------------------------------
        record_case(
            "targets-unknown-file",
            lambda: mutate_case(
                "targets-unknown-file",
                edit=lambda r: _write(r / "targets" / "other.json", "{}\n"),
                expect_file="targets/other.json",
            ),
        )
        record_case(
            "targets-unknown-subdir",
            lambda: mutate_case(
                "targets-unknown-subdir",
                edit=lambda r: (r / "targets" / "extra-dir").mkdir(),
                expect_file="targets/extra-dir",
            ),
        )
        record_case(
            "targets-uppercase-goal",
            lambda: mutate_case(
                "targets-uppercase-goal",
                edit=lambda r: _rename_file(r / "targets" / "goal.json", "Goal.json"),
                expect_file="Goal.json",
            ),
        )
        record_case(
            "targets-proposal-revision-zero",
            lambda: mutate_case(
                "targets-proposal-revision-zero",
                edit=lambda r: _write(r / "targets" / "proposal-0001-r0.md", "# bad\n"),
                expect_file="proposal-0001-r0.md",
            ),
        )
        record_case(
            "targets-proposal-id-width",
            lambda: mutate_case(
                "targets-proposal-id-width",
                edit=lambda r: _write(r / "targets" / "proposal-001-r1.md", "# bad\n"),
                expect_file="proposal-001-r1.md",
            ),
        )
        record_case(
            "targets-proposal-uppercase",
            lambda: mutate_case(
                "targets-proposal-uppercase",
                edit=lambda r: _write(r / "targets" / "Proposal-0002-r1.md", "# bad\n"),
                expect_file="Proposal-0002-r1.md",
            ),
        )

        # --- evaluations/ top-level -----------------------------------------
        record_case(
            "evaluations-unknown-file",
            lambda: mutate_case(
                "evaluations-unknown-file",
                edit=lambda r: _write(r / "evaluations" / "notes.txt", "bad\n"),
                expect_file="evaluations/notes.txt",
            ),
        )
        record_case(
            "evaluations-non-matching-dir",
            lambda: mutate_case(
                "evaluations-non-matching-dir",
                edit=lambda r: (r / "evaluations" / "not-eval").mkdir(),
                expect_file="not-eval",
            ),
        )
        record_case(
            "evaluations-short-eval-id-dir",
            lambda: mutate_case(
                "evaluations-short-eval-id-dir",
                edit=lambda r: (r / "evaluations" / "eval-001").mkdir(),
                expect_file="eval-001",
            ),
        )
        record_case(
            "evaluations-eval-id-is-file",
            lambda: mutate_case(
                "evaluations-eval-id-is-file",
                edit=lambda r: _write(r / "evaluations" / "eval-0003", "{}"),
                expect_file="eval-0003",
            ),
        )
        record_case(
            "evaluations-uppercase-eval-dir",
            lambda: mutate_case(
                "evaluations-uppercase-eval-dir",
                edit=lambda r: (r / "evaluations" / "eval-0002").rename(
                    r / "evaluations" / "Eval-0002"
                ),
                expect_file="Eval-0002",
            ),
        )

        # --- evaluations/<eval-id>/ contents --------------------------------
        record_case(
            "eval-unknown-file",
            lambda: mutate_case(
                "eval-unknown-file",
                edit=lambda r: _write(r / "evaluations" / "eval-0001" / "extra.json", "{}\n"),
                expect_file="eval-0001/extra.json",
            ),
        )
        record_case(
            "eval-unknown-subdir",
            lambda: mutate_case(
                "eval-unknown-subdir",
                edit=lambda r: (r / "evaluations" / "eval-0001" / "unknown-dir").mkdir(),
                expect_file="unknown-dir",
            ),
        )
        record_case(
            "eval-uppercase-plan",
            lambda: mutate_case(
                "eval-uppercase-plan",
                edit=lambda r: _rename_file(
                    r / "evaluations" / "eval-0001" / "plan.json", "Plan.json"
                ),
                expect_file="Plan.json",
            ),
        )
        record_case(
            "reviews-unknown-seat",
            lambda: mutate_case(
                "reviews-unknown-seat",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "reviews" / "security.json", "{}\n"
                ),
                expect_file="reviews/security.json",
            ),
        )
        record_case(
            "reviews-uppercase-seat",
            lambda: mutate_case(
                "reviews-uppercase-seat",
                edit=lambda r: _rename_file(
                    r / "evaluations" / "eval-0001" / "reviews" / "requirement.json",
                    "Requirement.json",
                ),
                expect_file="Requirement.json",
            ),
        )
        record_case(
            "reviews-unknown-subdir",
            lambda: mutate_case(
                "reviews-unknown-subdir",
                edit=lambda r: (r / "evaluations" / "eval-0001" / "reviews" / "archive").mkdir(),
                expect_file="reviews/archive",
            ),
        )
        record_case(
            "human-decisions-invalid-name",
            lambda: mutate_case(
                "human-decisions-invalid-name",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "human-decisions" / "hd-1.json",
                    "{}\n",
                ),
                expect_file="hd-1.json",
            ),
        )
        record_case(
            "human-decisions-uppercase-name",
            lambda: mutate_case(
                "human-decisions-uppercase-name",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "human-decisions" / "HD-0002.json",
                    "{}\n",
                ),
                expect_file="HD-0002.json",
            ),
        )
        record_case(
            "human-decisions-unknown-file",
            lambda: mutate_case(
                "human-decisions-unknown-file",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "human-decisions" / "notes.md",
                    "# notes\n",
                ),
                expect_file="notes.md",
            ),
        )
        record_case(
            "human-decisions-unknown-extension",
            lambda: mutate_case(
                "human-decisions-unknown-extension",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "human-decisions" / "hd-0002.txt",
                    "bad\n",
                ),
                expect_file="hd-0002.txt",
            ),
        )

        # --- acceptances/ ----------------------------------------------------
        record_case(
            "acceptances-invalid-name",
            lambda: mutate_case(
                "acceptances-invalid-name",
                edit=lambda r: _write(r / "acceptances" / "acceptance-000.json", "{}\n"),
                expect_file="acceptance-000.json",
            ),
        )
        record_case(
            "acceptances-uppercase-name",
            lambda: mutate_case(
                "acceptances-uppercase-name",
                edit=lambda r: _write(r / "acceptances" / "Acceptance-0002.json", "{}\n"),
                expect_file="Acceptance-0002.json",
            ),
        )
        record_case(
            "acceptances-unknown-file",
            lambda: mutate_case(
                "acceptances-unknown-file",
                edit=lambda r: _write(r / "acceptances" / "notes.txt", "bad\n"),
                expect_file="acceptances/notes.txt",
            ),
        )
        record_case(
            "acceptances-unknown-subdir",
            lambda: mutate_case(
                "acceptances-unknown-subdir",
                edit=lambda r: (r / "acceptances" / "archive").mkdir(),
                expect_file="acceptances/archive",
            ),
        )

        # --- directory path is a file ---------------------------------------
        def check_path_is_file(name: str, relative: str, expect_needle: str) -> None:
            run_dir = temp_root / "path-cases" / name
            if run_dir.exists():
                shutil.rmtree(run_dir)
            (run_dir / "artifacts").mkdir(parents=True)
            target = run_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            _write(target, "not a directory\n")
            findings = _check_findings(run_dir, name)
            if not findings:
                raise AssertionError(
                    f"{name}: 路径 {relative!r} 为普通文件时应产生 finding，实际为 []"
                )
            _assert_finding(findings, context=name, file_needle=expect_needle)

        record_case(
            "targets-is-file",
            lambda: check_path_is_file("targets-is-file", "targets", "targets"),
        )
        record_case(
            "evaluations-is-file",
            lambda: check_path_is_file("evaluations-is-file", "evaluations", "evaluations"),
        )
        record_case(
            "acceptances-is-file",
            lambda: check_path_is_file("acceptances-is-file", "acceptances", "acceptances"),
        )
        record_case(
            "eval-entry-is-file",
            lambda: check_path_is_file("eval-entry-is-file", "evaluations/eval-0001", "eval-0001"),
        )
        record_case(
            "reviews-is-file",
            lambda: check_path_is_file(
                "reviews-is-file", "evaluations/eval-0001/reviews", "reviews"
            ),
        )
        record_case(
            "human-decisions-is-file",
            lambda: check_path_is_file(
                "human-decisions-is-file",
                "evaluations/eval-0001/human-decisions",
                "human-decisions",
            ),
        )

        # --- record validation via validate_record --------------------------
        record_case(
            "goal-invalid-schema-version",
            lambda: mutate_case(
                "goal-invalid-schema-version",
                edit=lambda r: _edit_json(
                    r / "targets" / "goal.json",
                    lambda d: d.update(schema_version="se.evaluation.goal.v2"),
                ),
                expect_file="targets/goal.json",
            ),
        )
        record_case(
            "goal-missing-required-field",
            lambda: mutate_case(
                "goal-missing-required-field",
                edit=lambda r: _edit_json(r / "targets" / "goal.json", lambda d: d.pop("idea")),
                expect_file="targets/goal.json",
            ),
        )
        record_case(
            "goal-wrong-type-field",
            lambda: mutate_case(
                "goal-wrong-type-field",
                edit=lambda r: _edit_json(
                    r / "targets" / "goal.json",
                    lambda d: d.update(confirmed_goals="not-a-list"),
                ),
                expect_file="targets/goal.json",
            ),
        )
        record_case(
            "plan-invalid-max-revisions",
            lambda: mutate_case(
                "plan-invalid-max-revisions",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "plan.json",
                    lambda d: d.update(max_revisions=-1),
                ),
                expect_file="eval-0001/plan.json",
            ),
        )
        record_case(
            "plan-invalid-seats",
            lambda: mutate_case(
                "plan-invalid-seats",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "plan.json",
                    lambda d: d.update(seats=["requirement", "feasibility"]),
                ),
                expect_file="eval-0001/plan.json",
            ),
        )
        record_case(
            "request-goal-ref-cross-field",
            lambda: mutate_case(
                "request-goal-ref-cross-field",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "request.json",
                    lambda d: d["goal_ref"].update(content_hash="sha256:" + "0" * 64),
                ),
                expect_file="eval-0001/request.json",
            ),
        )
        record_case(
            "input-snapshot-input-hash-cross-field",
            lambda: mutate_case(
                "input-snapshot-input-hash-cross-field",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "input-snapshot.json",
                    lambda d: d.update(input_hash="sha256:" + "0" * 64),
                ),
                expect_file="eval-0001/input-snapshot.json",
            ),
        )
        record_case(
            "review-embedded-finding-rule",
            lambda: mutate_case(
                "review-embedded-finding-rule",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "reviews" / "feasibility.json",
                    lambda d: d["findings"][0].update(
                        category="missing_scope", missing_material=""
                    ),
                ),
                expect_file="reviews/feasibility.json",
            ),
        )
        record_case(
            "review-invalid-status-enum",
            lambda: mutate_case(
                "review-invalid-status-enum",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "reviews" / "requirement.json",
                    lambda d: d.update(status="done"),
                ),
                expect_file="reviews/requirement.json",
            ),
        )
        record_case(
            "review-finding-seat-mismatch",
            lambda: mutate_case(
                "review-finding-seat-mismatch",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "reviews" / "feasibility.json",
                    lambda d: d["findings"][0].update(seat="delivery"),
                ),
                expect_file="reviews/feasibility.json",
            ),
        )
        record_case(
            "decision-rule-outcome-cross-field",
            lambda: mutate_case(
                "decision-rule-outcome-cross-field",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "decision.json",
                    lambda d: d.update(outcome="pass"),
                ),
                expect_file="eval-0001/decision.json",
            ),
        )
        record_case(
            "revision-request-invalid-id",
            lambda: mutate_case(
                "revision-request-invalid-id",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "revision-request.json",
                    lambda d: d.update(request_id="revreq-9999"),
                ),
                expect_file="revision-request.json",
            ),
        )
        record_case(
            "author-response-fixed-missing-location",
            lambda: mutate_case(
                "author-response-fixed-missing-location",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "author-response.json",
                    lambda d: d["items"][0].update(change_location=""),
                ),
                expect_file="author-response.json",
            ),
        )
        record_case(
            "human-decision-cross-field-request-revision",
            lambda: mutate_case(
                "human-decision-cross-field-request-revision",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0002" / "human-decisions" / "hd-0001.json",
                    lambda d: d.update(decision="request_revision"),
                ),
                expect_file="hd-0001.json",
            ),
        )
        record_case(
            "acceptance-cross-field-auto-with-human",
            lambda: mutate_case(
                "acceptance-cross-field-auto-with-human",
                edit=lambda r: _edit_json(
                    r / "acceptances" / "acceptance-0001.json",
                    lambda d: d.update(acceptance_kind="auto"),
                ),
                expect_file="acceptance-0001.json",
            ),
        )

        # --- malformed / non-object JSON ------------------------------------
        record_case(
            "malformed-json-goal",
            lambda: mutate_case(
                "malformed-json-goal",
                edit=lambda r: _write(r / "targets" / "goal.json", "{ not json\n"),
                expect_file="targets/goal.json",
            ),
        )
        record_case(
            "non-object-json-plan-list",
            lambda: mutate_case(
                "non-object-json-plan-list",
                edit=lambda r: _write(r / "evaluations" / "eval-0001" / "plan.json", "[]\n"),
                expect_file="eval-0001/plan.json",
            ),
        )
        record_case(
            "non-object-json-decision-string",
            lambda: mutate_case(
                "non-object-json-decision-string",
                edit=lambda r: _write(
                    r / "evaluations" / "eval-0001" / "decision.json", '"hello"\n'
                ),
                expect_file="eval-0001/decision.json",
            ),
        )
        record_case(
            "non-object-json-acceptance-null",
            lambda: mutate_case(
                "non-object-json-acceptance-null",
                edit=lambda r: _write(r / "acceptances" / "acceptance-0001.json", "null\n"),
                expect_file="acceptance-0001.json",
            ),
        )
        record_case(
            "record-invalid-type-schema-version",
            lambda: mutate_case(
                "record-invalid-type-schema-version",
                edit=lambda r: _edit_json(
                    r / "evaluations" / "eval-0001" / "decision.json",
                    lambda d: d.update(schema_version=123),
                ),
                expect_file="eval-0001/decision.json",
            ),
        )

        # --- evaluation.md template -----------------------------------------
        eval_md_rel = Path("evaluations") / "eval-0001" / "evaluation.md"
        record_case(
            "eval-md-missing-head-field",
            lambda: mutate_case(
                "eval-md-missing-head-field",
                edit=lambda r: _edit(r / eval_md_rel, "report_type: evaluation\n", ""),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-wrong-report-type",
            lambda: mutate_case(
                "eval-md-wrong-report-type",
                edit=lambda r: _edit(
                    r / eval_md_rel, "report_type: evaluation", "report_type: summary"
                ),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-wrong-report-version",
            lambda: mutate_case(
                "eval-md-wrong-report-version",
                edit=lambda r: _edit(
                    r / eval_md_rel,
                    f"report_version: {REPORT_TEMPLATE_VERSION}",
                    "report_version: se.evaluation.report.v2",
                ),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-evaluation-id-mismatch",
            lambda: mutate_case(
                "eval-md-evaluation-id-mismatch",
                edit=lambda r: _edit(
                    r / eval_md_rel, "evaluation_id: eval-0001", "evaluation_id: eval-0002"
                ),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-head-not-at-file-start",
            lambda: mutate_case(
                "eval-md-head-not-at-file-start",
                edit=lambda r: _write(
                    r / eval_md_rel, "前言\n" + (r / eval_md_rel).read_text(encoding="utf-8")
                ),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-head-field-order",
            lambda: mutate_case(
                "eval-md-head-field-order",
                edit=lambda r: _edit(
                    r / eval_md_rel,
                    f"report_type: evaluation\nreport_version: {REPORT_TEMPLATE_VERSION}\n",
                    f"report_version: {REPORT_TEMPLATE_VERSION}\nreport_type: evaluation\n",
                ),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-missing-h1",
            lambda: mutate_case(
                "eval-md-missing-h1",
                edit=lambda r: _edit(r / eval_md_rel, f"{REPORT_TITLE}\n", ""),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-wrong-h1",
            lambda: mutate_case(
                "eval-md-wrong-h1",
                edit=lambda r: _edit(r / eval_md_rel, REPORT_TITLE, "# 评价报告"),
                expect_file="eval-0001/evaluation.md",
            ),
        )
        record_case(
            "eval-md-wrong-section-heading",
            lambda: mutate_case(
                "eval-md-wrong-section-heading",
                edit=lambda r: _edit(r / eval_md_rel, "## 3. 需要处理的问题", "## 3. 问题列表"),
                expect_file="eval-0001/evaluation.md",
            ),
        )

        def check_eval_md_each_heading_required() -> None:
            for index, heading in enumerate(REPORT_HEADINGS, start=1):
                name = f"eval-md-missing-heading-{index}"
                run_dir = _fresh(base, cases_root, name)
                _edit(run_dir / eval_md_rel, f"{heading}\n", "")
                findings = _check_findings(run_dir, name)
                _assert_finding(findings, context=name, file_needle="eval-0001/evaluation.md")

        record_case("eval-md-all-eight-headings-required", check_eval_md_each_heading_required)

        # --- hd-NNNN.md template --------------------------------------------
        hd_md_rel = Path("evaluations") / "eval-0002" / "human-decisions" / "hd-0001.md"
        record_case(
            "hd-md-missing-title",
            lambda: mutate_case(
                "hd-md-missing-title",
                edit=lambda r: _edit(r / hd_md_rel, f"{HD_TITLE}\n", ""),
                expect_file="hd-0001.md",
            ),
        )
        record_case(
            "hd-md-wrong-title",
            lambda: mutate_case(
                "hd-md-wrong-title",
                edit=lambda r: _edit(r / hd_md_rel, HD_TITLE, "# 人工决定"),
                expect_file="hd-0001.md",
            ),
        )
        record_case(
            "hd-md-wrong-section-heading",
            lambda: mutate_case(
                "hd-md-wrong-section-heading",
                edit=lambda r: _edit(r / hd_md_rel, "## 理由", "## 理由说明"),
                expect_file="hd-0001.md",
            ),
        )

        def check_hd_each_heading_required() -> None:
            for index, heading in enumerate(HD_HEADINGS, start=1):
                name = f"hd-md-missing-heading-{index}"
                run_dir = _fresh(base, cases_root, name)
                _edit(run_dir / hd_md_rel, f"{heading}\n", "")
                findings = _check_findings(run_dir, name)
                _assert_finding(findings, context=name, file_needle="hd-0001.md")

        record_case("hd-md-all-five-headings-required", check_hd_each_heading_required)

        # --- artifacts regression -------------------------------------------
        record_case(
            "artifacts-unknown-file-detected-with-eval",
            lambda: mutate_case(
                "artifacts-unknown-file-detected-with-eval",
                edit=lambda r: _write(r / "artifacts" / "rogue.txt", "bad\n"),
                expect_file="artifacts/rogue.txt",
            ),
        )
        record_case(
            "artifacts-frontmatter-still-validated-with-eval",
            lambda: mutate_case(
                "artifacts-frontmatter-still-validated-with-eval",
                edit=lambda r: _edit(r / "artifacts" / "proposal.md", "## ROI\n", ""),
                expect_file="artifacts/proposal.md",
            ),
        )
        record_case(
            "artifacts-unknown-file-detected-only-artifacts",
            lambda: mutate_case(
                "artifacts-unknown-file-detected-only-artifacts",
                edit=lambda r: (
                    shutil.rmtree(r / "targets"),
                    shutil.rmtree(r / "evaluations"),
                    shutil.rmtree(r / "acceptances"),
                    _write(r / "artifacts" / "rogue.txt", "bad\n"),
                ),
                expect_file="artifacts/rogue.txt",
            ),
        )

        # --- missing / malformed roots --------------------------------------
        record_case("missing-run-dir-clean", lambda: _check_missing_run(temp_root))
        record_case(
            "missing-artifacts-dir-clean",
            lambda: _check_missing_artifacts(temp_root),
        )
        record_case("artifacts-is-file-clean", lambda: _check_artifacts_is_file(temp_root))

    if failed:
        print(
            f"FAIL #56 {len(failed)} 项检查失败，{passed} 项通过：{', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    print(f"PASS #56 全部 {passed} 项检查通过")
    return 0


def _clean_exception_check(
    run_dir: Path, context: str, accepted: tuple[type[BaseException], ...]
) -> None:
    try:
        result = check_schema(run_dir)
    except accepted:
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"{context}: 抛出非预期异常 {type(exc).__name__}: {exc}") from exc
    findings = _validate_findings(result, context)
    if not findings:
        raise AssertionError(f"{context}: 应产生 finding 或干净异常，实际为 []")


def _check_missing_run(temp_root: Path) -> None:
    missing = temp_root / "does-not-exist-56"
    _clean_exception_check(
        missing, "missing-run-dir", (FileNotFoundError, NotADirectoryError, ValueError, OSError)
    )


def _check_missing_artifacts(temp_root: Path) -> None:
    run_dir = temp_root / "missing-artifacts-56"
    run_dir.mkdir()
    _clean_exception_check(
        run_dir,
        "missing-artifacts-dir",
        (FileNotFoundError, NotADirectoryError, ValueError, OSError),
    )


def _check_artifacts_is_file(temp_root: Path) -> None:
    run_dir = temp_root / "artifacts-is-file-56"
    run_dir.mkdir()
    _write(run_dir / "artifacts", "not a directory\n")
    _clean_exception_check(
        run_dir,
        "artifacts-is-file",
        (FileNotFoundError, NotADirectoryError, ValueError, OSError),
    )


if __name__ == "__main__":
    raise SystemExit(main())
