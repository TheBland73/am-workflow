#!/usr/bin/env python3
"""Offline black-box verify for ticket #85 (author part budget prompt/schema).

Uses package-root public entry points (``from se import ...``) with a fake model
client behind the real DirectModelExecutor.  No network/provider/key is touched;
provider env switches are cleared first.  Scratch runs live under
``.se/ctx/85/verify-<stamp>`` and never touch existing runs/.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import time
import traceback
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / ".se" / "ctx" / "85" / f"verify-{int(time.time() * 1000)}-{os.getpid()}"
for _name in list(os.environ):
    if _name.startswith(("SE_PROVIDER", "SE_MODEL_PROVIDER", "ANTHROPIC_", "OPENAI_")):
        os.environ.pop(_name, None)
sys.path.insert(0, str(ROOT / "src"))

from se import DirectModelExecutor, Orchestrator, PlanningExecutor, load_config  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

BUDGET, MAX_TOKENS = 1237, 777
TASK_ID, EID1, EID2 = "P-EVALUATION", "eval-0001", "eval-0002"
R1, R2 = "proposal-0001-r1", "proposal-0001-r2"
FINDING_ID = f"{EID1}/requirement/F01"
QUOTE, MARKER = "离线修订契约", "【预算内修订】"
HEADINGS = ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")
CN_NUM = "一二三四五六七八九十"
PART_RE = re.compile(r"本次只修订章节《([^》]+)》的第 (\d+)/(\d+) 个片段。")
PART_BODY_RE = re.compile(r"<<<PART\n(.*?)\nPART>>>", re.S)
BUDGET_WORDS = (
    r"预算|budget|上限|limit|最多|至多|不超过|不能超过|不得超过|<=|≤|maxLength|at most|no more than"
)
LIMIT_WORDS = r"上限|不超过|不得超过|不能超过|至多|最多|<=|≤|maxLength|at most|no more than"
UNIT_WORDS = r"字符|字|chars?|长度"
ORIGINAL_LEN_WORDS = (
    r"原(?:始)?(?:片段)?(?:的)?(?:长度|字符数|字符长度)"
    r"|待修订片段[^\n]{0,20}(?:长度|字符数)|原文长度|原长"
    r"|original(?:\s+fragment)?[_ ]?(?:len|length)"
)
EXPECTED_LEGACY_SCHEMA = {
    "type": "object",
    "properties": {
        "proposal_content": {"type": "string", "minLength": 1, "pattern": r"\S"},
        "author_response": {"type": "object"},
    },
    "required": ["proposal_content", "author_response"],
    "additionalProperties": False,
}


class VerifyFailure(AssertionError):
    pass


def check(cond: Any, message: str) -> None:
    if not cond:
        raise VerifyFailure(message)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def frontmatter() -> str:
    return (
        "---\ndoc_id: proposal\ntype: proposal\ndoc_status: draft\nversion: 00000000\n"
        'depends_on: []\nauthor_role: pm\ncreated_at: "2026-12-22T00:00:00Z"\n---\n\n'
    )


BODY_FILLER = "离线验证记录稳定语义内容，段落结构清楚，修改后仍应保持上下文衔接与正文连贯可读。"


def long_proposal() -> str:
    parts = [frontmatter()]
    specs = (
        ("## Context", 2, "背景"),
        ("## Proposed Solution", 7, "方案"),
        ("## ROI", 2, "收益"),
        ("## 决策依据", 2, "依据"),
    )
    for heading, count, topic in specs:
        parts.append(f"{heading}\n\n")
        for index in range(1, count + 1):
            label = f"{topic}段落{CN_NUM[index - 1]}"
            parts.append(f"{label}（{heading}）：{QUOTE}，{BODY_FILLER * 5}\n\n")
    return "".join(parts)


def short_proposal() -> str:
    body = "".join(
        f"{heading}\n\n{QUOTE}的简短说明，结构清楚，语义完整。\n\n" for heading in HEADINGS
    )
    return frontmatter() + body


def finding(ticket: Mapping[str, Any]) -> dict[str, Any]:
    eid, seat = str(ticket["evaluation_id"]), str(ticket["evaluation_seat"])
    rid = str(ticket["target"]["proposal_revision_id"])
    return {
        "id": f"{eid}/{seat}/F01",
        "seat": seat,
        "severity": "blocking",
        "kind": "fixable",
        "category": "scope",
        "claim": "需要补充离线修订说明并保持结构完整",
        "rationale": "ticket85 离线回归的首轮可修订发现",
        "missing_material": "",
        "required_change": "补充离线修订说明并保持结构完整",
        "status": "open",
        "affected_goal_or_rule": "G-01",
        "target": {
            "artifact": "proposal",
            "revision": rid,
            "anchor": "## Proposed Solution",
            "quote": QUOTE,
        },
        "evidence": [{"source": "proposal", "ref": f"{rid}#Solution", "quote": QUOTE}],
    }


class FixturePlanner(PlanningExecutor):
    def __init__(self, proposal_text: str) -> None:
        self.proposal_text = proposal_text

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        out = copy.deepcopy(dict(super().run(ticket, run_dir, on_start=on_start)))
        if ticket.get("task_id") == "P-PROPOSAL":
            out["result"]["payload"]["document"] = self.proposal_text
        if (
            ticket.get("response_kind") == "evaluation_review"
            and ticket.get("evaluation_id") == EID1
            and int(ticket.get("round_no") or 0) == 1
            and ticket.get("evaluation_seat") == "requirement"
        ):
            payload = dict(out["result"]["payload"])
            payload["findings"] = [finding(ticket)]
            out["result"] = {**out["result"], "payload": payload}
        return out


class RouterExecutor:
    def __init__(self, planner: PlanningExecutor, direct: DirectModelExecutor) -> None:
        self.planner, self.direct = planner, direct
        self.author_tickets: list[dict[str, Any]] = []
        self.legacy_tickets: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        kind = str(ticket.get("response_kind") or "")
        if kind.startswith("evaluation_author_"):
            self.author_tickets.append(copy.deepcopy(dict(ticket)))
            return self.direct.run(ticket, run_dir, on_start=on_start)
        if kind == "evaluation_revision":
            self.legacy_tickets.append(copy.deepcopy(dict(ticket)))
        return self.planner.run(ticket, run_dir, on_start=on_start)


def _find_prefixed_number(text: str, keywords: str) -> int | None:
    match = re.search(rf"(?:{keywords})[^\n\d]{{0,30}}(\d{{1,6}})", text, re.I)
    return int(match.group(1)) if match else None


def part_prompt_errors(prompt: str, original_len: int, budget: int) -> list[str]:
    errors: list[str] = []
    if _find_prefixed_number(prompt, BUDGET_WORDS) != budget:
        errors.append(f"prompt 未显式声明片段字符预算 {budget}")
    if _find_prefixed_number(prompt, ORIGINAL_LEN_WORDS) != original_len:
        errors.append(f"prompt 未显式给出待修订片段原长度 {original_len}")
    if not re.search(
        rf"(?:{LIMIT_WORDS})[^\n\d]{{0,30}}{budget}[^\n\d]{{0,15}}(?:{UNIT_WORDS})", prompt, re.I
    ):
        errors.append(f"prompt 未明确要求 part_content 不超过 {budget} 字符")
    if not re.search(
        r"part_content[^\n]{0,80}(?:非空|不能为空|不为空|不能是空|不得为空|不可为空|non-?empty)"
        r"|(?:非空|不能为空|不为空|不能是空|不得为空|不可为空|non-?empty)[^\n]{0,80}part_content",
        prompt,
        re.I,
    ):
        errors.append("prompt 未明确要求 part_content 非空")
    if not re.search(
        r"(?:保留|不要省略|不得省略|不可省略|不要丢失)[^\n]{0,120}既有"
        r"|既有[^\n]{0,120}(?:保留|不要省略|不得省略|不可省略)",
        prompt,
    ):
        errors.append("prompt 未明确要求保留既有有效内容")
    return errors


def _reply(payload: Any) -> Any:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(
        stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)]
    )


def _decode_line(prompt: str, marker: str) -> Any:
    for line in prompt.splitlines():
        if marker in line:
            tail = line.split(marker, 1)[1].strip()
            try:
                return json.JSONDecoder().raw_decode(tail)[0]
            except ValueError as exc:
                raise VerifyFailure(f"meta prompt {marker} 后不是 JSON: {tail[:120]!r}") from exc
    raise VerifyFailure(f"meta prompt 缺少标记: {marker}")


class FakeClient:
    def __init__(
        self,
        runs_dir: Path,
        *,
        budget: int,
        schedule: dict[tuple[int, int], str] | None = None,
        exact_boundary_last: bool = False,
    ) -> None:
        self.runs_dir, self.budget = runs_dir, budget
        self.schedule = dict(schedule or {})
        self.exact_boundary_last = exact_boundary_last
        self.messages = self
        self.calls: list[dict[str, Any]] = []
        self.occurrence: dict[int, int] = {}

    def _run_dir(self) -> Path | None:
        matches = sorted(p.parent for p in self.runs_dir.rglob("state.json"))
        return matches[0] if matches else None

    def _draft_snapshot(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "exists": False,
            "header_budget": None,
            "part_nos": [],
            "content_lens": [],
            "author_response_exists": False,
            "r2_exists": False,
        }
        rd = self._run_dir()
        if rd is None:
            return info
        ev1 = rd / "evaluations" / EID1
        info["author_response_exists"] = (ev1 / "author-response.json").exists()
        info["r2_exists"] = (rd / "targets" / f"{R2}.md").exists()
        draft = ev1 / "author-draft.json"
        if not draft.is_file():
            return info
        data = read_json(draft)
        parts = [p for p in data.get("parts") or [] if isinstance(p, Mapping)]
        info.update(
            exists=True,
            header_budget=data.get("author_revision_chunk_chars"),
            part_nos=[p.get("part_no") for p in parts],
            content_lens=[len(str(p.get("content") or "")) for p in parts],
        )
        return info

    def create(self, **kwargs: Any) -> Any:
        prompt = kwargs["messages"][-1]["content"]
        record: dict[str, Any] = {
            "max_tokens": kwargs.get("max_tokens"),
            "prompt": prompt,
            "outcome": "unexpected",
            "kind": "unexpected",
        }
        self.calls.append(record)
        if "本次只修订章节《" in prompt and "<<<PART\n" in prompt:
            return self._part(record, prompt)
        if "修订后的完整提案（只读参考" in prompt and "【输出绑定" in prompt:
            return self._meta(record, prompt)
        return _reply({"unexpected": True})

    def _part(self, record: dict[str, Any], prompt: str) -> Any:
        record["kind"] = "part"
        match, body_match = PART_RE.search(prompt), PART_BODY_RE.search(prompt)
        check(match is not None and body_match is not None, "part prompt 缺少片段标题/PART 定界")
        assert match is not None and body_match is not None
        heading, part_no, total = match.group(1), int(match.group(2)), int(match.group(3))
        original = body_match.group(1)
        occurrence = self.occurrence.get(part_no, 0) + 1
        self.occurrence[part_no] = occurrence
        record.update(
            heading=heading,
            part_no=part_no,
            total=total,
            original_len=len(original),
            occurrence=occurrence,
            snapshot=self._draft_snapshot(),
        )
        if (mode := self.schedule.get((part_no, occurrence))) is not None:
            return self._bad_part(record, mode)
        errors = part_prompt_errors(prompt, len(original), self.budget)
        stated = _find_prefixed_number(prompt, BUDGET_WORDS)
        record.update(stated_budget=stated, prompt_errors=errors)
        if errors or stated != self.budget:
            record["outcome"] = "prompt_contract_missing"
            return _reply({"part_content": "超" * (self.budget + 1)})
        revised = self._revised(original, stated, part_no, total)
        record.update(outcome="success", revised_text=revised, revised_len=len(revised))
        return _reply({"part_content": revised})

    def _bad_part(self, record: dict[str, Any], mode: str) -> Any:
        record["outcome"] = mode
        if mode == "blank":
            return _reply({"part_content": "   "})
        if mode == "over_budget":
            record["over_len"] = self.budget + 1
            return _reply({"part_content": "超" * (self.budget + 1)})
        if mode == "extra":
            return _reply({"part_content": "合法片段字段但包含额外字段", "extra": 1})
        raise VerifyFailure(f"未知失败模式: {mode}")

    def _revised(self, original: str, budget: int, part_no: int, total: int) -> str:
        core = original.rstrip()
        trail = original[len(core) :]
        body = MARKER + core[len(MARKER) :] if len(core) >= len(MARKER) else MARKER[: len(core)]
        revised = body + trail
        if self.exact_boundary_last and part_no == total:
            revised = body + ("补" * (budget - len(body) - len(trail))) + trail
        check(
            bool(revised.strip()) and len(revised) <= budget, f"fake 修订片段越界: {len(revised)}"
        )
        return revised

    def _meta(self, record: dict[str, Any], prompt: str) -> Any:
        record.update(kind="meta", snapshot=self._draft_snapshot())
        bound = _decode_line(prompt, "author_response 固定字段必须逐字等于：")
        required = _decode_line(prompt, "items[].finding_id 必须恰好覆盖：")
        check(
            isinstance(bound, Mapping) and isinstance(required, list) and bool(required),
            "meta prompt 绑定异常",
        )
        response = dict(bound)
        response["items"] = [
            {
                "finding_id": fid,
                "action": "fixed",
                "change_location": "## Proposed Solution",
                "statement": "已按修改要求完成分段修订并保持既有内容连续。",
                "evidence": [{"source": "proposal", "ref": "修订后的提案正文", "quote": QUOTE}],
            }
            for fid in required
        ]
        record.update(outcome="success", bound=bound, required=required, response=response)
        return _reply({"author_response": response})


def run_orch(
    case_dir: Path,
    planner: FixturePlanner,
    fake: FakeClient,
    *,
    attempt_limit: int | None = None,
) -> tuple[Path, dict[str, Any], RouterExecutor]:
    case_dir.mkdir(parents=True, exist_ok=True)
    cfg = case_dir / "se.toml"
    text = f"[evaluation]\nauthor_revision_chunk_chars = {BUDGET}\n"
    if attempt_limit is not None:
        text += f"\n[run]\nattempt_limit = {attempt_limit}\n"
    cfg.write_text(text, encoding="utf-8")
    fake.runs_dir = case_dir / "runs"
    router = RouterExecutor(planner, DirectModelExecutor(client=fake, max_tokens=MAX_TOKENS))
    orch = Orchestrator(
        case_dir / "runs",
        config=load_config(cfg),
        direct_executor=router,
        doc_verify=planner.verify,
        probe=lambda _ticket, _run: 0,
    )
    run_dir = Path(orch.run_to_completion("ticket85 离线验证"))
    return run_dir, read_json(run_dir / "state.json"), router


def tickets_list(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = state.get("tickets") or []
    values = raw.values() if isinstance(raw, Mapping) else raw
    return [dict(item) for item in values if isinstance(item, Mapping)]


def part_tickets_from_state(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [t for t in tickets_list(state) if t.get("response_kind") == "evaluation_author_part"]


def validate_part_records(
    state: Mapping[str, Any], router: RouterExecutor, proposal: str, budget: int
) -> list[tuple[str, int, int, str]]:
    state_parts = part_tickets_from_state(state)
    dispatched = [
        rec for rec in router.author_tickets if rec.get("response_kind") == "evaluation_author_part"
    ]
    check(bool(state_parts) and len(state_parts) == len(dispatched), "part ticket 数量不一致或缺失")
    by_id = {str(t.get("id")): t for t in state_parts}
    check(len(by_id) == len(state_parts), "state part ticket id 重复")
    parsed: list[tuple[str, int, int, str]] = []
    totals: set[int] = set()
    for rec in dispatched:
        tid = str(rec.get("id"))
        check(tid in by_id, f"派发 part ticket {tid} 未出现在 state.json")
        ticket = by_id[tid]
        prompt, schema = ticket.get("prompt"), ticket.get("schema")
        check(isinstance(prompt, str) and bool(prompt), f"{tid} 缺少非空 prompt")
        check(prompt == rec.get("prompt"), f"{tid} state prompt 与派发不一致")
        check(isinstance(schema, Mapping) and schema == rec.get("schema"), f"{tid} schema 不一致")
        check(
            ticket.get("evaluation_part_chars") == budget
            and rec.get("evaluation_part_chars") == budget,
            f"{tid} evaluation_part_chars 未绑定预算 {budget}",
        )
        match, body_match = PART_RE.search(prompt), PART_BODY_RE.search(prompt)
        check(match is not None and body_match is not None, f"{tid} prompt 缺少片段定界")
        assert match is not None and body_match is not None
        heading, part_no, total = match.group(1), int(match.group(2)), int(match.group(3))
        original = body_match.group(1)
        check(bool(original.strip()) and original in proposal, f"{tid} 待修订片段异常")
        check(len(original) <= budget, f"{tid} 原片段长度 {len(original)} 超过预算 {budget}")
        check(
            part_no == ticket.get("evaluation_part_no") == rec.get("evaluation_part_no")
            and total == ticket.get("evaluation_part_total") == rec.get("evaluation_part_total")
            and 1 <= part_no <= total,
            f"{tid} 片段序号/总数状态不一致: {part_no}/{total}",
        )
        check(ticket.get("status") in {"DONE", "FAILED", "NEEDS_HUMAN"}, f"{tid} 状态异常")
        totals.add(total)
        errors = part_prompt_errors(prompt, len(original), budget)
        check(not errors, f"{tid} prompt 未满足预算声明契约: {'; '.join(errors)}")
        props = schema.get("properties") if isinstance(schema, Mapping) else None
        check(isinstance(props, Mapping) and set(props) == {"part_content"}, f"{tid} schema 异常")
        part = props.get("part_content") if isinstance(props, Mapping) else None
        check(isinstance(part, Mapping), f"{tid} schema 缺少 part_content")
        assert isinstance(part, Mapping)
        check(
            part.get("type") == "string"
            and part.get("minLength") == 1
            and part.get("pattern") == r"\S",
            f"{tid} part_content 基础约束变化: {part}",
        )
        check(
            part.get("maxLength") == budget,
            f"{tid} schema.properties.part_content.maxLength={part.get('maxLength')!r}，期望 {budget}",
        )
        check(
            schema.get("additionalProperties") is False
            and schema.get("required") == ["part_content"],
            f"{tid} schema 额外字段/必填声明异常",
        )
        parsed.append((heading, part_no, total, original))
    check(len(totals) == 1, f"part ticket total 不一致: {sorted(totals)}")
    return parsed


def check_artifact_matches(artifacts_text: str, proposal_text: str) -> None:
    def body(text: str) -> str:
        return text.split("---\n", 2)[-1].strip() if text.startswith("---\n") else text.strip()

    check(
        bool(body(proposal_text)) and body(artifacts_text) == body(proposal_text),
        "artifacts 正文与 r2 不一致",
    )


def has_any(text: str, *words: str) -> bool:
    lowered = text.lower()
    return any(word.lower() in lowered for word in words)


def budget_error(text: str) -> bool:
    return str(BUDGET) in text or has_any(
        text, "budget", "limit", "chunk", "exceed", "length", "max", "超", "预算", "过长", "长度"
    )


def extra_error(text: str) -> bool:
    return has_any(text, "未声明", "额外", "多字段", "unexpected", "additional", "extra")


def blank_error(text: str) -> bool:
    return not extra_error(text) and has_any(
        text, "fields", "invalid", "empty", "blank", "空", "字段"
    )


def assert_completed_accepted(state: Mapping[str, Any], run_dir: Path) -> str:
    check(state.get("status") == "completed", f"run 未 completed: {state.get('status')}")
    ev = state.get("evaluation") or {}
    check(
        ev.get("status") == "accepted"
        and ev.get("current_evaluation_id") == EID2
        and ev.get("current_proposal_revision_id") == R2,
        f"最终评价状态异常: {ev}",
    )
    ev1 = run_dir / "evaluations" / EID1
    check(not (ev1 / "author-draft.json").exists(), "成功后 author-draft.json 未删除")
    response = read_json(ev1 / "author-response.json")
    check(
        response.get("schema_version") == "se.evaluation.author_response.v1"
        and response.get("evaluation_id") == EID1
        and response.get("proposal_revision_id") == R2
        and response.get("human_decision_id") is None,
        f"author-response 绑定异常: {response}",
    )
    check(
        [item.get("finding_id") for item in response.get("items", [])] == [FINDING_ID],
        f"author-response 未覆盖 finding: {response.get('items')}",
    )
    r2 = (run_dir / "targets" / f"{R2}.md").read_text(encoding="utf-8")
    check(bool(r2.strip()), "r2 快照为空")
    check_artifact_matches((run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8"), r2)
    check(
        read_json(run_dir / "evaluations" / EID2 / "decision.json").get("outcome") == "pass",
        "eval-0002 未 pass",
    )
    return r2


def _long_run(
    case_dir: Path,
    schedule: dict[tuple[int, int], str] | None = None,
    attempt_limit: int | None = None,
    exact: bool = False,
) -> tuple[str, Path, dict[str, Any], FakeClient, list[tuple[str, int, int, str]]]:
    proposal = long_proposal()
    fake = FakeClient(
        case_dir / "runs", budget=BUDGET, schedule=schedule, exact_boundary_last=exact
    )
    run_dir, state, router = run_orch(
        case_dir, FixturePlanner(proposal), fake, attempt_limit=attempt_limit
    )
    return proposal, run_dir, state, fake, validate_part_records(state, router, proposal, BUDGET)


def main_scenario(case_dir: Path) -> str:
    proposal, run_dir, state, fake, parsed = _long_run(
        case_dir, schedule={(2, 1): "over_budget"}, attempt_limit=2, exact=True
    )
    check(len(proposal) > BUDGET and state.get("status") == "completed", "长方案分段流程未完成")
    total = parsed[0][2]
    check(
        total >= 3 and [p[1] for p in parsed] == [1, 2, 2] + list(range(3, total + 1)),
        "分段序号异常",
    )
    check(all(len(p[3]) < BUDGET for p in parsed), "夹具存在原片段长度等于预算的片段")
    task = next(t for t in state.get("tasks") or [] if t.get("id") == TASK_ID)
    check(
        [a.get("outcome") for a in task.get("attempts") or []] == ["FAIL_CONTRACT", "PASS"],
        f"超预算应先 FAIL_CONTRACT 再恢复 PASS: {task.get('attempts')}",
    )
    part_calls = [c for c in fake.calls if c.get("kind") == "part"]
    meta_calls = [c for c in fake.calls if c.get("kind") == "meta"]
    expected = [(1, "success"), (2, "over_budget"), (2, "success")] + [
        (number, "success") for number in range(3, total + 1)
    ]
    check(len(part_calls) + len(meta_calls) == len(fake.calls), "出现意外模型调用")
    check(
        [(c.get("part_no"), c.get("outcome")) for c in part_calls] == expected,
        f"片段调用/断点续跑异常: {[(c.get('part_no'), c.get('outcome')) for c in part_calls]}",
    )
    check(
        len(meta_calls) == 1 and all(c.get("max_tokens") == MAX_TOKENS for c in fake.calls),
        "meta/max_tokens 异常",
    )
    over = next(c for c in part_calls if c.get("outcome") == "over_budget")
    check(over.get("over_len") == BUDGET + 1, "超预算 fake 未产生 N+1 字符合法 JSON")
    success_calls = [c for c in part_calls if c.get("outcome") == "success"]
    check(success_calls[-1]["revised_len"] == BUDGET, "末片段未覆盖恰好等于预算 N 的合法边界")
    completed: list[int] = []
    for call in part_calls:
        snap = call["snapshot"]
        if not completed:
            check(not snap["exists"], f"首片段调用前不应存在草稿: {snap}")
        else:
            check(
                snap["exists"]
                and snap["header_budget"] == BUDGET
                and snap["part_nos"] == list(completed)
                and all(0 < length <= BUDGET for length in snap["content_lens"])
                and not snap["author_response_exists"]
                and not snap["r2_exists"],
                f"p{call.get('part_no')} 调用前断点草稿未绑定预算 {BUDGET}: {snap}",
            )
        if call.get("outcome") == "success":
            completed.append(int(call["part_no"]))
    check(completed == list(range(1, total + 1)), f"成功片段覆盖不连续: {completed}")
    meta_snap = meta_calls[0]["snapshot"]
    check(
        meta_snap["exists"]
        and meta_snap["header_budget"] == BUDGET
        and meta_snap["part_nos"] == list(range(1, total + 1))
        and not meta_snap["author_response_exists"]
        and not meta_snap["r2_exists"],
        f"meta 调用前草稿/正式产物状态异常: {meta_snap}",
    )
    failed = [t for t in part_tickets_from_state(state) if t.get("status") == "FAILED"]
    error = str(failed[0].get("error") or "") if len(failed) == 1 else ""
    check(bool(error) and budget_error(error), f"超预算失败 ticket 未显式说明预算原因: {error!r}")
    r2 = assert_completed_accepted(state, run_dir)
    check(
        ("超" * (BUDGET + 1)) not in r2
        and r2.count(MARKER) == total
        and success_calls[-1]["revised_text"] in r2,
        "最终 r2 标记/恰好 N 片段/超预算隔离异常",
    )
    for heading in HEADINGS:
        check(
            len(re.findall(rf"^{re.escape(heading)}$", r2, re.M)) == 1,
            f"最终提案标题 {heading} 异常",
        )
    return (
        f"main: budget={BUDGET}, total={total}, all part tickets prompt+schema bound, "
        f"N+1 rejected then resumed, exact-N accepted, eval accepted"
    )


def strict_exhaustion_scenario(case_dir: Path) -> str:
    proposal, run_dir, state, fake, _parsed = _long_run(
        case_dir,
        schedule={(2, 1): "blank", (2, 2): "over_budget", (2, 3): "extra"},
        attempt_limit=3,
    )
    check(state.get("status") == "needs_human", f"耗尽场景未 needs_human: {state.get('status')}")
    task = next(t for t in state.get("tasks") or [] if t.get("id") == TASK_ID)
    check(
        task.get("status") == "NEEDS_HUMAN"
        and task.get("evaluation_waiting") == "execution_failed",
        f"P-EVALUATION task 耗尽状态异常: {task}",
    )
    check(
        [a.get("outcome") for a in task.get("attempts") or []] == ["FAIL_CONTRACT"] * 3,
        f"耗尽 attempts 应全为 FAIL_CONTRACT: {task.get('attempts')}",
    )
    part_calls = [c for c in fake.calls if c.get("kind") == "part"]
    check(
        [(c.get("part_no"), c.get("outcome")) for c in part_calls]
        == [(1, "success"), (2, "blank"), (2, "over_budget"), (2, "extra")],
        f"严格校验失败序列异常: {[(c.get('part_no'), c.get('outcome')) for c in part_calls]}",
    )
    draft_path = run_dir / "evaluations" / EID1 / "author-draft.json"
    check(draft_path.is_file(), "耗尽后应保留仅含 p1 的可恢复草稿")
    draft = read_json(draft_path)
    parts = draft.get("parts") or []
    p1 = next(c for c in part_calls if c.get("part_no") == 1 and c.get("outcome") == "success")
    check(
        draft.get("author_revision_chunk_chars") == BUDGET
        and [p.get("part_no") for p in parts] == [1]
        and parts[0].get("content") == p1.get("revised_text")
        and 0 < len(str(parts[0].get("content") or "")) <= BUDGET,
        f"非法片段被写入草稿或 p1 丢失: {draft}",
    )
    for call in part_calls:
        if call.get("part_no") == 2:
            snap = call["snapshot"]
            check(
                snap["exists"] and snap["header_budget"] == BUDGET and snap["part_nos"] == [1],
                f"p2 失败重试前断点不是预算绑定 p1 草稿: {snap}",
            )
    failed = [
        t for t in part_tickets_from_state(state) if t.get("status") in {"FAILED", "NEEDS_HUMAN"}
    ]
    errors = [str(t.get("error") or "") for t in failed]
    check(len(failed) == 3 and all(errors), f"失败 part ticket/error 数量异常: {errors}")
    check(any(blank_error(e) for e in errors), f"空白片段未显式 FAIL_CONTRACT: {errors}")
    check(any(extra_error(e) for e in errors), f"额外字段片段未显式 FAIL_CONTRACT: {errors}")
    check(any(budget_error(e) for e in errors), f"超预算片段未显式 FAIL_CONTRACT: {errors}")
    check(
        any(t.get("status") == "NEEDS_HUMAN" for t in failed),
        "耗尽后最后失败 ticket 应 NEEDS_HUMAN",
    )
    check(
        not (run_dir / "evaluations" / EID1 / "author-response.json").exists(),
        "耗尽后写 author-response",
    )
    snapshots = sorted(p.name for p in (run_dir / "targets").glob("proposal-*.md"))
    check(snapshots == [f"{R1}.md"], f"耗尽后不应产生 r2 快照: {snapshots}")
    check((run_dir / "targets" / f"{R1}.md").read_text(encoding="utf-8") == proposal, "r1 被改写")
    artifacts = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
    check_artifact_matches(artifacts, proposal)
    check(MARKER not in artifacts, "耗尽后正式提案被部分修订污染")
    check(not (run_dir / "evaluations" / EID2).exists(), "耗尽后不应开始 eval-0002")
    ev = state.get("evaluation") or {}
    check(ev.get("status") != "accepted", f"耗尽后不应 accepted: {ev}")
    return (
        "strict-exhaustion: blank/over-N/extra all explicit FAIL_CONTRACT, 3 attempts exhausted, "
        "draft keeps budget-bound p1, no formal r2/response/acceptance"
    )


def short_scenario(case_dir: Path) -> str:
    proposal = short_proposal()
    check(len(proposal) < BUDGET and str(BUDGET) not in proposal, "短方案夹具异常")
    fake = FakeClient(case_dir / "runs", budget=BUDGET)
    run_dir, state, router = run_orch(case_dir, FixturePlanner(proposal), fake)
    check(not fake.calls, f"短方案不应走分段 provider 调用: {len(fake.calls)}")
    check(
        len(router.legacy_tickets) == 1
        and router.legacy_tickets[0].get("response_kind") == "evaluation_revision",
        "短方案应恰好一次 evaluation_revision",
    )
    legacy = [t for t in tickets_list(state) if t.get("response_kind") == "evaluation_revision"]
    check(len(legacy) == 1, f"短方案 state 缺少单次 evaluation_revision: {len(legacy)}")
    check(
        not [
            t
            for t in tickets_list(state)
            if str(t.get("response_kind") or "").startswith("evaluation_author_")
        ],
        "短方案不应派发分段/meta 票",
    )
    prompt, schema = legacy[0].get("prompt"), legacy[0].get("schema")
    check(
        isinstance(prompt, str)
        and prompt == router.legacy_tickets[0].get("prompt")
        and "原提案正文（只读参考" in prompt
        and "proposal_content" in prompt,
        "短方案 prompt 丢失既有单次修订语义",
    )
    check(
        "本次只修订章节" not in prompt and str(BUDGET) not in prompt, "短方案 prompt 被分段语义污染"
    )
    check(
        schema == router.legacy_tickets[0].get("schema") == EXPECTED_LEGACY_SCHEMA,
        "短方案 schema 变化",
    )
    r2 = assert_completed_accepted(state, run_dir)
    check(MARKER not in r2, "短方案不应出现分段修订标记")
    return "short: single evaluation_revision, prompt/schema unchanged, no budget leak, accepted"


def main() -> int:
    CASE.mkdir(parents=True, exist_ok=True)
    passed: list[str] = []
    try:
        cases: tuple[tuple[str, Callable[[Path], str]], ...] = (
            ("main", main_scenario),
            ("strict-exhaustion", strict_exhaustion_scenario),
            ("short", short_scenario),
        )
        for label, fn in cases:
            summary = fn(CASE / label)
            passed.append(summary)
            print(f"[85 verify] PASS {label} — {summary}", flush=True)
        print(f"[85 verify] ALL PASS ({len(passed)} scenarios): #85 verified.", flush=True)
        return 0
    except BaseException as exc:  # noqa: BLE001 - verifier surfaces precise red reason
        print(f"[85 verify] FAIL — {type(exc).__name__}: {exc}", flush=True)
        if not isinstance(exc, (VerifyFailure, AssertionError)):
            traceback.print_exc()
        print(f"[85 verify] passed before failure: {len(passed)}", flush=True)
        return 1
    finally:
        if os.environ.get("T85_KEEP") == "1":
            print(f"[85 verify] kept temp dir for diagnosis: {CASE}", flush=True)
        else:
            for _ in range(3):
                try:
                    shutil.rmtree(CASE)
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.1)
            print(f"[85 verify] temp dir cleaned: {not CASE.exists()}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
