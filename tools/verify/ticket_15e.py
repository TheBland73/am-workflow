#!/usr/bin/env python3
"""#15e 验收：规划票的 prompt / schema 与文档/讨论输出契约。

本脚本由建票方编写（D-098），实现方只读。分两段：

- **离线段（默认）**：启动本机假 OpenAI 兼容服务，经公开入口
  ``uv run se run`` 跑一次规划流程。按 #38/#39a 的讨论协议，P-DISCUSSION
  不再是一次文档调用：编排器按 pm -> architect -> planner 派发 3 张真实
  ``discussion`` 票，每张回答一条发言 payload（schema 含 claim / evidence /
  risk / response_to / stop），随后由 runner 自己写 ``artifacts/discussion.md``；
  剩余六张文档票仍按 ``{artifact, content}`` 契约各请求一次。断言
  (a) 3 次讨论请求的 schema 与 6 次文档请求的非空 system +
  ``{artifact: string, content: string}`` schema；(b) 六份 ``content`` 落到
  ``artifacts/<artifact>``（带 provider 标记）、``discussion.md`` 由 runner
  生成且七份 frontmatter 齐全。
- **live 段（``SE_LIVE=1`` 才跑，标 ``pytest.mark.live``）**：用真实
  DeepSeek provider 跑一次，断言 (c) 七份 md 齐全、(d) run 完成（doc_verify
  接受真模型产物）、(e) ``depends_on`` 版本互相一致。不进 CI / 全量 pytest。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from se.evaluation import canonical_hash, content_hash, default_evaluation_plan  # noqa: E402

#: task id, artifact, doc_id/type, role, dependency refs (version rewritten later).
PLANNING = (
    ("P-DISCUSSION", "discussion.md", "discussion", "orchestrator", []),
    ("P-PROPOSAL", "proposal.md", "proposal", "pm", ["discussion@00000000"]),
    (
        "P-REQUIREMENT",
        "requirement.md",
        "requirement",
        "pm",
        ["proposal@00000000", "discussion@00000000"],
    ),
    ("P-SPEC", "spec.md", "spec", "pm", ["requirement@00000000"]),
    ("P-DESIGN", "design.md", "design", "architect", ["spec@00000000"]),
    ("P-TEST", "test.md", "test", "tester", ["spec@00000000"]),
    ("P-TASK", "task.md", "task", "planner", ["design@00000000", "test@00000000"]),
)

#: The six document planning tasks.  P-DISCUSSION stays in ``PLANNING`` because
#: the runner still writes ``discussion.md`` as a planning artifact, but it is
#: answered by three discussion-speech calls instead of one document call.
DOC_PLANNING = tuple(item for item in PLANNING if item[0] != "P-DISCUSSION")
DISCUSSION_ROLES = ("pm", "architect", "planner")
#: Valid single speech payload returned for every discussion request (risk ""
#: and stop false lets three speeches converge after exactly one round).
DISCUSSION_PAYLOAD: dict[str, object] = {
    "claim": "离线假发言：规划流程可走通。",
    "evidence": [{"ref": "D-090", "quote": "verify 必须覆盖 acceptance"}],
    "risk": "",
    "response_to": None,
    "stop": False,
}

#: Fixed headings follow spec-doc-contracts §3 so the existing doc gate accepts
#: the offline documents; the live segment proves real model output passes too.
BODIES = {
    "discussion.md": """## R1

### pm-R1

claim: 离线假文档走通规划契约。
evidence:
- ref: D-090
  quote: verify 必须覆盖 acceptance
risk:
response_to: null
stop: true

### architect-R1

claim: provider 与编排器解耦。
evidence:
- ref: D-100
  quote: 编排器 provider 无关
risk:
response_to: pm-R1
stop: true

### planner-R1

claim: 规划按依赖串行。
evidence:
- ref: spec-orchestrator.md
  quote: doc-*.v1
risk:
response_to: architect-R1
stop: true

## open_questions

