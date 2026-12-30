"""Human ``evaluation-decision`` helpers (spec-evaluation §4.12–4.13, §7).

Internal only. The orchestrator owns state transitions, events and sealing;
this module validates semantic preconditions and builds/writes the immutable
``HumanDecision`` and ``AcceptanceRecord`` files.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ... import evaluation as _ev
from . import control as _control

EVALUATION_TASK_ID = "P-EVALUATION"
_HD_RE = re.compile(r"hd-(\d{4})\.json")
_ACC_RE = re.compile(r"acceptance-(\d{4})\.json")


def find_task(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the ``P-EVALUATION`` task item, if present."""
    for task in state.get("tasks") or []:
        if isinstance(task, dict) and task.get("id") == EVALUATION_TASK_ID:
            return task
    return None


def _evaluation_dir(run_dir: Path, evaluation_id: str) -> Path:
    return run_dir / "evaluations" / evaluation_id


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_decision(run_dir: Path, evaluation_id: str) -> dict[str, Any] | None:
    """Return the validated automatic ``decision.json`` for *evaluation_id*."""
    record = _read_json(_evaluation_dir(run_dir, evaluation_id) / "decision.json")
    if not isinstance(record, dict) or record.get("evaluation_id") != evaluation_id:
        return None
    try:
        _ev.validate_record("decision", record)
    except ValueError:
        return None
    return record


def semantic_rejection(
    state: Mapping[str, Any], run_dir: Path, payload: Mapping[str, Any]
) -> tuple[str, str] | None:
    """Return ``(code, message)`` when the command cannot apply (no mutation)."""
    eid, decision_type = str(payload["evaluation_id"]), str(payload["decision"])
    required = list(payload["required_changes"])
    task = find_task(state)
    running = any(
        isinstance(t, Mapping)
        and t.get("task_id") == EVALUATION_TASK_ID
        and t.get("status") == "RUNNING"
        for t in state.get("tickets") or []
    )
    if running or (isinstance(task, Mapping) and task.get("status") == "RUNNING"):
        return ("TASK_RUNNING", f"{EVALUATION_TASK_ID} still has a RUNNING ticket")
    ev = state.get("evaluation")
    if not isinstance(ev, Mapping) or ev.get("current_evaluation_id") != eid:
        return ("EVALUATION_NOT_FOUND", f"state.evaluation 缺少当前评价 {eid}")
    if not _evaluation_dir(run_dir, eid).is_dir():
        return ("EVALUATION_NOT_FOUND", f"evaluations/{eid}/ 不存在")
    waiting = ev.get("waiting_human")
    if not isinstance(waiting, Mapping) or waiting.get("evaluation_id") != eid:
        return ("EVALUATION_NOT_WAITING_HUMAN", f"{eid} 不在等待人工决定")
    reason = waiting.get("reason")
    decision = load_decision(run_dir, eid)
    quality = decision is not None and decision.get("outcome") == "needs_human"
    if decision_type == "retry_evaluation":
        if reason != "execution_failed":
            return (
                "EVALUATION_NOT_EXECUTION_FAILED",
                f"{eid} 不是执行失败等待，不能 retry_evaluation",
            )
    elif decision_type in {"accept", "request_revision"}:
        if reason != "needs_human" or not quality:
            return (
                "EVALUATION_INCOMPLETE",
                f"{eid} 评价未完成（reason={reason!r}），不能 {decision_type}",
            )
    if decision_type == "request_revision" and not required:
        return ("REQUEST_CHANGES_REQUIRED", "request_revision 必须给出 required_changes")
    open_ids = decision["open_blocking_finding_ids"] if decision is not None else []
    if decision_type == "accept" and open_ids and not required:
        return (
            "ACCEPT_CONDITIONS_REQUIRED",
            "该轮仍有 open blocking findings；accept 必须给出 required_changes",
        )
    return None


def _findings_by_id(run_dir: Path, evaluation_id: str) -> dict[str, dict[str, Any]]:
    eval_dir = _evaluation_dir(run_dir, evaluation_id)
    found: dict[str, dict[str, Any]] = {}
    reviews_dir = eval_dir / "reviews"
    for path in sorted(reviews_dir.glob("*.json")) if reviews_dir.is_dir() else []:
        review = _read_json(path)
        findings = review.get("findings") if isinstance(review, Mapping) else None
        for item in findings if isinstance(findings, list) else []:
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                found.setdefault(item["id"], dict(item))
    request = _read_json(eval_dir / "request.json")
    prior = request.get("prior_blocking_findings") if isinstance(request, Mapping) else None
    for item in prior if isinstance(prior, list) else []:
        if isinstance(item, Mapping) and isinstance(item.get("id"), str):
            found.setdefault(item["id"], dict(item))
    return found


def _next_number(base: Path, glob: str, pattern: re.Pattern[str]) -> int:
    numbers: set[int] = set()
    for path in base.glob(glob) if base.is_dir() else []:
        if not path.is_file():
            continue
        match = pattern.fullmatch(path.name)
        if match is not None:
            numbers.add(int(match.group(1)))
    return max(numbers, default=0) + 1


