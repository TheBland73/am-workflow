"""Long author revisions are bounded, resumable, and fail closed (#83)."""

from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from se import DirectModelExecutor, Orchestrator, PlanningExecutor, load_config
from se.contracts import check_schema

pytestmark = pytest.mark.unit


def _reply(payload: Any, *, stop_reason: str = "end_turn", text: str | None = None) -> Any:
    body = text if text is not None else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=body)],
    )


class _FakeMessages:
    def __init__(self, failures: dict[tuple[str, int], str]) -> None:
        self.failures = dict(failures)
        self.calls: list[tuple[str, int, str, int]] = []
        self.on_second_part: Callable[[], None] | None = None
        self.rstrip_parts = False

    def create(self, **kwargs: Any) -> Any:
        prompt = kwargs["messages"][0]["content"]
        if (target := re.search(r"<<<PART\n(.*?)\nPART>>>", prompt, re.S)) is not None:
            tag = re.search(r"第 (\d+)/(\d+) 个片段", prompt)
            assert tag is not None
            kind, number = "part", int(tag.group(1))
            original = target.group(1)
            revised = original.rstrip() + "\n（修订片段：已按要求更新）\n"
            if self.rstrip_parts:
                revised = revised.rstrip()
            payload: Any = {"part_content": revised}
        else:
            assert "输出 JSON 形状为：" in prompt
            kind, number = "meta", 0
            bound = re.search(r"固定字段必须逐字等于：(\{[^\n]+\})", prompt)
            ids_match = re.search(r"必须恰好覆盖：(\[[^\n]*?\])（", prompt)
            assert bound is not None and ids_match is not None
            fields = json.loads(bound.group(1))
            evidence = [{"source": "proposal", "ref": "## Proposed Solution", "quote": "离线"}]
            items = []
            for fid in json.loads(ids_match.group(1)):
                item: dict[str, Any] = {"finding_id": fid, "action": "fixed"}
                item.update(statement="已按意见修订", evidence=evidence)
                item["change_location"] = "## Proposed Solution"
                items.append(item)
            payload = {"author_response": {**fields, "items": items}}
        if self.on_second_part is not None and kind == "part" and number == 2:
            inspect_draft, self.on_second_part = self.on_second_part, None
            inspect_draft()
        mode = self.failures.pop((kind, number), "ok")
        self.calls.append((kind, number, mode, int(kwargs["max_tokens"])))
        if mode == "length":
            return _reply(None, stop_reason="max_tokens", text='{"part_content":"半截')
        if mode == "json":
            return _reply(None, text="{not-json")
        if mode == "contract":
            return _reply({"unexpected": True})
        if mode == "empty":
            return _reply({"part_content": "   "} if kind == "part" else {"author_response": {}})
        if mode == "overlong":
            return _reply({"part_content": revised + ("超" * 2000)})
        return _reply(payload)


class _Client:
    def __init__(self, failures: dict[tuple[str, int], str]) -> None:
        self.messages = _FakeMessages(failures)


