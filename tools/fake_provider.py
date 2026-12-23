#!/usr/bin/env python3
"""Offline fake Anthropic Messages endpoint for local demos and the desktop E2E.

Every ``POST /v1/messages`` is answered with a deterministic Message envelope.
The endpoint never touches the network and no real API key is involved.

Two families of replies are supported:

* **Planning-only legacy mode** (no JSON Schema in the system prompt): the
  payload comes from ``se.runtime.PlanningExecutor`` — the same reply the #15
  acceptance test uses. Kept unchanged for existing walkthroughs.
* **Structured direct-model mode** (``SE_PROVIDER=1`` against this endpoint):
  the request carries a JSON Schema appended to the system prompt. The fake
  classifies it and renders: discussion speeches, the goal snapshot, planning
  documents (``{artifact, content}``), the deterministic reviewer verdict and
  evaluation review payloads. ``--scenario owner-decision`` makes the
  requirement seat raise one blocking ``owner_decision`` finding in round 1 so
  a run parks at ``waiting_human``; every other seat/round is clean.

Evaluation *author revision* replies (``part_content`` / ``author_response``)
are intentionally outside this fixture: the desktop E2E exercises the
"accept with conditions" path instead of regenerating a proposal.

Usage (terminal A, stays in the foreground)::

    uv run python tools/fake_provider.py --port 41998 --scenario owner-decision

Then in another terminal (PowerShell)::

    $env:SE_PROVIDER="1"
    $env:ANTHROPIC_BASE_URL="http://127.0.0.1:41998"
    $env:ANTHROPIC_API_KEY="test"
    uv run se run --idea "做一个待办清单"

The server prints ``listening on http://127.0.0.1:<port>`` once and one
``REQUEST POST /v1/messages kind=<kind> ...`` line per received call. Ctrl+C
stops it and prints the request count.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from se.runtime import PlanningExecutor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REQUESTS: list[str] = []

#: Planning prompts name their artifact in the system message.
_ARTIFACT_TASKS = {
    "discussion.md": "P-DISCUSSION",
    "proposal.md": "P-PROPOSAL",
    "requirement.md": "P-REQUIREMENT",
    "spec.md": "P-SPEC",
    "design.md": "P-DESIGN",
    "test.md": "P-TEST",
    "task.md": "P-TASK",
}

_SCHEMA_MARKER = (
    "Return only one JSON object that conforms to the JSON Schema below. "
    "Do not add prose or code fences.\n"
)

#: Process-wide scenario selected by ``--scenario`` (read by Handler).
SCENARIO = "clean"


def _extract_schema(system: str) -> dict[str, Any] | None:
    index = system.rfind(_SCHEMA_MARKER)
    if index == -1:
        return None
    try:
        value = json.loads(system[index + len(_SCHEMA_MARKER) :])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _classify(schema: dict[str, Any] | None, system: str, prompt: str) -> str:
    if schema is None:
        return "planning_doc"
    props = schema.get("properties")
    keys = set(props) if isinstance(props, dict) else set()
    if {"claim", "evidence", "risk", "response_to", "stop"} <= keys:
        return "discussion"
    if {"verdict", "rubric"} <= keys:
        return "reviewer"
    if {"confirmed_goals", "decision_criteria"} <= keys or {"goal_id", "confirmed_goals"} <= keys:
        return "goal"
    if {"review_id", "seat", "findings", "prior_finding_reviews"} <= keys:
        return "evaluation_review"
    if "part_content" in keys:
        return "author_part"
    if "author_response" in keys:
        return "author_meta"
    if {"artifact", "content"} <= keys:
        return "doc"
    return "planning_doc"


def _task_id(system: str, prompt: str) -> str:
    """Resolve the planning task from the 15e prompt, else the old ticket JSON."""
    text = f"{system}\n{prompt}"
    patterns = (
        r"本轮只产出 ([a-z-]+\.md)",
        r"artifact\s*必须等于\s*['\"]?([A-Za-z0-9_.-]+\.md)",
        r"请产出\s*([A-Za-z0-9_.-]+\.md)",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match is not None and match.group(1) in _ARTIFACT_TASKS:
            return _ARTIFACT_TASKS[match.group(1)]
    try:
        return str(json.loads(prompt)["task_id"])
    except (KeyError, TypeError, ValueError):
        return "?"


def _render_document(task_id: str) -> dict:
    """Use the official renderer so the fake reply satisfies doc_verify.

    The runtime adapter validates replies against the 15e
    ``{artifact, content}`` schema, so the legacy ``document`` key is renamed
    here instead of being forwarded verbatim.
    """
    with tempfile.TemporaryDirectory(prefix="se-fake-provider-") as tmp:
        outcome = PlanningExecutor().run({"task_id": task_id}, Path(tmp))
    payload = outcome["result"]["payload"]
    assert isinstance(payload, dict), outcome
    if "content" in payload:
        return {"artifact": payload["artifact"], "content": payload["content"]}
    return {"artifact": payload["artifact"], "content": payload["document"]}


def _render_goal(prompt: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="se-fake-provider-") as tmp:
        outcome = PlanningExecutor().run({"response_kind": "goal", "prompt": prompt}, Path(tmp))
    payload = outcome["result"]["payload"]
    assert isinstance(payload, dict), outcome
    return payload


def _discussion_reply(system: str, prompt: str) -> dict:
    """Same deterministic speech as ``PlanningExecutor._discussion_response``."""
    role_match = re.search(r"【角色视角】\s*(pm|architect|planner)", system)
    uid_match = re.search(r"\b((?:pm|architect|planner)-R\d+)\b", prompt)
    role = (
        role_match.group(1)
        if role_match
        else (uid_match.group(1).split("-")[0] if uid_match else "pm")
    )
    round_match = re.search(r"- round:\s*(\d+)", prompt) or re.search(r"-R(\d+)\b", prompt)
    round_no = int(round_match.group(1)) if round_match else 1
    prior = re.findall(r"^###\s+([a-z]+-R\d+)\s*$", prompt, re.M)
    return {
        "claim": f"{role} 主张：第 {round_no} 轮按最小闭环推进。",
        "evidence": [
            {"ref": "docs/spec-execution.md#4.6", "quote": "一次发言 = 一次 discussion 票派发"}
        ],
        "risk": "",
        "response_to": prior[-1] if prior else None,
        "stop": False,
    }


def _proposal_quote(full_text: str) -> str:
    for raw in full_text.splitlines():
        line = raw.strip()
        if len(line) >= 4 and any(ch.isalnum() for ch in line) and line not in {"---", "```"}:
            return line[:80]
    stripped = full_text.strip()
    return stripped[:40] if stripped else "方案全文"


def _binding(prompt: str, label: str) -> Any:
    match = re.search(rf"(?m)^- {re.escape(label)}=(\{{.*\}})\s*$", prompt)
    if match is None:
        raise ValueError(f"missing binding {label}")
    return json.loads(match.group(1))


def _evaluation_review(system: str, prompt: str) -> dict[str, Any]:
    """Render a schema-conforming review from the prompt's output binding."""
    del system
    eid_match = re.search(r'evaluation_id="(eval-\d{4})"', prompt)
    seat_match = re.search(r'seat="(requirement|feasibility|delivery)"', prompt)
    round_match = re.search(r"round_no=(\d+)（整数）", prompt)
    cycle_match = re.search(r'cycle_id="([^"]+)"', prompt)
    review_match = re.search(r'review_id="([^"]+)"', prompt)
    if not (eid_match and seat_match and round_match and cycle_match and review_match):
        raise ValueError("incomplete evaluation binding")
    eid, seat, round_no, cycle_id, review_id = (
        eid_match.group(1),
        seat_match.group(1),
        int(round_match.group(1)),
        cycle_match.group(1),
        review_match.group(1),
    )
    target = _binding(prompt, "target")
    plan_ref = _binding(prompt, "plan_ref")
    revision = target["proposal_revision_id"]
    prior_match = re.search(
        r"prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：(\[.*?\])（每项", prompt
    )
    prior_ids = json.loads(prior_match.group(1)) if prior_match else []
    marker = prompt.find("方案全文：\n")
    end = prompt.find("\n【输出绑定", marker)
    full_text = (
        prompt[marker + len("方案全文：\n") : end if end != -1 else None] if marker != -1 else ""
    )
    quote = _proposal_quote(full_text)

    findings: list[dict[str, Any]] = []
    if SCENARIO == "owner-decision" and round_no == 1 and seat == "requirement":
        findings.append(
            {
                "id": f"{eid}/{seat}/F01",
                "seat": seat,
                "severity": "blocking",
                "kind": "owner_decision",
                "category": "scope_tradeoff",
                "target": {
                    "artifact": "proposal",
                    "revision": revision,
                    "anchor": "方案正文",
                    "quote": quote,
                },
                "claim": "首版是否只交付最小闭环、把批量能力留到后续，需要产品负责人取舍。",
                "evidence": [{"source": "proposal", "ref": revision, "quote": quote}],
                "rationale": "方案把范围收敛到最小闭环，这直接决定首版验收范围，属于产品决策。",
                "missing_material": "",
                "required_change": "请产品负责人确认：带条件接受最小闭环首版，或退回作者补齐范围后重评。",
                "affected_goal_or_rule": "G-01",
                "status": "open",
            }
        )
    prior_reviews = [
        {
            "finding_id": fid,
            "resolution": "resolved",
            "reason": "修订后的方案已覆盖该阻断项的要求。",
            "evidence": [{"source": "proposal", "ref": revision, "quote": quote}],
        }
        for fid in prior_ids
    ]
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": review_id,
        "evaluation_id": eid,
        "cycle_id": cycle_id,
        "round_no": round_no,
        "seat": seat,
        "target": target,
        "plan_ref": plan_ref,
        "status": "complete",
        "findings": findings,
        "prior_finding_reviews": prior_reviews,
        "notes": [],
    }