def render_human_decision_md(record: Mapping[str, Any]) -> str:
    """Render the fixed-heading ``hd-NNNN.md`` report (spec-evaluation §4.12)."""
    waiver_lines = [
        f"- {w['finding_id']}：接受风险：{w['accepted_risk']}；理由：{w['reason']}；"
        f"条件：{'；'.join(w['conditions']) or '无'}"
        for w in record["waivers"]
    ] or ["- 无。"]
    changes = "\n".join(f"- {item}" for item in record["required_changes"]) or "- 无。"
    return (
        "# 人工决定报告\n\n## 决定\n\n"
        f"- 决定编号：{record['human_decision_id']}\n"
        f"- 评价编号：{record['evaluation_id']}\n"
        f"- 决定：{record['decision']}\n\n"
        f"## 理由\n\n{record['reason']}\n\n"
        "## 豁免的问题与接受的风险\n\n" + "\n".join(waiver_lines) + "\n\n"
        "## 下游约束\n\n" + changes + "\n\n"
        "## 对应自动评价\n\n"
        f"- 评价编号：{record['evaluation_id']}\n"
        f"- 轮次：{record['round_no']}\n"
        f"- 自动决定编号：{record['automation_decision_id'] or '无。'}\n"
    )


def _json_text(record: Mapping[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _write_new(path: Path, text: str) -> None:
    """Atomically create *path*; never overwrite an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"refusing to overwrite {path}")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")
        _control._replace_with_retry(Path(temp_name), path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def write_records(
    run_dir: Path, state: Mapping[str, Any], payload: Mapping[str, Any], command_file: str
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """Validate and atomically write HumanDecision (+md) and AcceptanceRecord."""
    eid, kind = str(payload["evaluation_id"]), str(payload["decision"])
    reason = str(payload["reason"])
    required = [str(item) for item in payload["required_changes"]]
    decision = load_decision(run_dir, eid)
    ev = state["evaluation"]
    waiting = ev["waiting_human"]
    created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    if decision is not None:
        round_no = decision["round_no"]
        revision = decision["target"]["proposal_revision_id"]
        digest = decision["target"]["content_hash"]
        cycle, automation = decision["cycle_id"], decision["decision_id"]
    else:
        round_no = int(waiting.get("round_no") or ev.get("current_round") or 1)
        revision, digest = waiting.get("proposal_revision_id"), waiting.get("proposal_hash")
        cycle, automation = ev.get("cycle_id") or "ecycle-0001", None
    eval_dir = _evaluation_dir(run_dir, eid)
    hd_dir = eval_dir / "human-decisions"
    hd_id = f"hd-{_next_number(run_dir / 'evaluations', '*/human-decisions/hd-*.json', _HD_RE):04d}"
    waivers: list[dict[str, Any]] = []
    waived: list[dict[str, Any]] = []
    acceptance: dict[str, Any] | None = None
    acceptance_path: Path | None = None
    if kind == "accept":
        if decision is None:
            raise _ev.EvaluationContractError("accept 需要该轮的 decision.json")
        findings = _findings_by_id(run_dir, eid)
        for fid in decision["open_blocking_finding_ids"]:
            if (finding := findings.get(fid)) is None:
                raise _ev.EvaluationContractError(f"找不到阻断项：{fid}")
            waiver = {"finding_id": fid}
            waiver.update(reason=reason, accepted_risk=finding["claim"], conditions=required)
            waivers.append(waiver)
            row = {"finding_id": fid, "seat": finding["seat"], "claim": finding["claim"]}
            row.update(risk=finding["claim"], reason=reason, conditions=required)
            waived.append(row)
        request = _read_json(eval_dir / "request.json")
        if not isinstance(request, Mapping):
            raise _ev.EvaluationContractError("accept 需要该轮的 request.json")
        _ev.validate_record("evaluation_request", request)
        advisory = []
        for fid in decision["advisory_finding_ids"]:
            if (finding := findings.get(fid)) is None:
                raise _ev.EvaluationContractError(f"找不到建议项：{fid}")
            row = {"finding_id": fid}
            row.update(seat=finding["seat"], claim=finding["claim"])
            row["required_change"] = finding["required_change"]
            advisory.append(row)
        acc_id = (
            f"acceptance-{_next_number(run_dir / 'acceptances', 'acceptance-*.json', _ACC_RE):04d}"
        )
        acceptance = {
            "schema_version": _ev.SCHEMA_VERSIONS["acceptance_record"],
            "acceptance_id": acc_id,
            "cycle_id": cycle,
            "evaluation_id": eid,
            "decision_id": decision["decision_id"],
            "human_decision_id": hd_id,
            "acceptance_kind": "human_waiver" if waived else "human",
            "proposal_revision_id": revision,
            "proposal_hash": digest,
            "proposal_path": f"targets/{revision}.md",
            "goal_ref": dict(request["goal_ref"]),
            "waived_blocking_findings": waived,
            "conditions": list(required),
            "advisory_findings": advisory,
            "accepted_at": created_at,
        }
        _ev.validate_record("acceptance_record", acceptance)
        acceptance_path = run_dir / "acceptances" / f"{acc_id}.json"
    human_decision: dict[str, Any] = {
        "schema_version": _ev.SCHEMA_VERSIONS["human_decision"],
        "human_decision_id": hd_id,
        "evaluation_id": eid,
        "cycle_id": cycle,
        "round_no": round_no,
        "proposal_revision_id": revision,
        "proposal_hash": digest,
        "decision": kind,
        "reason": reason,
        "required_changes": required,
        "extra_revisions": 1 if kind == "request_revision" else 0,
        "waivers": waivers,
        "conditions": list(required) if kind == "accept" else [],
        "automation_decision_id": automation,
        "command_file": command_file,
        "created_at": created_at,
    }
    _ev.validate_record("human_decision", human_decision)
    json_path, md_path = hd_dir / f"{hd_id}.json", hd_dir / f"{hd_id}.md"
    paths = [json_path, md_path] + ([acceptance_path] if acceptance_path is not None else [])
    for path in paths:
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")
    _write_new(json_path, _json_text(human_decision))
    _write_new(md_path, render_human_decision_md(human_decision))
    if acceptance is not None:
        assert acceptance_path is not None
        _write_new(acceptance_path, _json_text(acceptance))
    return human_decision, acceptance, decision
