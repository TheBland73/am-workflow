#!/usr/bin/env python3
"""#47 评价门端到端验收（D-098 独立编写）：公开 ``se run`` + 离线假 provider/CLI。

每场景使用独立临时目录、真实临时 git（由编排器初始化）、loopback 假 OpenAI
兼容服务与假 claude；全部通过公开 ``se run`` 子进程与 ``control/`` 文件通道
观察，不访问外网、不调用真实模型、不直调内部函数。覆盖：

1. 首轮 pass：discussion → P-GOAL（goal.json/DC-01/CON-01）→ P-PROPOSAL →
   P-EVALUATION 三席独立调用（同轮互不可见）→ pass → acceptance-0001 auto →
   P-REQUIREMENT 输入含被接受修订/哈希与 AcceptanceRecord → completed/sealed、
   evaluation.md 模板、不可变记录。
2. revise 后预算内 pass：r1 阻断 → revision-request/author-response/r2 快照与
   artifacts 副本 → r2 原席位复核解决 → pass 指向 r2/eval-0002/evaldec-0002；
   旧 r1/eval-0001 文件哈希前后不变；调用次数/顺序正确。
3. 修订耗尽 → needs_human → 四类人工决定（独立 run/scenario，经 control 文件）：
   a) accept 带风险豁免（waiver/risk/conditions、原自动决定不变、下游运行）；
   b) request_revision（extra_revisions=1、新修订与新轮次、预算追加、旧记录保留）；
   c) terminate（P-EVALUATION FAILED、下游 BLOCKED、failed/sealed、历史保留、
      run_failed.phase=human_terminate；同时验证等待保持与 done 同名幂等）；
   d) 技术重试耗尽 → execution_failed/无 decision → retry_evaluation（不耗业务
      预算、复用有效评审、旧失败 attempts/tickets 保留、最终 pass 且 revisions_used=0）。
4. 无效 review 重试：delivery 首次返回哈希不符 review → FAIL_CONTRACT 后重试，
   有效评审复用不重调，revisions_used=0、无额外修订。
5. 不可变记录、目标/快照哈希、evaluation.md、AcceptanceRecord、frozen/sealed，
   以及未被接受的 proposal 不启动 P-REQUIREMENT（无票、无 requirement.md）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

EVAL_SEATS = ("requirement", "feasibility", "delivery")
SEAT_LABELS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
SEAT_ORDER = {seat: index for index, seat in enumerate(EVAL_SEATS)}
PLANNING_IDS = [
    "P-DISCUSSION",
    "P-GOAL",
    "P-PROPOSAL",
    "P-EVALUATION",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
]
DOC_ARTIFACTS = ["proposal.md", "requirement.md", "spec.md", "design.md", "test.md", "task.md"]
REPORT_HEADINGS = [
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
]
REPORT_SUBHEADINGS = [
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
HD_HEADINGS = [
    "# 人工决定报告",
    "## 决定",
    "## 理由",
    "## 豁免的问题与接受的风险",
    "## 下游约束",
    "## 对应自动评价",
]
REASON_BY_RULE = {
    "R2": ("needs_human", "HUMAN_OWNER_DECISION"),
    "R3": ("needs_human", "HUMAN_DISPUTE_UNRESOLVED"),
    "R4": ("pass", "PASS_NO_OPEN_BLOCKING"),
    "R5": ("needs_human", "HUMAN_NO_PROGRESS"),
    "R6": ("needs_human", "HUMAN_REVISION_BUDGET_EXHAUSTED"),
    "R7": ("revise", "REVISE_BLOCKING_FINDINGS"),
}
OUTCOME_LABEL = {"pass": "通过", "revise": "退回修改", "needs_human": "等待人工决定"}
STABLE_SENTENCE = "离线同步采用单写者队列，冲突时保留用户最后确认版本。"
APP_MARKER = "APP_47_E2E"
SEAT_MARKERS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
FINDING_ID_RE = re.compile(r"^eval-\d{4}/(requirement|feasibility|delivery)/F\d{2,}$")
CATEGORY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _assert(cond: bool, message: str) -> None:
    if not cond:
        raise AssertionError(message if message.startswith("#47") else f"#47 {message}")


def _read_json(path: Path, label: str = "") -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        _assert(False, f"{label} 无法读取 JSON {path}: {error}")
        raise AssertionError


def _read_json_safe(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_text(path: Path, label: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        _assert(False, f"{label} 无法读取 {path}: {error}")
        raise AssertionError


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _content_hash(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _version_of(value: Any) -> str:
    return _canonical_hash(value).split(":", 1)[1][:8]


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_tree(
    run_dir: Path, subdirs: tuple[str, ...] = ("targets", "evaluations")
) -> dict[str, str]:
    result: dict[str, str] = {}
    for subdir in subdirs:
        root = run_dir / subdir
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file():
                result[path.relative_to(run_dir).as_posix()] = _file_sha(path)
    return result


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, path)


def _proposal_doc(marker: str, extra: str = "") -> str:
    extra_line = f"{extra}\n" if extra else ""
    return (
        "---\n"
        "doc_id: proposal\n"
        "type: proposal\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        "depends_on: [discussion@00000000]\n"
        "author_role: pm\n"
        "created_at: 2026-12-19T00:00:00Z\n"
        "---\n\n"
        "<!-- offline-fake: proposal.md -->\n\n"
        "## Context\n\n"
        "离线假 provider 复现评价门端到端流程。\n\n"
        "## Proposed Solution\n\n"
        f"{STABLE_SENTENCE}\n"
        f"{marker}\n"
        f"{extra_line}\n"
        "## ROI\n\n"
        "一次修复闭环验证建设方案到需求规格的质量门。\n\n"
        "## 决策依据\n\n"
        "DC-01 与 CON-01：方案必须可核验、可复现且全程离线。\n"
    )


_DOC_BODIES = {
    "proposal.md": _proposal_doc("PROPOSAL-MARKER-R1", "初始修订 r1，范围与约束遵循目标快照。"),
    "requirement.md": (
        "## 背景与目标\n\n"
        "验证评价门通过后需求阶段只消费被接受的方案版本。\n\n"
        "## 核心用户故事\n\n"
        "### REQ-01\n\n"
        "作为操作员，我能在离线环境运行完整评价到需求链路。\n\n"
        "## Out of Scope\n\n"
        "真实模型与页面表单。\n\n"
        "## 验收标准\n\n"
        "### AC-01\n\n"
        "需求文档包含被接受方案哈希与接受记录。\n"
    ),
    "spec.md": (
        "## 1. 接口定义\n\n"
        "规划票携带 system / prompt / schema。\n\n"
        "## 2. 业务状态机与规则\n\n"
        "draft → approved → frozen。\n\n"
        "## 3. 边界条件与错误码\n\n"
        "schema 不符 → FAIL_CONTRACT。\n"
    ),
    "design.md": (
        "## 1. 架构总览\n\n"
        "se.run → Orchestrator → EvaluationRunner → provider adapter。\n\n"
        "## 2. 模块划分与依赖\n\n"
        "评价域独立于编排器内部实现。\n\n"
        "## 3. 核心数据结构\n\n"
        "goal.json / proposal-0001-rN.md / acceptance-0001.json。\n"
    ),
    "test.md": (
        "### TC-01\n\n"
        "requirement: REQ-01\n"
        "preconditions: 临时目录\n"
        "input: se run\n"
        "expected: completed\n"
        'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
        'probe_cmd: python -c "import pathlib, sys; '
        "sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)\"\n"
    ),
    "task.md": (
        "## Phase 1\n\n"
        "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
        "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
        "retry-limit: 3; scope: app -->\n"
    ),
}


def _doc_content(artifact: str, marker: str = "PROPOSAL-MARKER-R1") -> str:
    body = (
        _proposal_doc(marker, "初始修订 r1，范围与约束遵循目标快照。")
        if artifact == "proposal.md"
        else _DOC_BODIES[artifact]
    )
    doc_id = artifact.removesuffix(".md")
    role = {
        "proposal": "pm",
        "requirement": "pm",
        "spec": "pm",
        "design": "architect",
        "test": "tester",
        "task": "planner",
    }[doc_id]
    depends = {
        "proposal": "discussion@00000000",
        "requirement": "proposal@00000000, discussion@00000000",
        "spec": "requirement@00000000",
        "design": "spec@00000000",
        "test": "spec@00000000",
        "task": "design@00000000, test@00000000",
    }[doc_id]
    if artifact == "proposal.md":
        return body
    return (
        "---\n"
        f"doc_id: {doc_id}\n"
        f"type: {doc_id}\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        f"depends_on: [{depends}]\n"
        f"author_role: {role}\n"
        "created_at: 2026-12-19T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-fake: {artifact} -->\n\n"
        f"{body}"
    )


FAKE_CLI = f"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("# {APP_MARKER}\\nprint('ok')\\n", encoding="utf-8")
envelope = {{
    "files_modified": [{{"path": "src/app.py", "change": "created"}}],
    "evidence": [{{"type": "artifact", "ref": "src/app.py", "summary": "created app"}}],
    "payload": {{}},
    "self_report": "47 fake claude",
}}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""


def _extract_schema(system: str) -> dict[str, Any] | None:
    marker = "Return only one JSON object that conforms to the JSON Schema below."
    index = system.rfind(marker)
    if index >= 0:
        newline = system.find("\n", index)
        if newline >= 0:
            try:
                value = json.loads(system[newline + 1 :].strip())
            except ValueError:
                value = None
            if isinstance(value, dict) and "properties" in value:
                return value
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    search = 0
    while True:
        pos = system.find("{", search)
        if pos < 0:
            break
        try:
            value, end = decoder.raw_decode(system[pos:])
        except ValueError:
            search = pos + 1
            continue
        if isinstance(value, dict) and isinstance(value.get("properties"), dict):
            found = value
        search = pos + max(end, 1)
    return found


def _classify_request(schema: Mapping[str, Any] | None, system: str, user: str) -> str:
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    keys = set(props) if isinstance(props, Mapping) else set()
    if {"claim", "evidence", "risk", "response_to", "stop"} <= keys:
        return "discussion"
    if {"verdict", "rubric"} <= keys:
        return "coder_review"
    if "proposal_content" in keys and "author_response" in keys:
        return "evaluation_author"
    if {"findings", "prior_finding_reviews", "seat", "target", "plan_ref"} <= keys:
        return "evaluation_review"
    if {"confirmed_goals", "decision_criteria"} <= keys or {
        "idea",
        "confirmed_goals",
        "scope",
    } <= keys:
        return "goal"
    if {"artifact", "content"} <= keys:
        return "doc"
    combined = f"{system}\n{user}"
    if '"proposal_content"' in combined or "author-revision" in combined:
        return "evaluation_author"
    if "只读评审" in system or "evaluator" in system.lower():
        if "only" in combined.lower() and "review" in combined.lower():
            return "evaluation_review"
    if "GoalSnapshot" in combined or "goal.json" in combined:
        return "goal"
    if '"claim"' in system or "【角色视角】" in system:
        return "discussion"
    if "reviewer（审查者）" in system or "只读审查 diff" in system:
        return "coder_review"
    return "doc"


def _discussion_role(system: str) -> str:
    match = re.search(r"【角色视角】(pm|architect|planner)", system)
    if match:
        return match.group(1)
    markers = {"pm": ("提案", "用户价值", "范围取舍"), "architect": ("可行性", "架构", "边界风险")}
    hits = [role for role, words in markers.items() if all(word in system for word in words)]
    if "可执行性" in system and "依赖顺序" in system and "拆票代价" in system:
        hits.append("planner")
    return hits[0] if len(hits) == 1 else "pm"


def _discussion_round(user: str) -> int:
    match = re.search(r"(?m)^-\s*round:\s*(\d+)", user) or re.search(
        r"-(?:pm|architect|planner)-R(\d+)\b", user
    )
    return int(match.group(1)) if match else 1


def _doc_artifact(system: str, user: str, seen: list[str]) -> str:
    patterns = (
        r"请产出\s*([A-Za-z0-9_.-]+\.md)",
        r"本轮只产出\s*([A-Za-z0-9_.-]+\.md)",
        r"artifact\s*必须等于.*?([A-Za-z0-9_.-]+\.md)",
    )
    for pattern in patterns:
        match = re.search(pattern, f"{system}\n{user}")
        if match and match.group(1) in DOC_ARTIFACTS:
            return match.group(1)
    for artifact in DOC_ARTIFACTS:
        if artifact not in seen:
            return artifact
    return DOC_ARTIFACTS[min(len(seen), len(DOC_ARTIFACTS) - 1)]


def _finding_payload(
    evaluation_id: str,
    seat: str,
    revision_id: str,
    *,
    severity: str,
    kind: str,
    category: str,
    index: int = 1,
) -> dict[str, Any]:
    finding_id = f"{evaluation_id}/{seat}/F{index:02d}"
    claim = f"47F-{finding_id}: {seat} 视角下方案缺少可核验边界与依据。"
    missing = (
        "缺少冲突判定规则与恢复场景的可检查说明。"
        if severity == "blocking" and kind == "fixable"
        else ""
    )
    return {
        "id": finding_id,
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "category": category,
        "target": {
            "artifact": "proposal",
            "revision": revision_id,
            "anchor": "## Proposed Solution",
            "quote": STABLE_SENTENCE,
        },
        "claim": claim,
        "evidence": [
            {
                "source": "proposal",
                "ref": f"{revision_id}#Proposed-Solution",
                "quote": STABLE_SENTENCE,
            }
        ],
        "rationale": f"47R-{finding_id}: 缺少依据会使下游无法判断是否满足目标或规则。",
        "missing_material": missing,
        "required_change": f"补充可检查的修改：{finding_id}",
        "affected_goal_or_rule": (
            "DC-01 / feasibility-01" if seat == "feasibility" else "CON-01 / requirement-01"
        ),
        "status": "open",
    }


class FakeProvider:
    """Loopback OpenAI-compatible provider driving deterministic evaluation scripts."""

    def __init__(self, tag: str, scenario: str) -> None:
        self.tag = tag
        self.scenario = scenario
        self.work: Path | None = None
        self.lock = threading.RLock()
        self.requests: list[dict[str, Any]] = []
        self.discussion_requests: list[dict[str, Any]] = []
        self.doc_requests: list[dict[str, Any]] = []
        self.coder_review_requests: list[dict[str, Any]] = []
        self.goal_requests: list[dict[str, Any]] = []
        self.eval_requests: list[dict[str, Any]] = []
        self.author_requests: list[dict[str, Any]] = []
        self._seq = 0
        self._seen_artifacts: list[str] = []
        self._seat_calls: dict[tuple[str, str], int] = {}

    def _run_dir(self) -> Path | None:
        if self.work is None:
            return None
        runs = self.work / "runs"
        if not runs.is_dir():
            return None
        dirs = [path for path in runs.iterdir() if path.is_dir()]
        if not dirs:
            return None
        dirs.sort(key=lambda path: (path.stat().st_mtime_ns, path.name))
        return dirs[-1]

    @staticmethod
    def _eval_dirs(run_dir: Path) -> list[tuple[int, str, Path]]:
        root = run_dir / "evaluations"
        if not root.is_dir():
            return []
        items: list[tuple[int, str, Path]] = []
        for path in root.iterdir():
            match = re.fullmatch(r"eval-(\d{4})", path.name)
            if match and path.is_dir():
                items.append((int(match.group(1)), path.name, path))
        items.sort(key=lambda item: item[0])
        return items

    @staticmethod
    def _load_request_safe(eval_dir: Path) -> dict[str, Any] | None:
        for _ in range(5):
            value = _read_json_safe(eval_dir / "request.json")
            if isinstance(value, dict):
                return value
            time.sleep(0.02)
        return None

    def _latest_request(
        self, run_dir: Path | None, hint_eval: str | None = None
    ) -> tuple[str | None, dict[str, Any] | None]:
        if run_dir is None:
            return None, None
        eval_dirs = self._eval_dirs(run_dir)
        if hint_eval:
            for _, name, path in eval_dirs:
                if name == hint_eval:
                    request = self._load_request_safe(path)
                    if request is not None:
                        return name, request
        for _, name, path in reversed(eval_dirs):
            request = self._load_request_safe(path)
            if request is not None:
                return name, request
        return None, None

    def _has_retry_human_decision(self, run_dir: Path | None) -> bool:
        if run_dir is None:
            return False
        root = run_dir / "evaluations"
        if not root.is_dir():
            return False
        for path in root.glob("*/human-decisions/hd-*.json"):
            value = _read_json_safe(path)
            if isinstance(value, dict) and value.get("decision") == "retry_evaluation":
                return True
        return False

    def _seat_from_disk(self, run_dir: Path | None, eval_id: str) -> str | None:
        if run_dir is None or not eval_id:
            return None
        eval_dir = run_dir / "evaluations" / eval_id
        seats = list(EVAL_SEATS)
        request = self._load_request_safe(eval_dir)
        if request and isinstance(request.get("seats"), list):
            known = [str(item) for item in request["seats"] if str(item) in SEAT_ORDER]
            if known:
                seats = known
        for seat in seats:
            if not (eval_dir / "reviews" / f"{seat}.json").is_file():
                return seat
        return None

    @staticmethod
    def _detect_seat(
        schema: Mapping[str, Any] | None,
        system: str,
        user: str,
        run_dir: Path | None,
        eval_id: str | None,
    ) -> str | None:
        if isinstance(schema, Mapping):
            props = schema.get("properties")
            if isinstance(props, Mapping):
                seat_schema = props.get("seat")
                if isinstance(seat_schema, Mapping):
                    const = seat_schema.get("const")
                    enum = seat_schema.get("enum")
                    if const in SEAT_ORDER:
                        return str(const)
                    if isinstance(enum, list) and len(enum) == 1 and enum[0] in SEAT_ORDER:
                        return str(enum[0])
        combined = f"{system}\n{user}"
        patterns = (
            r'"seat"\s*:\s*"(requirement|feasibility|delivery)"',
            r"\bseat\s*[:=]\s*['\"]?(requirement|feasibility|delivery)\b",
            r"席位\s*[:：]\s*(requirement|feasibility|delivery)\b",
        )
        for pattern in patterns:
            match = re.search(pattern, combined)
            if match:
                return match.group(1)
        label_hits = {
            seat: system.count(label) for seat, label in SEAT_MARKERS.items() if label in system
        }
        if label_hits:
            max_count = max(label_hits.values())
            winners = [seat for seat, count in label_hits.items() if count == max_count]
            if len(winners) == 1:
                return winners[0]
        if eval_id:
            return FakeProvider._seat_from_disk(run_dir, eval_id)
        return None

    def _req_context(
        self, schema: Mapping[str, Any] | None, system: str, user: str
    ) -> dict[str, Any]:
        run_dir = self._run_dir()
        combined = f"{system}\n{user}"
        eval_ids = re.findall(r"eval-\d{4}", combined)
        hint_eval = max(eval_ids, key=lambda item: int(item.split("-")[1])) if eval_ids else None
        eval_id, request = self._latest_request(run_dir, hint_eval)
        seat = self._detect_seat(schema, system, user, run_dir, eval_id)
        if request is not None:
            proposal = request.get("proposal") or {}
            plan_ref = request.get("plan_ref") or {}
            return {
                "run_dir": run_dir,
                "evaluation_id": str(request.get("evaluation_id") or eval_id or "eval-0001"),
                "cycle_id": str(request.get("cycle_id") or "ecycle-0001"),
                "round_no": int(request.get("round_no") or 1),
                "revision_id": str(proposal.get("revision_id") or "proposal-0001-r1"),
                "target_hash": str(proposal.get("content_hash") or ""),
                "plan_ref": {
                    "plan_id": str(plan_ref.get("plan_id") or "evalplan-0001"),
                    "content_hash": str(plan_ref.get("content_hash") or ""),
                },
                "prior_blocking_findings": list(request.get("prior_blocking_findings") or []),
                "author_response": request.get("author_response"),
                "seats": list(request.get("seats") or EVAL_SEATS),
                "seat": seat or "requirement",
                "source": "request.json",
            }
        eval_id = hint_eval or "eval-0001"
        round_no = int(eval_id.split("-")[1])
        revision_match = re.search(r"proposal-\d{4}-r\d+", combined)
        revision_id = revision_match.group(0) if revision_match else "proposal-0001-r1"
        hashes = re.findall(r"sha256:[0-9a-f]{64}", combined)
        plan_id_match = re.search(r"evalplan-\d{4}", combined)
        cycle_match = re.search(r"ecycle-\d{4}", combined)
        return {
            "run_dir": run_dir,
            "evaluation_id": eval_id,
            "cycle_id": cycle_match.group(0) if cycle_match else "ecycle-0001",
            "round_no": round_no,
            "revision_id": revision_id,
            "target_hash": hashes[0] if hashes else "sha256:" + "0" * 64,
            "plan_ref": {
                "plan_id": plan_id_match.group(0) if plan_id_match else "evalplan-0001",
                "content_hash": hashes[-1] if len(hashes) > 1 else "sha256:" + "0" * 64,
            },
            "prior_blocking_findings": [],
            "author_response": None,
            "seats": list(EVAL_SEATS),
            "seat": seat or "requirement",
            "source": "prompt",
        }

    def _goal_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "se.evaluation.goal.v1",
            "goal_id": "goal-0001",
            "idea": "47 离线评价门端到端验证",
            "confirmed_goals": [{"id": "G-01", "statement": "验证评价门通过后进入需求规格"}],
            "scope": {"in": ["离线评价门与接受记录门控"], "out": ["真实模型与页面表单"]},
            "constraints": [{"id": "CON-01", "statement": "全部验证离线、不发外部网络请求"}],
            "decision_criteria": [
                {"id": "DC-01", "statement": "建设方案足以且有依据地进入需求规格"}
            ],
            "acceptance_expectations": [
                {"id": "AE-01", "statement": "接受记录绑定冻结方案修订与内容哈希"}
            ],
            "clarifications": [],
            "open_questions": [],
        }

    def _review_content(
        self, ctx: dict[str, Any], seat: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        run_dir = ctx["run_dir"]
        mode = self.scenario
        eval_id = ctx["evaluation_id"]
        round_no = ctx["round_no"]
        revision_id = ctx["revision_id"]
        findings: list[dict[str, Any]] = []
        if mode == "pass":
            if round_no == 1 and seat == "requirement":
                findings.append(
                    _finding_payload(
                        eval_id,
                        seat,
                        revision_id,
                        severity="advisory",
                        kind="fixable",
                        category="scope_clarity",
                    )
                )
        elif mode == "owner_terminate":
            if round_no == 1 and seat == "requirement":
                findings.append(
                    _finding_payload(
                        eval_id,
                        seat,
                        revision_id,
                        severity="blocking",
                        kind="owner_decision",
                        category="owner_tradeoff",
                    )
                )
        elif mode in {"revise_pass", "exhaust_accept", "exhaust_request_revision"}:
            if seat == "feasibility":
                if round_no == 1 or (mode != "revise_pass" and round_no in (2, 3)):
                    findings.append(
                        _finding_payload(
                            eval_id,
                            seat,
                            revision_id,
                            severity="blocking",
                            kind="fixable",
                            category="missing_verification",
                        )
                    )
        prior_reviews: list[dict[str, Any]] = []
        resolving = (
            mode in {"revise_pass", "exhaust_accept", "exhaust_request_revision"} and round_no >= 2
        )
        for prior in ctx["prior_blocking_findings"]:
            if not isinstance(prior, Mapping):
                continue
            if prior.get("seat") != seat:
                continue
            if prior.get("severity") != "blocking" or prior.get("status") != "open":
                continue
            finding_id = str(prior.get("id") or prior.get("finding_id") or "")
            if not finding_id:
                continue
            resolution = "resolved" if resolving else "unresolved"
            reason = (
                f"47R-{finding_id}: 新修订已补充可检查依据并复核通过。"
                if resolution == "resolved"
                else f"47U-{finding_id}: 新修订未解决该问题。"
            )
            prior_reviews.append(
                {
                    "finding_id": finding_id,
                    "resolution": resolution,
                    "reason": reason,
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": f"{revision_id}#Proposed-Solution",
                            "quote": f"PROPOSAL-MARKER-R{round_no}",
                        }
                    ],
                }
            )
        invalid = False
        key = (eval_id, seat)
        call_no = self._seat_calls.get(key, 0) + 1
        self._seat_calls[key] = call_no
        if mode == "invalid_once" and seat == "delivery" and call_no == 1:
            invalid = True
        if mode == "tech_exhaust_retry" and seat == "feasibility":
            if not self._has_retry_human_decision(run_dir):
                invalid = True
        return findings, prior_reviews, invalid

    def _evaluation_review_payload(
        self, schema: Mapping[str, Any] | None, system: str, user: str
    ) -> dict[str, Any]:
        ctx = self._req_context(schema, system, user)
        seat = ctx["seat"]
        eval_id = ctx["evaluation_id"]
        round_no = ctx["round_no"]
        revision_id = ctx["revision_id"]
        findings, prior_reviews, invalid = self._review_content(ctx, seat)
        run_dir = ctx["run_dir"]
        copy_probe: dict[str, Any] = {}
        if run_dir is not None:
            target_path = run_dir / "targets" / f"{revision_id}.md"
            artifact_path = run_dir / "artifacts" / "proposal.md"
            target_text = target_path.read_text(encoding="utf-8") if target_path.is_file() else None
            artifact_text = (
                artifact_path.read_text(encoding="utf-8") if artifact_path.is_file() else None
            )
            copy_probe = {
                "target_exists": target_text is not None,
                "artifact_exists": artifact_text is not None,
                "artifact_equals_target": artifact_text == target_text,
                "target_hash": _content_hash(target_text) if target_text is not None else None,
                "artifact_hash": _content_hash(artifact_text)
                if artifact_text is not None
                else None,
            }
        review = {
            "schema_version": "se.evaluation.review.v1",
            "review_id": f"{eval_id}/{seat}/R{round_no}",
            "evaluation_id": eval_id,
            "cycle_id": ctx["cycle_id"],
            "round_no": round_no,
            "seat": seat,
            "target": {
                "proposal_revision_id": revision_id,
                "content_hash": ctx["target_hash"],
            },
            "plan_ref": {
                "plan_id": ctx["plan_ref"]["plan_id"],
                "content_hash": ctx["plan_ref"]["content_hash"],
            },
            "status": "complete",
            "findings": findings,
            "prior_finding_reviews": prior_reviews,
            "notes": [],
        }
        if invalid:
            review["target"]["content_hash"] = "sha256:" + "0" * 64
        self.eval_requests.append(
            {
                "kind": "evaluation_review",
                "system": system,
                "user": user,
                "prompt": f"{system}\n{user}",
                "schema": schema,
                "seat": seat,
                "evaluation_id": eval_id,
                "round_no": round_no,
                "cycle_id": ctx["cycle_id"],
                "proposal_revision_id": revision_id,
                "target_hash": ctx["target_hash"],
                "plan_ref": ctx["plan_ref"],
                "prior_blocking_findings": ctx["prior_blocking_findings"],
                "author_response": ctx["author_response"],
                "payload": review,
                "invalid": invalid,
                "seat_call_no": self._seat_calls[(eval_id, seat)],
                "copy_probe": copy_probe,
                "source": ctx["source"],
            }
        )
        return review

    def _author_payload(
        self, schema: Mapping[str, Any] | None, system: str, user: str
    ) -> dict[str, Any]:
        run_dir = self._run_dir()
        _assert(run_dir is not None, "47 provider 找不到 run 目录（author 修订）")
        chosen: dict[str, Any] | None = None
        for _, eval_name, eval_dir in reversed(self._eval_dirs(run_dir)):
            decision = _read_json_safe(eval_dir / "decision.json")
            if not isinstance(decision, dict):
                continue
            if (eval_dir / "author-response.json").is_file():
                continue
            if decision.get("outcome") == "revise":
                revision_request = _read_json_safe(eval_dir / "revision-request.json")
                if isinstance(revision_request, dict):
                    chosen = {
                        "eval_name": eval_name,
                        "eval_dir": eval_dir,
                        "decision": decision,
                        "revision_request": revision_request,
                        "human_decision": None,
                    }
                    break
            elif decision.get("outcome") == "needs_human":
                human_dir = eval_dir / "human-decisions"
                human_files = sorted(human_dir.glob("hd-*.json")) if human_dir.is_dir() else []
                for human_path in human_files:
                    human = _read_json_safe(human_path)
                    if isinstance(human, dict) and human.get("decision") == "request_revision":
                        chosen = {
                            "eval_name": eval_name,
                            "eval_dir": eval_dir,
                            "decision": decision,
                            "revision_request": None,
                            "human_decision": human,
                            "human_file": human_path,
                        }
                if chosen is not None:
                    break
        _assert(chosen is not None, "47 provider 未找到待作者修订的评价记录")
        eval_name = chosen["eval_name"]
        decision = chosen["decision"]
        human = chosen["human_decision"]
        if chosen["revision_request"] is not None:
            finding_ids = [
                str(item.get("finding_id"))
                for item in chosen["revision_request"].get("items") or []
                if isinstance(item, Mapping) and item.get("finding_id")
            ]
            human_decision_id: str | None = None
            required_changes: list[str] = []
        else:
            finding_ids = [str(item) for item in decision.get("open_blocking_finding_ids") or []]
            human_decision_id = str(human.get("human_decision_id") or chosen["human_file"].stem)
            required_changes = [str(item) for item in human.get("required_changes") or []]
        if not finding_ids:
            finding_ids = [str(item) for item in decision.get("open_blocking_finding_ids") or []]
        _assert(bool(finding_ids), "47 provider author 修订缺少需回应的 finding")
        revision_numbers = []
        proposal_prefix = "proposal-0001"
        targets_dir = run_dir / "targets"
        if targets_dir.is_dir():
            for path in targets_dir.glob("proposal-*-r*.md"):
                match = re.fullmatch(r"(proposal-\d+)-r(\d+)\.md", path.name)
                if match:
                    proposal_prefix = match.group(1)
                    revision_numbers.append(int(match.group(2)))
        new_no = max(revision_numbers or [1]) + 1
        new_revision_id = f"{proposal_prefix}-r{new_no}"
        instructions = (
            "；".join(required_changes) if required_changes else f"按修改要求修订 r{new_no}。"
        )
        response_items = []
        for finding_id in finding_ids:
            response_items.append(
                {
                    "finding_id": finding_id,
                    "action": "fixed",
                    "statement": (
                        f"47AUTHOR-FIX r{new_no}: 已按修改要求处理 {finding_id}；{instructions}"
                    ),
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": f"{new_revision_id}#Proposed-Solution",
                            "quote": f"PROPOSAL-MARKER-R{new_no}",
                        }
                    ],
                    "change_location": "## Proposed Solution",
                }
            )
        author_response = {
            "schema_version": "se.evaluation.author_response.v1",
            "evaluation_id": eval_name,
            "cycle_id": str(decision.get("cycle_id") or "ecycle-0001"),
            "round_no": int(decision.get("round_no") or 1),
            "proposal_revision_id": new_revision_id,
            "human_decision_id": human_decision_id,
            "items": response_items,
        }
        before_snapshot = _snapshot_tree(run_dir)
        proposal_content = _proposal_doc(f"PROPOSAL-MARKER-R{new_no}", instructions)
        self.author_requests.append(
            {
                "kind": "evaluation_author",
                "system": system,
                "user": user,
                "prompt": f"{system}\n{user}",
                "schema": schema,
                "evaluation_id": eval_name,
                "round_no": int(decision.get("round_no") or 1),
                "new_revision_id": new_revision_id,
                "human_decision_id": human_decision_id,
                "required_changes": required_changes,
                "finding_ids": finding_ids,
                "before_snapshot": before_snapshot,
            }
        )
        return {"proposal_content": proposal_content, "author_response": author_response}

    def _doc_record_payload(
        self, schema: Mapping[str, Any] | None, system: str, user: str
    ) -> dict[str, Any]:
        artifact = _doc_artifact(system, user, self._seen_artifacts)
        self._seen_artifacts.append(artifact)
        run_dir = self._run_dir()
        acceptance_probe: dict[str, Any] = {"files": [], "records": []}
        if run_dir is not None:
            accept_dir = run_dir / "acceptances"
            if accept_dir.is_dir():
                for path in sorted(accept_dir.glob("*.json")):
                    acceptance_probe["files"].append(path.name)
                    acceptance_probe["records"].append(_read_json_safe(path))
            acceptance_probe["eval_dirs"] = [name for _, name, _ in self._eval_dirs(run_dir)]
        self.doc_requests.append(
            {
                "kind": "doc",
                "system": system,
                "user": user,
                "prompt": f"{system}\n{user}",
                "schema": schema,
                "artifact": artifact,
                "acceptance_probe": acceptance_probe,
            }
        )
        return {"artifact": artifact, "content": _doc_content(artifact)}

    def handle(self, body: Mapping[str, Any]) -> str:
        messages = body.get("messages") or []
        system = messages[0].get("content", "") if messages else ""
        user = messages[1].get("content", "") if len(messages) > 1 else ""
        schema = _extract_schema(system)
        kind = _classify_request(schema, system, user)
        with self.lock:
            self._seq += 1
            seq = self._seq
            if kind == "discussion":
                role = _discussion_role(system)
                round_no = _discussion_round(user)
                prior = re.findall(r"(?m)^###\s+([a-z]+-R\d+)\s*$", user)
                payload = {
                    "claim": f"47-CLAIM-{role}-R{round_no}-{seq}",
                    "evidence": [{"ref": f"47-r-{role}-{seq}", "quote": f"47-q-{role}-{seq}"}],
                    "risk": "",
                    "response_to": prior[-1] if prior else None,
                    "stop": False,
                }
                self.discussion_requests.append(
                    {
                        "kind": "discussion",
                        "seq": seq,
                        "system": system,
                        "user": user,
                        "role": role,
                        "round": round_no,
                        "utterance_id": f"{role}-R{round_no}",
                        "payload": payload,
                    }
                )
            elif kind == "coder_review":
                payload = {
                    "verdict": "PASSED",
                    "rubric": [
                        {"item": "47-stage3.2-e2e", "status": "PASSED", "evidence": "offline"}
                    ],
                }
                self.coder_review_requests.append(
                    {"kind": "coder_review", "seq": seq, "system": system, "user": user}
                )
            elif kind == "goal":
                payload = self._goal_payload()
                self.goal_requests.append(
                    {
                        "kind": "goal",
                        "seq": seq,
                        "system": system,
                        "user": user,
                        "schema": schema,
                        "payload": payload,
                    }
                )
            elif kind == "evaluation_author":
                payload = self._author_payload(schema, system, user)
                self.author_requests[-1]["seq"] = seq
            elif kind == "evaluation_review":
                payload = self._evaluation_review_payload(schema, system, user)
                self.eval_requests[-1]["seq"] = seq
            else:
                payload = self._doc_record_payload(schema, system, user)
                self.doc_requests[-1]["seq"] = seq
            self.requests.append(
                {
                    "seq": seq,
                    "kind": kind,
                    "role": _discussion_role(system) if kind == "discussion" else "",
                }
            )
        reply = {
            "id": f"chatcmpl-47-{seq}",
            "object": "chat.completion",
            "created": 0,
            "model": body.get("model") or "offline-47-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload, ensure_ascii=False),
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        return json.dumps(reply, ensure_ascii=False)


def _handler_for(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            try:
                payload_text = provider.handle(body)
            except Exception as exc:  # pragma: no cover - surfaced via provider error
                error = json.dumps(
                    {"error": {"message": f"#47 provider error: {type(exc).__name__}: {exc}"}},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(500)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(error)))
                self.end_headers()
                self.wfile.write(error)
                return
            data = payload_text.encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    return Handler


def _write_config(work: Path, base_url: str, cli: Path) -> None:
    lines = [
        "[model]",
        'provider = "openai"',
        f"base_url = {json.dumps(base_url)}",
        'name = "offline-47-model"',
        'api_key_env = "SE_FAKE_KEY"',
        "request_timeout_s = 120",
        "",
        "[run]",
        "max_concurrency = 1",
        "tick_interval_ms = 50",
        "",
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(cli))}]",
        "",
        "[timeouts]",
        "coding_s = 120",
        "probe_s = 60",
    ]
    (work / "se.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(SE_PROVIDER="1", SE_MODEL_PROVIDER="openai", SE_FAKE_KEY="offline")
    env["PYTHONIOENCODING"] = "utf-8"
    for stale in (
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        env.pop(stale, None)
    return env


def _kill_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        import psutil

        root = psutil.Process(proc.pid)
        children = root.children(recursive=True)
        for item in [*children, root]:
            try:
                item.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs([root, *children], timeout=3)
        for item in alive:
            try:
                item.kill()
            except psutil.Error:
                pass
    except ImportError:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


class ScenarioContext:
    def __init__(self, uv: str, tag: str, scenario: str, idea: str) -> None:
        self.uv = uv
        self.tag = tag
        self.scenario = scenario
        self.idea = idea
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self.work: Path = Path()
        self.provider: FakeProvider = FakeProvider(tag, scenario)
        self.server: ThreadingHTTPServer | None = None
        self.proc: subprocess.Popen[Any] | None = None
        self.out_path: Path = Path()
        self.err_path: Path = Path()
        self._stdout_handle: Any = None
        self._stderr_handle: Any = None
        self.base_url = ""
        self._logs_read = False

    def __enter__(self) -> ScenarioContext:
        self._tmp = tempfile.TemporaryDirectory(prefix=f"se-verify-47-{self.tag}-")
        self.work = Path(self._tmp.name)
        cli = self.work / "fake_cli.py"
        cli.write_text(FAKE_CLI, encoding="utf-8")
        self.provider.work = self.work
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self.provider))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        _assert(self.base_url.startswith("http://127.0.0.1:"), "47 非 loopback base_url")
        _write_config(self.work, self.base_url, cli)
        self.out_path = self.work / "run.stdout"
        self.err_path = self.work / "run.stderr"
        self._stdout_handle = self.out_path.open("wb")
        self._stderr_handle = self.err_path.open("wb")
        cmd = [self.uv, "run", "--project", str(REPO), "se", "run", "--idea", self.idea]
        self.proc = subprocess.Popen(
            cmd,
            cwd=self.work,
            env=_env(),
            stdin=subprocess.DEVNULL,
            stdout=self._stdout_handle,
            stderr=self._stderr_handle,
        )
        return self

    def _close_handles(self) -> None:
        for handle in (self._stdout_handle, self._stderr_handle):
            if handle is not None:
                try:
                    handle.flush()
                    handle.close()
                except OSError:
                    pass
        self._stdout_handle = None
        self._stderr_handle = None

    def _read_logs(self) -> tuple[str, str]:
        self._close_handles()
        stdout = (
            self.out_path.read_text(encoding="utf-8", errors="replace")
            if self.out_path.is_file()
            else ""
        )
        stderr = (
            self.err_path.read_text(encoding="utf-8", errors="replace")
            if self.err_path.is_file()
            else ""
        )
        self._logs_read = True
        return stdout, stderr

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.proc is not None and self.proc.poll() is None:
            _kill_tree(self.proc)
        self._close_handles()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self._tmp is not None:
            self._tmp.cleanup()

    # ----- process / run helpers ---------------------------------------
    def find_run_dir(self, timeout: float = 30.0) -> Path:
        deadline = time.time() + timeout
        runs = self.work / "runs"
        while time.time() < deadline:
            if runs.is_dir():
                dirs = [path for path in runs.iterdir() if (path / "state.json").is_file()]
                if dirs:
                    dirs.sort(key=lambda path: (path.stat().st_mtime_ns, path.name))
                    return dirs[-1]
            if self.proc is not None and self.proc.poll() is not None:
                break
            time.sleep(0.05)
        stdout, stderr = self._read_logs()
        _assert(
            False,
            f"47 {self.tag} 未找到 run 目录；rc={self.proc.poll() if self.proc else None} "
            f"stdout={stdout[-400:]!r} stderr={stderr[-800:]!r}",
        )
        raise AssertionError

    def read_state(self, run_dir: Path) -> dict[str, Any] | None:
        value = _read_json_safe(run_dir / "state.json")
        return value if isinstance(value, dict) else None

    def wait_state(
        self,
        run_dir: Path,
        predicate: Callable[[dict[str, Any], Path], bool],
        label: str,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        deadline = time.time() + timeout
        last: dict[str, Any] | None = None
        while time.time() < deadline:
            state = self.read_state(run_dir)
            if state is not None:
                last = state
                if predicate(state, run_dir):
                    return state
            if self.proc is not None and self.proc.poll() is not None:
                break
            time.sleep(0.05)
        stdout, stderr = self._read_logs()
        _assert(
            False,
            f"47 {self.tag} 等待 {label} 超时/进程提前退出；status={last.get('status') if last else None!r} "
            f"rc={self.proc.poll() if self.proc else None} stdout={stdout[-400:]!r} "
            f"stderr={stderr[-800:]!r}",
        )
        raise AssertionError

    def wait_exit(self, label: str, timeout: float = 180.0) -> tuple[int, str, str]:
        _assert(self.proc is not None, f"47 {self.tag} {label} 未启动进程")
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(self.proc)
            stdout, stderr = self._read_logs()
            _assert(
                False,
                f"47 {self.tag} {label} 进程超时；stdout={stdout[-400:]!r} stderr={stderr[-800:]!r}",
            )
            raise AssertionError
        stdout, stderr = self._read_logs()
        return rc, stdout, stderr

    def write_control(
        self, run_dir: Path, payload: Mapping[str, Any], name: str | None = None
    ) -> str:
        control = run_dir / "control"
        control.mkdir(parents=True, exist_ok=True)
        filename = name or f"{uuid.uuid4()}.json"
        _write_json_atomic(control / filename, payload)
        return filename

    def wait_control_done(self, run_dir: Path, name: str, timeout: float = 60.0) -> None:
        path = run_dir / "control" / "done" / name
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.is_file():
                return
            rejected = run_dir / "control" / "rejected" / name
            if rejected.is_file():
                reason = _read_json_safe(rejected.with_name(f"{name[:-5]}.reason.json"))
                _assert(False, f"47 {self.tag} 命令 {name} 被拒：{reason!r}")
            if self.proc is not None and self.proc.poll() is not None:
                break
            time.sleep(0.05)
        stdout, stderr = self._read_logs()
        _assert(
            False,
            f"47 {self.tag} 等待命令 {name} 进入 done 超时；rc={self.proc.poll() if self.proc else None} "
            f"stderr={stderr[-600:]!r}",
        )

    def wait_control_rejected(
        self, run_dir: Path, name: str, timeout: float = 60.0
    ) -> dict[str, Any]:
        rejected = run_dir / "control" / "rejected" / name
        reason_path = rejected.with_name(f"{name[:-5]}.reason.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if rejected.is_file() and reason_path.is_file():
                reason = _read_json_safe(reason_path)
                _assert(isinstance(reason, dict), f"47 {self.tag} 拒绝理由不可解析")
                return reason
            done = run_dir / "control" / "done" / name
            if done.is_file():
                _assert(False, f"47 {self.tag} 命令 {name} 意外被接受执行（应在 rejected）")
            if self.proc is not None and self.proc.poll() is not None:
                break
            time.sleep(0.05)
        stdout, stderr = self._read_logs()
        _assert(
            False,
            f"47 {self.tag} 等待命令 {name} rejected 超时；rc={self.proc.poll() if self.proc else None} "
            f"stderr={stderr[-600:]!r}",
        )
        raise AssertionError


# ----- assertions / evidence helpers ------------------------------------
def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                items.append(value)
    return items


def _events_of(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [event for event in events if event.get("event") == name]


def _eval_dir(run_dir: Path, eval_id: str) -> Path:
    path = run_dir / "evaluations" / eval_id
    _assert(path.is_dir(), f"缺少评价目录 {eval_id}")
    return path


def _task_by_id(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    task = next((item for item in state.get("tasks") or [] if item.get("id") == task_id), None)
    _assert(isinstance(task, dict), f"state.tasks 缺少 {task_id}")
    assert isinstance(task, dict)
    return task


def _check_goal(run_dir: Path, label: str) -> tuple[dict[str, Any], dict[str, Any]]:
    goal_path = run_dir / "targets" / "goal.json"
    _assert(goal_path.is_file(), f"{label} 缺少 targets/goal.json")
    goal = _read_json(goal_path, label)
    _assert(
        goal.get("schema_version") == "se.evaluation.goal.v1", f"{label} goal schema_version 错"
    )
    _assert(goal.get("goal_id") == "goal-0001", f"{label} goal_id 错：{goal.get('goal_id')!r}")
    _assert(isinstance(goal.get("idea"), str) and goal["idea"].strip(), f"{label} goal.idea 为空")
    goals = goal.get("confirmed_goals")
    _assert(isinstance(goals, list) and goals, f"{label} confirmed_goals 为空")
    for item in goals:
        _assert(
            isinstance(item, dict)
            and re.fullmatch(r"G-\d{2}", str(item.get("id") or ""))
            and isinstance(item.get("statement"), str)
            and item["statement"].strip(),
            f"{label} confirmed_goals 形状错：{item!r}",
        )
    for key, pattern, min_items in (
        ("constraints", r"CON-\d{2}", 0),
        ("decision_criteria", r"DC-\d{2}", 1),
        ("acceptance_expectations", r"AE-\d{2}", 0),
    ):
        items = goal.get(key)
        _assert(isinstance(items, list) and len(items) >= min_items, f"{label} {key} 非法")
        ids = []
        for item in items:
            _assert(
                isinstance(item, dict)
                and re.fullmatch(pattern, str(item.get("id") or ""))
                and isinstance(item.get("statement"), str)
                and item["statement"].strip(),
                f"{label} {key} 形状错：{item!r}",
            )
            ids.append(item["id"])
        _assert(len(ids) == len(set(ids)), f"{label} {key} anchor id 重复")
    constraint_ids = {item["id"] for item in goal.get("constraints") or []}
    criterion_ids = {item["id"] for item in goal.get("decision_criteria") or []}
    _assert("CON-01" in constraint_ids, f"{label} goal 缺 CON-01 锚点")
    _assert("DC-01" in criterion_ids, f"{label} goal 缺 DC-01 锚点")
    goal_ref = {
        "goal_id": goal["goal_id"],
        "version": _version_of(goal),
        "content_hash": _canonical_hash(goal),
        "path": "targets/goal.json",
    }
    return goal, goal_ref


def _check_graph_planning(run_dir: Path, label: str) -> dict[str, Any]:
    graph = _read_json(run_dir / "graph.json", label)
    tasks = graph.get("tasks") or []
    planning = [task for task in tasks if task.get("phase") == "planning"]
    _assert(
        [task.get("id") for task in planning] == PLANNING_IDS,
        f"{label} graph 规划任务 ID 错：{[t.get('id') for t in planning]}",
    )
    evaluation = next(task for task in planning if task.get("id") == "P-EVALUATION")
    _assert(
        evaluation.get("kind") == "doc" and evaluation.get("playbook") == "evaluation.v1",
        f"{label} P-EVALUATION 图任务异常：{evaluation!r}",
    )
    playbook = (graph.get("workflow") or {}).get("playbooks", {}).get("evaluation.v1")
    _assert(
        isinstance(playbook, dict)
        and playbook.get("entry") == "N_evaluation"
        and playbook.get("retry_entry") == "N_evaluation"
        and "N_evaluation" in (playbook.get("nodes") or []),
        f"{label} evaluation.v1 playbook 异常：{playbook!r}",
    )
    return graph


def _check_completed_basic(
    run_dir: Path, label: str, *, expect_docs_frozen: bool = True
) -> dict[str, Any]:
    state = _read_json(run_dir / "state.json", label)
    manifest = _read_json(run_dir / "manifest.json", label)
    _assert(state.get("status") == "completed", f"{label} state.status={state.get('status')!r}")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and sealed_at.strip(),
        f"{label} manifest.sealed_at 为空：{sealed_at!r}",
    )
    eval_meta = manifest.get("evaluation")
    _assert(
        isinstance(eval_meta, dict)
        and eval_meta.get("cycle_id") == "ecycle-0001"
        and eval_meta.get("policy_version") == "se-evaluation-policy-v1"
        and eval_meta.get("template_version") == "se.evaluation.report.v1"
        and eval_meta.get("checklist_version") == "se-evaluation-checks-v1"
        and eval_meta.get("max_revisions") == 2,
        f"{label} manifest.evaluation 元信息错：{eval_meta!r}",
    )
    tasks = state.get("tasks") or []
    ids = [task.get("id") for task in tasks]
    _assert(ids[: len(PLANNING_IDS)] == PLANNING_IDS, f"{label} state 规划任务 ID 错：{ids}")
    bad = [(task.get("id"), task.get("status")) for task in tasks if task.get("status") != "DONE"]
    _assert(not bad, f"{label} 非 DONE 任务：{bad}")
    events = _events(run_dir)
    completed = _events_of(events, "run_completed")
    _assert(len(completed) == 1, f"{label} run_completed 事件数为 {len(completed)}")
    _assert(
        completed[0].get("sealed") is True and completed[0].get("sealed_at") == sealed_at,
        f"{label} run_completed 与 manifest.sealed_at 不一致",
    )
    _assert(not _events_of(events, "run_failed"), f"{label} completed run 出现 run_failed")
    if expect_docs_frozen:
        artifacts = run_dir / "artifacts"
        for name in (
            "discussion.md",
            "proposal.md",
            "requirement.md",
            "spec.md",
            "design.md",
            "test.md",
            "task.md",
        ):
            path = artifacts / name
            _assert(path.is_file(), f"{label} 缺少 {name}")
            text = path.read_text(encoding="utf-8")
            _assert("doc_status: frozen" in text, f"{label} {name} 未 frozen")
    _check_graph_planning(run_dir, label)
    return state


def _check_finding_shape(
    finding: Any,
    *,
    eval_id: str,
    seat: str,
    revision_id: str,
    label: str,
) -> None:
    _assert(isinstance(finding, dict), f"{label} finding 非对象：{finding!r}")
    assert isinstance(finding, dict)
    fid = str(finding.get("id") or "")
    _assert(bool(FINDING_ID_RE.fullmatch(fid)), f"{label} finding id 非法：{fid!r}")
    _assert(finding.get("seat") == seat, f"{label} finding {fid} seat 不符")
    _assert(
        fid.startswith(f"{eval_id}/{seat}/"),
        f"{label} finding {fid} 未使用当前 evaluation_id {eval_id}",
    )
    _assert(finding.get("severity") in {"blocking", "advisory"}, f"{label} {fid} severity 错")
    _assert(finding.get("kind") in {"fixable", "owner_decision"}, f"{label} {fid} kind 错")
    _assert(
        bool(CATEGORY_RE.fullmatch(str(finding.get("category") or ""))),
        f"{label} {fid} category 非法",
    )
    target = finding.get("target")
    _assert(isinstance(target, dict), f"{label} {fid} target 非对象")
    _assert(target.get("artifact") == "proposal", f"{label} {fid} target.artifact 错")
    _assert(target.get("revision") == revision_id, f"{label} {fid} target.revision 错")
    _assert(
        isinstance(target.get("anchor"), str) and target["anchor"].strip(),
        f"{label} {fid} anchor 空",
    )
    _assert(isinstance(target.get("quote"), str), f"{label} {fid} quote 非字符串")
    for key in ("claim", "rationale", "required_change", "affected_goal_or_rule"):
        _assert(
            isinstance(finding.get(key), str) and finding[key].strip(),
            f"{label} {fid}.{key} 为空",
        )
    _assert(
        isinstance(finding.get("missing_material"), str), f"{label} {fid} missing_material 非字符串"
    )
    if finding.get("severity") == "blocking" and str(finding.get("category", "")).startswith(
        "missing_"
    ):
        _assert(
            bool(str(finding.get("missing_material") or "").strip()),
            f"{label} {fid} 缺 missing_material",
        )
    _assert(finding.get("status") == "open", f"{label} {fid} 新 finding status 应为 open")
    evidence = finding.get("evidence")
    _assert(isinstance(evidence, list) and evidence, f"{label} {fid} evidence 为空")
    for item in evidence:
        _assert(
            isinstance(item, dict)
            and item.get("source") in {"proposal", "goal", "plan", "discussion", "missing"}
            and isinstance(item.get("ref"), str)
            and item["ref"].strip()
            and isinstance(item.get("quote"), str)
            and item["quote"].strip(),
            f"{label} {fid} evidence 项非法：{item!r}",
        )


def _check_review(run_dir: Path, request: dict[str, Any], seat: str, label: str) -> dict[str, Any]:
    eval_id = str(request["evaluation_id"])
    round_no = int(request["round_no"])
    eval_dir = _eval_dir(run_dir, eval_id)
    path = eval_dir / "reviews" / f"{seat}.json"
    _assert(path.is_file(), f"{label} 缺少 reviews/{seat}.json")
    review = _read_json(path, label)
    _assert(review.get("schema_version") == "se.evaluation.review.v1", f"{label} review 版本错")
    _assert(review.get("review_id") == f"{eval_id}/{seat}/R{round_no}", f"{label} review_id 错")
    _assert(review.get("evaluation_id") == eval_id, f"{label} review evaluation_id 错")
    _assert(review.get("cycle_id") == "ecycle-0001", f"{label} review cycle_id 错")
    _assert(review.get("round_no") == round_no, f"{label} review round_no 错")
    _assert(review.get("seat") == seat, f"{label} review seat 错")
    revision_id = str(request["proposal"]["revision_id"])
    _assert(
        review.get("target")
        == {
            "proposal_revision_id": revision_id,
            "content_hash": request["proposal"]["content_hash"],
        },
        f"{label} review {seat} target 与请求不一致",
    )
    _assert(
        review.get("plan_ref")
        == {
            "plan_id": request["plan_ref"]["plan_id"],
            "content_hash": request["plan_ref"]["content_hash"],
        },
        f"{label} review {seat} plan_ref 与请求不一致",
    )
    _assert(review.get("status") == "complete", f"{label} review {seat} status 非 complete")
    _assert(isinstance(review.get("notes"), list), f"{label} review {seat} notes 非数组")
    findings = review.get("findings")
    _assert(isinstance(findings, list), f"{label} review {seat} findings 非数组")
    seen_ids: set[str] = set()
    for finding in findings:
        _check_finding_shape(
            finding, eval_id=eval_id, seat=seat, revision_id=revision_id, label=label
        )
        _assert(finding["id"] not in seen_ids, f"{label} finding id 重复：{finding['id']}")
        seen_ids.add(finding["id"])
    prior_reviews = review.get("prior_finding_reviews")
    _assert(isinstance(prior_reviews, list), f"{label} review {seat} prior_finding_reviews 非数组")
    expected_prior = [
        str(item.get("id"))
        for item in request.get("prior_blocking_findings") or []
        if isinstance(item, Mapping)
        and item.get("seat") == seat
        and item.get("severity") == "blocking"
        and item.get("status") == "open"
    ]
    actual_prior = [str(item.get("finding_id")) for item in prior_reviews if isinstance(item, dict)]
    _assert(
        sorted(actual_prior) == sorted(expected_prior)
        and len(actual_prior) == len(set(actual_prior)),
        f"{label} review {seat} prior_finding_reviews 覆盖 {actual_prior} != {expected_prior}",
    )
    for item in prior_reviews:
        _assert(isinstance(item, dict), f"{label} prior_finding_reviews 项非对象")
        _assert(
            item.get("resolution") in {"resolved", "unresolved", "withdrawn"},
            f"{label} prior resolution 错",
        )
        _assert(
            isinstance(item.get("reason"), str) and item["reason"].strip(),
            f"{label} prior reason 空",
        )
        evidence = item.get("evidence")
        _assert(
            isinstance(evidence, list)
            and all(
                isinstance(ev, dict)
                and ev.get("source") in {"proposal", "goal", "plan", "discussion"}
                and str(ev.get("ref") or "").strip()
                and str(ev.get("quote") or "").strip()
                for ev in evidence
            ),
            f"{label} prior evidence 非法",
        )
    return review


def _check_plan(run_dir: Path, eval_id: str, label: str) -> tuple[dict[str, Any], str]:
    path = _eval_dir(run_dir, eval_id) / "plan.json"
    _assert(path.is_file(), f"{label} {eval_id} 缺少 plan.json")
    plan = _read_json(path, label)
    _assert(plan.get("schema_version") == "se.evaluation.plan.v1", f"{label} plan 版本错")
    _assert(plan.get("plan_id") == "evalplan-0001", f"{label} plan_id 错")
    _assert(plan.get("policy_version") == "se-evaluation-policy-v1", f"{label} policy_version 错")
    _assert(plan.get("checklist_version") == "se-evaluation-checks-v1", f"{label} checklist 错")
    _assert(plan.get("template_version") == "se.evaluation.report.v1", f"{label} template 错")
    _assert(
        plan.get("max_revisions") == 2, f"{label} plan.max_revisions={plan.get('max_revisions')!r}"
    )
    _assert(plan.get("seats") == list(EVAL_SEATS), f"{label} plan.seats 错")
    _assert(plan.get("severity_levels") == ["blocking", "advisory"], f"{label} plan severity 错")
    _assert(plan.get("finding_kinds") == ["fixable", "owner_decision"], f"{label} plan kinds 错")
    _assert(
        plan.get("finding_statuses") == ["open", "resolved", "withdrawn", "waived"],
        f"{label} plan statuses 错",
    )
    checks = plan.get("seat_checks")
    _assert(
        isinstance(checks, dict) and set(checks) == set(EVAL_SEATS), f"{label} seat_checks keys 错"
    )
    for seat in EVAL_SEATS:
        items = checks[seat]
        _assert(isinstance(items, list) and items, f"{label} seat_checks[{seat}] 为空")
        for item in items:
            _assert(
                isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and item["id"].strip()
                and isinstance(item.get("description"), str)
                and item["description"].strip(),
                f"{label} seat_checks[{seat}] 项非法",
            )
    return plan, _canonical_hash(plan)


def _check_request_and_input(
    run_dir: Path,
    eval_id: str,
    *,
    round_no: int,
    revision_no: int,
    revisions_used: int,
    goal: dict[str, Any],
    goal_ref: dict[str, Any],
    plan: dict[str, Any],
    plan_hash: str,
    label: str,
    expected_prior_ids: list[str] | None = None,
    expect_author_response: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    eval_dir = _eval_dir(run_dir, eval_id)
    request_path = eval_dir / "request.json"
    _assert(request_path.is_file(), f"{label} {eval_id} 缺少 request.json")
    request = _read_json(request_path, label)
    revision_id = f"proposal-0001-r{revision_no}"
    revision_path = run_dir / "targets" / f"{revision_id}.md"
    _assert(revision_path.is_file(), f"{label} 缺少冻结快照 targets/{revision_id}.md")
    snapshot_text = revision_path.read_text(encoding="utf-8")
    snapshot_hash = _content_hash(snapshot_text)
    _assert(request.get("schema_version") == "se.evaluation.request.v1", f"{label} request 版本错")
    _assert(request.get("run_id") == run_dir.name, f"{label} request.run_id 错")
    _assert(request.get("evaluation_id") == eval_id, f"{label} request.evaluation_id 错")
    _assert(request.get("cycle_id") == "ecycle-0001", f"{label} request.cycle_id 错")
    _assert(request.get("round_no") == round_no, f"{label} request.round_no 错")
    _assert(
        request.get("revisions_used") == revisions_used,
        f"{label} request.revisions_used={request.get('revisions_used')!r} 期望 {revisions_used}",
    )
    _assert(
        request.get("template_version") == "se.evaluation.report.v1", f"{label} request template 错"
    )
    _assert(
        request.get("policy_version") == "se-evaluation-policy-v1", f"{label} request policy 错"
    )
    _assert(
        request.get("checklist_version") == "se-evaluation-checks-v1",
        f"{label} request checklist 错",
    )
    _assert(
        request.get("goal_snapshot") == goal,
        f"{label} request.goal_snapshot 与 targets/goal.json 不一致",
    )
    _assert(
        request.get("goal_ref") == goal_ref,
        f"{label} request.goal_ref 错：{request.get('goal_ref')!r}",
    )
    _assert(request.get("plan") == plan, f"{label} request.plan 与 plan.json 不一致")
    _assert(
        request.get("plan_ref")
        == {
            "plan_id": "evalplan-0001",
            "policy_version": "se-evaluation-policy-v1",
            "content_hash": plan_hash,
        },
        f"{label} request.plan_ref 错：{request.get('plan_ref')!r}",
    )
    proposal = request.get("proposal")
    _assert(isinstance(proposal, dict), f"{label} request.proposal 非对象")
    _assert(proposal.get("proposal_id") == "proposal-0001", f"{label} proposal_id 错")
    _assert(proposal.get("revision_id") == revision_id, f"{label} proposal.revision_id 错")
    _assert(proposal.get("revision_no") == revision_no, f"{label} proposal.revision_no 错")
    _assert(proposal.get("path") == f"targets/{revision_id}.md", f"{label} proposal.path 错")
    _assert(
        proposal.get("content_hash") == snapshot_hash, f"{label} proposal.content_hash 与快照不一致"
    )
    _assert(
        proposal.get("full_text") == snapshot_text, f"{label} proposal.full_text 与冻结快照不一致"
    )
    _assert(request.get("seats") == list(EVAL_SEATS), f"{label} request.seats 错")
    prior = request.get("prior_blocking_findings")
    _assert(isinstance(prior, list), f"{label} prior_blocking_findings 非数组")
    prior_ids = [str(item.get("id")) for item in prior if isinstance(item, dict)]
    if expected_prior_ids is not None:
        _assert(
            sorted(prior_ids) == sorted(expected_prior_ids),
            f"{label} prior ids {prior_ids} != {expected_prior_ids}",
        )
    _assert(
        isinstance(request.get("discussion_open_questions"), list), f"{label} open_questions 非数组"
    )
    if expect_author_response:
        _assert(
            isinstance(request.get("author_response"), dict),
            f"{label} request.author_response 缺失",
        )
        _assert(
            isinstance(request.get("author_response_ref"), str)
            and request["author_response_ref"].strip(),
            f"{label} request.author_response_ref 缺失",
        )
    else:
        _assert(
            request.get("author_response") is None, f"{label} request.author_response 应为 null"
        )
        _assert(
            request.get("author_response_ref") is None,
            f"{label} request.author_response_ref 应为 null",
        )
    input_path = eval_dir / "input-snapshot.json"
    _assert(input_path.is_file(), f"{label} {eval_id} 缺少 input-snapshot.json")
    snap = _read_json(input_path, label)
    _assert(
        snap.get("schema_version") == "se.evaluation.input_snapshot.v1",
        f"{label} input_snapshot 版本错",
    )
    _assert(snap.get("run_id") == run_dir.name, f"{label} input_snapshot.run_id 错")
    _assert(snap.get("evaluation_id") == eval_id, f"{label} input_snapshot.evaluation_id 错")
    _assert(snap.get("cycle_id") == "ecycle-0001", f"{label} input_snapshot.cycle_id 错")
    _assert(snap.get("round_no") == round_no, f"{label} input_snapshot.round_no 错")
    _assert(
        snap.get("request_ref") == f"evaluations/{eval_id}/request.json",
        f"{label} input_snapshot.request_ref 错",
    )
    _assert(snap.get("request_hash") == _canonical_hash(request), f"{label} request_hash 不一致")
    _assert(snap.get("goal_hash") == goal_ref["content_hash"], f"{label} goal_hash 不一致")
    _assert(snap.get("plan_hash") == plan_hash, f"{label} plan_hash 不一致")
    _assert(snap.get("proposal_revision_id") == revision_id, f"{label} proposal_revision_id 不一致")
    _assert(snap.get("proposal_hash") == snapshot_hash, f"{label} proposal_hash 不一致")
    _assert(
        snap.get("prior_findings_hash") == _canonical_hash(prior),
        f"{label} prior_findings_hash 不一致",
    )
    if request.get("author_response") is None:
        _assert(snap.get("author_response_hash") is None, f"{label} author_response_hash 应为 null")
    else:
        _assert(
            snap.get("author_response_hash") == _canonical_hash(request["author_response"]),
            f"{label} author_response_hash 不一致",
        )
    without_input = {key: value for key, value in snap.items() if key != "input_hash"}
    _assert(snap.get("input_hash") == _canonical_hash(without_input), f"{label} input_hash 不一致")
    return request, snap


def _check_decision(
    run_dir: Path,
    eval_id: str,
    request: dict[str, Any],
    *,
    expected_outcome: str,
    expected_rule: str,
    expected_reason: str,
    label: str,
) -> tuple[dict[str, Any], str]:
    path = _eval_dir(run_dir, eval_id) / "decision.json"
    _assert(path.is_file(), f"{label} {eval_id} 缺少 decision.json")
    decision = _read_json(path, label)
    round_no = int(request["round_no"])
    decision_id = f"evaldec-{int(eval_id.split('-')[1]):04d}"
    _assert(
        decision.get("schema_version") == "se.evaluation.decision.v1", f"{label} decision 版本错"
    )
    _assert(decision.get("decision_id") == decision_id, f"{label} decision_id 错")
    _assert(decision.get("cycle_id") == "ecycle-0001", f"{label} decision.cycle_id 错")
    _assert(decision.get("evaluation_id") == eval_id, f"{label} decision.evaluation_id 错")
    _assert(decision.get("round_no") == round_no, f"{label} decision.round_no 错")
    _assert(
        decision.get("target")
        == {
            "proposal_revision_id": request["proposal"]["revision_id"],
            "content_hash": request["proposal"]["content_hash"],
        },
        f"{label} decision.target 与请求不一致",
    )
    _assert(
        decision.get("policy_version") == "se-evaluation-policy-v1", f"{label} decision policy 错"
    )
    _assert(decision.get("execution_status") == "complete", f"{label} decision execution_status 错")
    _assert(
        decision.get("outcome") == expected_outcome,
        f"{label} decision.outcome={decision.get('outcome')!r} 期望 {expected_outcome}",
    )
    rule_id = decision.get("rule_id")
    _assert(rule_id in REASON_BY_RULE, f"{label} decision.rule_id 非法：{rule_id!r}")
    rule_outcome, rule_reason = REASON_BY_RULE[rule_id]
    _assert(
        decision.get("outcome") == rule_outcome and decision.get("reason_codes") == [rule_reason],
        f"{label} decision rule/reason/outcome 不一致：{decision.get('reason_codes')!r}",
    )
    _assert(rule_id == expected_rule, f"{label} rule_id={rule_id!r} 期望 {expected_rule}")
    _assert(
        decision.get("reason_codes") == [expected_reason],
        f"{label} reason_codes={decision.get('reason_codes')!r} 期望 [{expected_reason}]",
    )
    open_ids = decision.get("open_blocking_finding_ids")
    advisory_ids = decision.get("advisory_finding_ids")
    _assert(
        isinstance(open_ids, list) and isinstance(advisory_ids, list),
        f"{label} decision ids 非数组",
    )
    for ids in (open_ids, advisory_ids):
        _assert(
            ids
            == sorted(ids, key=lambda fid: (SEAT_ORDER.get(str(fid).split("/")[1], 9), str(fid))),
            f"{label} decision ids 未按 seat+finding_id 排序：{ids}",
        )
    budget = decision.get("budget")
    _assert(isinstance(budget, dict), f"{label} decision.budget 非对象")
    max_revisions = int(budget.get("max_revisions"))
    used = int(budget.get("revisions_used"))
    _assert(
        used == int(request["revisions_used"]),
        f"{label} decision.budget.revisions_used 与请求不一致",
    )
    _assert(
        budget.get("revisions_remaining") == max(0, max_revisions - used),
        f"{label} decision.budget.revisions_remaining 错：{budget!r}",
    )
    next_action = decision.get("next_action")
    _assert(isinstance(next_action, dict), f"{label} decision.next_action 非对象")
    expected_type = {"pass": "accept", "revise": "revise", "needs_human": "needs_human"}[
        expected_outcome
    ]
    _assert(
        next_action.get("type") == expected_type, f"{label} next_action.type 错：{next_action!r}"
    )
    if expected_outcome == "revise":
        _assert(
            next_action.get("revision_request_ref")
            == f"evaluations/{eval_id}/revision-request.json",
            f"{label} revision_request_ref 错：{next_action!r}",
        )
    if expected_outcome == "needs_human":
        _assert(
            next_action.get("evaluation_report_ref") == f"evaluations/{eval_id}/evaluation.md",
            f"{label} evaluation_report_ref 错：{next_action!r}",
        )
    prior_results = decision.get("prior_finding_results")
    _assert(isinstance(prior_results, list), f"{label} prior_finding_results 非数组")
    return decision, _canonical_hash(decision)


def _section(text: str, start: str, end: str | None) -> str:
    begin = text.find(start)
    _assert(begin >= 0, f"evaluation.md 缺少章节 {start}")
    if end is None:
        return text[begin:]
    finish = text.find(end, begin + len(start))
    _assert(finish > begin, f"evaluation.md 章节顺序异常：{start} / {end}")
    return text[begin:finish]


def _check_report(
    run_dir: Path,
    eval_id: str,
    request: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    decision: dict[str, Any],
    *,
    label: str,
) -> str:
    path = _eval_dir(run_dir, eval_id) / "evaluation.md"
    _assert(path.is_file(), f"{label} {eval_id} 缺少 evaluation.md")
    text = path.read_text(encoding="utf-8")
    expected_head = (
        "report_type: evaluation\n"
        "report_version: se.evaluation.report.v1\n"
        f"evaluation_id: {eval_id}\n"
    )
    _assert(text.startswith(expected_head), f"{label} {eval_id} evaluation.md YAML 头错")
    _assert("# 多智能体评价报告" in text, f"{label} {eval_id} 缺固定一级标题")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    _assert(
        headings == REPORT_HEADINGS,
        f"{label} {eval_id} 八章节标题/顺序不符：{headings}",
    )
    subheadings = [line for line in text.splitlines() if line.startswith("### ")]
    _assert(
        subheadings == REPORT_SUBHEADINGS,
        f"{label} {eval_id} 固定子章节不符：{subheadings}",
    )
    for forbidden in ("综合评价", "最终建议", "模型投票结果"):
        _assert(forbidden not in text, f"{label} {eval_id} 报告出现模板外内容 {forbidden}")
    outcome = str(decision["outcome"])
    round_no = int(request["round_no"])
    revision_no = int(request["proposal"]["revision_no"])
    s1 = _section(text, "## 1. 本轮评价是什么", "## 2. 自动结论与下一步")
    for needle in (
        run_dir.name,
        eval_id,
        "ecycle-0001",
        str(round_no),
        str(request["revisions_used"]),
        request["proposal"]["proposal_id"],
        request["proposal"]["content_hash"],
        request["goal_ref"]["version"],
        request["goal_ref"]["content_hash"],
        request["plan_ref"]["plan_id"],
        request["plan_ref"]["policy_version"],
        request["plan_ref"]["content_hash"],
        "se-evaluation-checks-v1",
        "se.evaluation.report.v1",
    ):
        _assert(needle in s1, f"{label} {eval_id} 报告第1节缺 {needle!r}")
    _assert(
        re.search(rf"{re.escape(request['proposal']['proposal_id'])}[\s-]+r{revision_no}\b", s1)
        is not None,
        f"{label} {eval_id} 报告第1节方案修订显示缺失",
    )
    for seat in EVAL_SEATS:
        review = reviews[seat]
        _assert(review["review_id"] in s1, f"{label} {eval_id} 报告第1节缺 {seat} review_id")
        _assert(
            _canonical_hash(review) in s1,
            f"{label} {eval_id} 报告第1节缺 {seat} review hash",
        )
    s2 = _section(text, "## 2. 自动结论与下一步", "## 3. 需要处理的问题")
    _assert(OUTCOME_LABEL[outcome] in s2, f"{label} {eval_id} 第2节自动结论文字错")
    _assert(str(decision["reason_codes"][0]) in s2, f"{label} {eval_id} 第2节缺 reason code")
    _assert(str(decision["decision_id"]) in s2, f"{label} {eval_id} 第2节缺 decision_id")
    if outcome == "needs_human":
        conclusion = re.search(r"\|\s*自动结论\s*\|\s*([^|\n]+)\|", s2)
        _assert(
            conclusion is not None
            and "等待人工决定" in conclusion.group(1)
            and "通过" not in conclusion.group(1),
            f"{label} {eval_id} 等待人工时第2节自动结论不得写成通过",
        )
    s31 = _section(text, "### 3.1 尚未解决的必须修改项", "### 3.2 建议项")
    s32 = _section(text, "### 3.2 建议项", "## 4. 待人工决定")
    all_findings = {
        finding["id"]: (seat, finding)
        for seat in EVAL_SEATS
        for finding in reviews[seat].get("findings") or []
    }
    for finding_id in decision.get("open_blocking_finding_ids") or []:
        _assert(str(finding_id) in s31, f"{label} {eval_id} 3.1 缺阻断项 {finding_id}")
        if str(finding_id) in all_findings:
            finding = all_findings[str(finding_id)][1]
            for key in ("claim", "required_change"):
                _assert(str(finding[key]) in s31, f"{label} {eval_id} 3.1 缺 {finding_id} {key}")
    if not decision.get("open_blocking_finding_ids"):
        _assert("无。" in s31, f"{label} {eval_id} 3.1 无内容应写 无。")
    for finding_id in decision.get("advisory_finding_ids") or []:
        _assert(str(finding_id) in s32, f"{label} {eval_id} 3.2 缺建议项 {finding_id}")
    if not decision.get("advisory_finding_ids"):
        _assert("无。" in s32, f"{label} {eval_id} 3.2 无内容应写 无。")
    s4 = _section(text, "## 4. 待人工决定", "## 5. 各评审席位的意见")
    if outcome == "needs_human":
        markers = [
            "1. **要决定什么。**",
            "2. **为什么需要人决定。**",
            "3. **可选处理。**",
            "4. **自动评价已经确定的结论。**",
            "5. **如果接受风险，要留下什么条件。**",
        ]
        positions = [s4.find(marker) for marker in markers]
        _assert(all(pos >= 0 for pos in positions), f"{label} {eval_id} 第4节五项不齐：{positions}")
        _assert(positions == sorted(positions), f"{label} {eval_id} 第4节五项顺序错")
    else:
        _assert("无。" in s4, f"{label} {eval_id} 非待决时第4节应写 无。")
    seat_sections = {
        "requirement": ("### 5.1 需求与范围", "### 5.2 技术可行性与风险"),
        "feasibility": ("### 5.2 技术可行性与风险", "### 5.3 交付与验证"),
        "delivery": ("### 5.3 交付与验证", "## 6. 与上一轮相比"),
    }
    field_labels = (
        "- 类型：",
        "- 问题种类：",
        "- 方案位置：",
        "- 观察与问题：",
        "- 依据：",
        "- 为什么是问题：",
        "- 缺少的材料：",
        "- 要求怎样修改：",
        "- 对应目标或规则：",
        "- 当前状态：",
        "- 关联的旧问题：",
    )
    for seat in EVAL_SEATS:
        start, end = seat_sections[seat]
        block = _section(text, start, end)
        findings = reviews[seat].get("findings") or []
        if not findings:
            _assert(
                "无。" in block, f"{label} {eval_id} 5.{EVAL_SEATS.index(seat) + 1} 无发现应写 无。"
            )
        for finding in findings:
            _assert(finding["id"] in block, f"{label} {eval_id} 第5节缺 {finding['id']}")
            for label_text in field_labels:
                _assert(label_text in block, f"{label} {eval_id} 第5节缺字段 {label_text}")
            for key in ("claim", "rationale", "required_change", "affected_goal_or_rule"):
                _assert(
                    str(finding[key]) in block, f"{label} {eval_id} 第5节缺 {finding['id']}.{key}"
                )
            _assert(
                ("必须修改" if finding["severity"] == "blocking" else "建议") in block,
                f"{label} {eval_id} 第5节问题类型显示错",
            )
    s61 = _section(text, "### 6.1 旧问题复核", "### 6.2 本轮新发现的问题")
    s62 = _section(text, "### 6.2 本轮新发现的问题", "### 6.3 作者异议与评审回应")
    s63 = _section(text, "### 6.3 作者异议与评审回应", "### 6.4 修改次数")
    s64 = _section(text, "### 6.4 修改次数", "## 7. 决定依据与待补事项")
    prior_items = [
        item for seat in EVAL_SEATS for item in reviews[seat].get("prior_finding_reviews") or []
    ]
    if not prior_items and round_no == 1:
        _assert("首次评价，无旧问题。" in s61, f"{label} {eval_id} 6.1 首次评价写法错")
    for item in prior_items:
        _assert(item["finding_id"] in s61, f"{label} {eval_id} 6.1 缺旧问题 {item['finding_id']}")
        _assert("已解决" in s61 and "是" in s61, f"{label} {eval_id} 6.1 解决结果显示缺失")
    new_ids = [
        finding["id"] for seat in EVAL_SEATS for finding in reviews[seat].get("findings") or []
    ]
    if new_ids:
        for finding_id in new_ids:
            _assert(finding_id in s62, f"{label} {eval_id} 6.2 缺新问题 {finding_id}")
    else:
        _assert("无。" in s62, f"{label} {eval_id} 6.2 无新问题应写 无。")
    _assert("无。" in s63 or s63.strip(), f"{label} {eval_id} 6.3 空")
    for line_prefix in (
        "- 周期内已进行的方案修改：",
        "- 默认上限：",
        "- 剩余：",
        "- 人工追加或调整：",
    ):
        _assert(line_prefix in s64, f"{label} {eval_id} 6.4 缺 {line_prefix}")
    _assert(
        re.search(rf"- 周期内已进行的方案修改：\s*{request['revisions_used']}\b", s64) is not None,
        f"{label} {eval_id} 6.4 revisions_used 值错",
    )
    s7 = _section(text, "## 7. 决定依据与待补事项", "## 8. 去哪里核对原件")
    for line_prefix in (
        "- 规则用到的输入：",
        "- 规则程序版本：",
        "- 触发结论的规则：",
        "- 技术失败：",
        "- 证据不足：",
        "- 作者未回应或材料未到：",
    ):
        _assert(line_prefix in s7, f"{label} {eval_id} 第7节缺 {line_prefix}")
    _assert(str(decision["rule_id"]) in s7, f"{label} {eval_id} 第7节缺 rule_id")
    _assert("se-evaluation-policy-v1" in s7, f"{label} {eval_id} 第7节缺 policy 版本")
    s8 = _section(text, "## 8. 去哪里核对原件", None)
    for row in (
        "本轮请求",
        "需求与范围评审",
        "技术可行性与风险评审",
        "交付与验证评审",
        "自动决定",
        "修改要求",
        "作者回应",
        "人工决定",
        "相关调用记录",
    ):
        _assert(row in s8, f"{label} {eval_id} 第8节缺行 {row}")
    for ref in (
        f"evaluations/{eval_id}/request.json",
        f"evaluations/{eval_id}/reviews/requirement.json",
        f"evaluations/{eval_id}/reviews/feasibility.json",
        f"evaluations/{eval_id}/reviews/delivery.json",
        f"evaluations/{eval_id}/decision.json",
    ):
        _assert(ref in s8, f"{label} {eval_id} 第8节缺路径 {ref}")
    if outcome == "revise":
        _assert(
            f"evaluations/{eval_id}/revision-request.json" in s8,
            f"{label} {eval_id} 第8节缺修改要求路径",
        )
    if outcome == "pass":
        _assert("不适用" in s8, f"{label} {eval_id} 第8节 pass 应含不适用")
    return text


def _check_acceptance(
    run_dir: Path,
    acceptance_id: str,
    *,
    acceptance_kind: str,
    revision_no: int,
    evaluation_id: str,
    decision_id: str,
    human_decision_id: str | None,
    conditions: list[str],
    waived_ids: list[str],
    expected_goal_ref: dict[str, Any],
    human_waiver_records: dict[str, dict[str, Any]] | None = None,
    label: str,
) -> dict[str, Any]:
    path = run_dir / "acceptances" / f"{acceptance_id}.json"
    _assert(path.is_file(), f"{label} 缺少 acceptances/{acceptance_id}.json")
    record = _read_json(path, label)
    revision_id = f"proposal-0001-r{revision_no}"
    snapshot_path = run_dir / "targets" / f"{revision_id}.md"
    _assert(snapshot_path.is_file(), f"{label} 缺少冻结快照 {revision_id}")
    snapshot_text = snapshot_path.read_text(encoding="utf-8")
    snapshot_hash = _content_hash(snapshot_text)
    _assert(
        record.get("schema_version") == "se.evaluation.acceptance_record.v1",
        f"{label} acceptance 版本错",
    )
    _assert(record.get("acceptance_id") == acceptance_id, f"{label} acceptance_id 错")
    _assert(record.get("cycle_id") == "ecycle-0001", f"{label} acceptance.cycle_id 错")
    _assert(record.get("evaluation_id") == evaluation_id, f"{label} acceptance.evaluation_id 错")
    _assert(record.get("decision_id") == decision_id, f"{label} acceptance.decision_id 错")
    _assert(
        record.get("human_decision_id") == human_decision_id,
        f"{label} acceptance.human_decision_id 错",
    )
    _assert(record.get("acceptance_kind") == acceptance_kind, f"{label} acceptance_kind 错")
    _assert(
        record.get("proposal_revision_id") == revision_id,
        f"{label} acceptance.proposal_revision_id 错",
    )
    _assert(
        record.get("proposal_hash") == snapshot_hash,
        f"{label} acceptance.proposal_hash 与冻结快照不一致",
    )
    _assert(
        record.get("proposal_path") == f"targets/{revision_id}.md",
        f"{label} acceptance.proposal_path 错",
    )
    _assert(record.get("goal_ref") == expected_goal_ref, f"{label} acceptance.goal_ref 错")
    _assert(
        record.get("conditions") == conditions,
        f"{label} acceptance.conditions 错：{record.get('conditions')!r}",
    )
    waived = record.get("waived_blocking_findings")
    _assert(isinstance(waived, list), f"{label} waived_blocking_findings 非数组")
    waived_ids_actual = [str(item.get("finding_id")) for item in waived if isinstance(item, dict)]
    _assert(
        sorted(waived_ids_actual) == sorted(waived_ids),
        f"{label} waived ids {waived_ids_actual} != {waived_ids}",
    )
    for item in waived:
        _assert(isinstance(item, dict), f"{label} waiver 非对象")
        for key in ("finding_id", "seat", "claim", "risk", "reason"):
            _assert(
                isinstance(item.get(key), str) and item[key].strip(), f"{label} waiver 缺 {key}"
            )
        _assert(
            item.get("risk") == item.get("claim"), f"{label} waiver.risk 应固定取 finding.claim"
        )
        _assert(
            item.get("conditions") == conditions,
            f"{label} waiver.conditions 应等于 required_changes",
        )
        if human_waiver_records and item["finding_id"] in human_waiver_records:
            source = human_waiver_records[item["finding_id"]]
            _assert(item["claim"] == source["claim"], f"{label} waiver claim 与 finding 不一致")
    for item in record.get("advisory_findings") or []:
        _assert(
            isinstance(item, dict)
            and all(
                isinstance(item.get(key), str) and item[key].strip()
                for key in ("finding_id", "seat", "claim", "required_change")
            ),
            f"{label} acceptance.advisory_findings 项非法",
        )
    accepted_at = record.get("accepted_at")
    _assert(isinstance(accepted_at, str) and "T" in accepted_at, f"{label} accepted_at 非 ISO-8601")
    return record


def _check_human_decision(
    run_dir: Path,
    eval_id: str,
    hd_id: str,
    *,
    decision: str,
    reason: str,
    required_changes: list[str],
    extra_revisions: int,
    expected_automation_id: str | None,
    expected_waived_ids: list[str],
    expected_conditions: list[str],
    command_file: str,
    label: str,
) -> tuple[dict[str, Any], str]:
    eval_dir = _eval_dir(run_dir, eval_id)
    json_path = eval_dir / "human-decisions" / f"{hd_id}.json"
    md_path = eval_dir / "human-decisions" / f"{hd_id}.md"
    _assert(json_path.is_file(), f"{label} 缺少 {eval_id}/human-decisions/{hd_id}.json")
    _assert(md_path.is_file(), f"{label} 缺少 {eval_id}/human-decisions/{hd_id}.md")
    record = _read_json(json_path, label)
    _assert(record.get("schema_version") == "se.evaluation.human_decision.v1", f"{label} hd 版本错")
    _assert(record.get("human_decision_id") == hd_id, f"{label} hd id 错")
    _assert(record.get("evaluation_id") == eval_id, f"{label} hd evaluation_id 错")
    _assert(record.get("cycle_id") == "ecycle-0001", f"{label} hd cycle_id 错")
    decision_path = eval_dir / "decision.json"
    decision_record = _read_json_safe(decision_path)
    revision_id = (
        str(decision_record.get("target", {}).get("proposal_revision_id"))
        if isinstance(decision_record, dict)
        else "proposal-0001-r1"
    )
    _assert(
        record.get("proposal_revision_id") == revision_id, f"{label} hd proposal_revision_id 错"
    )
    snapshot = run_dir / "targets" / f"{revision_id}.md"
    _assert(snapshot.is_file(), f"{label} 缺少 hd 对应快照 {revision_id}")
    _assert(
        record.get("proposal_hash") == _content_hash(snapshot.read_text(encoding="utf-8")),
        f"{label} hd proposal_hash 与快照不一致",
    )
    _assert(record.get("decision") == decision, f"{label} hd decision 错")
    _assert(record.get("reason") == reason, f"{label} hd reason 错")
    _assert(record.get("required_changes") == required_changes, f"{label} hd required_changes 错")
    _assert(record.get("extra_revisions") == extra_revisions, f"{label} hd extra_revisions 错")
    _assert(record.get("conditions") == expected_conditions, f"{label} hd conditions 错")
    _assert(
        record.get("automation_decision_id") == expected_automation_id,
        f"{label} hd automation_decision_id 错",
    )
    _assert(record.get("command_file") == command_file, f"{label} hd command_file 错")
    created_at = record.get("created_at")
    _assert(isinstance(created_at, str) and "T" in created_at, f"{label} hd created_at 非 ISO-8601")
    waivers = record.get("waivers")
    _assert(isinstance(waivers, list), f"{label} hd waivers 非数组")
    waiver_ids = [str(item.get("finding_id")) for item in waivers if isinstance(item, dict)]
    _assert(
        sorted(waiver_ids) == sorted(expected_waived_ids),
        f"{label} hd waivers {waiver_ids} != {expected_waived_ids}",
    )
    for item in waivers:
        for key in ("finding_id", "reason", "accepted_risk"):
            _assert(
                isinstance(item.get(key), str) and item[key].strip(), f"{label} hd waiver 缺 {key}"
            )
        _assert(item.get("conditions") == required_changes, f"{label} hd waiver.conditions 错")
    md_text = md_path.read_text(encoding="utf-8")
    positions = []
    for heading in HD_HEADINGS:
        pos = md_text.find(heading)
        _assert(pos >= 0, f"{label} hd md 缺标题 {heading}")
        positions.append(pos)
    _assert(positions == sorted(positions), f"{label} hd md 标题顺序错")
    _assert(reason in md_text, f"{label} hd md 缺理由文本")
    return record, md_text


def _group_eval_calls(provider: FakeProvider) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for record in sorted(provider.eval_requests, key=lambda item: int(item.get("seq") or 0)):
        grouped.setdefault(int(record["round_no"]), []).append(record)
    return grouped


def _check_eval_prompt_basics(provider: FakeProvider, label: str) -> None:
    for record in provider.eval_requests:
        revision_match = re.search(r"-r(\d+)$", str(record["proposal_revision_id"]))
        revision_no = int(revision_match.group(1)) if revision_match else int(record["round_no"])
        prompt = str(record["prompt"])
        _assert(
            f"PROPOSAL-MARKER-R{revision_no}" in prompt,
            f"{label} {record['evaluation_id']} {record['seat']} prompt 缺方案全文标记 R{revision_no}",
        )
        _assert(
            STABLE_SENTENCE in prompt,
            f"{label} {record['evaluation_id']} {record['seat']} prompt 缺冻结方案原文",
        )
        _assert(
            record["proposal_revision_id"] in prompt,
            f"{label} {record['evaluation_id']} {record['seat']} prompt 缺方案修订 ID",
        )
        _assert(
            str(record["target_hash"]) in prompt,
            f"{label} {record['evaluation_id']} {record['seat']} prompt 缺目标方案哈希",
        )
        _assert(
            str(record["plan_ref"]["content_hash"]) in prompt,
            f"{label} {record['evaluation_id']} {record['seat']} prompt 缺计划哈希",
        )


def _check_prompt_independence(provider: FakeProvider, label: str) -> None:
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for record in provider.eval_requests:
        grouped.setdefault((str(record["evaluation_id"]), int(record["round_no"])), []).append(
            record
        )
    for (eval_id, round_no), records in grouped.items():
        for record in records:
            prompt = str(record["prompt"])
            for other in records:
                if other is record or other["seat"] == record["seat"]:
                    continue
                for finding in (other.get("payload") or {}).get("findings") or []:
                    fid = str(finding.get("id"))
                    claim = str(finding.get("claim"))
                    _assert(
                        fid not in prompt,
                        f"{label} {eval_id} R{round_no} {record['seat']} prompt 泄露他席 finding {fid}",
                    )
                    _assert(
                        claim not in prompt,
                        f"{label} {eval_id} R{round_no} {record['seat']} prompt 泄露他席结论",
                    )


def _check_eval_order(
    provider: FakeProvider, label: str, expected_seats_by_round: dict[int, list[str]]
) -> None:
    grouped = _group_eval_calls(provider)
    _assert(
        sorted(grouped) == sorted(expected_seats_by_round),
        f"{label} 评价轮次 {sorted(grouped)} != {sorted(expected_seats_by_round)}",
    )
    for round_no, seats in expected_seats_by_round.items():
        actual = [str(record["seat"]) for record in grouped.get(round_no, [])]
        _assert(
            actual == seats,
            f"{label} R{round_no} 席位调用顺序 {actual} != {seats}",
        )
        for record in grouped.get(round_no, []):
            _assert(
                record.get("source") == "request.json",
                f"{label} R{round_no} {record['seat']} 未找到对应 request.json",
            )


def _check_goal_proposal_and_requirement_order(
    provider: FakeProvider, label: str, *, goal_ref: dict[str, Any]
) -> None:
    _assert(
        len(provider.goal_requests) == 1,
        f"{label} P-GOAL 调用次数 {len(provider.goal_requests)} != 1",
    )
    goal_seq = int(provider.goal_requests[0].get("seq") or 0)
    proposals = [item for item in provider.doc_requests if item["artifact"] == "proposal.md"]
    requirements = [item for item in provider.doc_requests if item["artifact"] == "requirement.md"]
    _assert(len(proposals) == 1, f"{label} proposal 文档请求数 {len(proposals)} != 1")
    _assert(len(requirements) == 1, f"{label} requirement 文档请求数 {len(requirements)} != 1")
    proposal_seq = int(proposals[0].get("seq") or 0)
    requirement_seq = int(requirements[0].get("seq") or 0)
    _assert(goal_seq < proposal_seq, f"{label} P-GOAL 应在 P-PROPOSAL 之前")
    _assert(proposal_seq < requirement_seq, f"{label} P-PROPOSAL 应在 P-REQUIREMENT 之前")
    prompt = str(proposals[0]["user"])
    _assert("DC-01" in prompt, f"{label} P-PROPOSAL 输入缺目标快照 DC-01")
    _assert(goal_ref["content_hash"] in prompt, f"{label} P-PROPOSAL 输入缺目标快照哈希")
    for record in provider.eval_requests:
        eval_seq = int(record.get("seq") or 0)
        _assert(
            proposal_seq < eval_seq < requirement_seq,
            f"{label} 评价调用 seq={eval_seq} 不在提案之后、需求之前",
        )
    probe = requirements[0]["acceptance_probe"]
    _assert(
        probe.get("files"),
        f"{label} P-REQUIREMENT 调用时尚未存在 AcceptanceRecord：{probe!r}",
    )


def _check_requirement_prompt(
    provider: FakeProvider,
    label: str,
    *,
    acceptance_id: str,
    revision_no: int,
    acceptance_kind: str,
    conditions: list[str],
    waiver_ids: list[str],
    proposal_hash: str,
) -> None:
    requirements = [item for item in provider.doc_requests if item["artifact"] == "requirement.md"]
    _assert(len(requirements) == 1, f"{label} requirement 请求数 {len(requirements)} != 1")
    user = str(requirements[0]["user"])
    for needle in (
        acceptance_id,
        f"proposal-0001-r{revision_no}",
        proposal_hash,
        "AcceptanceRecord",
        acceptance_kind,
        f"PROPOSAL-MARKER-R{revision_no}",
    ):
        _assert(needle in user, f"{label} P-REQUIREMENT 输入缺 {needle!r}")
    for finding_id in waiver_ids:
        _assert(finding_id in user, f"{label} P-REQUIREMENT 输入缺豁免 finding {finding_id}")
    for condition in conditions:
        escaped = json.dumps(condition, ensure_ascii=True)[1:-1]
        _assert(
            condition in user or escaped in user,
            f"{label} P-REQUIREMENT 输入缺接受条件 {condition!r}",
        )
    probe = requirements[0]["acceptance_probe"]
    _assert(
        f"{acceptance_id}.json" in probe.get("files", []),
        f"{label} P-REQUIREMENT 调用时 AcceptanceRecord {acceptance_id} 不存在",
    )


def _check_events_core(
    run_dir: Path,
    label: str,
    *,
    rounds: int,
    reviews: int,
    decisions: int,
    author_revisions: list[int],
    acceptance_ids: list[str],
    human_decisions: list[dict[str, Any]],
    terminated: bool,
) -> list[dict[str, Any]]:
    events = _events(run_dir)
    goal_events = _events_of(events, "goal_snapshot_frozen")
    goal = _read_json(run_dir / "targets" / "goal.json", label)
    _assert(len(goal_events) == 1, f"{label} goal_snapshot_frozen 事件数 {len(goal_events)} != 1")
    goal_event = goal_events[0]
    _assert(
        goal_event.get("goal_id") == "goal-0001"
        and goal_event.get("version") == _version_of(goal)
        and goal_event.get("content_hash") == _canonical_hash(goal)
        and goal_event.get("path") == "targets/goal.json",
        f"{label} goal_snapshot_frozen 字段错：{goal_event!r}",
    )
    started = _events_of(events, "evaluation_round_started")
    _assert(
        len(started) == rounds, f"{label} evaluation_round_started 数 {len(started)} != {rounds}"
    )
    _assert(
        [event.get("evaluation_id") for event in started]
        == [f"eval-{number:04d}" for number in range(1, rounds + 1)],
        f"{label} evaluation_round_started 顺序错",
    )
    review_events = _events_of(events, "evaluation_review_completed")
    _assert(
        len(review_events) == reviews,
        f"{label} evaluation_review_completed 数 {len(review_events)} != {reviews}",
    )
    for event in review_events:
        _assert(
            event.get("evaluation_id")
            and event.get("seat") in EVAL_SEATS
            and str(event.get("review_id") or "").endswith(f"/R{event.get('round_no')}")
            and isinstance(event.get("review_hash"), str)
            and event["review_hash"].strip(),
            f"{label} evaluation_review_completed 字段错：{event!r}",
        )
    decision_events = _events_of(events, "evaluation_decision_recorded")
    _assert(
        len(decision_events) == decisions,
        f"{label} decision 事件数 {len(decision_events)} != {decisions}",
    )
    for event in decision_events:
        _assert(
            event.get("decision_id") == f"evaldec-{int(str(event.get('evaluation_id'))[-4:]):04d}"
            and event.get("outcome") in {"pass", "revise", "needs_human"}
            and event.get("rule_id") in REASON_BY_RULE
            and isinstance(event.get("reason_codes"), list),
            f"{label} evaluation_decision_recorded 字段错：{event!r}",
        )
    author_events = _events_of(events, "evaluation_author_revised")
    _assert(
        len(author_events) == len(author_revisions),
        f"{label} evaluation_author_revised 数 {len(author_events)} != {len(author_revisions)}",
    )
    _assert(
        [event.get("proposal_revision_id") for event in author_events]
        == [f"proposal-0001-r{number}" for number in author_revisions],
        f"{label} evaluation_author_revised revisions 错",
    )
    for event in author_events:
        _assert(
            isinstance(event.get("proposal_hash"), str)
            and event["proposal_hash"].startswith("sha256:")
            and isinstance(event.get("parent_revision_id"), str),
            f"{label} evaluation_author_revised 字段错：{event!r}",
        )
    acceptance_events = _events_of(events, "evaluation_acceptance_recorded")
    _assert(
        len(acceptance_events) == len(acceptance_ids),
        f"{label} acceptance 事件数 {len(acceptance_events)} != {len(acceptance_ids)}",
    )
    _assert(
        [event.get("acceptance_id") for event in acceptance_events] == acceptance_ids,
        f"{label} acceptance 事件 ID 错",
    )
    for event in acceptance_events:
        for key in (
            "acceptance_id",
            "evaluation_id",
            "decision_id",
            "proposal_revision_id",
            "proposal_hash",
            "acceptance_kind",
        ):
            _assert(
                isinstance(event.get(key), str) and event[key].strip(),
                f"{label} acceptance 事件缺 {key}: {event!r}",
            )
        _assert("human_decision_id" in event, f"{label} acceptance 事件缺 human_decision_id")
    hd_events = _events_of(events, "evaluation_human_decision_recorded")
    _assert(
        len(hd_events) == len(human_decisions),
        f"{label} human_decision 事件数 {len(hd_events)} != {len(human_decisions)}",
    )
    for event, expected in zip(hd_events, human_decisions, strict=False):
        _assert(
            event.get("human_decision_id") == expected["human_decision_id"]
            and event.get("evaluation_id") == expected["evaluation_id"]
            and event.get("decision") == expected["decision"]
            and event.get("reason") == expected["reason"]
            and event.get("command_file") == expected["command_file"],
            f"{label} human_decision 事件字段错：{event!r}",
        )
    terminated_events = _events_of(events, "evaluation_terminated")
    _assert(
        len(terminated_events) == (1 if terminated else 0),
        f"{label} evaluation_terminated 事件数 {len(terminated_events)}",
    )
    if terminated:
        _assert(
            bool(terminated_events[0].get("human_decision_id"))
            and bool(terminated_events[0].get("reason")),
            f"{label} evaluation_terminated 字段错",
        )
    return events


def _assert_snapshot_unchanged(before: dict[str, str], run_dir: Path, label: str) -> None:
    for relative, digest in before.items():
        path = run_dir / relative
        _assert(path.is_file(), f"{label} 旧记录被删除：{relative}")
        _assert(_file_sha(path) == digest, f"{label} 旧记录被改写：{relative}")


def _no_downstream(run_dir: Path, state: Mapping[str, Any], label: str) -> None:
    tickets = [
        ticket
        for ticket in state.get("tickets") or []
        if ticket.get("task_id") == "P-REQUIREMENT"
        or ticket.get("id", "").startswith("P-REQUIREMENT")
    ]
    _assert(not tickets, f"{label} 未接受时不应有 P-REQUIREMENT 票：{tickets!r}")
    _assert(
        not (run_dir / "artifacts" / "requirement.md").exists(),
        f"{label} 未接受时不应产出 requirement.md",
    )


def _assert_still_waiting(
    ctx: ScenarioContext, run_dir: Path, expected_status: str, label: str
) -> None:
    time.sleep(0.7)
    _assert(ctx.proc is not None and ctx.proc.poll() is None, f"{label} 等待人工时进程退出")
    state = _read_json(run_dir / "state.json", label)
    manifest = _read_json(run_dir / "manifest.json", label)
    _assert(
        state.get("status") == expected_status, f"{label} 等待状态被改变：{state.get('status')!r}"
    )
    _assert(manifest.get("sealed_at") is None, f"{label} 等待人工时不应封存")
    _no_downstream(run_dir, state, label)
    accept_dir = run_dir / "acceptances"
    _assert(
        not accept_dir.is_dir() or not list(accept_dir.glob("*.json")),
        f"{label} 等待人工时不应出现 AcceptanceRecord",
    )
    _assert(
        not _events_of(_events(run_dir), "run_completed"), f"{label} 等待人工时出现 run_completed"
    )


def _check_revision_request(
    run_dir: Path,
    eval_id: str,
    request: dict[str, Any],
    decision: dict[str, Any],
    label: str,
) -> dict[str, Any]:
    path = _eval_dir(run_dir, eval_id) / "revision-request.json"
    _assert(path.is_file(), f"{label} {eval_id} 缺少 revision-request.json")
    record = _read_json(path, label)
    suffix = eval_id.split("-")[1]
    _assert(
        record.get("schema_version") == "se.evaluation.revision_request.v1",
        f"{label} revreq 版本错",
    )
    _assert(record.get("request_id") == f"revreq-{suffix}", f"{label} revreq request_id 错")
    _assert(record.get("evaluation_id") == eval_id, f"{label} revreq evaluation_id 错")
    _assert(record.get("cycle_id") == "ecycle-0001", f"{label} revreq cycle_id 错")
    _assert(record.get("round_no") == request["round_no"], f"{label} revreq round_no 错")
    _assert(record.get("target") == decision["target"], f"{label} revreq target 错")
    _assert(record.get("budget") == decision["budget"], f"{label} revreq budget 错")
    items = record.get("items")
    _assert(isinstance(items, list) and items, f"{label} revreq items 为空")
    expected_ids = list(decision.get("open_blocking_finding_ids") or [])
    _assert(
        [item.get("finding_id") for item in items] == expected_ids,
        f"{label} revreq items 未覆盖 open blocking：{[i.get('finding_id') for i in items]} != {expected_ids}",
    )
    for item in items:
        _assert(
            item.get("severity") == "blocking" and item.get("blocking") is True,
            f"{label} revreq item 阻塞标记错",
        )
        for key in ("finding_id", "seat", "kind", "summary", "required_change", "resolved_when"):
            _assert(
                isinstance(item.get(key), str) and item[key].strip(),
                f"{label} revreq item 缺 {key}",
            )
        _assert(
            item.get("target") == item.get("target") and isinstance(item.get("target"), dict),
            f"{label} revreq target 非对象",
        )
        _assert(
            isinstance(item.get("evidence"), list) and item["evidence"],
            f"{label} revreq evidence 为空",
        )
    return record


def _check_author_response(
    run_dir: Path,
    eval_id: str,
    *,
    round_no: int,
    revision_no: int,
    human_decision_id: str | None,
    finding_ids: list[str],
    label: str,
) -> dict[str, Any]:
    path = _eval_dir(run_dir, eval_id) / "author-response.json"
    _assert(path.is_file(), f"{label} {eval_id} 缺少 author-response.json")
    record = _read_json(path, label)
    revision_id = f"proposal-0001-r{revision_no}"
    _assert(
        record.get("schema_version") == "se.evaluation.author_response.v1",
        f"{label} author-response 版本错",
    )
    _assert(record.get("evaluation_id") == eval_id, f"{label} author-response evaluation_id 错")
    _assert(record.get("cycle_id") == "ecycle-0001", f"{label} author-response cycle_id 错")
    _assert(record.get("round_no") == round_no, f"{label} author-response round_no 错")
    _assert(
        record.get("proposal_revision_id") == revision_id, f"{label} author-response revision 错"
    )
    _assert(
        record.get("human_decision_id") == human_decision_id,
        f"{label} author-response human_decision_id 错",
    )
    items = record.get("items")
    _assert(isinstance(items, list) and items, f"{label} author-response items 为空")
    actual_ids = [str(item.get("finding_id")) for item in items if isinstance(item, dict)]
    _assert(
        sorted(actual_ids) == sorted(finding_ids) and len(actual_ids) == len(set(actual_ids)),
        f"{label} author-response 未逐条覆盖 {actual_ids} != {finding_ids}",
    )
    for item in items:
        _assert(
            item.get("action") in {"fixed", "disputed", "needs_human"},
            f"{label} author item action 错",
        )
        _assert(
            isinstance(item.get("statement"), str) and item["statement"].strip(),
            f"{label} author item statement 空",
        )
        if item["action"] in {"fixed", "disputed"}:
            _assert(
                isinstance(item.get("evidence"), list) and item["evidence"],
                f"{label} author item evidence 空",
            )
            _assert(
                isinstance(item.get("change_location"), str) and item["change_location"].strip(),
                f"{label} fixed 缺 change_location",
            )
    snapshot = run_dir / "targets" / f"{revision_id}.md"
    _assert(snapshot.is_file(), f"{label} 缺少新冻结快照 {revision_id}")
    text = snapshot.read_text(encoding="utf-8")
    _assert(f"PROPOSAL-MARKER-R{revision_no}" in text, f"{label} 新快照缺修订标记 R{revision_no}")
    for heading in ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"):
        _assert(heading in text, f"{label} 新快照缺 {heading}")
    return record


def _check_copy_probe(provider: FakeProvider, revision_no: int, label: str) -> None:
    records = [
        item
        for item in provider.eval_requests
        if int(item.get("round_no") or 0) == revision_no and not item.get("invalid")
    ]
    _assert(records, f"{label} 缺第 {revision_no} 轮评审调用")
    for record in records:
        probe = record.get("copy_probe") or {}
        _assert(
            probe.get("target_exists") is True
            and probe.get("artifact_exists") is True
            and probe.get("artifact_equals_target") is True,
            f"{label} R{revision_no} {record['seat']} 请求时 artifacts/proposal.md 未同步为冻结快照：{probe!r}",
        )


def _check_task_evaluation_markers(
    state: Mapping[str, Any],
    *,
    status: str,
    acceptance_id: str | None,
    waiting: str | None,
    terminated: bool,
    label: str,
) -> dict[str, Any]:
    task = _task_by_id(state, "P-EVALUATION")
    _assert(
        task.get("status") == status,
        f"{label} P-EVALUATION 状态 {task.get('status')!r} != {status}",
    )
    _assert(
        task.get("evaluation_acceptance_id") == acceptance_id,
        f"{label} evaluation_acceptance_id={task.get('evaluation_acceptance_id')!r}",
    )
    _assert(
        task.get("evaluation_waiting") == waiting,
        f"{label} evaluation_waiting={task.get('evaluation_waiting')!r}",
    )
    _assert(
        task.get("evaluation_terminated") is terminated,
        f"{label} evaluation_terminated={task.get('evaluation_terminated')!r}",
    )
    return task


def _check_eval_state_block(
    state: Mapping[str, Any],
    *,
    status: str,
    current_round: int,
    current_evaluation_id: str | None,
    revision_no: int,
    revisions_used: int,
    last_decision_id: str | None,
    acceptance_id: str | None,
    waiting_human: dict[str, Any] | None,
    human_decision_ids: list[str],
    budget_adjustments: int,
    label: str,
) -> dict[str, Any]:
    evaluation = state.get("evaluation")
    _assert(isinstance(evaluation, dict), f"{label} state.evaluation 缺失")
    assert isinstance(evaluation, dict)
    _assert(evaluation.get("cycle_id") == "ecycle-0001", f"{label} state.evaluation.cycle_id 错")
    _assert(
        evaluation.get("status") == status,
        f"{label} state.evaluation.status={evaluation.get('status')!r}",
    )
    _assert(
        evaluation.get("current_round") == current_round,
        f"{label} current_round={evaluation.get('current_round')!r}",
    )
    _assert(
        evaluation.get("current_evaluation_id") == current_evaluation_id,
        f"{label} current_evaluation_id={evaluation.get('current_evaluation_id')!r}",
    )
    revision_id = f"proposal-0001-r{revision_no}"
    _assert(
        evaluation.get("current_proposal_revision_id") == revision_id,
        f"{label} current_proposal_revision_id={evaluation.get('current_proposal_revision_id')!r}",
    )
    _assert(
        evaluation.get("revisions_used") == revisions_used,
        f"{label} revisions_used={evaluation.get('revisions_used')!r}",
    )
    _assert(
        evaluation.get("max_revisions") == 2,
        f"{label} max_revisions={evaluation.get('max_revisions')!r}",
    )
    _assert(
        evaluation.get("last_decision_id") == last_decision_id,
        f"{label} last_decision_id={evaluation.get('last_decision_id')!r}",
    )
    _assert(
        evaluation.get("current_acceptance_id") == acceptance_id,
        f"{label} current_acceptance_id={evaluation.get('current_acceptance_id')!r}",
    )
    _assert(
        evaluation.get("waiting_human") == waiting_human,
        f"{label} waiting_human={evaluation.get('waiting_human')!r}",
    )
    _assert(
        evaluation.get("human_decision_ids") == human_decision_ids,
        f"{label} human_decision_ids={evaluation.get('human_decision_ids')!r}",
    )
    adjustments = evaluation.get("budget_adjustments")
    _assert(
        isinstance(adjustments, list) and len(adjustments) == budget_adjustments,
        f"{label} budget_adjustments={adjustments!r}",
    )
    return evaluation


def _check_exhausted_rounds(run_dir: Path, provider: FakeProvider, label: str) -> dict[str, Any]:
    goal, goal_ref = _check_goal(run_dir, label)
    previous_open: list[str] = []
    plan_hashes: list[str] = []
    decisions: dict[int, dict[str, Any]] = {}
    reports: dict[int, str] = {}
    for round_no in (1, 2, 3):
        eval_id = f"eval-{round_no:04d}"
        plan, plan_hash = _check_plan(run_dir, eval_id, label)
        plan_hashes.append(plan_hash)
        request, _ = _check_request_and_input(
            run_dir,
            eval_id,
            round_no=round_no,
            revision_no=round_no,
            revisions_used=round_no - 1,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan,
            plan_hash=plan_hash,
            label=label,
            expected_prior_ids=previous_open,
            expect_author_response=round_no > 1,
        )
        reviews = {seat: _check_review(run_dir, request, seat, label) for seat in EVAL_SEATS}
        current_finding = f"{eval_id}/feasibility/F01"
        feasibility_findings = [f["id"] for f in reviews["feasibility"]["findings"]]
        _assert(
            feasibility_findings == [current_finding],
            f"{label} R{round_no} feasibility findings {feasibility_findings} != [{current_finding}]",
        )
        _assert(
            not reviews["requirement"]["findings"],
            f"{label} R{round_no} requirement 不应有新 finding",
        )
        _assert(
            not reviews["delivery"]["findings"], f"{label} R{round_no} delivery 不应有新 finding"
        )
        if round_no > 1:
            prior_review = reviews["feasibility"]["prior_finding_reviews"]
            _assert(
                len(prior_review) == 1 and prior_review[0]["resolution"] == "resolved",
                f"{label} R{round_no} feasibility 未复核关闭旧问题：{prior_review!r}",
            )
        expected_outcome = "revise" if round_no < 3 else "needs_human"
        expected_rule = "R7" if round_no < 3 else "R6"
        expected_reason = (
            "REVISE_BLOCKING_FINDINGS" if round_no < 3 else "HUMAN_REVISION_BUDGET_EXHAUSTED"
        )
        decision, _ = _check_decision(
            run_dir,
            eval_id,
            request,
            expected_outcome=expected_outcome,
            expected_rule=expected_rule,
            expected_reason=expected_reason,
            label=label,
        )
        _assert(
            decision.get("open_blocking_finding_ids") == [current_finding],
            f"{label} R{round_no} open_blocking {decision.get('open_blocking_finding_ids')}",
        )
        _assert(decision.get("advisory_finding_ids") == [], f"{label} R{round_no} 不应有 advisory")
        _assert(
            decision.get("budget")
            == {
                "max_revisions": 2,
                "revisions_used": round_no - 1,
                "revisions_remaining": max(0, 2 - (round_no - 1)),
            },
            f"{label} R{round_no} budget 错：{decision.get('budget')!r}",
        )
        if round_no > 1:
            prior_results = decision.get("prior_finding_results") or []
            _assert(
                len(prior_results) == 1
                and prior_results[0]["finding_id"] == previous_open[0]
                and prior_results[0]["resolution"] == "resolved"
                and prior_results[0]["closed"] is True,
                f"{label} R{round_no} prior_finding_results 错：{prior_results!r}",
            )
        reports[round_no] = _check_report(run_dir, eval_id, request, reviews, decision, label=label)
        decisions[round_no] = decision
        if round_no < 3:
            _check_revision_request(run_dir, eval_id, request, decision, label)
            _check_author_response(
                run_dir,
                eval_id,
                round_no=round_no,
                revision_no=round_no + 1,
                human_decision_id=None,
                finding_ids=decision["open_blocking_finding_ids"],
                label=label,
            )
            _check_copy_probe(provider, round_no + 1, label)
        else:
            _assert(
                not (_eval_dir(run_dir, eval_id) / "revision-request.json").exists(),
                f"{label} needs_human 轮不应生成 revision-request.json",
            )
            _assert(
                not (_eval_dir(run_dir, eval_id) / "author-response.json").exists(),
                f"{label} needs_human 轮不应生成 author-response.json",
            )
        previous_open = list(decision["open_blocking_finding_ids"])
    _assert(len(set(plan_hashes)) == 1, f"{label} 各轮 plan 哈希不一致：{plan_hashes}")
    _assert(
        len(provider.author_requests) == 2,
        f"{label} author 修订调用数 {len(provider.author_requests)} != 2",
    )
    return {
        "goal": goal,
        "goal_ref": goal_ref,
        "plan_hashes": plan_hashes,
        "decisions": decisions,
        "reports": reports,
        "last_open_ids": previous_open,
    }


def _wait_pending_gone(run_dir: Path, name: str, timeout: float = 30.0) -> None:
    path = run_dir / "control" / name
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not path.exists():
            return
        time.sleep(0.05)
    _assert(False, f"47 等待控制文件被幂等丢弃超时：{name}")


def _scenario_pass(uv: str) -> None:
    with ScenarioContext(uv, "1", "pass", "47 首轮通过") as ctx:
        rc, stdout, stderr = ctx.wait_exit("首轮通过")
        _assert(rc == 0, f"1 首轮通过 se run rc={rc} stderr={stderr[-800:]}")
        run_dir = ctx.find_run_dir()
        printed = stdout.strip().splitlines()[-1].strip() if stdout.strip() else ""
        _assert(printed == run_dir.name, f"1 stdout run-id {printed!r} != {run_dir.name!r}")
        _assert(
            (run_dir / "targets" / "goal.json").is_file()
            and (run_dir / "evaluations").is_dir()
            and (run_dir / "acceptances").is_dir(),
            "1 缺少 targets/goal.json、evaluations/ 或 acceptances/（评价门未接入主链）",
        )
        state = _check_completed_basic(run_dir, "1")
        goal, goal_ref = _check_goal(run_dir, "1")
        plan, plan_hash = _check_plan(run_dir, "eval-0001", "1")
        request, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan,
            plan_hash=plan_hash,
            label="1",
            expected_prior_ids=[],
        )
        reviews = {seat: _check_review(run_dir, request, seat, "1") for seat in EVAL_SEATS}
        decision, _ = _check_decision(
            run_dir,
            "eval-0001",
            request,
            expected_outcome="pass",
            expected_rule="R4",
            expected_reason="PASS_NO_OPEN_BLOCKING",
            label="1",
        )
        advisory_ids = [f["id"] for f in reviews["requirement"]["findings"]]
        _assert(
            advisory_ids == ["eval-0001/requirement/F01"],
            f"1 期望 requirement 一条 advisory，实际 {advisory_ids}",
        )
        _assert(decision.get("open_blocking_finding_ids") == [], "1 pass 不应有 open blocking")
        _assert(
            decision.get("advisory_finding_ids") == advisory_ids,
            f"1 advisory ids {decision.get('advisory_finding_ids')} != {advisory_ids}",
        )
        _assert(reviews["feasibility"]["findings"] == [], "1 feasibility 不应有 finding")
        _assert(reviews["delivery"]["findings"] == [], "1 delivery 不应有 finding")
        _check_report(run_dir, "eval-0001", request, reviews, decision, label="1")
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="auto",
            revision_no=1,
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            human_decision_id=None,
            conditions=[],
            waived_ids=[],
            expected_goal_ref=goal_ref,
            label="1",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json", "1")
        _assert(
            [item["finding_id"] for item in acceptance.get("advisory_findings") or []]
            == advisory_ids,
            "1 acceptance.advisory_findings 应保留建议项",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0001") / "revision-request.json").exists(),
            "1 pass 不应生成 revision-request.json",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0001") / "author-response.json").exists(),
            "1 pass 不应生成 author-response.json",
        )
        _assert(not list(run_dir.glob("targets/proposal-0001-r2.md")), "1 不应存在 r2 快照")
        _assert(
            "PROPOSAL-MARKER-R1"
            in (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8"),
            "1 artifacts/proposal.md 缺 R1 内容",
        )
        _check_eval_prompt_basics(ctx.provider, "1")
        _check_prompt_independence(ctx.provider, "1")
        _check_eval_order(ctx.provider, "1", {1: list(EVAL_SEATS)})
        _check_goal_proposal_and_requirement_order(ctx.provider, "1", goal_ref=goal_ref)
        _check_requirement_prompt(
            ctx.provider,
            "1",
            acceptance_id="acceptance-0001",
            revision_no=1,
            acceptance_kind="auto",
            conditions=[],
            waiver_ids=[],
            proposal_hash=request["proposal"]["content_hash"],
        )
        _assert(len(ctx.provider.author_requests) == 0, "1 pass 不应调用 pm 修订")
        _check_events_core(
            run_dir,
            "1",
            rounds=1,
            reviews=3,
            decisions=1,
            author_revisions=[],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[],
            terminated=False,
        )
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=1,
            current_evaluation_id="eval-0001",
            revision_no=1,
            revisions_used=0,
            last_decision_id="evaldec-0001",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=[],
            budget_adjustments=0,
            label="1",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request["proposal"]["content_hash"],
            "1 state.evaluation.current_proposal_hash 与接受快照不一致",
        )
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="1",
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []] == ["PASS"],
            f"1 P-EVALUATION attempts 错：{task.get('attempts')!r}",
        )
        _assert(
            not _events_of(_events(run_dir), "evaluation_author_revised"),
            "1 不应有 author revised 事件",
        )


def _scenario_revise_pass(uv: str) -> None:
    with ScenarioContext(uv, "2", "revise_pass", "47 修订后通过") as ctx:
        rc, stdout, stderr = ctx.wait_exit("修订后通过")
        _assert(rc == 0, f"2 修订后通过 se run rc={rc} stderr={stderr[-800:]}")
        run_dir = ctx.find_run_dir()
        _assert(bool(stdout.strip()), "2 未打印 run-id")
        state = _check_completed_basic(run_dir, "2")
        goal, goal_ref = _check_goal(run_dir, "2")
        plan1, plan_hash1 = _check_plan(run_dir, "eval-0001", "2")
        plan2, plan_hash2 = _check_plan(run_dir, "eval-0002", "2")
        _assert(
            plan_hash1 == plan_hash2 and _canonical_hash(plan1) == _canonical_hash(plan2),
            "2 两轮 plan 哈希不一致",
        )
        request1, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan1,
            plan_hash=plan_hash1,
            label="2",
            expected_prior_ids=[],
        )
        reviews1 = {seat: _check_review(run_dir, request1, seat, "2") for seat in EVAL_SEATS}
        decision1, _ = _check_decision(
            run_dir,
            "eval-0001",
            request1,
            expected_outcome="revise",
            expected_rule="R7",
            expected_reason="REVISE_BLOCKING_FINDINGS",
            label="2",
        )
        open1 = list(decision1.get("open_blocking_finding_ids") or [])
        _assert(open1 == ["eval-0001/feasibility/F01"], f"2 R1 open ids 错：{open1}")
        _check_report(run_dir, "eval-0001", request1, reviews1, decision1, label="2")
        _check_revision_request(run_dir, "eval-0001", request1, decision1, "2")
        author_response = _check_author_response(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=2,
            human_decision_id=None,
            finding_ids=open1,
            label="2",
        )
        _assert(
            len(ctx.provider.author_requests) == 1,
            f"2 author 调用数 {len(ctx.provider.author_requests)} != 1",
        )
        author_record = ctx.provider.author_requests[0]
        _assert(
            author_record.get("evaluation_id") == "eval-0001"
            and author_record.get("new_revision_id") == "proposal-0001-r2"
            and author_record.get("human_decision_id") is None
            and author_record.get("finding_ids") == open1,
            f"2 author 请求上下文错：{author_record!r}",
        )
        before_snapshot = dict(author_record["before_snapshot"])
        eval1_seq = max(
            int(item.get("seq") or 0)
            for item in ctx.provider.eval_requests
            if item["evaluation_id"] == "eval-0001"
        )
        author_seq = int(author_record.get("seq") or 0)
        round2_seqs = [
            int(item.get("seq") or 0)
            for item in ctx.provider.eval_requests
            if item["evaluation_id"] == "eval-0002"
        ]
        _assert(round2_seqs, "2 缺 eval-0002 评审调用")
        _assert(
            eval1_seq < author_seq < min(round2_seqs),
            f"2 调用顺序错：eval1={eval1_seq} author={author_seq} round2={round2_seqs}",
        )
        request2, _ = _check_request_and_input(
            run_dir,
            "eval-0002",
            round_no=2,
            revision_no=2,
            revisions_used=1,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan2,
            plan_hash=plan_hash2,
            label="2",
            expected_prior_ids=open1,
            expect_author_response=True,
        )
        _assert(
            request2.get("author_response_ref") == "evaluations/eval-0001/author-response.json",
            f"2 request2 author_response_ref 错：{request2.get('author_response_ref')!r}",
        )
        _assert(
            request2.get("author_response") == author_response,
            "2 request2.author_response 与保存文件不一致",
        )
        reviews2 = {seat: _check_review(run_dir, request2, seat, "2") for seat in EVAL_SEATS}
        _assert(
            reviews2["feasibility"]["prior_finding_reviews"][0]["resolution"] == "resolved",
            "2 R2 原席位未确认旧问题已解决",
        )
        for seat in EVAL_SEATS:
            _assert(not reviews2[seat]["findings"], f"2 R2 {seat} 不应有新 finding")
        decision2, _ = _check_decision(
            run_dir,
            "eval-0002",
            request2,
            expected_outcome="pass",
            expected_rule="R4",
            expected_reason="PASS_NO_OPEN_BLOCKING",
            label="2",
        )
        _assert(decision2.get("open_blocking_finding_ids") == [], "2 R2 open blocking 应为空")
        prior_results = decision2.get("prior_finding_results") or []
        _assert(
            len(prior_results) == 1
            and prior_results[0]["finding_id"] == open1[0]
            and prior_results[0]["closed"] is True,
            f"2 R2 prior_finding_results 错：{prior_results!r}",
        )
        _check_report(run_dir, "eval-0002", request2, reviews2, decision2, label="2")
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="auto",
            revision_no=2,
            evaluation_id="eval-0002",
            decision_id="evaldec-0002",
            human_decision_id=None,
            conditions=[],
            waived_ids=[],
            expected_goal_ref=goal_ref,
            label="2",
        )
        _check_copy_probe(ctx.provider, 2, "2")
        proposal_copy = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
        _assert("PROPOSAL-MARKER-R2" in proposal_copy, "2 artifacts/proposal.md 未更新为 r2 副本")
        _assert(
            "PROPOSAL-MARKER-R1"
            in (run_dir / "targets" / "proposal-0001-r1.md").read_text(encoding="utf-8"),
            "2 r1 快照内容被破坏",
        )
        _assert_snapshot_unchanged(before_snapshot, run_dir, "2")
        old_decision = _read_json(_eval_dir(run_dir, "eval-0001") / "decision.json", "2")
        _assert(old_decision.get("outcome") == "revise", "2 旧 r1 decision 被改写")
        old_review = _read_json(
            _eval_dir(run_dir, "eval-0001") / "reviews" / "feasibility.json", "2"
        )
        _assert(old_review.get("round_no") == 1, "2 旧 r1 评审不可读")
        _check_eval_prompt_basics(ctx.provider, "2")
        _check_prompt_independence(ctx.provider, "2")
        _check_eval_order(ctx.provider, "2", {1: list(EVAL_SEATS), 2: list(EVAL_SEATS)})
        round2_feas = next(
            item
            for item in ctx.provider.eval_requests
            if item["evaluation_id"] == "eval-0002" and item["seat"] == "feasibility"
        )
        _assert(open1[0] in str(round2_feas["prompt"]), "2 R2 复核 prompt 缺旧 finding")
        _assert("47AUTHOR-FIX" in str(round2_feas["prompt"]), "2 R2 复核 prompt 缺作者回应")
        _check_goal_proposal_and_requirement_order(ctx.provider, "2", goal_ref=goal_ref)
        _check_requirement_prompt(
            ctx.provider,
            "2",
            acceptance_id="acceptance-0001",
            revision_no=2,
            acceptance_kind="auto",
            conditions=[],
            waiver_ids=[],
            proposal_hash=request2["proposal"]["content_hash"],
        )
        _check_events_core(
            run_dir,
            "2",
            rounds=2,
            reviews=6,
            decisions=2,
            author_revisions=[2],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[],
            terminated=False,
        )
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=2,
            current_evaluation_id="eval-0002",
            revision_no=2,
            revisions_used=1,
            last_decision_id="evaldec-0002",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=[],
            budget_adjustments=0,
            label="2",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request2["proposal"]["content_hash"],
            "2 state.evaluation.current_proposal_hash 与 r2 不一致",
        )
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="2",
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []] == ["PASS"],
            f"2 P-EVALUATION 多轮周期应为一个 PASS 尝试：{task.get('attempts')!r}",
        )


def _wait_quality_needs_human(ctx: ScenarioContext, run_dir: Path, label: str) -> dict[str, Any]:
    return ctx.wait_state(
        run_dir,
        lambda state, _run: (
            state.get("status") == "needs_human"
            and isinstance((state.get("evaluation") or {}).get("waiting_human"), dict)
            and (state["evaluation"]["waiting_human"] or {}).get("reason") == "needs_human"
        ),
        f"{label} quality needs_human",
    )


def _scenario_exhaust_accept(uv: str) -> None:
    with ScenarioContext(uv, "3a", "exhaust_accept", "47 耗尽人工接受") as ctx:
        run_dir = ctx.find_run_dir()
        state = _wait_quality_needs_human(ctx, run_dir, "3a")
        manifest = _read_json(run_dir / "manifest.json", "3a")
        _assert(manifest.get("sealed_at") is None, "3a 等待人工时不应封存")
        info = _check_exhausted_rounds(run_dir, ctx.provider, "3a")
        request3 = _read_json(_eval_dir(run_dir, "eval-0003") / "request.json", "3a")
        target_hash = request3["proposal"]["content_hash"]
        expected_waiting = {
            "evaluation_id": "eval-0003",
            "round_no": 3,
            "reason": "needs_human",
            "reason_codes": ["HUMAN_REVISION_BUDGET_EXHAUSTED"],
            "decision_id": "evaldec-0003",
            "proposal_revision_id": "proposal-0001-r3",
            "proposal_hash": target_hash,
        }
        evaluation = _check_eval_state_block(
            state,
            status="waiting_human",
            current_round=3,
            current_evaluation_id="eval-0003",
            revision_no=3,
            revisions_used=2,
            last_decision_id="evaldec-0003",
            acceptance_id=None,
            waiting_human=expected_waiting,
            human_decision_ids=[],
            budget_adjustments=0,
            label="3a",
        )
        _assert(
            evaluation.get("current_proposal_hash") == target_hash, "3a waiting proposal_hash 错"
        )
        task = _check_task_evaluation_markers(
            state,
            status="NEEDS_HUMAN",
            acceptance_id=None,
            waiting="needs_human",
            terminated=False,
            label="3a",
        )
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts") or []]
        _assert(
            outcomes and outcomes[-1] == "NEEDS_HUMAN", f"3a attempts 应为 NEEDS_HUMAN：{outcomes}"
        )
        _no_downstream(run_dir, state, "3a")
        _assert(
            not (run_dir / "acceptances").is_dir()
            or not list((run_dir / "acceptances").glob("*.json")),
            "3a needs_human 不应有 acceptance",
        )
        _assert_still_waiting(ctx, run_dir, "needs_human", "3a")
        pre_snapshot = _snapshot_tree(run_dir)
        reason = "已知风险可接受，带条件放行进需求"
        required_changes = [
            "需求阶段必须把离线冲突行为列为显式验收项",
            "需求阶段补充断网恢复验收场景",
        ]
        payload = {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0003",
            "decision": "accept",
            "reason": reason,
            "required_changes": required_changes,
        }
        name1, name2 = sorted(f"{uuid.uuid4()}.json" for _ in range(2))
        ctx.write_control(run_dir, payload, name=name1)
        ctx.write_control(run_dir, payload, name=name2)
        rc, _stdout, stderr = ctx.wait_exit("accept 后完成", timeout=180.0)
        _assert(rc == 0, f"3a accept 后 se run rc={rc} stderr={stderr[-800:]}")
        done_names = [
            name for name in (name1, name2) if (run_dir / "control" / "done" / name).is_file()
        ]
        rejected_names = [
            name for name in (name1, name2) if (run_dir / "control" / "rejected" / name).is_file()
        ]
        _assert(
            len(done_names) == 1 and len(rejected_names) == 1,
            f"3a 双 accept 命令 done/rejected 异常：{done_names}/{rejected_names}",
        )
        accepted_command = done_names[0]
        duplicate_name = rejected_names[0]
        duplicate_reason = _read_json(
            run_dir / "control" / "rejected" / f"{duplicate_name[:-5]}.reason.json", "3a"
        )
        _assert(
            duplicate_reason.get("code") == "EVALUATION_NOT_WAITING_HUMAN",
            f"3a 重复命令拒绝码错：{duplicate_reason!r}",
        )
        state = _check_completed_basic(run_dir, "3a")
        _assert_snapshot_unchanged(pre_snapshot, run_dir, "3a")
        hd_files = sorted(run_dir.glob("evaluations/*/human-decisions/hd-*.json"))
        _assert(len(hd_files) == 1, f"3a HumanDecision 文件数 {len(hd_files)} != 1")
        acceptance_files = sorted((run_dir / "acceptances").glob("*.json"))
        _assert(len(acceptance_files) == 1, f"3a AcceptanceRecord 数 {len(acceptance_files)} != 1")
        open_ids = info["last_open_ids"]
        findings_map = {
            finding["id"]: finding
            for seat in EVAL_SEATS
            for finding in _read_json(
                _eval_dir(run_dir, "eval-0003") / "reviews" / f"{seat}.json", "3a"
            ).get("findings")
            or []
        }
        _assert(all(fid in findings_map for fid in open_ids), "3a open finding 未在评审中找到")
        _check_human_decision(
            run_dir,
            "eval-0003",
            "hd-0001",
            decision="accept",
            reason=reason,
            required_changes=required_changes,
            extra_revisions=0,
            expected_automation_id="evaldec-0003",
            expected_waived_ids=open_ids,
            expected_conditions=required_changes,
            command_file=accepted_command,
            label="3a",
        )
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="human_waiver",
            revision_no=3,
            evaluation_id="eval-0003",
            decision_id="evaldec-0003",
            human_decision_id="hd-0001",
            conditions=required_changes,
            waived_ids=open_ids,
            expected_goal_ref=info["goal_ref"],
            human_waiver_records=findings_map,
            label="3a",
        )
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=3,
            current_evaluation_id="eval-0003",
            revision_no=3,
            revisions_used=2,
            last_decision_id="evaldec-0003",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=["hd-0001"],
            budget_adjustments=0,
            label="3a",
        )
        _assert(
            evaluation.get("current_proposal_hash") == target_hash, "3a accepted proposal_hash 错"
        )
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="3a",
        )
        _assert(
            any(attempt.get("outcome") == "NEEDS_HUMAN" for attempt in task.get("attempts") or []),
            f"3a P-EVALUATION 应保留 NEEDS_HUMAN 尝试历史：{task.get('attempts')!r}",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0003") / "revision-request.json").exists()
            and not (_eval_dir(run_dir, "eval-0003") / "author-response.json").exists(),
            "3a accept 不应生成修改要求/作者回应",
        )
        _assert(not list(run_dir.glob("targets/proposal-0001-r4.md")), "3a accept 不应产生 r4")
        _check_eval_prompt_basics(ctx.provider, "3a")
        _check_prompt_independence(ctx.provider, "3a")
        _check_eval_order(
            ctx.provider, "3a", {1: list(EVAL_SEATS), 2: list(EVAL_SEATS), 3: list(EVAL_SEATS)}
        )
        _check_goal_proposal_and_requirement_order(ctx.provider, "3a", goal_ref=info["goal_ref"])
        _check_requirement_prompt(
            ctx.provider,
            "3a",
            acceptance_id="acceptance-0001",
            revision_no=3,
            acceptance_kind="human_waiver",
            conditions=required_changes,
            waiver_ids=open_ids,
            proposal_hash=target_hash,
        )
        events = _check_events_core(
            run_dir,
            "3a",
            rounds=3,
            reviews=9,
            decisions=3,
            author_revisions=[2, 3],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[
                {
                    "human_decision_id": "hd-0001",
                    "evaluation_id": "eval-0003",
                    "decision": "accept",
                    "reason": reason,
                    "command_file": accepted_command,
                }
            ],
            terminated=False,
        )
        acceptance_event = _events_of(events, "evaluation_acceptance_recorded")[0]
        _assert(
            acceptance_event.get("acceptance_kind") == "human_waiver"
            and acceptance_event.get("human_decision_id") == "hd-0001"
            and acceptance_event.get("proposal_revision_id") == "proposal-0001-r3",
            f"3a acceptance 事件字段错：{acceptance_event!r}",
        )
        old_decision = _read_json(_eval_dir(run_dir, "eval-0003") / "decision.json", "3a")
        _assert(
            old_decision.get("outcome") == "needs_human"
            and old_decision.get("reason_codes") == ["HUMAN_REVISION_BUDGET_EXHAUSTED"],
            "3a 原自动 needs_human decision 被改写",
        )
        requirement_task = _task_by_id(state, "P-REQUIREMENT")
        _assert(requirement_task.get("status") == "DONE", "3a 接受后 P-REQUIREMENT 应完成")


def _scenario_exhaust_request_revision(uv: str) -> None:
    with ScenarioContext(uv, "3b", "exhaust_request_revision", "47 耗尽人工要求再修订") as ctx:
        run_dir = ctx.find_run_dir()
        state = _wait_quality_needs_human(ctx, run_dir, "3b")
        info = _check_exhausted_rounds(run_dir, ctx.provider, "3b")
        request3 = _read_json(_eval_dir(run_dir, "eval-0003") / "request.json", "3b")
        target_hash3 = request3["proposal"]["content_hash"]
        open3 = list(info["last_open_ids"])
        expected_waiting = {
            "evaluation_id": "eval-0003",
            "round_no": 3,
            "reason": "needs_human",
            "reason_codes": ["HUMAN_REVISION_BUDGET_EXHAUSTED"],
            "decision_id": "evaldec-0003",
            "proposal_revision_id": "proposal-0001-r3",
            "proposal_hash": target_hash3,
        }
        _check_eval_state_block(
            state,
            status="waiting_human",
            current_round=3,
            current_evaluation_id="eval-0003",
            revision_no=3,
            revisions_used=2,
            last_decision_id="evaldec-0003",
            acceptance_id=None,
            waiting_human=expected_waiting,
            human_decision_ids=[],
            budget_adjustments=0,
            label="3b",
        )
        _check_task_evaluation_markers(
            state,
            status="NEEDS_HUMAN",
            acceptance_id=None,
            waiting="needs_human",
            terminated=False,
            label="3b",
        )
        _no_downstream(run_dir, state, "3b")
        _assert_still_waiting(ctx, run_dir, "needs_human", "3b")
        pre_snapshot = _snapshot_tree(run_dir)
        reason = "人工要求再修订一次并追加预算"
        required_changes = ["补充离线冲突判定规则并给出可检查的恢复场景"]
        payload = {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0003",
            "decision": "request_revision",
            "reason": reason,
            "required_changes": required_changes,
        }
        command_name = ctx.write_control(run_dir, payload)
        ctx.wait_control_done(run_dir, command_name)
        rc, _stdout, stderr = ctx.wait_exit("request_revision 后完成", timeout=180.0)
        _assert(rc == 0, f"3b request_revision 后 se run rc={rc} stderr={stderr[-800:]}")
        state = _check_completed_basic(run_dir, "3b")
        _assert_snapshot_unchanged(pre_snapshot, run_dir, "3b")
        hd_files = sorted(run_dir.glob("evaluations/*/human-decisions/hd-*.json"))
        _assert(
            [path.stem for path in hd_files] == ["hd-0001"],
            f"3b hd 文件异常：{[p.name for p in hd_files]}",
        )
        _check_human_decision(
            run_dir,
            "eval-0003",
            "hd-0001",
            decision="request_revision",
            reason=reason,
            required_changes=required_changes,
            extra_revisions=1,
            expected_automation_id="evaldec-0003",
            expected_waived_ids=[],
            expected_conditions=[],
            command_file=command_name,
            label="3b",
        )
        author_response = _check_author_response(
            run_dir,
            "eval-0003",
            round_no=3,
            revision_no=4,
            human_decision_id="hd-0001",
            finding_ids=open3,
            label="3b",
        )
        _assert(
            len(ctx.provider.author_requests) == 3,
            f"3b author 调用数 {len(ctx.provider.author_requests)} != 3",
        )
        human_author = ctx.provider.author_requests[-1]
        _assert(
            human_author.get("evaluation_id") == "eval-0003"
            and human_author.get("new_revision_id") == "proposal-0001-r4"
            and human_author.get("human_decision_id") == "hd-0001"
            and human_author.get("required_changes") == required_changes
            and human_author.get("finding_ids") == open3,
            f"3b 人工修订 author 上下文错：{human_author!r}",
        )
        human_author_prompt = str(human_author["prompt"])
        _assert("hd-0001" in human_author_prompt, "3b 人工指令未传给作者：缺 hd-0001")
        escaped_change = json.dumps(required_changes[0], ensure_ascii=True)[1:-1]
        _assert(
            required_changes[0] in human_author_prompt or escaped_change in human_author_prompt,
            "3b 人工指令未传给作者：缺 required_changes",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0003") / "revision-request.json").exists(),
            "3b 人工 request_revision 不应覆盖/生成 revision-request.json",
        )
        plan3, plan_hash3 = _check_plan(run_dir, "eval-0003", "3b")
        plan4, plan_hash4 = _check_plan(run_dir, "eval-0004", "3b")
        _assert(
            plan_hash3 == plan_hash4
            and len(set(info["plan_hashes"] + [plan_hash3, plan_hash4])) == 1,
            "3b 各轮 plan 哈希不一致",
        )
        request4, _ = _check_request_and_input(
            run_dir,
            "eval-0004",
            round_no=4,
            revision_no=4,
            revisions_used=3,
            goal=info["goal"],
            goal_ref=info["goal_ref"],
            plan=plan4,
            plan_hash=plan_hash4,
            label="3b",
            expected_prior_ids=open3,
            expect_author_response=True,
        )
        _assert(
            request4.get("author_response_ref") == "evaluations/eval-0003/author-response.json",
            f"3b request4 author_response_ref 错：{request4.get('author_response_ref')!r}",
        )
        _assert(
            request4.get("author_response") == author_response,
            "3b request4.author_response 与文件不一致",
        )
        reviews4 = {seat: _check_review(run_dir, request4, seat, "3b") for seat in EVAL_SEATS}
        _assert(
            reviews4["feasibility"]["prior_finding_reviews"][0]["resolution"] == "resolved",
            "3b R4 未关闭旧问题",
        )
        for seat in EVAL_SEATS:
            _assert(not reviews4[seat]["findings"], f"3b R4 {seat} 不应有新 finding")
        decision4, _ = _check_decision(
            run_dir,
            "eval-0004",
            request4,
            expected_outcome="pass",
            expected_rule="R4",
            expected_reason="PASS_NO_OPEN_BLOCKING",
            label="3b",
        )
        _assert(
            decision4.get("budget")
            == {"max_revisions": 3, "revisions_used": 3, "revisions_remaining": 0},
            f"3b 追加预算后 decision budget 错：{decision4.get('budget')!r}",
        )
        report4 = _check_report(run_dir, "eval-0004", request4, reviews4, decision4, label="3b")
        s64 = _section(report4, "### 6.4 修改次数", "## 7. 决定依据与待补事项")
        _assert("hd-0001" in s64, f"3b 报告 6.4 未记录人工追加预算：{s64!r}")
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="auto",
            revision_no=4,
            evaluation_id="eval-0004",
            decision_id="evaldec-0004",
            human_decision_id=None,
            conditions=[],
            waived_ids=[],
            expected_goal_ref=info["goal_ref"],
            label="3b",
        )
        _check_copy_probe(ctx.provider, 4, "3b")
        _assert(
            "PROPOSAL-MARKER-R4"
            in (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8"),
            "3b artifacts/proposal.md 未更新为 r4 副本",
        )
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=4,
            current_evaluation_id="eval-0004",
            revision_no=4,
            revisions_used=3,
            last_decision_id="evaldec-0004",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=["hd-0001"],
            budget_adjustments=1,
            label="3b",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request4["proposal"]["content_hash"],
            "3b state current_proposal_hash 错",
        )
        adjustments = evaluation.get("budget_adjustments") or []
        _assert(
            len(adjustments) == 1
            and adjustments[0].get("human_decision_id") == "hd-0001"
            and adjustments[0].get("extra_revisions") == 1
            and adjustments[0].get("evaluation_id") == "eval-0003"
            and isinstance(adjustments[0].get("at"), str),
            f"3b budget_adjustments 错：{adjustments!r}",
        )
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="3b",
        )
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts") or []]
        _assert(
            outcomes == ["NEEDS_HUMAN", "PASS"],
            f"3b P-EVALUATION attempts 应为 [NEEDS_HUMAN, PASS]：{outcomes}",
        )
        old_decision = _read_json(_eval_dir(run_dir, "eval-0003") / "decision.json", "3b")
        _assert(
            old_decision.get("outcome") == "needs_human",
            "3b 旧 eval-0003 decision 应保留 needs_human",
        )
        _check_eval_prompt_basics(ctx.provider, "3b")
        _check_prompt_independence(ctx.provider, "3b")
        _check_eval_order(
            ctx.provider,
            "3b",
            {round_no: list(EVAL_SEATS) for round_no in (1, 2, 3, 4)},
        )
        _check_goal_proposal_and_requirement_order(ctx.provider, "3b", goal_ref=info["goal_ref"])
        _check_requirement_prompt(
            ctx.provider,
            "3b",
            acceptance_id="acceptance-0001",
            revision_no=4,
            acceptance_kind="auto",
            conditions=[],
            waiver_ids=[],
            proposal_hash=request4["proposal"]["content_hash"],
        )
        _check_events_core(
            run_dir,
            "3b",
            rounds=4,
            reviews=12,
            decisions=4,
            author_revisions=[2, 3, 4],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[
                {
                    "human_decision_id": "hd-0001",
                    "evaluation_id": "eval-0003",
                    "decision": "request_revision",
                    "reason": reason,
                    "command_file": command_name,
                }
            ],
            terminated=False,
        )


def _scenario_owner_terminate(uv: str) -> None:
    with ScenarioContext(uv, "3c", "owner_terminate", "47 人工终止") as ctx:
        run_dir = ctx.find_run_dir()
        state = _wait_quality_needs_human(ctx, run_dir, "3c")
        manifest = _read_json(run_dir / "manifest.json", "3c")
        _assert(manifest.get("sealed_at") is None, "3c 等待人工时不应封存")
        goal, goal_ref = _check_goal(run_dir, "3c")
        plan, plan_hash = _check_plan(run_dir, "eval-0001", "3c")
        request, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan,
            plan_hash=plan_hash,
            label="3c",
            expected_prior_ids=[],
        )
        reviews = {seat: _check_review(run_dir, request, seat, "3c") for seat in EVAL_SEATS}
        _assert(
            [f["id"] for f in reviews["requirement"]["findings"]] == ["eval-0001/requirement/F01"],
            "3c requirement 应有 owner_decision finding",
        )
        finding = reviews["requirement"]["findings"][0]
        _assert(
            finding.get("severity") == "blocking" and finding.get("kind") == "owner_decision",
            "3c finding 应为 blocking owner_decision",
        )
        _assert(
            not reviews["feasibility"]["findings"] and not reviews["delivery"]["findings"],
            "3c 其他席不应有 finding",
        )
        decision, _ = _check_decision(
            run_dir,
            "eval-0001",
            request,
            expected_outcome="needs_human",
            expected_rule="R2",
            expected_reason="HUMAN_OWNER_DECISION",
            label="3c",
        )
        _assert(
            decision.get("open_blocking_finding_ids") == ["eval-0001/requirement/F01"],
            "3c open ids 错",
        )
        _check_report(run_dir, "eval-0001", request, reviews, decision, label="3c")
        _assert(
            not (_eval_dir(run_dir, "eval-0001") / "revision-request.json").exists()
            and not (_eval_dir(run_dir, "eval-0001") / "author-response.json").exists(),
            "3c owner_decision 不应生成修改要求/作者回应",
        )
        expected_waiting = {
            "evaluation_id": "eval-0001",
            "round_no": 1,
            "reason": "needs_human",
            "reason_codes": ["HUMAN_OWNER_DECISION"],
            "decision_id": "evaldec-0001",
            "proposal_revision_id": "proposal-0001-r1",
            "proposal_hash": request["proposal"]["content_hash"],
        }
        _check_eval_state_block(
            state,
            status="waiting_human",
            current_round=1,
            current_evaluation_id="eval-0001",
            revision_no=1,
            revisions_used=0,
            last_decision_id="evaldec-0001",
            acceptance_id=None,
            waiting_human=expected_waiting,
            human_decision_ids=[],
            budget_adjustments=0,
            label="3c",
        )
        task = _check_task_evaluation_markers(
            state,
            status="NEEDS_HUMAN",
            acceptance_id=None,
            waiting="needs_human",
            terminated=False,
            label="3c",
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []] == ["NEEDS_HUMAN"],
            f"3c attempts 应为 [NEEDS_HUMAN]：{task.get('attempts')!r}",
        )
        _no_downstream(run_dir, state, "3c")
        _assert(not (run_dir / "targets" / "proposal-0001-r2.md").exists(), "3c 不应有 r2 快照")
        _assert_still_waiting(ctx, run_dir, "needs_human", "3c")
        # E17: control/done 同名文件是唯一幂等键，pending 同名文件应被丢弃而非执行。
        done_name = f"{uuid.uuid4()}.json"
        idempotent_payload = {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0001",
            "decision": "accept",
            "reason": "should be ignored by idempotency",
            "required_changes": ["占位条件"],
        }
        done_dir = run_dir / "control" / "done"
        done_dir.mkdir(parents=True, exist_ok=True)
        _write_json_atomic(done_dir / done_name, idempotent_payload)
        ctx.write_control(run_dir, idempotent_payload, name=done_name)
        _wait_pending_gone(run_dir, done_name)
        _assert(
            not list(run_dir.glob("evaluations/*/human-decisions/hd-*.json")),
            "3c done 同名幂等丢弃失败：生成了 HumanDecision",
        )
        _assert(
            not (run_dir / "acceptances").is_dir()
            or not list((run_dir / "acceptances").glob("*.json")),
            "3c done 同名幂等丢弃失败：生成了 AcceptanceRecord",
        )
        state = _read_json(run_dir / "state.json", "3c")
        _assert(state.get("status") == "needs_human", "3c 幂等丢弃后状态不应改变")
        pre_snapshot = _snapshot_tree(run_dir)
        reason = "评审认为范围取舍无法自动收敛，人工终止"
        terminate_payload = {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0001",
            "decision": "terminate",
            "reason": reason,
            "required_changes": [],
        }
        command_name = ctx.write_control(run_dir, terminate_payload)
        rc, _stdout, stderr = ctx.wait_exit("terminate 后退出", timeout=150.0)
        _assert(rc == 0, f"3c terminate 后 se run rc={rc} stderr={stderr[-800:]}")
        state = _read_json(run_dir / "state.json", "3c")
        manifest = _read_json(run_dir / "manifest.json", "3c")
        _assert(state.get("status") == "failed", f"3c state.status={state.get('status')!r}")
        sealed_at = manifest.get("sealed_at")
        _assert(isinstance(sealed_at, str) and sealed_at.strip(), "3c terminate 后未封存")
        _assert(
            (run_dir / "control" / "done" / command_name).is_file(), "3c terminate 命令未进入 done"
        )
        _assert_snapshot_unchanged(pre_snapshot, run_dir, "3c")
        evaluation = _check_eval_state_block(
            state,
            status="terminated",
            current_round=1,
            current_evaluation_id="eval-0001",
            revision_no=1,
            revisions_used=0,
            last_decision_id="evaldec-0001",
            acceptance_id=None,
            waiting_human=None,
            human_decision_ids=["hd-0001"],
            budget_adjustments=0,
            label="3c",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request["proposal"]["content_hash"],
            "3c state current_proposal_hash 错",
        )
        task = _check_task_evaluation_markers(
            state,
            status="FAILED",
            acceptance_id=None,
            waiting=None,
            terminated=True,
            label="3c",
        )
        _assert(
            any(attempt.get("outcome") == "NEEDS_HUMAN" for attempt in task.get("attempts") or []),
            "3c P-EVALUATION 应保留原尝试历史",
        )
        requirement_task = _task_by_id(state, "P-REQUIREMENT")
        _assert(
            requirement_task.get("status") == "BLOCKED",
            f"3c P-REQUIREMENT 应 BLOCKED：{requirement_task.get('status')!r}",
        )
        _no_downstream(run_dir, state, "3c")
        _assert(
            not (run_dir / "acceptances").is_dir()
            or not list((run_dir / "acceptances").glob("*.json")),
            "3c terminate 不应有 AcceptanceRecord",
        )
        _check_human_decision(
            run_dir,
            "eval-0001",
            "hd-0001",
            decision="terminate",
            reason=reason,
            required_changes=[],
            extra_revisions=0,
            expected_automation_id="evaldec-0001",
            expected_waived_ids=[],
            expected_conditions=[],
            command_file=command_name,
            label="3c",
        )
        _assert(
            (run_dir / "targets" / "proposal-0001-r1.md").is_file()
            and (_eval_dir(run_dir, "eval-0001") / "decision.json").is_file()
            and (_eval_dir(run_dir, "eval-0001") / "evaluation.md").is_file()
            and list((_eval_dir(run_dir, "eval-0001") / "reviews").glob("*.json")),
            "3c terminate 后历史记录未完整保留",
        )
        _check_eval_prompt_basics(ctx.provider, "3c")
        _check_prompt_independence(ctx.provider, "3c")
        _check_eval_order(ctx.provider, "3c", {1: list(EVAL_SEATS)})
        _assert(len(ctx.provider.goal_requests) == 1, "3c P-GOAL 调用数错")
        _assert(len(ctx.provider.author_requests) == 0, "3c 不应调用作者修订")
        _assert(
            not [
                item for item in ctx.provider.doc_requests if item["artifact"] == "requirement.md"
            ],
            "3c terminate 不应请求 requirement 文档",
        )
        events = _check_events_core(
            run_dir,
            "3c",
            rounds=1,
            reviews=3,
            decisions=1,
            author_revisions=[],
            acceptance_ids=[],
            human_decisions=[
                {
                    "human_decision_id": "hd-0001",
                    "evaluation_id": "eval-0001",
                    "decision": "terminate",
                    "reason": reason,
                    "command_file": command_name,
                }
            ],
            terminated=True,
        )
        failed_events = _events_of(events, "run_failed")
        _assert(
            len(failed_events) == 1
            and failed_events[0].get("phase") == "human_terminate"
            and failed_events[0].get("reason") == reason,
            f"3c run_failed 事件错：{failed_events!r}",
        )
        _assert(not _events_of(events, "run_completed"), "3c failed run 不应有 run_completed")
        for event in _events_of(events, "evaluation_decision_recorded"):
            _assert(
                event.get("outcome") in {"pass", "revise", "needs_human"},
                "3c 自动规则不得输出 terminate",
            )


def _scenario_tech_exhaust_retry(uv: str) -> None:
    with ScenarioContext(uv, "3d", "tech_exhaust_retry", "47 技术重试耗尽后重试") as ctx:
        run_dir = ctx.find_run_dir()

        def settled(state: dict[str, Any], _run: Path) -> bool:
            evaluation = state.get("evaluation") or {}
            waiting = evaluation.get("waiting_human") or {}
            if state.get("status") != "needs_human":
                return False
            if evaluation.get("status") != "execution_failed":
                return False
            if waiting.get("reason") != "execution_failed":
                return False
            task = next(
                (item for item in state.get("tasks") or [] if item.get("id") == "P-EVALUATION"),
                None,
            )
            if not isinstance(task, dict) or task.get("status") != "NEEDS_HUMAN":
                return False
            outcomes = [attempt.get("outcome") for attempt in task.get("attempts") or []]
            return outcomes == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"]

        state = ctx.wait_state(run_dir, settled, "3d 技术重试耗尽", timeout=150.0)
        manifest = _read_json(run_dir / "manifest.json", "3d")
        _assert(manifest.get("sealed_at") is None, "3d execution_failed 等待时不应封存")
        goal, goal_ref = _check_goal(run_dir, "3d")
        plan, plan_hash = _check_plan(run_dir, "eval-0001", "3d")
        request, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan,
            plan_hash=plan_hash,
            label="3d",
            expected_prior_ids=[],
        )
        eval_dir = _eval_dir(run_dir, "eval-0001")
        _assert(
            (eval_dir / "reviews" / "requirement.json").is_file(),
            "3d 应保留已校验的 requirement 评审",
        )
        _check_review(run_dir, request, "requirement", "3d")
        _assert(
            not (eval_dir / "reviews" / "feasibility.json").exists()
            and not (eval_dir / "reviews" / "delivery.json").exists(),
            "3d 无效 feasibility 评审不应被保存",
        )
        _assert(
            not (eval_dir / "decision.json").exists(), "3d execution_failed 不应有 decision.json"
        )
        _assert(
            not (eval_dir / "evaluation.md").exists(), "3d execution_failed 不应生成 evaluation.md"
        )
        _assert(not (eval_dir / "revision-request.json").exists(), "3d 不应生成 revision-request")
        _assert(
            not list(run_dir.glob("targets/proposal-0001-r2.md")), "3d 技术失败不应产生 r2 快照"
        )
        _no_downstream(run_dir, state, "3d")
        evaluation = state.get("evaluation") or {}
        _assert(evaluation.get("cycle_id") == "ecycle-0001", "3d state.evaluation.cycle_id 错")
        _assert(
            evaluation.get("status") == "execution_failed",
            f"3d evaluation.status={evaluation.get('status')!r}",
        )
        _assert(
            evaluation.get("current_evaluation_id") == "eval-0001", "3d current_evaluation_id 错"
        )
        _assert(
            evaluation.get("current_proposal_revision_id") == "proposal-0001-r1",
            "3d current revision 错",
        )
        _assert(evaluation.get("revisions_used") == 0, "3d revisions_used 应为 0")
        _assert(evaluation.get("max_revisions") == 2, "3d max_revisions 错")
        _assert(evaluation.get("last_decision_id") is None, "3d last_decision_id 应为 null")
        _assert(
            evaluation.get("current_acceptance_id") is None, "3d current_acceptance_id 应为 null"
        )
        _assert(evaluation.get("human_decision_ids") == [], "3d human_decision_ids 应为空")
        waiting = evaluation.get("waiting_human")
        _assert(isinstance(waiting, dict), "3d waiting_human 应为对象")
        _assert(
            waiting.get("reason") == "execution_failed"
            and waiting.get("evaluation_id") == "eval-0001"
            and waiting.get("round_no") == 1
            and waiting.get("decision_id") is None
            and waiting.get("proposal_revision_id") == "proposal-0001-r1"
            and waiting.get("proposal_hash") == request["proposal"]["content_hash"]
            and isinstance(waiting.get("reason_codes"), list),
            f"3d waiting_human 字段错：{waiting!r}",
        )
        task = _check_task_evaluation_markers(
            state,
            status="NEEDS_HUMAN",
            acceptance_id=None,
            waiting="execution_failed",
            terminated=False,
            label="3d",
        )
        _assert(
            [attempt.get("outcome") for attempt in task.get("attempts") or []]
            == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            f"3d 技术失败 attempt history 错：{task.get('attempts')!r}",
        )
        evaluator_tickets = [
            ticket for ticket in state.get("tickets") or [] if ticket.get("role") == "evaluator"
        ]
        feasibility_failed = [
            ticket
            for ticket in evaluator_tickets
            if (
                ticket.get("evaluation_seat") == "feasibility"
                or "feasibility" in str(ticket.get("id"))
            )
            and ticket.get("status") in {"FAILED", "NEEDS_HUMAN"}
        ]
        _assert(
            {ticket.get("attempt_no") for ticket in feasibility_failed} == {1, 2, 3},
            f"3d 旧失败 feasibility 票未保留：{[(t.get('attempt_no'), t.get('status')) for t in evaluator_tickets]!r}",
        )
        before_calls = list(ctx.provider.eval_requests)
        requirement_calls = [item for item in before_calls if item["seat"] == "requirement"]
        feasibility_calls = [item for item in before_calls if item["seat"] == "feasibility"]
        delivery_calls = [item for item in before_calls if item["seat"] == "delivery"]
        _assert(
            len(requirement_calls) == 1 and not requirement_calls[0]["invalid"],
            "3d requirement 应一次有效并保存",
        )
        _assert(
            len(feasibility_calls) >= 3 and all(item["invalid"] for item in feasibility_calls),
            "3d feasibility 调用应持续无效",
        )
        _assert(not delivery_calls, "3d delivery 不应在 feasibility 失败前被调用")
        _assert_still_waiting(ctx, run_dir, "needs_human", "3d")
        # E06: execution_failed 时不允许 accept。
        reject_name = ctx.write_control(
            run_dir,
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "accept",
                "reason": "执行失败时不应可接受",
                "required_changes": ["占位条件"],
            },
        )
        rejected = ctx.wait_control_rejected(run_dir, reject_name)
        _assert(
            rejected.get("code") == "EVALUATION_INCOMPLETE",
            f"3d execution_failed accept 拒绝码错：{rejected!r}",
        )
        _assert(
            not list(run_dir.glob("evaluations/*/human-decisions/hd-*.json")),
            "3d 被拒命令不应生成 HumanDecision",
        )
        _assert(
            not (run_dir / "acceptances").is_dir()
            or not list((run_dir / "acceptances").glob("*.json")),
            "3d 被拒命令不应生成 AcceptanceRecord",
        )
        state = _read_json(run_dir / "state.json", "3d")
        _assert(
            state.get("status") == "needs_human"
            and (state.get("evaluation") or {}).get("status") == "execution_failed",
            "3d 被拒命令不应改变状态",
        )
        pre_snapshot = _snapshot_tree(run_dir)
        reason = "评审技术失败耗尽后人工重试同轮"
        retry_name = ctx.write_control(
            run_dir,
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "retry_evaluation",
                "reason": reason,
                "required_changes": [],
            },
        )
        ctx.wait_control_done(run_dir, retry_name)
        rc, _stdout, stderr = ctx.wait_exit("retry_evaluation 后完成", timeout=180.0)
        _assert(rc == 0, f"3d retry_evaluation 后 se run rc={rc} stderr={stderr[-800:]}")
        state = _check_completed_basic(run_dir, "3d")
        _assert_snapshot_unchanged(pre_snapshot, run_dir, "3d")
        plan_after, plan_hash_after = _check_plan(run_dir, "eval-0001", "3d")
        _assert(plan_hash_after == plan_hash, "3d plan 变化")
        request, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan_after,
            plan_hash=plan_hash_after,
            label="3d",
            expected_prior_ids=[],
        )
        reviews = {seat: _check_review(run_dir, request, seat, "3d") for seat in EVAL_SEATS}
        for seat in EVAL_SEATS:
            _assert(not reviews[seat]["findings"], f"3d {seat} 重试后不应有 finding")
        decision, _ = _check_decision(
            run_dir,
            "eval-0001",
            request,
            expected_outcome="pass",
            expected_rule="R4",
            expected_reason="PASS_NO_OPEN_BLOCKING",
            label="3d",
        )
        _assert(
            decision.get("budget")
            == {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
            f"3d budget 错：{decision.get('budget')!r}",
        )
        _check_report(run_dir, "eval-0001", request, reviews, decision, label="3d")
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="auto",
            revision_no=1,
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            human_decision_id=None,
            conditions=[],
            waived_ids=[],
            expected_goal_ref=goal_ref,
            label="3d",
        )
        _check_human_decision(
            run_dir,
            "eval-0001",
            "hd-0001",
            decision="retry_evaluation",
            reason=reason,
            required_changes=[],
            extra_revisions=0,
            expected_automation_id=None,
            expected_waived_ids=[],
            expected_conditions=[],
            command_file=retry_name,
            label="3d",
        )
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=1,
            current_evaluation_id="eval-0001",
            revision_no=1,
            revisions_used=0,
            last_decision_id="evaldec-0001",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=["hd-0001"],
            budget_adjustments=0,
            label="3d",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request["proposal"]["content_hash"],
            "3d current_proposal_hash 错",
        )
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="3d",
        )
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts") or []]
        _assert(
            outcomes == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"3d retry 后 attempts 应保留旧失败并追加 PASS：{outcomes}",
        )
        _assert(
            not list(run_dir.glob("targets/proposal-0001-r2.md"))
            and not list(run_dir.glob("evaluations/eval-0002")),
            "3d retry 不应产生新修订或新评价轮次",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0001") / "author-response.json").exists(),
            "3d retry 不应产生 author-response",
        )
        all_evals = list(ctx.provider.eval_requests)
        req_calls = [item for item in all_evals if item["seat"] == "requirement"]
        feas_calls = [item for item in all_evals if item["seat"] == "feasibility"]
        deliv_calls = [item for item in all_evals if item["seat"] == "delivery"]
        _assert(len(req_calls) == 1, f"3d 重试后 requirement 应复用不重调：{len(req_calls)}")
        _assert(
            len(deliv_calls) == 1 and not deliv_calls[0]["invalid"], "3d delivery 应重试后调用一次"
        )
        _assert(
            [item["invalid"] for item in feas_calls][-1] is False
            and all(item["invalid"] for item in feas_calls[:-1]),
            f"3d feasibility 重试前后 invalid 序列错：{[i['invalid'] for i in feas_calls]}",
        )
        evaluator_tickets = [
            ticket for ticket in state.get("tickets") or [] if ticket.get("role") == "evaluator"
        ]
        old_failed = [
            ticket
            for ticket in evaluator_tickets
            if ticket.get("attempt_no") in {1, 2, 3}
            and ticket.get("status") in {"FAILED", "NEEDS_HUMAN"}
        ]
        _assert(len(old_failed) >= 3, f"3d 旧失败票未保留：{old_failed!r}")
        done_feas = [
            ticket
            for ticket in evaluator_tickets
            if (
                ticket.get("evaluation_seat") == "feasibility"
                or "feasibility" in str(ticket.get("id"))
            )
            and ticket.get("status") == "DONE"
        ]
        _assert(done_feas, "3d 重试后应有 DONE feasibility 票")
        _assert(len(ctx.provider.author_requests) == 0, "3d 重试不应调用作者修订")
        _check_eval_prompt_basics(ctx.provider, "3d")
        _check_prompt_independence(ctx.provider, "3d")
        _check_goal_proposal_and_requirement_order(ctx.provider, "3d", goal_ref=goal_ref)
        _check_requirement_prompt(
            ctx.provider,
            "3d",
            acceptance_id="acceptance-0001",
            revision_no=1,
            acceptance_kind="auto",
            conditions=[],
            waiver_ids=[],
            proposal_hash=request["proposal"]["content_hash"],
        )
        _check_events_core(
            run_dir,
            "3d",
            rounds=1,
            reviews=3,
            decisions=1,
            author_revisions=[],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[
                {
                    "human_decision_id": "hd-0001",
                    "evaluation_id": "eval-0001",
                    "decision": "retry_evaluation",
                    "reason": reason,
                    "command_file": retry_name,
                }
            ],
            terminated=False,
        )


def _scenario_invalid_once(uv: str) -> None:
    with ScenarioContext(uv, "4", "invalid_once", "47 无效评审重试") as ctx:
        rc, pseudo_stdout, stderr = ctx.wait_exit("无效评审重试")
        _assert(rc == 0, f"4 无效评审重试 se run rc={rc} stderr={stderr[-800:]}")
        run_dir = ctx.find_run_dir()
        _assert(bool(pseudo_stdout.strip()), "4 未打印 run-id")
        state = _check_completed_basic(run_dir, "4")
        goal, goal_ref = _check_goal(run_dir, "4")
        plan, plan_hash = _check_plan(run_dir, "eval-0001", "4")
        request, _ = _check_request_and_input(
            run_dir,
            "eval-0001",
            round_no=1,
            revision_no=1,
            revisions_used=0,
            goal=goal,
            goal_ref=goal_ref,
            plan=plan,
            plan_hash=plan_hash,
            label="4",
            expected_prior_ids=[],
        )
        reviews = {seat: _check_review(run_dir, request, seat, "4") for seat in EVAL_SEATS}
        for seat in EVAL_SEATS:
            _assert(not reviews[seat]["findings"], f"4 {seat} 不应有 finding")
        decision, _ = _check_decision(
            run_dir,
            "eval-0001",
            request,
            expected_outcome="pass",
            expected_rule="R4",
            expected_reason="PASS_NO_OPEN_BLOCKING",
            label="4",
        )
        _check_report(run_dir, "eval-0001", request, reviews, decision, label="4")
        _check_acceptance(
            run_dir,
            "acceptance-0001",
            acceptance_kind="auto",
            revision_no=1,
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            human_decision_id=None,
            conditions=[],
            waived_ids=[],
            expected_goal_ref=goal_ref,
            label="4",
        )
        _assert(
            not list(run_dir.glob("targets/proposal-0001-r2.md"))
            and not list(run_dir.glob("evaluations/eval-0002")),
            "4 无效评审不应产生业务修订/新评价轮次",
        )
        _assert(
            not (_eval_dir(run_dir, "eval-0001") / "revision-request.json").exists()
            and not (_eval_dir(run_dir, "eval-0001") / "author-response.json").exists(),
            "4 不应产生修改要求或作者回应",
        )
        _assert(len(ctx.provider.author_requests) == 0, "4 不应调用作者修订")
        _check_eval_order(
            ctx.provider,
            "4",
            {1: ["requirement", "feasibility", "delivery", "delivery"]},
        )
        delivery_records = [
            item for item in ctx.provider.eval_requests if item["seat"] == "delivery"
        ]
        _assert(
            len(delivery_records) == 2
            and delivery_records[0]["invalid"] is True
            and delivery_records[1]["invalid"] is False,
            f"4 delivery 调用应首次无效、重试有效：{[r['invalid'] for r in delivery_records]}",
        )
        _assert(
            delivery_records[0]["payload"]["target"]["content_hash"] == "sha256:" + "0" * 64,
            "4 首次 delivery 评审应携带错误哈希",
        )
        req_records = [item for item in ctx.provider.eval_requests if item["seat"] == "requirement"]
        feas_records = [
            item for item in ctx.provider.eval_requests if item["seat"] == "feasibility"
        ]
        _assert(len(req_records) == 1 and len(feas_records) == 1, "4 已保存的有效评审应复用不重调")
        task = _check_task_evaluation_markers(
            state,
            status="DONE",
            acceptance_id="acceptance-0001",
            waiting=None,
            terminated=False,
            label="4",
        )
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts") or []]
        _assert(outcomes and outcomes[-1] == "PASS", f"4 P-EVALUATION 最终应为 PASS：{outcomes}")
        _assert(
            all(outcome == "FAIL_CONTRACT" for outcome in outcomes[:-1]),
            f"4 attempts 历史错：{outcomes}",
        )
        evaluator_tickets = [
            ticket for ticket in state.get("tickets") or [] if ticket.get("role") == "evaluator"
        ]
        failed_tickets = [
            ticket
            for ticket in evaluator_tickets
            if ticket.get("status") in {"FAILED", "NEEDS_HUMAN"}
        ]
        _assert(failed_tickets, f"4 应保留无效评审的失败票：{evaluator_tickets!r}")
        _assert(
            "FAIL_CONTRACT" in outcomes or failed_tickets,
            "4 任务 attempt 历史应包含 FAIL_CONTRACT 或失败票",
        )
        if any("evaluation_seat" in ticket for ticket in evaluator_tickets):
            _assert(
                any(ticket.get("evaluation_seat") == "delivery" for ticket in failed_tickets),
                "4 失败票应属于 delivery 席位",
            )
        done_tickets = [ticket for ticket in evaluator_tickets if ticket.get("status") == "DONE"]
        _assert(len(done_tickets) >= 3, f"4 有效评审票应 DONE：{done_tickets!r}")
        evaluation = _check_eval_state_block(
            state,
            status="accepted",
            current_round=1,
            current_evaluation_id="eval-0001",
            revision_no=1,
            revisions_used=0,
            last_decision_id="evaldec-0001",
            acceptance_id="acceptance-0001",
            waiting_human=None,
            human_decision_ids=[],
            budget_adjustments=0,
            label="4",
        )
        _assert(
            evaluation.get("current_proposal_hash") == request["proposal"]["content_hash"],
            "4 current_proposal_hash 错",
        )
        _check_eval_prompt_basics(ctx.provider, "4")
        _check_prompt_independence(ctx.provider, "4")
        _check_goal_proposal_and_requirement_order(ctx.provider, "4", goal_ref=goal_ref)
        _check_requirement_prompt(
            ctx.provider,
            "4",
            acceptance_id="acceptance-0001",
            revision_no=1,
            acceptance_kind="auto",
            conditions=[],
            waiver_ids=[],
            proposal_hash=request["proposal"]["content_hash"],
        )
        _check_events_core(
            run_dir,
            "4",
            rounds=1,
            reviews=3,
            decisions=1,
            author_revisions=[],
            acceptance_ids=["acceptance-0001"],
            human_decisions=[],
            terminated=False,
        )


def main() -> int:
    uv = shutil.which("uv")
    _assert(uv is not None, "找不到 uv")
    scenarios: list[tuple[str, Callable[[str], None]]] = [
        ("1 首轮 pass", _scenario_pass),
        ("2 revise 后预算内 pass", _scenario_revise_pass),
        ("3a 耗尽 accept 豁免", _scenario_exhaust_accept),
        ("3b 耗尽 request_revision", _scenario_exhaust_request_revision),
        ("3c owner_decision terminate", _scenario_owner_terminate),
        ("3d 技术重试耗尽 retry_evaluation", _scenario_tech_exhaust_retry),
        ("4 无效评审重试", _scenario_invalid_once),
    ]
    for name, runner in scenarios:
        try:
            runner(uv)
        except AssertionError:
            raise
        except Exception as exc:  # pragma: no cover - normalized to AssertionError for verify
            raise AssertionError(
                f"#47 场景「{name}」意外失败：{type(exc).__name__}: {exc}"
            ) from exc
    print(
        "OK #47 evaluation e2e: pass=(r1,3 seats,auto acceptance,sealed); "
        "revise=(r1->r2,6 evaluator+1 author,old immutable); "
        "exhaust_accept=(3 rounds,human_waiver,hd-0001,requirement ran); "
        "exhaust_request_revision=(r4/eval-0004,extra_revisions=1,budget_adjustments); "
        "terminate=(failed/sealed,human_terminate,downstream blocked); "
        "tech_retry=(3 FAIL_CONTRACT+retry PASS,revisions_used=0); "
        "invalid_once=(delivery retry,saved reviews reused,revisions_used=0)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
