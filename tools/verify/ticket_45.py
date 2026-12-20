#!/usr/bin/env python3
"""#45 acceptance: P-GOAL and P-EVALUATION wired into the planning chain (D-098).

Entirely offline, using public package-root entries only:
``se run`` CLI / ``se.run`` / ``se.orchestrator.Orchestrator`` / ``se.evaluation``.
No ``_internal`` module is imported.

Scenarios:
A. Default offline PlanningExecutor path (no SE_PROVIDER): 9 planning tasks,
   graph/playbooks/evaluation node, frozen targets/evaluations/acceptances,
   state.evaluation, P-EVALUATION markers, manifest evaluation metadata, events,
   evaluation.md template, sealing.
B1. Loopback fake provider first-round pass: three independent evaluator calls
   in seat order with no same-round leakage; P-GOAL goal.json anchors;
   AcceptanceRecord gates P-REQUIREMENT (accepted version + acceptance JSON);
   completed + sealed.
B2. Revise then pass within budget: r1 blocking -> revision-request /
   author-response / r2 snapshot -> r2 closes prior finding -> pass; old r1
   files immutable; acceptance points to r2 / eval-0002.
B3. Budget exhaustion -> needs_human: three rounds (R7/R7/R6), P-EVALUATION
   NEEDS_HUMAN + evaluation_waiting, waiting_human, unsealed, no acceptance or
   downstream requirement, pending-human report with five items.
B4. Invalid/stale acceptance cannot unlock P-REQUIREMENT: public
   resolve_accepted_proposal rejects stale/missing/hash-mismatched records;
   Orchestrator gate emits ACCEPTANCE_INVALID and creates no requirement ticket
   when a newer snapshot appears; technical exhaustion (execution_failed) also
   blocks requirement dispatch. Terminate requires #46's evaluation-decision
   command and is intentionally not synthesized here.
B5. Invalid review / technical retry does not consume business revision budget:
   first delivery review has a wrong target hash -> P-EVALUATION attempts
   FAIL_CONTRACT then PASS; valid reviews are reused; revisions_used=0; no
   author/revision-request/r2 snapshot; failed ticket FAILED; completed/sealed.
B6. Layout whitelist, record validation, hashes and seal consistency are checked
   throughout A/B.

On the baseline without the evaluation gate, fails as ``AssertionError("#45 ...")``
with exit code 1. On success prints ``OK #45 ...`` and exits 0.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import se.evaluation as evaluation  # noqa: E402
    from se.config import load_config  # noqa: E402
    from se.orchestrator import Orchestrator  # noqa: E402
    from se.runtime import PlanningExecutor  # noqa: E402
except (ImportError, ModuleNotFoundError) as exc:  # pragma: no cover - baseline guard
    raise AssertionError(f"#45 public package import failed: {exc}") from None

SEATS = ("requirement", "feasibility", "delivery")
SEAT_MARKERS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}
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
PLANNING_DEPS = {
    "P-DISCUSSION": [],
    "P-GOAL": ["P-DISCUSSION"],
    "P-PROPOSAL": ["P-GOAL"],
    "P-EVALUATION": ["P-PROPOSAL"],
    "P-REQUIREMENT": ["P-EVALUATION"],
    "P-SPEC": ["P-REQUIREMENT"],
    "P-DESIGN": ["P-SPEC"],
    "P-TEST": ["P-SPEC"],
    "P-TASK": ["P-DESIGN", "P-TEST"],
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
PENDING_HUMAN_ITEMS = (
    "**要决定什么。**",
    "**为什么需要人决定。**",
    "**可选处理。**",
    "**自动评价已经确定的结论。**",
    "**如果接受风险，要留下什么条件。**",
)
OUTCOME_WORD = {"pass": "通过", "revise": "退回修改", "needs_human": "等待人工决定"}
FINDING_ID_RE = re.compile(r"eval-\d{4}/(?:requirement|feasibility|delivery)/F\d{2,}")
HASH_RE = re.compile(r"sha256:[0-9a-f]{64}")
REVISION_RE = re.compile(r"proposal-\d{4}-r(\d+)")

#: B1 advisory marker; must never leak into another seat's same-round prompt.
REQ_ADVISORY_MARKER = "45-REQ-ADVISORY-ONLY-FINDING"


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(f"#45 {message}")


def _eval_attr(name: str) -> Any:
    value = getattr(evaluation, name, None)
    _assert(value is not None, f"se.evaluation public API missing: {name}")
    return value


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"missing events.jsonl: {path}")
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _norm(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.splitlines())


def _prompt_has_text(prompt: str, text: str) -> bool:
    target = _norm(text)
    if target in _norm(prompt):
        return True
    escaped = json.dumps(text, ensure_ascii=False)[1:-1]
    if escaped and (escaped in prompt or _norm(escaped) in _norm(prompt)):
        return True
    for obj in _walk_json_objects(prompt):
        stack: list[Any] = [obj]
        while stack:
            value = stack.pop()
            if isinstance(value, str):
                if target in _norm(value):
                    return True
            elif isinstance(value, dict):
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)
    return False


def _prompt_has_acceptance_json(prompt: str) -> bool:
    norm = _norm(prompt)
    return bool(
        re.search(r'"\\?acceptance_kind\\?"\s*:\s*"\\?auto\\?"', norm)
        or ("acceptance_kind" in norm and "auto" in norm)
    )


def _frontmatter(text: str) -> dict[str, str]:
    _assert(text.startswith("---\n"), "document lacks frontmatter start")
    end = text.find("\n---", 4)
    _assert(end != -1, "document lacks frontmatter end")
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _body(text: str) -> str:
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if norm.startswith("---\n"):
        end = norm.find("\n---", 4)
        if end != -1:
            close = end + len("\n---")
            return (
                norm[close + 1 :].strip()
                if norm[close : close + 1] == "\n"
                else norm[close:].strip()
            )
    return norm.strip()


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Evaluation record fixtures / validation helpers
# ---------------------------------------------------------------------------


def _goal_payload(idea: str = "45 offline evaluation gate") -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.goal.v1",
        "goal_id": "goal-0001",
        "idea": idea,
        "confirmed_goals": [
            {"id": "G-01", "statement": "构建可靠、可验证的规划与评价闭环"},
        ],
        "scope": {
            "in": ["规划任务链与评价门"],
            "out": ["真实网络模型联调"],
        },
        "constraints": [
            {"id": "CON-01", "statement": "全部验证离线、确定性、不触达外部网络"},
        ],
        "decision_criteria": [
            {"id": "DC-01", "statement": "评价记录可追溯、哈希一致且封存后不可变"},
        ],
        "acceptance_expectations": [
            {"id": "AE-01", "statement": "未通过有效接受记录不得派发需求任务"},
        ],
        "clarifications": [],
        "open_questions": [],
    }


def _proposal_doc(revision_no: int, body_marker: str | None = None) -> str:
    marker = body_marker or f"PROPOSAL-R{revision_no}-BODY-MARKER"
    return (
        "---\n"
        "doc_id: proposal\n"
        "type: proposal\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        "depends_on: [discussion@00000000]\n"
        "author_role: pm\n"
        "created_at: 2026-12-15T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-45: {marker} -->\n\n"
        "## Context\n\n"
        f"背景与痛点标记：{marker}，离线假 provider 验证评价门。\n\n"
        "## Proposed Solution\n\n"
        f"核心方案标记：{marker}，包含可检查的实现步骤与验证办法。\n\n"
        "## ROI\n\n"
        "收益覆盖成本，风险与限制明确可接受。\n\n"
        "## 决策依据\n\n"
        "依据冻结目标快照与讨论结论形成此方案。\n"
    )


def _doc_for(artifact: str, marker: str = "PROPOSAL-R1-BODY-MARKER") -> str:
    if artifact == "proposal.md":
        return _proposal_doc(1, marker)
    if artifact == "requirement.md":
        return (
            "---\ndoc_id: requirement\ntype: requirement\ndoc_status: draft\n"
            "version: 00000000\ndepends_on: [proposal@00000000, discussion@00000000]\n"
            "author_role: pm\ncreated_at: 2026-12-15T00:00:00Z\n---\n\n"
            "<!-- offline-45: requirement.md -->\n\n"
            "## 背景与目标\n\n验证评价门后的需求输入。\n\n"
            "## 核心用户故事\n\n### REQ-01\n\n作为操作员，我希望需求阶段只消费被接受方案。\n\n"
            "## Out of Scope\n\n真实模型联调。\n\n"
            "## 验收标准\n\n### AC-01\n\n需求输入包含接受记录与被接受快照。\n"
        )
    if artifact == "spec.md":
        return (
            "---\ndoc_id: spec\ntype: spec\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [requirement@00000000]\nauthor_role: pm\n"
            "created_at: 2026-12-15T00:00:00Z\n---\n\n"
            "## 1. 接口定义\n\nse run --idea <text>。\n\n"
            "## 2. 业务状态机与规则\n\nrunning → completed。\n\n"
            "## 3. 边界条件与错误码\n\n配置错误 → failed。\n"
        )
    if artifact == "design.md":
        return (
            "---\ndoc_id: design\ntype: design\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [spec@00000000]\nauthor_role: architect\n"
            "created_at: 2026-12-15T00:00:00Z\n---\n\n"
            "## 1. 架构总览\n\nCLI → Orchestrator → RunStore。\n\n"
            "## 2. 模块划分与依赖\n\nsrc/se/orchestrator。\n"
        )
    if artifact == "test.md":
        return (
            "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [spec@00000000]\nauthor_role: tester\n"
            "created_at: 2026-12-15T00:00:00Z\n---\n\n"
            "### TC-01\n\nrequirement: REQ-01\npreconditions: 临时目录\ninput: se run\n"
            'expected: completed\ndeploy_cmd: python -c "import sys; sys.exit(0)"\n'
            'probe_cmd: python -c "import pathlib, sys; '
            "sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)\"\n"
        )
    if artifact == "task.md":
        return (
            "---\ndoc_id: task\ntype: task\ndoc_status: draft\nversion: 00000000\n"
            "depends_on: [design@00000000, test@00000000]\nauthor_role: planner\n"
            "created_at: 2026-12-15T00:00:00Z\n---\n\n"
            "## Phase 1\n\n"
            "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
            "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
            "retry-limit: 3; scope: app -->\n"
        )
    return _proposal_doc(1, marker)


FAKE_CLI = r"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("# 45 fake claude\nprint('ok')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created app"}],
    "payload": {},
    "self_report": "45 fake claude",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""


def _write_config(
    work: Path,
    *,
    base_url: str | None,
    cli: Path,
    max_revisions: int = 2,
) -> None:
    lines = [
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
        "coding_s = 60",
        "probe_s = 60",
        "",
        "[evaluation]",
        f"max_revisions = {max_revisions}",
    ]
    if base_url is not None:
        lines = [
            "[model]",
            'provider = "openai"',
            f"base_url = {json.dumps(base_url)}",
            'name = "offline-45-model"',
            'api_key_env = "SE_FAKE_KEY"',
            "request_timeout_s = 60",
            "",
            *lines,
        ]
    (work / "se.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _base_env(*, provider: bool) -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        upper = name.upper()
        if upper.startswith("ANTHROPIC_") or name in {
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
            "SE_PROVIDER",
            "SE_MODEL_PROVIDER",
            "SE_FAKE_KEY",
        }:
            env.pop(name, None)
    if provider:
        env.update(
            SE_PROVIDER="1",
            SE_MODEL_PROVIDER="openai",
            SE_FAKE_KEY="offline-45",
        )
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), env.get("PYTHONPATH")) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_cli(
    work: Path, idea: str, env: dict[str, str], timeout: float = 180.0
) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", idea],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _run_se_driver(
    work: Path, idea: str, env: dict[str, str], timeout: float = 180.0
) -> tuple[int, str, str]:
    driver = (
        f"import se;\nrun_dir = se.run({idea!r}, wait_for_control=False)\nprint(run_dir.name)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", driver],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


# ---------------------------------------------------------------------------
# Prompt context extraction for the loopback fake provider
# ---------------------------------------------------------------------------


def _extract_schema(system: str) -> dict[str, Any] | None:
    decoder, index, found = json.JSONDecoder(), 0, None
    while (pos := system.find("{", index)) != -1:
        try:
            value, end = decoder.raw_decode(system[pos:])
        except ValueError:
            index = pos + 1
            continue
        if isinstance(value, dict) and "properties" in value:
            found = value
        index = pos + max(end, 1)
    return found


def _walk_json_objects(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            found.append(value)
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str) and value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except ValueError:
                return
            collect(parsed)

    index = 0
    while (pos := text.find("{", index)) != -1:
        try:
            value, end = decoder.raw_decode(text[pos:])
        except ValueError:
            index = pos + 1
            continue
        collect(value)
        index = pos + max(end, 1)
    return found


def _seat_from_prompt(system: str, user: str) -> str | None:
    match = re.search(r"seat\s*[:：]\s*(requirement|feasibility|delivery)", system)
    if match:
        return match.group(1)
    for seat, label in SEAT_MARKERS.items():
        if label in system:
            return seat
    match = re.search(
        r'"(?:evaluation_seat|seat)"\s*:\s*"(requirement|feasibility|delivery)"', user
    )
    if match:
        return match.group(1)
    for seat, label in SEAT_MARKERS.items():
        if label in user:
            return seat
    return None


def _extract_eval_id(text: str) -> str:
    ids = sorted({m.group(0) for m in re.finditer(r"eval-\d{4}", text)})
    return ids[-1] if ids else "eval-0001"


def _extract_cycle_id(text: str) -> str:
    match = re.search(r"ecycle-\d{4}", text)
    return match.group(0) if match else "ecycle-0001"


def _extract_round_no(text: str, revision_no: int) -> int:
    candidates: list[int] = []
    patterns = (
        r'"round_no"\s*:\s*(\d+)',
        r"round_no\s*[:=：]\s*(\d+)",
        r"轮次\s*[:：]?\s*(\d+)",
        r"第\s*(\d+)\s*轮",
    )
    for pattern in patterns:
        candidates.extend(int(m.group(1)) for m in re.finditer(pattern, text))
    return max(candidates) if candidates else revision_no


def _latest_revision_id(text: str) -> tuple[str, int] | None:
    markers = [int(m.group(1)) for m in re.finditer(r"PROPOSAL-R(\d+)-BODY-MARKER", text)]
    revisions = [int(m.group(1)) for m in REVISION_RE.finditer(text)]
    candidates = revisions or markers
    if not candidates:
        return None
    number = max(candidates)
    return f"proposal-0001-r{number}", number


def _active_review_revision(text: str) -> tuple[str, int] | None:
    markers = [int(m.group(1)) for m in re.finditer(r"PROPOSAL-R(\d+)-BODY-MARKER", text)]
    if markers:
        number = max(markers)
        return f"proposal-0001-r{number}", number
    return _latest_revision_id(text)


def _closest_hash(text: str, needle: str) -> str | None:
    position = text.rfind(needle)
    hashes = [(m.start(), m.group(0)) for m in HASH_RE.finditer(text)]
    if not hashes:
        return None
    if position == -1:
        return hashes[-1][1]
    return min(hashes, key=lambda item: abs(item[0] - position))[1]


def _extract_target_hash(
    text: str,
    objects: list[dict[str, Any]],
    revision_id: str,
    revision_hashes: Mapping[str, str],
) -> str | None:
    for obj in objects:
        rev = obj.get("revision_id") or obj.get("proposal_revision_id")
        if rev == revision_id and isinstance(obj.get("content_hash"), str):
            if HASH_RE.fullmatch(obj["content_hash"]):
                return obj["content_hash"]
        proposal = obj.get("proposal")
        if isinstance(proposal, dict) and proposal.get("revision_id") == revision_id:
            if isinstance(proposal.get("content_hash"), str):
                return proposal["content_hash"]
        target = obj.get("target")
        if isinstance(target, dict) and target.get("proposal_revision_id") == revision_id:
            if isinstance(target.get("content_hash"), str):
                return target["content_hash"]
    if revision_id in revision_hashes:
        return revision_hashes[revision_id]
    return _closest_hash(text, revision_id)


def _default_plan_ref() -> dict[str, str]:
    default_plan = evaluation.default_evaluation_plan(2)
    return {
        "plan_id": "evalplan-0001",
        "content_hash": evaluation.canonical_hash(default_plan),
    }


def _extract_plan_ref(
    text: str,
    objects: list[dict[str, Any]],
    plan_hashes: Mapping[str, str] | None = None,
) -> dict[str, str]:
    for obj in objects:
        plan_id = obj.get("plan_id")
        plan_hash = obj.get("content_hash")
        if (
            isinstance(plan_id, str)
            and plan_id.startswith("evalplan-")
            and isinstance(plan_hash, str)
        ):
            if HASH_RE.fullmatch(plan_hash):
                return {"plan_id": plan_id, "content_hash": plan_hash}
    match = re.search(r"evalplan-\d+", text)
    if match:
        plan_id = match.group(0)
        if plan_hashes and plan_id in plan_hashes:
            return {"plan_id": plan_id, "content_hash": plan_hashes[plan_id]}
        nearby = _closest_hash(text, plan_id)
        if nearby:
            return {"plan_id": plan_id, "content_hash": nearby}
    return _default_plan_ref()


def _review_context(
    system: str,
    user: str,
    revision_hashes: Mapping[str, str],
    plan_hashes: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    text = f"{system}\n{user}"
    objects = _walk_json_objects(text)
    seat = _seat_from_prompt(system, user)
    _assert(seat is not None, "cannot determine evaluator seat from request")
    request_obj = next(
        (
            obj
            for obj in objects
            if isinstance(obj.get("proposal"), dict)
            and "plan_ref" in obj
            and isinstance(obj.get("evaluation_id"), str)
            and isinstance(obj.get("round_no"), int)
        ),
        None,
    )
    revision_pair = None
    if request_obj is not None:
        proposal = request_obj["proposal"]
        revision_id = str(proposal["revision_id"])
        revision_no = int(proposal.get("revision_no") or revision_id.rsplit("-r", 1)[-1])
        revision_pair = (revision_id, revision_no)
    else:
        revision_pair = _active_review_revision(text)
    if revision_pair is None:
        revision_pair = ("proposal-0001-r1", 1)
    revision_id, revision_no = revision_pair
    evaluation_id = (
        str(request_obj["evaluation_id"]) if request_obj is not None else _extract_eval_id(text)
    )
    cycle_id = str(request_obj["cycle_id"]) if request_obj is not None else _extract_cycle_id(text)
    round_no = (
        int(request_obj["round_no"])
        if request_obj is not None
        else _extract_round_no(text, revision_no)
    )
    plan_ref = (
        dict(request_obj["plan_ref"])
        if request_obj is not None and isinstance(request_obj.get("plan_ref"), dict)
        else _extract_plan_ref(text, objects, plan_hashes)
    )
    target_hash = _extract_target_hash(text, objects, revision_id, revision_hashes)
    if target_hash is None:
        target_hash = revision_hashes.get(revision_id)
    _assert(
        target_hash is not None and HASH_RE.fullmatch(target_hash) is not None,
        f"cannot determine target hash for {revision_id} from review prompt",
    )
    prior_findings: list[dict[str, Any]] = []
    if request_obj is not None and isinstance(request_obj.get("prior_blocking_findings"), list):
        prior_findings = [
            dict(item)
            for item in request_obj["prior_blocking_findings"]
            if isinstance(item, Mapping)
        ]
    return {
        "seat": seat,
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "revision_id": revision_id,
        "revision_no": revision_no,
        "target_hash": target_hash,
        "plan_ref": {
            "plan_id": str(plan_ref.get("plan_id") or "evalplan-0001"),
            "content_hash": str(
                plan_ref.get("content_hash") or _default_plan_ref()["content_hash"]
            ),
        },
        "prior_findings": prior_findings,
    }


def _author_context(text: str, objects: list[dict[str, Any]]) -> dict[str, Any]:
    revreq = None
    for obj in objects:
        if obj.get("schema_version") == "se.evaluation.revision_request.v1":
            revreq = obj
            break
        if str(obj.get("request_id") or "").startswith("revreq-") and isinstance(
            obj.get("items"), list
        ):
            revreq = obj
            break
    if revreq is None:
        for obj in objects:
            items = obj.get("items")
            if (
                isinstance(items, list)
                and items
                and isinstance(items[0], dict)
                and "finding_id" in items[0]
                and "required_change" in items[0]
            ):
                revreq = obj
                break
    finding_ids: list[str] = []
    if revreq is not None:
        for item in revreq.get("items", []):
            if isinstance(item, dict) and isinstance(item.get("finding_id"), str):
                finding_ids.append(item["finding_id"])
    if not finding_ids:
        finding_ids = sorted(set(FINDING_ID_RE.findall(text)))
    explicit_new = re.search(r"新修订编号\s*[:：]\s*(proposal-\d{4}-r(\d+))", text)
    if explicit_new:
        new_revision_id = explicit_new.group(1)
        new_revision_no = int(explicit_new.group(2))
    else:
        explicit_new = next(
            (
                str(obj["new_revision_id"])
                for obj in objects
                if isinstance(obj.get("new_revision_id"), str)
                and REVISION_RE.fullmatch(obj["new_revision_id"])
            ),
            None,
        )
        if explicit_new is not None:
            new_revision_id = explicit_new
            new_revision_no = int(explicit_new.rsplit("-r", 1)[-1])
        else:
            prior_markers = [
                int(m.group(1)) for m in re.finditer(r"PROPOSAL-R(\d+)-BODY-MARKER", text)
            ]
            prior_revisions = [int(m.group(1)) for m in re.finditer(r"proposal-\d{4}-r(\d+)", text)]
            if prior_markers:
                new_revision_no = max(prior_markers) + 1
            elif prior_revisions:
                new_revision_no = max(prior_revisions)
            else:
                new_revision_no = 1
            new_revision_id = f"proposal-0001-r{new_revision_no}"
    evaluation_id = (
        str(revreq["evaluation_id"])
        if revreq is not None and isinstance(revreq.get("evaluation_id"), str)
        else _extract_eval_id(text)
    )
    cycle_id = (
        str(revreq["cycle_id"])
        if revreq is not None and isinstance(revreq.get("cycle_id"), str)
        else _extract_cycle_id(text)
    )
    round_no = (
        int(revreq["round_no"])
        if revreq is not None and isinstance(revreq.get("round_no"), int)
        else max(1, new_revision_no - 1)
    )
    return {
        "new_revision_id": new_revision_id,
        "new_revision_no": new_revision_no,
        "finding_ids": finding_ids,
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "revreq": revreq,
    }


# ---------------------------------------------------------------------------
# Loopback fake OpenAI-compatible provider
# ---------------------------------------------------------------------------


def _finding(
    evaluation_id: str,
    seat: str,
    revision_id: str,
    *,
    marker: str,
    index: int = 1,
    severity: str = "blocking",
    kind: str = "fixable",
    category: str = "technical_gap",
) -> dict[str, Any]:
    finding_id = f"{evaluation_id}/{seat}/F{index:02d}"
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
            "quote": marker,
        },
        "claim": f"{marker}：方案存在需处理的问题",
        "evidence": [
            {
                "source": "proposal",
                "ref": f"{revision_id}#Proposed Solution",
                "quote": marker,
            }
        ],
        "rationale": "依据方案当前修订与冻结目标作出判断。",
        "missing_material": "",
        "required_change": f"在方案中补充可检查内容以解决 {marker}",
        "affected_goal_or_rule": "DC-01 / CON-01",
        "status": "open",
    }


def _prior_review(
    finding: Mapping[str, Any], new_revision_id: str, new_marker: str
) -> dict[str, Any]:
    return {
        "finding_id": finding["id"],
        "resolution": "resolved",
        "reason": "新修订已补充证据与验证步骤，原问题关闭。",
        "evidence": [
            {
                "source": "proposal",
                "ref": f"{new_revision_id}#Proposed Solution",
                "quote": new_marker,
            }
        ],
    }


def _review_payload(
    ctx: Mapping[str, Any],
    *,
    findings: list[dict[str, Any]],
    prior_reviews: list[dict[str, Any]],
    invalid_hash: bool = False,
) -> dict[str, Any]:
    target_hash = "sha256:" + "0" * 64 if invalid_hash else str(ctx["target_hash"])
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": f"{ctx['evaluation_id']}/{ctx['seat']}/R{ctx['round_no']}",
        "evaluation_id": ctx["evaluation_id"],
        "cycle_id": ctx["cycle_id"],
        "round_no": ctx["round_no"],
        "seat": ctx["seat"],
        "target": {
            "proposal_revision_id": ctx["revision_id"],
            "content_hash": target_hash,
        },
        "plan_ref": dict(ctx["plan_ref"]),
        "status": "complete",
        "findings": findings,
        "prior_finding_reviews": prior_reviews,
        "notes": [],
    }


class OfflineProvider:
    """Deterministic loopback provider for all #45 scenarios."""

    def __init__(self, mode: str, *, work_dir: Path | None = None) -> None:
        self.mode = mode
        self.work_dir = work_dir
        self.lock = threading.Lock()
        self.timeline: list[dict[str, Any]] = []
        self.goal_requests: list[dict[str, Any]] = []
        self.doc_requests: list[dict[str, Any]] = []
        self.discussion_requests: list[dict[str, Any]] = []
        self.eval_requests: list[dict[str, Any]] = []
        self.author_requests: list[dict[str, Any]] = []
        self.reviewer_requests: list[dict[str, Any]] = []
        self.revision_hashes: dict[str, str] = {}
        self.revision_contents: dict[str, str] = {}
        self.plan_hashes: dict[str, str] = {}
        self.blocking_by_seat: dict[str, dict[str, Any]] = {}
        self.delivery_calls = 0
        self.author_snapshots: list[tuple[str, dict[str, bytes]]] = []
        self.requirement_acceptance_present: bool | None = None
        self.latest_revision_no = 1
        self.errors: list[str] = []

    @staticmethod
    def _discussion_reply(system: str, user: str) -> dict[str, Any]:
        role = "pm"
        match = re.search(r"【角色视角】(pm|architect|planner)", system)
        if match:
            role = match.group(1)
        prior = re.findall(r"(?m)^###\s+([a-z]+-R\d+)\s*$", user)
        round_match = re.search(r"(?m)^-\s*round:\s*(\d+)", user)
        round_no = int(round_match.group(1)) if round_match else 1
        return {
            "claim": f"45-claim-{role}-R{round_no}",
            "evidence": [
                {"ref": f"45-ref-{role}-R{round_no}", "quote": f"45-quote-{role}-R{round_no}"}
            ],
            "risk": "",
            "response_to": prior[-1] if prior else None,
            "stop": False,
        }

    def _find_run_dir(self) -> Path | None:
        if self.work_dir is None:
            return None
        runs = self.work_dir / "runs"
        if not runs.is_dir():
            return None
        candidates = sorted(
            (item for item in runs.iterdir() if (item / "state.json").is_file()),
            key=lambda item: item.stat().st_mtime,
        )
        return candidates[-1] if candidates else None

    def _acceptance_exists(self) -> bool:
        run_dir = self._find_run_dir()
        if run_dir is None:
            return False
        return any((run_dir / "acceptances").glob("acceptance-*.json"))

    def _capture_snapshot(self, label: str) -> None:
        run_dir = self._find_run_dir()
        if run_dir is None:
            return
        captured: dict[str, bytes] = {}
        for root_name in ("targets", "evaluations", "acceptances"):
            root = run_dir / root_name
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    captured[path.relative_to(run_dir).as_posix()] = path.read_bytes()
        self.author_snapshots.append((label, captured))

    def _doc_artifact(self, system: str, user: str) -> str:
        text = f"{system}\n{user}"
        for pattern in (
            r"请产出\s*([A-Za-z0-9_.-]+\.md)",
            r"本轮只产出\s*([A-Za-z0-9_.-]+\.md)",
            r"artifact\s*必须等于\s*['\"]([A-Za-z0-9_.-]+\.md)['\"]",
        ):
            match = re.search(pattern, text)
            if match and match.group(1) in {
                "proposal.md",
                "requirement.md",
                "spec.md",
                "design.md",
                "test.md",
                "task.md",
            }:
                return match.group(1)
        return "proposal.md"

    def _review_behaviour(
        self, ctx: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        seat = ctx["seat"]
        round_no = int(ctx["round_no"])
        eval_id = str(ctx["evaluation_id"])
        revision_id = str(ctx["revision_id"])
        own_prior = [
            finding
            for finding in ctx.get("prior_findings", [])
            if finding.get("seat") == seat
            and finding.get("severity") == "blocking"
            and finding.get("status") == "open"
        ]
        stored = self.blocking_by_seat.get(seat)
        if not own_prior and stored is not None:
            own_prior = [stored]
        prior_reviews: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []
        invalid_hash = False
        if self.mode in {
            "revise_pass",
            "revise_then_execfail",
            "invalid_author_empty",
            "invalid_author_coverage",
            "invalid_author_heading",
            "author_snapshot_conflict",
        }:
            if seat == "feasibility":
                for prior in own_prior:
                    prior_reviews.append(
                        _prior_review(
                            prior, revision_id, f"PROPOSAL-R{ctx['revision_no']}-BODY-MARKER"
                        )
                    )
                if round_no == 1:
                    finding = _finding(
                        eval_id,
                        seat,
                        revision_id,
                        marker="FEAS-R1-BLOCKING-MARKER",
                    )
                    findings.append(finding)
                    self.blocking_by_seat[seat] = finding
                else:
                    self.blocking_by_seat.pop(seat, None)
            elif seat == "requirement" and round_no == 1:
                findings.append(
                    _finding(
                        eval_id,
                        seat,
                        revision_id,
                        marker=REQ_ADVISORY_MARKER,
                        severity="advisory",
                        category="clarity_advice",
                    )
                )
            if self.mode == "revise_then_execfail" and round_no >= 2:
                invalid_hash = True
        elif self.mode == "exhaust":
            if seat == "feasibility":
                for prior in own_prior:
                    prior_reviews.append(
                        _prior_review(
                            prior, revision_id, f"PROPOSAL-R{ctx['revision_no']}-BODY-MARKER"
                        )
                    )
                finding = _finding(
                    eval_id,
                    seat,
                    revision_id,
                    marker=f"FEAS-R{round_no}-BLOCKING-MARKER",
                )
                findings.append(finding)
                self.blocking_by_seat[seat] = finding
        elif self.mode == "invalid_review_once":
            if seat == "delivery":
                self.delivery_calls += 1
                invalid_hash = self.delivery_calls == 1
        elif self.mode == "always_invalid_review":
            if seat == "delivery":
                invalid_hash = True
        elif self.mode == "pass":
            if seat == "requirement" and round_no == 1:
                findings.append(
                    _finding(
                        eval_id,
                        seat,
                        revision_id,
                        marker=REQ_ADVISORY_MARKER,
                        severity="advisory",
                        category="scope_clarity",
                    )
                )
        return findings, prior_reviews, invalid_hash

    def _author_reply(self, text: str, objects: list[dict[str, Any]]) -> dict[str, Any]:
        ctx = _author_context(text, objects)
        new_no = int(ctx["new_revision_no"])
        new_id = str(ctx["new_revision_id"])
        marker = f"PROPOSAL-R{new_no}-BODY-MARKER"
        proposal_content = _proposal_doc(new_no, marker)
        invalid_author = self.mode in {
            "invalid_author_empty",
            "invalid_author_coverage",
            "invalid_author_heading",
            "author_snapshot_conflict",
        }
        if not invalid_author:
            self.revision_hashes[new_id] = evaluation.content_hash(proposal_content)
            self.revision_contents[new_id] = proposal_content
            self.latest_revision_no = max(self.latest_revision_no, new_no)
            self._capture_snapshot(new_id)
        finding_ids = list(ctx["finding_ids"])
        if not finding_ids:
            raise AssertionError("author revision prompt did not expose finding IDs")
        items = [
            {
                "finding_id": finding_id,
                "action": "fixed",
                "statement": f"已在 {new_id} 中修复问题 {finding_id} 并补充可验证说明。",
                "evidence": [
                    {
                        "source": "proposal",
                        "ref": f"{new_id}#Proposed Solution",
                        "quote": marker,
                    }
                ],
                "change_location": "## Proposed Solution",
            }
            for finding_id in finding_ids
        ]
        author_response = {
            "schema_version": "se.evaluation.author_response.v1",
            "evaluation_id": ctx["evaluation_id"],
            "cycle_id": ctx["cycle_id"],
            "round_no": ctx["round_no"],
            "proposal_revision_id": new_id,
            "human_decision_id": None,
            "items": items,
        }
        if self.mode == "invalid_author_empty":
            return {"proposal_content": "", "author_response": author_response}
        if self.mode == "invalid_author_heading":
            bad_content = proposal_content.replace("\n## Context\n", "\n## ContextX\n", 1)
            _assert(
                "## Context" in bad_content
                and "## ContextX" in bad_content
                and "## Context" not in bad_content.splitlines(),
                "invalid_author_heading fixture malformed",
            )
            return {"proposal_content": bad_content, "author_response": author_response}
        if self.mode == "author_snapshot_conflict":
            run_dir = self._find_run_dir()
            if run_dir is not None:
                sentinel = _proposal_doc(2, "PREEXISTING-R2-SNAPSHOT-SENTINEL")
                target = run_dir / "targets" / "proposal-0001-r2.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    target.write_text(sentinel, encoding="utf-8")
            return {"proposal_content": proposal_content, "author_response": author_response}
        if self.mode == "invalid_author_coverage":
            wrong_items = [
                {
                    "finding_id": "eval-0001/feasibility/F99",
                    "action": "fixed",
                    "statement": "错误覆盖：未回应要求修改的 finding。",
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": f"{new_id}#Proposed Solution",
                            "quote": marker,
                        }
                    ],
                    "change_location": "## Proposed Solution",
                }
            ]
            return {
                "proposal_content": proposal_content,
                "author_response": {**author_response, "items": wrong_items},
            }
        return {
            "proposal_content": proposal_content,
            "author_response": author_response,
        }

    def respond(self, body: Mapping[str, Any]) -> str:
        messages = body.get("messages") or []
        system = str(messages[0].get("content", "")) if messages else ""
        user = str(messages[1].get("content", "")) if len(messages) > 1 else ""
        schema = _extract_schema(system)
        props = schema.get("properties") if isinstance(schema, dict) else None
        keys = set(props) if isinstance(props, dict) else set()
        record: dict[str, Any] = {
            "system": system,
            "user": user,
            "schema": schema,
            "model": body.get("model"),
        }
        if {"claim", "evidence", "risk", "response_to", "stop"} <= keys:
            payload = self._discussion_reply(system, user)
            role_match = re.search(r"【角色视角】(pm|architect|planner)", system)
            entry = {
                **record,
                "kind": "discussion",
                "role": role_match.group(1) if role_match else None,
                "payload": payload,
            }
            self.discussion_requests.append(entry)
            self.timeline.append({"kind": "discussion", "role": entry["role"]})
        elif {"verdict", "rubric"} <= keys:
            payload = {
                "verdict": "PASSED",
                "rubric": [{"item": "45-offline", "status": "PASSED", "evidence": "offline"}],
            }
            self.reviewer_requests.append({**record, "kind": "reviewer"})
            self.timeline.append({"kind": "reviewer"})
        elif {"confirmed_goals", "decision_criteria"} <= keys or {
            "schema_version",
            "goal_id",
            "confirmed_goals",
        } <= keys:
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            idea = idea_match.group(1).strip() if idea_match else "45 offline evaluation gate"
            payload = _goal_payload(idea)
            self.goal_requests.append({**record, "kind": "goal", "payload": payload})
            self.timeline.append({"kind": "goal"})
        elif {"review_id", "seat", "findings", "prior_finding_reviews"} <= keys:
            ctx = _review_context(system, user, self.revision_hashes, self.plan_hashes)
            findings, prior_reviews, invalid_hash = self._review_behaviour(ctx)
            payload = _review_payload(
                ctx,
                findings=findings,
                prior_reviews=prior_reviews,
                invalid_hash=invalid_hash,
            )
            entry = {
                **record,
                "kind": "evaluation_review",
                "seat": ctx["seat"],
                "evaluation_id": ctx["evaluation_id"],
                "round_no": ctx["round_no"],
                "revision_id": ctx["revision_id"],
                "target_hash": ctx["target_hash"],
                "plan_ref": ctx["plan_ref"],
                "invalid_hash": invalid_hash,
                "findings": findings,
                "prior_reviews": prior_reviews,
                "payload": payload,
            }
            self.eval_requests.append(entry)
            self.timeline.append(
                {
                    "kind": "evaluation_review",
                    "seat": ctx["seat"],
                    "evaluation_id": ctx["evaluation_id"],
                    "round_no": ctx["round_no"],
                    "revision_id": ctx["revision_id"],
                }
            )
        elif {"proposal_content", "author_response"} <= keys:
            payload = self._author_reply(
                f"{system}\n{user}", _walk_json_objects(f"{system}\n{user}")
            )
            entry = {
                **record,
                "kind": "author_revision",
                "payload": payload,
                "proposal_revision_id": payload["author_response"]["proposal_revision_id"],
            }
            self.author_requests.append(entry)
            self.timeline.append(
                {
                    "kind": "author_revision",
                    "proposal_revision_id": entry["proposal_revision_id"],
                }
            )
        elif {"artifact", "content"} <= keys:
            artifact = self._doc_artifact(system, user)
            marker = "PROPOSAL-R1-BODY-MARKER"
            content = _doc_for(artifact, marker)
            if artifact == "proposal.md":
                self.revision_hashes["proposal-0001-r1"] = evaluation.content_hash(content)
                self.revision_contents["proposal-0001-r1"] = content
                self.latest_revision_no = 1
            if artifact == "requirement.md":
                self.requirement_acceptance_present = self._acceptance_exists()
            payload = {"artifact": artifact, "content": content}
            entry = {**record, "kind": "doc", "artifact": artifact, "payload": payload}
            self.doc_requests.append(entry)
            self.timeline.append(
                {
                    "kind": "doc",
                    "artifact": artifact,
                    "acceptance_present": (
                        self.requirement_acceptance_present
                        if artifact == "requirement.md"
                        else None
                    ),
                }
            )
        else:
            raise AssertionError(f"unrecognized provider request schema properties: {sorted(keys)}")
        return json.dumps(payload, ensure_ascii=False)

    def _default_plan_hash(self) -> str:
        return str(_default_plan_ref()["content_hash"])

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                try:
                    with provider.lock:
                        content = provider.respond(body)
                except Exception as exc:  # noqa: BLE001
                    provider.errors.append(f"{type(exc).__name__}: {exc}")
                    data = json.dumps({"error": {"message": str(exc)}}, ensure_ascii=False).encode(
                        "utf-8"
                    )
                    self.send_response(400)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                reply = {
                    "id": "chatcmpl-45",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body.get("model") or "offline-45-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        return Handler


class ProviderServer:
    def __init__(self, provider: OfflineProvider) -> None:
        self.provider = provider
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), provider._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "ProviderServer":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Shared assertions for run directories, records, events and reports
# ---------------------------------------------------------------------------