class _Planner(PlanningExecutor):
    """Real PlanningExecutor with one blocking finding and a long proposal body."""

    def __init__(self, *, long_chars: int = 0) -> None:
        self.long_chars = long_chars
        self.model = DirectModelExecutor(max_tokens=16384, client=_Client({}))

    def run(self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None) -> Any:
        kind = ticket.get("response_kind")
        if kind in {"evaluation_author_part", "evaluation_author_meta"}:
            return self.model.run(ticket, run_dir, on_start=on_start)
        out = copy.deepcopy(dict(super().run(ticket, run_dir, on_start=on_start)))
        if ticket.get("task_id") == "P-PROPOSAL" and self.long_chars:
            doc = out["result"]["payload"]["document"]
            marker = "## Proposed Solution\n\n"
            paragraphs = "".join(
                f"长方案段落 {i:02d}：" + ("离线验证内容。" * 18) + "\n\n"
                for i in range((self.long_chars // 120) + 1)
            )
            out["result"]["payload"]["document"] = doc.replace(marker, marker + paragraphs, 1)
        if kind == "evaluation_review" and ticket.get("evaluation_seat") == "requirement":
            if ticket.get("round_no") == 1:
                eid, seat = ticket["evaluation_id"], ticket["evaluation_seat"]
                rid = ticket["target"]["proposal_revision_id"]
                finding: dict[str, Any] = {
                    "id": f"{eid}/{seat}/F01",
                    "seat": seat,
                    "severity": "blocking",
                    "kind": "fixable",
                    "category": "scope",
                    "claim": "长方案需要作者修订",
                    "rationale": "回归夹具：触发分段修订",
                    "missing_material": "",
                    "required_change": "按意见修订方案",
                    "status": "open",
                    "affected_goal_or_rule": "G-01",
                    "target": {
                        "artifact": "proposal",
                        "revision": rid,
                        "anchor": "## Proposed Solution",
                        "quote": "离线",
                    },
                    "evidence": [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "离线"}],
                }
                out["result"]["payload"]["findings"] = [finding]
        return out


def _run(
    tmp_path: Path,
    failures: dict[tuple[str, int], str],
    *,
    long_chars: int,
    chunk: int,
    check_draft_schema: bool = False,
    rstrip_parts: bool = False,
    corrupt_draft: Callable[[Path], None] | None = None,
) -> tuple[dict[str, Any], list[tuple[str, int, str, int]], Path]:
    cfg = tmp_path / "se.toml"
    cfg.write_text(f"[evaluation]\nauthor_revision_chunk_chars = {chunk}\n", encoding="utf-8")
    planner = _Planner(long_chars=long_chars)
    client = _Client(failures)
    client.messages.rstrip_parts = rstrip_parts
    if corrupt_draft is not None:

        def corrupt() -> None:
            matches = list((tmp_path / "runs").glob("*/evaluations/eval-0001/author-draft.json"))
            assert len(matches) == 1
            corrupt_draft(matches[0])

        client.messages.on_second_part = corrupt
    if check_draft_schema:

        def inspect_draft() -> None:
            matches = list((tmp_path / "runs").glob("*/state.json"))
            assert len(matches) == 1
            run_dir = matches[0].parent
            draft_path = run_dir / "evaluations" / "eval-0001" / "author-draft.json"
            draft = json.loads(draft_path.read_text(encoding="utf-8"))
            assert draft["parent_content_hash"].startswith("sha256:")
            assert [part["part_no"] for part in draft["parts"]] == [1]
            assert draft["parts"][0]["original_hash"].startswith("sha256:")
            issues = check_schema(run_dir)
            assert not any(
                "author-draft.json" in json.dumps(issue, ensure_ascii=False) for issue in issues
            ), issues

        client.messages.on_second_part = inspect_draft
    planner.model = DirectModelExecutor(max_tokens=16384, client=client)
    orch = Orchestrator(
        tmp_path / "runs",
        config=load_config(cfg),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run: 0,
    )
    box: dict[str, Any] = {"result": None, "error": None}

    def target() -> None:
        try:
            box["result"] = orch.run_to_completion("长方案作者修订回归")
        except BaseException as exc:  # surface in the test thread
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout=60.0)
    assert not thread.is_alive(), "orchestrator did not finish"
    assert box["error"] is None, repr(box["error"])
    run_dir = Path(box["result"])
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    return state, client.messages.calls, run_dir