def _payload(kind: str, system: str, prompt: str) -> dict[str, Any]:
    if kind == "discussion":
        return _discussion_reply(system, prompt)
    if kind == "reviewer":
        return {
            "verdict": "PASSED",
            "rubric": [
                {"item": "offline-e2e", "status": "PASSED", "evidence": "fake provider fixture"}
            ],
        }
    if kind == "goal":
        return _render_goal(prompt)
    if kind == "evaluation_review":
        return _evaluation_review(system, prompt)
    if kind == "doc":
        return _render_document(_task_id(system, prompt))
    if kind == "author_part":
        match = re.search(r"<<<PART\n(.*?)\nPART>>>", prompt, re.S)
        if match is None or not match.group(1).strip():
            raise ValueError("author part block missing")
        return {"part_content": match.group(1)}
    if kind == "author_meta":
        # Not exercised by the desktop E2E (it takes the accept-with-conditions path).
        raise NotImplementedError("author_meta is outside the fake provider fixture scope")
    return _render_document(_task_id(system, prompt))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        system = str(body.get("system", ""))
        prompt = body["messages"][0]["content"]
        schema = _extract_schema(system)
        kind = _classify(schema, system, prompt)
        try:
            payload = _payload(kind, system, prompt)
        except Exception as exc:  # noqa: BLE001 - surface fixture failure to the caller
            line = f"REQUEST POST {self.path} kind={kind} ERROR={exc!r}"
            REQUESTS.append(line)
            print(line, flush=True)
            data = json.dumps(
                {"type": "error", "error": {"type": "invalid_request_error", "message": str(exc)}},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(400)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        detail = []
        if kind == "evaluation_review":
            detail.append(f"seat={payload['seat']}")
            detail.append(f"findings={len(payload['findings'])}")
        elif kind == "planning_doc":
            detail.append(f"task_id={_task_id(system, prompt)}")
        elif kind == "doc":
            detail.append(f"artifact={payload.get('artifact')}")
        line = f"REQUEST POST {self.path} kind={kind}" + (" " + " ".join(detail) if detail else "")
        REQUESTS.append(line)
        print(line, flush=True)

        message = {
            "id": f"msg_fake_{len(REQUESTS)}",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        data = json.dumps(message, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def main(argv: list[str] | None = None) -> int:
    global SCENARIO
    parser = argparse.ArgumentParser(description="离线假 Anthropic Messages 提供方")
    parser.add_argument(
        "--port", type=int, default=41998, help="监听端口（默认 41998；0 表示系统分配）"
    )
    parser.add_argument(
        "--scenario",
        choices=("clean", "owner-decision"),
        default="clean",
        help="clean：全部评审无阻断；owner-decision：requirement 席第 1 轮发一条 blocking owner_decision",
    )
    args = parser.parse_args(argv)
    SCENARIO = args.scenario

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    actual_port = server.server_address[1]
    print(f"listening on http://127.0.0.1:{actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print(f"REQUESTS {len(REQUESTS)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