def _require_file(path: Path, what: str) -> Path:
    _assert(path.is_file(), f"missing {what}: {path}")
    return path


def _check_layout(
    run_dir: Path,
    *,
    expected_eval_ids: list[str],
    expected_targets: list[str],
    expected_acceptances: list[str],
) -> None:
    targets = run_dir / "targets"
    _assert(targets.is_dir(), "run dir missing targets/")
    actual_targets = sorted(p.name for p in targets.iterdir() if p.is_file())
    _assert(
        actual_targets == sorted(expected_targets),
        f"targets/ files={actual_targets}, expected {sorted(expected_targets)}",
    )
    _assert(
        not [p for p in targets.iterdir() if p.is_dir() or p.name.endswith(".tmp")],
        "targets/ contains unexpected dirs/tmp files",
    )
    evaluations_dir = run_dir / "evaluations"
    actual_eval_ids = sorted(p.name for p in evaluations_dir.iterdir() if p.is_dir())
    _assert(
        actual_eval_ids == sorted(expected_eval_ids),
        f"evaluations/ dirs={actual_eval_ids}, expected {sorted(expected_eval_ids)}",
    )
    allowed_top = {
        "plan.json",
        "request.json",
        "input-snapshot.json",
        "decision.json",
        "evaluation.md",
        "revision-request.json",
        "author-response.json",
    }
    for eval_id in expected_eval_ids:
        eval_dir = evaluations_dir / eval_id
        for path in sorted(eval_dir.rglob("*")):
            rel = path.relative_to(eval_dir).as_posix()
            if path.is_dir():
                _assert(
                    rel in {"reviews", "human-decisions"},
                    f"unexpected dir in {eval_id}: {rel}",
                )
                continue
            _assert(
                path.name[:1] != "." and not path.name.endswith(".tmp"),
                f"temp file in {eval_id}: {rel}",
            )
            parts = rel.split("/")
            allowed = (
                (len(parts) == 1 and rel in allowed_top)
                or (
                    len(parts) == 2
                    and parts[0] == "reviews"
                    and parts[1] in {f"{seat}.json" for seat in SEATS}
                )
                or (
                    len(parts) == 2
                    and parts[0] == "human-decisions"
                    and re.fullmatch(r"hd-\d{4}\.(json|md)", parts[1]) is not None
                )
            )
            _assert(allowed, f"unexpected file in {eval_id}: {rel}")
    acceptances = run_dir / "acceptances"
    if acceptances.is_dir():
        actual_acceptances = sorted(p.name for p in acceptances.iterdir() if p.is_file())
        _assert(
            actual_acceptances == sorted(expected_acceptances),
            f"acceptances/ files={actual_acceptances}, expected {sorted(expected_acceptances)}",
        )
        _assert(
            not [p for p in acceptances.iterdir() if p.is_dir() or p.name.endswith(".tmp")],
            "acceptances/ contains unexpected dirs/tmp files",
        )
    else:
        _assert(
            not expected_acceptances,
            "acceptances/ missing despite expected acceptance files",
        )