无
""",
    "proposal.md": """## Context

离线假 provider 复现 #15e 的规划文档契约。

## Proposed Solution

规划票带 system / prompt / schema，模型返回 artifact + content。

## ROI

一次修复让真实 provider 产出合规文档。

## 决策依据

D-100：provider 适配层独立，编排器不感知协议差异。
""",
    "requirement.md": """## 背景与目标

真模型规划票要能产出合规文档。

## 核心用户故事

### REQ-01

作为操作员，我用真 provider 跑一次 se run 能得到七份规划文档。

## Out of Scope

合并与发布流程。

## 验收标准

### AC-01

七份 artifacts 均带 frontmatter。
""",
    "spec.md": """## 1. 接口定义

planning ticket 携带 system / prompt / schema。

## 2. 业务状态机与规则

draft → approved → frozen。

## 3. 边界条件与错误码

schema 不符 → ProviderError("contract")。
""",
    "design.md": """## 1. 架构总览

se.run → Orchestrator → provider adapter。

## 2. 模块划分与依赖

runtime 适配层与 orchestrator 分离。

## 3. 核心数据结构

{artifact, content}。
""",
    "test.md": """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: se run
expected: completed
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import pathlib, sys; sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)"
""",
    "task.md": """## Phase 1

- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; allowed-files: src/app.py; retry-limit: 3; scope: app -->
""",
}

FAKE_CLI = r"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "15e fake CLI",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""

#: The six document planning requests that may be answered with
#: ``{artifact, content}``.  Discussion speech requests are recorded separately
#: in ``DISCUSSION_REQUESTS`` so counters in scripts reusing this Handler stay
#: stable (one discussion ticket expands into three speech requests).
REQUESTS: list[dict[str, object]] = []
#: Reviewer model calls are recorded separately so the planning assertions above
#: keep seeing exactly the planning requests after the review loop lands.
REVIEW_REQUESTS: list[dict[str, object]] = []
#: The three discussion-speech requests (pm -> architect -> planner) per round.
DISCUSSION_REQUESTS: list[dict[str, object]] = []
#: #45: P-GOAL / evaluator / author-revision requests are recorded separately so
#: the original six-doc and three-discussion counters keep their meaning.
GOAL_REQUESTS: list[dict[str, object]] = []
EVALUATION_REQUESTS: list[dict[str, object]] = []
AUTHOR_REQUESTS: list[dict[str, object]] = []
PROPOSAL_HASHES: dict[str, str] = {}
_LOCK = threading.Lock()
SEATS = ("requirement", "feasibility", "delivery")
SEAT_MARKERS = {
    "requirement": "需求与范围",
    "feasibility": "技术可行性与风险",
    "delivery": "交付与验证",
}


def _goal_payload(idea: str = "offline goal") -> dict[str, object]:
    return {
        "schema_version": "se.evaluation.goal.v1",
        "goal_id": "goal-0001",
        "idea": idea,
        "confirmed_goals": [{"id": "G-01", "statement": "离线验收目标"}],
        "scope": {"in": ["规划与评价链"], "out": ["真实模型联调"]},
        "constraints": [{"id": "CON-01", "statement": "离线确定性验证"}],
        "decision_criteria": [{"id": "DC-01", "statement": "记录可追溯且哈希一致"}],
        "acceptance_expectations": [{"id": "AE-01", "statement": "接受记录门控需求"}],
        "clarifications": [],
        "open_questions": [],
    }


def _json_objects(text: str) -> list[dict[str, object]]:
    decoder = json.JSONDecoder()
    found: list[dict[str, object]] = []

    def collect(value: object) -> None:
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


def _seat_from_prompt(system: str, user: str) -> str:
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
    return "requirement"


def _closest_hash(text: str, needle: str) -> str | None:
    position = text.rfind(needle)
    hashes = [(m.start(), m.group(0)) for m in re.finditer(r"sha256:[0-9a-f]{64}", text)]
    if not hashes:
        return None
    if position == -1:
        return hashes[-1][1]
    return min(hashes, key=lambda item: abs(item[0] - position))[1]


def _evaluation_context(
    system: str, user: str, revision_hashes: dict[str, str] | None = None
) -> dict[str, object]:
    text = f"{system}\n{user}"
    hashes = revision_hashes if revision_hashes is not None else PROPOSAL_HASHES
    objects = _json_objects(text)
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
    revisions = [int(m.group(1)) for m in re.finditer(r"proposal-\d{4}-r(\d+)", text)]
    markers = [int(m.group(1)) for m in re.finditer(r"PROPOSAL-R(\d+)-BODY-MARKER", text)]
    rev_no = max(revisions + markers + [1])
    revision_id = f"proposal-0001-r{rev_no}"
    if request_obj is not None and isinstance(request_obj.get("proposal"), dict):
        revision_id = str(request_obj["proposal"].get("revision_id") or revision_id)
        rev_no = int(request_obj["proposal"].get("revision_no") or rev_no)
    eval_ids = sorted({m.group(0) for m in re.finditer(r"eval-\d{4}", text)})
    evaluation_id = (
        str(request_obj["evaluation_id"])
        if request_obj is not None
        else (eval_ids[-1] if eval_ids else "eval-0001")
    )
    cycle_id = (
        str(request_obj.get("cycle_id"))
        if request_obj is not None
        else ("ecycle-0001" if "ecycle-" not in text else re.search(r"ecycle-\d{4}", text).group(0))
    )
    round_no = int(request_obj["round_no"]) if request_obj is not None else rev_no
    plan_ref: dict[str, object] = {}
    if request_obj is not None and isinstance(request_obj.get("plan_ref"), dict):
        plan_ref = dict(request_obj["plan_ref"])
    if not plan_ref:
        for obj in objects:
            if isinstance(obj.get("plan_id"), str) and isinstance(obj.get("content_hash"), str):
                plan_ref = {"plan_id": obj["plan_id"], "content_hash": obj["content_hash"]}
                break
    if not plan_ref:
        plan_ref = {
            "plan_id": "evalplan-0001",
            "content_hash": canonical_hash(default_evaluation_plan(2)),
        }
    target_hash = hashes.get(revision_id) or _closest_hash(text, revision_id)
    for obj in objects:
        if isinstance(obj.get("content_hash"), str) and obj.get("revision_id") == revision_id:
            target_hash = str(obj["content_hash"])
            break
        target = obj.get("target")
        if (
            isinstance(target, dict)
            and target.get("proposal_revision_id") == revision_id
            and isinstance(target.get("content_hash"), str)
        ):
            target_hash = target["content_hash"]
            break
    if target_hash is None:
        # Default planning flow always uses r1; the hash is remembered when the
        # proposal document reply is produced.
        target_hash = hashes.get("proposal-0001-r1")
    if target_hash is None:
        raise AssertionError("ticket_15e: cannot determine proposal content hash")
    return {
        "seat": _seat_from_prompt(system, user),
        "evaluation_id": evaluation_id,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "revision_id": revision_id,
        "target_hash": target_hash,
        "plan_ref": {
            "plan_id": str(plan_ref.get("plan_id") or "evalplan-0001"),
            "content_hash": str(
                plan_ref.get("content_hash") or canonical_hash(default_evaluation_plan(2))
            ),
        },
    }


def review_payload(
    system: str,
    user: str,
    *,
    revision_hashes: dict[str, str] | None = None,
    findings: list[dict[str, object]] | None = None,
    prior_reviews: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    ctx = _evaluation_context(system, user, revision_hashes)
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": f"{ctx['evaluation_id']}/{ctx['seat']}/R{ctx['round_no']}",
        "evaluation_id": ctx["evaluation_id"],
        "cycle_id": ctx["cycle_id"],
        "round_no": ctx["round_no"],
        "seat": ctx["seat"],
        "target": {
            "proposal_revision_id": ctx["revision_id"],
            "content_hash": ctx["target_hash"],
        },
        "plan_ref": ctx["plan_ref"],
        "status": "complete",
        "findings": list(findings or []),
        "prior_finding_reviews": list(prior_reviews or []),
        "notes": [],
    }


def remember_proposal(artifact: str, content: str) -> None:
    if artifact == "proposal.md":
        PROPOSAL_HASHES["proposal-0001-r1"] = content_hash(content)


def author_payload(system: str, user: str) -> dict[str, object]:
    text = f"{system}\n{user}"
    revisions = [int(m.group(1)) for m in re.finditer(r"proposal-\d{4}-r(\d+)", text)]
    markers = [int(m.group(1)) for m in re.finditer(r"PROPOSAL-R(\d+)-BODY-MARKER", text)]
    if markers:
        new_no = max(markers) + 1
    elif revisions:
        new_no = max(revisions)
    else:
        new_no = 1
    new_id = f"proposal-0001-r{new_no}"
    finding_ids = sorted(set(re.findall(r"eval-\d{4}/[a-z]+/F\d{2,}", text)))
    objects = _json_objects(text)
    for obj in objects:
        if obj.get("schema_version") == "se.evaluation.revision_request.v1":
            items = obj.get("items") or []
            ids = [
                str(item["finding_id"])
                for item in items
                if isinstance(item, dict) and isinstance(item.get("finding_id"), str)
            ]
            if ids:
                finding_ids = ids
            break
    proposal_content = _document("proposal.md", "proposal", "pm", ["discussion@00000000"])
    author_response = {
        "schema_version": "se.evaluation.author_response.v1",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "proposal_revision_id": new_id,
        "human_decision_id": None,
        "items": [
            {
                "finding_id": finding_id,
                "action": "fixed",
                "statement": f"已修复 {finding_id}",
                "evidence": [
                    {
                        "source": "proposal",
                        "ref": f"{new_id}#Proposed Solution",
                        "quote": "已补充",
                    }
                ],
                "change_location": "## Proposed Solution",
            }
            for finding_id in finding_ids
        ],
    }
    return {"proposal_content": proposal_content, "author_response": author_response}


def _is_goal_schema(schema: dict[str, object] | None) -> bool:
    props = schema.get("properties") if isinstance(schema, dict) else None
    keys = set(props) if isinstance(props, dict) else set()
    return {"confirmed_goals", "decision_criteria"} <= keys or (
        {"goal_id", "confirmed_goals"} <= keys
    )


def _is_evaluation_schema(schema: dict[str, object] | None) -> bool:
    props = schema.get("properties") if isinstance(schema, dict) else None
    keys = set(props) if isinstance(props, dict) else set()
    return {"review_id", "seat", "findings", "prior_finding_reviews"} <= keys


def _is_author_schema(schema: dict[str, object] | None) -> bool:
    props = schema.get("properties") if isinstance(schema, dict) else None
    keys = set(props) if isinstance(props, dict) else set()
    return {"proposal_content", "author_response"} <= keys


def _document(artifact: str, doc_id: str, role: str, deps: list[str]) -> str:
    """Render one document with the §3 frontmatter and a per-artifact marker."""
    depends = ", ".join(deps)
    return (
        "---\n"
        f"doc_id: {doc_id}\n"
        f"type: {doc_id}\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        f"depends_on: [{depends}]\n"
        f"author_role: {role}\n"
        "created_at: 2026-12-14T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-fake: {artifact} -->\n\n"
        f"{BODIES[artifact]}"
    )


def _extract_schema(text: str) -> dict[str, object] | None:
    """Find the JSON Schema the adapter appends to the system message."""
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "properties" in value:
            return value
    return None


def _infer_artifact(text: str, index: int) -> str:
    """Pick the document artifact the request asks for, falling back to order."""
    matches = [artifact for _, artifact, *_ in DOC_PLANNING if artifact in text]
    if len(matches) == 1:
        return matches[0]
    return DOC_PLANNING[index % len(DOC_PLANNING)][1]


def _is_discussion_request(system: str, user: str) -> bool:
    """Detect a discussion-speech request (schema or role discussion block).

    The schema is appended to ``system`` by the provider adapter and contains
    quoted ``"claim"`` / ``"response_to"``.  The user prompt may include the
    upstream ``discussion.md`` text of old documents, so raw ``claim:`` in the
    combined text is *not* used for detection.
    """
    if '"claim"' in system or '"response_to"' in system:
        return True
    if "讨论" in system and "发言要求" in system:
        return True
    return "discussion_transcript" in user


def _discussion_role(system: str) -> str | None:
    """Infer which discussion role is speaking from its role prompt block."""
    for role in DISCUSSION_ROLES:
        if f"【角色视角】{role}" in system:
            return role
    return None


def _discussion_schema_ok(schema: dict[str, object]) -> bool:
    """True when *schema* is the strict single-speech schema."""
    properties = schema.get("properties")
    expected = {"claim", "evidence", "risk", "response_to", "stop"}
    if not isinstance(properties, dict) or set(properties) != expected:
        return False
    required = schema.get("required")
    return isinstance(required, list) and set(required) == expected


def _is_review_request(system: str, user: str) -> bool:
    """Detect reviewer calls (``verdict`` schema and/or reviewer role prompt)."""
    combined = f"{system}\n{user}"
    if '"verdict"' in combined:
        return True
    if "reviewer（审查者）" in system or "只读审查 diff" in system:
        return True
    return "verdict" in system and "rubric" in system


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = body.get("messages") or []
        system = messages[0].get("content", "") if messages else ""
        user = messages[1].get("content", "") if len(messages) > 1 else ""
        combined = f"{system}\n{user}"
        schema = _extract_schema(system)
        new_payload: dict[str, object] | None = None
        new_reply_id: str | None = None
        if _is_goal_schema(schema):
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            payload_goal = _goal_payload(
                idea_match.group(1).strip() if idea_match else "offline goal"
            )
            with _LOCK:
                GOAL_REQUESTS.append(
                    {
                        "model": body.get("model"),
                        "system": system,
                        "user": user,
                        "schema": schema,
                    }
                )
            new_payload, new_reply_id = payload_goal, "chatcmpl-15e-goal"
        elif _is_evaluation_schema(schema):
            payload_review = review_payload(system, user)
            with _LOCK:
                EVALUATION_REQUESTS.append(
                    {
                        "model": body.get("model"),
                        "system": system,
                        "user": user,
                        "schema": schema,
                        "response": payload_review,
                    }
                )
            new_payload, new_reply_id = payload_review, "chatcmpl-15e-eval"
        elif _is_author_schema(schema):
            payload_author = author_payload(system, user)
            with _LOCK:
                AUTHOR_REQUESTS.append(
                    {
                        "model": body.get("model"),
                        "system": system,
                        "user": user,
                        "schema": schema,
                    }
                )
            new_payload, new_reply_id = payload_author, "chatcmpl-15e-author"
        if new_payload is not None:
            reply = {
                "id": new_reply_id,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model") or "offline-doc-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(new_payload, ensure_ascii=False),
                        },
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
            return
        if _is_review_request(system, user):
            # Reviewer flow (ticket #30) reuses this fake provider from #15e;
            # answer with a valid PASSED payload without disturbing REQUESTS.
            payload = {
                "verdict": "PASSED",
                "rubric": [
                    {
                        "item": "offline reviewer stub",
                        "status": "PASSED",
                        "evidence": "shared offline fake provider",
                    }
                ],
            }
            with _LOCK:
                REVIEW_REQUESTS.append(
                    {
                        "model": body.get("model"),
                        "system": system,
                        "user": user,
                        "response_format": body.get("response_format"),
                    }
                )
            reply = {
                "id": "chatcmpl-15e-review",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model") or "offline-doc-model",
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
            data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if _is_discussion_request(system, user):
            # Discussion protocol (#38/#39a): every speech request is answered
            # with a single valid speech payload; the runner writes
            # artifacts/discussion.md after the three speeches.
            with _LOCK:
                DISCUSSION_REQUESTS.append(
                    {
                        "system": system,
                        "user": user,
                        "response_format": body.get("response_format"),
                        "artifact": "discussion.md",
                        "role": _discussion_role(system),
                        "schema": _extract_schema(system),
                    }
                )
            payload: dict[str, object] = dict(DISCUSSION_PAYLOAD)
            reply_id = "chatcmpl-15e-discussion"
        else:
            with _LOCK:
                index = len(REQUESTS)
                artifact = _infer_artifact(combined, index)
                REQUESTS.append(
                    {
                        "system": system,
                        "user": user,
                        "response_format": body.get("response_format"),
                        "artifact": artifact,
                        "schema": _extract_schema(system),
                    }
                )
            entry = next(item for item in DOC_PLANNING if item[1] == artifact)
            content = _document(artifact, entry[2], entry[3], list(entry[4]))
            remember_proposal(artifact, content)
            payload = {
                "artifact": artifact,
                "content": content,
            }
            reply_id = "chatcmpl-15e"
        reply = {
            "id": reply_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "offline-doc-model",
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
        data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def _write_fake_cli(work: Path) -> Path:
    script = work / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    return script


def _write_config(work: Path, *, base_url: str, name: str, key_env: str, cli: Path) -> Path:
    config = work / "se.toml"
    config.write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                f"name = {json.dumps(name)}",
                f"api_key_env = {json.dumps(key_env)}",
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(cli))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run_se(work: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "15e：规划契约"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _run_id(proc: subprocess.CompletedProcess[str]) -> str | None:
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n"), "artifact 缺少 frontmatter 起始行"
    end = text.find("\n---", 4)
    assert end != -1, "artifact 缺少 frontmatter 结束行"
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def _deps(fields: dict[str, str]) -> list[str]:
    raw = fields.get("depends_on", "")
    assert raw.startswith("[") and raw.endswith("]"), f"depends_on 不是列表：{raw!r}"
    return [item.strip() for item in raw[1:-1].split(",") if item.strip()]


def _schema_ok(schema: dict[str, object]) -> bool:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or set(properties) != {"artifact", "content"}:
        return False
    return all(
        isinstance(properties[key], dict) and properties[key].get("type") == "string"
        for key in ("artifact", "content")
    )


def offline_segment() -> None:
    with _LOCK:
        REQUESTS.clear()
        DISCUSSION_REQUESTS.clear()
        REVIEW_REQUESTS.clear()
        GOAL_REQUESTS.clear()
        EVALUATION_REQUESTS.clear()
        AUTHOR_REQUESTS.clear()
        PROPOSAL_HASHES.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-15e-") as tmp:
            work = Path(tmp)
            cli = _write_fake_cli(work)
            _write_config(
                work, base_url=base_url, name="offline-doc-model", key_env="SE_FAKE_KEY", cli=cli
            )
            env = os.environ.copy()
            env["SE_PROVIDER"] = "1"
            env["SE_MODEL_PROVIDER"] = "openai"
            env["SE_FAKE_KEY"] = "offline-test-key"
            for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(stale, None)
            proc = _run_se(work, env, timeout=180)

            with _LOCK:
                requests = list(REQUESTS)
                discussion_requests = list(DISCUSSION_REQUESTS)
                goal_requests = list(GOAL_REQUESTS)
                evaluation_requests = list(EVALUATION_REQUESTS)
                author_requests = list(AUTHOR_REQUESTS)
            assert len(goal_requests) == 1, (
                f"(a) 期望 1 次 P-GOAL 目标请求，只收到 {len(goal_requests)} 次；"
                f"se run 退出码 {proc.returncode}；stderr 末尾：{proc.stderr.strip()[-400:]}"
            )
            assert len(evaluation_requests) == 3, (
                f"(a) 期望 3 次评审席位请求，只收到 {len(evaluation_requests)} 次；"
                f"se run 退出码 {proc.returncode}；stderr 末尾：{proc.stderr.strip()[-400:]}"
            )
            assert not author_requests, (
                f"(a) 首轮通过不应调用作者修订，实际 {len(author_requests)} 次"
            )
            assert len(discussion_requests) == len(DISCUSSION_ROLES), (
                f"(a) 期望 {len(DISCUSSION_ROLES)} 次讨论发言请求（pm -> architect -> planner），"
                f"只收到 {len(discussion_requests)} 次；se run 退出码 {proc.returncode}；"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}"
            )
            assert len(requests) == len(DOC_PLANNING), (
                f"(a) 期望 {len(DOC_PLANNING)} 次文档请求（讨论外），只收到 {len(requests)} 次；"
                f"se run 退出码 {proc.returncode}；stderr 末尾：{proc.stderr.strip()[-400:]}"
            )

            for index, (task_id, artifact, _doc_id, _role, _deps_) in enumerate(DOC_PLANNING):
                request = requests[index]
                system = str(request["system"])
                user = str(request["user"])
                combined = f"{system}\n{user}"
                assert system.strip(), f"(a) 第 {index + 1} 张文档票（{task_id}）system 为空"
                assert request["response_format"] == {"type": "json_object"}, (
                    f"(a) 第 {index + 1} 张文档票（{task_id}）没有 json_object 输出约束："
                    f"{request['response_format']!r}"
                )
                schema = request["schema"]
                assert isinstance(schema, dict) and _schema_ok(schema), (
                    f"(a) 第 {index + 1} 张文档票（{task_id}）的输出 schema 不是 "
                    f"{{artifact: string, content: string}}：{schema!r}"
                )
                assert artifact in combined, (
                    f"(a) 第 {index + 1} 张文档票（{task_id}）的 prompt 没有指明 artifact {artifact}"
                )

            for index, expected_role in enumerate(DISCUSSION_ROLES):
                request = discussion_requests[index]
                system = str(request["system"])
                assert system.strip(), (
                    f"(a) 第 {index + 1} 次讨论请求（{expected_role}）system 为空"
                )
                assert request["response_format"] == {"type": "json_object"}, (
                    f"(a) 第 {index + 1} 次讨论请求（{expected_role}）没有 json_object 输出约束："
                    f"{request['response_format']!r}"
                )
                schema = request["schema"]
                assert isinstance(schema, dict) and _discussion_schema_ok(schema), (
                    f"(a) 第 {index + 1} 次讨论请求（{expected_role}）的输出 schema 不是 "
                    f"含 claim/evidence/risk/response_to/stop 的发言 schema：{schema!r}"
                )
                assert '"claim"' in system and '"response_to"' in system, (
                    f"(a) 第 {index + 1} 次讨论请求（{expected_role}）的 system 未附加发言 schema"
                )
                assert "讨论" in system and "发言要求" in system, (
                    f"(a) 第 {index + 1} 次讨论请求（{expected_role}）缺少讨论角色提示块"
                )
                assert f"【角色视角】{expected_role}" in system, (
                    f"(a) 第 {index + 1} 次讨论请求的发言角色不是 {expected_role}（应按 "
                    f"pm -> architect -> planner 顺序）：{system[:120]!r}"
                )

            run_id = _run_id(proc)
            assert run_id is not None, (
                f"(b) se run 没有打印 run-id；退出码 {proc.returncode}；"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}"
            )
            run_dir = work / "runs" / run_id
            assert run_dir.is_dir(), f"(b) run 目录不存在：{run_dir}"

            artifacts = run_dir / "artifacts"
            for artifact in (item[1] for item in PLANNING):
                path = artifacts / artifact
                assert path.is_file(), f"(b) 缺少产物 {artifact}"
                text = path.read_text(encoding="utf-8")
                if artifact != "discussion.md":
                    assert f"<!-- offline-fake: {artifact} -->" in text, (
                        f"(b) {artifact} 的内容不是 provider 返回的 content"
                    )
                else:
                    # discussion.md is written by the runner from the three
                    # speech payloads, so it must not rely on a provider marker.
                    body = text[text.find("\n---", 4) + 4 :].strip()
                    assert body, f"(b) discussion.md 只有 frontmatter、正文为空：{text!r}"
                fields = _frontmatter(text)
                for key in ("doc_id", "type", "doc_status", "version", "depends_on"):
                    assert key in fields, f"(b) {artifact} 的 frontmatter 缺少 {key}"

            print(
                "OK offline",
                run_id,
                f"discussion_requests={len(discussion_requests)}",
                f"doc_requests={len(requests)}",
                f"artifacts={len(list(artifacts.glob('*.md')))}",
            )
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.live
def live_segment() -> None:
    enabled = os.environ.get("SE_PROVIDER", "").strip().lower()
    assert enabled in {"1", "true", "yes", "on"}, "live 段需要 SE_PROVIDER=1（D-099 的显式开关）"
    key_env = "DEEPSEEK_API_KEY"
    assert os.environ.get(key_env), f"live 段需要环境变量 {key_env}"

    with tempfile.TemporaryDirectory(prefix="se-verify-15e-live-") as tmp:
        work = Path(tmp)
        cli = _write_fake_cli(work)
        _write_config(
            work,
            base_url="https://api.deepseek.com/v1",
            name="deepseek-chat",
            key_env=key_env,
            cli=cli,
        )
        env = os.environ.copy()
        env["SE_PROVIDER"] = "1"
        env["SE_MODEL_PROVIDER"] = "openai"
        proc = _run_se(work, env, timeout=1800)
        assert proc.returncode == 0, (
            f"(c)(d) 真 provider run 退出码 {proc.returncode}；"
            f"stderr 末尾：{proc.stderr.strip()[-800:]}"
        )
        run_id = _run_id(proc)
        assert run_id is not None, f"(c) se run 没有打印 run-id：{proc.stdout!r}"
        run_dir = work / "runs" / run_id
        state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        assert state["status"] == "completed", (
            f"(c)(d) run 状态 {state['status']!r}，规划 gate 没有接受真模型产物"
        )

        artifacts = run_dir / "artifacts"
        versions: dict[str, str] = {}
        documents: dict[str, dict[str, str]] = {}
        for _task_id, artifact, doc_id, _role, _deps_ in PLANNING:
            path = artifacts / artifact
            assert path.is_file(), f"(c) 缺少真模型产物 {artifact}"
            text = path.read_text(encoding="utf-8")
            fields = _frontmatter(text)
            for key in ("doc_id", "type", "doc_status", "version", "depends_on"):
                assert key in fields, f"(c) {artifact} 的 frontmatter 缺少 {key}"
            assert fields["doc_status"] == "frozen", f"(c)(d) {artifact} 未冻结"
            assert fields["doc_id"] == doc_id, f"(c) {artifact} 的 doc_id 是 {fields['doc_id']!r}"
            versions[doc_id] = fields["version"]
            documents[doc_id] = fields

        for doc_id, fields in documents.items():
            for ref in _deps(fields):
                name, separator, version = ref.partition("@")
                assert separator and version, f"(e) {doc_id} 的 depends_on 缺版本：{ref!r}"
                assert name in versions, f"(e) {doc_id} 依赖未知文档 {name!r}"
                assert versions[name] == version, (
                    f"(e) {doc_id} 依赖 {name}@{version}，但 {name} 当前 version 是 "
                    f"{versions[name]}"
                )

        print("OK live", run_id, f"artifacts={len(versions)}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    offline_segment()
    if os.environ.get("SE_LIVE", "").strip() == "1":
        live_segment()
    else:
        print("SKIP live：设置 SE_LIVE=1（同时 SE_PROVIDER=1 与 DEEPSEEK_API_KEY）后运行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