def test_long_author_revision_segments_and_reuses_completed_parts(tmp_path: Path) -> None:
    state, calls, run_dir = _run(tmp_path, {("part", 2): "length"}, long_chars=5500, chunk=1200)
    assert [c[:3] for c in calls].count(("part", 1, "ok")) == 1
    assert [c[:3] for c in calls].count(("part", 2, "length")) == 1
    assert [c[:3] for c in calls].count(("part", 2, "ok")) == 1
    assert {tokens for _, _, _, tokens in calls} == {16384}
    assert state["status"] == "completed"
    ev = state["evaluation"]
    assert ev["status"] == "accepted"
    task = next(t for t in state["tickets"] if t.get("provider_error"))
    assert task["provider_error"]["finish_reason"] == "length"
    assert task["provider_error"]["kind"] == "contract"
    proposal = (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8")
    assert proposal.count("## Proposed Solution") == 1
    assert proposal.count("修订片段：已按要求更新") >= 2
    assert "（修订片段：已按要求更新）" in (run_dir / "artifacts" / "proposal.md").read_text(
        encoding="utf-8"
    )
    assert not (run_dir / "evaluations" / "eval-0001" / "author-draft.json").exists()
    response = json.loads(
        (run_dir / "evaluations" / "eval-0001" / "author-response.json").read_text(encoding="utf-8")
    )
    assert response["proposal_revision_id"] == "proposal-0001-r2"
    assert response["human_decision_id"] is None
    eval_attempts = next(t["attempts"] for t in state["tasks"] if t.get("id") == "P-EVALUATION")
    assert [a["outcome"] for a in eval_attempts] == ["FAIL_CONTRACT", "PASS"]


def test_completed_draft_passes_schema_while_waiting_for_next_part(tmp_path: Path) -> None:
    state, _, _ = _run(tmp_path, {}, long_chars=3500, chunk=1200, check_draft_schema=True)
    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"


@pytest.mark.parametrize("mode", ["length", "json", "contract", "empty", "overlong"])
def test_part_failure_modes_retry_without_accepting_bad_output(tmp_path: Path, mode: str) -> None:
    state, calls, run_dir = _run(tmp_path, {("part", 2): mode}, long_chars=5500, chunk=1200)
    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"
    assert [c[:3] for c in calls].count(("part", 2, mode)) == 1
    assert [c[:3] for c in calls].count(("part", 2, "ok")) == 1
    assert not (run_dir / "evaluations" / "eval-0001" / "author-draft.json").exists()


def test_fragments_without_trailing_newlines_keep_headings_separate(tmp_path: Path) -> None:
    state, calls, run_dir = _run(tmp_path, {}, long_chars=3500, chunk=1200, rstrip_parts=True)
    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"
    assert all(c[2] == "ok" for c in calls if c[0] == "part")
    proposal = (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8")
    headings = ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")
    lines = [line.strip() for line in proposal.splitlines()]
    assert all(heading in lines for heading in headings)
    assert "（修订片段：已按要求更新）## " not in proposal
    assert not (run_dir / "evaluations" / "eval-0001" / "author-draft.json").exists()


def test_same_heading_fragments_without_trailing_newlines_keep_boundaries(
    tmp_path: Path,
) -> None:
    state, calls, run_dir = _run(tmp_path, {}, long_chars=3500, chunk=1200, rstrip_parts=True)
    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"
    parts = [call for call in calls if call[0] == "part"]
    assert len(parts) >= 3
    assert all(call[2] == "ok" for call in parts)
    proposal = (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8")
    marker = "（修订片段：已按要求更新）"
    assert proposal.count(marker) == len(parts)
    assert sum(line.endswith(marker) for line in proposal.splitlines()) == len(parts)
    assert f"{marker}长方案段落" not in proposal
    assert not (run_dir / "evaluations" / "eval-0001" / "author-draft.json").exists()


@pytest.mark.parametrize(
    "case",
    [
        "empty_parts",
        "float_round",
        "float_part_no",
        "float_part_total",
        "hash_type",
        "hash_length",
        "content_type",
        "empty_content",
        "oversized_content",
    ],
)
def test_corrupt_draft_fails_contract_without_reset_or_formal_output(
    tmp_path: Path, case: str
) -> None:
    saved: dict[str, bytes] = {}

    def corrupt(path: Path) -> None:
        draft = json.loads(path.read_text(encoding="utf-8"))
        if case == "empty_parts":
            draft["parts"] = []
        elif case == "float_round":
            draft["round_no"] = float(draft["round_no"])
        elif case == "float_part_no":
            draft["parts"][0]["part_no"] = float(draft["parts"][0]["part_no"])
        elif case == "float_part_total":
            draft["parts"][0]["part_total"] = float(draft["parts"][0]["part_total"])
        elif case == "hash_type":
            draft["parent_content_hash"] = 123
        elif case == "hash_length":
            draft["parts"][0]["original_hash"] = "sha256:" + ("0" * 63)
        elif case == "content_type":
            draft["parts"][0]["content"] = 123
        elif case == "empty_content":
            draft["parts"][0]["content"] = ""
        elif case == "oversized_content":
            draft["parts"][0]["content"] = "超" * 1201
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        saved["draft"] = path.read_bytes()

    state, calls, run_dir = _run(
        tmp_path,
        {("part", 2): "length"},
        long_chars=3500,
        chunk=1200,
        corrupt_draft=corrupt,
    )
    draft_path = run_dir / "evaluations" / "eval-0001" / "author-draft.json"
    assert draft_path.read_bytes() == saved["draft"]
    issues = json.dumps(check_schema(run_dir), ensure_ascii=False)
    assert "author-draft.json" in issues and "author draft" in issues
    assert [c[:3] for c in calls] == [("part", 1, "ok"), ("part", 2, "length")]
    assert state["status"] != "completed"
    assert state["evaluation"].get("status") != "accepted"
    assert not (run_dir / "targets" / "proposal-0001-r2.md").exists()
    assert not (run_dir / "evaluations" / "eval-0001" / "author-response.json").exists()
    assert "修订片段：已按要求更新" not in (run_dir / "artifacts" / "proposal.md").read_text(
        encoding="utf-8"
    )
    eval_attempts = next(t["attempts"] for t in state["tasks"] if t.get("id") == "P-EVALUATION")
    assert [a["outcome"] for a in eval_attempts][-1] == "FAIL_CONTRACT"


@pytest.mark.parametrize("mode", ["length", "json", "contract", "empty"])
def test_meta_failure_reuses_all_parts_and_never_writes_response(tmp_path: Path, mode: str) -> None:
    state, calls, run_dir = _run(tmp_path, {("meta", 0): mode}, long_chars=3500, chunk=1200)
    assert state["status"] == "completed"
    assert state["evaluation"]["status"] == "accepted"
    parts = [c for c in calls if c[0] == "part"]
    assert len(parts) >= 2
    assert [c[1] for c in parts] == list(range(1, len(parts) + 1))
    assert all(c[2] == "ok" for c in parts)
    assert [c[:3] for c in calls].count(("meta", 0, mode)) == 1
    assert [c[:3] for c in calls].count(("meta", 0, "ok")) == 1
    assert not (run_dir / "evaluations" / "eval-0001" / "author-draft.json").exists()


def test_short_author_revision_keeps_single_call_path(tmp_path: Path) -> None:
    state, calls, _ = _run(tmp_path, {}, long_chars=0, chunk=1200)
    assert state["status"] == "completed"
    assert calls == []


def test_part_prompt_and_schema_expose_chunk_budget(tmp_path: Path) -> None:
    state, _, _ = _run(tmp_path, {}, long_chars=3500, chunk=1200)
    assert state["status"] == "completed"
    parts = [t for t in state["tickets"] if t.get("response_kind") == "evaluation_author_part"]
    assert len(parts) >= 2
    for ticket in parts:
        prompt = ticket["prompt"]
        match = re.search(r"<<<PART\n(.*?)\nPART>>>", prompt, re.S)
        assert match is not None
        assert "本次片段字符预算：1200 字符" in prompt
        assert f"待修订片段原长度：{len(match.group(1))} 字符" in prompt
        assert "长度不得超过 1200 个字符" in prompt
        prop = ticket["schema"]["properties"]["part_content"]
        assert prop == {
            "type": "string",
            "minLength": 1,
            "pattern": r"\S",
            "maxLength": 1200,
        }