def _check_goal(
    run_dir: Path, *, require_anchors: bool = True
) -> tuple[dict[str, Any], dict[str, Any]]:
    path = _require_file(run_dir / "targets" / "goal.json", "targets/goal.json")
    goal = _read_json(path)
    evaluation.validate_record("goal_snapshot", goal)
    goal_ref = {
        "goal_id": goal["goal_id"],
        "version": evaluation.version_of(goal),
        "content_hash": evaluation.canonical_hash(goal),
        "path": "targets/goal.json",
    }
    if require_anchors:
        goals = {item["id"] for item in goal.get("confirmed_goals", [])}
        constraints = {item["id"] for item in goal.get("constraints", [])}
        criteria = {item["id"] for item in goal.get("decision_criteria", [])}
        expectations = {item["id"] for item in goal.get("acceptance_expectations", [])}
        _assert("G-01" in goals, f"goal missing G-01 anchor: {sorted(goals)}")
        _assert("CON-01" in constraints, f"goal missing CON-01 anchor: {sorted(constraints)}")
        _assert("DC-01" in criteria, f"goal missing DC-01 anchor: {sorted(criteria)}")
        _assert("AE-01" in expectations, f"goal missing AE-01 anchor: {sorted(expectations)}")
    return goal, goal_ref


def _check_goal_ticket_evidence(state: Mapping[str, Any], label: str) -> dict[str, Any]:
    tickets = _tickets_for(state, "P-GOAL")
    _assert(len(tickets) == 1, f"{label} P-GOAL ticket count={len(tickets)}")
    ticket = tickets[0]
    _assert(
        ticket.get("status") == "DONE", f"{label} P-GOAL ticket status={ticket.get('status')!r}"
    )
    evidence = ticket.get("evidence")
    _assert(
        isinstance(evidence, list) and bool(evidence),
        f"{label} P-GOAL ticket evidence missing/empty: {evidence!r}",
    )
    _assert(
        any("goal" in json.dumps(item, ensure_ascii=False).lower() for item in evidence),
        f"{label} P-GOAL ticket lacks goal evidence: {evidence!r}",
    )
    return ticket


def _check_report_template(text: str, evaluation_id: str, outcome: str) -> None:
    norm = text.replace("\r\n", "\n")
    lines = norm.splitlines()
    _assert(len(lines) >= 5, f"{evaluation_id} evaluation.md too short")
    _assert(lines[0] == "report_type: evaluation", f"bad report_type: {lines[0]!r}")
    _assert(
        lines[1] == "report_version: se.evaluation.report.v1",
        f"bad report_version: {lines[1]!r}",
    )
    _assert(
        lines[2] == f"evaluation_id: {evaluation_id}", f"bad report evaluation_id: {lines[2]!r}"
    )
    _assert(lines[3] == "", "report header lacks blank line after YAML")
    _assert(lines[4] == "# 多智能体评价报告", f"bad report title: {lines[4]!r}")
    headings = [line for line in lines if line.startswith("## ")]
    _assert(
        tuple(headings) == REPORT_HEADINGS,
        f"{evaluation_id} report headings={headings!r}",
    )
    sections: dict[str, str] = {}
    for index, heading in enumerate(REPORT_HEADINGS):
        start = norm.index(heading)
        end = (
            norm.index(REPORT_HEADINGS[index + 1])
            if index + 1 < len(REPORT_HEADINGS)
            else len(norm)
        )
        sections[heading] = norm[start:end]
    section2 = sections["## 2. 自动结论与下一步"]
    _assert(
        OUTCOME_WORD[outcome] in section2,
        f"{evaluation_id} section 2 lacks outcome word {OUTCOME_WORD[outcome]!r}",
    )
    other_words = [word for key, word in OUTCOME_WORD.items() if key != outcome]
    for word in other_words:
        if outcome == "needs_human" and word == "通过":
            _assert(
                f"| 自动结论 | {word} |" not in section2,
                f"{evaluation_id} pending-human report claims {word} as auto outcome",
            )
    section4 = sections["## 4. 待人工决定"]
    if outcome == "needs_human":
        for marker in PENDING_HUMAN_ITEMS:
            _assert(marker in section4, f"{evaluation_id} section 4 lacks {marker}")
    else:
        _assert("无。" in section4, f"{evaluation_id} section 4 should say 无。")
    for marker in (
        "| 运行编号 |",
        "| 评价编号 |",
        "| 评价周期 |",
        "| 轮次 |",
        "| 方案名称与修订 |",
        "| 方案内容哈希 |",
        "| 目标快照版本 |",
        "| 评价计划与规则版本 |",
        "| 需求与范围评审 |",
        "| 技术可行性与风险评审 |",
        "| 交付与验证评审 |",
        "| 本报告模板版本 |",
        "| 自动结论 |",
        "| 触发原因 |",
        "| 下一步 |",
        "| 决定编号 |",
    ):
        _assert(marker in norm, f"{evaluation_id} report lacks fixed field {marker}")
    for heading in (
        "### 3.1 尚未解决的必须修改项",
        "### 3.2 建议项",
        "### 5.1 需求与范围",
        "### 5.2 技术可行性与风险",
        "### 5.3 交付与验证",
        "### 6.1 旧问题复核",
        "### 6.2 本轮新发现的问题",
        "### 6.3 作者异议与评审回应",
        "### 6.4 修改次数",
    ):
        _assert(heading in norm, f"{evaluation_id} report lacks subsection {heading}")


def _check_round(
    run_dir: Path,
    evaluation_id: str,
    *,
    outcome: str,
    rule_id: str,
    reason_code: str,
    revision_id: str,
    revisions_used: int,
    max_revisions: int = 2,
    require_report_render_match: bool = True,
) -> dict[str, Any]:
    eval_dir = run_dir / "evaluations" / evaluation_id
    plan = _read_json(_require_file(eval_dir / "plan.json", f"{evaluation_id}/plan.json"))
    evaluation.validate_record("evaluation_plan", plan)
    _assert(plan["max_revisions"] == max_revisions, f"{evaluation_id} plan max_revisions mismatch")
    _assert(plan["plan_id"] == "evalplan-0001", f"{evaluation_id} plan_id mismatch")
    _assert(
        list(plan["seats"]) == list(SEATS),
        f"{evaluation_id} plan seats={plan['seats']!r}",
    )
    expected_plan = evaluation.default_evaluation_plan(max_revisions)
    _assert(plan == expected_plan, f"{evaluation_id} plan differs from default_evaluation_plan")
    plan_hash = evaluation.canonical_hash(plan)
    request = _read_json(_require_file(eval_dir / "request.json", f"{evaluation_id}/request.json"))
    evaluation.validate_record("evaluation_request", request)
    _assert(request["evaluation_id"] == evaluation_id, "request evaluation_id mismatch")
    _assert(request["cycle_id"] == "ecycle-0001", "request cycle_id mismatch")
    _assert(request["round_no"] == int(evaluation_id.split("-")[1]), "request round_no mismatch")
    _assert(request["revisions_used"] == revisions_used, "request revisions_used mismatch")
    _assert(
        request["plan_ref"]["content_hash"] == plan_hash,
        f"{evaluation_id} request plan_ref hash mismatch",
    )
    _assert(
        request["plan_ref"]["plan_id"] == "evalplan-0001",
        f"{evaluation_id} request plan_ref id mismatch",
    )
    _assert(
        request["template_version"] == "se.evaluation.report.v1",
        f"{evaluation_id} request template_version mismatch",
    )
    proposal = request["proposal"]
    revision_no = int(revision_id.rsplit("-r", 1)[-1])
    _assert(proposal["revision_id"] == revision_id, f"{evaluation_id} request revision mismatch")
    _assert(
        proposal["revision_no"] == revision_no, f"{evaluation_id} proposal revision_no mismatch"
    )
    _assert(
        proposal["path"] == f"targets/{revision_id}.md",
        f"{evaluation_id} proposal path mismatch",
    )
    snapshot_path = _require_file(
        run_dir / "targets" / f"{revision_id}.md", f"targets/{revision_id}.md"
    )
    snapshot_text = snapshot_path.read_text(encoding="utf-8")
    snapshot_hash = evaluation.content_hash(snapshot_text)
    _assert(
        proposal["content_hash"] == snapshot_hash,
        f"{evaluation_id} proposal hash mismatch: {proposal['content_hash']} != {snapshot_hash}",
    )
    _assert(
        _norm(proposal["full_text"]) == _norm(snapshot_text),
        f"{evaluation_id} request proposal.full_text differs from frozen snapshot",
    )
    goal_path = _require_file(run_dir / "targets" / "goal.json", "targets/goal.json")
    goal = _read_json(goal_path)
    evaluation.validate_record("goal_snapshot", goal)
    goal_ref = {
        "goal_id": goal["goal_id"],
        "version": evaluation.version_of(goal),
        "content_hash": evaluation.canonical_hash(goal),
        "path": "targets/goal.json",
    }
    _assert(request["goal_ref"] == goal_ref, f"{evaluation_id} request goal_ref mismatch")
    _assert(request["goal_snapshot"] == goal, f"{evaluation_id} request goal_snapshot mismatch")
    input_snapshot = _read_json(
        _require_file(eval_dir / "input-snapshot.json", f"{evaluation_id}/input-snapshot.json")
    )
    evaluation.validate_record("input_snapshot", input_snapshot)
    _assert(
        input_snapshot["request_hash"] == evaluation.canonical_hash(request),
        f"{evaluation_id} input-snapshot request_hash mismatch",
    )
    _assert(input_snapshot["goal_hash"] == goal_ref["content_hash"], "input goal_hash mismatch")
    _assert(input_snapshot["plan_hash"] == plan_hash, "input plan_hash mismatch")
    _assert(input_snapshot["proposal_revision_id"] == revision_id, "input revision mismatch")
    _assert(input_snapshot["proposal_hash"] == snapshot_hash, "input proposal hash mismatch")
    prior_findings = request.get("prior_blocking_findings") or []
    _assert(
        input_snapshot["prior_findings_hash"] == evaluation.canonical_hash(prior_findings),
        f"{evaluation_id} input prior_findings_hash mismatch",
    )
    author_response = request.get("author_response")
    expected_author_hash = (
        evaluation.canonical_hash(author_response) if author_response is not None else None
    )
    _assert(
        input_snapshot["author_response_hash"] == expected_author_hash,
        f"{evaluation_id} input author_response_hash mismatch",
    )
    body_without_input_hash = {
        key: value for key, value in input_snapshot.items() if key != "input_hash"
    }
    _assert(
        input_snapshot["input_hash"] == evaluation.canonical_hash(body_without_input_hash),
        f"{evaluation_id} input_hash mismatch",
    )
    for prior in prior_findings:
        evaluation.validate_record("finding", prior)
    reviews: dict[str, dict[str, Any]] = {}
    for seat in SEATS:
        review_path = _require_file(
            eval_dir / "reviews" / f"{seat}.json", f"{evaluation_id}/reviews/{seat}.json"
        )
        review = _read_json(review_path)
        evaluation.validate_record("review", review)
        evaluation.validate_review_against_request(review, request, prior_findings)
        _assert(
            review["review_id"] == f"{evaluation_id}/{seat}/R{request['round_no']}", "bad review_id"
        )
        _assert(review["seat"] == seat, "review seat mismatch")
        _assert(
            review["target"]
            == {
                "proposal_revision_id": revision_id,
                "content_hash": snapshot_hash,
            },
            f"{evaluation_id}/{seat} review target mismatch",
        )
        _assert(
            review["plan_ref"] == {"plan_id": "evalplan-0001", "content_hash": plan_hash},
            f"{evaluation_id}/{seat} review plan_ref mismatch",
        )
        reviews[seat] = review
    decision = _read_json(
        _require_file(eval_dir / "decision.json", f"{evaluation_id}/decision.json")
    )
    evaluation.validate_record("decision", decision)
    _assert(
        decision["decision_id"] == f"evaldec-{evaluation_id.split('-')[1]}", "decision id mismatch"
    )
    _assert(decision["outcome"] == outcome, f"{evaluation_id} outcome={decision['outcome']!r}")
    _assert(decision["rule_id"] == rule_id, f"{evaluation_id} rule_id={decision['rule_id']!r}")
    _assert(
        decision["reason_codes"] == [reason_code],
        f"{evaluation_id} reason_codes={decision['reason_codes']!r}",
    )
    _assert(
        decision["target"] == {"proposal_revision_id": revision_id, "content_hash": snapshot_hash},
        f"{evaluation_id} decision target mismatch",
    )
    _assert(
        decision["budget"]
        == {
            "max_revisions": max_revisions,
            "revisions_used": revisions_used,
            "revisions_remaining": max(0, max_revisions - revisions_used),
        },
        f"{evaluation_id} decision budget mismatch: {decision['budget']!r}",
    )
    report_path = _require_file(eval_dir / "evaluation.md", f"{evaluation_id}/evaluation.md")
    report_text = report_path.read_text(encoding="utf-8")
    _check_report_template(report_text, evaluation_id, outcome)
    if require_report_render_match:
        rendered = evaluation.render_evaluation_report(
            request, [reviews[seat] for seat in SEATS], decision
        )
        _assert(
            report_text == rendered,
            f"{evaluation_id} evaluation.md differs from render_evaluation_report output",
        )
    if outcome == "revise":
        revreq = _read_json(
            _require_file(
                eval_dir / "revision-request.json", f"{evaluation_id}/revision-request.json"
            )
        )
        evaluation.validate_record("revision_request", revreq)
        _assert(
            [item["finding_id"] for item in revreq["items"]]
            == decision["open_blocking_finding_ids"],
            f"{evaluation_id} revision-request items do not match decision open ids",
        )
    else:
        _assert(
            not (eval_dir / "revision-request.json").exists(),
            f"{evaluation_id} unexpected revision-request.json for outcome {outcome}",
        )
    return {
        "eval_dir": eval_dir,
        "plan": plan,
        "request": request,
        "input_snapshot": input_snapshot,
        "reviews": reviews,
        "decision": decision,
        "report": report_text,
        "snapshot_text": snapshot_text,
        "snapshot_hash": snapshot_hash,
    }


