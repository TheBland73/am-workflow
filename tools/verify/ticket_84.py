#!/usr/bin/env python3
"""Ticket #84 independent end-to-end regression: long-proposal linked recovery.

Drives the real resident state machine through package-root public entry points
(``se``) with an offline fake model client / planning executor.  This file does
not import ``se._internal`` modules and does not call private helpers as a
substitute for the state machine.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from se import DirectModelExecutor, Orchestrator, PlanningExecutor, load_config  # noqa: E402

CTX = ROOT / ".se" / "ctx" / "84"
STAMP = f"{int(time.time())}-{os.getpid()}"
CASE = CTX / "runs" / f"case-{STAMP}"
RUNS = CASE / "runs"
LIMIT = 1000
IDEAL_BYTES = 36900
IDEA = "面向离线长方案的三票联动恢复回归：保留完整提案、修订片段与人工决策证据"
REASON1 = "需要补齐预算校验与失败恢复约束"
REQ1 = "在 Proposed Solution 中补充预算校验，并保留失败片段恢复语义"
REASON2 = "作者修订技术失败耗尽后，恢复同一 pending request_revision 与已完成草稿，仅重试未完成片段"
FINDING_ID = "eval-0001/requirement/F01"
QUOTE0 = "## Proposed Solution"
HEADINGS = ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")


def norm(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text("utf-8").splitlines()
        if line
    ]


def make_long_proposal() -> str:
    """~36.9KB proposal with four required H2 headings and deterministic prose."""
    front = (
        "---\n"
        "type: proposal\n"
        "doc_id: proposal-0001\n"
        "doc_status: draft\n"
        "version: draft\n"
        "depends_on: []\n"
        "author_role: pm\n"
        "created_at: 2026-01-01T00:00:00Z\n"
        "---\n"
    )
    intro = {
        "## Context": "长方案背景与现场约束：",
        "## Proposed Solution": "修订主体：预算校验、状态持久化、片段恢复与人工决策闭环。",
        "## ROI": "收益与成本：离线可复现，减少人工重复审阅与重试成本。",
        "## 决策依据": "决策记录：以公开状态、事件和快照为唯一证据链。",
    }
    sections: list[str] = []
    for si, heading in enumerate(HEADINGS):
        paragraphs = [intro[heading]]
        for pi in range(1, 22):
            marker = f"【{heading[3:]}-P{pi:02d}】"
            paragraphs.append(
                marker
                + f"场景段落 {si + 1}.{pi:02d}：在隔离运行目录内验证提案快照、评价发现、"
                + "人工请求修订、作者分段响应、草稿恢复与接受记录之间的一致性；"
                + "所有观察均来自公开入口、落盘 JSON 与事件日志。"
                + "该段同时承载长上下文载荷，用于触发较小片段预算下的多片段修订，"
                + "并保留足够的语义锚点以便逐段校验内容未被遗漏。"
            )
        sections.append(heading + "\n\n" + "\n\n".join(paragraphs) + "\n")
    text = front + "\n".join(sections)
    # Tune only the final ordinary paragraph so the UTF-8 payload is close to 36.9KB.
    while len(text.encode("utf-8")) < IDEAL_BYTES - 180:
        text = (
            text.rstrip("\n") + "\n\n补充验收说明：保留每个片段的原文约束、证据引用与回滚边界。\n"
        )
    tail_add = IDEAL_BYTES - len(text.encode("utf-8"))
    if tail_add > 0:
        filler = "校验"
        text = (
            text.rstrip("\n")
            + " "
            + (filler * ((tail_add // len(filler.encode("utf-8"))) + 1))[: tail_add // 3]
            + "\n"
        )
    return text


def split_fragments(text: str, limit: int) -> list[tuple[str, str]]:
    """Independent oracle for the documented bounded fragment partition."""
    normalized = norm(text)
    lines = normalized.splitlines(keepends=True)
    seen: list[int] = []
    seen_headings: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped in HEADINGS and stripped not in seen_headings:
            seen.append(i)
            seen_headings.append(stripped)
    indices = sorted(seen)
    if len(indices) != 4:
        raise AssertionError(f"long proposal needs four distinct H2 headings, got {indices}")
    out: list[tuple[str, str]] = []
    for pos, idx in enumerate(indices):
        heading = lines[idx].strip()
        end_line = indices[pos + 1] if pos + 1 < len(indices) else len(lines)
        body = "".join(lines[idx + 1 : end_line])
        cut = 0
        while cut < len(body):
            end = min(cut + limit, len(body))
            if end < len(body):
                for sep in ("\n\n", "\n", " "):
                    found = body.rfind(sep, cut, end)
                    while found >= cut and not body[cut : found + len(sep)].strip():
                        found = body.rfind(sep, cut, found)
                    if found >= cut:
                        end = found + len(sep)
                        break
            out.append((heading, body[cut:end]))
            cut = end
    return out


def assemble(parts: list[tuple[str, str]], revised: Mapping[int, str]) -> str:
    text = norm(INITIAL)
    lines = text.splitlines(keepends=True)
    first = next(i for i, line in enumerate(lines) if line.strip() == HEADINGS[0])
    out = ["".join(lines[:first])]
    prev: str | None = None
    for no, (heading, _original) in enumerate(parts, 1):
        if heading != prev:
            if not out[-1].endswith("\n"):
                out.append("\n")
            out.append(heading + "\n")
            prev = heading
        if not out[-1].endswith("\n"):
            out.append("\n")
        out.append(revised[no])
    return "".join(out)


def revised_fragment(no: int, heading: str, original: str) -> str:
    mark = f"[r2修订·{heading[3:]}·片段{no:02d}]"
    if len(original) <= len(mark):
        raise AssertionError("fragment unexpectedly tiny")
    return mark + original[len(mark) :]


def fragment_part_no_from_text(prompt: str) -> int | None:
    match = re.search(r"本章只修订|本次只修订章节《(.+?)》的第 (\d+)/(\d+) 个片段。", prompt)
    return int(match.group(2)) if match else None


class Checks:
    def __init__(self) -> None:
        self.scenarios: list[str] = []
        self.count = 0

    def step(self, name: str) -> None:
        self.scenarios.append(name)
        print(f"[scenario {len(self.scenarios):02d}] {name}", flush=True)

    def check(self, condition: Any, message: str) -> None:
        self.count += 1
        if not condition:
            raise AssertionError(message)


CHK = Checks()


class FakeLLM:
    def __init__(self) -> None:
        self.messages = self
        self.run_dir: Path | None = None
        self.part_calls: list[dict[str, Any]] = []
        self.meta_calls: list[dict[str, Any]] = []
        self.p3_calls = 0
        self.ticket_calls: list[dict[str, Any]] = []
        self.artifact_at_review2: str | None = None

    def locate(self) -> Path:
        if self.run_dir is None:
            found = sorted(RUNS.rglob("state.json"))
            if not found:
                raise RuntimeError("run state.json not created yet")
            self.run_dir = found[0].parent
        return self.run_dir

    def create(
        self, *, model: str, max_tokens: int, messages: Any, system: Any = None, **kwargs: Any
    ) -> Any:
        del model, max_tokens, system, kwargs
        prompt = messages[-1]["content"] if messages else ""
        if "本次只修订章节《" in prompt:
            return self._part(prompt)
        if "修订后的完整提案（只读参考" in prompt and "【输出绑定" in prompt:
            return self._meta(prompt)
        self.ticket_calls.append({"kind": "unexpected", "prompt_head": prompt[:120]})
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text="{}")]
        )

    def _part(self, prompt: str) -> Any:
        match = re.search(r"本次只修订章节《(.+?)》的第 (\d+)/(\d+) 个片段。", prompt)
        if not match:
            raise RuntimeError("author part prompt missing fragment marker")
        heading, no, total = match.group(1), int(match.group(2)), int(match.group(3))
        body_match = re.search(r"<<<PART\n(.*?)\nPART>>>", prompt, re.S)
        if not body_match:
            raise RuntimeError("author part prompt missing PART delimiters")
        original = body_match.group(1)
        run_dir = self.locate()
        draft_path = run_dir / "evaluations" / "eval-0001" / "author-draft.json"
        saved_before: list[int] = []
        if draft_path.is_file():
            saved_before = sorted(int(p["part_no"]) for p in read_json(draft_path).get("parts", []))
        oracle_heading, oracle = ORACLE[no - 1]
        CHK.check(
            heading == oracle_heading,
            f"part prompt heading {heading!r} matches oracle position {no}",
        )
        oracle_match = original == oracle
        human = re.search(r'"human_decision_id":\s*"([^"]+)"', prompt)
        call = {
            "heading": heading,
            "part_no": no,
            "total": total,
            "human_decision_id": human.group(1) if human else None,
            "saved_before": saved_before,
            "oracle_original_match": oracle_match,
            "original": original,
            "ticket_response_kind": "evaluation_author_part",
        }
        response: Any
        if no == 3:
            self.p3_calls += 1
            if self.p3_calls == 1:
                call.update(outcome="stop:length", text='{"part_content": "未完成的截断片段')
                response = SimpleNamespace(
                    stop_reason="max_tokens",
                    content=[SimpleNamespace(type="text", text=call["text"])],
                )
            elif self.p3_calls == 2:
                call.update(outcome="json_error", text='{"part_content": "未闭合')
                response = SimpleNamespace(
                    stop_reason="end_turn",
                    content=[SimpleNamespace(type="text", text=call["text"])],
                )
            elif self.p3_calls == 3:
                call.update(outcome="contract_overlong")
                payload = {"part_content": "超" * (LIMIT + 1)}
                response = SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(type="text", text=json.dumps(payload, ensure_ascii=False))
                    ],
                )
            else:
                revised = revised_fragment(no, heading, original)
                call.update(outcome="ok", revised=revised, marker=revised[: revised.find("]") + 1])
                payload = {"part_content": revised}
                response = SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(type="text", text=json.dumps(payload, ensure_ascii=False))
                    ],
                )
        else:
            revised = revised_fragment(no, heading, original)
            call.update(outcome="ok", revised=revised, marker=revised[: revised.find("]") + 1])
            payload = {"part_content": revised}
            response = SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(type="text", text=json.dumps(payload, ensure_ascii=False))
                ],
            )
        self.part_calls.append(call)
        return response

    def _meta(self, prompt: str) -> Any:
        run_dir = self.locate()
        draft_path = run_dir / "evaluations" / "eval-0001" / "author-draft.json"
        r2_path = run_dir / "targets" / "proposal-0001-r2.md"
        artifact = run_dir / "artifacts" / "proposal.md"
        line = re.search(r"- author_response 固定字段必须逐字等于：(\{[^\n]+\})", prompt)
        if not line:
            raise RuntimeError("author meta prompt missing bound fields")
        bound = json.loads(line.group(1))
        required_line = re.search(r"- items\[\]\.finding_id 必须恰好覆盖：(\[[^\n]+\])（", prompt)
        if not required_line:
            raise RuntimeError("author meta prompt missing required finding list")
        required = json.loads(required_line.group(1))
        human = re.search(r'"human_decision_id":\s*"([^"]+)"', prompt)
        first_success = next((c for c in self.part_calls if c.get("outcome") == "ok"), None)
        quote = first_success["marker"] if first_success else QUOTE0
        response = {
            **bound,
            "items": [
                {
                    "finding_id": finding_id,
                    "action": "fixed",
                    "statement": "已补齐预算校验与失败恢复约束，逐项响应 finding。",
                    "evidence": [
                        {
                            "source": "proposal",
                            "ref": "proposal-0001-r2#Context",
                            "quote": quote,
                        }
                    ],
                    "change_location": "## Context、## Proposed Solution、## ROI、## 决策依据（修订片段）",
                }
                for finding_id in required
            ],
        }
        payload = {"author_response": response}
        self.meta_calls.append(
            {
                "bound": bound,
                "required": required,
                "human_decision_id": human.group(1) if human else None,
                "draft_exists_before": draft_path.exists(),
                "r2_exists_before": r2_path.exists(),
                "artifact_before": artifact.read_text("utf-8") if artifact.is_file() else None,
                "response": response,
            }
        )
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(payload, ensure_ascii=False))],
        )


def finding() -> dict[str, Any]:
    return {
        "id": FINDING_ID,
        "seat": "requirement",
        "severity": "blocking",
        "kind": "owner_decision",
        "category": "scope",
        "claim": "需要人工决定是否修订",
        "evidence": [{"source": "proposal", "ref": "proposal-0001-r1#Solution", "quote": QUOTE0}],
        "rationale": "长方案含可修订预算约束，需 owner 决定。",
        "missing_material": "",
        "required_change": REQ1,
        "affected_goal_or_rule": "G-01",
        "target": {
            "artifact": "proposal",
            "revision": "proposal-0001-r1",
            "anchor": QUOTE0,
            "quote": QUOTE0,
        },
        "status": "open",
    }


class OfflinePlanner(PlanningExecutor):
    def __init__(self, llm: FakeLLM) -> None:
        super().__init__()
        self.llm = llm
        self.review_calls: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if on_start is not None:
            on_start(0)
        kind = ticket.get("response_kind")
        eid = ticket.get("evaluation_id")
        if kind is None and ticket.get("kind") in {"coding", "test-code"}:
            # Offline stand-in for the downstream runtime/implementation phase.
            # Only the isolated per-ticket worktree is touched.
            worktree = Path(str(ticket["worktree"])).resolve()
            changed: list[str] = []
            for rel in ticket.get("allowed_files") or []:
                target = (worktree / str(rel)).resolve()
                target.relative_to(worktree)
                target.parent.mkdir(parents=True, exist_ok=True)
                old = target.read_text("utf-8") if target.is_file() else ""
                marker = f"# offline-fake-executor {ticket.get('task_id')} attempt {ticket.get('attempt_no')}\n"
                if marker not in old:
                    if old and not old.endswith("\n"):
                        old += "\n"
                    target.write_text(old + marker, encoding="utf-8")
                changed.append(Path(str(rel)).as_posix())
            return {
                "returncode": 0,
                "pid": None,
                "result": {
                    "files_modified": changed,
                    "evidence": [
                        {"type": "file", "ref": ref, "summary": "offline deterministic change"}
                        for ref in changed
                    ],
                    "payload": {
                        "summary": "offline fake executor implementation",
                        "task_id": ticket.get("task_id"),
                    },
                    "self_report": "offline fake executor",
                },
            }
        if kind == "evaluation_review":
            artifact = run_dir / "artifacts" / "proposal.md"
            snapshot = artifact.read_text("utf-8") if artifact.is_file() else None
            self.review_calls.append(
                {"evaluation_id": eid, "round_no": ticket.get("round_no"), "artifact": snapshot}
            )
            if eid == "eval-0002" and self.llm.artifact_at_review2 is None:
                self.llm.artifact_at_review2 = snapshot
        out: Any = copy.deepcopy(super().run(ticket, run_dir))
        if ticket.get("task_id") == "P-PROPOSAL" and ticket.get("node_id") == "N_proposal_execute":
            out["result"]["payload"]["document"] = INITIAL
        if (
            kind == "evaluation_review"
            and eid == "eval-0001"
            and ticket.get("round_no") == 1
            and ticket.get("evaluation_seat") == "requirement"
        ):
            payload = out["result"]["payload"]
            payload["findings"] = [finding()]
            payload["notes"] = ["离线联动回归：注入唯一 blocking owner_decision finding。"]
        return out


class RouterExecutor:
    def __init__(self, llm: FakeLLM, direct: DirectModelExecutor, planner: OfflinePlanner) -> None:
        self.llm, self.direct, self.planner = llm, direct, planner

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Any:
        kind = ticket.get("response_kind")
        self.llm.ticket_calls.append(
            {
                "kind": kind,
                "ticket": ticket.get("id"),
                "evaluation_id": ticket.get("evaluation_id"),
                "attempt_no": ticket.get("attempt_no"),
                "part_no": ticket.get("evaluation_part_no"),
                "human_decision_id": ticket.get("human_decision_id"),
            }
        )
        if kind in {"evaluation_author_part", "evaluation_author_meta", "evaluation_revision"}:
            return self.direct.run(ticket, run_dir, on_start=on_start)
        return self.planner.run(ticket, run_dir, on_start=on_start)


class Driver:
    def __init__(self, run_dir: Path, box: dict[str, Any]) -> None:
        self.run_dir, self.box = run_dir, box

    def read_state(self) -> dict[str, Any]:
        return read_json(self.run_dir / "state.json")

    def task(self, state: Mapping[str, Any]) -> dict[str, Any]:
        return next(t for t in state["tasks"] if t["id"] == "P-EVALUATION")

    def wait(
        self, predicate: Callable[[dict[str, Any]], bool], what: str, timeout: float = 25.0
    ) -> dict[str, Any]:
        deadline = time.time() + timeout
        last: dict[str, Any] | None = None
        while time.time() < deadline:
            if self.box.get("error"):
                raise AssertionError(
                    f"run thread raised while waiting for {what}: {self.box['error']}"
                )
            try:
                last = self.read_state()
            except (OSError, json.JSONDecodeError):
                time.sleep(0.01)
                continue
            if predicate(last):
                return last
            if self.box["done"].is_set():
                raise AssertionError(
                    f"run thread returned before {what}; state.status={last.get('status')}, "
                    f"task.status={self.task(last).get('status')}, attempts={self.task(last).get('attempts')}"
                )
            time.sleep(0.008)
        tail = read_events(self.run_dir)[-12:] if (self.run_dir / "events.jsonl").is_file() else []
        raise AssertionError(
            f"timeout waiting for {what}; state={json.dumps(last, ensure_ascii=False)[:2000]} events_tail={tail}"
        )

    def submit(self, name: str, payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        control = self.run_dir / "control"
        target = control / name
        tmp = control / f".{name}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
        done = control / "done" / name
        rejected = control / "rejected" / (Path(name).stem + ".reason.json")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if done.exists():
                return read_json(done)
            if rejected.exists():
                raise AssertionError(f"control {name} rejected: {rejected.read_text('utf-8')}")
            if self.box.get("error"):
                raise AssertionError(
                    f"run thread failed while handling {name}: {self.box['error']}"
                )
            time.sleep(0.01)
        raise AssertionError(
            f"control {name} not consumed; state.status={self.read_state().get('status')}"
        )


def task_or_empty(state: Mapping[str, Any]) -> dict[str, Any]:
    return next((t for t in state.get("tasks", []) if t.get("id") == "P-EVALUATION"), {})


def task_of(state: Mapping[str, Any]) -> dict[str, Any]:
    return next(t for t in state["tasks"] if t["id"] == "P-EVALUATION")


def tickets_by_id(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in state["tickets"]}


def find_provider_failure(state: Mapping[str, Any], ticket_id: str) -> dict[str, Any]:
    return tickets_by_id(state)[ticket_id]


def check_failure_records(
    state: Mapping[str, Any],
    events: list[dict[str, Any]],
    attempt_outcomes: list[str],
) -> list[str]:
    task = task_of(state)
    CHK.check(
        [a["outcome"] for a in task["attempts"]] == attempt_outcomes,
        f"task attempt outcomes {attempt_outcomes}",
    )
    tmap = tickets_by_id(state)
    failed_ids: list[str] = []
    expected_parts = [
        ([1, 2, 3], ["DONE", "DONE", "FAILED"]),
        ([3], ["FAILED"]),
        ([3], ["NEEDS_HUMAN"]),
    ]
    CHK.check(
        len(task["attempts"][1:]) == len(expected_parts),
        "exhaustion has three failed author rounds after initial evaluation",
    )
    for rec, (pnos, statuses) in zip(task["attempts"][1:], expected_parts):
        tid = rec["ticket_ids"][-1]
        failed_ids.append(tid)
        parts = [
            tmap[i]
            for i in rec["ticket_ids"]
            if tmap[i].get("response_kind") == "evaluation_author_part"
        ]
        CHK.check(
            [t.get("evaluation_part_no") for t in parts] == pnos,
            f"attempt{rec['attempt_no']} author-part ticket sequence: {[t.get('evaluation_part_no') for t in parts]}",
        )
        CHK.check(
            [t["status"] for t in parts] == statuses,
            f"attempt{rec['attempt_no']} author-part ticket statuses: {[t['status'] for t in parts]}",
        )
    for idx, (tid, expected) in enumerate(zip(failed_ids, ("truncated", "json", "overlong"))):
        rec = task["attempts"][idx + 1]
        ticket = tickets_by_id(state)[tid]
        CHK.check(ticket["task_id"] == "P-EVALUATION", f"{tid} task binding")
        CHK.check(
            ticket["response_kind"] == "evaluation_author_part", f"{tid} fragment response kind"
        )
        CHK.check(
            ticket.get("evaluation_part_no") == 3 and ticket.get("attempt_no") == rec["attempt_no"],
            f"{tid} must fail on fragment 3 at attempt {rec['attempt_no']}",
        )
        CHK.check(
            ticket.get("human_decision_id") == "hd-0001", f"{tid} must remain bound to hd-0001"
        )
        fins = [e for e in events if e.get("event") == "ticket_finished" and e.get("ticket") == tid]
        CHK.check(len(fins) == 1, f"{tid} needs exactly one ticket_finished, got {len(fins)}")
        fin = fins[0]
        CHK.check(
            fin.get("status") == "FAILED",
            f"{tid} ticket_finished classification: {fin.get('status')}",
        )
        CHK.check(
            fin.get("error") == ticket["error"],
            f"{tid} ticket_finished error must equal state ticket error",
        )
        derived = [
            e
            for e in events
            if e.get("event") == "outcome_derived"
            and e.get("ticket") == tid
            and e.get("reason") != "FAIL_CONTRACT"
        ]
        CHK.check(len(derived) == 1, f"{tid} dispatch outcome_derived count={len(derived)}")
        d = derived[0]
        CHK.check(d.get("outcome") == "FAIL_CONTRACT", f"{tid} outcome_derived outcome")
        CHK.check(d.get("reason") == ticket["error"], f"{tid} outcome_derived readable reason")
        CHK.check(d.get("attempt") == rec["attempt_no"], f"{tid} outcome_derived attempt")
        if idx == 0:
            pe = ticket.get("provider_error")
            CHK.check(
                isinstance(pe, dict)
                and set(pe) == {"kind", "status_code", "message", "attempts", "finish_reason"},
                f"{tid} trunc provider_error fields",
            )
            CHK.check(
                pe["kind"] == "contract"
                and pe["status_code"] is None
                and pe["attempts"] == 1
                and pe["finish_reason"] == "length",
                f"{tid} trunc provider_error classification: {pe}",
            )
            CHK.check(
                "模型响应被截断（finish_reason=length，stop_reason='max_tokens'）" == pe["message"],
                f"{tid} trunc provider_error message: {pe['message']!r}",
            )
            CHK.check(
                ticket["error"]
                == "evaluation provider failed (truncated, finish_reason=length): kind=contract attempts=1 status_code=None finish_reason=length message="
                + pe["message"],
                f"{tid} readable truncated error: {ticket['error']}",
            )
            CHK.check(
                "(truncated, finish_reason=length)" in fin["error"],
                f"{tid} ticket_finished must show truncation marker",
            )
            CHK.check(
                fin.get("provider_error") == pe,
                f"{tid} ticket_finished provider_error must preserve all fields",
            )
        elif idx == 1:
            pe = ticket.get("provider_error")
            CHK.check(
                isinstance(pe, dict)
                and set(pe) == {"kind", "status_code", "message", "attempts", "finish_reason"},
                f"{tid} JSON provider_error fields",
            )
            CHK.check(
                pe["kind"] == "contract"
                and pe["status_code"] is None
                and pe["attempts"] == 1
                and pe["finish_reason"] == "end_turn",
                f"{tid} JSON provider_error classification: {pe}",
            )
            CHK.check(
                "finish_reason=end_turn" in pe["message"] and bool(pe["message"].strip()),
                f"{tid} JSON provider_error message: {pe['message']!r}",
            )
            CHK.check(
                ticket["error"]
                == "evaluation provider failed: kind=contract attempts=1 status_code=None finish_reason=end_turn message="
                + pe["message"],
                f"{tid} readable JSON error: {ticket['error']}",
            )
            CHK.check(
                "truncated" not in fin["error"],
                f"{tid} JSON failure must not be mislabeled truncated",
            )
            CHK.check(
                fin.get("provider_error") == pe,
                f"{tid} ticket_finished JSON provider_error must preserve all fields",
            )
        else:
            CHK.check(
                "provider_error" not in ticket,
                f"{tid} non-provider contract failure must not fabricate ticket.provider_error",
            )
            CHK.check(
                "provider_error" not in fin,
                f"{tid} non-provider contract failure must not fabricate ticket_finished.provider_error",
            )
            CHK.check(
                ticket["error"] == "author revision fragment exceeds chunk budget",
                f"{tid} overlong readable error: {ticket['error']}",
            )
            CHK.check(fin.get("error") == ticket["error"], f"{tid} overlong ticket_finished error")
        CHK.check(
            "provider_error" not in d,
            f"{tid} outcome_derived must not carry fabricated provider_error",
        )
    # Mid-run status: only the latest failed ticket is flipped on exhaustion; older failures stay FAILED.
    CHK.check(
        tickets_by_id(state)[failed_ids[0]]["status"] == "FAILED",
        "attempt 2 trunc ticket remains FAILED after exhaustion",
    )
    CHK.check(
        tickets_by_id(state)[failed_ids[1]]["status"] == "FAILED",
        "attempt 3 JSON ticket remains FAILED after exhaustion",
    )
    CHK.check(
        tickets_by_id(state)[failed_ids[2]]["status"] == "NEEDS_HUMAN",
        "attempt 4 exhausted ticket awaits human as NEEDS_HUMAN",
    )
    for idx, tid in enumerate(failed_ids):
        fin = next(
            e for e in events if e.get("event") == "ticket_finished" and e.get("ticket") == tid
        )
        # recorded finished status is FAILED even when the exhausted ticket is later represented as NEEDS_HUMAN
        CHK.check(fin.get("status") == "FAILED", f"{tid} historical finished status stays FAILED")
    return failed_ids


def check_reload(
    run_dir: Path, state: Mapping[str, Any], expect_final: bool = False
) -> list[dict[str, Any]]:
    fresh_state = read_json(run_dir / "state.json")
    events = read_events(run_dir)
    CHK.check(fresh_state["seq"] == state["seq"], "reloaded state.json seq matches live state")
    CHK.check(bool(events), "events.jsonl non-empty after reload")
    seqs = [e["seq"] for e in events]
    CHK.check(seqs == sorted(seqs), "events.jsonl seq monotonic nondecreasing")
    CHK.check(
        max(seqs) == fresh_state["seq"],
        f"max event seq {max(seqs)} == state.seq {fresh_state['seq']}",
    )
    CHK.check(all(1 <= s <= fresh_state["seq"] for s in seqs), "event seq within state seq range")
    run_ids = {e.get("run_id") for e in events}
    CHK.check(run_ids == {fresh_state["run_id"]}, f"events run_id binding: {run_ids}")
    CHK.check(
        all(isinstance(e.get("ts"), str) and e["ts"] for e in events), "every event has timestamp"
    )
    task = task_of(fresh_state)
    from_se = [
        e
        for e in events
        if e.get("event") == "outcome_derived" and e.get("task_id") == "P-EVALUATION"
    ]
    known_ticket_ids = {tid for rec in task["attempts"] for tid in rec.get("ticket_ids", [])}
    CHK.check(
        {e.get("ticket") for e in from_se} <= known_ticket_ids,
        "all evaluation outcome_derived tickets belong to attempt history",
    )
    for i, rec in enumerate(task["attempts"], 1):
        CHK.check(rec["attempt_no"] == i, f"attempt history contiguous at {i}")
        CHK.check(bool(rec.get("ticket_ids")), f"attempt {i} has ticket ids")
        CHK.check(
            rec.get("outcome") in {"NEEDS_HUMAN", "FAIL_CONTRACT", "PASS"},
            f"attempt {i} outcome valid",
        )
        tid = rec["ticket_ids"][-1]
        same = [
            e
            for e in from_se
            if e.get("attempt") == rec["attempt_no"]
            and e.get("ticket") == tid
            and e.get("outcome") == rec["outcome"]
        ]
        CHK.check(bool(same), f"attempt {i} has outcome_derived bound to last ticket/outcome")
        if rec["outcome"] == "FAIL_CONTRACT":
            CHK.check(
                any(e.get("reason") == "FAIL_CONTRACT" for e in same),
                f"attempt {i} failure classification",
            )
        elif rec["outcome"] == "NEEDS_HUMAN":
            CHK.check(
                any(e.get("reason") == "needs_human" for e in same),
                f"attempt {i} needs_human reason",
            )
        else:
            CHK.check(
                any("reason" not in e for e in same), f"attempt {i} PASS has no failure reason"
            )
        for ticket_id in rec["ticket_ids"]:
            CHK.check(
                any(e.get("ticket") == ticket_id for e in from_se),
                f"attempt {i} ticket {ticket_id} has outcome_derived",
            )
    if expect_final:
        CHK.check(fresh_state["status"] == "completed", "reloaded terminal status completed")
        CHK.check(events[-1].get("event") == "run_completed", "final persisted event run_completed")
        CHK.check(
            fresh_state.get("queue") == [] and fresh_state.get("running") == [],
            "queue and running drained",
        )
    return events


def main() -> int:
    global INITIAL, ORACLE
    CASE.mkdir(parents=True, exist_ok=True)
    RUNS.mkdir(parents=True, exist_ok=True)
    config_path = CASE / "verify.toml"
    config_path.write_text(
        "[run]\ntick_interval_ms = 20\nattempt_limit = 3\n\n"
        "[evaluation]\nauthor_revision_chunk_chars = 1000\n",
        encoding="utf-8",
    )
    cfg = load_config(config_path)
    INITIAL = make_long_proposal()
    initial_bytes = len(INITIAL.encode("utf-8"))
    ORACLE = split_fragments(INITIAL, LIMIT)
    TOTAL = len(ORACLE)
    expected_parts = {no: revised_fragment(no, h, o) for no, (h, o) in enumerate(ORACLE, 1)}
    R2 = assemble(ORACLE, expected_parts)
    print(
        f"CASE={CASE}\nINITIAL_BYTES={initial_bytes} FRAGMENTS={TOTAL} LIMIT={LIMIT} R2_SHA256={sha_text(R2)}",
        flush=True,
    )

    CHK.step("preflight: ~36.9KB proposal + small chunk budget produce multiple fragments")
    CHK.check(35500 <= initial_bytes <= 38500, f"long proposal bytes near 36.9KB: {initial_bytes}")
    CHK.check(TOTAL > 3, f"small chunk budget must split into >3 fragments, got {TOTAL}")
    CHK.check(
        [x[0] for x in ORACLE].count(HEADINGS[0]) >= 1 and all(h in HEADINGS for h, _ in ORACLE),
        "fragment headings",
    )
    CHK.check(
        all(1 <= len(o) <= LIMIT and o.strip() for _, o in ORACLE),
        "every fragment nonblank within budget",
    )
    CHK.check(
        R2 != INITIAL and norm(R2).count("\n") > 200, "r2 independently assembled and still long"
    )
    CHK.check(
        cfg.evaluation.author_revision_chunk_chars == LIMIT and cfg.run.attempt_limit == 3,
        "public config loaded",
    )

    llm = FakeLLM()
    planner = OfflinePlanner(llm)
    direct = DirectModelExecutor(client=llm, model="offline-fake-model", max_attempts=1)
    router = RouterExecutor(llm, direct, planner)
    orchestrator = Orchestrator(
        RUNS,
        config=cfg,
        executor=router,
        probe=lambda _t, _r: 0,
        direct_executor=router,
        doc_verify=PlanningExecutor.verify,
    )
    box: dict[str, Any] = {"done": threading.Event(), "error": None, "path": None}

    def drive() -> None:
        try:
            box["path"] = orchestrator.run_to_completion(IDEA, wait_for_control=True)
        except BaseException:
            box["error"] = traceback.format_exc()
        finally:
            box["done"].set()

    thread = threading.Thread(target=drive, name="ticket84-resident-run", daemon=True)
    thread.start()
    deadline = time.time() + 15
    while time.time() < deadline and not list(RUNS.rglob("state.json")):
        if box.get("error"):
            raise AssertionError(f"run failed before creating state: {box['error']}")
        time.sleep(0.01)
    run_dir = sorted(RUNS.rglob("state.json"))[0].parent
    llm.run_dir = run_dir
    driver = Driver(run_dir, box)
    print(f"RUN_DIR={run_dir}", flush=True)

    CHK.step("attempt 1: blocking owner_decision finding -> NEEDS_HUMAN, r1 snapshot persisted")
    st = driver.wait(
        lambda s: (
            bool(task_or_empty(s).get("attempts"))
            and task_or_empty(s)["attempts"][0]["outcome"] == "NEEDS_HUMAN"
            and s.get("status") == "needs_human"
            and (s.get("evaluation") or {}).get("waiting_human") is not None
        ),
        "attempt1 NEEDS_HUMAN",
    )
    task = task_of(st)
    CHK.check(
        len(task["attempts"]) == 1 and task["attempts"][0]["attempt_no"] == 1,
        "first evaluation attempt recorded",
    )
    CHK.check(
        task.get("status") == "NEEDS_HUMAN" and task.get("evaluation_waiting") == "needs_human",
        "task waits for human on blocking finding",
    )
    ev = st["evaluation"]
    CHK.check(
        ev.get("status") == "waiting_human" and ev.get("current_evaluation_id") == "eval-0001",
        "evaluation waiting_human eval-0001",
    )
    CHK.check(ev["waiting_human"].get("reason") == "needs_human", "waiting reason needs_human")
    r1_snapshot = run_dir / "targets" / "proposal-0001-r1.md"
    r1_text = r1_snapshot.read_text("utf-8")
    CHK.check(
        35500 <= len(r1_text.encode("utf-8")) <= 38500,
        f"r1 snapshot retains long proposal size: {len(r1_text.encode('utf-8'))}",
    )
    CHK.check(all(h in r1_text for h in HEADINGS), "r1 snapshot retains all four required headings")
    CHK.check(
        all(f"【{h[3:]}-P{i:02d}】" in r1_text for h in HEADINGS for i in range(1, 22)),
        "r1 snapshot retains every original long-proposal paragraph",
    )
    ORACLE = split_fragments(r1_text, LIMIT)
    TOTAL = len(ORACLE)
    CHK.check(TOTAL > 3, f"frozen r1 splits into multiple fragments: {TOTAL}")
    expected_parts = {no: revised_fragment(no, h, o) for no, (h, o) in enumerate(ORACLE, 1)}
    R2 = assemble(ORACLE, expected_parts)
    ORACLE_R2_SHA = sha_text(R2)
    print(
        f"FROZEN_R1_BYTES={len(r1_text.encode('utf-8'))} FRAGMENTS={TOTAL} R2_SHA256={ORACLE_R2_SHA}",
        flush=True,
    )
    d1 = read_json(run_dir / "evaluations" / "eval-0001" / "decision.json")
    CHK.check(
        d1["outcome"] == "needs_human" and d1["open_blocking_finding_ids"] == [FINDING_ID],
        "eval-0001 decision records blocking finding",
    )
    check_reload(run_dir, st)
    CHK.check(
        not thread.is_alive() or not box["done"].is_set(),
        "resident thread stays alive at needs_human",
    )

    CHK.step(
        "hd-0001 request_revision: extra_revisions=1 resumes eval-0001; three author failures exhaust budget"
    )
    hd1_done = driver.submit(
        "hd-0001.json",
        {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0001",
            "decision": "request_revision",
            "reason": REASON1,
            "required_changes": [REQ1],
        },
    )
    CHK.check(
        hd1_done.get("human_decision_id") == "hd-0001"
        or hd1_done.get("decision") == "request_revision",
        f"hd-0001 control consumed: {hd1_done}",
    )
    st = driver.wait(
        lambda s: (
            len(task_of(s).get("attempts", [])) >= 4
            and [a["outcome"] for a in task_of(s)["attempts"][:4]]
            == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"]
            and (s.get("evaluation") or {}).get("status") == "execution_failed"
            and s.get("status") == "needs_human"
        ),
        "three fragment failures and exhaustion",
    )
    task = task_of(st)
    CHK.check(
        len(task["attempts"]) == 4,
        "evaluation attempt history keeps round attempts: initial + three failed author rounds",
    )
    CHK.check(
        len(task["attempts"]) == 4 and [a["attempt_no"] for a in task["attempts"]] == [1, 2, 3, 4],
        "exhausted task attempt numbers contiguous",
    )
    CHK.check(
        task.get("status") == "NEEDS_HUMAN"
        and task.get("evaluation_waiting") == "execution_failed",
        "task awaits human with execution_failed",
    )
    ev = st["evaluation"]
    CHK.check(
        ev.get("status") == "execution_failed"
        and ev.get("waiting_human", {}).get("reason") == "execution_failed",
        "evaluation execution_failed state",
    )
    CHK.check(
        ev.get("human_decision_ids") == ["hd-0001"],
        f"evaluation human_decision_ids: {ev.get('human_decision_ids')}",
    )
    CHK.check(
        len(ev.get("budget_adjustments", [])) == 1
        and ev["budget_adjustments"][0].get("extra_revisions") == 1,
        "hd-0001 adds exactly one extra revision",
    )
    CHK.check(
        not box["done"].is_set(), "resident run remains alive after author technical exhaustion"
    )
    events_exhausted = check_reload(run_dir, st)
    failed_ids = check_failure_records(
        st, events_exhausted, ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"]
    )

    CHK.step(
        "exhausted partial draft & call trace: p1/p2 saved, only p3 retried; draft remains for resume"
    )
    hd1_path = run_dir / "evaluations" / "eval-0001" / "human-decisions" / "hd-0001.json"
    hd1 = read_json(hd1_path)
    CHK.check(
        hd1["human_decision_id"] == "hd-0001"
        and hd1["evaluation_id"] == "eval-0001"
        and hd1["decision"] == "request_revision",
        "hd-0001 record identity",
    )
    CHK.check(
        hd1["reason"] == REASON1
        and hd1["required_changes"] == [REQ1]
        and hd1["extra_revisions"] == 1,
        "hd-0001 reason/required_changes/extra_revisions",
    )
    CHK.check(
        hd1["round_no"] == 1 and hd1["proposal_revision_id"] == "proposal-0001-r1",
        "hd-0001 binding to eval-0001 round 1 r1",
    )
    CHK.check(hd1["proposal_hash"] == sha_text(norm(INITIAL)), "hd-0001 binds r1 proposal hash")
    CHK.check(
        "proposal-0001-r2.md" not in [p.name for p in (run_dir / "targets").iterdir()],
        "failed revision must not publish r2 snapshot",
    )
    CHK.check(
        not (run_dir / "evaluations" / "eval-0001" / "author-response.json").exists(),
        "failed revision must not publish author-response.json",
    )
    draft_path = run_dir / "evaluations" / "eval-0001" / "author-draft.json"
    draft = read_json(draft_path)
    CHK.check(
        draft.get("schema_version") == "se.evaluation.author-draft.v1",
        f"draft schema: {draft.get('schema_version')}",
    )
    CHK.check(
        draft.get("evaluation_id") == "eval-0001"
        and draft.get("cycle_id") == "ecycle-0001"
        and draft.get("round_no") == 1,
        "draft evaluation/cycle/round binding",
    )
    CHK.check(
        draft.get("new_revision_id") == "proposal-0001-r2"
        and draft.get("parent_revision_id") == "proposal-0001-r1",
        "draft revision binding",
    )
    CHK.check(
        draft.get("parent_content_hash") == sha_text(norm(INITIAL))
        and draft.get("human_decision_id") == "hd-0001",
        "draft parent hash and human binding",
    )
    CHK.check(draft.get("author_revision_chunk_chars") == LIMIT, "draft records chunk budget")
    saved = sorted(draft.get("parts", []), key=lambda p: p["part_no"])
    CHK.check(
        [p["part_no"] for p in saved] == [1, 2],
        f"draft must contain exactly completed p1/p2: {[p.get('part_no') for p in saved]}",
    )
    for p in saved:
        no = p["part_no"]
        heading, original = ORACLE[no - 1]
        CHK.check(
            set(p) == {"part_no", "part_total", "heading", "original_hash", "content"},
            f"draft part {no} exact fields",
        )
        CHK.check(
            p["part_total"] == TOTAL and p["heading"] == heading, f"draft part {no} heading/total"
        )
        CHK.check(p["content"] == expected_parts[no], f"draft part {no} revised content")
        CHK.check(p["original_hash"] == sha_text(norm(original)), f"draft part {no} original hash")
    CHK.check(
        [c["part_no"] for c in llm.part_calls] == [1, 2, 3, 3, 3],
        f"author call sequence through exhaustion: {[c['part_no'] for c in llm.part_calls]}",
    )
    CHK.check(
        [c["saved_before"] for c in llm.part_calls] == [[], [1], [1, 2], [1, 2], [1, 2]],
        f"draft reuse observed before calls: {[c['saved_before'] for c in llm.part_calls]}",
    )
    CHK.check(
        [c["outcome"] for c in llm.part_calls]
        == ["ok", "ok", "stop:length", "json_error", "contract_overlong"],
        f"author outcomes: {[c['outcome'] for c in llm.part_calls]}",
    )
    CHK.check(
        all(
            c["oracle_original_match"] and c["human_decision_id"] == "hd-0001"
            for c in llm.part_calls
        ),
        "all author calls carry oracle fragment and hd-0001",
    )
    CHK.check(
        not llm.meta_calls and not llm.artifact_at_review2,
        "no meta call or second evaluation before draft completes",
    )
    # Ticket history across the three failed author rounds: p1,p2,p3 then only unfinished p3 retried twice.
    tmap = tickets_by_id(st)
    parts = [
        tmap[i]
        for i in task["attempts"][1]["ticket_ids"]
        + task["attempts"][2]["ticket_ids"]
        + task["attempts"][3]["ticket_ids"]
        if tmap[i].get("response_kind") == "evaluation_author_part"
    ]
    CHK.check(
        [t.get("evaluation_part_no") for t in parts] == [1, 2, 3, 3, 3],
        f"author round ticket fragment sequence: {[t.get('evaluation_part_no') for t in parts]}",
    )
    CHK.check(
        [t["status"] for t in parts] == ["DONE", "DONE", "FAILED", "FAILED", "NEEDS_HUMAN"],
        f"author round ticket statuses: {[t['status'] for t in parts]}",
    )
    print(
        f"CHECKPOINT exhausted: failed_tickets={failed_ids} draft_parts={[p['part_no'] for p in saved]}",
        flush=True,
    )

    CHK.step(
        "hd-0002 retry_evaluation: extra_revisions=0 resumes same pending request_revision, reuses draft, completes p3..pN"
    )
    hd2_done = driver.submit(
        "hd-0002.json",
        {
            "type": "evaluation-decision",
            "evaluation_id": "eval-0001",
            "decision": "retry_evaluation",
            "reason": REASON2,
            "required_changes": [],
        },
    )
    CHK.check(
        hd2_done.get("decision") == "retry_evaluation"
        or hd2_done.get("human_decision_id") == "hd-0002",
        f"hd-0002 control consumed: {hd2_done}",
    )
    hd2_path = run_dir / "evaluations" / "eval-0001" / "human-decisions" / "hd-0002.json"
    hd2 = read_json(hd2_path)
    CHK.check(
        hd2["human_decision_id"] == "hd-0002" and hd2["decision"] == "retry_evaluation",
        "hd-0002 record identity",
    )
    CHK.check(
        hd2["evaluation_id"] == "eval-0001"
        and hd2["reason"] == REASON2
        and hd2["required_changes"] == [],
        "hd-0002 targets eval-0001 with empty required_changes",
    )
    CHK.check(
        hd2["extra_revisions"] == 0, f"hd-0002 extra_revisions must be 0: {hd2['extra_revisions']}"
    )
    CHK.check(
        hd2["round_no"] == 1 and hd2["proposal_revision_id"] == "proposal-0001-r1",
        "hd-0002 remains bound to pending r1 request",
    )

    def terminal_condition(s: dict[str, Any]) -> bool:
        attempts = task_of(s).get("attempts", [])
        if len(attempts) >= 5 and attempts[4].get("outcome") == "NEEDS_HUMAN":
            raise AssertionError(
                f"#84 regression: retry_evaluation immediately produced NEEDS_HUMAN at attempt5: {attempts[4]}"
            )
        return (
            len(attempts) >= 5
            and attempts[4].get("outcome") == "PASS"
            and task_of(s).get("status") == "DONE"
            and s.get("status") == "completed"
        )

    st = driver.wait(
        terminal_condition,
        "resumed author completion, accepted re-evaluation and run completion",
        timeout=30.0,
    )
    thread.join(5.0)
    CHK.check(
        not thread.is_alive() and not box.get("error"),
        f"resident thread completed cleanly: {box.get('error')}",
    )
    CHK.check(Path(str(box["path"])) == run_dir, "run_to_completion returned same run directory")

    CHK.step(
        "post-resume call trace: p1/p2 only once; p3 four attempts; only p3..pN after retry_evaluation; meta after OK"
    )
    CHK.check(
        [c["part_no"] for c in llm.part_calls] == [1, 2, 3, 3, 3, *range(3, TOTAL + 1)],
        f"author part call sequence: {[c['part_no'] for c in llm.part_calls]}",
    )
    CHK.check(
        [c["outcome"] for c in llm.part_calls[:5]]
        == ["ok", "ok", "stop:length", "json_error", "contract_overlong"],
        "three consecutive technical failures preserved in trace",
    )
    CHK.check(
        all(c["outcome"] == "ok" for c in llm.part_calls[5:]),
        "every resumed fragment call succeeds",
    )
    CHK.check(
        [c["saved_before"] for c in llm.part_calls[:5]] == [[], [1], [1, 2], [1, 2], [1, 2]],
        "pre-resume draft snapshots",
    )
    CHK.check(
        [c["saved_before"] for c in llm.part_calls[5:]]
        == [list(range(1, c["part_no"])) for c in llm.part_calls[5:]],
        f"resumed calls start with reused p1/p2 draft and keep each newly completed fragment: {[c['saved_before'] for c in llm.part_calls[5:]]}",
    )
    CHK.check(
        all(
            c["oracle_original_match"] and c["human_decision_id"] == "hd-0001"
            for c in llm.part_calls
        ),
        "resumed author calls keep oracle fragment and hd-0001",
    )
    CHK.check(
        sum(c["part_no"] == 1 for c in llm.part_calls) == 1
        and sum(c["part_no"] == 2 for c in llm.part_calls) == 1,
        "completed p1/p2 never requested again",
    )
    CHK.check(
        sum(c["part_no"] == 3 for c in llm.part_calls) == 4,
        "p3 retried three times then succeeds on attempt5",
    )
    CHK.check(
        all(sum(c["part_no"] == n for c in llm.part_calls) == 1 for n in range(4, TOTAL + 1)),
        "each p4..pN requested exactly once",
    )
    CHK.check(
        len(llm.meta_calls) == 1, f"meta response requested exactly once, got {len(llm.meta_calls)}"
    )
    meta = llm.meta_calls[0]
    CHK.check(
        meta["human_decision_id"] == "hd-0001"
        and meta["bound"].get("human_decision_id") == "hd-0001",
        "meta prompt bound to original hd-0001",
    )
    CHK.check(
        meta["bound"]
        == {
            "schema_version": "se.evaluation.author_response.v1",
            "evaluation_id": "eval-0001",
            "cycle_id": "ecycle-0001",
            "round_no": 1,
            "proposal_revision_id": "proposal-0001-r2",
            "human_decision_id": "hd-0001",
        },
        f"meta fixed binding fields: {meta['bound']}",
    )
    CHK.check(meta["required"] == [FINDING_ID], f"meta required finding ids: {meta['required']}")
    CHK.check(
        meta["draft_exists_before"] is True and meta["r2_exists_before"] is False,
        "after all fragments: draft still loaded, r2 not published before author_response is validated",
    )
    CHK.check(
        meta["artifact_before"] == INITIAL,
        "meta is requested while artifacts/proposal.md is still the r1 draft; promotion happens only after response validation",
    )
    CHK.check(
        llm.artifact_at_review2 == R2,
        "artifacts/proposal.md equals r2 at first eval-0002 review dispatch (before approval/freeze)",
    )
    CHK.check(
        [r["evaluation_id"] for r in planner.review_calls] == ["eval-0001"] * 3 + ["eval-0002"] * 3,
        f"review dispatch order (three seats per round): {[r['evaluation_id'] for r in planner.review_calls]}",
    )
    CHK.check(
        [r["round_no"] for r in planner.review_calls] == [1, 1, 1, 2, 2, 2],
        "evaluation rounds advance to 2 only for accepted r2",
    )

    CHK.step(
        "final author artifacts: response binds hd-0001, r2 snapshot/target & artifact agree, draft removed"
    )
    ev1_dir = run_dir / "evaluations" / "eval-0001"
    CHK.check(
        not (ev1_dir / "author-draft.json").exists(),
        "author-draft.json cleaned after successful completion",
    )
    response = read_json(ev1_dir / "author-response.json")
    CHK.check(
        response["schema_version"] == "se.evaluation.author_response.v1", "author-response schema"
    )
    for key, val in meta["bound"].items():
        if key != "schema_version":
            CHK.check(response.get(key) == val, f"author-response {key} binding")
    CHK.check(
        len(response.get("items", [])) == 1 and response["items"][0]["finding_id"] == FINDING_ID,
        "author-response responds to exact finding",
    )
    CHK.check(
        response["items"][0]["action"] == "fixed"
        and bool(response["items"][0].get("change_location")),
        "author-response fix location",
    )
    item_evidence = response["items"][0].get("evidence", [])
    CHK.check(
        len(item_evidence) == 1 and item_evidence[0]["quote"] in R2,
        "author-response evidence quote present in r2",
    )
    r2_snapshot = run_dir / "targets" / "proposal-0001-r2.md"
    CHK.check(
        r2_snapshot.read_text("utf-8") == R2,
        "proposal-0001-r2 snapshot equals independently assembled full revision",
    )
    CHK.check(
        (run_dir / "targets" / "proposal-0001-r1.md").read_text("utf-8") == INITIAL,
        "r1 snapshot retained unchanged",
    )
    final_artifact = (run_dir / "artifacts" / "proposal.md").read_text("utf-8")
    CHK.check("doc_status: frozen" in final_artifact, "final artifact promoted to frozen")

    def canonical_artifact(text: str) -> str:
        lines = [ln for ln in text.splitlines() if not ln.startswith("version:")]
        lines = ["doc_status: draft" if ln.startswith("doc_status:") else ln for ln in lines]
        return "\n".join(ln.rstrip() for ln in lines).strip()

    CHK.check(
        canonical_artifact(final_artifact) == canonical_artifact(R2),
        "final frozen artifact content equals r2 apart from promotion metadata",
    )

    CHK.step("accepted re-evaluation, acceptance record and task/attempt history")
    response2 = read_json(run_dir / "evaluations" / "eval-0002" / "decision.json")
    CHK.check(
        response2["outcome"] == "pass" and response2["open_blocking_finding_ids"] == [],
        f"eval-0002 decision accepted: {response2.get('outcome')}",
    )
    CHK.check(
        response2["evaluation_id"] == "eval-0002" and response2["round_no"] == 2,
        "eval-0002 decision identity/round",
    )
    acc = read_json(run_dir / "acceptances" / "acceptance-0001.json")
    CHK.check(
        acc["acceptance_id"] == "acceptance-0001"
        and acc["evaluation_id"] == "eval-0002"
        and acc["proposal_revision_id"] == "proposal-0001-r2",
        "acceptance record identity/version",
    )
    CHK.check(
        acc["proposal_hash"] == sha_text(norm(R2))
        and acc["proposal_path"] == "targets/proposal-0001-r2.md",
        "acceptance binds r2 hash/path",
    )
    CHK.check(
        acc["human_decision_id"] is None and acc["acceptance_kind"] == "auto",
        "acceptance is automatic from passing re-evaluation",
    )
    ev = st["evaluation"]
    CHK.check(
        ev["status"] == "accepted" and ev["current_acceptance_id"] == "acceptance-0001",
        "state evaluation accepted pointer",
    )
    CHK.check(
        ev["current_evaluation_id"] == "eval-0002"
        and ev["current_proposal_revision_id"] == "proposal-0001-r2",
        "state evaluation current eval/revision",
    )
    CHK.check(
        ev["current_proposal_hash"] == sha_text(norm(R2)) and ev["revisions_used"] == 1,
        "state evaluation current hash/revisions_used",
    )
    CHK.check(
        ev["human_decision_ids"] == ["hd-0001", "hd-0002"],
        f"both human decisions retained: {ev.get('human_decision_ids')}",
    )
    CHK.check(
        len(ev.get("budget_adjustments", [])) == 1
        and ev["budget_adjustments"][0]["human_decision_id"] == "hd-0001",
        "only request_revision adjusted budget",
    )
    task = task_of(st)
    outcomes = [a["outcome"] for a in task["attempts"]]
    CHK.check(
        outcomes == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
        f"final full attempt outcome history: {outcomes}",
    )
    CHK.check(
        [a["attempt_no"] for a in task["attempts"]] == [1, 2, 3, 4, 5],
        "attempt_no history preserved as 1..5",
    )
    CHK.check(task["status"] == "DONE", "P-EVALUATION DONE at final")
    CHK.check(
        task.get("evaluation_acceptance_id") == "acceptance-0001"
        and task.get("evaluation_waiting") is None,
        "task final acceptance and no waiting",
    )
    CHK.check(
        all(t["status"] == "DONE" for t in st["tasks"] if t["phase"] == "planning"),
        "all planning tasks DONE",
    )
    CHK.check(
        st["status"] == "completed" and st.get("queue") == [] and st.get("running") == [],
        "run completed with drained queue/running",
    )
    final_tmap = tickets_by_id(st)
    for idx, tid in enumerate(failed_ids):
        CHK.check(
            final_tmap[tid]["error"]
            and (
                "provider_error" in final_tmap[tid]
                if idx < 2
                else "provider_error" not in final_tmap[tid]
            ),
            f"failure history {tid} intact after final completion",
        )
    a5 = task["attempts"][4]
    a5_parts = [
        final_tmap[i].get("evaluation_part_no")
        for i in a5["ticket_ids"]
        if final_tmap[i].get("response_kind") == "evaluation_author_part"
    ]
    CHK.check(
        a5_parts == list(range(3, TOTAL + 1)),
        f"attempt5 must only dispatch unfinished p3..pN reused draft: {a5_parts}",
    )
    a5_kinds = [final_tmap[i].get("response_kind") for i in a5["ticket_ids"]]
    CHK.check(
        a5_kinds
        == ["evaluation_author_part"] * (TOTAL - 2)
        + ["evaluation_author_meta"]
        + ["evaluation_review"] * 3,
        "attempt5 order: remaining parts, one author meta, three accepted re-evaluation reviews",
    )
    CHK.check(
        all(final_tmap[i].get("status") == "DONE" for i in a5["ticket_ids"]),
        "all attempt5 author tickets DONE",
    )
    a5_bound = [
        i
        for i in a5["ticket_ids"]
        if final_tmap[i].get("response_kind")
        in {"evaluation_author_part", "evaluation_author_meta"}
    ]
    CHK.check(
        all(final_tmap[i].get("human_decision_id") == "hd-0001" for i in a5_bound),
        "attempt5 author tickets bound to hd-0001, not hd-0002",
    )

    CHK.step(
        "reload consistency: state.json, events.jsonl, human records, ticket statuses and no stale empty NEEDS_HUMAN"
    )
    events = check_reload(run_dir, st, expect_final=True)
    # Persisted state and event log agree with the terminal ticket/task records.
    finished = {
        e.get("ticket"): e
        for e in events
        if e.get("event") == "ticket_finished" and isinstance(e.get("ticket"), str)
    }
    for tid in failed_ids[:2]:
        CHK.check(
            finished[tid].get("status") == "FAILED"
            and finished[tid].get("error") == final_tmap[tid]["error"],
            f"{tid} terminal event fidelity",
        )
        CHK.check(
            finished[tid].get("provider_error") == final_tmap[tid]["provider_error"],
            f"{tid} terminal provider_error fidelity",
        )
    CHK.check(
        "provider_error" not in finished[failed_ids[2]]
        and finished[failed_ids[2]].get("error") == final_tmap[failed_ids[2]]["error"],
        "overlong terminal event has readable error only",
    )
    a5_finished = [finished[i] for i in a5["ticket_ids"]]
    CHK.check(
        all(e.get("status") == "DONE" and "error" not in e for e in a5_finished),
        "attempt5 ticket_finished events are clean DONE",
    )
    attempt5_derived = [
        e
        for e in events
        if e.get("event") == "outcome_derived"
        and e.get("task_id") == "P-EVALUATION"
        and e.get("attempt") == 5
    ]
    CHK.check(
        len(attempt5_derived) == len(a5["ticket_ids"]) + 1
        and [e.get("ticket") for e in attempt5_derived[: len(a5["ticket_ids"])]]
        == a5["ticket_ids"],
        "PASS outcome_derived recorded for every attempt5 ticket plus the aggregated attempt outcome",
    )
    CHK.check(
        all(e.get("outcome") == "PASS" and "reason" not in e for e in attempt5_derived),
        "attempt5 outcome_derived events are clean PASS without failure reason",
    )
    CHK.check(
        not any(
            e.get("event") == "ticket_finished"
            and e.get("status") == "FAILED"
            and e.get("attempt") == 5
            for e in events
        ),
        "no attempt5 FAILED ticket_finished",
    )
    # No post-retry empty NEEDS_HUMAN ticket/record exists; attempt5 carries real tickets that all succeeded.
    CHK.check(
        all(
            not (rec["attempt_no"] == 5 and rec["outcome"] == "NEEDS_HUMAN")
            for rec in task["attempts"]
        ),
        "no empty NEEDS_HUMAN attempt5 record",
    )
    CHK.check(
        not any(
            t.get("attempt_no") == 5 and t.get("status") == "NEEDS_HUMAN" for t in st["tickets"]
        ),
        "no NEEDS_HUMAN ticket from attempt5",
    )
    # Human decision artifacts and events match state's ordered decision ids.
    hd_ids = [
        read_json(ev1_dir / "human-decisions" / f"hd-000{i}.json")["human_decision_id"]
        for i in (1, 2)
    ]
    CHK.check(
        hd_ids == ev["human_decision_ids"], "human decision files match state human_decision_ids"
    )
    hd_events = [e for e in events if e.get("event") == "evaluation_human_decision_recorded"]
    CHK.check(
        [e.get("human_decision_id") for e in hd_events] == ["hd-0001", "hd-0002"],
        "human decision events ordered",
    )
    CHK.check(
        [e.get("decision") for e in hd_events] == ["request_revision", "retry_evaluation"],
        "human decision event kinds",
    )
    # Event-based acceptance and revised author records exist and bind the final revision.
    CHK.check(
        any(
            e.get("event") == "evaluation_author_revised"
            and e.get("proposal_revision_id") == "proposal-0001-r2"
            and e.get("proposal_hash") == sha_text(norm(R2))
            for e in events
        ),
        "evaluation_author_revised event binds r2/hash",
    )
    CHK.check(
        any(
            e.get("event") == "evaluation_acceptance_recorded"
            and e.get("acceptance_id") == "acceptance-0001"
            and e.get("proposal_revision_id") == "proposal-0001-r2"
            for e in events
        ),
        "acceptance recorded event binds r2",
    )
    CHK.check(
        not any(
            p.name == "author-draft.json"
            for p in (run_dir / "evaluations").rglob("author-draft.json")
        ),
        "no leftover author drafts anywhere in run",
    )
    # Reload a second time and verify JSON byte-level stability / no pending control command.
    s1 = (run_dir / "state.json").read_bytes()
    s2 = read_json(run_dir / "state.json")
    CHK.check(json.loads(s1.decode("utf-8")) == s2, "state.json reparse stable")
    pending_controls = [
        p.name for p in (run_dir / "control").glob("*.json") if not p.name.startswith(".")
    ]
    CHK.check(pending_controls == [], f"no pending control files: {pending_controls}")

    print(
        f"PASS ticket_84: scenarios={len(CHK.scenarios)} checks={CHK.count} "
        f"proposal_bytes={initial_bytes} fragments={TOTAL} author_part_calls={len(llm.part_calls)} "
        f"attempt_outcomes={outcomes} final_state={st['status']} acceptance={acc['acceptance_id']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"FAIL ticket_84: {exc}", flush=True)
        traceback.print_exc()
        raise SystemExit(2)
