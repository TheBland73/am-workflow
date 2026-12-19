#!/usr/bin/env python3
"""#44b 验收：evaluation-runner（D-098 非实现方独立编写）。

仅经包根公开 API ``se.evaluation``（stdlib 之外不导入其它模块，尤其不导入
``se.evaluation._internal``）与离线自定义 dispatch 回调校验 spec-evaluation
§3、§4.1–4.13、§5、§7.3、§10.1–10.4、§11.1 E01–E20 以及 CONTRACT §5/#44b：

- 公开导出 ``freeze_goal_snapshot`` / ``freeze_proposal_snapshot`` /
  ``load_goal_snapshot`` / ``resolve_accepted_proposal`` / ``EvaluationRunner``；
- 首轮通过：三席独立顺序、同轮互不可见、冻结文件/哈希绑定、报告头与八节、
  自动接受记录、幂等重跑；
- 返工再通过：R7→revision-request→pm author→新快照→原席位复核 resolved→R4；
- 人工路径：owner_decision R2、无进展 R5、预算耗尽 R6、E15 等待保持、
  人工 request_revision 追加预算 E14；
- 技术失败与重试：ok=False、非法评审（schema/锚点/哈希/身份/轮次/计划/E12）、
  作者响应非法、gate 暂停后续跑复用；runner 不写 state/events；
- 不可变性与 E16：freeze/runner 冲突不覆盖、resolve_accepted_proposal 的
  最新修订/哈希/目标一致性校验；
- 幂等/E17、哈希绑定/E16、E18 闭集结果（仅 PASS/NEEDS_HUMAN/FAIL_CONTRACT/PAUSED，
  自动路径永不 terminate，needs_human 不产生接受记录）。

基线未实现时缺少公开导出会被转成 ``AssertionError("#44b 未实现：se.evaluation
缺少公开导出：...")``（退出码 1），不泄漏 AttributeError。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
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
    raise AssertionError(f"#44b 未实现：se.evaluation 缺少公开导出：（导入失败：{exc}）") from None

REQUIRED_EXPORTS = (
    "freeze_goal_snapshot",
    "freeze_proposal_snapshot",
    "load_goal_snapshot",
    "resolve_accepted_proposal",
    "EvaluationRunner",
)
SEATS = ("requirement", "feasibility", "delivery")
CYCLE_ID = "ecycle-0001"
SEAT_LABELS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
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
HUMAN_SECTION4_MARKERS = (
    "1. **要决定什么。**",
    "2. **为什么需要人决定。**",
    "3. **可选处理。**",
    "4. **自动评价已经确定的结论。**",
    "5. **如果接受风险，要留下什么条件。**",
)
ALLOWED_RUN_RETURNS = {"PASS", "NEEDS_HUMAN", "FAIL_CONTRACT", "PAUSED"}
OBSERVED_RUN_RETURNS: set[str] = set()
OBSERVED_DECISION_OUTCOMES: set[str] = set()
OBSERVED_REVIEW_TICKETS: list[tuple[str, dict[str, Any]]] = []

# 唯一标记：这些字符串只出现在对应席位的 finding claim 中，用于同轮独立性断言。
FEAS_CLAIM = "【独有发现-可行性-乙】技术路线缺少离线冲突验证步骤"
FEAS_CLAIM_2 = "【独有发现-可行性-乙二】第二处仍缺少回滚演练步骤"
DEL_CLAIM = "【独有发现-交付-丙】交付验证缺少离线验收清单"
DEL_CLAIM_2 = "【独有发现-交付-丙二】交付验证缺少回滚验证步骤"
DEL_CLAIM_3 = "【独有发现-交付-丙三】交付验证缺少演练记录"
ADV_CLAIM = "【独有建议-交付-丁】建议补充离线同步的指标观测项（仅建议）"
OWNER_CLAIM = "【独有人工取舍-需求-戊】离线冲突策略需由人选择"


def _ok(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(f"#44b {message}")


def _require_api(api: Any) -> None:
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(api, name)]
    if missing:
        raise AssertionError("#44b 未实现：se.evaluation 缺少公开导出：" + ", ".join(missing))
    _ok(getattr(api, "__name__", None) == "se.evaluation", "导入对象必须是包根 se.evaluation")
    for name in REQUIRED_EXPORTS:
        _ok(callable(getattr(api, name)), f"se.evaluation.{name} 不可调用")
    all_names = getattr(api, "__all__", None)
    _ok(isinstance(all_names, (list, tuple)), "se.evaluation 必须显式定义 __all__")
    missing_public = [name for name in REQUIRED_EXPORTS if name not in all_names]
    if missing_public:
        raise AssertionError(
            "#44b 未实现：se.evaluation 缺少公开导出（__all__）：" + ", ".join(missing_public)
        )


def _text_hash(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _version(value: Any) -> str:
    return _canonical_hash(value).split(":", 1)[1][:8]


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json_bytes(value))


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _capture_tree(run_dir: Path, *, include_artifacts: bool = True) -> dict[str, str]:
    if not run_dir.exists():
        return {}
    result: dict[str, str] = {}
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(run_dir).as_posix()
        if not include_artifacts and rel.startswith("artifacts/"):
            continue
        result[rel] = _sha256_file(path)
    return result


def _assert_unchanged(run_dir: Path, captured: Mapping[str, str], label: str) -> None:
    current = _capture_tree(run_dir)
    for rel, digest in captured.items():
        _ok(rel in current, f"{label}：已保存文件丢失：{rel}")
        _ok(
            current[rel] == digest,
            f"{label}：已冻结/已保存文件被覆盖或改写：{rel}",
        )


def _expect_contract_error(api: Any, func: Any, label: str) -> Exception:
    try:
        func()
    except (api.EvaluationContractError, api.ImmutabilityError) as exc:
        return exc
    except Exception as exc:  # noqa: BLE001 - verify needs to report wrong exception type
        raise AssertionError(
            f"#44b {label}：期望 EvaluationContractError/ImmutabilityError，"
            f"实际 {type(exc).__name__}: {exc}"
        ) from None
    raise AssertionError(
        f"#44b {label}：期望 raise EvaluationContractError/ImmutabilityError，但未抛错"
    )


def _goal_payload(idea: str = "离线同步工具评估") -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.goal.v1",
        "goal_id": "goal-0001",
        "idea": idea,
        "confirmed_goals": [
            {"id": "G-01", "statement": "支持多端离线修改并在恢复网络后一致同步"},
        ],
        "scope": {
            "in": ["离线队列与冲突判定", "同步恢复后的状态核对"],
            "out": ["在线协同编辑"],
        },
        "constraints": [{"id": "CON-01", "statement": "不得丢失用户离线修改"}],
        "decision_criteria": [{"id": "DC-01", "statement": "可验证地避免静默覆盖"}],
        "acceptance_expectations": [{"id": "AE-01", "statement": "离线冲突可复现并有明确处置"}],
        "clarifications": [],
        "open_questions": [],
    }


def _proposal_text(revision_no: int) -> str:
    ver = f"{revision_no:02d}" * 4
    return (
        "---\n"
        "doc_id: proposal\n"
        "type: proposal\n"
        "doc_status: draft\n"
        f"version: {ver}\n"
        "depends_on: [discussion@00000000]\n"
        "author_role: pm\n"
        "created_at: 2026-01-01T00:00:00Z\n"
        "---\n"
        "\n"
        f"# 离线同步建设方案（修订 r{revision_no}）\n"
        "\n"
        "## Context\n"
        "\n"
        f"离线同步工具用于解决多端数据不一致问题（修订 r{revision_no}）。\n"
        "\n"
        "## Proposed Solution\n"
        "\n"
        f"采用可追溯的离线队列与冲突判定流程（修订 r{revision_no}）。\n"
        "\n"
        "## ROI\n"
        "\n"
        f"预计降低数据冲突率并节省人工核对成本（修订 r{revision_no}）。\n"
        "\n"
        "## 决策依据\n"
        "\n"
        f"依据目标 DC-01 与约束 CON-01 选择该方案（修订 r{revision_no}）。\n"
    )


def _new_run_dir(
    root: Path,
    name: str = "run",
    *,
    goal: dict[str, Any] | None = None,
    proposal_text: str | None = None,
) -> Path:
    run_dir = root / name
    run_dir.mkdir(parents=True, exist_ok=True)
    if goal is not None:
        _write_json(run_dir / "targets" / "goal.json", goal)
    if proposal_text is not None:
        artifacts = run_dir / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "proposal.md").write_text(proposal_text, encoding="utf-8")
    return run_dir


def _revision_no(proposal_revision_id: str) -> int:
    match = re.fullmatch(r"proposal-\d{4}-r([1-9]\d*)", str(proposal_revision_id))
    _ok(match is not None, f"非法 proposal_revision_id：{proposal_revision_id!r}")
    assert match is not None
    return int(match.group(1))


def _make_finding(
    api: Any,
    evaluation_id: str,
    seat: str,
    *,
    revision_id: str,
    seq: int,
    claim: str,
    severity: str = "blocking",
    kind: str = "fixable",
    category: str = "verification_gap",
    required_change: str = "请补充相应内容并给出可复核证据",
    anchor: str = "## Proposed Solution",
    quote: str = "方案中的原句",
    missing_material: str = "",
    affected_goal_or_rule: str = "DC-01",
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if severity == "blocking" and category.startswith("missing_") and not missing_material:
        missing_material = "缺少必要的验证材料"
    finding = {
        "id": f"{evaluation_id}/{seat}/F{seq:02d}",
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": revision_id,
            "anchor": anchor,
            "quote": quote,
        },
        "claim": claim,
        "evidence": evidence
        or [
            {
                "source": "proposal",
                "ref": f"{revision_id}#Proposed Solution",
                "quote": "方案中的原句",
            }
        ],
        "rationale": f"依据目标 DC-01 与当前方案内容：{claim}",
        "missing_material": missing_material,
        "required_change": required_change,
        "affected_goal_or_rule": affected_goal_or_rule,
        "status": "open",
    }
    api.validate_record("finding", finding)
    return finding


def _prior_entry(
    finding: Mapping[str, Any],
    resolution: str,
    *,
    revision_id: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    revision = revision_id or finding["target"]["revision"]
    if resolution == "unresolved":
        default_reason = "原评审仍认为该阻断项未解决"
        quote = "当前修订仍未给出可复核的处理"
    else:
        default_reason = "原评审经复核确认该问题已关闭"
        quote = "修订后的方案已经补充并给出可复核内容"
    return {
        "finding_id": finding["id"],
        "resolution": resolution,
        "reason": reason or default_reason,
        "evidence": [
            {
                "source": "proposal",
                "ref": f"{revision}#Proposed Solution",
                "quote": quote,
            }
        ],
    }


def _build_review(
    api: Any,
    ticket: Mapping[str, Any],
    *,
    findings_specs: list[dict[str, Any]] | None = None,
    resolution_by_id: Mapping[str, str] | None = None,
    prior_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    evaluation_id = str(ticket["evaluation_id"])
    seat = str(ticket["evaluation_seat"])
    round_no = int(ticket["round_no"])
    target = {
        "proposal_revision_id": ticket["target"]["proposal_revision_id"],
        "content_hash": ticket["target"]["content_hash"],
    }
    plan_ref = {
        "plan_id": ticket["plan_ref"]["plan_id"],
        "content_hash": ticket["plan_ref"]["content_hash"],
    }
    findings = [
        _make_finding(
            api,
            evaluation_id,
            seat,
            revision_id=target["proposal_revision_id"],
            **spec,
        )
        for spec in (findings_specs or [])
    ]
    if prior_entries is not None:
        prior = copy.deepcopy(prior_entries)
    else:
        resolutions = dict(resolution_by_id or {})
        prior = []
        for finding in ticket.get("prior_blocking_findings", []):
            _ok(
                finding.get("seat") == seat,
                f"ticket prior_blocking_findings 含非本席 finding：{finding.get('id')}",
            )
            resolution = resolutions.get(finding["id"], "resolved")
            prior.append(
                _prior_entry(finding, resolution, revision_id=target["proposal_revision_id"])
            )
    review = {
        "schema_version": api.SCHEMA_VERSIONS["review"],
        "review_id": f"{evaluation_id}/{seat}/R{round_no}",
        "evaluation_id": evaluation_id,
        "cycle_id": ticket["cycle_id"],
        "round_no": round_no,
        "seat": seat,
        "target": target,
        "plan_ref": plan_ref,
        "status": "complete",
        "findings": findings,
        "prior_finding_reviews": prior,
        "notes": [],
    }
    api.validate_record("review", review)
    return review


def _review_result(api: Any, ticket: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]:
    return {"ok": True, "payload": _build_review(api, ticket, **kwargs)}


def _author_result(
    api: Any,
    ticket: Mapping[str, Any],
    *,
    finding_ids: list[str],
    human_decision_id: str | None = None,
    proposal_text: str | None = None,
    action: str = "fixed",
    mutate_response: Any = None,
) -> dict[str, Any]:
    new_revision_id = str(ticket["proposal_revision_id"])
    rev_no = _revision_no(new_revision_id)
    text = proposal_text if proposal_text is not None else _proposal_text(rev_no)
    items = [
        {
            "finding_id": fid,
            "action": action,
            "statement": f"已针对 {fid} 完成修订并给出可复核证据",
            "evidence": [
                {
                    "source": "proposal",
                    "ref": f"{new_revision_id}#Proposed Solution",
                    "quote": "修订后的方案已回应修改要求",
                }
            ],
            "change_location": "## Proposed Solution",
        }
        for fid in finding_ids
    ]
    response = {
        "schema_version": api.SCHEMA_VERSIONS["author_response"],
        "evaluation_id": ticket["evaluation_id"],
        "cycle_id": ticket["cycle_id"],
        "round_no": ticket["round_no"],
        "proposal_revision_id": new_revision_id,
        "human_decision_id": human_decision_id,
        "items": items,
    }
    api.validate_record("author_response", response)
    if mutate_response is not None:
        response = mutate_response(copy.deepcopy(response))
    return {"ok": True, "payload": {"proposal_content": text, "author_response": response}}


def _ticket_label(ticket: Mapping[str, Any]) -> str:
    if ticket.get("response_kind") == "evaluation_revision":
        return (
            f"author:{ticket.get('evaluation_id')}:R{ticket.get('round_no')}"
            f"->{ticket.get('proposal_revision_id')}"
        )
    return (
        f"review:{ticket.get('evaluation_id')}:{ticket.get('evaluation_seat')}"
        f":R{ticket.get('round_no')}"
    )


class Dispatcher:
    """离线 dispatch 回调：记录全部票/标签/返回，并可在指定票前抓取文件树快照。"""

    def __init__(self, handler: Any, *, before_call: Any = None) -> None:
        self.handler = handler
        self.before_call = before_call
        self.tickets: list[dict[str, Any]] = []
        self.labels: list[str] = []
        self.results: list[Any] = []
        self.captures: dict[str, dict[str, str]] = {}

    def __call__(self, ticket: Mapping[str, Any]) -> Any:
        snapshot = copy.deepcopy(dict(ticket))
        self.tickets.append(snapshot)
        label = _ticket_label(snapshot)
        self.labels.append(label)
        if (
            snapshot.get("response_kind") == "evaluation_review"
            or snapshot.get("role") == "evaluator"
        ):
            OBSERVED_REVIEW_TICKETS.append((label, snapshot))
        if self.before_call is not None:
            self.before_call(snapshot, self)
        result = self.handler(snapshot, len(self.tickets) - 1)
        self.results.append(copy.deepcopy(result))
        return result


def _assert_input_hash(ticket: Mapping[str, Any], context: str) -> None:
    raw = ticket.get("input_hash")
    _ok(
        isinstance(raw, str) and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", raw) is not None,
        f"{context}: input_hash 缺失或格式非法：{raw!r}",
    )
    body = {key: value for key, value in ticket.items() if key != "input_hash"}
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    _ok(
        raw in (digest, f"sha256:{digest}"),
        f"{context}: input_hash 不是 canonical JSON(ticket without input_hash) 的 sha256；"
        f"期望 {digest} 或 sha256:{digest}，实际 {raw!r}",
    )


def _assert_common_ticket_fields(ticket: Mapping[str, Any], context: str) -> None:
    for key in (
        "id",
        "task_id",
        "attempt_no",
        "node_id",
        "kind",
        "role",
        "executor",
        "status",
        "input_hash",
        "evidence",
        "system",
        "prompt",
        "schema",
    ):
        _ok(key in ticket, f"{context}: ticket 缺少字段 {key}")
    _ok(ticket.get("node_id") == "N_evaluation", f"{context}: node_id 应为 N_evaluation")
    _ok(ticket.get("kind") == "doc", f"{context}: kind 应为 doc")
    _ok(ticket.get("executor") == "direct", f"{context}: executor 应为 direct")
    _ok(ticket.get("status") == "QUEUED", f"{context}: ticket 初始 status 应为 QUEUED")
    _assert_input_hash(ticket, context)


def _assert_review_prompt_binds_target_hash(ticket: Mapping[str, Any], context: str) -> None:
    """模型实际收到的评审 prompt 必须绑定目标方案修订的 exact content_hash。"""
    target = ticket.get("target")
    _ok(isinstance(target, Mapping), f"{context}: target 必须是对象")
    target_hash = target.get("content_hash")
    _ok(
        isinstance(target_hash, str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", target_hash) is not None,
        f"{context}: target.content_hash 必须为 sha256:<64hex>，实际 {target_hash!r}",
    )
    request = ticket.get("request")
    _ok(isinstance(request, Mapping), f"{context}: request 必须是对象")
    proposal = request.get("proposal")
    _ok(isinstance(proposal, Mapping), f"{context}: request.proposal 必须是对象")
    _ok(
        proposal.get("revision_id") == target.get("proposal_revision_id"),
        f"{context}: request.proposal.revision_id 与 target.proposal_revision_id 不一致",
    )
    _ok(
        proposal.get("content_hash") == target_hash,
        f"{context}: request.proposal.content_hash 与 target.content_hash 不一致",
    )
    full_text = proposal.get("full_text")
    _ok(isinstance(full_text, str), f"{context}: request.proposal.full_text 必须是字符串")
    _ok(
        _text_hash(full_text) == target_hash,
        f"{context}: target.content_hash 必须等于当前方案修订全文的 sha256",
    )
    prompt = ticket.get("prompt")
    _ok(
        isinstance(prompt, str) and target_hash in prompt,
        f"{context}: 模型评审 prompt 未包含目标方案 content_hash {target_hash}",
    )


def _assert_review_ticket(
    api: Any,
    ticket: Mapping[str, Any],
    *,
    eval_id: str,
    round_no: int,
    seat: str,
    revision_id: str,
    proposal_hash: str,
    plan: Mapping[str, Any],
    task_id: str = "P-EVALUATION",
    attempt_no: int = 1,
) -> None:
    context = f"评审票 {eval_id}/{seat}/R{round_no} a{attempt_no}"
    _assert_common_ticket_fields(ticket, context)
    _ok(ticket.get("response_kind") == "evaluation_review", f"{context}: response_kind 错误")
    _ok(ticket.get("role") == "evaluator", f"{context}: role 应为 evaluator")
    try_no = ticket.get("technical_try", ticket.get("try_no"))
    _ok(try_no == 1, f"{context}: 首次技术尝试 technical_try/try_no 应为 1，实际 {try_no!r}")
    _ok(
        ticket.get("id") == f"{task_id}-a{attempt_no}-{eval_id}-{seat}-try1",
        f"{context}: ticket id 不符：{ticket.get('id')!r}",
    )
    _ok(ticket.get("task_id") == task_id, f"{context}: task_id 不符")
    _ok(ticket.get("attempt_no") == attempt_no, f"{context}: attempt_no 不符")
    _ok(ticket.get("evaluation_id") == eval_id, f"{context}: evaluation_id 不符")
    _ok(ticket.get("cycle_id") == CYCLE_ID, f"{context}: cycle_id 不符")
    _ok(ticket.get("round_no") == round_no, f"{context}: round_no 不符")
    _ok(ticket.get("evaluation_seat") == seat, f"{context}: evaluation_seat 不符")
    _ok(
        ticket.get("target")
        == {"proposal_revision_id": revision_id, "content_hash": proposal_hash},
        f"{context}: target 绑定不符：{ticket.get('target')!r}",
    )
    plan_ref = ticket.get("plan_ref")
    _ok(isinstance(plan_ref, Mapping), f"{context}: plan_ref 必须是对象")
    _ok(plan_ref.get("plan_id") == plan["plan_id"], f"{context}: plan_ref.plan_id 不符")
    _ok(
        plan_ref.get("content_hash") == _canonical_hash(plan),
        f"{context}: plan_ref.content_hash 不符",
    )
    if "policy_version" in plan_ref:
        _ok(plan_ref["policy_version"] == api.POLICY_VERSION, f"{context}: policy_version 不符")
    prior = ticket.get("prior_blocking_findings")
    _ok(isinstance(prior, list), f"{context}: prior_blocking_findings 必须是列表")
    for finding in prior:
        _ok(isinstance(finding, Mapping), f"{context}: prior finding 必须是对象")
        _ok(finding.get("seat") == seat, f"{context}: prior finding 必须属于本席")
        _ok(finding.get("severity") == "blocking", f"{context}: prior finding 必须是 blocking")
        _ok(finding.get("status") == "open", f"{context}: prior finding 必须仍为 open")
    request = ticket.get("request")
    _ok(isinstance(request, Mapping), f"{context}: request 必须是对象")
    api.validate_record("evaluation_request", request)
    _ok(request.get("evaluation_id") == eval_id, f"{context}: ticket.request.evaluation_id 不符")
    _ok(request.get("round_no") == round_no, f"{context}: ticket.request.round_no 不符")
    _ok(
        request.get("proposal", {}).get("revision_id") == revision_id,
        f"{context}: ticket.request.proposal.revision_id 不符",
    )
    _ok(
        request.get("proposal", {}).get("content_hash") == proposal_hash,
        f"{context}: ticket.request.proposal.content_hash 不符",
    )
    _ok(
        ticket.get("system") == api.evaluator_system_prompt(seat),
        f"{context}: system 必须等于 evaluator_system_prompt(seat)",
    )
    _ok(
        isinstance(ticket.get("prompt"), str) and bool(ticket["prompt"].strip()),
        f"{context}: prompt 必须非空",
    )
    _ok(
        ticket.get("schema") == api.REVIEW_OUTPUT_SCHEMA,
        f"{context}: schema 必须为 REVIEW_OUTPUT_SCHEMA",
    )
    _assert_review_prompt_binds_target_hash(ticket, context)


def _assert_author_ticket(
    api: Any,
    ticket: Mapping[str, Any],
    *,
    eval_id: str,
    round_no: int,
    prior_revision_id: str,
    prior_text: str | None = None,
    allowed_prior_texts: tuple[str, ...] | None = None,
    new_revision_id: str,
    expected_finding_ids: list[str],
    task_id: str = "P-EVALUATION",
    attempt_no: int = 1,
    human_decision_id: str | None = None,
    required_changes: tuple[str, ...] = (),
) -> None:
    context = f"作者票 {eval_id}/R{round_no}->{new_revision_id}"
    allowed_texts = (
        allowed_prior_texts
        if allowed_prior_texts is not None
        else ((prior_text,) if prior_text is not None else ())
    )
    _assert_common_ticket_fields(ticket, context)
    _ok(ticket.get("response_kind") == "evaluation_revision", f"{context}: response_kind 错误")
    _ok(ticket.get("role") == "pm", f"{context}: role 应为 pm")
    new_no = _revision_no(new_revision_id)
    _ok(
        ticket.get("id") == f"{task_id}-a{attempt_no}-{eval_id}-author-r{new_no}",
        f"{context}: ticket id 不符：{ticket.get('id')!r}",
    )
    _ok(ticket.get("task_id") == task_id, f"{context}: task_id 不符")
    _ok(ticket.get("attempt_no") == attempt_no, f"{context}: attempt_no 不符")
    _ok(ticket.get("evaluation_id") == eval_id, f"{context}: evaluation_id 不符")
    _ok(ticket.get("cycle_id") == CYCLE_ID, f"{context}: cycle_id 不符")
    _ok(ticket.get("round_no") == round_no, f"{context}: round_no 不符")
    _ok(
        ticket.get("proposal_revision_id") == new_revision_id,
        f"{context}: proposal_revision_id 不符",
    )
    _ok(
        ticket.get("prior_proposal") in allowed_texts,
        f"{context}: prior_proposal 不属于允许的当前方案文本",
    )
    _ok(ticket.get("schema") == api.REVISION_AUTHOR_OUTPUT_SCHEMA, f"{context}: schema 不符")
    _ok(
        isinstance(ticket.get("system"), str) and bool(ticket["system"].strip()),
        f"{context}: system 必须非空",
    )
    _ok(
        isinstance(ticket.get("prompt"), str) and bool(ticket["prompt"].strip()),
        f"{context}: prompt 必须非空",
    )
    target = ticket.get("target")
    _ok(isinstance(target, Mapping), f"{context}: 缺少 target 父修订信息")
    _ok(
        prior_revision_id in json.dumps(target, ensure_ascii=False),
        f"{context}: target 必须包含父修订 {prior_revision_id!r}：{target!r}",
    )
    prompt = str(ticket["prompt"])
    _ok(
        any(text in prompt for text in allowed_texts),
        f"{context}: prompt 必须包含当前方案全文",
    )
    _ok(
        "proposal_content" in prompt and "author_response" in prompt,
        f"{context}: prompt 缺少输出 JSON 形状说明",
    )
    for fid in expected_finding_ids:
        _ok(fid in prompt, f"{context}: prompt 必须包含要回应的 finding_id {fid}")
    if human_decision_id is not None:
        _ok(
            human_decision_id in prompt,
            f"{context}: prompt 必须包含人工决定编号 {human_decision_id}",
        )
        for change in required_changes:
            _ok(change in prompt, f"{context}: prompt 必须包含人工要求 {change!r}")
        revision_request = ticket.get("revision_request")
        serialized_req = (
            json.dumps(revision_request, ensure_ascii=False)
            if isinstance(revision_request, Mapping)
            else ""
        )
        has_human_field = (
            ticket.get("human_decision_id") == human_decision_id
            or (
                isinstance(ticket.get("human_decision"), Mapping)
                and ticket["human_decision"].get("human_decision_id") == human_decision_id
            )
            or (
                isinstance(ticket.get("human_decision"), str)
                and human_decision_id in ticket["human_decision"]
            )
            or human_decision_id in serialized_req
            or any(change in serialized_req for change in required_changes)
        )
        _ok(
            has_human_field,
            f"{context}: 作者票必须携带 human_decision_id/human_decision 或人工指令记录",
        )
    else:
        revision_request = ticket.get("revision_request")
        _ok(isinstance(revision_request, Mapping), f"{context}: 缺少 revision_request 记录")
        api.validate_record("revision_request", revision_request)
        item_ids = [item["finding_id"] for item in revision_request["items"]]
        _ok(
            sorted(item_ids) == sorted(expected_finding_ids),
            f"{context}: revision_request items 不符：{item_ids!r} vs {expected_finding_ids!r}",
        )


def _assert_report(api: Any, path: Path, eval_id: str) -> str:
    _ok(path.is_file(), f"缺少评价报告：{path}")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    expected_head = [
        "report_type: evaluation",
        "report_version: se.evaluation.report.v1",
        f"evaluation_id: {eval_id}",
        "",
        "# 多智能体评价报告",
    ]
    _ok(
        lines[:5] == expected_head,
        f"{path} 头部不符合 se.evaluation.report.v1：{lines[:5]!r}",
    )
    headings = [line for line in lines if line.startswith("## ")]
    _ok(
        headings == list(REPORT_HEADINGS),
        f"{path} 二级章节与固定八节不符：{headings!r}",
    )
    return text


def _report_section(text: str, heading: str) -> str:
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        raise AssertionError(f"#44b 报告中缺少章节 {heading}") from None
    collected: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        collected.append(line)
    return "\n".join(collected)


def _assert_report_needs_human(api: Any, path: Path, eval_id: str) -> str:
    text = _assert_report(api, path, eval_id)
    section2 = _report_section(text, "## 2. 自动结论与下一步")
    _ok(
        re.search(r"\|\s*自动结论\s*\|\s*等待人工决定\s*\|", section2) is not None,
        f"{path} 第 2 节自动结论必须写“等待人工决定”",
    )
    section4 = _report_section(text, "## 4. 待人工决定")
    for marker in HUMAN_SECTION4_MARKERS:
        _ok(marker in section4, f"{path} 第 4 节缺少固定待决项：{marker}")
    return text


def _assert_request_bindings(
    api: Any, run_dir: Path, eval_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    eval_dir = run_dir / "evaluations" / eval_id
    plan = _read_json(eval_dir / "plan.json")
    request = _read_json(eval_dir / "request.json")
    snapshot = _read_json(eval_dir / "input-snapshot.json")
    api.validate_record("evaluation_plan", plan)
    api.validate_record("evaluation_request", request)
    api.validate_record("input_snapshot", snapshot)
    goal = _read_json(run_dir / "targets" / "goal.json")
    api.validate_record("goal_snapshot", goal)
    _ok(
        request["goal_snapshot"] == goal,
        f"{eval_id}: request.goal_snapshot 与 targets/goal.json 不一致",
    )
    _ok(
        request["goal_ref"]
        == {
            "goal_id": goal["goal_id"],
            "version": _version(goal),
            "content_hash": _canonical_hash(goal),
            "path": "targets/goal.json",
        },
        f"{eval_id}: request.goal_ref 与 goal 快照哈希/版本不一致",
    )
    _ok(request["plan"] == plan, f"{eval_id}: request.plan 与 plan.json 不一致")
    plan_ref = {
        "plan_id": plan["plan_id"],
        "policy_version": plan["policy_version"],
        "content_hash": _canonical_hash(plan),
    }
    _ok(request["plan_ref"] == plan_ref, f"{eval_id}: request.plan_ref 不符")
    _ok(
        request["plan_ref"]["content_hash"] == api.canonical_hash(plan),
        f"{eval_id}: public canonical_hash(plan) 与记录不一致",
    )
    proposal = request["proposal"]
    _ok(
        proposal["content_hash"] == _text_hash(proposal["full_text"]),
        f"{eval_id}: request proposal.content_hash 不等于 full_text 哈希",
    )
    snapshot_text = (run_dir / proposal["path"]).read_text(encoding="utf-8")
    _ok(
        snapshot_text == proposal["full_text"],
        f"{eval_id}: request.proposal.full_text 与冻结快照不一致",
    )
    _ok(_text_hash(snapshot_text) == proposal["content_hash"], f"{eval_id}: 冻结快照哈希不符")
    _ok(
        request["template_version"] == api.REPORT_TEMPLATE_VERSION
        and request["policy_version"] == api.POLICY_VERSION
        and request["checklist_version"] == api.CHECKLIST_VERSION,
        f"{eval_id}: request 版本常量不符",
    )
    _ok(request["seats"] == list(SEATS), f"{eval_id}: request.seats 不符")
    _ok(request["evaluation_id"] == eval_id, f"{eval_id}: request.evaluation_id 不符")
    _ok(request["cycle_id"] == CYCLE_ID, f"{eval_id}: request.cycle_id 不符")
    _ok(
        snapshot["request_ref"] == f"evaluations/{eval_id}/request.json",
        f"{eval_id}: input-snapshot.request_ref 不符",
    )
    _ok(snapshot["request_hash"] == _canonical_hash(request), f"{eval_id}: request_hash 不符")
    _ok(snapshot["goal_hash"] == request["goal_ref"]["content_hash"], f"{eval_id}: goal_hash 不符")
    _ok(snapshot["plan_hash"] == request["plan_ref"]["content_hash"], f"{eval_id}: plan_hash 不符")
    _ok(
        snapshot["proposal_revision_id"] == proposal["revision_id"],
        f"{eval_id}: input-snapshot.proposal_revision_id 不符",
    )
    _ok(
        snapshot["proposal_hash"] == proposal["content_hash"],
        f"{eval_id}: input-snapshot.proposal_hash 不符",
    )
    _ok(
        snapshot["prior_findings_hash"] == _canonical_hash(request["prior_blocking_findings"]),
        f"{eval_id}: prior_findings_hash 不符",
    )
    expected_ar_hash = (
        None if request["author_response"] is None else _canonical_hash(request["author_response"])
    )
    _ok(
        snapshot["author_response_hash"] == expected_ar_hash,
        f"{eval_id}: author_response_hash 不符",
    )
    body = {key: value for key, value in snapshot.items() if key != "input_hash"}
    _ok(
        snapshot["input_hash"] == _canonical_hash(body),
        f"{eval_id}: input_hash 不等于除 input_hash 外全部字段的 canonical_hash",
    )
    return request, plan, snapshot


def _assert_all_records(api: Any, run_dir: Path) -> None:
    targets = run_dir / "targets"
    proposal_snapshots: dict[int, Path] = {}
    if targets.exists():
        for path in sorted(targets.iterdir()):
            _ok(path.is_file(), f"targets/ 下出现非文件项：{path}")
            if path.name == "goal.json":
                api.validate_record("goal_snapshot", _read_json(path))
                continue
            match = re.fullmatch(r"proposal-(\d{4})-r([1-9]\d*)\.md", path.name)
            _ok(match is not None, f"targets/ 下出现非法文件：{path.name}")
            assert match is not None
            proposal_snapshots[int(match.group(2))] = path
    if proposal_snapshots:
        _ok(
            sorted(proposal_snapshots) == list(range(1, max(proposal_snapshots) + 1)),
            f"方案快照修订号不连续：{sorted(proposal_snapshots)!r}",
        )

    evaluations_dir = run_dir / "evaluations"
    eval_dirs = sorted(evaluations_dir.iterdir()) if evaluations_dir.exists() else []
    for eval_dir in eval_dirs:
        _ok(eval_dir.is_dir(), f"evaluations/ 下出现非目录项：{eval_dir}")
        _ok(
            re.fullmatch(r"eval-\d{4}", eval_dir.name) is not None, f"非法评价目录：{eval_dir.name}"
        )
        eval_id = eval_dir.name
        allowed_top = {
            "plan.json",
            "request.json",
            "input-snapshot.json",
            "decision.json",
            "evaluation.md",
            "revision-request.json",
            "author-response.json",
            "reviews",
            "human-decisions",
        }
        present = {entry.name: entry for entry in eval_dir.iterdir()}
        unknown = sorted(set(present) - allowed_top)
        _ok(not unknown, f"{eval_id}: 出现白名单外文件/目录：{unknown}")
        _ok("plan.json" in present, f"{eval_id}: 缺少 plan.json")
        plan = _read_json(present["plan.json"])
        api.validate_record("evaluation_plan", plan)
        if "request.json" in present:
            _ok("input-snapshot.json" in present, f"{eval_id}: 缺少 input-snapshot.json")
            request, _, _ = _assert_request_bindings(api, run_dir, eval_id)
            reviews_dir = present.get("reviews")
            _ok(reviews_dir is not None and reviews_dir.is_dir(), f"{eval_id}: 缺少 reviews/")
            review_files = sorted(reviews_dir.iterdir())
            _ok(
                all(p.is_file() and p.stem in SEATS and p.suffix == ".json" for p in review_files),
                f"{eval_id}: reviews/ 出现非法文件",
            )
            for review_path in review_files:
                review = _read_json(review_path)
                api.validate_record("review", review)
                api.validate_review_against_request(
                    review, request, request["prior_blocking_findings"]
                )
                _ok(review["seat"] == review_path.stem, f"{eval_id}: review 文件名与 seat 不符")
                _ok(
                    review["target"]
                    == {
                        "proposal_revision_id": request["proposal"]["revision_id"],
                        "content_hash": request["proposal"]["content_hash"],
                    },
                    f"{eval_id}/{review_path.stem}: review.target 与 request 不符",
                )
                _ok(
                    review["plan_ref"]["content_hash"] == _canonical_hash(plan),
                    f"{eval_id}/{review_path.stem}: review.plan_ref 与 plan 不符",
                )
        elif "input-snapshot.json" in present:
            raise AssertionError(f"#44b {eval_id}: 有 input-snapshot.json 但缺少 request.json")
        if "decision.json" in present:
            decision = _read_json(present["decision.json"])
            api.validate_record("decision", decision)
            OBSERVED_DECISION_OUTCOMES.add(decision["outcome"])
            _ok(decision["evaluation_id"] == eval_id, f"{eval_id}: decision.evaluation_id 不符")
            _ok(decision["cycle_id"] == CYCLE_ID, f"{eval_id}: decision.cycle_id 不符")
            if "request.json" in present:
                request = _read_json(present["request.json"])
                _ok(
                    decision["round_no"] == request["round_no"],
                    f"{eval_id}: decision.round_no 不符",
                )
                _ok(
                    decision["target"]
                    == {
                        "proposal_revision_id": request["proposal"]["revision_id"],
                        "content_hash": request["proposal"]["content_hash"],
                    },
                    f"{eval_id}: decision.target 与 request.proposal 不符",
                )
                _ok(
                    decision["budget"]["revisions_used"] == request["revisions_used"],
                    f"{eval_id}: decision.budget.revisions_used 与 request 不符",
                )
            _ok(
                "evaluation.md" in present,
                f"{eval_id}: 存在 decision.json 但缺少 evaluation.md",
            )
        else:
            _ok(
                "evaluation.md" not in present,
                f"{eval_id}: 无 decision.json 却存在 evaluation.md",
            )
        if "evaluation.md" in present:
            _assert_report(api, present["evaluation.md"], eval_id)
        if "revision-request.json" in present:
            revreq = _read_json(present["revision-request.json"])
            api.validate_record("revision_request", revreq)
            _ok(
                revreq["evaluation_id"] == eval_id,
                f"{eval_id}: revision-request.evaluation_id 不符",
            )
        if "author-response.json" in present:
            author_response = _read_json(present["author-response.json"])
            api.validate_record("author_response", author_response)
            _ok(
                author_response["evaluation_id"] == eval_id,
                f"{eval_id}: author-response.evaluation_id 不符",
            )
            _ok(
                (run_dir / "targets" / f"{author_response['proposal_revision_id']}.md").is_file(),
                f"{eval_id}: author-response 指向的新快照不存在",
            )
            if "revision-request.json" in present:
                revreq = _read_json(present["revision-request.json"])
                expected_ids = {item["finding_id"] for item in revreq["items"]}
                actual_ids = {item["finding_id"] for item in author_response["items"]}
                _ok(
                    actual_ids == expected_ids,
                    f"{eval_id}: author-response items {sorted(actual_ids)!r} "
                    f"未覆盖 revision-request {sorted(expected_ids)!r}",
                )
        human_dir = present.get("human-decisions")
        if human_dir is not None:
            _ok(human_dir.is_dir(), f"{eval_id}: human-decisions 必须是目录")
            for hd_path in sorted(human_dir.iterdir()):
                _ok(hd_path.is_file(), f"{eval_id}: human-decisions 下出现非文件项")
                _ok(
                    hd_path.suffix == ".json"
                    and re.fullmatch(r"hd-\d{4}\.json", hd_path.name) is not None,
                    f"{eval_id}: runner 不应创建 hd 报告或非法文件：{hd_path.name}",
                )
                api.validate_record("human_decision", _read_json(hd_path))

    acceptances_dir = run_dir / "acceptances"
    if acceptances_dir.exists():
        for path in sorted(acceptances_dir.iterdir()):
            _ok(path.is_file(), f"acceptances/ 下出现非文件项：{path}")
            _ok(
                re.fullmatch(r"acceptance-\d{4}\.json", path.name) is not None,
                f"acceptances/ 下出现非法文件：{path.name}",
            )
            acceptance = _read_json(path)
            api.validate_record("acceptance_record", acceptance)
            snap = run_dir / acceptance["proposal_path"]
            _ok(snap.is_file(), f"{path.name}: 缺少被接受方案快照 {acceptance['proposal_path']}")
            _ok(
                _text_hash(snap.read_text(encoding="utf-8")) == acceptance["proposal_hash"],
                f"{path.name}: proposal_hash 与快照不符",
            )
            goal = _read_json(run_dir / "targets" / "goal.json")
            api.validate_record("goal_snapshot", goal)
            _ok(
                acceptance["goal_ref"]
                == {
                    "goal_id": goal["goal_id"],
                    "version": _version(goal),
                    "content_hash": _canonical_hash(goal),
                    "path": "targets/goal.json",
                },
                f"{path.name}: goal_ref 与目标快照不符",
            )
            decision_path = run_dir / "evaluations" / acceptance["evaluation_id"] / "decision.json"
            _ok(decision_path.is_file(), f"{path.name}: 对应 decision.json 不存在")
            decision = _read_json(decision_path)
            _ok(
                decision["decision_id"] == acceptance["decision_id"],
                f"{path.name}: decision_id 不符",
            )
            _ok(
                decision["target"]["proposal_revision_id"] == acceptance["proposal_revision_id"]
                and decision["target"]["content_hash"] == acceptance["proposal_hash"],
                f"{path.name}: 接受记录目标与 decision.target 不符",
            )

    artifacts_proposal = run_dir / "artifacts" / "proposal.md"
    if artifacts_proposal.is_file() and proposal_snapshots:
        latest_no = max(proposal_snapshots)
        latest_text = proposal_snapshots[latest_no].read_text(encoding="utf-8")
        _ok(
            _text_hash(artifacts_proposal.read_text(encoding="utf-8")) == _text_hash(latest_text),
            "artifacts/proposal.md 副本必须等于最新冻结快照内容",
        )


def _assert_no_state_or_events(run_dir: Path) -> None:
    _ok(
        not (run_dir / "state.json").exists(),
        "EvaluationRunner 不得写 state.json（由编排器负责）",
    )
    _ok(
        not (run_dir / "events.jsonl").exists(),
        "EvaluationRunner 不得写 events.jsonl（由编排器负责）",
    )


def _run_result(api: Any, runner: Any, label: str) -> str:
    result = runner.run_attempt()
    _ok(
        isinstance(result, str) and result in ALLOWED_RUN_RETURNS,
        f"{label}: run_attempt 返回必须属于闭集，实际 {result!r}",
    )
    OBSERVED_RUN_RETURNS.add(result)
    return result


# === SCENARIOS ===


def _scenario_a_first_round_pass(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-a-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        api.validate_record("goal_snapshot", goal)
        _ok(api.content_hash(r1) == _text_hash(r1), "public content_hash 与独立哈希不一致")
        _ok(api.canonical_hash(goal) == _canonical_hash(goal), "public canonical_hash 不一致")
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        api.validate_record("evaluation_plan", plan)

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            _ok(
                ticket["response_kind"] == "evaluation_review",
                f"A 不应派发非评审票：{ticket.get('response_kind')!r}",
            )
            specs = []
            if ticket["evaluation_seat"] == "delivery":
                specs = [
                    {
                        "seq": 1,
                        "severity": "advisory",
                        "kind": "fixable",
                        "claim": ADV_CLAIM,
                        "category": "suggestion",
                        "required_change": "可考虑补充离线同步指标观测项",
                        "affected_goal_or_rule": "DC-01",
                    }
                ]
            return _review_result(api, ticket, findings_specs=specs)

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-pass",
            task_id="P-EVALUATION",
            attempt_no=1,
        )
        result = _run_result(api, runner, "A 首轮通过")
        _ok(result == "PASS", f"A 首轮通过应返回 PASS，实际 {result!r}")
        _ok(
            dispatch.labels
            == [
                "review:eval-0001:requirement:R1",
                "review:eval-0001:feasibility:R1",
                "review:eval-0001:delivery:R1",
            ],
            f"A 三席调用顺序不符：{dispatch.labels!r}",
        )
        _ok(len(dispatch.tickets) == 3, f"A 应恰有 3 次 dispatch，实际 {len(dispatch.tickets)}")
        for ticket, seat in zip(dispatch.tickets, SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
            )
            _ok(
                ticket["prior_blocking_findings"] == [],
                f"A 首轮 {seat} ticket prior_blocking_findings 应为空",
            )
            _ok(
                ticket["request"].get("prior_blocking_findings") == [],
                f"A 首轮 {seat} request.prior_blocking_findings 应为空",
            )
        # 同轮互不可见：任一席位票 prompt/system 不含其他席位的 finding claim/id 或其他席位 review_id。
        all_claims = {"requirement": [], "feasibility": [], "delivery": [ADV_CLAIM]}
        for ticket, seat in zip(dispatch.tickets, SEATS, strict=True):
            text = str(ticket["prompt"]) + "\n" + str(ticket["system"])
            for other in SEATS:
                if other == seat:
                    continue
                _ok(
                    f"eval-0001/{other}/R1" not in text,
                    f"A {seat} 票不得包含同轮 {other} 的评审编号",
                )
                for claim in all_claims[other]:
                    _ok(claim not in text, f"A {seat} 票不得包含同轮 {other} 的 finding claim")
                _ok(
                    f"eval-0001/{other}/F" not in text,
                    f"A {seat} 票不得包含同轮 {other} 的 finding id",
                )

        # 冻结目标与方案
        goal_file = _read_json(run_dir / "targets" / "goal.json")
        _ok(goal_file == goal, "A targets/goal.json 内容与输入 goal 不一致")
        api.validate_record("goal_snapshot", goal_file)
        _ok(api.load_goal_snapshot(run_dir) == goal_file, "A load_goal_snapshot 返回值不符")
        r1_path = run_dir / "targets" / "proposal-0001-r1.md"
        _ok(r1_path.is_file(), "A 缺少 targets/proposal-0001-r1.md")
        _ok(r1_path.read_text(encoding="utf-8") == r1, "A r1 快照文本与输入 proposal 不一致")
        _ok(_text_hash(r1) == api.content_hash(r1), "A r1 快照 content_hash 不符")
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r1,
            "A artifacts/proposal.md 副本应保留为 r1 内容",
        )
        plan_file = _read_json(run_dir / "evaluations" / "eval-0001" / "plan.json")
        _ok(plan_file == plan, "A eval-0001/plan.json 应等于 default_evaluation_plan(2)")

        request, _, snapshot = _assert_request_bindings(api, run_dir, "eval-0001")
        _ok(request["run_id"] == "run-44b-pass", f"A request.run_id 不符：{request['run_id']!r}")
        _ok(request["round_no"] == 1, "A request.round_no 应为 1")
        _ok(request["revisions_used"] == 0, "A request.revisions_used 应为 0")
        _ok(request["proposal"]["revision_id"] == "proposal-0001-r1", "A request proposal 修订不符")
        _ok(request["proposal"]["revision_no"] == 1, "A request proposal revision_no 不符")
        _ok(request["proposal"]["full_text"] == r1, "A request proposal.full_text 不符")
        _ok(request["prior_blocking_findings"] == [], "A request prior_blocking_findings 应为空")
        _ok(request["author_response"] is None, "A 首轮 request.author_response 应为 None")
        _ok(
            request["discussion_open_questions"] == [],
            "A 首轮 request discussion_open_questions 应为空",
        )
        _ok(request["revision_request_ref"] is None, "A 首轮 revision_request_ref 应为 None")
        _ok(request["author_response_ref"] is None, "A 首轮 author_response_ref 应为 None")
        _ok(snapshot["author_response_hash"] is None, "A 首轮 author_response_hash 应为 None")

        review_map: dict[str, dict[str, Any]] = {}
        for seat, response in zip(SEATS, dispatch.results, strict=True):
            payload = response["payload"]
            saved = _read_json(run_dir / "evaluations" / "eval-0001" / "reviews" / f"{seat}.json")
            _ok(saved == payload, f"A 保存的 {seat} 评审与 dispatch 返回不一致")
            api.validate_record("review", saved)
            api.validate_review_against_request(saved, request, request["prior_blocking_findings"])
            review_map[seat] = saved
        _ok(review_map["requirement"]["findings"] == [], "A 需求席位应无 finding")
        _ok(review_map["feasibility"]["findings"] == [], "A 可行性席位应无 finding")
        _ok(
            [f["id"] for f in review_map["delivery"]["findings"]] == ["eval-0001/delivery/F01"],
            "A 交付席位应保留 advisory finding",
        )

        decision = _read_json(run_dir / "evaluations" / "eval-0001" / "decision.json")
        api.validate_record("decision", decision)
        _ok(decision["decision_id"] == "evaldec-0001", "A decision_id 不符")
        _ok(
            decision["evaluation_id"] == "eval-0001" and decision["round_no"] == 1,
            "A decision 身份不符",
        )
        _ok(decision["outcome"] == "pass", f"A outcome 应为 pass，实际 {decision['outcome']!r}")
        _ok(decision["rule_id"] == "R4", f"A rule_id 应为 R4，实际 {decision['rule_id']!r}")
        _ok(decision["reason_codes"] == ["PASS_NO_OPEN_BLOCKING"], "A reason_codes 不符")
        _ok(decision["open_blocking_finding_ids"] == [], "A open_blocking_finding_ids 应为空")
        _ok(
            decision["advisory_finding_ids"] == ["eval-0001/delivery/F01"],
            "A advisory_finding_ids 应保留交付建议项",
        )
        _ok(decision["prior_finding_results"] == [], "A prior_finding_results 应为空")
        _ok(
            decision["budget"]
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"A budget 不符：{decision['budget']!r}",
        )
        _ok(
            decision["next_action"] == {"type": "accept"},
            f"A next_action 不符：{decision['next_action']!r}",
        )
        _ok(
            decision["target"]
            == {"proposal_revision_id": "proposal-0001-r1", "content_hash": _text_hash(r1)},
            "A decision.target 不符",
        )

        report_text = _assert_report(
            api, run_dir / "evaluations" / "eval-0001" / "evaluation.md", "eval-0001"
        )
        _ok("evaldec-0001" in report_text, "A evaluation.md 应包含决定编号")
        _ok("eval-0001/delivery/F01" in report_text, "A evaluation.md 应保留建议项")

        acceptance_files = sorted((run_dir / "acceptances").glob("*.json"))
        _ok(
            [p.name for p in acceptance_files] == ["acceptance-0001.json"],
            f"A 应恰有 acceptance-0001.json，实际 {[p.name for p in acceptance_files]!r}",
        )
        acceptance = _read_json(acceptance_files[0])
        api.validate_record("acceptance_record", acceptance)
        _ok(acceptance["acceptance_id"] == "acceptance-0001", "A acceptance_id 不符")
        _ok(acceptance["cycle_id"] == CYCLE_ID, "A acceptance cycle_id 不符")
        _ok(acceptance["evaluation_id"] == "eval-0001", "A acceptance evaluation_id 不符")
        _ok(acceptance["decision_id"] == "evaldec-0001", "A acceptance decision_id 不符")
        _ok(
            acceptance["human_decision_id"] is None, "A auto acceptance human_decision_id 应为 None"
        )
        _ok(acceptance["acceptance_kind"] == "auto", "A acceptance_kind 应为 auto")
        _ok(
            acceptance["proposal_revision_id"] == "proposal-0001-r1",
            "A acceptance proposal_revision_id 不符",
        )
        _ok(acceptance["proposal_hash"] == _text_hash(r1), "A acceptance proposal_hash 不符")
        _ok(
            acceptance["proposal_path"] == "targets/proposal-0001-r1.md",
            "A acceptance proposal_path 不符",
        )
        _ok(acceptance["goal_ref"] == request["goal_ref"], "A acceptance goal_ref 不符")
        _ok(acceptance["waived_blocking_findings"] == [], "A auto acceptance 不应有豁免项")
        _ok(acceptance["conditions"] == [], "A auto acceptance conditions 应为空")
        _ok(
            acceptance["advisory_findings"]
            == [
                {
                    "finding_id": "eval-0001/delivery/F01",
                    "seat": "delivery",
                    "claim": ADV_CLAIM,
                    "required_change": "可考虑补充离线同步指标观测项",
                }
            ],
            f"A acceptance advisory_findings 不符：{acceptance['advisory_findings']!r}",
        )
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)

        tree_after_pass = _capture_tree(run_dir)
        result2 = _run_result(api, runner, "A 幂等重跑")
        _ok(result2 == "PASS", f"A 幂等重跑应返回 PASS，实际 {result2!r}")
        _ok(
            len(dispatch.tickets) == 3, f"A 幂等重跑不得新增 dispatch，实际 {len(dispatch.tickets)}"
        )
        _ok(
            _capture_tree(run_dir) == tree_after_pass,
            "A 幂等重跑后文件集合/字节发生变化（可能重复写评审/决定/接受记录）",
        )
        _ok(
            sorted(p.name for p in (run_dir / "acceptances").glob("*.json"))
            == ["acceptance-0001.json"],
            "A 幂等重跑不得产生重复接受记录",
        )


def _scenario_b_revise_then_pass(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-b-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        r2 = _proposal_text(2)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        finding_id = "eval-0001/feasibility/F01"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                specs = []
                if ticket["round_no"] == 1 and ticket["evaluation_seat"] == "feasibility":
                    specs = [
                        {
                            "seq": 1,
                            "severity": "blocking",
                            "kind": "fixable",
                            "claim": FEAS_CLAIM,
                            "category": "missing_verification",
                            "missing_material": "缺少离线冲突验证步骤",
                            "required_change": "补充离线冲突验证步骤与恢复场景",
                            "affected_goal_or_rule": "AE-01",
                        }
                    ]
                return _review_result(api, ticket, findings_specs=specs)
            if kind == "evaluation_revision":
                required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                return _author_result(
                    api,
                    ticket,
                    finding_ids=required,
                    proposal_text=r2,
                    human_decision_id=None,
                )
            raise AssertionError(f"#44b B 未知 response_kind：{kind!r}")

        def before_call(ticket: dict[str, Any], dispatcher: Dispatcher) -> None:
            label = _ticket_label(ticket)
            if label in {
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
            }:
                dispatcher.captures[label] = _capture_tree(run_dir, include_artifacts=False)

        dispatch = Dispatcher(handle, before_call=before_call)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-revise",
        )
        result = _run_result(api, runner, "B 返工后通过")
        _ok(result == "PASS", f"B 应返回 PASS，实际 {result!r}")
        expected_labels = [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
            "author:eval-0001:R1->proposal-0001-r2",
            "review:eval-0002:requirement:R2",
            "review:eval-0002:feasibility:R2",
            "review:eval-0002:delivery:R2",
        ]
        _ok(dispatch.labels == expected_labels, f"B dispatch 顺序不符：{dispatch.labels!r}")
        _ok(len(dispatch.tickets) == 7, f"B 应恰有 7 次 dispatch，实际 {len(dispatch.tickets)}")

        # 第一轮三席评审票
        for ticket, seat in zip(dispatch.tickets[:3], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
            )
            _ok(ticket["prior_blocking_findings"] == [], f"B 首轮 {seat} prior 应为空")
        first_feas_review = dispatch.results[1]["payload"]
        first_finding = first_feas_review["findings"][0]
        _ok(first_finding["id"] == finding_id, "B 第一轮 finding id 不符")
        _ok(first_finding["claim"] == FEAS_CLAIM, "B 第一轮 finding claim 不符")

        # 作者修订票
        author_ticket = dispatch.tickets[3]
        _assert_author_ticket(
            api,
            author_ticket,
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            prior_text=r1,
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[finding_id],
            attempt_no=1,
        )

        # 第二轮请求/快照
        request2, plan2, snapshot2 = _assert_request_bindings(api, run_dir, "eval-0002")
        _ok(plan2 == plan, "B eval-0002/plan.json 内容必须与首轮完全相同")
        _ok(_canonical_hash(plan2) == _canonical_hash(plan), "B 两轮 plan canonical 哈希应相同")
        _ok(request2["round_no"] == 2, "B 第二轮 request.round_no 应为 2")
        _ok(
            request2["revisions_used"] == 1,
            f"B 第二轮 revisions_used 应为 1，实际 {request2['revisions_used']!r}",
        )
        _ok(
            request2["proposal"]["revision_id"] == "proposal-0001-r2", "B 第二轮 proposal 应指向 r2"
        )
        _ok(request2["proposal"]["revision_no"] == 2, "B 第二轮 proposal revision_no 应为 2")
        _ok(
            request2["proposal"]["content_hash"] == _text_hash(r2),
            "B 第二轮 proposal hash 应为 r2 hash",
        )
        _ok(request2["proposal"]["full_text"] == r2, "B 第二轮 proposal full_text 应为 r2 原文")
        _ok(
            request2["prior_blocking_findings"] == [first_finding],
            f"B 第二轮 prior_blocking_findings 应为原始 eval-0001 finding：{request2['prior_blocking_findings']!r}",
        )
        author_response = _read_json(run_dir / "evaluations" / "eval-0001" / "author-response.json")
        api.validate_record("author_response", author_response)
        _ok(
            author_response["evaluation_id"] == "eval-0001"
            and author_response["round_no"] == 1
            and author_response["proposal_revision_id"] == "proposal-0001-r2"
            and author_response["human_decision_id"] is None,
            f"B author-response 归属/修订不符：{author_response!r}",
        )
        _ok(
            author_response["items"][0]["finding_id"] == finding_id
            and author_response["items"][0]["action"] == "fixed",
            "B author-response 应逐条 fixed 原 finding",
        )
        _ok(
            request2["author_response"] == author_response,
            "B 第二轮 request.author_response 应等于上一轮 author-response.json",
        )
        _ok(
            snapshot2["author_response_hash"] == _canonical_hash(author_response),
            "B 第二轮 input-snapshot.author_response_hash 不符",
        )
        if request2["author_response_ref"] is not None:
            _ok(
                request2["author_response_ref"] == "evaluations/eval-0001/author-response.json",
                "B 第二轮 author_response_ref 指向不符",
            )
        if request2["revision_request_ref"] is not None:
            _ok(
                request2["revision_request_ref"] == "evaluations/eval-0001/revision-request.json",
                "B 第二轮 revision_request_ref 指向不符",
            )

        # 第二轮三席评审票
        for ticket, seat, response in zip(
            dispatch.tickets[4:7], SEATS, dispatch.results[4:7], strict=True
        ):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0002",
                round_no=2,
                seat=seat,
                revision_id="proposal-0001-r2",
                proposal_hash=_text_hash(r2),
                plan=plan,
            )
            if seat == "feasibility":
                _ok(
                    ticket["prior_blocking_findings"] == [first_finding],
                    "B 第二轮可行性票 prior_blocking_findings 应为原始 finding",
                )
                review = response["payload"]
                _ok(
                    review["prior_finding_reviews"]
                    == [_prior_entry(first_finding, "resolved", revision_id="proposal-0001-r2")],
                    "B 第二轮可行性复核应 resolved 原 finding 且 evidence 合法",
                )
            else:
                _ok(
                    ticket["prior_blocking_findings"] == [],
                    f"B 第二轮 {seat} 票 prior_blocking_findings 应为空",
                )
        # 同轮独立性（第二轮）
        for ticket, seat in zip(dispatch.tickets[4:7], SEATS, strict=True):
            text = str(ticket["prompt"]) + "\n" + str(ticket["system"])
            for other in SEATS:
                if other == seat:
                    continue
                _ok(
                    f"eval-0002/{other}/R2" not in text,
                    f"B 第二轮 {seat} 票不得包含同轮 {other} 的评审编号",
                )
                _ok(
                    f"eval-0002/{other}/F" not in text,
                    f"B 第二轮 {seat} 票不得包含同轮 {other} 的 finding id",
                )

        # eval-0001 记录完整且未被后续轮次覆盖
        request1, _, snapshot1 = _assert_request_bindings(api, run_dir, "eval-0001")
        _ok(
            request1["proposal"]["revision_id"] == "proposal-0001-r1",
            "B 第一轮 request 应仍指向 r1",
        )
        _ok(
            request1["round_no"] == 1 and request1["revisions_used"] == 0,
            "B 第一轮 request 轮次/预算不符",
        )
        _ok(request1["prior_blocking_findings"] == [], "B 第一轮 prior 应为空")
        _ok(request1["author_response"] is None, "B 第一轮 author_response 应为 None")
        _ok(snapshot1["author_response_hash"] is None, "B 第一轮 author_response_hash 应为 None")
        decision1 = _read_json(run_dir / "evaluations" / "eval-0001" / "decision.json")
        api.validate_record("decision", decision1)
        _ok(
            decision1["outcome"] == "revise" and decision1["rule_id"] == "R7",
            "B 第一轮 decision 应为 R7 revise",
        )
        _ok(decision1["reason_codes"] == ["REVISE_BLOCKING_FINDINGS"], "B 第一轮 reason_codes 不符")
        _ok(decision1["open_blocking_finding_ids"] == [finding_id], "B 第一轮 open_blocking 不符")
        _ok(
            decision1["budget"]
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"B 第一轮 budget 不符：{decision1['budget']!r}",
        )
        _ok(
            decision1["next_action"]
            == {
                "type": "revise",
                "revision_request_ref": "evaluations/eval-0001/revision-request.json",
            },
            "B 第一轮 next_action 不符",
        )
        revision_request = _read_json(
            run_dir / "evaluations" / "eval-0001" / "revision-request.json"
        )
        api.validate_record("revision_request", revision_request)
        _ok(revision_request["request_id"] == "revreq-0001", "B revision-request id 不符")
        _ok(
            revision_request["evaluation_id"] == "eval-0001",
            "B revision-request evaluation_id 不符",
        )
        _ok(len(revision_request["items"]) == 1, "B revision-request 应恰有 1 项")
        item = revision_request["items"][0]
        _ok(
            item["finding_id"] == finding_id
            and item["seat"] == "feasibility"
            and item["kind"] == "fixable"
            and item["summary"] == FEAS_CLAIM
            and item["required_change"] == "补充离线冲突验证步骤与恢复场景"
            and item["target"] == first_finding["target"],
            f"B revision-request item 不符：{item!r}",
        )
        _assert_report(api, run_dir / "evaluations" / "eval-0001" / "evaluation.md", "eval-0001")
        _ok(
            (run_dir / "targets" / "proposal-0001-r1.md").read_text(encoding="utf-8") == r1,
            "B r1 快照应保持原内容",
        )
        _ok(
            (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8") == r2,
            "B r2 快照内容不符",
        )
        _ok(
            _text_hash((run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8"))
            == _text_hash(r2),
            "B r2 快照哈希不符",
        )
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r2,
            "B artifacts/proposal.md 应更新为 r2 可读副本",
        )

        # eval-0002 记录与接受
        decision2 = _read_json(run_dir / "evaluations" / "eval-0002" / "decision.json")
        api.validate_record("decision", decision2)
        _ok(decision2["decision_id"] == "evaldec-0002", "B 第二轮 decision_id 不符")
        _ok(decision2["outcome"] == "pass" and decision2["rule_id"] == "R4", "B 第二轮应 R4 pass")
        _ok(decision2["reason_codes"] == ["PASS_NO_OPEN_BLOCKING"], "B 第二轮 reason_codes 不符")
        _ok(decision2["open_blocking_finding_ids"] == [], "B 第二轮 open_blocking 应为空")
        _ok(
            decision2["budget"]
            == {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
            f"B 第二轮 budget 不符：{decision2['budget']!r}",
        )
        _ok(
            decision2["prior_finding_results"]
            == [
                {
                    "finding_id": finding_id,
                    "seat": "feasibility",
                    "resolution": "resolved",
                    "closed": True,
                    "reason": "原评审经复核确认该问题已关闭",
                }
            ],
            f"B 第二轮 prior_finding_results 不符：{decision2['prior_finding_results']!r}",
        )
        _ok(decision2["next_action"] == {"type": "accept"}, "B 第二轮 next_action 不符")
        _assert_report(api, run_dir / "evaluations" / "eval-0002" / "evaluation.md", "eval-0002")
        acceptance_files = sorted((run_dir / "acceptances").glob("*.json"))
        _ok(
            [p.name for p in acceptance_files] == ["acceptance-0001.json"],
            "B 应恰有 acceptance-0001.json",
        )
        acceptance = _read_json(acceptance_files[0])
        api.validate_record("acceptance_record", acceptance)
        _ok(
            acceptance["evaluation_id"] == "eval-0002"
            and acceptance["decision_id"] == "evaldec-0002"
            and acceptance["proposal_revision_id"] == "proposal-0001-r2"
            and acceptance["proposal_hash"] == _text_hash(r2)
            and acceptance["proposal_path"] == "targets/proposal-0001-r2.md"
            and acceptance["acceptance_kind"] == "auto",
            f"B acceptance 指向不符：{acceptance!r}",
        )
        _ok(acceptance["goal_ref"] == request2["goal_ref"], "B acceptance goal_ref 不符")
        # 旧轮次/旧快照文件在第二轮开始后保持字节不变
        for label, captured in dispatch.captures.items():
            _assert_unchanged(run_dir, captured, f"B 捕获@{label}")
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)


def _scenario_c1_owner_decision(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-c1-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            specs = []
            if ticket["evaluation_seat"] == "requirement":
                specs = [
                    {
                        "seq": 1,
                        "severity": "blocking",
                        "kind": "owner_decision",
                        "claim": OWNER_CLAIM,
                        "category": "owner_tradeoff",
                        "required_change": "由产品负责人选择离线冲突策略并记录代价",
                        "affected_goal_or_rule": "DC-01",
                    }
                ]
            return _review_result(api, ticket, findings_specs=specs)

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-owner",
        )
        result = _run_result(api, runner, "C1 owner_decision")
        _ok(result == "NEEDS_HUMAN", f"C1 owner_decision 应返回 NEEDS_HUMAN，实际 {result!r}")
        _ok(
            dispatch.labels
            == [
                "review:eval-0001:requirement:R1",
                "review:eval-0001:feasibility:R1",
                "review:eval-0001:delivery:R1",
            ],
            f"C1 不应有作者调用，实际 dispatch：{dispatch.labels!r}",
        )
        for ticket, seat in zip(dispatch.tickets, SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
            )
        request, _, _ = _assert_request_bindings(api, run_dir, "eval-0001")
        _ok(request["author_response"] is None, "C1 request.author_response 应为 None")
        decision = _read_json(run_dir / "evaluations" / "eval-0001" / "decision.json")
        api.validate_record("decision", decision)
        _ok(decision["outcome"] == "needs_human", "C1 outcome 应为 needs_human")
        _ok(decision["rule_id"] == "R2", "C1 rule_id 应为 R2")
        _ok(decision["reason_codes"] == ["HUMAN_OWNER_DECISION"], "C1 reason_codes 不符")
        _ok(
            decision["open_blocking_finding_ids"] == ["eval-0001/requirement/F01"],
            "C1 open_blocking 应包含 owner_decision finding",
        )
        _ok(
            decision["budget"]
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"C1 budget 不符：{decision['budget']!r}",
        )
        _ok(
            decision["next_action"]
            == {
                "type": "needs_human",
                "evaluation_report_ref": "evaluations/eval-0001/evaluation.md",
            },
            "C1 next_action 不符",
        )
        eval_dir = run_dir / "evaluations" / "eval-0001"
        _assert_report_needs_human(api, eval_dir / "evaluation.md", "eval-0001")
        _ok(
            not (eval_dir / "revision-request.json").exists(),
            "C1 needs_human 不得生成 revision-request.json",
        )
        _ok(
            not (eval_dir / "author-response.json").exists(),
            "C1 needs_human 不得生成 author-response.json",
        )
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            "C1 needs_human 不得生成接受记录",
        )
        human_dir = eval_dir / "human-decisions"
        _ok(
            not human_dir.exists() or not any(human_dir.iterdir()),
            "C1 runner 不得生成 human-decisions 文件/报告",
        )
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)

        tree = _capture_tree(run_dir)
        result2 = _run_result(api, runner, "C1 E15 等待保持")
        _ok(result2 == "NEEDS_HUMAN", f"C1 重复调用应保持 NEEDS_HUMAN，实际 {result2!r}")
        _ok(len(dispatch.tickets) == 3, "C1 等待人工时重跑不得新增 dispatch")
        _ok(_capture_tree(run_dir) == tree, "C1 等待人工时重跑不得改写任何记录")


def _scenario_c2_no_progress(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-c2-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        r2 = _proposal_text(2)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        finding_id = "eval-0001/feasibility/F01"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                specs = []
                if ticket["round_no"] == 1 and ticket["evaluation_seat"] == "feasibility":
                    specs = [
                        {
                            "seq": 1,
                            "severity": "blocking",
                            "kind": "fixable",
                            "claim": FEAS_CLAIM,
                            "category": "missing_verification",
                            "missing_material": "缺少离线冲突验证步骤",
                            "required_change": "补充离线冲突验证步骤与恢复场景",
                        }
                    ]
                resolutions = {}
                if ticket["round_no"] == 2 and ticket["evaluation_seat"] == "feasibility":
                    resolutions = {finding_id: "unresolved"}
                return _review_result(
                    api, ticket, findings_specs=specs, resolution_by_id=resolutions
                )
            if kind == "evaluation_revision":
                required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                return _author_result(api, ticket, finding_ids=required, proposal_text=r2)
            raise AssertionError(f"#44b C2 未知 response_kind：{kind!r}")

        def before_call(ticket: dict[str, Any], dispatcher: Dispatcher) -> None:
            label = _ticket_label(ticket)
            if label in {
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
            }:
                dispatcher.captures[label] = _capture_tree(run_dir, include_artifacts=False)

        dispatch = Dispatcher(handle, before_call=before_call)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-noprogress",
        )
        result = _run_result(api, runner, "C2 无进展")
        _ok(result == "NEEDS_HUMAN", f"C2 无进展应返回 NEEDS_HUMAN，实际 {result!r}")
        expected_labels = [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
            "author:eval-0001:R1->proposal-0001-r2",
            "review:eval-0002:requirement:R2",
            "review:eval-0002:feasibility:R2",
            "review:eval-0002:delivery:R2",
        ]
        _ok(dispatch.labels == expected_labels, f"C2 dispatch 顺序不符：{dispatch.labels!r}")
        _ok(len(dispatch.tickets) == 7, "C2 应恰有 7 次 dispatch（第二轮后不再调用作者）")
        author_ticket = dispatch.tickets[3]
        _assert_author_ticket(
            api,
            author_ticket,
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            prior_text=r1,
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[finding_id],
        )
        for ticket, seat in zip(dispatch.tickets[4:7], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0002",
                round_no=2,
                seat=seat,
                revision_id="proposal-0001-r2",
                proposal_hash=_text_hash(r2),
                plan=plan,
            )
        request2, _, _ = _assert_request_bindings(api, run_dir, "eval-0002")
        _ok(request2["revisions_used"] == 1, "C2 第二轮 revisions_used 应为 1")
        _ok(
            [f["id"] for f in request2["prior_blocking_findings"]] == [finding_id],
            "C2 第二轮 prior_blocking_findings 应包含原 finding",
        )
        author_response = _read_json(run_dir / "evaluations" / "eval-0001" / "author-response.json")
        _ok(request2["author_response"] == author_response, "C2 第二轮 author_response 不符")
        decision2 = _read_json(run_dir / "evaluations" / "eval-0002" / "decision.json")
        api.validate_record("decision", decision2)
        _ok(decision2["outcome"] == "needs_human", "C2 第二轮 outcome 应为 needs_human")
        _ok(
            decision2["rule_id"] == "R5",
            f"C2 第二轮 rule_id 应为 R5，实际 {decision2['rule_id']!r}",
        )
        _ok(decision2["reason_codes"] == ["HUMAN_NO_PROGRESS"], "C2 第二轮 reason_codes 不符")
        _ok(
            decision2["budget"]
            == {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
            f"C2 第二轮 budget 不符（预算仍有剩余）：{decision2['budget']!r}",
        )
        _ok(
            decision2["open_blocking_finding_ids"] == [finding_id],
            "C2 第二轮 open_blocking 应保留原 finding id",
        )
        _ok(
            decision2["prior_finding_results"]
            == [
                {
                    "finding_id": finding_id,
                    "seat": "feasibility",
                    "resolution": "unresolved",
                    "closed": False,
                    "reason": "原评审仍认为该阻断项未解决",
                }
            ],
            f"C2 第二轮 prior_finding_results 不符：{decision2['prior_finding_results']!r}",
        )
        _assert_report_needs_human(
            api, run_dir / "evaluations" / "eval-0002" / "evaluation.md", "eval-0002"
        )
        _ok(
            (run_dir / "evaluations" / "eval-0001" / "decision.json").is_file(),
            "C2 第一轮 decision 应保留",
        )
        _ok(
            (run_dir / "evaluations" / "eval-0001" / "revision-request.json").is_file(),
            "C2 第一轮 revision-request 应保留",
        )
        _ok(
            (run_dir / "evaluations" / "eval-0001" / "evaluation.md").is_file(),
            "C2 第一轮 evaluation.md 应保留",
        )
        _ok(
            not (run_dir / "evaluations" / "eval-0002" / "revision-request.json").exists(),
            "C2 第二轮 needs_human 不应生成 revision-request",
        )
        _ok(
            not (run_dir / "evaluations" / "eval-0002" / "author-response.json").exists(),
            "C2 第二轮 needs_human 不应生成 author-response",
        )
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            "C2 needs_human 不得生成接受记录",
        )
        for label, captured in dispatch.captures.items():
            _assert_unchanged(run_dir, captured, f"C2 捕获@{label}")
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)


def _scenario_c3_budget_exhausted(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-c3-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1, r2, r3 = _proposal_text(1), _proposal_text(2), _proposal_text(3)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        fid1 = "eval-0001/delivery/F01"
        fid2 = "eval-0002/delivery/F02"
        fid3 = "eval-0003/delivery/F03"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                rno = ticket["round_no"]
                seat = ticket["evaluation_seat"]
                specs = []
                resolutions: dict[str, str] = {}
                if seat == "delivery":
                    if rno == 1:
                        specs = [
                            {
                                "seq": 1,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": DEL_CLAIM,
                                "category": "missing_verification",
                                "missing_material": "缺少离线验收清单",
                                "required_change": "补充离线验收清单",
                            }
                        ]
                    elif rno == 2:
                        specs = [
                            {
                                "seq": 2,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": DEL_CLAIM_2,
                                "category": "missing_verification",
                                "missing_material": "缺少回滚验证步骤",
                                "required_change": "补充回滚验证步骤",
                            }
                        ]
                        resolutions = {fid1: "resolved"}
                    elif rno == 3:
                        specs = [
                            {
                                "seq": 3,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": DEL_CLAIM_3,
                                "category": "missing_verification",
                                "missing_material": "缺少演练记录",
                                "required_change": "补充演练记录",
                            }
                        ]
                        resolutions = {fid2: "resolved"}
                return _review_result(
                    api, ticket, findings_specs=specs, resolution_by_id=resolutions
                )
            if kind == "evaluation_revision":
                required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                rev_no = _revision_no(ticket["proposal_revision_id"])
                text = {2: r2, 3: r3}.get(rev_no)
                _ok(text is not None, f"C3 未预期的作者修订号 r{rev_no}")
                return _author_result(api, ticket, finding_ids=required, proposal_text=text)
            raise AssertionError(f"#44b C3 未知 response_kind：{kind!r}")

        def before_call(ticket: dict[str, Any], dispatcher: Dispatcher) -> None:
            label = _ticket_label(ticket)
            if label.startswith("author:") or label.startswith("review:eval-0002:requirement"):
                dispatcher.captures[label] = _capture_tree(run_dir, include_artifacts=False)
            elif label.startswith("review:eval-0003:requirement"):
                dispatcher.captures[label] = _capture_tree(run_dir, include_artifacts=False)

        dispatch = Dispatcher(handle, before_call=before_call)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-budget",
        )
        result = _run_result(api, runner, "C3 预算耗尽")
        _ok(result == "NEEDS_HUMAN", f"C3 预算耗尽应返回 NEEDS_HUMAN，实际 {result!r}")
        expected_labels = [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
            "author:eval-0001:R1->proposal-0001-r2",
            "review:eval-0002:requirement:R2",
            "review:eval-0002:feasibility:R2",
            "review:eval-0002:delivery:R2",
            "author:eval-0002:R2->proposal-0001-r3",
            "review:eval-0003:requirement:R3",
            "review:eval-0003:feasibility:R3",
            "review:eval-0003:delivery:R3",
        ]
        _ok(dispatch.labels == expected_labels, f"C3 dispatch 顺序不符：{dispatch.labels!r}")
        _ok(len(dispatch.tickets) == 11, f"C3 应恰有 11 次 dispatch，实际 {len(dispatch.tickets)}")
        authors = [lbl for lbl in dispatch.labels if lbl.startswith("author:")]
        _ok(len(authors) == 2, f"C3 作者调用应为 r1→r2、r2→r3 共 2 次，实际 {authors!r}")

        for round_no, eval_id, rev_id, rtext, expected_ids, rev_text in (
            (1, "eval-0001", "proposal-0001-r1", r1, [fid1], (2, r2)),
            (2, "eval-0002", "proposal-0001-r2", r2, [fid2], (3, r3)),
        ):
            base = (round_no - 1) * 4
            for ticket, seat in zip(dispatch.tickets[base : base + 3], SEATS, strict=True):
                _assert_review_ticket(
                    api,
                    ticket,
                    eval_id=eval_id,
                    round_no=round_no,
                    seat=seat,
                    revision_id=rev_id,
                    proposal_hash=_text_hash(rtext),
                    plan=plan,
                )
            _assert_author_ticket(
                api,
                dispatch.tickets[base + 3],
                eval_id=eval_id,
                round_no=round_no,
                prior_revision_id=rev_id,
                prior_text=rtext,
                new_revision_id=f"proposal-0001-r{rev_text[0]}",
                expected_finding_ids=expected_ids,
            )
        for ticket, seat in zip(dispatch.tickets[8:11], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0003",
                round_no=3,
                seat=seat,
                revision_id="proposal-0001-r3",
                proposal_hash=_text_hash(r3),
                plan=plan,
            )

        # 三轮 request/plan/snapshot 绑定
        req1, plan1, _ = _assert_request_bindings(api, run_dir, "eval-0001")
        req2, plan2, _ = _assert_request_bindings(api, run_dir, "eval-0002")
        req3, plan3, _ = _assert_request_bindings(api, run_dir, "eval-0003")
        for plan_x in (plan1, plan2, plan3):
            _ok(plan_x == plan, "C3 每一轮 plan.json 必须内容一致")
        _ok(
            len({_canonical_hash(p) for p in (plan1, plan2, plan3)}) == 1,
            "C3 三轮 plan canonical 哈希应完全相同",
        )
        _ok(
            [req["proposal"]["revision_id"] for req in (req1, req2, req3)]
            == ["proposal-0001-r1", "proposal-0001-r2", "proposal-0001-r3"],
            "C3 三轮 request proposal 修订序列不符",
        )
        _ok(
            [req["revisions_used"] for req in (req1, req2, req3)] == [0, 1, 2],
            "C3 三轮 request revisions_used 应为 0/1/2",
        )
        fe1 = _read_json(run_dir / "evaluations" / "eval-0001" / "reviews" / "delivery.json")
        fe2 = _read_json(run_dir / "evaluations" / "eval-0002" / "reviews" / "delivery.json")
        f1 = fe1["findings"][0]
        f2 = fe2["findings"][0]
        _ok(f1["id"] == fid1 and f2["id"] == fid2, "C3 各轮新 finding id 不符")
        _ok(
            [f["id"] for f in req2["prior_blocking_findings"]] == [fid1]
            and req2["author_response"]
            == _read_json(run_dir / "evaluations" / "eval-0001" / "author-response.json"),
            "C3 第二轮 prior/author_response 绑定不符",
        )
        _ok(
            [f["id"] for f in req3["prior_blocking_findings"]] == [fid2]
            and req3["author_response"]
            == _read_json(run_dir / "evaluations" / "eval-0002" / "author-response.json"),
            "C3 第三轮 prior/author_response 绑定不符",
        )

        d1 = _read_json(run_dir / "evaluations" / "eval-0001" / "decision.json")
        d2 = _read_json(run_dir / "evaluations" / "eval-0002" / "decision.json")
        d3 = _read_json(run_dir / "evaluations" / "eval-0003" / "decision.json")
        for d in (d1, d2, d3):
            api.validate_record("decision", d)
        _ok(d1["outcome"] == "revise" and d1["rule_id"] == "R7", "C3 第一轮应 R7 revise")
        _ok(
            d2["outcome"] == "revise" and d2["rule_id"] == "R7",
            "C3 第二轮应有进展且预算未耗尽→R7 revise",
        )
        _ok(
            d2["prior_finding_results"][0]["closed"] is True,
            "C3 第二轮应关闭一条旧阻断（进展）",
        )
        _ok(d3["outcome"] == "needs_human", "C3 第三轮 outcome 应为 needs_human")
        _ok(d3["rule_id"] == "R6", f"C3 第三轮 rule_id 应为 R6，实际 {d3['rule_id']!r}")
        _ok(
            d3["reason_codes"] == ["HUMAN_REVISION_BUDGET_EXHAUSTED"], "C3 第三轮 reason_codes 不符"
        )
        _ok(
            d3["open_blocking_finding_ids"] == [fid3],
            "C3 第三轮 open_blocking 应保留新 finding F03",
        )
        _ok(
            d3["prior_finding_results"][0]
            == {
                "finding_id": fid2,
                "seat": "delivery",
                "resolution": "resolved",
                "closed": True,
                "reason": "原评审经复核确认该问题已关闭",
            },
            f"C3 第三轮 prior_finding_results 不符：{d3['prior_finding_results']!r}",
        )
        _ok(
            d1["budget"] == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2}
            and d2["budget"] == {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1}
            and d3["budget"] == {"max_revisions": 2, "revisions_used": 2, "revisions_remaining": 0},
            "C3 三轮 budget 不符",
        )
        for eval_id in ("eval-0001", "eval-0002", "eval-0003"):
            _ok(
                (run_dir / "evaluations" / eval_id / "evaluation.md").is_file(),
                f"C3 {eval_id} 缺少 evaluation.md",
            )
            _assert_report(api, run_dir / "evaluations" / eval_id / "evaluation.md", eval_id)
        _assert_report_needs_human(
            api, run_dir / "evaluations" / "eval-0003" / "evaluation.md", "eval-0003"
        )
        _ok(
            (run_dir / "evaluations" / "eval-0001" / "revision-request.json").is_file(),
            "C3 第一轮 revision-request 应保留",
        )
        _ok(
            (run_dir / "evaluations" / "eval-0002" / "revision-request.json").is_file(),
            "C3 第二轮 revision-request 应保留",
        )
        _ok(
            not (run_dir / "evaluations" / "eval-0003" / "revision-request.json").exists(),
            "C3 第三轮 needs_human 不应生成 revision-request",
        )
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            "C3 needs_human 不得生成接受记录",
        )
        for r_no in (1, 2, 3):
            _ok(
                (run_dir / "targets" / f"proposal-0001-r{r_no}.md").read_text(encoding="utf-8")
                == _proposal_text(r_no),
                f"C3 r{r_no} 快照内容不符",
            )
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r3,
            "C3 artifacts/proposal.md 应为 r3 副本",
        )
        for label, captured in dispatch.captures.items():
            _assert_unchanged(run_dir, captured, f"C3 捕获@{label}")
        _assert_all_records(api, run_dir)
        for outcome in (d1["outcome"], d2["outcome"], d3["outcome"]):
            OBSERVED_DECISION_OUTCOMES.add(outcome)
        _assert_no_state_or_events(run_dir)


# === SCENARIOS D-I ===


def _invalid_result_builder(api: Any, kind: str) -> Any:
    zeros = "sha256:" + "0" * 64

    def build(ticket: dict[str, Any]) -> dict[str, Any]:
        if kind == "ok_false":
            return {"ok": False, "payload": None, "error": "模拟调用超时"}
        if kind == "schema":
            review = _build_review(api, ticket)
            review.pop("notes")
            return {"ok": True, "payload": review}
        if kind == "anchor":
            review = _build_review(
                api,
                ticket,
                findings_specs=[
                    {
                        "seq": 1,
                        "severity": "blocking",
                        "kind": "fixable",
                        "claim": "【非法锚点占位】应在校验阶段被拒绝",
                    }
                ],
            )
            review["findings"][0]["target"]["anchor"] = ""
            return {"ok": True, "payload": review}
        if kind == "target_hash":
            review = _build_review(api, ticket)
            review["target"]["content_hash"] = zeros
            return {"ok": True, "payload": review}
        if kind == "evaluation_id":
            review = _build_review(api, ticket)
            review["evaluation_id"] = "eval-0002"
            review["review_id"] = f"eval-0002/{ticket['evaluation_seat']}/R1"
            return {"ok": True, "payload": review}
        if kind == "round_no":
            review = _build_review(api, ticket)
            review["round_no"] = 2
            review["review_id"] = f"eval-0001/{ticket['evaluation_seat']}/R2"
            return {"ok": True, "payload": review}
        if kind == "plan_ref":
            review = _build_review(api, ticket)
            review["plan_ref"]["content_hash"] = zeros
            return {"ok": True, "payload": review}
        raise AssertionError(f"#44b 未知非法评审类型：{kind!r}")

    return build


def _check_invalid_review_case(api: Any, case_name: str, kind: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"se-verify-44b-d-{case_name}-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        bad_builder = _invalid_result_builder(api, kind)

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            _ok(
                ticket["response_kind"] == "evaluation_review",
                f"D/{case_name}: 意外派发 {ticket.get('response_kind')!r}",
            )
            if ticket["evaluation_seat"] == "feasibility" and ticket["attempt_no"] == 1:
                return bad_builder(ticket)
            return _review_result(api, ticket)

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id=f"run-invalid-{case_name}",
        )
        result = _run_result(api, runner, f"D 非法评审/{case_name} 首次")
        _ok(
            result == "FAIL_CONTRACT",
            f"D/{case_name}: 非法评审应返回 FAIL_CONTRACT，实际 {result!r}",
        )
        _ok(
            dispatch.labels
            == [
                "review:eval-0001:requirement:R1",
                "review:eval-0001:feasibility:R1",
            ],
            f"D/{case_name}: 失败后应停在非法席位，实际 dispatch：{dispatch.labels!r}",
        )
        _ok(len(dispatch.tickets) == 2, f"D/{case_name}: 首次应只派发 2 张票")
        for ticket, seat in zip(dispatch.tickets, ("requirement", "feasibility"), strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
                attempt_no=1,
            )
            _ok(ticket["status"] == "QUEUED", f"D/{case_name}: runner 不应自行改票状态")
        eval_dir = run_dir / "evaluations" / "eval-0001"
        _ok(
            (eval_dir / "reviews" / "requirement.json").is_file(),
            f"D/{case_name}: 已成功的其他席位评审必须保留",
        )
        _ok(
            not (eval_dir / "reviews" / "feasibility.json").exists(),
            f"D/{case_name}: 非法评审不得保存为正式评审",
        )
        _ok(
            not (eval_dir / "reviews" / "delivery.json").exists(),
            f"D/{case_name}: 失败后不应派发交付席位",
        )
        _ok(
            not (eval_dir / "decision.json").exists(),
            f"D/{case_name}: 技术失败不得写 decision.json",
        )
        _ok(
            not (eval_dir / "evaluation.md").exists(),
            f"D/{case_name}: 技术失败不得写 evaluation.md",
        )
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            f"D/{case_name}: 技术失败不得产生接受记录",
        )
        request1, _, _ = _assert_request_bindings(api, run_dir, "eval-0001")
        _ok(
            request1["round_no"] == 1 and request1["revisions_used"] == 0,
            f"D/{case_name}: request 不应推进",
        )
        _ok(
            not (run_dir / "state.json").exists() and not (run_dir / "events.jsonl").exists(),
            f"D/{case_name}: runner 不应写 state/events",
        )
        captured = _capture_tree(run_dir, include_artifacts=False)

        retry_dispatch = Dispatcher(handle)
        retry_runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=retry_dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id=f"run-invalid-{case_name}",
            attempt_no=2,
        )
        retry_result = _run_result(api, retry_runner, f"D 非法评审/{case_name} 重试")
        _ok(retry_result == "PASS", f"D/{case_name}: 重试应 PASS，实际 {retry_result!r}")
        _ok(
            retry_dispatch.labels
            == [
                "review:eval-0001:feasibility:R1",
                "review:eval-0001:delivery:R1",
            ],
            f"D/{case_name}: 重试必须复用已保存评审，实际 dispatch：{retry_dispatch.labels!r}",
        )
        for ticket, seat in zip(retry_dispatch.tickets, ("feasibility", "delivery"), strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
                attempt_no=2,
            )
        _assert_unchanged(run_dir, captured, f"D/{case_name} 重试后旧文件")
        _ok(
            not (run_dir / "targets" / "proposal-0001-r2.md").exists(),
            f"D/{case_name}: 技术重试不得产生业务修订快照",
        )
        _ok(
            not any(lbl.startswith("author:") for lbl in dispatch.labels + retry_dispatch.labels),
            f"D/{case_name}: 技术重试不得调用作者",
        )
        decision = _read_json(eval_dir / "decision.json")
        api.validate_record("decision", decision)
        _ok(
            decision["outcome"] == "pass" and decision["rule_id"] == "R4",
            f"D/{case_name}: 重试通过应 R4",
        )
        _ok(
            decision["budget"]
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"D/{case_name}: 技术失败/重试不得消耗业务修改预算",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
        api.validate_record("acceptance_record", acceptance)
        _ok(acceptance["evaluation_id"] == "eval-0001", f"D/{case_name}: 接受记录应指向 eval-0001")
        _ok(acceptance["proposal_hash"] == _text_hash(r1), f"D/{case_name}: 接受记录哈希不符")
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)


def _scenario_d_technical_failures(api: Any) -> None:
    for case_name, kind in (
        ("ok_false", "ok_false"),
        ("schema", "schema"),
        ("anchor", "anchor"),
        ("target_hash", "target_hash"),
    ):
        _check_invalid_review_case(api, case_name, kind)
    _scenario_d_e12_retry(api)
    _scenario_d_author_invalid(api)
    _scenario_d_gate_pause(api)


def _scenario_d_e12_retry(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-d-e12-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1, r2 = _proposal_text(1), _proposal_text(2)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        finding_id = "eval-0001/feasibility/F01"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                eval_id = ticket["evaluation_id"]
                seat = ticket["evaluation_seat"]
                if eval_id == "eval-0001" and seat == "feasibility":
                    return _review_result(
                        api,
                        ticket,
                        findings_specs=[
                            {
                                "seq": 1,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": FEAS_CLAIM,
                                "category": "missing_verification",
                                "missing_material": "缺少离线冲突验证步骤",
                                "required_change": "补充离线冲突验证步骤与恢复场景",
                            }
                        ],
                    )
                if eval_id == "eval-0002" and seat == "feasibility":
                    if ticket["attempt_no"] == 1:
                        # E12：schema 合法但漏写本席旧阻断复核
                        return _review_result(api, ticket, prior_entries=[])
                    return _review_result(api, ticket, resolution_by_id={finding_id: "resolved"})
                return _review_result(api, ticket)
            if kind == "evaluation_revision":
                required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                return _author_result(api, ticket, finding_ids=required, proposal_text=r2)
            raise AssertionError(f"#44b D/E12 未知 response_kind：{kind!r}")

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-e12",
        )
        result = _run_result(api, runner, "D E12 首次")
        _ok(result == "FAIL_CONTRACT", f"D/E12: 缺旧阻断复核应返回 FAIL_CONTRACT，实际 {result!r}")
        expected_first = [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
            "author:eval-0001:R1->proposal-0001-r2",
            "review:eval-0002:requirement:R2",
            "review:eval-0002:feasibility:R2",
        ]
        _ok(dispatch.labels == expected_first, f"D/E12 首次 dispatch 顺序不符：{dispatch.labels!r}")
        _ok(len(dispatch.tickets) == 6, "D/E12 首次应恰有 6 次 dispatch")
        _ok(
            dispatch.tickets[4]["evaluation_id"] == "eval-0002"
            and dispatch.tickets[4]["evaluation_seat"] == "requirement"
            and dispatch.tickets[5]["evaluation_id"] == "eval-0002"
            and dispatch.tickets[5]["evaluation_seat"] == "feasibility",
            "D/E12 第二轮票字段不符",
        )
        _assert_review_ticket(
            api,
            dispatch.tickets[5],
            eval_id="eval-0002",
            round_no=2,
            seat="feasibility",
            revision_id="proposal-0001-r2",
            proposal_hash=_text_hash(r2),
            plan=plan,
        )
        eval1 = run_dir / "evaluations" / "eval-0001"
        eval2 = run_dir / "evaluations" / "eval-0002"
        _ok((eval1 / "decision.json").is_file(), "D/E12: 第一轮决定/修改要求应保留")
        _ok((eval1 / "revision-request.json").is_file(), "D/E12: 第一轮 revision-request 应保留")
        _ok((eval1 / "author-response.json").is_file(), "D/E12: 第一轮 author-response 应保留")
        _ok((eval1 / "evaluation.md").is_file(), "D/E12: 第一轮 evaluation.md 应保留")
        _ok((run_dir / "targets" / "proposal-0001-r2.md").is_file(), "D/E12: r2 快照应保留")
        _ok((eval2 / "reviews" / "requirement.json").is_file(), "D/E12: 第二轮合法评审应保留")
        _ok(
            not (eval2 / "reviews" / "feasibility.json").exists(),
            "D/E12: 漏写旧阻断复核的评审不得保存",
        )
        _ok(not (eval2 / "reviews" / "delivery.json").exists(), "D/E12: 失败后不应派发交付席位")
        _ok(not (eval2 / "decision.json").exists(), "D/E12: 第二轮失败不得写 decision.json")
        _ok(not (eval2 / "evaluation.md").exists(), "D/E12: 第二轮失败不得写 evaluation.md")
        _assert_request_bindings(api, run_dir, "eval-0002")
        _assert_no_state_or_events(run_dir)
        captured = _capture_tree(run_dir, include_artifacts=False)

        retry_dispatch = Dispatcher(handle)
        retry_runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=retry_dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-e12",
            attempt_no=2,
        )
        retry_result = _run_result(api, retry_runner, "D E12 重试")
        _ok(retry_result == "PASS", f"D/E12: 补全复核后重试应 PASS，实际 {retry_result!r}")
        _ok(
            retry_dispatch.labels
            == [
                "review:eval-0002:feasibility:R2",
                "review:eval-0002:delivery:R2",
            ],
            f"D/E12: 重试应只补派缺失席位并复用已存评审，实际 {retry_dispatch.labels!r}",
        )
        _ok(
            not any(lbl.startswith("author:") for lbl in retry_dispatch.labels),
            "D/E12: 重试不得重复调用作者",
        )
        _assert_unchanged(run_dir, captured, "D/E12 重试后旧文件")
        _ok(not (run_dir / "targets" / "proposal-0001-r3.md").exists(), "D/E12: 重试不应产生 r3")
        saved_feas = _read_json(eval2 / "reviews" / "feasibility.json")
        api.validate_record("review", saved_feas)
        _ok(
            saved_feas["prior_finding_reviews"]
            == [
                _prior_entry(
                    _read_json(eval1 / "reviews" / "feasibility.json")["findings"][0],
                    "resolved",
                    revision_id="proposal-0001-r2",
                )
            ],
            f"D/E12: 重试后的 prior_finding_reviews 不符：{saved_feas['prior_finding_reviews']!r}",
        )
        decision2 = _read_json(eval2 / "decision.json")
        api.validate_record("decision", decision2)
        _ok(
            decision2["outcome"] == "pass" and decision2["rule_id"] == "R4",
            "D/E12: 第二轮应 R4 pass",
        )
        _ok(
            decision2["budget"]
            == {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
            f"D/E12: 第二轮 budget 不符：{decision2['budget']!r}",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
        _ok(
            acceptance["evaluation_id"] == "eval-0002"
            and acceptance["decision_id"] == "evaldec-0002"
            and acceptance["proposal_hash"] == _text_hash(r2),
            "D/E12: 接受记录应指向 r2 / eval-0002",
        )
        _assert_all_records(api, run_dir)


def _scenario_d_author_invalid(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-d-author-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1, r2 = _proposal_text(1), _proposal_text(2)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        finding_id = "eval-0001/feasibility/F01"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                specs = []
                if (
                    ticket["evaluation_id"] == "eval-0001"
                    and ticket["evaluation_seat"] == "feasibility"
                ):
                    specs = [
                        {
                            "seq": 1,
                            "severity": "blocking",
                            "kind": "fixable",
                            "claim": FEAS_CLAIM,
                            "category": "missing_verification",
                            "missing_material": "缺少离线冲突验证步骤",
                            "required_change": "补充离线冲突验证步骤与恢复场景",
                        }
                    ]
                resolutions = {}
                if (
                    ticket["evaluation_id"] == "eval-0002"
                    and ticket["evaluation_seat"] == "feasibility"
                ):
                    resolutions = {finding_id: "resolved"}
                return _review_result(
                    api, ticket, findings_specs=specs, resolution_by_id=resolutions
                )
            if kind == "evaluation_revision":
                required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                if ticket["attempt_no"] == 1:
                    # 作者非法响应：遗漏全部 finding item
                    return _author_result(
                        api,
                        ticket,
                        finding_ids=required,
                        proposal_text=r2,
                        mutate_response=lambda resp: {**resp, "items": []},
                    )
                return _author_result(api, ticket, finding_ids=required, proposal_text=r2)
            raise AssertionError(f"#44b D/author 未知 response_kind：{kind!r}")

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-author-invalid",
        )
        result = _run_result(api, runner, "D 作者响应非法")
        _ok(
            result == "FAIL_CONTRACT",
            f"D/author: 非法作者响应应返回 FAIL_CONTRACT，实际 {result!r}",
        )
        _ok(
            dispatch.labels
            == [
                "review:eval-0001:requirement:R1",
                "review:eval-0001:feasibility:R1",
                "review:eval-0001:delivery:R1",
                "author:eval-0001:R1->proposal-0001-r2",
            ],
            f"D/author: dispatch 顺序不符：{dispatch.labels!r}",
        )
        _assert_author_ticket(
            api,
            dispatch.tickets[3],
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            prior_text=r1,
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[finding_id],
        )
        eval1 = run_dir / "evaluations" / "eval-0001"
        _ok((eval1 / "decision.json").is_file(), "D/author: 第一轮 decision 应保留")
        _ok((eval1 / "revision-request.json").is_file(), "D/author: revision-request 应保留")
        _ok((eval1 / "evaluation.md").is_file(), "D/author: evaluation.md 应保留")
        _ok(not (eval1 / "author-response.json").exists(), "D/author: 非法作者响应不得落盘")
        _ok(not (run_dir / "targets" / "proposal-0001-r2.md").exists(), "D/author: 不得写 r2 快照")
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r1,
            "D/author: 作者失败不得更新 artifacts 副本",
        )
        _assert_no_state_or_events(run_dir)
        captured = _capture_tree(run_dir, include_artifacts=False)

        retry_dispatch = Dispatcher(handle)
        retry_runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=retry_dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-author-invalid",
            attempt_no=2,
        )
        retry_result = _run_result(api, retry_runner, "D 作者响应重试")
        _ok(retry_result == "PASS", f"D/author: 重试应 PASS，实际 {retry_result!r}")
        _ok(
            retry_dispatch.labels
            == [
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
                "review:eval-0002:feasibility:R2",
                "review:eval-0002:delivery:R2",
            ],
            f"D/author: 重试只应继续作者步骤并进入下一轮，实际 {retry_dispatch.labels!r}",
        )
        _assert_author_ticket(
            api,
            retry_dispatch.tickets[0],
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            prior_text=r1,
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[finding_id],
            attempt_no=2,
        )
        _assert_unchanged(run_dir, captured, "D/author 重试后旧文件")
        author_files = sorted(eval1.glob("author-response*.json"))
        _ok(
            [p.name for p in author_files] == ["author-response.json"],
            "D/author: 重试后应恰有一份 author-response",
        )
        author_response = _read_json(eval1 / "author-response.json")
        api.validate_record("author_response", author_response)
        _ok(
            author_response["proposal_revision_id"] == "proposal-0001-r2"
            and author_response["items"][0]["finding_id"] == finding_id,
            "D/author: 重试保存的 author-response 内容不符",
        )
        _ok((run_dir / "targets" / "proposal-0001-r2.md").is_file(), "D/author: 重试应写 r2 快照")
        decision2 = _read_json(run_dir / "evaluations" / "eval-0002" / "decision.json")
        _ok(decision2["outcome"] == "pass", "D/author: 第二轮应 pass")
        _ok(
            (run_dir / "acceptances" / "acceptance-0001.json").is_file(), "D/author: 应生成接受记录"
        )
        _assert_all_records(api, run_dir)


def _scenario_d_gate_pause(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-d-gate-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            return _review_result(api, ticket)

        gate_calls: list[int] = []

        def gate() -> bool:
            gate_calls.append(1)
            return len(gate_calls) != 2

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=gate,
            max_revisions=2,
            run_id="run-44b-gate",
        )
        result = _run_result(api, runner, "D gate 暂停")
        _ok(result == "PAUSED", f"D/gate: 第一次应返回 PAUSED，实际 {result!r}")
        _ok(
            dispatch.labels == ["review:eval-0001:requirement:R1"],
            f"D/gate: 暂停前应已完成第一席，实际 dispatch：{dispatch.labels!r}",
        )
        _ok(
            len(gate_calls) == 2,
            f"D/gate: 首次应在第二席 dispatch 前暂停，gate 调用 {len(gate_calls)} 次",
        )
        eval_dir = run_dir / "evaluations" / "eval-0001"
        _ok((eval_dir / "reviews" / "requirement.json").is_file(), "D/gate: 已保存评审不得丢失")
        _ok(
            not (eval_dir / "reviews" / "feasibility.json").exists(), "D/gate: 暂停后不得派发第二席"
        )
        _ok(not (eval_dir / "decision.json").exists(), "D/gate: 暂停不得写 decision.json")
        _ok(not (eval_dir / "evaluation.md").exists(), "D/gate: 暂停不得写 evaluation.md")
        _assert_request_bindings(api, run_dir, "eval-0001")
        captured = _capture_tree(run_dir, include_artifacts=False)
        _assert_no_state_or_events(run_dir)

        result2 = _run_result(api, runner, "D gate 恢复")
        _ok(result2 == "PASS", f"D/gate: gate 恢复后应 PASS，实际 {result2!r}")
        _ok(
            dispatch.labels
            == [
                "review:eval-0001:requirement:R1",
                "review:eval-0001:feasibility:R1",
                "review:eval-0001:delivery:R1",
            ],
            f"D/gate: 恢复后应复用已存评审只派发剩余席位，实际 {dispatch.labels!r}",
        )
        _ok(
            len(gate_calls) == 4,
            f"D/gate: gate 每次 dispatch 前调用、已存席位不调用；实际 {len(gate_calls)} 次",
        )
        _assert_unchanged(run_dir, captured, "D/gate 恢复后旧文件")
        for ticket, seat in zip(dispatch.tickets, SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
            )
        decision = _read_json(eval_dir / "decision.json")
        _ok(
            decision["outcome"] == "pass" and decision["budget"]["revisions_used"] == 0,
            "D/gate: 应 R4 pass 且不耗预算",
        )
        _ok(
            (run_dir / "acceptances" / "acceptance-0001.json").is_file(),
            "D/gate: 恢复后应生成接受记录",
        )
        _assert_all_records(api, run_dir)


def _plain_review_handler(api: Any) -> Any:
    def handle(ticket: dict[str, Any], idx: int) -> Any:
        del idx
        return _review_result(api, ticket)

    return handle


def _run_simple_pass(api: Any, run_dir: Path, *, run_id: str = "run-simple-pass") -> str:
    goal = _goal_payload()
    r1 = _proposal_text(1)
    if not (run_dir / "targets" / "goal.json").exists():
        _write_json(run_dir / "targets" / "goal.json", goal)
    if not (run_dir / "artifacts" / "proposal.md").exists():
        _new_run_dir(run_dir.parent, run_dir.name, goal=goal, proposal_text=r1)
    dispatch = Dispatcher(_plain_review_handler(api))
    runner = api.EvaluationRunner(
        run_dir=run_dir,
        idea="离线同步工具评估",
        dispatch=dispatch,
        gate=lambda: True,
        max_revisions=2,
        run_id=run_id,
    )
    return _run_result(api, runner, "simple pass")


def _run_simple_revise_pass(api: Any, run_dir: Path) -> str:
    goal = _goal_payload()
    r1, r2 = _proposal_text(1), _proposal_text(2)
    _new_run_dir(run_dir.parent, run_dir.name, goal=goal, proposal_text=r1)
    finding_id = "eval-0001/feasibility/F01"

    def handle(ticket: dict[str, Any], idx: int) -> Any:
        del idx
        kind = ticket["response_kind"]
        if kind == "evaluation_review":
            specs = []
            if (
                ticket["evaluation_id"] == "eval-0001"
                and ticket["evaluation_seat"] == "feasibility"
            ):
                specs = [
                    {
                        "seq": 1,
                        "severity": "blocking",
                        "kind": "fixable",
                        "claim": FEAS_CLAIM,
                        "category": "missing_verification",
                        "missing_material": "缺少离线冲突验证步骤",
                        "required_change": "补充离线冲突验证步骤与恢复场景",
                    }
                ]
            resolutions = {}
            if (
                ticket["evaluation_id"] == "eval-0002"
                and ticket["evaluation_seat"] == "feasibility"
            ):
                resolutions = {finding_id: "resolved"}
            return _review_result(api, ticket, findings_specs=specs, resolution_by_id=resolutions)
        if kind == "evaluation_revision":
            required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
            return _author_result(api, ticket, finding_ids=required, proposal_text=r2)
        raise AssertionError(f"#44b revise-pass 未知 response_kind：{kind!r}")

    dispatch = Dispatcher(handle)
    runner = api.EvaluationRunner(
        run_dir=run_dir,
        idea="离线同步工具评估",
        dispatch=dispatch,
        gate=lambda: True,
        max_revisions=2,
        run_id="run-simple-revise-pass",
    )
    return _run_result(api, runner, "simple revise pass")


def _foreign_request_record(
    api: Any,
    goal: dict[str, Any],
    plan: dict[str, Any],
    *,
    full_text: str,
    run_id: str = "run-preexisting",
) -> dict[str, Any]:
    proposal = {
        "proposal_id": "proposal-0001",
        "revision_id": "proposal-0001-r1",
        "revision_no": 1,
        "path": "targets/proposal-0001-r1.md",
        "content_hash": _text_hash(full_text),
        "full_text": full_text,
    }
    record = {
        "schema_version": api.SCHEMA_VERSIONS["evaluation_request"],
        "run_id": run_id,
        "evaluation_id": "eval-0001",
        "cycle_id": CYCLE_ID,
        "round_no": 1,
        "revisions_used": 0,
        "template_version": api.REPORT_TEMPLATE_VERSION,
        "policy_version": api.POLICY_VERSION,
        "checklist_version": api.CHECKLIST_VERSION,
        "goal_ref": {
            "goal_id": goal["goal_id"],
            "version": _version(goal),
            "content_hash": _canonical_hash(goal),
            "path": "targets/goal.json",
        },
        "goal_snapshot": copy.deepcopy(goal),
        "plan_ref": {
            "plan_id": plan["plan_id"],
            "policy_version": plan["policy_version"],
            "content_hash": _canonical_hash(plan),
        },
        "plan": copy.deepcopy(plan),
        "proposal": proposal,
        "seats": list(SEATS),
        "prior_blocking_findings": [],
        "author_response": None,
        "discussion_open_questions": [],
        "revision_request_ref": None,
        "author_response_ref": None,
    }
    api.validate_record("evaluation_request", record)
    return record


def _scenario_e_freeze_and_runner_immutability(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-e-freeze-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        plan = api.default_evaluation_plan(2)

        # 非法 goal 不得冻结落盘
        bad_goal = copy.deepcopy(goal)
        bad_goal["confirmed_goals"] = []
        bad_run = root / "bad-goal"
        _expect_contract_error(
            api, lambda: api.freeze_goal_snapshot(bad_run, bad_goal), "E 非法 goal"
        )
        _ok(not (bad_run / "targets" / "goal.json").exists(), "E 非法 goal 不应落盘")

        # freeze_goal_snapshot：写、同内容幂等、不同内容拒绝且不改字节
        goal_run = root / "goal-run"
        frozen_goal = api.freeze_goal_snapshot(goal_run, goal)
        api.validate_record("goal_snapshot", frozen_goal)
        _ok(
            _canonical_hash(frozen_goal) == _canonical_hash(goal),
            "E freeze_goal_snapshot 返回值哈希不符",
        )
        goal_path = goal_run / "targets" / "goal.json"
        _ok(goal_path.is_file(), "E freeze_goal_snapshot 未写 targets/goal.json")
        goal_bytes = goal_path.read_bytes()
        _ok(_read_json(goal_path) == goal, "E targets/goal.json 内容不符")
        _ok(api.load_goal_snapshot(goal_run) == frozen_goal, "E load_goal_snapshot 返回值不符")
        _ok(
            api.freeze_goal_snapshot(goal_run, copy.deepcopy(goal)) == frozen_goal,
            "E freeze_goal_snapshot 同内容应幂等",
        )
        _ok(goal_path.read_bytes() == goal_bytes, "E freeze_goal_snapshot 幂等不应改字节")
        changed_goal = copy.deepcopy(goal)
        changed_goal["idea"] = "另一个不同的目标想法"
        _expect_contract_error(
            api,
            lambda: api.freeze_goal_snapshot(goal_run, changed_goal),
            "E freeze_goal_snapshot 不同内容",
        )
        _ok(goal_path.read_bytes() == goal_bytes, "E freeze_goal_snapshot 冲突后字节必须不变")
        _expect_contract_error(
            api, lambda: api.load_goal_snapshot(root / "missing-goal"), "E load_goal_snapshot 缺失"
        )
        invalid_goal_run = root / "invalid-goal"
        _write_json(invalid_goal_run / "targets" / "goal.json", {"schema_version": "bad"})
        _expect_contract_error(
            api, lambda: api.load_goal_snapshot(invalid_goal_run), "E load_goal_snapshot 非法"
        )

        # freeze_proposal_snapshot：r1/r2、parent、哈希、幂等、拒绝覆盖
        prop_run = root / "prop-run"
        r1, r2 = _proposal_text(1), _proposal_text(2)
        rec1 = api.freeze_proposal_snapshot(
            prop_run, r1, revision_no=1, proposal_id="proposal-0001"
        )
        api.validate_record("proposal_revision", rec1)
        _ok(
            rec1
            == {
                "schema_version": api.SCHEMA_VERSIONS["proposal_revision"],
                "proposal_id": "proposal-0001",
                "revision_id": "proposal-0001-r1",
                "revision_no": 1,
                "path": "targets/proposal-0001-r1.md",
                "content_hash": _text_hash(r1),
                "parent_revision_id": None,
            },
            f"E freeze_proposal_snapshot r1 记录不符：{rec1!r}",
        )
        r1_path = prop_run / "targets" / "proposal-0001-r1.md"
        _ok(
            r1_path.is_file() and r1_path.read_text(encoding="utf-8") == r1, "E r1 快照未按原文写入"
        )
        r1_bytes = r1_path.read_bytes()
        _ok(
            api.freeze_proposal_snapshot(prop_run, r1, revision_no=1, proposal_id="proposal-0001")
            == rec1,
            "E freeze_proposal_snapshot r1 同内容应幂等",
        )
        _ok(r1_path.read_bytes() == r1_bytes, "E r1 幂等不应改字节")
        different_r1 = _proposal_text(9)
        _expect_contract_error(
            api,
            lambda: api.freeze_proposal_snapshot(prop_run, different_r1, revision_no=1),
            "E freeze_proposal_snapshot r1 不同内容",
        )
        _ok(r1_path.read_bytes() == r1_bytes, "E r1 冲突后字节必须不变")
        rec2 = api.freeze_proposal_snapshot(
            prop_run, r2, revision_no=2, proposal_id="proposal-0001"
        )
        api.validate_record("proposal_revision", rec2)
        _ok(
            rec2["revision_id"] == "proposal-0001-r2"
            and rec2["revision_no"] == 2
            and rec2["path"] == "targets/proposal-0001-r2.md"
            and rec2["content_hash"] == _text_hash(r2)
            and rec2["parent_revision_id"] == "proposal-0001-r1",
            f"E freeze_proposal_snapshot r2 记录不符：{rec2!r}",
        )
        r2_path = prop_run / "targets" / "proposal-0001-r2.md"
        r2_bytes = r2_path.read_bytes()
        _ok(r2_path.read_text(encoding="utf-8") == r2, "E r2 快照内容不符")
        _ok(r1_path.read_bytes() == r1_bytes, "E 写 r2 不得改写 r1 快照")
        _expect_contract_error(
            api,
            lambda: api.freeze_proposal_snapshot(prop_run, _proposal_text(9), revision_no=2),
            "E freeze_proposal_snapshot r2 不同内容",
        )
        _ok(r2_path.read_bytes() == r2_bytes, "E r2 冲突后字节必须不变")
        _ok(r1_path.read_bytes() == r1_bytes, "E r2 冲突不得影响 r1")

        # runner 冲突：plan / request / review / decision 不覆盖且抛错
        # 1) plan.json 已有不同内容
        run_plan = _new_run_dir(root, "conflict-plan", goal=goal, proposal_text=r1)
        plan_file = run_plan / "evaluations" / "eval-0001" / "plan.json"
        _write_json(plan_file, api.default_evaluation_plan(1))
        plan_bytes = plan_file.read_bytes()
        dispatch = Dispatcher(lambda ticket, idx: _review_result(api, ticket))
        runner = api.EvaluationRunner(
            run_dir=run_plan,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-conflict-plan",
        )
        _expect_contract_error(api, runner.run_attempt, "E runner plan 冲突")
        _ok(plan_file.read_bytes() == plan_bytes, "E plan 冲突后字节必须不变")
        _ok(
            not (run_plan / "evaluations" / "eval-0001" / "decision.json").exists(),
            "E plan 冲突不得写决定",
        )
        _ok(
            not (run_plan / "acceptances").exists()
            or not any((run_plan / "acceptances").iterdir()),
            "E plan 冲突不得写接受记录",
        )

        # 2) request.json 已有不同内容
        run_req = _new_run_dir(root, "conflict-request", goal=goal, proposal_text=r1)
        request_file = run_req / "evaluations" / "eval-0001" / "request.json"
        foreign_request = _foreign_request_record(
            api, goal, plan, full_text=r1 + "\n<!-- 预置的不同请求 -->\n"
        )
        _write_json(request_file, foreign_request)
        request_bytes = request_file.read_bytes()
        dispatch_req = Dispatcher(lambda ticket, idx: _review_result(api, ticket))
        runner_req = api.EvaluationRunner(
            run_dir=run_req,
            idea="离线同步工具评估",
            dispatch=dispatch_req,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-conflict-request",
        )
        _expect_contract_error(api, runner_req.run_attempt, "E runner request 冲突")
        _ok(request_file.read_bytes() == request_bytes, "E request 冲突后字节必须不变")
        _ok(
            not (run_req / "evaluations" / "eval-0001" / "decision.json").exists(),
            "E request 冲突不得写决定",
        )
        _ok(
            not (run_req / "acceptances").exists() or not any((run_req / "acceptances").iterdir()),
            "E request 冲突不得写接受记录",
        )

        # 3) reviews/requirement.json 已有不同内容
        run_rev = _new_run_dir(root, "conflict-review", goal=goal, proposal_text=r1)
        review_file = run_rev / "evaluations" / "eval-0001" / "reviews" / "requirement.json"
        pre_review = {
            "schema_version": api.SCHEMA_VERSIONS["review"],
            "review_id": "eval-0001/requirement/R1",
            "evaluation_id": "eval-0001",
            "cycle_id": CYCLE_ID,
            "round_no": 1,
            "seat": "requirement",
            "target": {
                "proposal_revision_id": "proposal-0001-r1",
                "content_hash": "sha256:" + "0" * 64,
            },
            "plan_ref": {
                "plan_id": plan["plan_id"],
                "content_hash": _canonical_hash(plan),
            },
            "status": "complete",
            "findings": [],
            "prior_finding_reviews": [],
            "notes": ["preexisting different review"],
        }
        api.validate_record("review", pre_review)
        _write_json(review_file, pre_review)
        review_bytes = review_file.read_bytes()
        dispatch_rev = Dispatcher(lambda ticket, idx: _review_result(api, ticket))
        runner_rev = api.EvaluationRunner(
            run_dir=run_rev,
            idea="离线同步工具评估",
            dispatch=dispatch_rev,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-conflict-review",
        )
        _expect_contract_error(api, runner_rev.run_attempt, "E runner review 冲突")
        _ok(review_file.read_bytes() == review_bytes, "E review 冲突后字节必须不变")
        _ok(
            not (run_rev / "evaluations" / "eval-0001" / "decision.json").exists(),
            "E review 冲突不得写决定",
        )
        _ok(
            not (run_rev / "acceptances").exists() or not any((run_rev / "acceptances").iterdir()),
            "E review 冲突不得写接受记录",
        )

        # 4) decision.json 已有不同内容
        run_dec = _new_run_dir(root, "conflict-decision", goal=goal, proposal_text=r1)
        decision_file = run_dec / "evaluations" / "eval-0001" / "decision.json"
        _write_json(
            decision_file,
            {
                "schema_version": api.SCHEMA_VERSIONS["decision"],
                "decision_id": "evaldec-0001",
                "evaluation_id": "eval-0001",
                "pre_existing": "different decision content",
            },
        )
        decision_bytes = decision_file.read_bytes()
        dispatch_dec = Dispatcher(lambda ticket, idx: _review_result(api, ticket))
        runner_dec = api.EvaluationRunner(
            run_dir=run_dec,
            idea="离线同步工具评估",
            dispatch=dispatch_dec,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-conflict-decision",
        )
        _expect_contract_error(api, runner_dec.run_attempt, "E runner decision 冲突")
        _ok(decision_file.read_bytes() == decision_bytes, "E decision 冲突后字节必须不变")
        _ok(
            not (run_dec / "acceptances").exists() or not any((run_dec / "acceptances").iterdir()),
            "E decision 冲突不得写接受记录",
        )

        # 5) 已冻结 r1 快照优先，不被 artifacts/proposal.md 的不同内容覆盖
        run_pref = _new_run_dir(root, "target-precedence", goal=goal)
        api.freeze_proposal_snapshot(run_pref, r1, revision_no=1)
        (run_pref / "artifacts").mkdir(parents=True, exist_ok=True)
        (run_pref / "artifacts" / "proposal.md").write_text(_proposal_text(9), encoding="utf-8")
        r1_target = run_pref / "targets" / "proposal-0001-r1.md"
        r1_target_bytes = r1_target.read_bytes()
        dispatch_pref = Dispatcher(lambda ticket, idx: _review_result(api, ticket))
        runner_pref = api.EvaluationRunner(
            run_dir=run_pref,
            idea="离线同步工具评估",
            dispatch=dispatch_pref,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-target-precedence",
        )
        try:
            pref_result = runner_pref.run_attempt()
        except (api.EvaluationContractError, api.ImmutabilityError):
            _ok(r1_target.read_bytes() == r1_target_bytes, "E target 冲突后 r1 快照字节必须不变")
        else:
            _ok(
                pref_result == "PASS",
                f"E target 冲突：若未抛错应使用快照通过，实际 {pref_result!r}",
            )
            _ok(r1_target.read_bytes() == r1_target_bytes, "E target 优先级处理不得改写 r1 快照")
            _ok(
                (run_pref / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r1,
                "E r1 快照存在时 artifacts 副本应更新为快照内容",
            )
            req_pref = _read_json(run_pref / "evaluations" / "eval-0001" / "request.json")
            _ok(
                req_pref["proposal"]["full_text"] == r1
                and req_pref["proposal"]["content_hash"] == _text_hash(r1),
                "E request 应绑定已冻结 r1 快照而非 artifacts 可变副本",
            )
            acc_pref = _read_json(run_pref / "acceptances" / "acceptance-0001.json")
            _ok(acc_pref["proposal_hash"] == _text_hash(r1), "E acceptance 应使用冻结 r1 哈希")
            _assert_all_records(api, run_pref)
        _assert_no_state_or_events(run_plan)
        _assert_no_state_or_events(run_req)
        _assert_no_state_or_events(run_rev)
        _assert_no_state_or_events(run_dec)
        _assert_no_state_or_events(run_pref)


def _scenario_e_resolve(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-e-resolve-") as tmp:
        root = Path(tmp)
        base = root / "base"
        _ok(
            _run_simple_pass(api, base, run_id="run-resolve-base") == "PASS",
            "E resolve 基础 run 未通过",
        )
        r1 = _proposal_text(1)
        resolved = api.resolve_accepted_proposal(base)
        _ok(isinstance(resolved, Mapping), "E resolve_accepted_proposal 应返回 mapping")
        for key in ("acceptance", "proposal", "proposal_text", "goal"):
            _ok(key in resolved, f"E resolve 返回值缺少 {key}")
        acceptance = resolved["acceptance"]
        api.validate_record("acceptance_record", acceptance)
        _ok(
            acceptance == _read_json(base / "acceptances" / "acceptance-0001.json"),
            "E resolve 返回 acceptance 与文件不一致",
        )
        proposal_ref = resolved["proposal"]
        _ok(
            proposal_ref.get("proposal_id") == "proposal-0001"
            and proposal_ref.get("revision_id") == "proposal-0001-r1"
            and proposal_ref.get("revision_no") == 1
            and proposal_ref.get("path") == "targets/proposal-0001-r1.md"
            and proposal_ref.get("content_hash") == _text_hash(r1)
            and proposal_ref.get("parent_revision_id") is None,
            f"E resolve proposal 引用不符：{proposal_ref!r}",
        )
        if "schema_version" in proposal_ref:
            _ok(
                proposal_ref["schema_version"] == api.SCHEMA_VERSIONS["proposal_revision"],
                "E resolve proposal schema_version 不符",
            )
        _ok(resolved["proposal_text"] == r1, "E resolve proposal_text 内容不符")
        _ok(resolved["goal"] == acceptance["goal_ref"], "E resolve goal 引用不符")

        # 篡改最新快照内容 -> 哈希不符
        tamper_snap = root / "tamper-snap"
        shutil.copytree(base, tamper_snap)
        (tamper_snap / "targets" / "proposal-0001-r1.md").write_text(
            _proposal_text(9), encoding="utf-8"
        )
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(tamper_snap), "E16 篡改最新快照哈希"
        )

        # 缺失接受记录
        missing_acc = root / "missing-acc"
        shutil.copytree(base, missing_acc)
        shutil.rmtree(missing_acc / "acceptances")
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(missing_acc), "E16 缺失接受记录"
        )

        # 非法接受记录
        invalid_acc = root / "invalid-acc"
        shutil.copytree(base, invalid_acc)
        acc_path = invalid_acc / "acceptances" / "acceptance-0001.json"
        bad_acc = _read_json(acc_path)
        bad_acc["human_decision_id"] = "hd-0001"  # auto 不允许 human_decision_id
        _write_json(acc_path, bad_acc)
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(invalid_acc), "E16 非法接受记录"
        )

        # 接受记录哈希与快照不符
        hash_acc = root / "hash-acc"
        shutil.copytree(base, hash_acc)
        acc_path = hash_acc / "acceptances" / "acceptance-0001.json"
        bad_hash = _read_json(acc_path)
        bad_hash["proposal_hash"] = "sha256:" + "0" * 64
        _write_json(acc_path, bad_hash)
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(hash_acc), "E16 接受记录哈希不符"
        )

        # 目标快照被篡改 -> 与 acceptance.goal_ref 不一致
        tamper_goal = root / "tamper-goal"
        shutil.copytree(base, tamper_goal)
        _write_json(tamper_goal / "targets" / "goal.json", _goal_payload("被篡改的目标"))
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(tamper_goal), "E16 目标快照被篡改"
        )

        # 已有更新 r2 快照但接受记录仍指向 r1
        stale_r2 = root / "stale-r2"
        shutil.copytree(base, stale_r2)
        (stale_r2 / "targets" / "proposal-0001-r2.md").write_text(
            _proposal_text(2), encoding="utf-8"
        )
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(stale_r2), "E16 新增 r2 但接受 r1"
        )

        # 接受 r2 后再新增 r3 快照 -> stale acceptance 必须拒绝（E16）
        revise_base = root / "revise-base"
        _ok(
            _run_simple_revise_pass(api, revise_base) == "PASS",
            "E16 r2 接受基线 run 未通过",
        )
        resolved_r2 = api.resolve_accepted_proposal(revise_base)
        _ok(
            resolved_r2["acceptance"]["proposal_revision_id"] == "proposal-0001-r2"
            and resolved_r2["proposal"]["revision_id"] == "proposal-0001-r2"
            and resolved_r2["proposal_text"] == _proposal_text(2),
            "E16 基线 resolve 应指向 r2",
        )
        stale_r3 = root / "stale-r3"
        shutil.copytree(revise_base, stale_r3)
        (stale_r3 / "targets" / "proposal-0001-r3.md").write_text(
            _proposal_text(3), encoding="utf-8"
        )
        before_resolve_tree = _capture_tree(stale_r3)
        _expect_contract_error(
            api, lambda: api.resolve_accepted_proposal(stale_r3), "E16 新增 r3 但接受 r2"
        )
        # 副本自身不得被 resolve 改写
        _ok(_capture_tree(stale_r3) == before_resolve_tree, "E16 resolve 必须只读")


# === SCENARIOS F-I ===


def _scenario_f_idempotency(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-f-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1 = _proposal_text(1)
        runs: list[tuple[Path, Dispatcher, Any]] = []
        for name in ("one", "two"):
            run_dir = _new_run_dir(root / name, "run", goal=goal, proposal_text=r1)
            dispatch = Dispatcher(_plain_review_handler(api))
            runner = api.EvaluationRunner(
                run_dir=run_dir,
                idea="离线同步工具评估",
                dispatch=dispatch,
                gate=None,
                max_revisions=2,
                run_id="run-44b-idem",
            )
            result = _run_result(api, runner, f"F 确定性运行 {name}")
            _ok(result == "PASS", f"F 确定性运行 {name} 应 PASS，实际 {result!r}")
            runs.append((run_dir, dispatch, runner))
        (run1, dispatch1, runner1), (run2, dispatch2, _) = runs
        _ok(dispatch1.labels == dispatch2.labels, "F 两次相同输入的 dispatch 标签/顺序应一致")
        _ok(
            [r["payload"] for r in dispatch1.results] == [r["payload"] for r in dispatch2.results],
            "F 相同输入两次运行派发/返回的评审应确定一致",
        )
        deterministic_files = [
            "targets/goal.json",
            "targets/proposal-0001-r1.md",
            "artifacts/proposal.md",
            "evaluations/eval-0001/plan.json",
            "evaluations/eval-0001/request.json",
            "evaluations/eval-0001/input-snapshot.json",
            "evaluations/eval-0001/reviews/requirement.json",
            "evaluations/eval-0001/reviews/feasibility.json",
            "evaluations/eval-0001/reviews/delivery.json",
            "evaluations/eval-0001/decision.json",
            "evaluations/eval-0001/evaluation.md",
        ]
        for rel in deterministic_files:
            _ok(
                (run1 / rel).read_bytes() == (run2 / rel).read_bytes(),
                f"F 确定性：{rel} 在相同输入两次运行间应逐字节相同",
            )
        acc_files_1 = sorted(p.name for p in (run1 / "acceptances").glob("*.json"))
        acc_files_2 = sorted(p.name for p in (run2 / "acceptances").glob("*.json"))
        _ok(
            acc_files_1 == ["acceptance-0001.json"] == acc_files_2, "F acceptance 文件名/编号应确定"
        )
        acc1 = _read_json(run1 / "acceptances" / "acceptance-0001.json")
        acc2 = _read_json(run2 / "acceptances" / "acceptance-0001.json")
        api.validate_record("acceptance_record", acc1)
        api.validate_record("acceptance_record", acc2)
        _ok(
            "accepted_at" in acc1 and isinstance(acc1["accepted_at"], str),
            "F acceptance 应记录 accepted_at",
        )
        acc1_cmp = {k: v for k, v in acc1.items() if k != "accepted_at"}
        acc2_cmp = {k: v for k, v in acc2.items() if k != "accepted_at"}
        _ok(acc1_cmp == acc2_cmp, "F acceptance 记录除时间戳外应确定相同")
        _ok(acc1["acceptance_id"] == "acceptance-0001", "F acceptance id 应为 acceptance-0001")
        _assert_all_records(api, run1)
        _assert_all_records(api, run2)

        # 同一 runner 重复 run_attempt：无新 dispatch、无重复文件
        tree_before = _capture_tree(run1)
        again = _run_result(api, runner1, "F 同 runner 重复")
        _ok(again == "PASS", f"F 同 runner 重复应 PASS，实际 {again!r}")
        _ok(len(dispatch1.tickets) == 3, "F 同 runner 重复不得新增 dispatch")
        _ok(_capture_tree(run1) == tree_before, "F 同 runner 重复后文件树应逐字节不变")

        # 新 runner 重启：不重调已保存的有效评审，不重复决定/接受/作者
        def forbid_dispatch(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            raise AssertionError(
                f"#44b F 重启后不应重新 dispatch 已保存评审：{_ticket_label(ticket)}"
            )

        restart_dispatch = Dispatcher(forbid_dispatch)
        restart_runner = api.EvaluationRunner(
            run_dir=run1,
            idea="离线同步工具评估",
            dispatch=restart_dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-idem",
        )
        restarted = _run_result(api, restart_runner, "F 重启幂等")
        _ok(restarted == "PASS", f"F 重启应 PASS，实际 {restarted!r}")
        _ok(len(restart_dispatch.tickets) == 0, "F 重启后不应 dispatch 任何票")
        _ok(_capture_tree(run1) == tree_before, "F 重启后不得改写/新增任何文件")
        _ok(
            sorted(p.name for p in (run1 / "evaluations").iterdir()) == ["eval-0001"],
            "F 重启不得产生额外评价轮次",
        )
        _ok(
            sorted(p.name for p in (run1 / "acceptances").glob("*.json"))
            == ["acceptance-0001.json"],
            "F 重启不得产生第二个接受记录",
        )

        # 构造参数默认值：仅传 run_dir + dispatch
        default_dir = _new_run_dir(root / "defaults", "run", goal=goal, proposal_text=r1)
        default_dispatch = Dispatcher(_plain_review_handler(api))
        default_runner = api.EvaluationRunner(run_dir=default_dir, dispatch=default_dispatch)
        default_result = _run_result(api, default_runner, "F 默认构造参数")
        _ok(default_result == "PASS", f"F 默认构造参数应 PASS，实际 {default_result!r}")
        _ok(len(default_dispatch.tickets) == 3, "F 默认构造应恰派发三席")
        for ticket in default_dispatch.tickets:
            _ok(ticket.get("task_id") == "P-EVALUATION", "F 默认 task_id 应为 P-EVALUATION")
            _ok(ticket.get("attempt_no") == 1, "F 默认 attempt_no 应为 1")
        default_request = _read_json(default_dir / "evaluations" / "eval-0001" / "request.json")
        api.validate_record("evaluation_request", default_request)
        _ok(
            isinstance(default_request.get("run_id"), str)
            and bool(default_request["run_id"].strip()),
            "F 未传 run_id 时 request.run_id 必须是非空字符串",
        )
        default_plan = _read_json(default_dir / "evaluations" / "eval-0001" / "plan.json")
        _ok(
            default_plan == api.default_evaluation_plan(2),
            "F 默认 max_revisions 应为 2",
        )
        _ok(
            (default_dir / "acceptances" / "acceptance-0001.json").is_file(),
            "F 默认构造首轮通过应生成 acceptance-0001.json",
        )
        _assert_all_records(api, default_dir)


def _scenario_g_binding_rejections(api: Any) -> None:
    for case_name, kind in (
        ("target_hash", "target_hash"),
        ("evaluation_id", "evaluation_id"),
        ("round_no", "round_no"),
        ("plan_ref", "plan_ref"),
    ):
        _check_invalid_review_case(api, f"g-{case_name}", kind)
    # 独立复核：同一请求的完整哈希绑定（首轮通过样例），并验证自定义 task_id/attempt_no
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-g-bind-") as tmp:
        root = Path(tmp)
        r1 = _proposal_text(1)
        run_dir = _new_run_dir(root, goal=_goal_payload(), proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        dispatch = Dispatcher(_plain_review_handler(api))
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-bind",
            task_id="P-EVALUATION-X",
            attempt_no=3,
        )
        result = _run_result(api, runner, "G 哈希绑定")
        _ok(result == "PASS", f"G 哈希绑定首轮应 PASS，实际 {result!r}")
        for ticket, seat in zip(dispatch.tickets, SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0001",
                round_no=1,
                seat=seat,
                revision_id="proposal-0001-r1",
                proposal_hash=_text_hash(r1),
                plan=plan,
                task_id="P-EVALUATION-X",
                attempt_no=3,
            )
        _assert_request_bindings(api, run_dir, "eval-0001")
        _assert_all_records(api, run_dir)


# === SCENARIOS H-I ===


HUMAN_CHANGE = "补充离线冲突的验收标准与回滚演练步骤"


def _scenario_h_human_request_revision(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-h-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1, r2, r3, r4 = (
            _proposal_text(1),
            _proposal_text(2),
            _proposal_text(3),
            _proposal_text(4),
        )
        run_dir = _new_run_dir(root, goal=goal, proposal_text=r1)
        plan = api.default_evaluation_plan(2)
        fid1 = "eval-0001/feasibility/F01"
        fid2 = "eval-0003/feasibility/F02"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            kind = ticket["response_kind"]
            if kind == "evaluation_review":
                eval_id = ticket["evaluation_id"]
                seat = ticket["evaluation_seat"]
                specs: list[dict[str, Any]] = []
                resolutions: dict[str, str] = {}
                if seat == "feasibility":
                    if eval_id == "eval-0001":
                        specs = [
                            {
                                "seq": 1,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": FEAS_CLAIM,
                                "category": "missing_verification",
                                "missing_material": "缺少离线冲突验证步骤",
                                "required_change": "补充离线冲突验证步骤与恢复场景",
                            }
                        ]
                    elif eval_id == "eval-0002":
                        resolutions = {fid1: "unresolved"}
                    elif eval_id == "eval-0003":
                        resolutions = {fid1: "resolved"}
                        specs = [
                            {
                                "seq": 2,
                                "severity": "blocking",
                                "kind": "fixable",
                                "claim": FEAS_CLAIM_2,
                                "category": "missing_verification",
                                "missing_material": "缺少回滚演练步骤",
                                "required_change": "补充回滚演练步骤",
                            }
                        ]
                    elif eval_id == "eval-0004":
                        resolutions = {fid2: "resolved"}
                return _review_result(
                    api, ticket, findings_specs=specs, resolution_by_id=resolutions
                )
            if kind == "evaluation_revision":
                eval_id = ticket["evaluation_id"]
                if eval_id == "eval-0002" and ticket["round_no"] == 2:
                    return _author_result(
                        api,
                        ticket,
                        finding_ids=[fid1],
                        proposal_text=r3,
                        human_decision_id="hd-0001",
                    )
                if eval_id == "eval-0001" and ticket["round_no"] == 1:
                    required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                    return _author_result(api, ticket, finding_ids=required, proposal_text=r2)
                if eval_id == "eval-0003" and ticket["round_no"] == 3:
                    required = [item["finding_id"] for item in ticket["revision_request"]["items"]]
                    return _author_result(api, ticket, finding_ids=required, proposal_text=r4)
                raise AssertionError(f"#44b H 未预期作者票：{eval_id} R{ticket['round_no']}")
            raise AssertionError(f"#44b H 未知 response_kind：{kind!r}")

        def before_call_phase1(ticket: dict[str, Any], dispatcher: Dispatcher) -> None:
            label = _ticket_label(ticket)
            if label in {
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
            }:
                dispatcher.captures[label] = _capture_tree(run_dir, include_artifacts=False)

        # 阶段 1：r1 阻断 -> r2 复核 unresolved -> 无进展 NEEDS_HUMAN（R5）
        dispatch1 = Dispatcher(handle, before_call=before_call_phase1)
        runner1 = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch1,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-human",
        )
        result1 = _run_result(api, runner1, "H 阶段1 无进展")
        _ok(result1 == "NEEDS_HUMAN", f"H 阶段1 应返回 NEEDS_HUMAN，实际 {result1!r}")
        phase1_labels = [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
            "author:eval-0001:R1->proposal-0001-r2",
            "review:eval-0002:requirement:R2",
            "review:eval-0002:feasibility:R2",
            "review:eval-0002:delivery:R2",
        ]
        _ok(dispatch1.labels == phase1_labels, f"H 阶段1 dispatch 顺序不符：{dispatch1.labels!r}")
        eval1 = run_dir / "evaluations" / "eval-0001"
        eval2 = run_dir / "evaluations" / "eval-0002"
        d2 = _read_json(eval2 / "decision.json")
        api.validate_record("decision", d2)
        _ok(
            d2["outcome"] == "needs_human" and d2["rule_id"] == "R5",
            "H 阶段1 应命中 R5 needs_human",
        )
        _ok(d2["open_blocking_finding_ids"] == [fid1], "H 阶段1 open_blocking 应为 F01")
        _ok(
            d2["budget"] == {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
            f"H 阶段1 budget 不符：{d2['budget']!r}",
        )
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            "H 阶段1 needs_human 不得生成接受记录",
        )
        for label, captured in dispatch1.captures.items():
            _assert_unchanged(run_dir, captured, f"H 阶段1 捕获@{label}")

        # 人工决定追加记录：hd-0001 request_revision（不写 hd-0001.md）
        human_decision = {
            "schema_version": api.SCHEMA_VERSIONS["human_decision"],
            "human_decision_id": "hd-0001",
            "evaluation_id": "eval-0002",
            "cycle_id": CYCLE_ID,
            "round_no": 2,
            "proposal_revision_id": "proposal-0001-r2",
            "proposal_hash": _text_hash(r2),
            "decision": "request_revision",
            "reason": "人工要求继续修订一次并明确验收标准",
            "required_changes": [HUMAN_CHANGE],
            "extra_revisions": 1,
            "waivers": [],
            "conditions": [],
            "automation_decision_id": "evaldec-0002",
            "command_file": "cmd-0001.json",
            "created_at": "2026-01-01T00:00:00Z",
        }
        api.validate_record("human_decision", human_decision)
        hd_path = eval2 / "human-decisions" / "hd-0001.json"
        _write_json(hd_path, human_decision)
        _ok(not (eval2 / "human-decisions" / "hd-0001.md").exists(), "H 测试夹具不应预写 hd md")
        pre_phase2_tree = _capture_tree(run_dir, include_artifacts=False)

        # 阶段 2：检测 pending human request_revision -> 作者修订 r3 -> 轮3 R7（有效上限 3）
        #        -> 作者 r4 -> 轮4 R4 通过
        dispatch2 = Dispatcher(handle)
        runner2 = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch2,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-44b-human",
            attempt_no=2,
        )
        result2 = _run_result(api, runner2, "H 阶段2 人工追加预算")
        _ok(result2 == "PASS", f"H 阶段2 应 PASS，实际 {result2!r}")
        phase2_labels = [
            "author:eval-0002:R2->proposal-0001-r3",
            "review:eval-0003:requirement:R3",
            "review:eval-0003:feasibility:R3",
            "review:eval-0003:delivery:R3",
            "author:eval-0003:R3->proposal-0001-r4",
            "review:eval-0004:requirement:R4",
            "review:eval-0004:feasibility:R4",
            "review:eval-0004:delivery:R4",
        ]
        _ok(dispatch2.labels == phase2_labels, f"H 阶段2 dispatch 顺序不符：{dispatch2.labels!r}")
        _ok(len(dispatch2.tickets) == 8, "H 阶段2 应恰有 8 次 dispatch")

        human_author_ticket = dispatch2.tickets[0]
        _assert_author_ticket(
            api,
            human_author_ticket,
            eval_id="eval-0002",
            round_no=2,
            prior_revision_id="proposal-0001-r2",
            prior_text=r2,
            new_revision_id="proposal-0001-r3",
            expected_finding_ids=[fid1],
            attempt_no=2,
            human_decision_id="hd-0001",
            required_changes=(HUMAN_CHANGE,),
        )
        _ok(
            not (eval2 / "revision-request.json").exists(),
            "H 人工 request_revision 不得覆写/生成 eval-0002 revision-request.json",
        )
        human_author_response = _read_json(eval2 / "author-response.json")
        api.validate_record("author_response", human_author_response)
        _ok(
            human_author_response["evaluation_id"] == "eval-0002"
            and human_author_response["round_no"] == 2
            and human_author_response["proposal_revision_id"] == "proposal-0001-r3"
            and human_author_response["human_decision_id"] == "hd-0001",
            f"H 人工修订 author-response 归属/human_decision_id 不符：{human_author_response!r}",
        )
        _ok(
            human_author_response["items"][0]["finding_id"] == fid1
            and human_author_response["items"][0]["action"] == "fixed",
            "H 人工修订 author-response 应覆盖原 open blocking F01",
        )
        _ok(
            human_author_response == dispatch2.results[0]["payload"]["author_response"],
            "H 人工修订 author-response 与 dispatch 返回不一致",
        )

        for ticket, seat in zip(dispatch2.tickets[1:4], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0003",
                round_no=3,
                seat=seat,
                revision_id="proposal-0001-r3",
                proposal_hash=_text_hash(r3),
                plan=plan,
                attempt_no=2,
            )
        _ok(
            [f["id"] for f in dispatch2.tickets[2]["prior_blocking_findings"]] == [fid1],
            "H 轮3 可行性票 prior 应包含原 F01",
        )
        normal_author_ticket = dispatch2.tickets[4]
        _assert_author_ticket(
            api,
            normal_author_ticket,
            eval_id="eval-0003",
            round_no=3,
            prior_revision_id="proposal-0001-r3",
            prior_text=r3,
            new_revision_id="proposal-0001-r4",
            expected_finding_ids=[fid2],
            attempt_no=2,
        )
        for ticket, seat in zip(dispatch2.tickets[5:8], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0004",
                round_no=4,
                seat=seat,
                revision_id="proposal-0001-r4",
                proposal_hash=_text_hash(r4),
                plan=plan,
                attempt_no=2,
            )
        _ok(
            [f["id"] for f in dispatch2.tickets[6]["prior_blocking_findings"]] == [fid2],
            "H 轮4 可行性票 prior 应包含 F02",
        )
        eval3 = run_dir / "evaluations" / "eval-0003"
        eval4 = run_dir / "evaluations" / "eval-0004"
        normal_author_response = _read_json(eval3 / "author-response.json")
        api.validate_record("author_response", normal_author_response)
        _ok(
            normal_author_response["evaluation_id"] == "eval-0003"
            and normal_author_response["round_no"] == 3
            and normal_author_response["proposal_revision_id"] == "proposal-0001-r4"
            and normal_author_response["human_decision_id"] is None
            and normal_author_response["items"][0]["finding_id"] == fid2,
            f"H 轮3 常规 author-response 不符：{normal_author_response!r}",
        )

        # 各轮 plan 仍为冻结的默认计划（max_revisions=2），四轮 canonical 哈希一致
        plan_paths = [
            run_dir / "evaluations" / eval_id / "plan.json"
            for eval_id in ("eval-0001", "eval-0002", "eval-0003", "eval-0004")
        ]
        plans = [_read_json(p) for p in plan_paths]
        for p in plans:
            api.validate_record("evaluation_plan", p)
            _ok(p == plan, "H 每轮 plan.json 内容必须保持 default_evaluation_plan(2)")
        _ok(len({_canonical_hash(p) for p in plans}) == 1, "H 四轮 plan canonical 哈希应一致")

        req1, _, _ = _assert_request_bindings(api, run_dir, "eval-0001")
        req2, _, _ = _assert_request_bindings(api, run_dir, "eval-0002")
        req3, _, snap3 = _assert_request_bindings(api, run_dir, "eval-0003")
        req4, _, snap4 = _assert_request_bindings(api, run_dir, "eval-0004")
        _ok(
            [req["revisions_used"] for req in (req1, req2, req3, req4)] == [0, 1, 2, 3],
            "H 四轮 revisions_used 应为 0/1/2/3",
        )
        _ok(
            [req["proposal"]["revision_id"] for req in (req1, req2, req3, req4)]
            == [
                "proposal-0001-r1",
                "proposal-0001-r2",
                "proposal-0001-r3",
                "proposal-0001-r4",
            ],
            "H 四轮 proposal 修订序列不符",
        )
        f1 = _read_json(eval1 / "reviews" / "feasibility.json")["findings"][0]
        f2 = _read_json(eval3 / "reviews" / "feasibility.json")["findings"][0]
        _ok(
            req3["prior_blocking_findings"] == [f1],
            f"H 轮3 request prior_blocking_findings 应为原 F01：{req3['prior_blocking_findings']!r}",
        )
        _ok(
            req3["author_response"] == human_author_response
            and snap3["author_response_hash"] == _canonical_hash(human_author_response),
            "H 轮3 request/input-snapshot 应绑定人工修订 author-response",
        )
        if req3["author_response_ref"] is not None:
            _ok(
                req3["author_response_ref"] == "evaluations/eval-0002/author-response.json",
                f"H 轮3 author_response_ref 不符：{req3['author_response_ref']!r}",
            )
        _ok(
            req4["prior_blocking_findings"] == [f2],
            f"H 轮4 request prior_blocking_findings 应为 F02：{req4['prior_blocking_findings']!r}",
        )
        _ok(
            req4["author_response"] == normal_author_response
            and snap4["author_response_hash"] == _canonical_hash(normal_author_response),
            "H 轮4 request/input-snapshot 应绑定轮3 author-response",
        )
        if req4["author_response_ref"] is not None:
            _ok(
                req4["author_response_ref"] == "evaluations/eval-0003/author-response.json",
                f"H 轮4 author_response_ref 不符：{req4['author_response_ref']!r}",
            )

        d1 = _read_json(eval1 / "decision.json")
        d3 = _read_json(eval3 / "decision.json")
        d4 = _read_json(eval4 / "decision.json")
        for decision in (d1, d2, d3, d4):
            api.validate_record("decision", decision)
            OBSERVED_DECISION_OUTCOMES.add(decision["outcome"])
        _ok(d1["outcome"] == "revise" and d1["rule_id"] == "R7", "H 轮1 应 R7 revise")
        _ok(
            d1["budget"] == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"H 轮1 budget 不符：{d1['budget']!r}",
        )
        _ok(d2["outcome"] == "needs_human" and d2["rule_id"] == "R5", "H 轮2 应 R5 needs_human")
        _ok(
            d3["outcome"] == "revise" and d3["rule_id"] == "R7",
            "H 轮3 应因有进展且有效预算未耗尽→R7 revise",
        )
        _ok(
            d3["budget"] == {"max_revisions": 3, "revisions_used": 2, "revisions_remaining": 1},
            f"H 轮3 有效预算应为 2+1=3，实际 {d3['budget']!r}",
        )
        _ok(d3["open_blocking_finding_ids"] == [fid2], "H 轮3 open_blocking 应为 F02")
        _ok(
            d3["prior_finding_results"]
            == [
                {
                    "finding_id": fid1,
                    "seat": "feasibility",
                    "resolution": "resolved",
                    "closed": True,
                    "reason": "原评审经复核确认该问题已关闭",
                }
            ],
            f"H 轮3 prior_finding_results 不符：{d3['prior_finding_results']!r}",
        )
        _ok(d4["outcome"] == "pass" and d4["rule_id"] == "R4", "H 轮4 应 R4 pass")
        _ok(
            d4["budget"] == {"max_revisions": 3, "revisions_used": 3, "revisions_remaining": 0},
            f"H 轮4 有效预算/已用不符：{d4['budget']!r}",
        )
        _ok(
            d4["prior_finding_results"]
            == [
                {
                    "finding_id": fid2,
                    "seat": "feasibility",
                    "resolution": "resolved",
                    "closed": True,
                    "reason": "原评审经复核确认该问题已关闭",
                }
            ],
            f"H 轮4 prior_finding_results 不符：{d4['prior_finding_results']!r}",
        )
        _ok(
            (eval3 / "revision-request.json").is_file(),
            "H 轮3 revise 应生成 revision-request.json",
        )
        revreq3 = _read_json(eval3 / "revision-request.json")
        api.validate_record("revision_request", revreq3)
        _ok(
            [item["finding_id"] for item in revreq3["items"]] == [fid2],
            "H 轮3 revision-request 应覆盖 F02",
        )
        _ok(not (eval4 / "revision-request.json").exists(), "H 轮4 pass 不应生成 revision-request")

        for eval_id in ("eval-0001", "eval-0002", "eval-0003", "eval-0004"):
            report_path = run_dir / "evaluations" / eval_id / "evaluation.md"
            _ok(report_path.is_file(), f"H {eval_id} 缺少 evaluation.md")
            if eval_id == "eval-0002":
                _assert_report_needs_human(api, report_path, eval_id)
            else:
                _assert_report(api, report_path, eval_id)
        _ok(
            (run_dir / "targets" / "proposal-0001-r4.md").read_text(encoding="utf-8") == r4,
            "H r4 快照内容不符",
        )
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r4,
            "H artifacts/proposal.md 应更新为 r4",
        )
        acc_files = sorted((run_dir / "acceptances").glob("*.json"))
        _ok(
            [p.name for p in acc_files] == ["acceptance-0001.json"], "H 应恰有 acceptance-0001.json"
        )
        acceptance = _read_json(acc_files[0])
        api.validate_record("acceptance_record", acceptance)
        _ok(
            acceptance["evaluation_id"] == "eval-0004"
            and acceptance["decision_id"] == "evaldec-0004"
            and acceptance["proposal_revision_id"] == "proposal-0001-r4"
            and acceptance["proposal_hash"] == _text_hash(r4)
            and acceptance["acceptance_kind"] == "auto",
            f"H acceptance 应指向 r4 / eval-0004：{acceptance!r}",
        )
        # 人工决定报告不得由 runner 生成；已有 hd-0001.json 完整保留
        _ok(hd_path.is_file(), "H hd-0001.json 应保留")
        _ok(_read_json(hd_path) == human_decision, "H hd-0001.json 不得被改写")
        _ok(
            sorted(p.name for p in (eval2 / "human-decisions").iterdir()) == ["hd-0001.json"],
            "H runner 不应生成 hd-0001.md 或额外人工决定",
        )
        all_hd = sorted(
            p.relative_to(run_dir).as_posix()
            for p in (run_dir / "evaluations").glob("*/human-decisions/*")
        )
        _ok(
            all_hd == ["evaluations/eval-0002/human-decisions/hd-0001.json"],
            f"H 人工决定文件集合不符：{all_hd!r}",
        )
        # 旧轮次既有文件保持字节不变
        _assert_unchanged(run_dir, pre_phase2_tree, "H 阶段2 后旧轮次文件")
        _assert_all_records(api, run_dir)
        _assert_no_state_or_events(run_dir)

        # 通过后重复 run_attempt 幂等
        tree_after = _capture_tree(run_dir)
        result3 = _run_result(api, runner2, "H 幂等重跑")
        _ok(result3 == "PASS", f"H 幂等重跑应 PASS，实际 {result3!r}")
        _ok(len(dispatch2.tickets) == 8, "H 幂等重跑不得新增 dispatch")
        _ok(_capture_tree(run_dir) == tree_after, "H 幂等重跑后文件树应不变")


# === REVIEW-FIX SCENARIOS: partial author step, invalid existing arp, state pointer ===


def _valid_author_response(
    api: Any,
    *,
    finding_ids: list[str],
    evaluation_id: str = "eval-0001",
    round_no: int = 1,
    proposal_revision_id: str = "proposal-0001-r2",
    human_decision_id: str | None = None,
    statement: str = "预置已有作者回应",
) -> dict[str, Any]:
    response = {
        "schema_version": api.SCHEMA_VERSIONS["author_response"],
        "evaluation_id": evaluation_id,
        "cycle_id": CYCLE_ID,
        "round_no": round_no,
        "proposal_revision_id": proposal_revision_id,
        "human_decision_id": human_decision_id,
        "items": [
            {
                "finding_id": fid,
                "action": "fixed",
                "statement": statement,
                "evidence": [
                    {
                        "source": "proposal",
                        "ref": f"{proposal_revision_id}#Proposed Solution",
                        "quote": "修订后的方案已回应修改要求",
                    }
                ],
                "change_location": "## Proposed Solution",
            }
            for fid in finding_ids
        ],
    }
    api.validate_record("author_response", response)
    return response


def _forbid_dispatch(ticket: dict[str, Any], idx: int) -> Any:
    del idx
    raise AssertionError(f"#44b 不应 dispatch：{_ticket_label(ticket)}")


def _assert_no_round_two_files(eval2: Path, label: str) -> None:
    forbidden = (
        "plan.json",
        "request.json",
        "input-snapshot.json",
        "decision.json",
        "evaluation.md",
        "revision-request.json",
        "author-response.json",
    )
    if eval2.exists():
        _ok(
            all(not (eval2 / name).exists() for name in forbidden),
            f"{label}: 第二轮不得写出这些记录：{[n for n in forbidden if (eval2 / n).exists()]!r}",
        )
        reviews = eval2 / "reviews"
        _ok(
            not reviews.exists() or not any(reviews.iterdir()),
            f"{label}: 第二轮不得写出评审文件",
        )


def _prep_revise_paused(api: Any, root: Path, name: str = "run") -> dict[str, Any]:
    """建立 r1 revise 已落盘、作者步骤因 gate 暂停的 run_dir。"""
    goal = _goal_payload()
    r1, r2 = _proposal_text(1), _proposal_text(2)
    run_dir = _new_run_dir(root, name, goal=goal, proposal_text=r1)
    fid = "eval-0001/feasibility/F01"
    gate_state = {"calls": 0}

    def gate() -> bool:
        gate_state["calls"] += 1
        return gate_state["calls"] <= 3

    def handle(ticket: dict[str, Any], idx: int) -> Any:
        del idx
        _ok(
            ticket["response_kind"] == "evaluation_review",
            f"partial prep 不应派发非评审票：{ticket.get('response_kind')!r}",
        )
        specs = []
        if ticket["evaluation_id"] == "eval-0001" and ticket["evaluation_seat"] == "feasibility":
            specs = [
                {
                    "seq": 1,
                    "severity": "blocking",
                    "kind": "fixable",
                    "claim": FEAS_CLAIM,
                    "category": "missing_verification",
                    "missing_material": "缺少离线冲突验证步骤",
                    "required_change": "补充离线冲突验证步骤与恢复场景",
                    "affected_goal_or_rule": "AE-01",
                }
            ]
        return _review_result(api, ticket, findings_specs=specs)

    dispatch = Dispatcher(handle)
    runner = api.EvaluationRunner(
        run_dir=run_dir,
        idea="离线同步工具评估",
        dispatch=dispatch,
        gate=gate,
        max_revisions=2,
        run_id=f"run-{name}",
    )
    result = _run_result(api, runner, "partial prep")
    _ok(result == "PAUSED", f"partial prep 应在作者 dispatch 前暂停，实际 {result!r}")
    _ok(
        dispatch.labels
        == [
            "review:eval-0001:requirement:R1",
            "review:eval-0001:feasibility:R1",
            "review:eval-0001:delivery:R1",
        ],
        f"partial prep 只应完成 r1 三席评审，实际 {dispatch.labels!r}",
    )
    _ok(
        gate_state["calls"] == 4,
        f"partial prep 的 gate 应在三席和作者 dispatch 前各调一次，实际 {gate_state['calls']} 次",
    )
    eval1 = run_dir / "evaluations" / "eval-0001"
    decision = _read_json(eval1 / "decision.json")
    api.validate_record("decision", decision)
    _ok(
        decision["outcome"] == "revise" and decision["rule_id"] == "R7",
        "partial prep 第一轮应 R7 revise",
    )
    _ok(decision["open_blocking_finding_ids"] == [fid], "partial prep open_blocking 不符")
    _ok((eval1 / "revision-request.json").is_file(), "partial prep 应已有 revision-request.json")
    _ok((eval1 / "evaluation.md").is_file(), "partial prep 应已有 evaluation.md")
    _ok(not (eval1 / "author-response.json").exists(), "partial prep 不应已有 author-response.json")
    _ok(
        not (run_dir / "targets" / "proposal-0001-r2.md").exists(),
        "partial prep 不应已有 r2 快照",
    )
    _ok(not (run_dir / "evaluations" / "eval-0002").exists(), "partial prep 不应已有 eval-0002")
    finding = _read_json(eval1 / "reviews" / "feasibility.json")["findings"][0]
    return {
        "run_dir": run_dir,
        "eval1": eval1,
        "eval2": run_dir / "evaluations" / "eval-0002",
        "r1": r1,
        "r2": r2,
        "fid": fid,
        "finding": finding,
    }


def _scenario_review_fix_invalid_existing_arp(api: Any) -> None:
    cases: list[tuple[str, Any, bool]] = [
        (
            "wrong_coverage",
            lambda fid: _valid_author_response(
                api, finding_ids=["eval-0001/feasibility/F02"], statement="错误覆盖 F02"
            ),
            True,
        ),
        (
            "wrong_evaluation_id",
            lambda fid: _valid_author_response(
                api, finding_ids=[fid], evaluation_id="eval-0002", statement="错误评价编号"
            ),
            True,
        ),
        (
            "wrong_round_no",
            lambda fid: _valid_author_response(
                api, finding_ids=[fid], round_no=2, statement="错误轮次"
            ),
            True,
        ),
        (
            "wrong_proposal_revision_id",
            lambda fid: _valid_author_response(
                api,
                finding_ids=[fid],
                proposal_revision_id="proposal-0001-r3",
                statement="错误方案修订",
            ),
            True,
        ),
        (
            "wrong_coverage_no_snapshot",
            lambda fid: _valid_author_response(
                api, finding_ids=["eval-0001/feasibility/F02"], statement="错误覆盖且无快照"
            ),
            False,
        ),
    ]
    for case_name, builder, seed_snapshot in cases:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-44b-inv-{case_name}-") as tmp:
            root = Path(tmp)
            prep = _prep_revise_paused(api, root, "run")
            run_dir = prep["run_dir"]
            eval1, eval2 = prep["eval1"], prep["eval2"]
            fid, r2 = prep["fid"], prep["r2"]
            if seed_snapshot:
                (run_dir / "targets" / "proposal-0001-r2.md").write_text(r2, encoding="utf-8")
                (run_dir / "artifacts" / "proposal.md").write_text(r2, encoding="utf-8")
            resp = builder(fid)
            _write_json(eval1 / "author-response.json", resp)
            before = _capture_tree(run_dir)
            dispatch = Dispatcher(_forbid_dispatch)
            runner = api.EvaluationRunner(
                run_dir=run_dir,
                idea="离线同步工具评估",
                dispatch=dispatch,
                gate=lambda: True,
                max_revisions=2,
                run_id="run-invalid-existing-arp",
                attempt_no=2,
            )
            result = _run_result(api, runner, f"invalid existing arp/{case_name}")
            _ok(
                result == "FAIL_CONTRACT",
                f"invalid existing arp/{case_name}: 应返回 FAIL_CONTRACT，实际 {result!r}",
            )
            _ok(
                not dispatch.tickets,
                f"invalid existing arp/{case_name}: 校验失败前不得 dispatch",
            )
            _ok(
                _capture_tree(run_dir) == before,
                f"invalid existing arp/{case_name}: 不得改写任何已有文件或新增快照",
            )
            _assert_no_round_two_files(eval2, f"invalid existing arp/{case_name}")
            _ok(
                not (run_dir / "acceptances").exists()
                or not any((run_dir / "acceptances").iterdir()),
                f"invalid existing arp/{case_name}: 不得产生接受记录",
            )
            _ok(
                _read_json(eval1 / "author-response.json") == resp,
                f"invalid existing arp/{case_name}: 已有 author-response.json 不得被覆盖",
            )


def _scenario_review_fix_invalid_existing_arp_human(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-inv-human-") as tmp:
        root = Path(tmp)
        goal = _goal_payload()
        r1, r2 = _proposal_text(1), _proposal_text(2)
        base = root / "base"
        run_dir = _new_run_dir(base, "run", goal=goal, proposal_text=r1)
        fid = "eval-0001/requirement/F01"

        def handle(ticket: dict[str, Any], idx: int) -> Any:
            del idx
            specs = []
            if ticket["evaluation_seat"] == "requirement":
                specs = [
                    {
                        "seq": 1,
                        "severity": "blocking",
                        "kind": "owner_decision",
                        "claim": OWNER_CLAIM,
                        "category": "owner_tradeoff",
                        "required_change": "由人决定离线冲突策略",
                        "affected_goal_or_rule": "DC-01",
                    }
                ]
            return _review_result(api, ticket, findings_specs=specs)

        dispatch = Dispatcher(handle)
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-human-invalid-arp",
        )
        result = _run_result(api, runner, "human invalid arp base")
        _ok(result == "NEEDS_HUMAN", f"human invalid arp base 应 NEEDS_HUMAN，实际 {result!r}")
        eval1 = run_dir / "evaluations" / "eval-0001"
        human_decision = {
            "schema_version": api.SCHEMA_VERSIONS["human_decision"],
            "human_decision_id": "hd-0001",
            "evaluation_id": "eval-0001",
            "cycle_id": CYCLE_ID,
            "round_no": 1,
            "proposal_revision_id": "proposal-0001-r1",
            "proposal_hash": _text_hash(r1),
            "decision": "request_revision",
            "reason": "人工要求继续修订",
            "required_changes": [HUMAN_CHANGE],
            "extra_revisions": 1,
            "waivers": [],
            "conditions": [],
            "automation_decision_id": "evaldec-0001",
            "command_file": "cmd-human-invalid-arp.json",
            "created_at": "2026-01-01T00:00:00Z",
        }
        api.validate_record("human_decision", human_decision)
        _write_json(eval1 / "human-decisions" / "hd-0001.json", human_decision)

        variants = (
            (
                "wrong_coverage",
                {"finding_ids": ["eval-0001/requirement/F02"], "human_decision_id": "hd-0001"},
                True,
            ),
            (
                "wrong_coverage_no_snapshot",
                {"finding_ids": ["eval-0001/requirement/F02"], "human_decision_id": "hd-0001"},
                False,
            ),
            (
                "wrong_human_decision_id",
                {"finding_ids": [fid], "human_decision_id": "hd-0002"},
                True,
            ),
        )
        for variant, kwargs, seed_snapshot in variants:
            case = root / f"case-{variant}"
            shutil.copytree(run_dir, case)
            if seed_snapshot:
                (case / "targets" / "proposal-0001-r2.md").write_text(r2, encoding="utf-8")
                (case / "artifacts" / "proposal.md").write_text(r2, encoding="utf-8")
            resp = _valid_author_response(api, statement=f"人工路径非法回应 {variant}", **kwargs)
            _write_json(case / "evaluations" / "eval-0001" / "author-response.json", resp)
            before = _capture_tree(case)
            case_dispatch = Dispatcher(_forbid_dispatch)
            case_runner = api.EvaluationRunner(
                run_dir=case,
                idea="离线同步工具评估",
                dispatch=case_dispatch,
                gate=lambda: True,
                max_revisions=2,
                run_id="run-human-invalid-arp",
                attempt_no=2,
            )
            case_result = _run_result(api, case_runner, f"human invalid arp/{variant}")
            _ok(
                case_result == "FAIL_CONTRACT",
                f"human invalid arp/{variant}: 应 FAIL_CONTRACT，实际 {case_result!r}",
            )
            _ok(
                not case_dispatch.tickets,
                f"human invalid arp/{variant}: 校验失败前不得 dispatch",
            )
            _ok(
                _capture_tree(case) == before,
                f"human invalid arp/{variant}: 不得改写已有文件/新增快照或回应",
            )
            _assert_no_round_two_files(
                case / "evaluations" / "eval-0002", f"human invalid arp/{variant}"
            )
            _ok(
                not (case / "acceptances").exists() or not any((case / "acceptances").iterdir()),
                f"human invalid arp/{variant}: 不得产生接受记录",
            )


def _partial_author_handlers(api: Any, *, r2: str, fid: str, author_text: str) -> Any:
    def handle(ticket: dict[str, Any], idx: int) -> Any:
        del idx
        kind = ticket["response_kind"]
        if kind == "evaluation_revision":
            _ok(
                ticket.get("proposal_revision_id") == "proposal-0001-r2",
                f"partial author ticket 目标应为 r2，实际 {ticket.get('proposal_revision_id')!r}",
            )
            return _author_result(api, ticket, finding_ids=[fid], proposal_text=author_text)
        _ok(kind == "evaluation_review", f"partial 未知票类型：{kind!r}")
        resolutions = {}
        if ticket["evaluation_id"] == "eval-0002" and ticket["evaluation_seat"] == "feasibility":
            resolutions = {fid: "resolved"}
        return _review_result(api, ticket, resolution_by_id=resolutions)

    return handle


def _scenario_review_fix_partial_arp_only(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-partial-arp-") as tmp:
        root = Path(tmp)
        prep = _prep_revise_paused(api, root, "run")
        run_dir, eval1, eval2 = prep["run_dir"], prep["eval1"], prep["eval2"]
        r1, r2, fid = prep["r1"], prep["r2"], prep["fid"]
        seeded = _valid_author_response(
            api, finding_ids=[fid], statement="预置已有回应：不得被作者重试覆盖"
        )
        arp = eval1 / "author-response.json"
        _write_json(arp, seeded)
        arp_bytes = arp.read_bytes()
        _ok(not (run_dir / "targets" / "proposal-0001-r2.md").exists(), "前提：r2 快照缺失")

        dispatch = Dispatcher(_partial_author_handlers(api, r2=r2, fid=fid, author_text=r2))
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-partial-arp",
            attempt_no=2,
        )
        result = _run_result(api, runner, "partial arp only")
        _ok(result == "PASS", f"partial arp only 应最终 PASS，实际 {result!r}")
        _ok(
            dispatch.labels
            == [
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
                "review:eval-0002:feasibility:R2",
                "review:eval-0002:delivery:R2",
            ],
            f"partial arp only dispatch 顺序不符：{dispatch.labels!r}",
        )
        _assert_author_ticket(
            api,
            dispatch.tickets[0],
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            prior_text=r1,
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[fid],
            attempt_no=2,
        )
        plan = api.default_evaluation_plan(2)
        for ticket, seat in zip(dispatch.tickets[1:4], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0002",
                round_no=2,
                seat=seat,
                revision_id="proposal-0001-r2",
                proposal_hash=_text_hash(r2),
                plan=plan,
                attempt_no=2,
            )
        _ok(arp.read_bytes() == arp_bytes, "partial arp only: 已有 author-response.json 不得被覆盖")
        _ok(
            (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8") == r2,
            "partial arp only: 应补齐 r2 快照",
        )
        _ok(
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") == r2,
            "partial arp only: artifacts 副本应更新为 r2",
        )
        _ok(
            not (run_dir / "targets" / "proposal-0001-r3.md").exists(),
            "partial arp only: 不得生成 r3",
        )
        request2, _, _ = _assert_request_bindings(api, run_dir, "eval-0002")
        _ok(
            request2["proposal"]["revision_id"] == "proposal-0001-r2",
            "partial arp only: 第二轮应评 r2",
        )
        _ok(
            request2["author_response"] == seeded, "partial arp only: 下一轮 request 应使用既有回应"
        )
        decision2 = _read_json(eval2 / "decision.json")
        _ok(
            decision2["outcome"] == "pass" and decision2["rule_id"] == "R4",
            "partial arp only: 第二轮应 R4 pass",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
        _ok(
            acceptance["evaluation_id"] == "eval-0002"
            and acceptance["proposal_hash"] == _text_hash(r2),
            "partial arp only: 接受记录应指向 r2 / eval-0002",
        )
        _assert_all_records(api, run_dir)


def _scenario_review_fix_partial_snapshot_only(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-partial-snap-") as tmp:
        root = Path(tmp)
        prep = _prep_revise_paused(api, root, "run")
        run_dir, eval1, eval2 = prep["run_dir"], prep["eval1"], prep["eval2"]
        r1, r2, fid = prep["r1"], prep["r2"], prep["fid"]
        rec = api.freeze_proposal_snapshot(run_dir, r2, revision_no=2)
        api.validate_record("proposal_revision", rec)
        r2_path = run_dir / "targets" / "proposal-0001-r2.md"
        artifacts = run_dir / "artifacts" / "proposal.md"
        artifacts.write_text(r2, encoding="utf-8")
        r2_bytes = r2_path.read_bytes()
        artifacts_bytes = artifacts.read_bytes()
        _ok(not (eval1 / "author-response.json").exists(), "前提：author-response.json 缺失")

        dispatch = Dispatcher(_partial_author_handlers(api, r2=r2, fid=fid, author_text=r2))
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-partial-snap",
            attempt_no=2,
        )
        result = _run_result(api, runner, "partial snapshot only")
        _ok(result == "PASS", f"partial snapshot only 应最终 PASS，实际 {result!r}")
        _ok(
            dispatch.labels
            == [
                "author:eval-0001:R1->proposal-0001-r2",
                "review:eval-0002:requirement:R2",
                "review:eval-0002:feasibility:R2",
                "review:eval-0002:delivery:R2",
            ],
            f"partial snapshot only dispatch 顺序不符：{dispatch.labels!r}",
        )
        _ok(
            [lbl for lbl in dispatch.labels if lbl.startswith("author:")]
            == ["author:eval-0001:R1->proposal-0001-r2"],
            "partial snapshot only: 作者票必须针对 r2，不得跳过到 r3",
        )
        _assert_author_ticket(
            api,
            dispatch.tickets[0],
            eval_id="eval-0001",
            round_no=1,
            prior_revision_id="proposal-0001-r1",
            allowed_prior_texts=(r1, r2),
            new_revision_id="proposal-0001-r2",
            expected_finding_ids=[fid],
            attempt_no=2,
        )
        plan = api.default_evaluation_plan(2)
        for ticket, seat in zip(dispatch.tickets[1:4], SEATS, strict=True):
            _assert_review_ticket(
                api,
                ticket,
                eval_id="eval-0002",
                round_no=2,
                seat=seat,
                revision_id="proposal-0001-r2",
                proposal_hash=_text_hash(r2),
                plan=plan,
                attempt_no=2,
            )
        _ok(r2_path.read_bytes() == r2_bytes, "partial snapshot only: 已有 r2 快照字节不得改变")
        _ok(
            artifacts.read_bytes() == artifacts_bytes,
            "partial snapshot only: artifacts 不应被无谓改写",
        )
        _ok(
            not (run_dir / "targets" / "proposal-0001-r3.md").exists(),
            "partial snapshot only: 不得生成 r3",
        )
        arp = _read_json(eval1 / "author-response.json")
        api.validate_record("author_response", arp)
        _ok(
            arp["evaluation_id"] == "eval-0001"
            and arp["round_no"] == 1
            and arp["proposal_revision_id"] == "proposal-0001-r2"
            and [i["finding_id"] for i in arp["items"]] == [fid],
            f"partial snapshot only: 回应归属/覆盖不符：{arp!r}",
        )
        request2, _, _ = _assert_request_bindings(api, run_dir, "eval-0002")
        _ok(
            request2["proposal"]["revision_id"] == "proposal-0001-r2",
            "partial snapshot only: 第二轮应评 r2",
        )
        _ok(
            request2["author_response"] == arp,
            "partial snapshot only: 下一轮 request 应绑定新写回应",
        )
        decision2 = _read_json(eval2 / "decision.json")
        _ok(
            decision2["outcome"] == "pass" and decision2["rule_id"] == "R4",
            "partial snapshot only: 第二轮应 R4 pass",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
        _ok(
            acceptance["evaluation_id"] == "eval-0002"
            and acceptance["proposal_hash"] == _text_hash(r2),
            "partial snapshot only: 接受记录应指向 r2 / eval-0002",
        )
        _assert_all_records(api, run_dir)


def _scenario_review_fix_partial_snapshot_mismatch(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-partial-mismatch-") as tmp:
        root = Path(tmp)
        prep = _prep_revise_paused(api, root, "run")
        run_dir, eval1, eval2 = prep["run_dir"], prep["eval1"], prep["eval2"]
        r2, fid = prep["r2"], prep["fid"]
        api.freeze_proposal_snapshot(run_dir, r2, revision_no=2)
        (run_dir / "artifacts" / "proposal.md").write_text(r2, encoding="utf-8")
        before = _capture_tree(run_dir)
        wrong_text = _proposal_text(3)
        _ok(_text_hash(wrong_text) != _text_hash(r2), "前提：返回内容哈希应与已有 r2 快照不同")

        dispatch = Dispatcher(_partial_author_handlers(api, r2=r2, fid=fid, author_text=wrong_text))
        runner = api.EvaluationRunner(
            run_dir=run_dir,
            idea="离线同步工具评估",
            dispatch=dispatch,
            gate=lambda: True,
            max_revisions=2,
            run_id="run-partial-mismatch",
            attempt_no=2,
        )
        result = _run_result(api, runner, "partial snapshot mismatch")
        _ok(
            result == "FAIL_CONTRACT",
            f"partial snapshot mismatch 应 FAIL_CONTRACT，实际 {result!r}",
        )
        _ok(
            dispatch.labels == ["author:eval-0001:R1->proposal-0001-r2"],
            f"partial snapshot mismatch 只应派作者票一次，实际 {dispatch.labels!r}",
        )
        _ok(
            _capture_tree(run_dir) == before,
            "partial snapshot mismatch 不得改写已有 r2 快照/任何文件或新增回应",
        )
        _ok(
            not (eval1 / "author-response.json").exists(),
            "partial snapshot mismatch 不得写 author-response",
        )
        _ok(
            not (run_dir / "targets" / "proposal-0001-r3.md").exists(),
            "partial snapshot mismatch 不得生成 r3",
        )
        _assert_no_round_two_files(eval2, "partial snapshot mismatch")
        _ok(
            not (run_dir / "acceptances").exists() or not any((run_dir / "acceptances").iterdir()),
            "partial snapshot mismatch 不得产生接受记录",
        )


def _scenario_e_resolve_state_pointer(api: Any) -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-44b-resolve-state-") as tmp:
        root = Path(tmp)
        base = root / "base"
        _ok(
            _run_simple_pass(api, base, run_id="run-resolve-state") == "PASS",
            "state resolve base 未通过",
        )
        r1 = _proposal_text(1)
        h = _text_hash(r1)

        def full_state(**overrides: Any) -> dict[str, Any]:
            evaluation: dict[str, Any] = {
                "cycle_id": CYCLE_ID,
                "status": "accepted",
                "current_round": 1,
                "current_evaluation_id": "eval-0001",
                "current_proposal_revision_id": "proposal-0001-r1",
                "current_proposal_hash": h,
                "last_decision_id": "evaldec-0001",
                "current_acceptance_id": "acceptance-0001",
                "revisions_used": 0,
                "max_revisions": 2,
            }
            evaluation.update(overrides)
            return {"evaluation": evaluation}

        # 完整正确指针 -> 正常返回
        good = root / "good-state"
        shutil.copytree(base, good)
        _write_json(good / "state.json", full_state())
        resolved = api.resolve_accepted_proposal(good)
        _ok(
            resolved["acceptance"]["acceptance_id"] == "acceptance-0001"
            and resolved["proposal"]["revision_id"] == "proposal-0001-r1"
            and resolved["proposal_text"] == r1,
            "state resolve 正确指针应返回 acceptance/proposal",
        )

        cases: list[tuple[str, Any]] = []

        def add_case(name: str, mutator: Any) -> None:
            cases.append((name, mutator))

        def c_filename_id_mismatch(case: Path) -> None:
            ap = case / "acceptances" / "acceptance-0001.json"
            acc = _read_json(ap)
            acc["acceptance_id"] = "acceptance-0002"
            _write_json(ap, acc)

        def c_pointer_file_record_mismatch(case: Path) -> None:
            _write_json(
                case / "state.json",
                full_state(current_acceptance_id="acceptance-0002"),
            )
            shutil.copyfile(
                case / "acceptances" / "acceptance-0001.json",
                case / "acceptances" / "acceptance-0002.json",
            )

        def c_pointer_record_id_mismatch(case: Path) -> None:
            ap = case / "acceptances" / "acceptance-0001.json"
            acc = _read_json(ap)
            acc["acceptance_id"] = "acceptance-0002"
            _write_json(ap, acc)
            _write_json(case / "state.json", full_state(current_acceptance_id="acceptance-0001"))

        def c_pointer_missing_file(case: Path) -> None:
            _write_json(
                case / "state.json",
                full_state(current_acceptance_id="acceptance-0002"),
            )

        def c_state_no_evaluation(case: Path) -> None:
            _write_json(case / "state.json", {"status": "completed"})

        def c_state_empty_evaluation(case: Path) -> None:
            _write_json(case / "state.json", {"evaluation": {}})

        def c_state_missing_pointer_fields(case: Path) -> None:
            _write_json(
                case / "state.json",
                {"evaluation": {"status": "accepted", "current_acceptance_id": "acceptance-0001"}},
            )

        def c_state_missing_acceptance_pointer(case: Path) -> None:
            _write_json(
                case / "state.json",
                {
                    "evaluation": {
                        "status": "accepted",
                        "current_proposal_revision_id": "proposal-0001-r1",
                        "current_proposal_hash": h,
                    }
                },
            )

        def c_state_proposal_rev_mismatch(case: Path) -> None:
            _write_json(
                case / "state.json",
                full_state(current_proposal_revision_id="proposal-0001-r2"),
            )

        def c_state_proposal_hash_mismatch(case: Path) -> None:
            _write_json(
                case / "state.json",
                full_state(current_proposal_hash="sha256:" + "0" * 64),
            )

        for name, mutator in (
            ("filename_record_id_mismatch", c_filename_id_mismatch),
            ("pointer_file_record_mismatch", c_pointer_file_record_mismatch),
            ("pointer_record_id_mismatch", c_pointer_record_id_mismatch),
            ("pointer_missing_file", c_pointer_missing_file),
            ("state_no_evaluation", c_state_no_evaluation),
            ("state_empty_evaluation", c_state_empty_evaluation),
            ("state_missing_pointer_fields", c_state_missing_pointer_fields),
            ("state_missing_acceptance_pointer", c_state_missing_acceptance_pointer),
            ("state_proposal_rev_mismatch", c_state_proposal_rev_mismatch),
            ("state_proposal_hash_mismatch", c_state_proposal_hash_mismatch),
        ):
            add_case(name, mutator)

        for name, mutator in cases:
            case = root / f"case-{name}"
            shutil.copytree(base, case)
            mutator(case)
            _expect_contract_error(
                api,
                lambda case=case: api.resolve_accepted_proposal(case),
                f"state resolve/{name}",
            )


def _scenario_i_global_invariants(api: Any) -> None:
    del api
    _ok(
        OBSERVED_RUN_RETURNS == ALLOWED_RUN_RETURNS,
        f"I run_attempt 返回值覆盖不全：{sorted(OBSERVED_RUN_RETURNS)!r}",
    )
    _ok(
        OBSERVED_DECISION_OUTCOMES <= {"pass", "revise", "needs_human"},
        f"I 自动决定 outcome 出现闭集外值：{sorted(OBSERVED_DECISION_OUTCOMES)!r}",
    )
    _ok(
        OBSERVED_DECISION_OUTCOMES == {"pass", "revise", "needs_human"},
        f"I 应覆盖 pass/revise/needs_human 三种自动结论：{sorted(OBSERVED_DECISION_OUTCOMES)!r}",
    )
    _ok("terminate" not in OBSERVED_RUN_RETURNS, "I 自动路径永不返回 terminate")
    _ok("terminate" not in OBSERVED_DECISION_OUTCOMES, "I 自动决定永不输出 terminate")


def main() -> int:
    api = evaluation
    _require_api(api)
    _scenario_a_first_round_pass(api)
    _scenario_b_revise_then_pass(api)
    _scenario_c1_owner_decision(api)
    _scenario_c2_no_progress(api)
    _scenario_c3_budget_exhausted(api)
    _scenario_d_technical_failures(api)
    _scenario_e_freeze_and_runner_immutability(api)
    _scenario_e_resolve(api)
    _scenario_e_resolve_state_pointer(api)
    _scenario_f_idempotency(api)
    _scenario_g_binding_rejections(api)
    _scenario_h_human_request_revision(api)
    _scenario_review_fix_invalid_existing_arp(api)
    _scenario_review_fix_invalid_existing_arp_human(api)
    _scenario_review_fix_partial_arp_only(api)
    _scenario_review_fix_partial_snapshot_only(api)
    _scenario_review_fix_partial_snapshot_mismatch(api)
    _ok(bool(OBSERVED_REVIEW_TICKETS), "未观察到任何评审 dispatch 票")
    for label, ticket in OBSERVED_REVIEW_TICKETS:
        _assert_review_prompt_binds_target_hash(ticket, f"dispatch {label}")
    _scenario_i_global_invariants(api)
    print(
        "OK #44b evaluation-runner：冻结/三席独立/裁决/返工/人工追加预算/"
        "技术失败重试/gate 暂停/不可变/E16/E17/E18 全部通过"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001 - baseline/contract errors become clear red
        raise AssertionError(f"#44b 未实现或契约不符：{type(exc).__name__}: {exc}") from None