def _check_incomplete_round_inputs(
    run_dir: Path,
    evaluation_id: str,
    *,
    revision_id: str,
    revisions_used: int,
    max_revisions: int = 2,
    prior_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Validate plan/request/input-snapshot for a round that never decided."""
    eval_dir = run_dir / "evaluations" / evaluation_id
    plan = _read_json(_require_file(eval_dir / "plan.json", f"{evaluation_id}/plan.json"))
    evaluation.validate_record("evaluation_plan", plan)
    _assert(plan == evaluation.default_evaluation_plan(max_revisions), "plan differs from default")
    plan_hash = evaluation.canonical_hash(plan)
    request = _read_json(_require_file(eval_dir / "request.json", f"{evaluation_id}/request.json"))
    evaluation.validate_record("evaluation_request", request)
    _assert(request["evaluation_id"] == evaluation_id, "incomplete round eval id mismatch")
    _assert(
        request["round_no"] == int(evaluation_id.split("-")[1]),
        "incomplete round round_no mismatch",
    )
    _assert(request["revisions_used"] == revisions_used, "incomplete round revisions_used mismatch")
    _assert(request["plan_ref"]["content_hash"] == plan_hash, "incomplete round plan_ref hash")
    proposal = request["proposal"]
    _assert(proposal["revision_id"] == revision_id, "incomplete round revision mismatch")
    revision_no = int(revision_id.rsplit("-r", 1)[-1])
    _assert(proposal["revision_no"] == revision_no, "incomplete round revision_no mismatch")
    snapshot_text = _require_file(
        run_dir / "targets" / f"{revision_id}.md", f"targets/{revision_id}.md"
    ).read_text(encoding="utf-8")
    snapshot_hash = evaluation.content_hash(snapshot_text)
    _assert(proposal["content_hash"] == snapshot_hash, "incomplete round proposal hash")
    _assert(_norm(proposal["full_text"]) == _norm(snapshot_text), "incomplete round full_text")
    goal = _read_json(_require_file(run_dir / "targets" / "goal.json", "targets/goal.json"))
    goal_ref = {
        "goal_id": goal["goal_id"],
        "version": evaluation.version_of(goal),
        "content_hash": evaluation.canonical_hash(goal),
        "path": "targets/goal.json",
    }
    _assert(request["goal_ref"] == goal_ref, "incomplete round goal_ref mismatch")
    prior_findings = request.get("prior_blocking_findings") or []
    for finding in prior_findings:
        evaluation.validate_record("finding", finding)
    if prior_ids is not None:
        _assert(
            [f["id"] for f in prior_findings] == prior_ids,
            f"incomplete round prior ids={[f['id'] for f in prior_findings]!r}, expected {prior_ids!r}",
        )
    author_response = request.get("author_response")
    if author_response is not None:
        evaluation.validate_record("author_response", author_response)
    input_snapshot = _read_json(
        _require_file(eval_dir / "input-snapshot.json", f"{evaluation_id}/input-snapshot.json")
    )
    evaluation.validate_record("input_snapshot", input_snapshot)
    _assert(
        input_snapshot["request_hash"] == evaluation.canonical_hash(request),
        "incomplete round request_hash mismatch",
    )
    _assert(input_snapshot["goal_hash"] == goal_ref["content_hash"], "incomplete round goal_hash")
    _assert(input_snapshot["plan_hash"] == plan_hash, "incomplete round plan_hash")
    _assert(input_snapshot["proposal_revision_id"] == revision_id, "incomplete round revision id")
    _assert(input_snapshot["proposal_hash"] == snapshot_hash, "incomplete round proposal hash")
    _assert(
        input_snapshot["prior_findings_hash"] == evaluation.canonical_hash(prior_findings),
        "incomplete round prior_findings_hash",
    )
    expected_author_hash = (
        evaluation.canonical_hash(author_response) if author_response is not None else None
    )
    _assert(
        input_snapshot["author_response_hash"] == expected_author_hash,
        "incomplete round author_response_hash",
    )
    body = {key: value for key, value in input_snapshot.items() if key != "input_hash"}
    _assert(
        input_snapshot["input_hash"] == evaluation.canonical_hash(body),
        "incomplete round input_hash",
    )
    return {
        "eval_dir": eval_dir,
        "request": request,
        "plan": plan,
        "snapshot_text": snapshot_text,
        "snapshot_hash": snapshot_hash,
        "goal_ref": goal_ref,
        "author_response": author_response,
    }


def _check_acceptance(
    run_dir: Path,
    *,
    acceptance_id: str,
    evaluation_id: str,
    decision_id: str,
    revision_id: str,
    goal_ref: Mapping[str, Any],
) -> dict[str, Any]:
    acceptance = _read_json(
        _require_file(
            run_dir / "acceptances" / f"{acceptance_id}.json", f"acceptances/{acceptance_id}.json"
        )
    )
    evaluation.validate_record("acceptance_record", acceptance)
    snapshot_text = (run_dir / "targets" / f"{revision_id}.md").read_text(encoding="utf-8")
    snapshot_hash = evaluation.content_hash(snapshot_text)
    _assert(acceptance["acceptance_id"] == acceptance_id, "acceptance id mismatch")
    _assert(acceptance["evaluation_id"] == evaluation_id, "acceptance evaluation_id mismatch")
    _assert(acceptance["decision_id"] == decision_id, "acceptance decision_id mismatch")
    _assert(acceptance["acceptance_kind"] == "auto", "acceptance kind is not auto")
    _assert(acceptance["human_decision_id"] is None, "auto acceptance human_decision_id not null")
    _assert(acceptance["waived_blocking_findings"] == [], "auto acceptance has waivers")
    _assert(acceptance["conditions"] == [], "auto acceptance has conditions")
    _assert(acceptance["proposal_revision_id"] == revision_id, "acceptance revision mismatch")
    _assert(acceptance["proposal_hash"] == snapshot_hash, "acceptance proposal_hash mismatch")
    _assert(
        acceptance["proposal_path"] == f"targets/{revision_id}.md",
        "acceptance proposal_path mismatch",
    )
    _assert(acceptance["goal_ref"] == dict(goal_ref), "acceptance goal_ref mismatch")
    _assert(isinstance(acceptance["accepted_at"], str) and acceptance["accepted_at"], "accepted_at")
    return acceptance


def _check_manifest(
    run_dir: Path, *, max_revisions: int = 2, sealed: bool = True
) -> dict[str, Any]:
    manifest = _read_json(_require_file(run_dir / "manifest.json", "manifest.json"))
    meta = manifest.get("evaluation")
    _assert(isinstance(meta, dict), f"manifest.evaluation missing: {meta!r}")
    _assert(meta.get("cycle_id") == "ecycle-0001", f"manifest cycle_id={meta.get('cycle_id')!r}")
    _assert(
        meta.get("policy_version") == "se-evaluation-policy-v1",
        f"manifest policy_version={meta.get('policy_version')!r}",
    )
    _assert(
        meta.get("template_version") == "se.evaluation.report.v1",
        f"manifest template_version={meta.get('template_version')!r}",
    )
    _assert(
        meta.get("checklist_version") == "se-evaluation-checks-v1",
        f"manifest checklist_version={meta.get('checklist_version')!r}",
    )
    _assert(
        meta.get("max_revisions") == max_revisions,
        f"manifest max_revisions={meta.get('max_revisions')!r}",
    )
    if sealed:
        _assert(
            isinstance(manifest.get("sealed_at"), str) and manifest["sealed_at"].strip(),
            f"manifest.sealed_at not sealed: {manifest.get('sealed_at')!r}",
        )
    else:
        _assert(manifest.get("sealed_at") is None, "manifest unexpectedly sealed")
    return manifest


def _check_state_evaluation(state: Mapping[str, Any], *, expected: Mapping[str, Any]) -> None:
    ev = state.get("evaluation")
    _assert(isinstance(ev, dict), f"state.evaluation missing: {ev!r}")
    required = {
        "cycle_id",
        "status",
        "current_round",
        "current_evaluation_id",
        "current_proposal_revision_id",
        "current_proposal_hash",
        "revisions_used",
        "max_revisions",
        "last_decision_id",
        "current_acceptance_id",
        "waiting_human",
        "human_decision_ids",
        "budget_adjustments",
    }
    _assert(required <= set(ev), f"state.evaluation missing keys: {sorted(required - set(ev))}")
    _assert(ev["cycle_id"] == "ecycle-0001", "state.evaluation cycle_id mismatch")
    for key, value in expected.items():
        _assert(ev.get(key) == value, f"state.evaluation.{key}={ev.get(key)!r}, expected {value!r}")


def _check_common_events(
    events: list[dict[str, Any]], run_dir: Path, *, completed: bool = True
) -> dict[str, list[dict[str, Any]]]:
    _assert(events, "events.jsonl is empty")
    previous_seq = 0
    by_name: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        _assert(event.get("run_id") == run_dir.name, f"event run_id mismatch: {event!r}")
        _assert(
            isinstance(event.get("seq"), int) and event["seq"] >= previous_seq,
            "event seq regressed",
        )
        previous_seq = event["seq"]
        _assert(isinstance(event.get("ts"), str) and event["ts"], "event ts missing")
        _assert(isinstance(event.get("event"), str) and event["event"], "event name missing")
        by_name.setdefault(event["event"], []).append(event)
    _assert(by_name.get("run_started"), "missing run_started")
    _assert(by_name.get("template_frozen"), "missing template_frozen")
    names = [event["event"] for event in events]
    if completed:
        _assert(
            names[-1] == "run_completed", f"last event is {names[-1]!r}, expected run_completed"
        )
        completed_event = by_name["run_completed"][0]
        _assert(completed_event.get("sealed") is True, "run_completed.sealed is not true")
        manifest = _check_manifest(run_dir)
        _assert(
            completed_event.get("completed_at") == manifest["sealed_at"],
            "run_completed.completed_at != manifest.sealed_at",
        )
        _assert(
            names.count("run_completed") == 1,
            "run_completed appears more than once",
        )
    else:
        _assert("run_completed" not in by_name, "unexpected run_completed in unsealed run")
    return by_name


def _check_evaluation_events(
    by_name: Mapping[str, list[dict[str, Any]]],
    *,
    rounds: list[dict[str, Any]],
    acceptance: Mapping[str, Any] | None,
    author_revisions: list[dict[str, Any]] | None = None,
) -> None:
    _assert(
        len(by_name.get("goal_snapshot_frozen", [])) == 1, "expected 1 goal_snapshot_frozen event"
    )
    round_started = by_name.get("evaluation_round_started", [])
    _assert(
        len(round_started) == len(rounds),
        f"evaluation_round_started count={len(round_started)}, expected {len(rounds)}",
    )
    for event, info in zip(round_started, rounds):
        _assert(
            event.get("evaluation_id") == info["evaluation_id"], "round_started eval id mismatch"
        )
        _assert(event.get("cycle_id") == "ecycle-0001", "round_started cycle mismatch")
        _assert(event.get("round_no") == info["round_no"], "round_started round mismatch")
        _assert(
            event.get("proposal_revision_id") == info["revision_id"],
            "round_started revision mismatch",
        )
        _assert(
            event.get("proposal_hash") == info["proposal_hash"],
            "round_started proposal_hash mismatch",
        )
    review_events = by_name.get("evaluation_review_completed", [])
    _assert(
        len(review_events) == 3 * len(rounds),
        f"evaluation_review_completed count={len(review_events)}, expected {3 * len(rounds)}",
    )
    seen_seats = sorted((e["evaluation_id"], e["seat"]) for e in review_events)
    expected_seats = sorted((info["evaluation_id"], seat) for info in rounds for seat in SEATS)
    _assert(seen_seats == expected_seats, f"review events seats mismatch: {seen_seats!r}")
    for event in review_events:
        _assert(
            event.get("review_id")
            == f"{event['evaluation_id']}/{event['seat']}/R{event['round_no']}",
            "review event review_id mismatch",
        )
        _assert(
            isinstance(event.get("review_hash"), str)
            and event["review_hash"].startswith("sha256:"),
            f"review event lacks review_hash: {event!r}",
        )
    decision_events = by_name.get("evaluation_decision_recorded", [])
    _assert(
        len(decision_events) == len(rounds),
        f"evaluation_decision_recorded count={len(decision_events)}",
    )
    for event, info in zip(decision_events, rounds):
        _assert(
            event.get("evaluation_id") == info["evaluation_id"], "decision event eval id mismatch"
        )
        _assert(event.get("outcome") == info["outcome"], "decision event outcome mismatch")
        _assert(event.get("rule_id") == info["rule_id"], "decision event rule_id mismatch")
        _assert(event.get("decision_id") == info["decision_id"], "decision event id mismatch")
        _assert(
            event.get("reason_codes") == [info["reason_code"]],
            "decision event reason_codes mismatch",
        )
    if author_revisions:
        revised = by_name.get("evaluation_author_revised", [])
        _assert(
            len(revised) == len(author_revisions),
            f"evaluation_author_revised count={len(revised)}, expected {len(author_revisions)}",
        )
        for event, info in zip(revised, author_revisions):
            _assert(event.get("proposal_revision_id") == info["revision_id"], "author_revised rev")
            _assert(event.get("proposal_hash") == info["proposal_hash"], "author_revised hash")
            _assert(event.get("parent_revision_id") == info["parent_revision_id"], "author parent")
    else:
        _assert(
            not by_name.get("evaluation_author_revised"),
            "unexpected evaluation_author_revised event",
        )
    acceptance_events = by_name.get("evaluation_acceptance_recorded", [])
    if acceptance is not None:
        _assert(len(acceptance_events) == 1, "expected 1 evaluation_acceptance_recorded")
        event = acceptance_events[0]
        _assert(event.get("acceptance_id") == acceptance["acceptance_id"], "accept event id")
        _assert(event.get("evaluation_id") == acceptance["evaluation_id"], "accept event eval iff")
        _assert(event.get("decision_id") == acceptance["decision_id"], "accept event decision")
        _assert(
            event.get("proposal_revision_id") == acceptance["proposal_revision_id"], "accept rev"
        )
        _assert(event.get("proposal_hash") == acceptance["proposal_hash"], "accept hash")
        _assert(event.get("acceptance_kind") == acceptance["acceptance_kind"], "accept kind")
    else:
        _assert(not acceptance_events, "unexpected evaluation_acceptance_recorded event")


def _check_p_evaluation_derived_events(
    events: list[dict[str, Any]],
    state: Mapping[str, Any],
    *,
    attempt_outcomes: list[str],
    ticket_outcomes: list[str],
) -> list[dict[str, Any]]:
    """Every ticket dispatch plus one outer attempt event per P-EVALUATION attempt."""
    derived = [
        event
        for event in events
        if event.get("event") == "outcome_derived" and event.get("task_id") == "P-EVALUATION"
    ]
    eval_tickets = _tickets_for(state, "P-EVALUATION")
    _assert(
        len(eval_tickets) == len(ticket_outcomes),
        f"P-EVALUATION ticket count={len(eval_tickets)}, expected {len(ticket_outcomes)}",
    )
    eval_task = _task(state, "P-EVALUATION")
    attempts = eval_task.get("attempts") or []
    _assert(
        [attempt.get("outcome") for attempt in attempts] == attempt_outcomes,
        f"P-EVALUATION task attempt outcomes={[a.get('outcome') for a in attempts]!r}, "
        f"expected {attempt_outcomes!r}",
    )
    _assert(
        len(derived) == len(ticket_outcomes) + len(attempt_outcomes),
        f"P-EVALUATION outcome_derived count={len(derived)}, expected "
        f"{len(ticket_outcomes)} ticket + {len(attempt_outcomes)} outer attempt events",
    )
    actual = [event.get("outcome") for event in derived]
    expected = [*ticket_outcomes, *attempt_outcomes]
    _assert(
        sorted(actual) == sorted(expected),
        f"P-EVALUATION outcome_derived outcomes={actual!r}, expected {expected!r}",
    )
    return derived


# ---------------------------------------------------------------------------
# Graph / state / scenario helpers
# ---------------------------------------------------------------------------


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    task = next((item for item in state.get("tasks") or [] if item.get("id") == task_id), None)
    _assert(task is not None, f"state.tasks missing {task_id}")
    return dict(task)


def _tickets_for(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    return [dict(item) for item in state.get("tickets") or [] if item.get("task_id") == task_id]


def _check_top_level_layout(run_dir: Path) -> None:
    allowed = {
        "manifest.json",
        "state.json",
        "events.jsonl",
        "graph.json",
        "layout.json",
        "artifacts",
        "logs",
        "quarantine",
        "control",
        "project",
        "targets",
        "evaluations",
        "acceptances",
    }
    actual = {item.name for item in run_dir.iterdir()}
    extras = actual - allowed
    _assert(not extras, f"unexpected top-level run entries: {sorted(extras)}")


def _check_graph(run_dir: Path) -> dict[str, Any]:
    graph = _read_json(_require_file(run_dir / "graph.json", "graph.json"))
    workflow = graph.get("workflow")
    _assert(isinstance(workflow, dict), "graph.workflow missing")
    for key in ("nodes", "edges", "playbooks"):
        _assert(key in workflow, f"graph.workflow missing {key}")
    nodes, edges, playbooks = workflow["nodes"], workflow["edges"], workflow["playbooks"]
    ids = [node.get("id") for node in nodes]
    _assert(len(ids) == len(set(ids)), "graph node ids are not unique")
    _assert(
        len(nodes) == 38 and len(edges) == 47,
        f"graph node/edge count {len(nodes)}/{len(edges)} != 38/47",
    )
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in ids}
    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        _assert(src in adjacency and dst in adjacency and src != dst, f"bad graph edge: {edge!r}")
        adjacency[src].append(dst)
    indegree = {node_id: 0 for node_id in ids}
    for src in ids:
        for dst in adjacency[src]:
            indegree[dst] += 1
    queue = [node_id for node_id in ids if indegree[node_id] == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    _assert(visited == len(ids), "graph is not acyclic")
    by_id = {node["id"]: node for node in nodes}
    eval_node = by_id.get("N_evaluation")
    _assert(
        eval_node is not None
        and eval_node.get("type") == "evaluation"
        and eval_node.get("label") == "Evaluation",
        f"N_evaluation node mismatch: {eval_node!r}",
    )
    _assert(
        playbooks.get("evaluation.v1")
        == {
            "entry": "N_evaluation",
            "retry_entry": "N_evaluation",
            "nodes": ["N_evaluation", "N_evaluation_verify"],
        },
        f"evaluation.v1 playbook mismatch: {playbooks.get('evaluation.v1')!r}",
    )
    goal_pb = playbooks.get("doc-goal.v1")
    _assert(isinstance(goal_pb, dict), "missing doc-goal.v1 playbook")
    _assert(
        set(goal_pb.get("nodes") or []) == {"N_goal_verify", "N_goal_execute", "N_goal_audit"},
        f"doc-goal.v1 nodes mismatch: {goal_pb!r}",
    )
    _assert(
        by_id.get("N_goal_verify", {}).get("type") == "verify"
        and by_id.get("N_goal_audit", {}).get("type") == "verify",
        "doc-goal verify nodes mismatch",
    )
    goal_exec = by_id.get("N_goal_execute", {})
    _assert(
        goal_exec.get("type") == "execute"
        and goal_exec.get("role") == "pm"
        and goal_exec.get("ticket_kind") == "doc"
        and goal_exec.get("label") == "Goal",
        f"N_goal_execute node mismatch: {goal_exec!r}",
    )
    edge_pairs = {(edge["from"], edge["to"]) for edge in edges}
    for chain in (
        ("N_start", "N_goal_verify"),
        ("N_goal_verify", "N_goal_execute"),
        ("N_goal_execute", "N_goal_audit"),
        ("N_goal_audit", "N_end"),
        ("N_start", "N_evaluation"),
        ("N_evaluation", "N_evaluation_verify"),
        ("N_evaluation_verify", "N_end"),
        ("N_start", "N_discussion"),
        ("N_discussion", "N_discussion_verify"),
        ("N_discussion_verify", "N_end"),
    ):
        _assert(chain in edge_pairs, f"graph missing edge {chain!r}")
    for name in (
        "discussion.v1",
        "doc-proposal.v1",
        "doc-requirement.v1",
        "task-plan.v1",
        "coding.v1",
    ):
        _assert(name in playbooks, f"graph playbooks missing {name}")
    planning = [task for task in graph.get("tasks", []) if task.get("phase") == "planning"]
    _assert(
        [task.get("id") for task in planning] == PLANNING_IDS,
        f"planning task ids={[t.get('id') for t in planning]!r}, expected {PLANNING_IDS}",
    )
    for task in planning:
        task_id = task["id"]
        _assert(
            list(task.get("deps") or []) == PLANNING_DEPS[task_id],
            f"{task_id} deps={task.get('deps')!r}, expected {PLANNING_DEPS[task_id]!r}",
        )
        expected_playbook = {
            "P-DISCUSSION": "discussion.v1",
            "P-GOAL": "doc-goal.v1",
            "P-PROPOSAL": "doc-proposal.v1",
            "P-EVALUATION": "evaluation.v1",
            "P-REQUIREMENT": "doc-requirement.v1",
            "P-SPEC": "doc-spec.v1",
            "P-DESIGN": "doc-design.v1",
            "P-TEST": "doc-test.v1",
            "P-TASK": "task-plan.v1",
        }[task_id]
        _assert(task.get("playbook") == expected_playbook, f"{task_id} playbook mismatch")
        expected_kind = "discussion" if task_id == "P-DISCUSSION" else "doc"
        _assert(task.get("kind") == expected_kind, f"{task_id} kind mismatch")
    return graph


def _check_frozen_artifacts(run_dir: Path) -> dict[str, str]:
    artifacts_dir = run_dir / "artifacts"
    names = (
        "discussion.md",
        "proposal.md",
        "requirement.md",
        "spec.md",
        "design.md",
        "test.md",
        "task.md",
    )
    texts: dict[str, str] = {}
    for name in names:
        path = _require_file(artifacts_dir / name, f"artifacts/{name}")
        text = path.read_text(encoding="utf-8")
        _assert("doc_status: frozen" in text, f"artifacts/{name} not frozen")
        texts[name] = text
    return texts


def _default_offline_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-default-") as tmp:
        work = Path(tmp)
        cli = work / "fake_cli.py"
        cli.write_text(FAKE_CLI, encoding="utf-8")
        _write_config(work, base_url=None, cli=cli, max_revisions=2)
        rc, stdout, stderr = _run_cli(
            work, "45 default offline evaluation gate", _base_env(provider=False)
        )
        _assert(
            rc == 0,
            f"default offline se run rc={rc}; stderr tail={stderr.strip()[-600:]!r}",
        )
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        run_id = lines[-1] if lines else ""
        run_dir = work / "runs" / run_id
        _assert(bool(run_id) and run_dir.is_dir(), f"default run dir missing: {run_dir}")
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "completed", f"default state status={state.get('status')!r}")
        manifest = _check_manifest(run_dir, sealed=True)
        tasks = state.get("tasks") or []
        _assert(
            [task.get("id") for task in tasks] == [*PLANNING_IDS, "T1.1"],
            f"default state tasks={[t.get('id') for t in tasks]!r}",
        )
        _assert(all(task.get("status") == "DONE" for task in tasks), "default tasks not all DONE")
        for task_id in ("P-GOAL", "P-PROPOSAL", "P-EVALUATION", "P-REQUIREMENT"):
            _assert(_task(state, task_id)["status"] == "DONE", f"default {task_id} not DONE")
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("evaluation_acceptance_id") == "acceptance-0001",
            f"P-EVALUATION marker acceptance={eval_task.get('evaluation_acceptance_id')!r}",
        )
        _assert(
            not eval_task.get("evaluation_waiting"),
            f"P-EVALUATION unexpected waiting marker: {eval_task.get('evaluation_waiting')!r}",
        )
        _assert(
            eval_task.get("evaluation_terminated") in (False, None),
            "P-EVALUATION terminated marker set in completed run",
        )
        _assert(
            [attempt.get("outcome") for attempt in eval_task.get("attempts") or []] == ["PASS"],
            f"P-EVALUATION attempts={eval_task.get('attempts')!r}",
        )
        goal, goal_ref = _check_goal(run_dir)
        _assert(
            goal["confirmed_goals"] and goal["constraints"] and goal["decision_criteria"],
            "default goal anchors incomplete",
        )
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=["goal.json", "proposal-0001-r1.md"],
            expected_acceptances=["acceptance-0001.json"],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="pass",
            rule_id="R4",
            reason_code="PASS_NO_OPEN_BLOCKING",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        acceptance = _check_acceptance(
            run_dir,
            acceptance_id="acceptance-0001",
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            revision_id="proposal-0001-r1",
            goal_ref=goal_ref,
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "accepted",
                "current_round": 1,
                "current_evaluation_id": "eval-0001",
                "current_proposal_revision_id": "proposal-0001-r1",
                "current_proposal_hash": round1["snapshot_hash"],
                "revisions_used": 0,
                "max_revisions": 2,
                "last_decision_id": "evaldec-0001",
                "current_acceptance_id": "acceptance-0001",
                "waiting_human": None,
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        artifacts = _check_frozen_artifacts(run_dir)
        _assert(
            _body(artifacts["proposal.md"]) == _body(round1["snapshot_text"]),
            "artifacts/proposal.md body differs from frozen r1 snapshot",
        )
        req_tickets = _tickets_for(state, "P-REQUIREMENT")
        _assert(len(req_tickets) == 1, f"P-REQUIREMENT ticket count={len(req_tickets)}")
        req_ticket = req_tickets[0]
        _assert(req_ticket.get("status") == "DONE", "P-REQUIREMENT ticket not DONE")
        req_prompt = _norm(str(req_ticket.get("prompt") or ""))
        _assert(
            "acceptance-0001" in req_prompt
            and "proposal-0001-r1" in req_prompt
            and round1["snapshot_hash"] in req_prompt
            and _prompt_has_acceptance_json(req_prompt),
            "P-REQUIREMENT ticket prompt lacks accepted version/acceptance JSON",
        )
        _assert(
            _prompt_has_text(req_prompt, round1["snapshot_text"]),
            "P-REQUIREMENT prompt lacks frozen accepted proposal snapshot text",
        )
        goal_tickets = _tickets_for(state, "P-GOAL")
        _assert(len(goal_tickets) == 1, f"P-GOAL ticket count={len(goal_tickets)}")
        _assert(
            goal_tickets[0].get("node_id") == "N_goal_execute"
            and goal_tickets[0].get("role") == "pm",
            f"P-GOAL ticket shape mismatch: {goal_tickets[0]!r}",
        )
        _check_goal_ticket_evidence(state, "A")
        events = _read_events(run_dir)
        by_name = _check_common_events(events, run_dir, completed=True)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "pass",
                    "rule_id": "R4",
                    "reason_code": "PASS_NO_OPEN_BLOCKING",
                    "decision_id": "evaldec-0001",
                }
            ],
            acceptance=acceptance,
            author_revisions=None,
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["PASS"],
            ticket_outcomes=["PASS", "PASS", "PASS"],
        )
        frozen_event = by_name["goal_snapshot_frozen"][0]
        _assert(frozen_event.get("goal_id") == goal_ref["goal_id"], "goal event goal_id")
        _assert(frozen_event.get("version") == goal_ref["version"], "goal event version")
        _assert(frozen_event.get("content_hash") == goal_ref["content_hash"], "goal event hash")
        _assert(frozen_event.get("path") == "targets/goal.json", "goal event path")
        _assert(
            manifest["sealed_at"] and events[-1]["event"] == "run_completed",
            "default run not sealed cleanly",
        )
        return f"default=ok tasks={len(tasks)} eval=pass acceptance=0001"


def _run_provider_scenario(
    work: Path,
    *,
    mode: str,
    idea: str,
    max_revisions: int = 2,
    via_driver: bool = False,
) -> tuple[OfflineProvider, Path, str, str]:
    cli = work / "fake_cli.py"
    cli.write_text(FAKE_CLI, encoding="utf-8")
    provider = OfflineProvider(mode, work_dir=work)
    with ProviderServer(provider) as server:
        _write_config(
            work,
            base_url=server.base_url,
            cli=cli,
            max_revisions=max_revisions,
        )
        env = _base_env(provider=True)
        if via_driver:
            rc, stdout, stderr = _run_se_driver(work, idea, env)
        else:
            rc, stdout, stderr = _run_cli(work, idea, env)
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    run_id = lines[-1] if lines else ""
    run_dir = work / "runs" / run_id if run_id else work / "runs" / "__missing__"
    _assert(
        rc == 0,
        f"{mode} run rc={rc}; stdout tail={stdout.strip()[-300:]!r}; "
        f"stderr tail={stderr.strip()[-700:]!r}; provider_errors={provider.errors!r}",
    )
    _assert(not provider.errors, f"{mode} provider errors: {provider.errors!r}")
    _assert(
        bool(run_id) and run_dir.is_dir(), f"{mode} run dir missing: {run_dir}; stdout={stdout!r}"
    )
    return provider, run_dir, stdout, stderr


def _check_ticket_sequence(
    state: Mapping[str, Any], expected_task_ids: list[str]
) -> list[dict[str, Any]]:
    tickets = [dict(item) for item in state.get("tickets") or []]
    _assert(
        [ticket.get("task_id") for ticket in tickets] == expected_task_ids,
        f"ticket task ids={[t.get('task_id') for t in tickets]!r}, expected {expected_task_ids!r}",
    )
    return tickets


def _pass_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-pass-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work, mode="pass", idea="45 pass evaluation gate"
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "completed", f"B1 status={state.get('status')!r}")
        manifest = _check_manifest(run_dir, sealed=True)
        tasks = state.get("tasks") or []
        _assert(
            [task.get("id") for task in tasks] == [*PLANNING_IDS, "T1.1"],
            f"B1 tasks={[t.get('id') for t in tasks]!r}",
        )
        _assert(all(task.get("status") == "DONE" for task in tasks), "B1 tasks not all DONE")
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "DONE"
            and eval_task.get("evaluation_acceptance_id") == "acceptance-0001"
            and not eval_task.get("evaluation_waiting"),
            f"B1 P-EVALUATION task shape mismatch: {eval_task!r}",
        )
        _assert(
            [attempt.get("outcome") for attempt in eval_task.get("attempts") or []] == ["PASS"],
            f"B1 P-EVALUATION attempts={eval_task.get('attempts')!r}",
        )
        goal, goal_ref = _check_goal(run_dir)
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=["goal.json", "proposal-0001-r1.md"],
            expected_acceptances=["acceptance-0001.json"],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="pass",
            rule_id="R4",
            reason_code="PASS_NO_OPEN_BLOCKING",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        acceptance = _check_acceptance(
            run_dir,
            acceptance_id="acceptance-0001",
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            revision_id="proposal-0001-r1",
            goal_ref=goal_ref,
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "accepted",
                "current_round": 1,
                "current_evaluation_id": "eval-0001",
                "current_proposal_revision_id": "proposal-0001-r1",
                "current_proposal_hash": round1["snapshot_hash"],
                "revisions_used": 0,
                "max_revisions": 2,
                "last_decision_id": "evaldec-0001",
                "current_acceptance_id": "acceptance-0001",
                "waiting_human": None,
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        artifacts = _check_frozen_artifacts(run_dir)
        _assert(
            _body(artifacts["proposal.md"]) == _body(round1["snapshot_text"]),
            "B1 artifacts/proposal.md body differs from r1 snapshot",
        )
        # Provider call shape and ordering.
        _assert(len(provider.goal_requests) == 1, f"B1 goal calls={len(provider.goal_requests)}")
        goal_req = provider.goal_requests[0]
        goal_combined = f"{goal_req['system']}\n{goal_req['user']}"
        for token in (
            "goal.json",
            "goal-0001",
            "G-01",
            "CON-01",
            "DC-01",
            "AE-01",
            "se.evaluation.goal.v1",
        ):
            _assert(token in goal_combined, f"B1 P-GOAL request lacks {token!r}")
        goal_schema = goal_req.get("schema") or {}
        for field in ("schema_version", "goal_id", "confirmed_goals", "decision_criteria"):
            _assert(field in (goal_schema.get("properties") or {}), f"B1 goal schema lacks {field}")
        _assert(
            len(provider.eval_requests) == 3, f"B1 evaluator calls={len(provider.eval_requests)}"
        )
        _assert(
            [req["seat"] for req in provider.eval_requests] == list(SEATS),
            f"B1 evaluator seat order={[r['seat'] for r in provider.eval_requests]!r}",
        )
        for req in provider.eval_requests:
            _assert(req["evaluation_id"] == "eval-0001", "B1 eval id mismatch")
            _assert(req["round_no"] == 1, "B1 eval round mismatch")
            _assert(req["revision_id"] == "proposal-0001-r1", "B1 eval revision mismatch")
            _assert(req["target_hash"] == round1["snapshot_hash"], "B1 eval target hash mismatch")
            _assert(
                req["system"].strip() and SEAT_MARKERS[req["seat"]] in req["system"],
                f"B1 evaluator {req['seat']} system lacks seat prompt",
            )
            for other in SEATS:
                if other != req["seat"]:
                    _assert(
                        SEAT_MARKERS[other] not in req["system"],
                        f"B1 evaluator {req['seat']} system leaks {other} seat prompt",
                    )
            schema_props = (req.get("schema") or {}).get("properties") or {}
            for field in (
                "review_id",
                "evaluation_id",
                "seat",
                "target",
                "plan_ref",
                "findings",
                "prior_finding_reviews",
            ):
                _assert(field in schema_props, f"B1 review schema lacks {field}")
            _assert(
                "PROPOSAL-R1-BODY-MARKER" in req["user"],
                f"B1 {req['seat']} prompt lacks full proposal text",
            )
            _assert(
                REQ_ADVISORY_MARKER not in req["user"] and REQ_ADVISORY_MARKER not in req["system"],
                "B1 advisory finding marker leaked into evaluator prompt",
            )
        requirement_req = next(
            req for req in provider.eval_requests if req["seat"] == "requirement"
        )
        _assert(
            any(
                f["severity"] == "advisory" and REQ_ADVISORY_MARKER in f["claim"]
                for f in requirement_req["findings"]
            ),
            "B1 requirement review did not carry advisory-only finding",
        )
        _assert(not provider.author_requests, "B1 unexpected author revision call")
        # Goal -> proposal -> evaluation -> acceptance -> requirement ordering.
        timeline_kinds = [
            (item["kind"], item.get("artifact"), item.get("seat")) for item in provider.timeline
        ]
        goal_idx = next(i for i, item in enumerate(timeline_kinds) if item[0] == "goal")
        proposal_idx = next(
            i for i, item in enumerate(timeline_kinds) if item == ("doc", "proposal.md", None)
        )
        eval_indices = [
            i for i, item in enumerate(timeline_kinds) if item[0] == "evaluation_review"
        ]
        req_idx = next(
            i for i, item in enumerate(timeline_kinds) if item == ("doc", "requirement.md", None)
        )
        _assert(
            goal_idx < proposal_idx < min(eval_indices), "B1 goal/proposal/eval call order wrong"
        )
        _assert(
            max(eval_indices) < req_idx, "B1 requirement dispatched before evaluation completed"
        )
        proposal_req = next(
            req for req in provider.doc_requests if req["artifact"] == "proposal.md"
        )
        proposal_text = f"{proposal_req['system']}\n{proposal_req['user']}"
        _assert(
            goal["goal_id"] in proposal_text
            and "DC-01" in proposal_text
            and (goal_ref["content_hash"] in proposal_text or goal_ref["version"] in proposal_text),
            "B1 P-PROPOSAL prompt lacks goal snapshot content/hash",
        )
        _assert(
            provider.requirement_acceptance_present is True,
            "B1 P-REQUIREMENT request occurred without AcceptanceRecord",
        )
        requirement_doc_reqs = [
            req for req in provider.doc_requests if req["artifact"] == "requirement.md"
        ]
        _assert(len(requirement_doc_reqs) == 1, "B1 expected one requirement request")
        req_prompt = _norm(str(requirement_doc_reqs[0]["user"]))
        _assert(
            "acceptance-0001" in req_prompt
            and "proposal-0001-r1" in req_prompt
            and round1["snapshot_hash"] in req_prompt
            and _prompt_has_acceptance_json(req_prompt),
            "B1 P-REQUIREMENT prompt lacks AcceptanceRecord/version/hash",
        )
        _assert(
            _prompt_has_text(req_prompt, round1["snapshot_text"]),
            "B1 P-REQUIREMENT prompt lacks accepted proposal snapshot text",
        )
        # Ticket sequence and evaluator ticket identities.
        expected_tickets = [
            "P-DISCUSSION",
            "P-DISCUSSION",
            "P-DISCUSSION",
            "P-GOAL",
            "P-PROPOSAL",
            "P-EVALUATION",
            "P-EVALUATION",
            "P-EVALUATION",
            "P-REQUIREMENT",
            "P-SPEC",
            "P-DESIGN",
            "P-TEST",
            "P-TASK",
            "T1.1",
            "T1.1",
        ]
        tickets = _check_ticket_sequence(state, expected_tickets)
        eval_tickets = _tickets_for(state, "P-EVALUATION")
        _assert(
            [ticket.get("id") for ticket in eval_tickets]
            == [f"P-EVALUATION-a1-eval-0001-{seat}-try1" for seat in SEATS],
            f"B1 eval ticket ids={[t.get('id') for t in eval_tickets]!r}",
        )
        _assert(
            all(
                ticket.get("role") == "evaluator"
                and ticket.get("node_id") == "N_evaluation"
                and ticket.get("status") == "DONE"
                for ticket in eval_tickets
            ),
            f"B1 eval ticket fields mismatch: {eval_tickets!r}",
        )
        _assert(
            all(ticket.get("status") == "DONE" for ticket in tickets),
            f"B1 non-DONE tickets: {[t.get('id') for t in tickets if t.get('status') != 'DONE']!r}",
        )
        events = _read_events(run_dir)
        by_name = _check_common_events(events, run_dir, completed=True)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "pass",
                    "rule_id": "R4",
                    "reason_code": "PASS_NO_OPEN_BLOCKING",
                    "decision_id": "evaldec-0001",
                }
            ],
            acceptance=acceptance,
            author_revisions=None,
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["PASS"],
            ticket_outcomes=["PASS", "PASS", "PASS"],
        )
        _assert(
            manifest.get("sealed_at") and events[-1]["event"] == "run_completed",
            "B1 run not sealed cleanly",
        )
        goal_ticket = _check_goal_ticket_evidence(state, "B1")
        goal_finished = [
            event
            for event in events
            if event.get("event") == "ticket_finished"
            and event.get("ticket") == goal_ticket.get("id")
        ]
        _assert(
            len(goal_finished) == 1
            and goal_finished[0].get("status") == "DONE"
            and not goal_finished[0].get("error"),
            f"B1 P-GOAL ticket_finished mismatch: {goal_finished!r}",
        )
        return "pass=ok(3 seats,no-leak,accept-before-requirement,goal-evidence)"


def _revise_pass_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-revise-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work, mode="revise_pass", idea="45 revise then pass", max_revisions=2
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "completed", f"B2 status={state.get('status')!r}")
        _check_manifest(run_dir, sealed=True)
        _check_goal(run_dir)
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002"],
            expected_targets=["goal.json", "proposal-0001-r1.md", "proposal-0001-r2.md"],
            expected_acceptances=["acceptance-0001.json"],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="revise",
            rule_id="R7",
            reason_code="REVISE_BLOCKING_FINDINGS",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        round2 = _check_round(
            run_dir,
            "eval-0002",
            outcome="pass",
            rule_id="R4",
            reason_code="PASS_NO_OPEN_BLOCKING",
            revision_id="proposal-0001-r2",
            revisions_used=1,
            max_revisions=2,
        )
        eval1_dir = round1["eval_dir"]
        revreq = _read_json(eval1_dir / "revision-request.json")
        author_response = _read_json(
            _require_file(eval1_dir / "author-response.json", "eval-0001/author-response.json")
        )
        evaluation.validate_record("revision_request", revreq)
        evaluation.validate_record("author_response", author_response)
        _assert(
            [item["finding_id"] for item in author_response["items"]]
            == [item["finding_id"] for item in revreq["items"]],
            "B2 author-response items do not cover revision-request items",
        )
        _assert(author_response["proposal_revision_id"] == "proposal-0001-r2", "B2 author rev id")
        _assert(author_response["evaluation_id"] == "eval-0001", "B2 author eval id")
        _assert(author_response["round_no"] == 1, "B2 author round_no")
        _assert(round2["request"]["prior_blocking_findings"], "B2 r2 request prior findings empty")
        _assert(
            [f["id"] for f in round2["request"]["prior_blocking_findings"]]
            == round1["decision"]["open_blocking_finding_ids"],
            "B2 r2 prior findings mismatch r1 open ids",
        )
        _assert(
            round2["request"]["author_response"] == author_response,
            "B2 r2 request author_response mismatch",
        )
        feasibility_review = round2["reviews"]["feasibility"]
        prior_entries = feasibility_review["prior_finding_reviews"]
        _assert(
            len(prior_entries) == 1
            and prior_entries[0]["finding_id"] == round1["decision"]["open_blocking_finding_ids"][0]
            and prior_entries[0]["resolution"] == "resolved",
            f"B2 r2 feasibility prior review mismatch: {prior_entries!r}",
        )
        decision_prior = round2["decision"]["prior_finding_results"]
        _assert(
            len(decision_prior) == 1
            and decision_prior[0]["finding_id"] == prior_entries[0]["finding_id"]
            and decision_prior[0]["resolution"] == "resolved"
            and decision_prior[0]["closed"] is True,
            f"B2 decision prior results mismatch: {decision_prior!r}",
        )
        goal_ref = {
            "goal_id": "goal-0001",
            "version": evaluation.version_of(_read_json(run_dir / "targets" / "goal.json")),
            "content_hash": evaluation.canonical_hash(
                _read_json(run_dir / "targets" / "goal.json")
            ),
            "path": "targets/goal.json",
        }
        acceptance = _check_acceptance(
            run_dir,
            acceptance_id="acceptance-0001",
            evaluation_id="eval-0002",
            decision_id="evaldec-0002",
            revision_id="proposal-0001-r2",
            goal_ref=goal_ref,
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "accepted",
                "current_round": 2,
                "current_evaluation_id": "eval-0002",
                "current_proposal_revision_id": "proposal-0001-r2",
                "current_proposal_hash": round2["snapshot_hash"],
                "revisions_used": 1,
                "max_revisions": 2,
                "last_decision_id": "evaldec-0002",
                "current_acceptance_id": "acceptance-0001",
                "waiting_human": None,
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "DONE"
            and eval_task.get("evaluation_acceptance_id") == "acceptance-0001",
            f"B2 P-EVALUATION task mismatch: {eval_task!r}",
        )
        artifacts = _check_frozen_artifacts(run_dir)
        _assert(
            _body(artifacts["proposal.md"]) == _body(round2["snapshot_text"]),
            "B2 artifacts/proposal.md body differs from r2 snapshot",
        )
        _assert("PROPOSAL-R2-BODY-MARKER" in artifacts["proposal.md"], "B2 proposal not updated")
        # Immutability of all r1 records captured before the author revision call.
        _assert(len(provider.author_snapshots) == 1, "B2 expected one author snapshot capture")
        label, captured = provider.author_snapshots[0]
        _assert(label == "proposal-0001-r2", f"B2 author snapshot label={label!r}")
        for required in (
            "targets/proposal-0001-r1.md",
            "evaluations/eval-0001/plan.json",
            "evaluations/eval-0001/request.json",
            "evaluations/eval-0001/input-snapshot.json",
            "evaluations/eval-0001/decision.json",
            "evaluations/eval-0001/revision-request.json",
            "evaluations/eval-0001/evaluation.md",
            "evaluations/eval-0001/reviews/requirement.json",
            "evaluations/eval-0001/reviews/feasibility.json",
            "evaluations/eval-0001/reviews/delivery.json",
        ):
            _assert(required in captured, f"B2 snapshot before author missing {required}")
        for rel, original in captured.items():
            current = (run_dir / rel).read_bytes()
            _assert(current == original, f"B2 frozen file mutated after author step: {rel}")
        # Author/evaluator call order and prompt assertions.
        filtered = [
            item
            for item in provider.timeline
            if item.get("kind") in {"evaluation_review", "author_revision"}
        ]
        _assert(
            [
                (item["kind"], item.get("seat"), item.get("round_no"), item.get("revision_id"))
                for item in filtered
            ]
            == [
                ("evaluation_review", "requirement", 1, "proposal-0001-r1"),
                ("evaluation_review", "feasibility", 1, "proposal-0001-r1"),
                ("evaluation_review", "delivery", 1, "proposal-0001-r1"),
                ("author_revision", None, None, None),
                ("evaluation_review", "requirement", 2, "proposal-0001-r2"),
                ("evaluation_review", "feasibility", 2, "proposal-0001-r2"),
                ("evaluation_review", "delivery", 2, "proposal-0001-r2"),
            ],
            f"B2 provider call order mismatch: {filtered!r}",
        )
        _assert(len(provider.eval_requests) == 6, "B2 evaluator call count != 6")
        _assert(len(provider.author_requests) == 1, "B2 author call count != 1")
        _assert(
            [req["seat"] for req in provider.eval_requests] == list(SEATS) * 2,
            "B2 evaluator seat sequence mismatch",
        )
        author_req = provider.author_requests[0]
        author_prompt = f"{author_req['system']}\n{author_req['user']}"
        _assert(
            "REVISE_BLOCKING_FINDINGS" in author_prompt
            or "revision-request" in author_prompt
            or "修改要求" in author_prompt,
            "B2 author prompt lacks revision request context",
        )
        _assert(
            "eval-0001/feasibility/F01" in author_prompt,
            "B2 author prompt lacks blocking finding id",
        )
        _assert(
            provider.requirement_acceptance_present is True,
            "B2 P-REQUIREMENT dispatched before acceptance existed",
        )
        requirement_doc_reqs = [
            req for req in provider.doc_requests if req["artifact"] == "requirement.md"
        ]
        _assert(len(requirement_doc_reqs) == 1, "B2 expected one requirement request")
        req_prompt = _norm(str(requirement_doc_reqs[0]["user"]))
        for token in (
            "acceptance-0001",
            "proposal-0001-r2",
            round2["snapshot_hash"],
            "PROPOSAL-R2-BODY-MARKER",
            "eval-0002",
        ):
            _assert(token in req_prompt, f"B2 P-REQUIREMENT prompt lacks {token!r}")
        _assert(
            _prompt_has_acceptance_json(req_prompt),
            "B2 P-REQUIREMENT prompt lacks AcceptanceRecord JSON",
        )
        _assert(
            _prompt_has_text(req_prompt, round2["snapshot_text"]),
            "B2 P-REQUIREMENT prompt lacks accepted r2 snapshot text",
        )
        events = _read_events(run_dir)
        by_name = _check_common_events(events, run_dir, completed=True)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "revise",
                    "rule_id": "R7",
                    "reason_code": "REVISE_BLOCKING_FINDINGS",
                    "decision_id": "evaldec-0001",
                },
                {
                    "evaluation_id": "eval-0002",
                    "round_no": 2,
                    "revision_id": "proposal-0001-r2",
                    "proposal_hash": round2["snapshot_hash"],
                    "outcome": "pass",
                    "rule_id": "R4",
                    "reason_code": "PASS_NO_OPEN_BLOCKING",
                    "decision_id": "evaldec-0002",
                },
            ],
            acceptance=acceptance,
            author_revisions=[
                {
                    "revision_id": "proposal-0001-r2",
                    "proposal_hash": round2["snapshot_hash"],
                    "parent_revision_id": "proposal-0001-r1",
                }
            ],
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["PASS"],
            ticket_outcomes=["PASS"] * 7,
        )
        revised_events = by_name.get("evaluation_author_revised", [])
        _assert(
            revised_events
            and revised_events[0].get("evaluation_id") == "eval-0001"
            and revised_events[0].get("round_no") == 1,
            f"B2 author revised event context mismatch: {revised_events!r}",
        )
        _assert(
            "REVISE_BLOCKING_FINDINGS" in round1["report"]
            and "FEAS-R1-BLOCKING-MARKER" in round1["report"],
            "B2 r1 report lacks revise/blocking details",
        )
        _assert(
            "PASS_NO_OPEN_BLOCKING" in round2["report"]
            and "eval-0001/feasibility/F01" in round2["report"],
            "B2 r2 report lacks pass/prior finding details",
        )
        return "revise-pass=ok(r1->author->r2,immutable-r1,accept=r2)"


def _exhaust_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-exhaust-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work,
            mode="exhaust",
            idea="45 exhaust evaluation budget",
            max_revisions=2,
            via_driver=True,
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "needs_human", f"B3 status={state.get('status')!r}")
        _check_manifest(run_dir, sealed=False)
        _check_goal(run_dir)
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002", "eval-0003"],
            expected_targets=[
                "goal.json",
                "proposal-0001-r1.md",
                "proposal-0001-r2.md",
                "proposal-0001-r3.md",
            ],
            expected_acceptances=[],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="revise",
            rule_id="R7",
            reason_code="REVISE_BLOCKING_FINDINGS",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        round2 = _check_round(
            run_dir,
            "eval-0002",
            outcome="revise",
            rule_id="R7",
            reason_code="REVISE_BLOCKING_FINDINGS",
            revision_id="proposal-0001-r2",
            revisions_used=1,
            max_revisions=2,
        )
        round3 = _check_round(
            run_dir,
            "eval-0003",
            outcome="needs_human",
            rule_id="R6",
            reason_code="HUMAN_REVISION_BUDGET_EXHAUSTED",
            revision_id="proposal-0001-r3",
            revisions_used=2,
            max_revisions=2,
        )
        _assert(
            round1["decision"]["open_blocking_finding_ids"] == ["eval-0001/feasibility/F01"],
            "B3 r1 open blocking ids mismatch",
        )
        _assert(
            round2["decision"]["open_blocking_finding_ids"] == ["eval-0002/feasibility/F01"],
            "B3 r2 open blocking ids mismatch",
        )
        _assert(
            round2["decision"]["prior_finding_results"]
            and round2["decision"]["prior_finding_results"][0]["resolution"] == "resolved"
            and round2["decision"]["prior_finding_results"][0]["closed"] is True,
            "B3 r2 prior resolution should show progress",
        )
        _assert(
            round3["decision"]["open_blocking_finding_ids"] == ["eval-0003/feasibility/F01"],
            "B3 r3 open blocking ids mismatch",
        )
        _assert(
            round3["decision"]["prior_finding_results"]
            and round3["decision"]["prior_finding_results"][0]["resolution"] == "resolved"
            and round3["decision"]["prior_finding_results"][0]["closed"] is True,
            "B3 r3 prior resolution should show progress",
        )
        for prev, current in ((round1, round2), (round2, round3)):
            revreq = _read_json(prev["eval_dir"] / "revision-request.json")
            author_response = _read_json(
                _require_file(
                    prev["eval_dir"] / "author-response.json",
                    f"{prev['request']['evaluation_id']}/author-response.json",
                )
            )
            evaluation.validate_record("author_response", author_response)
            _assert(
                [item["finding_id"] for item in author_response["items"]]
                == [item["finding_id"] for item in revreq["items"]],
                "B3 author-response coverage mismatch",
            )
            _assert(
                [f["id"] for f in current["request"]["prior_blocking_findings"]]
                == prev["decision"]["open_blocking_finding_ids"],
                "B3 prior_blocking_findings mismatch",
            )
            _assert(
                current["request"]["author_response"] == author_response,
                "B3 request author_response mismatch",
            )
        _assert(
            "HUMAN_REVISION_BUDGET_EXHAUSTED" in round3["report"]
            and "等待人工决定" in round3["report"]
            and "R6" in round3["report"],
            "B3 pending-human report lacks R6/等待人工决定",
        )
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "NEEDS_HUMAN",
            f"B3 P-EVALUATION status={eval_task.get('status')!r}",
        )
        _assert(
            eval_task.get("evaluation_waiting") == "needs_human",
            f"B3 P-EVALUATION evaluation_waiting={eval_task.get('evaluation_waiting')!r}",
        )
        _assert(
            not eval_task.get("evaluation_acceptance_id"),
            f"B3 P-EVALUATION acceptance marker={eval_task.get('evaluation_acceptance_id')!r}",
        )
        _assert(
            eval_task.get("evaluation_terminated") in (False, None),
            "B3 P-EVALUATION terminated marker set incorrectly",
        )
        outcomes = [attempt.get("outcome") for attempt in eval_task.get("attempts") or []]
        _assert(outcomes == ["NEEDS_HUMAN"], f"B3 P-EVALUATION attempts={outcomes!r}")
        r3_hash = round3["snapshot_hash"]
        _check_state_evaluation(
            state,
            expected={
                "status": "waiting_human",
                "current_round": 3,
                "current_evaluation_id": "eval-0003",
                "current_proposal_revision_id": "proposal-0001-r3",
                "current_proposal_hash": r3_hash,
                "revisions_used": 2,
                "max_revisions": 2,
                "last_decision_id": "evaldec-0003",
                "current_acceptance_id": None,
                "waiting_human": {
                    "evaluation_id": "eval-0003",
                    "round_no": 3,
                    "reason": "needs_human",
                    "reason_codes": ["HUMAN_REVISION_BUDGET_EXHAUSTED"],
                    "decision_id": "evaldec-0003",
                    "proposal_revision_id": "proposal-0001-r3",
                    "proposal_hash": r3_hash,
                },
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        _assert(
            not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
            "B3 acceptance created despite needs_human",
        )
        _assert(
            not _tickets_for(state, "P-REQUIREMENT"),
            "B3 P-REQUIREMENT ticket created without acceptance",
        )
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "B3 requirement artifact created without acceptance",
        )
        _assert(
            not any(req["artifact"] == "requirement.md" for req in provider.doc_requests),
            "B3 requirement model request made without acceptance",
        )
        _assert(
            _task(state, "P-REQUIREMENT").get("status") not in {"DONE", "RUNNING"},
            f"B3 P-REQUIREMENT status={_task(state, 'P-REQUIREMENT').get('status')!r}",
        )
        filtered = [
            item
            for item in provider.timeline
            if item.get("kind") in {"evaluation_review", "author_revision"}
        ]
        # Interleave author revisions between rounds.
        expected_flat: list[tuple[Any, ...]] = []
        for round_no in (1, 2, 3):
            for seat in SEATS:
                expected_flat.append(
                    ("evaluation_review", seat, round_no, f"proposal-0001-r{round_no}")
                )
            if round_no < 3:
                expected_flat.append(("author_revision", None, None, None))
        _assert(
            [
                (item["kind"], item.get("seat"), item.get("round_no"), item.get("revision_id"))
                for item in filtered
            ]
            == expected_flat,
            f"B3 provider call order mismatch: {filtered!r}",
        )
        _assert(
            len(provider.eval_requests) == 9, f"B3 evaluator calls={len(provider.eval_requests)}"
        )
        _assert(
            len(provider.author_requests) == 2, f"B3 author calls={len(provider.author_requests)}"
        )
        events = _read_events(run_dir)
        by_name = _check_common_events(events, run_dir, completed=False)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "revise",
                    "rule_id": "R7",
                    "reason_code": "REVISE_BLOCKING_FINDINGS",
                    "decision_id": "evaldec-0001",
                },
                {
                    "evaluation_id": "eval-0002",
                    "round_no": 2,
                    "revision_id": "proposal-0001-r2",
                    "proposal_hash": round2["snapshot_hash"],
                    "outcome": "revise",
                    "rule_id": "R7",
                    "reason_code": "REVISE_BLOCKING_FINDINGS",
                    "decision_id": "evaldec-0002",
                },
                {
                    "evaluation_id": "eval-0003",
                    "round_no": 3,
                    "revision_id": "proposal-0001-r3",
                    "proposal_hash": r3_hash,
                    "outcome": "needs_human",
                    "rule_id": "R6",
                    "reason_code": "HUMAN_REVISION_BUDGET_EXHAUSTED",
                    "decision_id": "evaldec-0003",
                },
            ],
            acceptance=None,
            author_revisions=[
                {
                    "revision_id": "proposal-0001-r2",
                    "proposal_hash": round2["snapshot_hash"],
                    "parent_revision_id": "proposal-0001-r1",
                },
                {
                    "revision_id": "proposal-0001-r3",
                    "proposal_hash": r3_hash,
                    "parent_revision_id": "proposal-0001-r2",
                },
            ],
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["NEEDS_HUMAN"],
            ticket_outcomes=["PASS"] * 11,
        )
        _assert(
            any(
                event.get("event") == "run_status_changed" and event.get("to") == "needs_human"
                for event in events
            ),
            "B3 missing run_status_changed -> needs_human",
        )
        _assert(
            not any(event.get("event") == "run_completed" for event in events),
            "B3 unexpected run_completed",
        )
        _assert(
            not (run_dir / "artifacts" / "task.md").exists(),
            "B3 downstream task.md unexpectedly created",
        )
        return "exhaust=ok(r1/r2 revise,r3 R6 needs_human,unsealed,pending-5-items)"


# ---------------------------------------------------------------------------
# B4: invalid/stale acceptance and requirement gate
# ---------------------------------------------------------------------------


def _acceptance_fixture(
    *,
    acceptance_id: str = "acceptance-0001",
    evaluation_id: str = "eval-0001",
    decision_id: str = "evaldec-0001",
    revision_id: str = "proposal-0001-r1",
    proposal_hash: str,
    goal_ref: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.acceptance_record.v1",
        "acceptance_id": acceptance_id,
        "cycle_id": "ecycle-0001",
        "evaluation_id": evaluation_id,
        "decision_id": decision_id,
        "human_decision_id": None,
        "acceptance_kind": "auto",
        "proposal_revision_id": revision_id,
        "proposal_hash": proposal_hash,
        "proposal_path": f"targets/{revision_id}.md",
        "goal_ref": dict(goal_ref),
        "waived_blocking_findings": [],
        "conditions": [],
        "advisory_findings": [],
        "accepted_at": "2026-12-15T00:00:00Z",
    }


def _resolve_acceptance_public_api() -> str:
    freeze_goal = _eval_attr("freeze_goal_snapshot")
    freeze_proposal = _eval_attr("freeze_proposal_snapshot")
    resolve = _eval_attr("resolve_accepted_proposal")
    for name in ("EvaluationRunner", "load_goal_snapshot"):
        _eval_attr(name)
    with tempfile.TemporaryDirectory(prefix="se-verify-45-resolve-") as tmp:
        root = Path(tmp)
        run_dir = root / "run-ok"
        goal = _goal_payload("45 stale acceptance")
        goal_record = freeze_goal(run_dir, goal)
        evaluation.validate_record("goal_snapshot", goal_record)
        goal_ref = {
            "goal_id": goal["goal_id"],
            "version": evaluation.version_of(goal),
            "content_hash": evaluation.canonical_hash(goal),
            "path": "targets/goal.json",
        }
        r1_text = _proposal_doc(1)
        ref1 = freeze_proposal(run_dir, r1_text, revision_no=1)
        evaluation.validate_record("proposal_revision", ref1)
        _assert(ref1["revision_id"] == "proposal-0001-r1", "freeze r1 revision id")
        _assert(ref1["content_hash"] == evaluation.content_hash(r1_text), "freeze r1 hash")
        acceptance = _acceptance_fixture(proposal_hash=ref1["content_hash"], goal_ref=goal_ref)
        evaluation.validate_record("acceptance_record", acceptance)
        _write_json(run_dir / "acceptances" / "acceptance-0001.json", acceptance)
        resolved = resolve(run_dir)
        _assert(isinstance(resolved, dict), "resolve_accepted_proposal must return mapping")
        for key in ("acceptance", "proposal", "proposal_text", "goal"):
            _assert(key in resolved, f"resolve_accepted_proposal missing {key}")
        _assert(
            resolved["acceptance"]["acceptance_id"] == "acceptance-0001",
            "resolve acceptance record mismatch",
        )
        _assert(
            resolved["proposal"]["revision_id"] == "proposal-0001-r1",
            "resolve proposal revision mismatch",
        )
        _assert(
            evaluation.content_hash(str(resolved["proposal_text"]))
            == evaluation.content_hash(r1_text),
            "resolve proposal text hash mismatch",
        )
        _assert(
            resolved["goal"]["content_hash"] == goal_ref["content_hash"],
            "resolve goal_ref mismatch",
        )
        r2_text = _proposal_doc(2)
        ref2 = freeze_proposal(run_dir, r2_text, revision_no=2)
        evaluation.validate_record("proposal_revision", ref2)
        _assert(
            ref2["parent_revision_id"] == "proposal-0001-r1",
            f"r2 parent_revision_id={ref2.get('parent_revision_id')!r}",
        )
        contract_error = _eval_attr("EvaluationContractError")
        try:
            resolve(run_dir)
        except contract_error:
            pass
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"#45 stale acceptance raised {type(exc).__name__} instead of EvaluationContractError"
            ) from exc
        else:
            raise AssertionError("#45 stale acceptance (r1 acceptance + r2 snapshot) was accepted")
        # Missing acceptance record.
        run_missing = root / "run-missing"
        freeze_goal(run_missing, goal)
        freeze_proposal(run_missing, r1_text, revision_no=1)
        try:
            resolve(run_missing)
        except contract_error:
            pass
        else:
            raise AssertionError("#45 resolve_accepted_proposal accepted a run without acceptance")
        # Mismatched proposal_hash.
        run_bad_hash = root / "run-bad-hash"
        freeze_goal(run_bad_hash, goal)
        freeze_proposal(run_bad_hash, r1_text, revision_no=1)
        bad_acceptance = _acceptance_fixture(proposal_hash="sha256:" + "f" * 64, goal_ref=goal_ref)
        evaluation.validate_record("acceptance_record", bad_acceptance)
        _write_json(run_bad_hash / "acceptances" / "acceptance-0001.json", bad_acceptance)
        try:
            resolve(run_bad_hash)
        except contract_error:
            pass
        else:
            raise AssertionError("#45 resolve_accepted_proposal accepted a hash-mismatched record")
        return "resolve_api=ok(stale/missing/hash-rejected)"


def _is_delivery_eval_ticket(ticket: Mapping[str, Any]) -> bool:
    if ticket.get("evaluation_seat") == "delivery" or ticket.get("seat") == "delivery":
        return True
    system = str(ticket.get("system") or "")
    return "seat: delivery" in system or SEAT_MARKERS["delivery"] in system


class _TamperAfterDeliveryPlanner(PlanningExecutor):
    """Inject a newer r2 snapshot after the r1 delivery review is produced."""

    def __init__(self) -> None:
        self.injected = False

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if (
            not self.injected
            and (
                ticket.get("role") == "evaluator"
                or ticket.get("response_kind") == "evaluation_review"
            )
            and _is_delivery_eval_ticket(ticket)
        ):
            targets = Path(run_dir) / "targets"
            targets.mkdir(parents=True, exist_ok=True)
            (targets / "proposal-0001-r2.md").write_text(_proposal_doc(2), encoding="utf-8")
            self.injected = True
        return outcome


def _tampered_acceptance_gate() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-gate-") as tmp:
        root = Path(tmp)
        planner = _TamperAfterDeliveryPlanner()
        orchestrator = Orchestrator(
            root / "runs",
            config=load_config(root / "missing.toml"),
            direct_executor=planner,
            doc_verify=PlanningExecutor.verify,
            probe=lambda ticket, run_dir: 0,
        )
        run_dir = orchestrator.run_to_completion("45 tampered acceptance gate")
        _assert(planner.injected, "B4 tamper planner never saw delivery evaluator ticket")
        state = _read_json(run_dir / "state.json")
        manifest = _read_json(run_dir / "manifest.json")
        _assert(state.get("status") == "needs_human", f"B4 gate status={state.get('status')!r}")
        _assert(manifest.get("sealed_at") is None, "B4 gate run unexpectedly sealed")
        _assert(
            (run_dir / "targets" / "proposal-0001-r2.md").is_file(),
            "B4 tampered r2 snapshot not present",
        )
        acceptance_path = run_dir / "acceptances" / "acceptance-0001.json"
        _assert(acceptance_path.is_file(), "B4 acceptance r1 should exist before requirement gate")
        acceptance = _read_json(acceptance_path)
        evaluation.validate_record("acceptance_record", acceptance)
        _assert(
            acceptance["proposal_revision_id"] == "proposal-0001-r1",
            f"B4 acceptance revision={acceptance['proposal_revision_id']!r}",
        )
        req_task = _task(state, "P-REQUIREMENT")
        _assert(
            req_task.get("status") == "NEEDS_HUMAN",
            f"B4 P-REQUIREMENT status={req_task.get('status')!r}",
        )
        _assert(
            not _tickets_for(state, "P-REQUIREMENT"),
            "B4 P-REQUIREMENT ticket created despite stale acceptance",
        )
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "B4 requirement artifact created despite stale acceptance",
        )
        events = _read_events(run_dir)
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["PASS"],
            ticket_outcomes=["PASS", "PASS", "PASS"],
        )
        config_errors = [
            event
            for event in events
            if event.get("event") == "config_error"
            and event.get("phase") == "dispatch"
            and event.get("code") == "ACCEPTANCE_INVALID"
        ]
        _assert(config_errors, f"B4 missing ACCEPTANCE_INVALID config_error: {events[-8:]!r}")
        _assert(
            str(config_errors[0].get("message") or "").strip(),
            "B4 ACCEPTANCE_INVALID event lacks message",
        )
        _assert(
            any(
                event.get("event") == "run_status_changed" and event.get("to") == "needs_human"
                for event in events
            ),
            "B4 missing run_status_changed to needs_human",
        )
        return "stale-acceptance-gate=ok(ACCEPTANCE_INVALID,no-ticket)"


class _InvalidReviewPlanner(PlanningExecutor):
    """Corrupt every evaluator review target hash to force technical exhaustion."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket.get("role") != "evaluator" and ticket.get("response_kind") != "evaluation_review":
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        target = dict(payload.get("target") or {})
        target["content_hash"] = "sha256:" + "0" * 64
        payload["target"] = target
        result["payload"] = payload
        return dict(outcome, result=result)


def _technical_exhaustion_gate() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-execfail-") as tmp:
        root = Path(tmp)
        orchestrator = Orchestrator(
            root / "runs",
            config=load_config(root / "missing.toml"),
            direct_executor=_InvalidReviewPlanner(),
            doc_verify=PlanningExecutor.verify,
            probe=lambda ticket, run_dir: 0,
        )
        run_dir = orchestrator.run_to_completion("45 execution failed gate")
        state = _read_json(run_dir / "state.json")
        manifest = _read_json(run_dir / "manifest.json")
        _assert(
            state.get("status") == "needs_human", f"B4 execfailed status={state.get('status')!r}"
        )
        _assert(manifest.get("sealed_at") is None, "B4 execfailed run unexpectedly sealed")
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "NEEDS_HUMAN",
            f"B4 execfailed P-EVALUATION status={eval_task.get('status')!r}",
        )
        _assert(
            eval_task.get("evaluation_waiting") == "execution_failed",
            f"B4 execfailed evaluation_waiting={eval_task.get('evaluation_waiting')!r}",
        )
        outcomes = [attempt.get("outcome") for attempt in eval_task.get("attempts") or []]
        _assert(
            outcomes == ["FAIL_CONTRACT"] * 3,
            f"B4 execfailed P-EVALUATION attempts={outcomes!r}",
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "execution_failed",
                "current_acceptance_id": None,
                "revisions_used": 0,
                "max_revisions": 2,
            },
        )
        waiting = state["evaluation"]["waiting_human"]
        _assert(isinstance(waiting, dict), "B4 execfailed waiting_human missing")
        _assert(waiting.get("reason") == "execution_failed", "B4 execfailed waiting reason")
        _assert(waiting.get("decision_id") is None, "B4 execfailed waiting decision_id not null")
        _assert(
            not (run_dir / "evaluations" / "eval-0001" / "decision.json").exists(),
            "B4 execfailed wrote decision.json",
        )
        _assert(
            not (run_dir / "acceptances" / "acceptance-0001.json").exists(),
            "B4 execfailed wrote acceptance",
        )
        _assert(
            not _tickets_for(state, "P-REQUIREMENT"),
            "B4 execfailed dispatched P-REQUIREMENT",
        )
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "B4 execfailed wrote requirement.md",
        )
        events = _read_events(run_dir)
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-EVALUATION"
        ]
        _assert(len(retries) == 2, f"B4 execfailed retry_scheduled={len(retries)}")
        _assert(
            not any(event.get("event") == "evaluation_decision_recorded" for event in events),
            "B4 execfailed emitted decision event",
        )
        _assert(
            not any(event.get("event") == "evaluation_acceptance_recorded" for event in events),
            "B4 execfailed emitted acceptance event",
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            ticket_outcomes=["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
        )
        return "execution-failed-gate=ok(3 FAIL_CONTRACT,no-decision,no-requirement)"


def _invalid_review_retry_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-invalid-review-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work, mode="invalid_review_once", idea="45 invalid review retry", max_revisions=2
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "completed", f"B5 status={state.get('status')!r}")
        _check_manifest(run_dir, sealed=True)
        _check_goal(run_dir)
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=["goal.json", "proposal-0001-r1.md"],
            expected_acceptances=["acceptance-0001.json"],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="pass",
            rule_id="R4",
            reason_code="PASS_NO_OPEN_BLOCKING",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
            require_report_render_match=False,
        )
        goal_ref = {
            "goal_id": "goal-0001",
            "version": evaluation.version_of(_read_json(run_dir / "targets" / "goal.json")),
            "content_hash": evaluation.canonical_hash(
                _read_json(run_dir / "targets" / "goal.json")
            ),
            "path": "targets/goal.json",
        }
        acceptance = _check_acceptance(
            run_dir,
            acceptance_id="acceptance-0001",
            evaluation_id="eval-0001",
            decision_id="evaldec-0001",
            revision_id="proposal-0001-r1",
            goal_ref=goal_ref,
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "accepted",
                "current_round": 1,
                "current_evaluation_id": "eval-0001",
                "current_proposal_revision_id": "proposal-0001-r1",
                "current_proposal_hash": round1["snapshot_hash"],
                "revisions_used": 0,
                "max_revisions": 2,
                "last_decision_id": "evaldec-0001",
                "current_acceptance_id": "acceptance-0001",
                "waiting_human": None,
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "DONE", f"B5 P-EVALUATION status={eval_task.get('status')!r}"
        )
        _assert(
            eval_task.get("evaluation_acceptance_id") == "acceptance-0001",
            "B5 P-EVALUATION acceptance marker missing",
        )
        _assert(
            eval_task.get("attempt") == 2,
            f"B5 P-EVALUATION attempt={eval_task.get('attempt')!r}, expected 2",
        )
        attempts = eval_task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in attempts] == ["FAIL_CONTRACT", "PASS"],
            f"B5 P-EVALUATION attempts={[a.get('outcome') for a in attempts]!r}",
        )
        eval_tickets = _tickets_for(state, "P-EVALUATION")
        expected_ids = [
            "P-EVALUATION-a1-eval-0001-requirement-try1",
            "P-EVALUATION-a1-eval-0001-feasibility-try1",
            "P-EVALUATION-a1-eval-0001-delivery-try1",
            "P-EVALUATION-a2-eval-0001-delivery-try1",
        ]
        _assert(
            [ticket.get("id") for ticket in eval_tickets] == expected_ids,
            f"B5 evaluator tickets={[t.get('id') for t in eval_tickets]!r}",
        )
        _assert(
            [ticket.get("status") for ticket in eval_tickets] == ["DONE", "DONE", "FAILED", "DONE"],
            f"B5 evaluator ticket statuses={[t.get('status') for t in eval_tickets]!r}",
        )
        _assert(
            all(
                ticket.get("role") == "evaluator" and ticket.get("node_id") == "N_evaluation"
                for ticket in eval_tickets
            ),
            "B5 evaluator ticket role/node mismatch",
        )
        failed_ticket = eval_tickets[2]
        _assert(
            str(failed_ticket.get("error") or "").strip(),
            "B5 failed delivery ticket lacks error",
        )
        # Provider: 4 calls; first delivery returned an invalid hash, second valid.
        _assert(len(provider.eval_requests) == 4, f"B5 eval calls={len(provider.eval_requests)}")
        _assert(
            [req["seat"] for req in provider.eval_requests]
            == ["requirement", "feasibility", "delivery", "delivery"],
            f"B5 eval seat sequence={[r['seat'] for r in provider.eval_requests]!r}",
        )
        _assert(
            [req["invalid_hash"] for req in provider.eval_requests] == [False, False, True, False],
            f"B5 invalid_hash flags={[r['invalid_hash'] for r in provider.eval_requests]!r}",
        )
        _assert(
            all(
                req["evaluation_id"] == "eval-0001"
                and req["round_no"] == 1
                and req["revision_id"] == "proposal-0001-r1"
                for req in provider.eval_requests
            ),
            "B5 evaluator request eval/round/revision mismatch",
        )
        _assert(not provider.author_requests, "B5 unexpected author revision call")
        saved_delivery = round1["reviews"]["delivery"]
        _assert(
            saved_delivery["target"]["content_hash"] == round1["snapshot_hash"],
            "B5 saved delivery review target hash mismatch",
        )
        _assert(
            "sha256:" + "0" * 64 not in json.dumps(saved_delivery),
            "B5 invalid review payload was saved",
        )
        eval_dir = round1["eval_dir"]
        _assert(
            not (eval_dir / "revision-request.json").exists(),
            "B5 unexpected revision-request.json",
        )
        _assert(
            not (eval_dir / "author-response.json").exists(),
            "B5 unexpected author-response.json",
        )
        _assert(
            not (run_dir / "targets" / "proposal-0001-r2.md").exists(),
            "B5 unexpected r2 snapshot",
        )
        _assert(
            round1["decision"]["budget"]["revisions_used"] == 0,
            "B5 technical retry consumed business revision budget",
        )
        events = _read_events(run_dir)
        by_name = _check_common_events(events, run_dir, completed=True)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "pass",
                    "rule_id": "R4",
                    "reason_code": "PASS_NO_OPEN_BLOCKING",
                    "decision_id": "evaldec-0001",
                }
            ],
            acceptance=acceptance,
            author_revisions=None,
        )
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-EVALUATION"
        ]
        _assert(
            len(retries) == 1 and retries[0].get("attempt") == 2,
            f"B5 retry_scheduled mismatch: {retries!r}",
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["FAIL_CONTRACT", "PASS"],
            ticket_outcomes=["PASS", "PASS", "FAIL_CONTRACT", "PASS"],
        )
        return "invalid-review-retry=ok(4 calls,reuse2,revisions_used=0,FAILED->PASS)"


