#!/usr/bin/env python3
"""#82 verify: retry_evaluation must resume a pending request_revision.

Runs offline through the public ``se`` package root exports only:
Orchestrator + PlanningExecutor (planning-only, no CLI carrier, no network),
driving the resident run via the documented ``control/*.json`` evaluation-decision
channel.  A fake PlanningExecutor subclass injects one owner_decision blocking
finding in round 1 and makes the first three author revisions fail the contract;
after retry_evaluation the fifth evaluation attempt must select hd-0001 again,
write proposal-0001-r2 + author-response, pass eval-0002 and accept.

A second isolated run checks the pre-existing automatic revise -> pass path.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
for _key in list(os.environ):
    if _key.startswith("SE_PROVIDER") or _key.startswith("SE_MODEL_PROVIDER"):
        os.environ.pop(_key, None)
os.environ["UV_OFFLINE"] = "1"
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from se import Orchestrator, PlanningExecutor, load_config  # noqa: E402
from se.evaluation import (  # noqa: E402
    content_hash,
    resolve_accepted_proposal,
    validate_record,
)

TASK_ID = "P-EVALUATION"
EID1, EID2 = "eval-0001", "eval-0002"
R1, R2 = "proposal-0001-r1", "proposal-0001-r2"
FINDING_ID = "eval-0001/requirement/F01"
REQ1 = "#82 补充离线验证与恢复路径说明"
REASON1 = "#82 verify: 人工要求按阻塞意见修订方案"
REASON2 = "#82 verify: 人工决定重试评价以恢复待处理修订"
SECRET_KEY = "hd-9999"
SEATS = ("requirement", "feasibility", "delivery")


class VerifyFailure(AssertionError):
    """Deterministic verification failure."""


def check(condition: Any, message: str) -> None:
    if not condition:
        raise VerifyFailure(message)


def read_json(path: Path) -> Any:
    check(path.is_file(), f"缺少文件 {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def read_state(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "state.json"
    last: Exception | None = None
    for _ in range(8):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            last = exc
        time.sleep(0.01)
    raise VerifyFailure(f"state.json 不可读: {path} ({last})")


def task_by_id(state: Mapping[str, Any], task_id: str = TASK_ID) -> dict[str, Any] | None:
    for task in state.get("tasks") or []:
        if isinstance(task, dict) and task.get("id") == task_id:
            return task
    return None


def author_ticket_id(attempt_no: int) -> str:
    return f"{TASK_ID}-a{attempt_no}-{EID1}-author-r2"


def finding(ticket: Mapping[str, Any]) -> dict[str, Any]:
    eid, seat = ticket["evaluation_id"], ticket["evaluation_seat"]
    rid = ticket["target"]["proposal_revision_id"]
    row: dict[str, Any] = {
        "id": f"{eid}/{seat}/F01",
        "seat": seat,
        "severity": "blocking",
        "kind": "owner_decision",
        "category": "scope",
        "claim": "需要人工决定是否修订",
        "rationale": "#82 首轮评价需要人工决定",
        "missing_material": "",
        "required_change": REQ1,
        "status": "open",
        "affected_goal_or_rule": "G-01",
        "target": {
            "artifact": "proposal",
            "revision": rid,
            "anchor": "## Proposed Solution",
            "quote": "模板",
        },
        "evidence": [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "模板"}],
    }
    return row


def review_with_finding(
    planner: PlanningExecutor, ticket: Mapping[str, Any], kind: str
) -> dict[str, Any]:
    base = PlanningExecutor.run(planner, ticket, Path("."))
    out = copy.deepcopy(dict(base))
    payload = dict(out["result"]["payload"])
    row = finding(dict(ticket))
    row["kind"] = kind
    row["claim"] = "需要修订" if kind == "fixable" else row["claim"]
    payload["findings"] = [row]
    out["result"] = {**out["result"], "payload": payload}
    return out


class MainPlanner(PlanningExecutor):
    """Offline fake: owner decision in round 1, three contract failures, then success."""

    def __init__(self) -> None:
        self.author_calls: list[dict[str, Any]] = []
        self.during_author: dict[int, dict[str, Any]] = {}
        self.artifacts_after_author: str | None = None

    def run(self, ticket: Mapping[str, Any], run_dir: Path, *, on_start=None) -> Mapping[str, Any]:
        kind = ticket.get("response_kind")
        if kind == "evaluation_review":
            if ticket.get("evaluation_id") == EID2 and self.artifacts_after_author is None:
                # First eval-0002 review runs after the a5 author step but before
                # Orchestrator's D-061 post-PASS promotion of artifacts.
                self.artifacts_after_author = (
                    Path(run_dir) / "artifacts" / "proposal.md"
                ).read_text(encoding="utf-8")
            if (
                ticket.get("evaluation_id") == EID1
                and ticket.get("evaluation_seat") == "requirement"
                and ticket.get("round_no") == 1
            ):
                return review_with_finding(self, ticket, "owner_decision")
            return super().run(ticket, run_dir, on_start=on_start)
        if kind == "evaluation_revision":
            attempt = int(ticket.get("attempt_no") or 0)
            rr = ticket.get("revision_request") or {}
            call = {
                "ticket_id": ticket.get("id"),
                "attempt_no": attempt,
                "evaluation_id": ticket.get("evaluation_id"),
                "round_no": ticket.get("round_no"),
                "proposal_revision_id": ticket.get("proposal_revision_id"),
                "human_decision_id": ticket.get("human_decision_id"),
                "human_decision": copy.deepcopy(ticket.get("human_decision")),
                "required_finding_ids": sorted(
                    str(item.get("finding_id"))
                    for item in rr.get("items", [])
                    if isinstance(item, Mapping)
                ),
                "target": copy.deepcopy(ticket.get("target")),
            }
            self.author_calls.append(call)
            self.during_author[attempt] = copy.deepcopy(read_state(Path(run_dir)))
            if attempt in (2, 3, 4):
                # Technical contract failure: tamper a real response so binding validation rejects it.
                base = copy.deepcopy(dict(super().run(ticket, run_dir, on_start=on_start)))
                base["result"]["payload"]["author_response"]["human_decision_id"] = SECRET_KEY
                return base
            if attempt == 5:
                return super().run(ticket, run_dir, on_start=on_start)
            raise VerifyFailure(
                f"#82 非预期作者修订 ticket attempt_no={attempt} id={ticket.get('id')}"
            )
        return super().run(ticket, run_dir, on_start=on_start)


class AutoRevisePlanner(PlanningExecutor):
    """Offline fake: fixable blocking finding follows the unchanged automatic revise path."""

    def run(self, ticket: Mapping[str, Any], run_dir: Path, *, on_start=None) -> Mapping[str, Any]:
        if (
            ticket.get("response_kind") == "evaluation_review"
            and ticket.get("evaluation_id") == EID1
            and ticket.get("evaluation_seat") == "requirement"
            and ticket.get("round_no") == 1
        ):
            return review_with_finding(self, ticket, "fixable")
        return super().run(ticket, run_dir, on_start=on_start)


def launch(
    runs_dir: Path, idea: str, planner: PlanningExecutor
) -> tuple[Orchestrator, threading.Thread, dict[str, Any]]:
    oracle = Orchestrator(
        runs_dir,
        config=load_config(runs_dir.parent / "missing.toml"),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run: 0,
    )
    box: dict[str, Any] = {"run_dir": None, "error": None, "trace": None, "done": False}

    def target() -> None:
        try:
            box["run_dir"] = oracle.run_to_completion(idea, wait_for_control=True)
        except BaseException as exc:  # surfaced with #82 context by waiter
            box["error"] = f"{type(exc).__name__}: {exc}"
            box["trace"] = traceback.format_exc()
        finally:
            box["done"] = True

    thread = threading.Thread(target=target, name="ticket-82-orchestrator", daemon=True)
    runs_dir.mkdir(parents=True, exist_ok=True)
    thread.start()
    return oracle, thread, box


def wait_until(
    label: str,
    predicate: Callable[[], bool],
    box: Mapping[str, Any] | None = None,
    timeout: float = 60.0,
    interval: float = 0.05,
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        if box is not None and box.get("error"):
            raise VerifyFailure(
                f"waiting for {label}: run_to_completion raised {box['error']}\n{box.get('trace')}"
            )
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise VerifyFailure(f"#82 等待超时({timeout}s): {label}")
        time.sleep(interval)


def find_run_dir(runs_dir: Path, box: Mapping[str, Any], timeout: float = 15.0) -> Path:
    found: list[Path] = []

    def ready() -> bool:
        found[:] = sorted(
            p.parent for p in runs_dir.rglob("state.json") if (p.parent / "manifest.json").is_file()
        )
        return bool(found)

    wait_until("run_dir state.json 出现", ready, box, timeout)
    check(len(found) == 1, f"#82 预期恰好一个 run，实际 {[str(p) for p in found]}")
    return found[0]


def write_control(
    run_dir: Path,
    name: str,
    payload: Mapping[str, Any],
    box: Mapping[str, Any],
    timeout: float = 15.0,
) -> None:
    control_dir = run_dir / "control"
    control_dir.mkdir(parents=True, exist_ok=True)
    stem = name[:-5] if name.endswith(".json") else name
    final = control_dir / name
    tmp = control_dir / f".{name}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, final)
    done = control_dir / "done" / name
    rejected = control_dir / "rejected" / f"{stem}.reason.json"

    def consumed() -> bool:
        return done.exists() or rejected.exists()

    wait_until(f"控制命令 {name} 被消费", consumed, box, timeout)
    if rejected.exists():
        reason = read_json(rejected)
        raise VerifyFailure(f"#82 控制命令 {name} 被拒绝: {reason}")


def abort_run(run_dir: Path, thread: threading.Thread, box: dict[str, Any]) -> None:
    if not thread.is_alive():
        return
    try:
        state = read_state(run_dir)
        if state.get("status") not in {"completed", "failed"}:
            write_control(
                run_dir,
                "99-abort-after-masked-retry.json",
                {
                    "type": "evaluation-decision",
                    "evaluation_id": EID1,
                    "decision": "terminate",
                    "reason": "#82 verify abort after detecting masked retry",
                    "required_changes": [],
                },
                box,
                timeout=4.0,
            )
    except Exception:
        pass
    thread.join(timeout=4.0)


def events_of(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    check(path.is_file(), f"缺少 events.jsonl: {path}")
    result: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise VerifyFailure(f"events.jsonl 第 {line_no} 行不是完整 JSON: {exc}") from exc
        check(isinstance(item, dict), f"events.jsonl 第 {line_no} 行不是对象")
        result.append(item)
    return result


def assert_ticket_preserved(
    final_state: Mapping[str, Any], old_ticket: Mapping[str, Any], where: str
) -> None:
    tickets = {t.get("id"): t for t in final_state.get("tickets") or [] if isinstance(t, Mapping)}
    current = tickets.get(old_ticket.get("id"))
    check(current is not None, f"{where}: 旧 ticket {old_ticket.get('id')} 丢失")
    for key in (
        "id",
        "attempt_no",
        "task_id",
        "status",
        "response_kind",
        "evaluation_id",
        "round_no",
    ):
        check(
            current.get(key) == old_ticket.get(key),
            f"{where}: 旧 ticket {old_ticket.get('id')}.{key} 被改动",
        )


def split_document(text: str) -> tuple[list[str], list[str]]:
    lines = text.splitlines()
    check(len(lines) >= 2 and lines[0] == "---", "#82 方案文档缺少 frontmatter 起始 ---")
    ends = [i for i in range(1, len(lines)) if lines[i] == "---"]
    check(bool(ends), "#82 方案文档缺少 frontmatter 结束 ---")
    return lines[1 : ends[0]], lines[ends[0] + 1 :]


def frontmatter_fields(header: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in header:
        key, sep, value = line.partition(":")
        check(bool(sep) and bool(key.strip()), f"#82 非法 frontmatter 行: {line!r}")
        check(key not in fields, f"#82 frontmatter 字段重复: {key}")
        fields[key] = value.strip()
    return fields


def assert_document_version(text: str, expected_status: str) -> str:
    header, _body = split_document(text)
    fields = frontmatter_fields(header)
    check(
        fields.get("doc_status") == expected_status,
        f"#82 文档 doc_status 应为 {expected_status}: {fields.get('doc_status')}",
    )
    version = fields.get("version", "")
    check(
        len(version) == 8 and all(ch in "0123456789abcdef" for ch in version),
        f"#82 文档 version 应为 8 位十六进制: {version!r}",
    )
    lines = text.splitlines()
    version_at = [i for i, line in enumerate(lines) if line.startswith("version:")]
    check(len(version_at) == 1, f"#82 文档应恰有一行 version: {version_at}")
    without_version = lines[: version_at[0]] + lines[version_at[0] + 1 :]
    digest = hashlib.sha256(
        "\n".join(line.rstrip() for line in without_version).encode("utf-8")
    ).hexdigest()[:8]
    check(version == digest, f"#82 文档 version 与规范化内容哈希不符: {version} != {digest}")
    return version


def assert_artifacts_only_seal_transformed(final_text: str, r2_text: str, run_dir: Path) -> None:
    """Author step must sync r2 verbatim; final promotion may only seal it (D-061/D-069)."""
    pre_fields = frontmatter_fields(split_document(r2_text)[0])
    final_header, final_body = split_document(final_text)
    _r2_header, r2_body = split_document(r2_text)
    final_fields = frontmatter_fields(final_header)
    check(
        final_header[0] == split_document(r2_text)[0][0] and list(final_fields) == list(pre_fields),
        f"#82 封存改变了方案 frontmatter 字段顺序/结构: {list(final_fields)} vs {list(pre_fields)}",
    )
    allowed = {"doc_status", "depends_on", "version"}
    for key, value in pre_fields.items():
        if key not in allowed:
            check(
                final_fields.get(key) == value,
                f"#82 封存改动了非封存字段 {key}: {value!r} -> {final_fields.get(key)!r}",
            )
    check(pre_fields["doc_status"] == "draft", f"#82 r2 快照应为 draft: {pre_fields['doc_status']}")
    check(
        final_fields.get("doc_status") == "frozen",
        f"#82 完成后 artifacts/proposal.md 应已 frozen: {final_fields.get('doc_status')}",
    )
    check(final_body == r2_body, "#82 封存后 artifacts/proposal.md 正文/结构与 r2 快照不一致")
    assert_document_version(final_text, "frozen")
    # Only dependency version pins may change, and they must point at the final sealed docs.
    r2_deps = [
        part.strip()
        for part in pre_fields.get("depends_on", "").strip("[]").split(",")
        if part.strip()
    ]
    final_deps = [
        part.strip()
        for part in final_fields.get("depends_on", "").strip("[]").split(",")
        if part.strip()
    ]
    check(
        [d.partition("@")[0] for d in final_deps] == [d.partition("@")[0] for d in r2_deps],
        f"#82 封存改变了方案依赖集合/顺序: {r2_deps} -> {final_deps}",
    )
    for dep in final_deps:
        name, _, pinned = dep.partition("@")
        dep_path = run_dir / "artifacts" / f"{name}.md"
        if dep_path.is_file():
            dep_fields = frontmatter_fields(split_document(dep_path.read_text(encoding="utf-8"))[0])
            check(
                pinned == dep_fields.get("version"),
                f"#82 依赖 {name}@{pinned} 未对齐封存后版本 {dep_fields.get('version')}",
            )


def run_main_scenario(root: Path) -> None:
    planner = MainPlanner()
    runs_dir = root / "main-runs"
    _oracle, thread, box = launch(
        runs_dir, "#82 离线 verify：retry_evaluation 恢复 request_revision", planner
    )
    run_dir: Path | None = None
    try:
        run_dir = find_run_dir(runs_dir, box)

        def first_wait() -> bool:
            state = read_state(run_dir)
            ev = state.get("evaluation") or {}
            waiting = ev.get("waiting_human") or {}
            task = task_by_id(state)
            return (
                state.get("status") == "needs_human"
                and ev.get("status") == "waiting_human"
                and waiting.get("reason") == "needs_human"
                and task is not None
                and task.get("status") == "NEEDS_HUMAN"
                and len(task.get("attempts") or []) == 1
            )

        wait_until("首轮评价等待人工 (needs_human)", first_wait, box)
        first_state = read_state(run_dir)
        first_task = task_by_id(first_state)
        assert first_task is not None
        check(
            first_task.get("attempt") == 1,
            f"首轮 task.attempt 应为 1，实际 {first_task.get('attempt')}",
        )
        first_attempt = first_task["attempts"][0]
        check(
            first_attempt.get("attempt_no") == 1 and first_attempt.get("outcome") == "NEEDS_HUMAN",
            f"首轮 attempt 记录异常: {first_attempt}",
        )
        check(
            len(first_attempt.get("ticket_ids") or []) == 3,
            f"首轮应派发 3 个评审 ticket: {first_attempt}",
        )
        ev1 = first_state["evaluation"]
        waiting1 = ev1["waiting_human"]
        check(waiting1.get("evaluation_id") == EID1, f"首轮等待对象不是 eval-0001: {waiting1}")
        check(waiting1.get("reason") == "needs_human", f"首轮等待原因异常: {waiting1}")
        check(
            waiting1.get("reason_codes") == ["HUMAN_OWNER_DECISION"], f"首轮原因码异常: {waiting1}"
        )
        check(waiting1.get("proposal_revision_id") == R1, f"首轮等待方案版本应为 r1: {waiting1}")
        check(
            ev1.get("human_decision_ids") in ([], None),
            f"人工决定前不应已有 hd: {ev1.get('human_decision_ids')}",
        )
        check(
            ev1.get("budget_adjustments") == [],
            f"人工决定前预算调整应为空: {ev1.get('budget_adjustments')}",
        )

        evals = run_dir / "evaluations"
        dec1 = read_json(evals / EID1 / "decision.json")
        check(
            dec1["decision_id"] == "evaldec-0001",
            f"eval-0001 decision_id 异常: {dec1.get('decision_id')}",
        )
        check(
            dec1["outcome"] == "needs_human" and dec1["rule_id"] == "R2",
            f"首轮判定应为 R2 needs_human: {dec1}",
        )
        check(
            dec1["reason_codes"] == ["HUMAN_OWNER_DECISION"],
            f"首轮 reason_codes 异常: {dec1['reason_codes']}",
        )
        check(dec1["open_blocking_finding_ids"] == [FINDING_ID], f"首轮 open finding 异常: {dec1}")
        check(
            dec1["target"]["proposal_revision_id"] == R1, f"首轮 target 应为 r1: {dec1['target']}"
        )
        review1 = read_json(evals / EID1 / "reviews" / "requirement.json")
        rows1 = [f for f in review1.get("findings", []) if f.get("id") == FINDING_ID]
        check(
            len(rows1) == 1
            and rows1[0].get("kind") == "owner_decision"
            and rows1[0].get("severity") == "blocking",
            f"首轮 requirement 评审未包含 owner_decision 阻塞项: {review1.get('findings')}",
        )
        for seat in SEATS:
            check(
                (evals / EID1 / "reviews" / f"{seat}.json").is_file(), f"缺少 eval-0001/{seat} 评审"
            )
        check(
            not (evals / EID1 / "author-response.json").exists(),
            "首轮 needs_human 不应产生 author-response.json",
        )
        check(not (run_dir / "targets" / f"{R2}.md").exists(), "首轮 needs_human 不应产生 r2 快照")
        check(
            sorted(p.name for p in (run_dir / "targets").glob("proposal-*.md")) == [f"{R1}.md"],
            f"首轮快照应只有 r1: {[p.name for p in (run_dir / 'targets').glob('proposal-*.md')]}",
        )
        check(
            not planner.author_calls, f"首轮 needs_human 不应派发作者修订: {planner.author_calls}"
        )
        check(
            not (run_dir / "acceptances").exists()
            or not list((run_dir / "acceptances").glob("acceptance-*.json")),
            "首轮 needs_human 不应已有 acceptance",
        )

        write_control(
            run_dir,
            "01-request-revision.json",
            {
                "type": "evaluation-decision",
                "evaluation_id": EID1,
                "decision": "request_revision",
                "reason": REASON1,
                "required_changes": [REQ1],
            },
            box,
        )
        hd_dir = evals / EID1 / "human-decisions"
        wait_until(
            "hd-0001 写入且 state 记录",
            lambda: (
                (hd_dir / "hd-0001.json").is_file()
                and "hd-0001" in (read_state(run_dir)["evaluation"].get("human_decision_ids") or [])
            ),
            box,
            15.0,
        )

        def exhausted_wait() -> bool:
            state = read_state(run_dir)
            ev = state.get("evaluation") or {}
            waiting = ev.get("waiting_human") or {}
            task = task_by_id(state)
            return (
                state.get("status") == "needs_human"
                and ev.get("status") == "execution_failed"
                and waiting.get("reason") == "execution_failed"
                and task is not None
                and task.get("status") == "NEEDS_HUMAN"
                and len(task.get("attempts") or []) == 4
            )

        wait_until(
            "三次作者修订 FAIL_CONTRACT 耗尽进入 execution_failed", exhausted_wait, box, 30.0
        )
        exhausted = read_state(run_dir)
        exhausted_task = copy.deepcopy(task_by_id(exhausted))
        assert exhausted_task is not None
        check(
            exhausted_task.get("attempt") == 4,
            f"耗尽时 task.attempt 应为 4，实际 {exhausted_task.get('attempt')}",
        )
        check(
            exhausted_task.get("evaluation_waiting") == "execution_failed",
            f"耗尽时 evaluation_waiting 异常: {exhausted_task.get('evaluation_waiting')}",
        )
        atts = exhausted_task.get("attempts") or []
        check(
            [a.get("attempt_no") for a in atts] == [1, 2, 3, 4],
            f"attempt_no 序列异常: {[a.get('attempt_no') for a in atts]}",
        )
        check(
            [a.get("outcome") for a in atts]
            == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            f"attempt outcome 序列异常: {[a.get('outcome') for a in atts]}",
        )
        for idx, attempt_no in enumerate((2, 3, 4), start=1):
            check(
                atts[idx].get("ticket_ids") == [author_ticket_id(attempt_no)],
                f"attempt {attempt_no} ticket_ids 异常: {atts[idx].get('ticket_ids')}",
            )
        hd1 = read_json(hd_dir / "hd-0001.json")
        check(
            hd1["human_decision_id"] == "hd-0001"
            and hd1["evaluation_id"] == EID1
            and hd1["decision"] == "request_revision",
            f"hd-0001 基本字段异常: {hd1}",
        )
        check(
            hd1["extra_revisions"] == 1,
            f"hd-0001 extra_revisions 应为 1: {hd1.get('extra_revisions')}",
        )
        check(
            hd1["required_changes"] == [REQ1] and hd1["reason"] == REASON1,
            f"hd-0001 required_changes/reason 异常: {hd1}",
        )
        check(
            hd1["command_file"] == "01-request-revision.json",
            f"hd-0001 command_file 异常: {hd1.get('command_file')}",
        )
        check(
            hd1["proposal_revision_id"] == R1
            and hd1["round_no"] == 1
            and hd1["cycle_id"] == "ecycle-0001",
            f"hd-0001 绑定字段异常: {hd1}",
        )
        check(
            (hd_dir / "hd-0001.md").is_file() and (hd_dir / "hd-0001.md").stat().st_size > 0,
            "缺少 hd-0001.md",
        )
        validate_record("human_decision", hd1)
        check(
            sorted(p.name for p in (run_dir / "targets").glob("proposal-*.md")) == [f"{R1}.md"],
            "三次作者修订失败后不应产生 r2 快照",
        )
        check(
            not (evals / EID1 / "author-response.json").exists(),
            "三次作者修订失败后不应产生 author-response.json",
        )
        check(not (hd_dir / "hd-0002.json").exists(), "retry_evaluation 前不应有 hd-0002")
        check(
            len(planner.author_calls) == 3
            and [c["attempt_no"] for c in planner.author_calls] == [2, 3, 4],
            f"耗尽前作者调用应恰为 attempt 2,3,4，实际 {[c['attempt_no'] for c in planner.author_calls]}",
        )
        check(
            exhausted["evaluation"].get("human_decision_ids") == ["hd-0001"],
            f"耗尽时 human_decision_ids 异常: {exhausted['evaluation'].get('human_decision_ids')}",
        )
        adjs = exhausted["evaluation"].get("budget_adjustments") or []
        check(
            len(adjs) == 1
            and adjs[0].get("human_decision_id") == "hd-0001"
            and adjs[0].get("extra_revisions") == 1,
            f"预算调整记录异常: {adjs}",
        )
        exhausted_tickets = copy.deepcopy(exhausted.get("tickets") or [])
        ticket_map = {t.get("id"): t for t in exhausted_tickets}
        for attempt_no, status in ((2, "FAILED"), (3, "FAILED"), (4, "NEEDS_HUMAN")):
            tid = author_ticket_id(attempt_no)
            check(tid in ticket_map, f"耗尽时缺少 ticket {tid}")
            check(
                ticket_map[tid].get("status") == status,
                f"耗尽时 {tid} 状态应为 {status}: {ticket_map[tid].get('status')}",
            )
            check(
                ticket_map[tid].get("human_decision_id") == "hd-0001",
                f"{tid} 未绑定 hd-0001: {ticket_map[tid].get('human_decision_id')}",
            )
        for old in exhausted_tickets:
            if old.get("response_kind") == "evaluation_review":
                check(
                    old.get("status") == "DONE",
                    f"旧评审 ticket 未完成: {old.get('id')} {old.get('status')}",
                )

        write_control(
            run_dir,
            "02-retry-evaluation.json",
            {
                "type": "evaluation-decision",
                "evaluation_id": EID1,
                "decision": "retry_evaluation",
                "reason": REASON2,
                "required_changes": [],
            },
            box,
        )

        deadline = time.monotonic() + 45.0
        final_wait_state: dict[str, Any] | None = None
        retry_seen = False
        while True:
            if box.get("error"):
                raise VerifyFailure(
                    f"run_to_completion 抛出异常: {box['error']}\n{box.get('trace')}"
                )
            state = read_state(run_dir)
            ev = state.get("evaluation") or {}
            if "hd-0002" in (ev.get("human_decision_ids") or []):
                retry_seen = True
            if state.get("status") == "completed":
                final_wait_state = state
                break
            task = task_by_id(state) or {}
            attempts = task.get("attempts") or []
            masked = (
                retry_seen
                and len(attempts) >= 5
                and attempts[4].get("attempt_no") == 5
                and attempts[4].get("outcome") == "NEEDS_HUMAN"
            )
            if masked:
                recent_events = events_of(run_dir)
                relevant = [
                    e
                    for e in recent_events
                    if e.get("event") == "outcome_derived"
                    and e.get("task_id") == TASK_ID
                    and e.get("attempt", 0) >= 5
                ]
                raise VerifyFailure(
                    "#82 retry_evaluation 未恢复待处理 request_revision hd-0001: "
                    f"retry 后 P-EVALUATION 第 5 次尝试 outcome={attempts[4].get('outcome')} "
                    f"ticket_ids={attempts[4].get('ticket_ids')}；"
                    f"state.status={state.get('status')} evaluation.status={ev.get('status')} "
                    f"waiting_human={ev.get('waiting_human')}；"
                    f"retry 后 outcome_derived={relevant}；"
                    f"author_calls={[c['attempt_no'] for c in planner.author_calls]}"
                )
            if time.monotonic() >= deadline:
                raise VerifyFailure(
                    f"#82 等待 retry 后完成超时；state.status={state.get('status')} "
                    f"evaluation={ev.get('status')} waiting={ev.get('waiting_human')} "
                    f"attempts={[a.get('outcome') for a in attempts]}"
                )
            time.sleep(0.05)

        thread.join(timeout=10.0)
        check(not thread.is_alive(), "#82 完成后 Orchestrator 线程仍存活")
        check(
            box.get("run_dir") == run_dir, f"run_to_completion 返回目录不符: {box.get('run_dir')}"
        )

        # Persisted state reload: fresh parses must agree and match the completed snapshot.
        reload1 = read_state(run_dir)
        time.sleep(0.05)
        reload2 = read_state(run_dir)
        check(reload1 == reload2, "state.json 两次重载结果不一致")
        check(final_wait_state == reload1, "存在 completed 后仍变更 state.json 或读到了不一致快照")
        final_state = reload1

        # hd records: exactly hd-0001 and hd-0002, both valid and bound to eval-0001/r1.
        check(
            sorted(p.name for p in hd_dir.glob("hd-*.json")) == ["hd-0001.json", "hd-0002.json"],
            f"human-decisions 应为 hd-0001/hd-0002，实际 {sorted(p.name for p in hd_dir.glob('hd-*.json'))}",
        )
        check(
            sorted(p.name for p in hd_dir.glob("hd-*.md")) == ["hd-0001.md", "hd-0002.md"],
            f"human-decisions markdown 异常: {sorted(p.name for p in hd_dir.glob('hd-*.md'))}",
        )
        r1_text = (run_dir / "targets" / f"{R1}.md").read_text(encoding="utf-8")
        r1_hash = content_hash(r1_text)
        hd1_final = read_json(hd_dir / "hd-0001.json")
        hd2 = read_json(hd_dir / "hd-0002.json")
        check(hd1_final == hd1, "hd-0001 在后续流程中被改动")
        check(
            hd1_final["proposal_hash"] == r1_hash
            and hd1_final["automation_decision_id"] == "evaldec-0001",
            f"hd-0001 hash/automation_decision_id 异常: {hd1_final}",
        )
        check(
            hd2["human_decision_id"] == "hd-0002"
            and hd2["evaluation_id"] == EID1
            and hd2["decision"] == "retry_evaluation",
            f"hd-0002 基本字段异常: {hd2}",
        )
        check(hd2["reason"] == REASON2, f"hd-0002 reason 异常: {hd2['reason']}")
        check(
            hd2["required_changes"] == [],
            f"hd-0002 required_changes 应为空: {hd2.get('required_changes')}",
        )
        check(
            hd2["extra_revisions"] == 0,
            f"hd-0002 extra_revisions 应为 0: {hd2.get('extra_revisions')}",
        )
        check(
            hd2["command_file"] == "02-retry-evaluation.json",
            f"hd-0002 command_file 异常: {hd2.get('command_file')}",
        )
        check(
            hd2["proposal_revision_id"] == R1
            and hd2["proposal_hash"] == r1_hash
            and hd2["round_no"] == 1,
            f"hd-0002 绑定字段异常: {hd2}",
        )
        check(
            hd2["automation_decision_id"] == "evaldec-0001" and hd2["cycle_id"] == "ecycle-0001",
            f"hd-0002 automation/cycle 异常: {hd2}",
        )
        validate_record("human_decision", hd2)

        # Author response and r2 snapshot bindings.
        ar = read_json(evals / EID1 / "author-response.json")
        check(
            ar["schema_version"] == "se.evaluation.author_response.v1",
            f"author_response schema 异常: {ar}",
        )
        check(
            ar["evaluation_id"] == EID1 and ar["cycle_id"] == "ecycle-0001" and ar["round_no"] == 1,
            f"author_response evaluation/cycle/round 异常: {ar}",
        )
        check(
            ar["proposal_revision_id"] == R2,
            f"author_response proposal_revision_id 应为 r2: {ar.get('proposal_revision_id')}",
        )
        check(
            ar["human_decision_id"] == "hd-0001",
            f"author_response 必须绑定 hd-0001: {ar.get('human_decision_id')}",
        )
        items = ar.get("items") or []
        check(
            {i.get("finding_id") for i in items} == {FINDING_ID},
            f"author_response items 未覆盖阻塞 finding: {items}",
        )
        check(
            all(i.get("action") == "fixed" for i in items), f"author_response action 异常: {items}"
        )
        validate_record("author_response", ar)
        r2_path = run_dir / "targets" / f"{R2}.md"
        check(r2_path.is_file(), "缺少 r2 方案快照 targets/proposal-0001-r2.md")
        r2_text = r2_path.read_text(encoding="utf-8")
        r2_hash = content_hash(r2_text)
        check(r2_text != r1_text and r2_text.startswith(r1_text.rstrip()), "r2 快照应基于 r1 修订")
        check("修订说明（proposal-0001-r2）" in r2_text, "r2 快照缺少修订说明")
        check(
            sorted(p.name for p in (run_dir / "targets").glob("proposal-*.md"))
            == [f"{R1}.md", f"{R2}.md"],
            f"方案快照应只有 r1/r2，实际 {sorted(p.name for p in (run_dir / 'targets').glob('proposal-*.md'))}",
        )
        check(
            planner.artifacts_after_author == r2_text,
            "作者步骤完成后、封存前 artifacts/proposal.md 未逐字同步为 r2 快照",
        )
        final_proposal_text = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
        assert_artifacts_only_seal_transformed(final_proposal_text, r2_text, run_dir)

        # Requests and decisions: r1 kept needs_human, eval-0002 requested r2 and passed.
        req2 = read_json(evals / EID2 / "request.json")
        check(
            req2["evaluation_id"] == EID2 and req2["round_no"] == 2,
            f"eval-0002 request 基本字段异常: {req2}",
        )
        check(
            req2["proposal"]["revision_id"] == R2 and req2["proposal"]["revision_no"] == 2,
            f"eval-0002 request proposal 应为 r2: {req2['proposal']}",
        )
        check(
            req2["proposal"]["content_hash"] == r2_hash,
            "eval-0002 request proposal hash 与 r2 快照不一致",
        )
        check(
            req2["revisions_used"] == 1,
            f"eval-0002 revisions_used 应为 1: {req2.get('revisions_used')}",
        )
        req_ar = req2.get("author_response") or {}
        check(
            req_ar.get("human_decision_id") == "hd-0001"
            and req_ar.get("proposal_revision_id") == R2
            and req_ar.get("evaluation_id") == EID1
            and req_ar.get("cycle_id") == "ecycle-0001",
            f"eval-0002 request author_response 绑定异常: {req_ar}",
        )
        check(
            {i.get("finding_id") for i in req_ar.get("items") or []} == {FINDING_ID},
            f"eval-0002 request author_response items 异常: {req_ar.get('items')}",
        )
        prior_ids = {
            f.get("id") for f in req2.get("prior_blocking_findings") or [] if isinstance(f, Mapping)
        }
        check(
            FINDING_ID in prior_ids, f"eval-0002 request 未携带需复评的 prior finding: {prior_ids}"
        )
        check(
            isinstance(req2.get("author_response_ref"), str) and req2["author_response_ref"],
            f"eval-0002 request author_response_ref 缺失: {req2.get('author_response_ref')}",
        )

        dec1_final = read_json(evals / EID1 / "decision.json")
        check(dec1_final == dec1, "eval-0001 decision.json 在恢复后被改写")
        check(not (run_dir / "targets" / "proposal-0001-r3.md").exists(), "不应产生 r3 快照")
        dec2 = read_json(evals / EID2 / "decision.json")
        check(
            dec2["decision_id"] == "evaldec-0002"
            and dec2["evaluation_id"] == EID2
            and dec2["round_no"] == 2,
            f"eval-0002 decision 基本字段异常: {dec2}",
        )
        check(
            dec2["outcome"] == "pass"
            and dec2["rule_id"] == "R4"
            and dec2["reason_codes"] == ["PASS_NO_OPEN_BLOCKING"],
            f"eval-0002 应为 R4 pass: {dec2}",
        )
        check(
            dec2["open_blocking_finding_ids"] == [],
            f"eval-0002 不应再有 open blocking finding: {dec2}",
        )
        check(
            dec2["target"]["proposal_revision_id"] == R2
            and dec2["target"]["content_hash"] == r2_hash,
            f"eval-0002 target 应绑定 r2: {dec2['target']}",
        )
        for seat in SEATS:
            rev = read_json(evals / EID2 / "reviews" / f"{seat}.json")
            check(
                rev["evaluation_id"] == EID2 and rev["round_no"] == 2 and rev["seat"] == seat,
                f"eval-0002/{seat} 评审基本字段异常",
            )
        req2_review = read_json(evals / EID2 / "reviews" / "requirement.json")
        prior_reviews = req2_review.get("prior_finding_reviews") or []
        check(
            any(
                p.get("finding_id") == FINDING_ID and p.get("resolution") == "resolved"
                for p in prior_reviews
            ),
            f"eval-0002 requirement 评审未关闭 {FINDING_ID}: {prior_reviews}",
        )

        # Acceptance + proposal resolve.
        acc_dir = run_dir / "acceptances"
        acc_files = (
            sorted(p.name for p in acc_dir.glob("acceptance-*.json")) if acc_dir.is_dir() else []
        )
        check(
            acc_files == ["acceptance-0001.json"],
            f"acceptances 应恰有 acceptance-0001.json，实际 {acc_files}",
        )
        acc = read_json(acc_dir / "acceptance-0001.json")
        check(
            acc["acceptance_id"] == "acceptance-0001"
            and acc["evaluation_id"] == EID2
            and acc["decision_id"] == "evaldec-0002",
            f"acceptance 基本字段异常: {acc}",
        )
        check(
            acc["acceptance_kind"] == "auto" and acc["human_decision_id"] is None,
            f"acceptance 应为自动验收且不绑定人工接受: {acc}",
        )
        check(
            acc["proposal_revision_id"] == R2
            and acc["proposal_hash"] == r2_hash
            and acc["proposal_path"] == f"targets/{R2}.md",
            f"acceptance 绑定方案版本异常: {acc}",
        )
        check(
            acc["waived_blocking_findings"] == []
            and acc["advisory_findings"] == []
            and acc["conditions"] == [],
            f"acceptance 不应含豁免/建议/条件: {acc}",
        )
        validate_record("acceptance_record", acc)
        resolved = resolve_accepted_proposal(run_dir)
        check(
            resolved["acceptance"]["acceptance_id"] == "acceptance-0001",
            f"resolve_accepted_proposal acceptance 异常: {resolved.get('acceptance')}",
        )
        check(
            resolved["proposal"]["revision_id"] == R2
            and resolved["proposal"]["content_hash"] == r2_hash,
            f"resolve_accepted_proposal proposal 异常: {resolved.get('proposal')}",
        )
        check(
            resolved["proposal_text"] == r2_text,
            "resolve_accepted_proposal 返回的全文与 r2 快照不一致",
        )

        # Final persisted evaluation pointers and task/attempt accounting.
        check(
            final_state.get("status") == "completed",
            f"最终 run 状态应为 completed: {final_state.get('status')}",
        )
        check(final_state.get("run_id") == reload2.get("run_id"), "state 重载 run_id 不一致")
        evf = final_state["evaluation"]
        check(
            evf["status"] == "accepted",
            f"最终 evaluation.status 应为 accepted: {evf.get('status')}",
        )
        check(
            evf["current_acceptance_id"] == "acceptance-0001",
            f"current_acceptance_id 异常: {evf.get('current_acceptance_id')}",
        )
        check(
            evf["current_evaluation_id"] == EID2 and evf["current_round"] == 2,
            f"最终 evaluation 指针异常: {evf.get('current_evaluation_id')} / {evf.get('current_round')}",
        )
        check(
            evf["current_proposal_revision_id"] == R2 and evf["current_proposal_hash"] == r2_hash,
            f"最终 evaluation 方案指针未绑定 r2: {evf}",
        )
        check(
            evf["revisions_used"] == 1 and evf["last_decision_id"] == "evaldec-0002",
            f"最终 revisions_used/last_decision_id 异常: {evf.get('revisions_used')} / {evf.get('last_decision_id')}",
        )
        check(evf["waiting_human"] is None, f"最终不应仍在等待人工: {evf.get('waiting_human')}")
        check(
            evf["human_decision_ids"] == ["hd-0001", "hd-0002"],
            f"human_decision_ids 异常: {evf.get('human_decision_ids')}",
        )
        adjs = evf.get("budget_adjustments") or []
        check(
            len(adjs) == 1
            and adjs[0].get("human_decision_id") == "hd-0001"
            and adjs[0].get("extra_revisions") == 1
            and adjs[0].get("evaluation_id") == EID1,
            f"最终 budget_adjustments 异常: {adjs}",
        )
        check(
            isinstance(evf.get("max_revisions"), int) and evf["max_revisions"] >= 1,
            f"max_revisions 异常: {evf.get('max_revisions')}",
        )

        final_task = task_by_id(final_state)
        assert final_task is not None
        check(
            final_task.get("status") == "DONE",
            f"P-EVALUATION 最终状态应为 DONE: {final_task.get('status')}",
        )
        check(
            final_task.get("evaluation_acceptance_id") == "acceptance-0001",
            f"task.evaluation_acceptance_id 异常: {final_task.get('evaluation_acceptance_id')}",
        )
        check(
            final_task.get("evaluation_waiting") is None
            and final_task.get("evaluation_terminated") is False,
            f"task evaluation 结束标记异常: waiting={final_task.get('evaluation_waiting')} terminated={final_task.get('evaluation_terminated')}",
        )
        check(
            final_task.get("attempt") == 1,
            f"retry 清零后最终 task.attempt 应为 1（第 1 轮恢复），实际 {final_task.get('attempt')}",
        )
        attempts = final_task.get("attempts") or []
        check(len(attempts) == 5, f"最终 attempts 历史应保留 5 条，实际 {len(attempts)}")
        check(
            [a.get("attempt_no") for a in attempts] == [1, 2, 3, 4, 5],
            f"最终 attempt_no 序列异常: {[a.get('attempt_no') for a in attempts]}",
        )
        check(
            [a.get("outcome") for a in attempts]
            == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"最终 outcome 序列异常: {[a.get('outcome') for a in attempts]}",
        )
        check(
            all(
                a.get("entry_node") == "N_evaluation"
                and a.get("started_at")
                and a.get("finished_at")
                for a in attempts
            ),
            "attempt 记录缺少 entry_node/时间戳",
        )
        fifth_ids = attempts[4].get("ticket_ids") or []
        check(
            fifth_ids and fifth_ids[0] == author_ticket_id(5),
            f"第 5 次尝试应先派发 a5 作者修订: {fifth_ids}",
        )
        check(
            len(fifth_ids) == 4
            and all(t.startswith(f"{TASK_ID}-a5-{EID2}-") for t in fifth_ids[1:]),
            f"第 5 次尝试后续应派发 eval-0002 三席评审: {fifth_ids}",
        )

        # During each author call, state snapshots prove binding/attempt reset/history preservation.
        expected_during = {2: (1, 1), 3: (2, 2), 4: (3, 3), 5: (0, 4)}
        check(
            [c["attempt_no"] for c in planner.author_calls] == [2, 3, 4, 5],
            f"作者调用序列异常: {[c['attempt_no'] for c in planner.author_calls]}",
        )
        for call in planner.author_calls:
            n = call["attempt_no"]
            check(
                call["ticket_id"] == author_ticket_id(n),
                f"作者 ticket id 异常: {call['ticket_id']}",
            )
            check(
                call["evaluation_id"] == EID1 and call["round_no"] == 1,
                f"作者 ticket 评价/轮次绑定异常: {call}",
            )
            check(
                call["proposal_revision_id"] == R2
                and call["target"].get("revision_no") == 2
                and call["target"].get("revision_id") == R2
                and call["target"].get("parent_revision_id") == R1,
                f"作者 ticket target 绑定异常: {call}",
            )
            check(
                call["human_decision_id"] == "hd-0001",
                f"作者 ticket 未绑定 hd-0001: {call['human_decision_id']}",
            )
            hd_obj = call["human_decision"] or {}
            check(
                hd_obj.get("human_decision_id") == "hd-0001"
                and hd_obj.get("decision") == "request_revision"
                and hd_obj.get("extra_revisions") == 1,
                f"作者 ticket.human_decision 绑定异常: {hd_obj}",
            )
            check(
                call["required_finding_ids"] == [FINDING_ID],
                f"作者 revision_request items 异常: {call['required_finding_ids']}",
            )
        for n, (expected_attempt, expected_len) in expected_during.items():
            snap = planner.during_author.get(n)
            check(snap is not None, f"缺少 attempt {n} 执行期 state 快照")
            snap_task = task_by_id(snap)
            check(snap_task is not None, f"attempt {n} 快照缺少 P-EVALUATION")
            check(
                snap_task.get("attempt") == expected_attempt,
                f"attempt {n} 执行期 task.attempt 应为 {expected_attempt}，实际 {snap_task.get('attempt')}",
            )
            check(
                len(snap_task.get("attempts") or []) == expected_len,
                f"attempt {n} 执行期 attempts 历史长度应为 {expected_len}，实际 {len(snap_task.get('attempts') or [])}",
            )
            check(
                snap_task.get("status") in {"READY", "RUNNING"},
                f"attempt {n} 执行期 task 状态异常: {snap_task.get('status')}",
            )
            ev_snap = snap.get("evaluation") or {}
            if n == 5:
                check(
                    ev_snap.get("waiting_human") is None,
                    f"retry_evaluation 后 a5 执行期不应等待人工: {ev_snap.get('waiting_human')}",
                )
            hds_snap = ev_snap.get("human_decision_ids") or []
            check(
                hds_snap == (["hd-0001"] if n < 5 else ["hd-0001", "hd-0002"]),
                f"attempt {n} 执行期 human_decision_ids 异常: {hds_snap}",
            )
            adjs_snap = ev_snap.get("budget_adjustments") or []
            check(
                len(adjs_snap) == 1
                and adjs_snap[0].get("human_decision_id") == "hd-0001"
                and adjs_snap[0].get("extra_revisions") == 1,
                f"attempt {n} 执行期预算调整异常: {adjs_snap}",
            )
        # During a5 (after retry cleared attempt): old attempts and exhausted tickets remain untouched.
        snap5 = planner.during_author[5]
        snap5_task = task_by_id(snap5)
        assert snap5_task is not None
        check(
            [a.get("attempt_no") for a in snap5_task["attempts"]] == [1, 2, 3, 4],
            "retry 后恢复执行时应保留旧 attempts 1..4",
        )
        check(
            [a.get("outcome") for a in snap5_task["attempts"]]
            == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
            "retry 后恢复执行时旧 attempts outcome 被改写",
        )
        for old in exhausted_tickets:
            check(
                old["id"] in {t.get("id") for t in snap5.get("tickets") or []},
                f"retry 后恢复执行时旧 ticket {old['id']} 丢失",
            )
            assert_ticket_preserved(snap5, old, "a5 执行期")

        # Ticket history: old tickets preserved; exactly a2..a5 author tickets with bindings.
        final_tickets = {t.get("id"): t for t in final_state.get("tickets") or []}
        for old in exhausted_tickets:
            assert_ticket_preserved(final_state, old, "最终")
        author_ids = sorted(tid for tid in final_tickets if tid and "author" in tid)
        check(
            author_ids == [author_ticket_id(n) for n in (2, 3, 4, 5)],
            f"作者 ticket 集合应恰为 a2..a5: {author_ids}",
        )
        for n, status in ((2, "FAILED"), (3, "FAILED"), (4, "NEEDS_HUMAN"), (5, "DONE")):
            tid = author_ticket_id(n)
            ticket = final_tickets[tid]
            check(
                ticket.get("status") == status,
                f"{tid} 最终状态应为 {status}: {ticket.get('status')}",
            )
            check(
                ticket.get("response_kind") == "evaluation_revision"
                and ticket.get("attempt_no") == n
                and ticket.get("task_id") == TASK_ID,
                f"{tid} 基本字段异常",
            )
            check(
                ticket.get("evaluation_id") == EID1
                and ticket.get("round_no") == 1
                and ticket.get("proposal_revision_id") == R2,
                f"{tid} 评价绑定异常",
            )
            check(ticket.get("human_decision_id") == "hd-0001", f"{tid} 最终未绑定 hd-0001")
            hd_obj = ticket.get("human_decision") or {}
            check(
                hd_obj.get("human_decision_id") == "hd-0001"
                and hd_obj.get("decision") == "request_revision",
                f"{tid} human_decision 对象异常: {hd_obj}",
            )
            items = (ticket.get("revision_request") or {}).get("items") or []
            check(
                {i.get("finding_id") for i in items} == {FINDING_ID},
                f"{tid} revision_request items 异常: {items}",
            )
        for seat in SEATS:
            rtid = f"{TASK_ID}-a5-{EID2}-{seat}-try1"
            check(
                rtid in final_tickets and final_tickets[rtid].get("status") == "DONE",
                f"缺少 eval-0002 {seat} 评审 ticket 或未完成: {rtid}",
            )

        # Event ledger: both human decisions, outcome/ticket events, and no masked NEEDS_HUMAN after retry.
        events = events_of(run_dir)
        human_events = [e for e in events if e.get("event") == "evaluation_human_decision_recorded"]
        check(
            len(human_events) == 2,
            f"evaluation_human_decision_recorded 应恰有 2 条，实际 {len(human_events)}",
        )
        h1, h2 = human_events
        check(
            h1.get("human_decision_id") == "hd-0001"
            and h1.get("evaluation_id") == EID1
            and h1.get("decision") == "request_revision"
            and h1.get("reason") == REASON1
            and h1.get("command_file") == "01-request-revision.json",
            f"hd-0001 事件字段异常: {h1}",
        )
        check(
            h2.get("human_decision_id") == "hd-0002"
            and h2.get("evaluation_id") == EID1
            and h2.get("decision") == "retry_evaluation"
            and h2.get("reason") == REASON2
            and h2.get("command_file") == "02-retry-evaluation.json",
            f"hd-0002 事件字段异常: {h2}",
        )
        eval_outcomes = [
            e for e in events if e.get("event") == "outcome_derived" and e.get("task_id") == TASK_ID
        ]
        by_attempt: dict[int, list[dict[str, Any]]] = {}
        attempt_order: list[int] = []
        for event in eval_outcomes:
            attempt = int(event.get("attempt") or 0)
            if not attempt_order or attempt_order[-1] != attempt:
                attempt_order.append(attempt)
            by_attempt.setdefault(attempt, []).append(event)
        check(
            attempt_order == [1, 2, 3, 4, 5],
            f"P-EVALUATION outcome_derived attempt 顺序异常: {attempt_order}",
        )
        check(
            [by_attempt[a][-1].get("outcome") for a in range(1, 6)]
            == ["NEEDS_HUMAN", "FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"P-EVALUATION outcome_derived 每次尝试最终 outcome 异常: "
            f"{[(a, by_attempt[a][-1].get('outcome')) for a in range(1, 6)]}",
        )
        for a in (2, 3, 4):
            check(
                all(e.get("outcome") == "FAIL_CONTRACT" for e in by_attempt[a])
                and any(e.get("reason") == "FAIL_CONTRACT" for e in by_attempt[a]),
                f"attempt {a} outcome_derived 应为 FAIL_CONTRACT: {by_attempt[a]}",
            )
        check(
            all(e.get("outcome") == "PASS" for e in by_attempt[5]),
            f"attempt 5 outcome_derived 应全部 PASS: {by_attempt[5]}",
        )
        check(
            all(e.get("ticket") for e in eval_outcomes),
            f"P-EVALUATION outcome_derived 出现 ticket=null: {eval_outcomes}",
        )
        check(
            by_attempt[5][-1].get("ticket") in fifth_ids,
            f"PASS outcome_derived ticket 异常: {by_attempt[5][-1].get('ticket')}",
        )
        retry_idx = events.index(h2)
        after_retry = [
            e
            for e in events[retry_idx + 1 :]
            if e.get("event") == "outcome_derived" and e.get("task_id") == TASK_ID
        ]
        check(
            after_retry and all(e.get("outcome") != "NEEDS_HUMAN" for e in after_retry),
            f"retry_evaluation 后仍出现 P-EVALUATION NEEDS_HUMAN: {after_retry}",
        )
        check(
            all(e.get("ticket") for e in after_retry),
            f"retry_evaluation 后出现 ticket=null: {after_retry}",
        )
        check(
            not any(
                e.get("event") == "run_status_changed" and e.get("to") == "needs_human"
                for e in events[retry_idx + 1 :]
            ),
            "retry_evaluation 后状态又回到 needs_human（未恢复即再次等待人工）",
        )
        fin_by_ticket = {e.get("ticket"): e for e in events if e.get("event") == "ticket_finished"}
        for n in (2, 3, 4):
            tid = author_ticket_id(n)
            check(tid in fin_by_ticket, f"缺少 {tid} 的 ticket_finished 事件")
            ev_t = fin_by_ticket[tid]
            # ticket_finished 记录分发时的派生结果（三次均为 FAILED）；
            # 第 3 次失败后由 task 聚合逻辑把 P-EVALUATION 提升为 NEEDS_HUMAN/execution_failed。
            check(
                ev_t.get("status") == "FAILED"
                and isinstance(ev_t.get("error"), str)
                and ("author_response" in ev_t["error"] or "binding" in ev_t["error"]),
                f"{tid} ticket_finished status 异常: {ev_t}",
            )
        a5_id = author_ticket_id(5)
        check(
            a5_id in fin_by_ticket and fin_by_ticket[a5_id].get("status") == "DONE",
            f"缺少 a5 成功 ticket_finished 或状态异常: {fin_by_ticket.get(a5_id)}",
        )
        for seat in SEATS:
            rtid = f"{TASK_ID}-a5-{EID2}-{seat}-try1"
            check(
                rtid in fin_by_ticket and fin_by_ticket[rtid].get("status") == "DONE",
                f"缺少 eval-0002 评审 ticket_finished: {rtid}",
            )
        dec_events = [e for e in events if e.get("event") == "evaluation_decision_recorded"]
        check(
            any(
                e.get("evaluation_id") == EID1
                and e.get("outcome") == "needs_human"
                and e.get("rule_id") == "R2"
                for e in dec_events
            ),
            f"缺少 eval-0001 needs_human decision 事件: {dec_events}",
        )
        check(
            any(
                e.get("evaluation_id") == EID2
                and e.get("outcome") == "pass"
                and e.get("rule_id") == "R4"
                for e in dec_events
            ),
            f"缺少 eval-0002 pass decision 事件: {dec_events}",
        )
        revised_events = [e for e in events if e.get("event") == "evaluation_author_revised"]
        check(
            len(revised_events) == 1,
            f"evaluation_author_revised 应恰有 1 条，实际 {len(revised_events)}",
        )
        rev_ev = revised_events[0]
        check(
            rev_ev.get("evaluation_id") == EID1
            and rev_ev.get("round_no") == 1
            and rev_ev.get("proposal_revision_id") == R2
            and rev_ev.get("parent_revision_id") == R1
            and rev_ev.get("proposal_hash") == r2_hash,
            f"evaluation_author_revised 字段异常: {rev_ev}",
        )
        acc_events = [e for e in events if e.get("event") == "evaluation_acceptance_recorded"]
        check(
            len(acc_events) == 1
            and acc_events[0].get("acceptance_id") == "acceptance-0001"
            and acc_events[0].get("proposal_revision_id") == R2
            and acc_events[0].get("acceptance_kind") == "auto",
            f"evaluation_acceptance_recorded 异常: {acc_events}",
        )
        check(
            any(e.get("event") == "run_completed" for e in events),
            "events.jsonl 缺少 run_completed",
        )
        print(
            "OK #82 main: hd-0001 request_revision -> attempts 2..4 FAIL_CONTRACT exhausted -> "
            "hd-0002 retry_evaluation -> a5 success -> r2+author_response(hd-0001) -> eval-0002 R4 pass -> acceptance-0001"
        )
    finally:
        if thread.is_alive():
            if run_dir is not None:
                abort_run(run_dir, thread, box)
            thread.join(timeout=4.0)
        if thread.is_alive():
            raise VerifyFailure("#82 Orchestrator 后台线程未能在失败后停止")


def run_auto_revise_regression(root: Path) -> None:
    planner = AutoRevisePlanner()
    runs_dir = root / "auto-revise-runs"
    oracle = Orchestrator(
        runs_dir,
        config=load_config(root / "missing.toml"),
        direct_executor=planner,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run: 0,
    )
    run_dir = oracle.run_to_completion("#82 回归：自动 revise 与 pass 流程", wait_for_control=False)
    state = read_state(run_dir)
    check(
        state.get("status") == "completed",
        f"#82 auto-revise 回归 run 未完成: {state.get('status')}",
    )
    ev1 = read_json(run_dir / "evaluations" / EID1 / "decision.json")
    check(
        ev1["outcome"] == "revise"
        and ev1["rule_id"] == "R7"
        and ev1["reason_codes"] == ["REVISE_BLOCKING_FINDINGS"],
        f"#82 auto-revise 首轮应为 R7 revise: {ev1}",
    )
    ar = read_json(run_dir / "evaluations" / EID1 / "author-response.json")
    check(
        ar.get("human_decision_id") is None and ar.get("proposal_revision_id") == R2,
        f"#82 auto-revise author_response 不应绑定人工决定: {ar}",
    )
    dec2 = read_json(run_dir / "evaluations" / EID2 / "decision.json")
    check(
        dec2["outcome"] == "pass" and dec2["rule_id"] == "R4",
        f"#82 auto-revise 后续 eval-0002 应 pass: {dec2}",
    )
    acc = read_json(run_dir / "acceptances" / "acceptance-0001.json")
    check(
        acc["acceptance_kind"] == "auto"
        and acc["human_decision_id"] is None
        and acc["proposal_revision_id"] == R2,
        f"#82 auto-revise acceptance 异常: {acc}",
    )
    check(not list(run_dir.rglob("hd-*.json")), "#82 auto-revise 不应产生 human decision")
    evf = state["evaluation"]
    check(
        evf["status"] == "accepted"
        and evf["current_evaluation_id"] == EID2
        and evf["current_proposal_revision_id"] == R2
        and evf["human_decision_ids"] in ([], None),
        f"#82 auto-revise 最终评价指针异常: {evf}",
    )
    final_task = task_by_id(state)
    check(
        final_task is not None
        and final_task.get("attempts")
        and len(final_task["attempts"]) == 1
        and final_task["attempts"][0].get("outcome") == "PASS"
        and final_task.get("attempt") == 1,
        f"#82 auto-revise attempts 异常: {final_task.get('attempts') if final_task else None}",
    )
    print("OK #82 regression: 自动 revise (R7) -> r2 -> eval-0002 pass -> auto acceptance 保持不变")


def main() -> int:
    try:
        scratch = REPO / ".se"
        scratch.mkdir(exist_ok=True)
        tmp = scratch / f"ticket82-verify-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        tmp.mkdir(parents=True, exist_ok=False)
        try:
            root = tmp
            run_main_scenario(root)
            run_auto_revise_regression(root)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        check(not tmp.exists(), f"#82 临时运行目录未清理: {tmp}")
        print("OK #82 verify all checks passed")
        return 0
    except VerifyFailure as exc:
        print(f"#82 VERIFY FAILED: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1
    except Exception as exc:  # non-expected exception always carries #82 tag
        print(f"#82 UNEXPECTED {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
