"""Deterministic planning executor (G-77) for the model-less walking skeleton.

Implements the ``ExecutorAdapter`` port (G-34) as a direct, in-process executor
(D-008): it returns the unified envelope (D-026) with the document as payload;
the orchestrator — not the executor — writes the artifact (spec-doc-contracts
§3.0). Documents carry the §2 frontmatter and §3 fixed headings.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...contracts._internal.schema import check_test_document

#: task id -> (artifact, doc type, author role, upstream task ids)
PLANNING_DOCS: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "P-DISCUSSION": ("discussion.md", "discussion", "orchestrator", ()),
    "P-PROPOSAL": ("proposal.md", "proposal", "pm", ("P-DISCUSSION",)),
    "P-REQUIREMENT": ("requirement.md", "requirement", "pm", ("P-PROPOSAL", "P-DISCUSSION")),
    "P-SPEC": ("spec.md", "spec", "pm", ("P-REQUIREMENT",)),
    "P-DESIGN": ("design.md", "design", "architect", ("P-SPEC",)),
    "P-TEST": ("test.md", "test", "tester", ("P-SPEC",)),
    "P-TASK": ("task.md", "task", "planner", ("P-DESIGN", "P-TEST")),
}

# Fixed bodies from spec-doc-contracts §3: exact headings and required fields.
_BODIES: dict[str, str] = {
    "P-PROPOSAL": (
        "## Context\n\n从一句想法出发，先验证编排链路。\n\n## Proposed Solution\n\n代码内置固定模板。\n\n"
        "## ROI\n\n收益覆盖成本。\n\n## 决策依据\n\n接受占位文档风险。\n"
    ),
    "P-REQUIREMENT": (
        "## 背景与目标\n\n验证 se run。\n\n## 核心用户故事\n\n### REQ-01\n\n一条命令跑完一次 run。\n\n"
        "## Out of Scope\n\n真实模型。\n\n## 验收标准\n\n### AC-01\n\nstatus == completed。\n"
    ),
    "P-SPEC": (
        "## 1. 接口定义\n\nse run --idea <text>。\n\n## 2. 业务状态机与规则\n\nrunning → completed。\n\n"
        "## 3. 边界条件与错误码\n\n配置错误 → failed。\n"
    ),
    "P-DESIGN": (
        "## 1. 架构总览\n\nCLI → Orchestrator → GraphBuilder → RunStore。\n\n"
        "## 2. 模块划分与依赖\n\nsrc/se/orchestrator/_internal。\n\n## 3. 核心数据结构\n\nstate.json / graph.json。\n"
    ),
    "P-TEST": (
        "### TC-01\n\nrequirement: REQ-01\npreconditions: 临时目录\ninput: se run\nexpected: completed\n"
        'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
        'probe_cmd: python -c "import subprocess, sys; r = subprocess.run('
        "[sys.executable, 'src/app.py'], capture_output=True, text=True); "
        'sys.exit(r.returncode)"\n'
    ),
    "P-TASK": (
        "## Phase 1\n\n- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
        "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; retry-limit: 3; scope: app -->\n"
    ),
}


def _version(run_dir: Path, task_id: str) -> str | None:
    path = run_dir / "artifacts" / PLANNING_DOCS[task_id][0]
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("version: "):
            return line.removeprefix("version: ").strip()
    return None


def _render(task_id: str, run_dir: Path, created_at: str) -> str:
    artifact, doc_type, role, upstream = PLANNING_DOCS[task_id]
    depends = [
        f"{PLANNING_DOCS[dep][1]}@{version}"
        for dep in upstream
        if (version := _version(run_dir, dep)) is not None
    ]

    def assemble(version: str) -> str:
        head = (
            f"---\ndoc_id: {doc_type}\ntype: {doc_type}\ndoc_status: draft\n"
            f"version: {version}\ndepends_on: [{', '.join(depends)}]\n"
            f"author_role: {role}\ncreated_at: {created_at}\n---\n\n"
        )
        return "\n".join(line.rstrip() for line in (head + _BODIES[task_id]).splitlines())

    without_version = "\n".join(
        line for line in assemble("").splitlines() if not line.startswith("version:")
    )
    return assemble(hashlib.sha256(without_version.encode("utf-8")).hexdigest()[:8])


def _goal_response(ticket: Mapping[str, Any]) -> Mapping[str, Any]:
    match = re.search(r"一句话想法[：:]\s*(.+)", str(ticket.get("prompt") or ""))
    idea = match.group(1).strip() if match and match.group(1).strip() else "离线默认目标"
    payload: dict[str, Any] = {"schema_version": "se.evaluation.goal.v1", "goal_id": "goal-0001"}
    payload.update(idea=idea, scope={"in": ["规划任务链与评价门"], "out": ["真实模型联调"]})
    payload["confirmed_goals"] = [{"id": "G-01", "statement": "验证离线规划与评价闭环。"}]
    payload["constraints"] = [{"id": "CON-01", "statement": "全部验证离线、确定性执行。"}]
    payload["decision_criteria"] = [{"id": "DC-01", "statement": "记录可追溯且封存不可变。"}]
    payload["acceptance_expectations"] = [{"id": "AE-01", "statement": "有效接受记录解锁需求。"}]
    payload.update(clarifications=[], open_questions=[])
    result: Any = {"files_modified": [], "evidence": [{"type": "goal"}]}
    result.update(payload=payload, self_report="deterministic goal snapshot")
    return {"returncode": 0, "pid": None, "result": result}


def _evaluation_review(ticket: Mapping[str, Any]) -> dict[str, Any]:
    req = ticket["request"]
    seat = str(ticket.get("evaluation_seat") or "requirement")
    prop, plan_ref = req["proposal"], req["plan_ref"]
    eid, round_no, rid = req["evaluation_id"], int(req["round_no"]), prop["revision_id"]
    evidence = [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "已按修改要求修订"}]
    prior_reviews = []
    for f in req.get("prior_blocking_findings") or []:
        if f["seat"] == seat and f["severity"] == "blocking" and f["status"] == "open":
            entry = {"finding_id": f["id"], "resolution": "resolved"}
            entry.update(reason="离线确定性复核：新修订已解决。", evidence=evidence)
            prior_reviews.append(entry)
    review: dict[str, Any] = {"schema_version": "se.evaluation.review.v1", "status": "complete"}
    review.update(evaluation_id=eid, cycle_id=req["cycle_id"], round_no=round_no)
    review.update(review_id=f"{eid}/{seat}/R{round_no}", seat=seat)
    review["target"] = {"proposal_revision_id": rid, "content_hash": prop["content_hash"]}
    review["plan_ref"] = {"plan_id": plan_ref["plan_id"], "content_hash": plan_ref["content_hash"]}
    review.update(findings=[], prior_finding_reviews=prior_reviews, notes=[])
    return review


def _evaluation_revision(ticket: Mapping[str, Any]) -> dict[str, Any]:
    rid = str(ticket.get("proposal_revision_id") or "")
    prior = str(ticket.get("prior_proposal") or "").rstrip()
    content = prior + f"\n\n修订说明（{rid}）：已按修改要求更新方案内容。\n"
    evidence = [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "已修订"}]
    items = []
    for item in (ticket.get("revision_request") or {}).get("items") or []:
        if not isinstance(item, Mapping) or not item.get("finding_id"):
            continue
        fid = str(item["finding_id"])
        entry: Any = {"finding_id": fid, "action": "fixed"}
        entry["change_location"] = "## Proposed Solution"
        entry.update(statement=f"已修复 {fid} 并更新方案。", evidence=evidence)
        items.append(entry)
    response: Any = {"schema_version": "se.evaluation.author_response.v1", "items": items}
    response.update(evaluation_id=str(ticket.get("evaluation_id") or ""), proposal_revision_id=rid)
    response.update(cycle_id=str(ticket.get("cycle_id") or "ecycle-0001"))
    response["round_no"] = int(ticket.get("round_no") or 1)
    response["human_decision_id"] = ticket.get("human_decision_id")
    return {"proposal_content": content, "author_response": response}


def _discussion_response(ticket: Mapping[str, Any]) -> Mapping[str, Any]:
    """Deterministic speech envelope for the offline default discussion role."""
    role = str(ticket.get("role") or "pm")
    round_no = int(ticket.get("round") or 1)
    uid = str(ticket.get("utterance_id") or f"{role}-R{round_no}")
    transcript = str(ticket.get("discussion_transcript") or "")
    prior = re.findall(r"^###\s+([a-z]+-R\d+)\s*$", transcript, re.M)
    payload = {
        "claim": f"{role} 主张：第 {round_no} 轮按最小闭环推进。",
        "evidence": [
            {
                "ref": "docs/spec-execution.md#4.6",
                "quote": "一次发言 = 一次 discussion 票派发",
            }
        ],
        "risk": "",
        "response_to": prior[-1] if prior else None,
        "stop": False,
    }
    return {
        "returncode": 0,
        "pid": None,
        "result": {
            "files_modified": [],
            "evidence": [],
            "payload": payload,
            "self_report": f"deterministic discussion speech {uid}",
        },
    }


def _verify_discussion(text: str) -> bool:
    """C-domain gate for discussion.md (spec-doc-contracts §3.8)."""
    required = (
        "doc_id: discussion",
        "type: discussion",
        "author_role: orchestrator",
        "doc_status:",
        "version:",
        "depends_on:",
        "created_at:",
    )
    if not (text.startswith("---\n") and all(field in text for field in required)):
        return False
    if re.search(r"^## open_questions\s*$", text, re.M) is None:
        return False
    tail = text.split("## open_questions", 1)[1]
    if not tail.strip() or re.search(r"^## ", tail, re.M) is not None:
        return False
    ids = re.findall(r"^###\s+([a-z]+-R\d+)\s*$", text, re.M)
    if not ids or len(ids) != len(set(ids)):
        return False
    for field in ("claim:", "evidence:", "risk:", "response_to:", "stop:"):
        if field not in text:
            return False
    return True


_PHASE_HEADING = re.compile(r"^## Phase (\S+)\s*$")
_TASK_ITEM_LINE = re.compile(r"^- \[ \] (\S+)(?:\s|$)")
_T_PREFIXED_TASK_ID = re.compile(r"^T(\d+)(?=$|[.\-_\s])", re.IGNORECASE)


def _task_phase_ids_consistent(text: str) -> bool:
    """Numeric phases and ``T<number>.<seq>`` ids must not contradict each other.

    Phase count and names stay content-driven: named phases accept any unique id,
    and a numeric phase only constrains ids that opt into the ``T<n>.<seq>`` shape.
    """
    phase: str | None = None
    for line in text.splitlines():
        heading = _PHASE_HEADING.fullmatch(line)
        if heading is not None:
            phase = heading.group(1)
            continue
        item = _TASK_ITEM_LINE.match(line)
        if item is None or phase is None or not phase.isdigit():
            continue
        id_prefix = _T_PREFIXED_TASK_ID.match(item.group(1))
        if id_prefix is not None and int(id_prefix.group(1)) != int(phase):
            return False
    return True


class PlanningExecutor:
    """Direct executor (G-77) rendering deterministic planning documents."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        # A direct executor has no child process, so no pid is reported (D-008).
        del on_start
        if ticket.get("kind") == "discussion":
            return _discussion_response(ticket)
        response_kind = ticket.get("response_kind")
        if response_kind == "goal" or ticket.get("task_id") == "P-GOAL":
            return _goal_response(ticket)
        if response_kind in {"evaluation_review", "evaluation_revision"}:
            maker = (
                _evaluation_review if response_kind == "evaluation_review" else _evaluation_revision
            )
            result: Any = {"files_modified": [], "evidence": []}
            result.update(payload=maker(ticket), self_report=f"deterministic {response_kind}")
            return {"returncode": 0, "pid": None, "result": result}
        if ticket.get("role") == "reviewer":
            return {
                "returncode": 0,
                "pid": None,
                "result": {
                    "files_modified": [],
                    "evidence": [
                        {
                            "type": "review",
                            "ref": "offline-reviewer",
                            "summary": "deterministic PASSED",
                        }
                    ],
                    "payload": {
                        "verdict": "PASSED",
                        "rubric": [
                            {
                                "item": "offline",
                                "status": "PASSED",
                                "evidence": "PlanningExecutor",
                            }
                        ],
                    },
                    "self_report": "deterministic reviewer",
                },
            }
        task_id = str(ticket["task_id"])
        artifact, doc_type, _, _ = PLANNING_DOCS[task_id]
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [{"type": "artifact", "ref": f"artifacts/{artifact}"}],
                "payload": {
                    "artifact": artifact,
                    "document": _render(task_id, run_dir, created_at),
                },
                "self_report": f"deterministic {doc_type} stub",
            },
        }

    @staticmethod
    def verify(ticket: Mapping[str, Any], run_dir: Path) -> int:
        """Probe the written artifact: frontmatter fields and fixed headings."""
        task_id = str(ticket["task_id"])
        try:
            text = (run_dir / "artifacts" / PLANNING_DOCS[task_id][0]).read_text(encoding="utf-8")
        except OSError:
            return 1
        if task_id == "P-DISCUSSION":
            return 0 if _verify_discussion(text) else 1
        fields = ("doc_id:", "type:", "doc_status:", "version:", "depends_on:", "author_role:")
        headings = [
            line for line in _BODIES[task_id].splitlines() if line.startswith(("## ", "### "))
        ]
        if not (text.startswith("---\n") and all(f in text for f in fields) and headings):
            return 1
        if task_id == "P-TEST" and check_test_document(text):
            return 1
        if task_id == "P-TASK":
            phase_lines = [line for line in text.splitlines() if re.match(r"^## Phase\b", line)]
            if not phase_lines or any(
                re.fullmatch(r"## Phase \S+\s*", line) is None for line in phase_lines
            ):
                return 1
            if not _task_phase_ids_consistent(text):
                return 1
            sections = re.findall(r"design-section:\s*([^;\s]+)", text)
            design = run_dir / "artifacts" / "design.md"
            if not sections or not design.is_file():
                return 1
            headings = [
                line.strip()
                for line in design.read_text(encoding="utf-8").splitlines()
                if line.startswith("## ")
            ]
            for section in sections:
                pattern = re.compile(rf"^##\s+{re.escape(section)}(?:\.(?!\d)|\s|$)")
                if sum(1 for heading in headings if pattern.match(heading)) != 1:
                    return 1
        return 0