def _multi_round_exec_failure_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-multiround-fail-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work,
            mode="revise_then_execfail",
            idea="45 multiround technical failure",
            max_revisions=2,
            via_driver=True,
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "needs_human", f"B6 status={state.get('status')!r}")
        _check_manifest(run_dir, sealed=False)
        _check_goal(run_dir)
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001", "eval-0002"],
            expected_targets=["goal.json", "proposal-0001-r1.md", "proposal-0001-r2.md"],
            expected_acceptances=[],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="revise",
            rule_id="R7",
            reason_code="REVISE_BLOCKING_FINDINGS",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        incomplete = _check_incomplete_round_inputs(
            run_dir,
            "eval-0002",
            revision_id="proposal-0001-r2",
            revisions_used=1,
            max_revisions=2,
            prior_ids=["eval-0001/feasibility/F01"],
        )
        eval1_dir = round1["eval_dir"]
        author_response = _read_json(
            _require_file(eval1_dir / "author-response.json", "eval-0001/author-response.json")
        )
        evaluation.validate_record("author_response", author_response)
        _assert(
            incomplete["request"]["author_response"] == author_response,
            "B6 eval-0002 request missing eval-0001 author_response",
        )
        _assert(
            author_response["proposal_revision_id"] == "proposal-0001-r2",
            "B6 author_response revision mismatch",
        )
        eval2_dir = incomplete["eval_dir"]
        for name in (
            "decision.json",
            "evaluation.md",
            "revision-request.json",
            "author-response.json",
        ):
            _assert(
                not (eval2_dir / name).exists(),
                f"B6 eval-0002 unexpectedly has {name}",
            )
        _assert(
            not list((eval2_dir / "reviews").glob("*.json"))
            if (eval2_dir / "reviews").is_dir()
            else True,
            "B6 eval-0002 saved an invalid review",
        )
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "NEEDS_HUMAN",
            f"B6 P-EVALUATION status={eval_task.get('status')!r}",
        )
        _assert(
            eval_task.get("evaluation_waiting") == "execution_failed",
            f"B6 P-EVALUATION evaluation_waiting={eval_task.get('evaluation_waiting')!r}",
        )
        _assert(
            not eval_task.get("evaluation_acceptance_id"),
            "B6 P-EVALUATION acceptance marker set",
        )
        _assert(
            eval_task.get("evaluation_terminated") in (False, None),
            "B6 P-EVALUATION terminated marker set",
        )
        _assert(
            eval_task.get("attempt") == 3,
            f"B6 P-EVALUATION attempt={eval_task.get('attempt')!r}",
        )
        attempts = eval_task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in attempts] == ["FAIL_CONTRACT"] * 3,
            f"B6 P-EVALUATION attempts={[a.get('outcome') for a in attempts]!r}",
        )
        r2_hash = incomplete["snapshot_hash"]
        _check_state_evaluation(
            state,
            expected={
                "status": "execution_failed",
                "current_round": 2,
                "current_evaluation_id": "eval-0002",
                "current_proposal_revision_id": "proposal-0001-r2",
                "current_proposal_hash": r2_hash,
                "revisions_used": 1,
                "max_revisions": 2,
                "current_acceptance_id": None,
                "waiting_human": {
                    "evaluation_id": "eval-0002",
                    "round_no": 2,
                    "reason": "execution_failed",
                    "reason_codes": [],
                    "decision_id": None,
                    "proposal_revision_id": "proposal-0001-r2",
                    "proposal_hash": r2_hash,
                },
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        _assert(
            not list((run_dir / "acceptances").glob("*.json"))
            if (run_dir / "acceptances").is_dir()
            else True,
            "B6 acceptance created on technical failure",
        )
        _assert(not _tickets_for(state, "P-REQUIREMENT"), "B6 P-REQUIREMENT ticket created")
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            "B6 requirement.md created",
        )
        _assert(
            not (run_dir / "artifacts" / "task.md").exists(),
            "B6 downstream task.md created",
        )
        eval_tickets = _tickets_for(state, "P-EVALUATION")
        r2_tickets = [
            ticket
            for ticket in eval_tickets
            if ticket.get("evaluation_id") == "eval-0002" or "eval-0002" in str(ticket.get("id"))
        ]
        _assert(len(r2_tickets) == 3, f"B6 r2 tickets={[t.get('id') for t in r2_tickets]!r}")
        _assert(
            all(ticket.get("status") in {"FAILED", "NEEDS_HUMAN"} for ticket in r2_tickets),
            f"B6 r2 ticket statuses={[t.get('status') for t in r2_tickets]!r}",
        )
        events = _read_events(run_dir)
        r2_ticket_ids = {str(ticket.get("id")) for ticket in r2_tickets}
        finished_r2 = [
            event
            for event in events
            if event.get("event") == "ticket_finished" and event.get("ticket") in r2_ticket_ids
        ]
        _assert(
            len(finished_r2) == 3
            and all(event.get("status") == "FAILED" for event in finished_r2)
            and all(event.get("error") for event in finished_r2),
            f"B6 r2 ticket_finished mismatch: {finished_r2!r}",
        )
        derived_r2 = [
            event
            for event in events
            if event.get("event") == "outcome_derived" and event.get("ticket") in r2_ticket_ids
        ]
        _assert(
            len(derived_r2) >= 3
            and all(event.get("outcome") == "FAIL_CONTRACT" for event in derived_r2),
            f"B6 r2 ticket outcome_derived mismatch: {derived_r2!r}",
        )
        _assert(
            len(provider.eval_requests) == 6,
            f"B6 eval calls={len(provider.eval_requests)}",
        )
        _assert(
            [req["seat"] for req in provider.eval_requests]
            == [
                "requirement",
                "feasibility",
                "delivery",
                "requirement",
                "requirement",
                "requirement",
            ],
            f"B6 eval seat sequence={[r['seat'] for r in provider.eval_requests]!r}",
        )
        _assert(
            [req["invalid_hash"] for req in provider.eval_requests]
            == [False, False, False, True, True, True],
            f"B6 invalid_hash flags={[r['invalid_hash'] for r in provider.eval_requests]!r}",
        )
        _assert(
            all(
                req["evaluation_id"] == ("eval-0001" if i < 3 else "eval-0002")
                and req["round_no"] == (1 if i < 3 else 2)
                and req["revision_id"] == ("proposal-0001-r1" if i < 3 else "proposal-0001-r2")
                for i, req in enumerate(provider.eval_requests)
            ),
            "B6 provider calls bound to wrong round/revision",
        )
        _assert(len(provider.author_requests) == 1, "B6 author call count != 1")
        _assert(
            not provider.requirement_acceptance_present,
            "B6 requirement request happened without acceptance",
        )
        by_name = _check_common_events(events, run_dir, completed=False)
        round_started = by_name.get("evaluation_round_started", [])
        _assert(
            [(e.get("evaluation_id"), e.get("round_no")) for e in round_started]
            == [("eval-0001", 1), ("eval-0002", 2)],
            f"B6 round_started mismatch: {round_started!r}",
        )
        _assert(
            [e.get("evaluation_id") for e in by_name.get("evaluation_review_completed", [])]
            == ["eval-0001"] * 3,
            "B6 review_completed should cover only eval-0001",
        )
        _assert(
            len(by_name.get("evaluation_decision_recorded", [])) == 1
            and by_name["evaluation_decision_recorded"][0].get("evaluation_id") == "eval-0001",
            "B6 decision_recorded should cover only eval-0001",
        )
        _assert(
            len(by_name.get("evaluation_author_revised", [])) == 1
            and by_name["evaluation_author_revised"][0].get("proposal_revision_id")
            == "proposal-0001-r2",
            "B6 author_revised event mismatch",
        )
        _assert(
            not by_name.get("evaluation_acceptance_recorded"),
            "B6 acceptance event emitted",
        )
        _assert(
            not by_name.get("run_completed"),
            "B6 unexpected run_completed",
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            ticket_outcomes=["PASS"] * 4 + ["FAIL_CONTRACT"] * 3,
        )
        return "multiround-execfail=ok(r1 revise->r2 hash x3,round2 execution_failed)"


def _invalid_author_scenario(mode: str) -> str:
    with tempfile.TemporaryDirectory(prefix=f"se-verify-45-invalid-author-{mode}-") as tmp:
        work = Path(tmp)
        provider, run_dir, _, _ = _run_provider_scenario(
            work,
            mode=mode,
            idea=f"45 invalid author {mode}",
            max_revisions=2,
            via_driver=True,
        )
        _check_top_level_layout(run_dir)
        _check_graph(run_dir)
        state = _read_json(run_dir / "state.json")
        _assert(state.get("status") == "needs_human", f"{mode} status={state.get('status')!r}")
        _check_manifest(run_dir, sealed=False)
        _check_goal(run_dir)
        expect_sentinel = mode == "author_snapshot_conflict"
        _check_layout(
            run_dir,
            expected_eval_ids=["eval-0001"],
            expected_targets=(
                ["goal.json", "proposal-0001-r1.md", "proposal-0001-r2.md"]
                if expect_sentinel
                else ["goal.json", "proposal-0001-r1.md"]
            ),
            expected_acceptances=[],
        )
        round1 = _check_round(
            run_dir,
            "eval-0001",
            outcome="revise",
            rule_id="R7",
            reason_code="REVISE_BLOCKING_FINDINGS",
            revision_id="proposal-0001-r1",
            revisions_used=0,
            max_revisions=2,
        )
        eval_dir = round1["eval_dir"]
        _assert(
            not (eval_dir / "author-response.json").exists(),
            f"{mode} wrote author-response.json",
        )
        r2_snapshot = run_dir / "targets" / "proposal-0001-r2.md"
        if expect_sentinel:
            _assert(r2_snapshot.is_file(), f"{mode} pre-existing r2 snapshot missing")
            sentinel_text = _proposal_doc(2, "PREEXISTING-R2-SNAPSHOT-SENTINEL")
            _assert(
                r2_snapshot.read_text(encoding="utf-8") == sentinel_text,
                f"{mode} r2 snapshot was overwritten/changed",
            )
        else:
            _assert(not r2_snapshot.exists(), f"{mode} wrote r2 snapshot")
        _assert(
            not (run_dir / "evaluations" / "eval-0002").exists(),
            f"{mode} created eval-0002",
        )
        _assert(
            not list((run_dir / "acceptances").glob("*.json"))
            if (run_dir / "acceptances").is_dir()
            else True,
            f"{mode} created acceptance",
        )
        _assert(not _tickets_for(state, "P-REQUIREMENT"), f"{mode} dispatched requirement")
        _assert(
            not (run_dir / "artifacts" / "requirement.md").exists(),
            f"{mode} created requirement.md",
        )
        eval_task = _task(state, "P-EVALUATION")
        _assert(
            eval_task.get("status") == "NEEDS_HUMAN",
            f"{mode} P-EVALUATION status={eval_task.get('status')!r}",
        )
        _assert(
            eval_task.get("evaluation_waiting") == "execution_failed",
            f"{mode} P-EVALUATION evaluation_waiting={eval_task.get('evaluation_waiting')!r}",
        )
        _assert(
            not eval_task.get("evaluation_acceptance_id"),
            f"{mode} P-EVALUATION acceptance marker set",
        )
        _assert(
            eval_task.get("evaluation_terminated") in (False, None),
            f"{mode} P-EVALUATION terminated marker set",
        )
        _assert(
            eval_task.get("attempt") == 3,
            f"{mode} P-EVALUATION attempt={eval_task.get('attempt')!r}",
        )
        eval_attempts = eval_task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in eval_attempts] == ["FAIL_CONTRACT"] * 3,
            f"{mode} P-EVALUATION attempts={[a.get('outcome') for a in eval_attempts]!r}",
        )
        _check_state_evaluation(
            state,
            expected={
                "status": "execution_failed",
                "current_round": 1,
                "current_evaluation_id": "eval-0001",
                "current_proposal_revision_id": "proposal-0001-r1",
                "current_proposal_hash": round1["snapshot_hash"],
                "revisions_used": 0,
                "max_revisions": 2,
                "current_acceptance_id": None,
                "waiting_human": {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "reason": "execution_failed",
                    "reason_codes": [],
                    "decision_id": None,
                    "proposal_revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                },
                "human_decision_ids": [],
                "budget_adjustments": [],
            },
        )
        _assert(
            len(provider.eval_requests) == 3, f"{mode} eval calls={len(provider.eval_requests)}"
        )
        _assert(
            [req["seat"] for req in provider.eval_requests] == list(SEATS),
            f"{mode} eval seat sequence={[r['seat'] for r in provider.eval_requests]!r}",
        )
        _assert(
            all(not req["invalid_hash"] for req in provider.eval_requests),
            f"{mode} r1 reviews should be valid",
        )
        _assert(
            len(provider.author_requests) == 3,
            f"{mode} author calls={len(provider.author_requests)}",
        )
        for request in provider.author_requests:
            payload = request.get("payload") or {}
            response = payload.get("author_response") or {}
            evaluation.validate_record("author_response", response)
            content = str(payload.get("proposal_content") or "")
            item_ids = [item.get("finding_id") for item in response.get("items") or []]
            if mode == "invalid_author_empty":
                _assert(content == "", f"{mode} proposal_content not empty")
            elif mode == "invalid_author_heading":
                lines = [line.strip() for line in content.splitlines()]
                _assert(content.strip(), f"{mode} proposal_content empty")
                _assert(
                    "## Context" in content
                    and "## ContextX" in lines
                    and "## Context" not in lines,
                    f"{mode} fixture must contain ContextX without exact heading: {lines!r}",
                )
                _assert(
                    item_ids == ["eval-0001/feasibility/F01"],
                    f"{mode} author_response coverage changed: {item_ids!r}",
                )
            elif mode == "author_snapshot_conflict":
                _assert(content.strip(), f"{mode} proposal_content empty")
                _assert(
                    item_ids == ["eval-0001/feasibility/F01"],
                    f"{mode} author_response coverage changed: {item_ids!r}",
                )
            else:
                _assert(content.strip(), f"{mode} proposal_content empty")
                _assert(
                    item_ids != ["eval-0001/feasibility/F01"],
                    f"{mode} author_response unexpectedly covered required finding",
                )
        eval_tickets = _tickets_for(state, "P-EVALUATION")
        author_tickets = [
            ticket
            for ticket in eval_tickets
            if ticket.get("role") == "pm" or ticket.get("response_kind") == "evaluation_revision"
        ]
        _assert(
            len(author_tickets) == 3,
            f"{mode} author tickets={[t.get('id') for t in author_tickets]!r}",
        )
        author_ids = {str(ticket.get("id")) for ticket in author_tickets}
        _assert(
            all(ticket.get("status") in {"FAILED", "NEEDS_HUMAN"} for ticket in author_tickets),
            f"{mode} author ticket statuses={[t.get('status') for t in author_tickets]!r}",
        )
        _assert(
            sorted(int(ticket.get("attempt_no") or 0) for ticket in author_tickets) == [1, 2, 3],
            f"{mode} author ticket attempts={[t.get('attempt_no') for t in author_tickets]!r}",
        )
        events = _read_events(run_dir)
        author_finished = [
            event
            for event in events
            if event.get("event") == "ticket_finished" and event.get("ticket") in author_ids
        ]
        _assert(
            len(author_finished) == 3
            and all(event.get("status") == "FAILED" for event in author_finished)
            and all(event.get("error") for event in author_finished),
            f"{mode} author ticket_finished mismatch: {author_finished!r}",
        )
        author_derived = [
            event
            for event in events
            if event.get("event") == "outcome_derived" and event.get("ticket") in author_ids
        ]
        _assert(
            len(author_derived) >= 3
            and all(event.get("outcome") == "FAIL_CONTRACT" for event in author_derived),
            f"{mode} author outcome_derived mismatch: {author_derived!r}",
        )
        by_name = _check_common_events(events, run_dir, completed=False)
        _check_evaluation_events(
            by_name,
            rounds=[
                {
                    "evaluation_id": "eval-0001",
                    "round_no": 1,
                    "revision_id": "proposal-0001-r1",
                    "proposal_hash": round1["snapshot_hash"],
                    "outcome": "revise",
                    "rule_id": "R7",
                    "reason_code": "REVISE_BLOCKING_FINDINGS",
                    "decision_id": "evaldec-0001",
                }
            ],
            acceptance=None,
            author_revisions=None,
        )
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-EVALUATION"
        ]
        _assert(
            [event.get("attempt") for event in retries] == [2, 3],
            f"{mode} retry_scheduled mismatch: {retries!r}",
        )
        _check_p_evaluation_derived_events(
            events,
            state,
            attempt_outcomes=["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            ticket_outcomes=[
                "PASS",
                "PASS",
                "PASS",
                "FAIL_CONTRACT",
                "FAIL_CONTRACT",
                "FAIL_CONTRACT",
            ],
        )
        return f"invalid-author-{mode}=ok(author FAILED/FAIL_CONTRACT x3,no-r2,execution_failed)"


class _EmptyGoalEvidencePlanner(PlanningExecutor):
    """Return valid P-GOAL payload but an empty envelope evidence list."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket.get("task_id") != "P-GOAL" and ticket.get("response_kind") != "goal":
            return outcome
        result = dict(outcome["result"])
        result["evidence"] = []
        return dict(outcome, result=result)


def _goal_empty_evidence_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-empty-goal-evidence-") as tmp:
        root = Path(tmp)
        planner = _EmptyGoalEvidencePlanner()
        orchestrator = Orchestrator(
            root / "runs",
            config=load_config(root / "missing.toml"),
            direct_executor=planner,
            doc_verify=PlanningExecutor.verify,
            probe=lambda ticket, run_dir: 0,
        )
        run_dir = orchestrator.run_to_completion("45 empty goal evidence")
        state = _read_json(run_dir / "state.json")
        manifest = _read_json(run_dir / "manifest.json")
        _assert(state.get("status") == "needs_human", f"B7 status={state.get('status')!r}")
        _assert(manifest.get("sealed_at") is None, "B7 run unexpectedly sealed")
        _assert(
            not (run_dir / "targets" / "goal.json").exists(),
            "B7 targets/goal.json created despite empty goal evidence",
        )
        _assert(
            not (run_dir / "targets" / "proposal-0001-r1.md").exists(),
            "B7 snapshot created despite goal failure",
        )
        _assert(
            not (run_dir / "evaluations").exists()
            or not list((run_dir / "evaluations").glob("eval-*")),
            "B7 evaluation directory created despite goal failure",
        )
        _assert(
            not (run_dir / "artifacts" / "task.md").exists(),
            "B7 downstream task.md created despite goal failure",
        )
        goal_task = _task(state, "P-GOAL")
        _assert(
            goal_task.get("status") == "NEEDS_HUMAN",
            f"B7 P-GOAL status={goal_task.get('status')!r}",
        )
        _assert(goal_task.get("attempt") == 3, f"B7 P-GOAL attempt={goal_task.get('attempt')!r}")
        goal_attempts = goal_task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in goal_attempts] == ["FAIL_CONTRACT"] * 3,
            f"B7 P-GOAL attempts={[a.get('outcome') for a in goal_attempts]!r}",
        )
        goal_tickets = _tickets_for(state, "P-GOAL")
        _assert(
            [ticket.get("status") for ticket in goal_tickets]
            == ["FAILED", "FAILED", "NEEDS_HUMAN"],
            f"B7 P-GOAL ticket statuses={[t.get('status') for t in goal_tickets]!r}",
        )
        _assert(not _tickets_for(state, "P-EVALUATION"), "B7 P-EVALUATION dispatched")
        _assert(
            _task(state, "P-PROPOSAL").get("status") in {"BLOCKED", "TODO"},
            f"B7 P-PROPOSAL status={_task(state, 'P-PROPOSAL').get('status')!r}",
        )
        events = _read_events(run_dir)
        finished = [
            event
            for event in events
            if event.get("event") == "ticket_finished" and event.get("task_id") == "P-GOAL"
        ]
        _assert(
            len(finished) == 3
            and all(event.get("status") == "FAILED" for event in finished)
            and all(event.get("error") for event in finished),
            f"B7 P-GOAL ticket_finished mismatch: {finished!r}",
        )
        derived = [
            event
            for event in events
            if event.get("event") == "outcome_derived" and event.get("task_id") == "P-GOAL"
        ]
        _assert(
            [event.get("outcome") for event in derived] == ["FAIL_CONTRACT"] * 3,
            f"B7 P-GOAL outcome_derived mismatch: {derived!r}",
        )
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-GOAL"
        ]
        _assert(
            [event.get("attempt") for event in retries] == [2, 3],
            f"B7 retry_scheduled mismatch: {retries!r}",
        )
        _check_common_events(events, run_dir, completed=False)
        return "empty-goal-evidence=ok(P-GOAL FAIL_CONTRACT x3,no goal.json,downstream blocked)"


class _StaleRequirementRetryPlanner(PlanningExecutor):
    """Fail P-REQUIREMENT once while injecting a newer r2 snapshot before retry."""

    def __init__(self) -> None:
        self.requirement_calls = 0
        self.injected = False

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Any = None,
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket.get("task_id") != "P-REQUIREMENT":
            return outcome
        self.requirement_calls += 1
        if self.requirement_calls != 1:
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        if "document" in payload:
            payload["document"] = "invalid requirement document"
        if "content" in payload:
            payload["content"] = "invalid requirement document"
        result["payload"] = payload
        targets = Path(run_dir) / "targets"
        targets.mkdir(parents=True, exist_ok=True)
        (targets / "proposal-0001-r2.md").write_text(_proposal_doc(2), encoding="utf-8")
        self.injected = True
        return dict(outcome, result=result)


def _requirement_retry_stale_gate_scenario() -> str:
    with tempfile.TemporaryDirectory(prefix="se-verify-45-stale-retry-") as tmp:
        root = Path(tmp)
        planner = _StaleRequirementRetryPlanner()
        orchestrator = Orchestrator(
            root / "runs",
            config=load_config(root / "missing.toml"),
            direct_executor=planner,
            doc_verify=PlanningExecutor.verify,
            probe=lambda ticket, run_dir: 0,
        )
        run_dir = orchestrator.run_to_completion("45 stale acceptance on requirement retry")
        _assert(planner.injected, "B8 stale planner never reached P-REQUIREMENT")
        _assert(
            planner.requirement_calls == 1,
            f"B8 P-REQUIREMENT executed {planner.requirement_calls} times after stale acceptance",
        )
        state = _read_json(run_dir / "state.json")
        manifest = _read_json(run_dir / "manifest.json")
        _assert(state.get("status") == "needs_human", f"B8 status={state.get('status')!r}")
        _assert(manifest.get("sealed_at") is None, "B8 run unexpectedly sealed")
        req_task = _task(state, "P-REQUIREMENT")
        _assert(
            req_task.get("status") == "NEEDS_HUMAN",
            f"B8 P-REQUIREMENT status={req_task.get('status')!r}",
        )
        req_attempts = req_task.get("attempts") or []
        _assert(
            [item.get("outcome") for item in req_attempts] == ["FAIL_CONTRACT"],
            f"B8 P-REQUIREMENT attempts={[a.get('outcome') for a in req_attempts]!r}",
        )
        req_tickets = _tickets_for(state, "P-REQUIREMENT")
        _assert(
            len(req_tickets) == 1,
            f"B8 P-REQUIREMENT tickets={[t.get('id') for t in req_tickets]!r}",
        )
        _assert(
            req_tickets[0].get("attempt_no") == 1,
            f"B8 P-REQUIREMENT retry ticket dispatched: {req_tickets[0]!r}",
        )
        events = _read_events(run_dir)
        config_errors = [
            event
            for event in events
            if event.get("event") == "config_error"
            and event.get("phase") == "dispatch"
            and event.get("code") == "ACCEPTANCE_INVALID"
        ]
        _assert(config_errors, f"B8 missing ACCEPTANCE_INVALID config_error: {events[-10:]!r}")
        _assert(
            str(config_errors[0].get("message") or "").strip(),
            "B8 ACCEPTANCE_INVALID event lacks message",
        )
        _assert(
            not any(
                event.get("event") == "ticket_dispatched"
                and event.get("task_id") == "P-REQUIREMENT"
                and event.get("attempt") == 2
                for event in events
            ),
            "B8 P-REQUIREMENT attempt 2 dispatched despite stale acceptance",
        )
        acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json")
        _assert(
            acceptance["proposal_revision_id"] == "proposal-0001-r1",
            "B8 acceptance changed during stale gate",
        )
        _assert(
            (run_dir / "targets" / "proposal-0001-r2.md").is_file(),
            "B8 injected r2 snapshot missing",
        )
        return "stale-retry=ok(P-REQUIREMENT attempt1 FAIL,attempt2 gate ACCEPTANCE_INVALID)"


def main() -> int:
    try:
        summaries = [
            _default_offline_scenario(),
            _pass_scenario(),
            _revise_pass_scenario(),
            _exhaust_scenario(),
            _multi_round_exec_failure_scenario(),
            _invalid_author_scenario("invalid_author_empty"),
            _invalid_author_scenario("invalid_author_coverage"),
            _invalid_author_scenario("invalid_author_heading"),
            _invalid_author_scenario("author_snapshot_conflict"),
            _goal_empty_evidence_scenario(),
            _requirement_retry_stale_gate_scenario(),
            _resolve_acceptance_public_api(),
            _tampered_acceptance_gate(),
            _technical_exhaustion_gate(),
            _invalid_review_retry_scenario(),
        ]
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#45 unexpected {type(exc).__name__}: {exc}") from exc
    print("OK #45 " + "; ".join(summaries))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
