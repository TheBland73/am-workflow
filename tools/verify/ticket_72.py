#!/usr/bin/env python3
"""#72 验收：评估评审提示词显式绑定输出包装字段。

本脚本由不实现该票的一方编写（D-098）。全程离线，不读取或打印任何真实 key，
并对宿主 ``SE_PROVIDER`` / ``SE_MODEL_PROVIDER`` / ``SE_FAKE_KEY`` / ``SE_LIVE``
与 ``ANTHROPIC_*`` / ``OPENAI_*`` / ``DEEPSEEK_*`` / ``API_*`` 环境变量做隔离：

1. 角色系统提示词：通过公开入口 ``se.evaluation.evaluator_system_prompt(seat)``
   与 ``se.roles.load_roles()`` 断言三席提示词均含输出绑定硬规则（review_id 格式、
   包装字段逐字采用 user prompt 绑定值、finding id/seat/target、
   prior_finding_reviews 覆盖不得漏/多/越席），且既有岗位职责/只读约束仍在；
   同时核对六个规划 prompt 的冻结哈希未被触碰。
2. 端到端首轮：经公开 CLI 入口 ``uv run --project <repo> se run --idea ...`` 与
   本机假 OpenAI 兼容 provider + 假 claude 跑完整离线 run。provider 记录每个
   ``evaluation_review`` 请求的 system/user，且仅在 user prompt 含完整逐字绑定值
   （evaluation_id、cycle_id、round_no、seat、review_id、target 且 content_hash
   与方案全文相符、plan_ref 且 hash 与 plan 相符、findings id 前缀、prior=[]）时
   才返回合法评审，否则拒绝；断言 run completed/sealed、三席 reviews 写入且通过
   公开 ``validate_review_against_request``。
3. 第二轮非空 prior：构造第 1 轮 requirement 席返回 blocking finding 的离线 run，
   作者修订后进入 eval-0002；断言第 2 轮 requirement prompt 的
   prior_finding_reviews 绑定列表恰为 ``["eval-0001/requirement/F01"]``，其他两席
   为 ``[]``（不越席），两轮 run 完成；并用公开 ``validate_review_against_request``
   覆盖包装字段失配、漏写/越席/多写旧阻断的拒绝路径。
4. 回归：静态读取两份测试文件确认新断言存在，并在隔离环境运行
   ``uv run pytest -q tests/unit/test_roles.py tests/e2e/test_run_full_flow.py``
   断言退出 0。

全部通过后打印一行 ``OK #72 ...`` 并退出 0；失败抛带 ``#72`` 前缀的
AssertionError（退出码 1）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
VERIFY_DIR = Path(__file__).resolve().parent
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(VERIFY_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFY_DIR))

import ticket_15e  # noqa: E402  （复用离线规划/评价响应辅助）
import ticket_30  # noqa: E402  （复用 FakeProvider、假 claude 与请求读取）

from se.evaluation import (  # noqa: E402
    EVALUATION_SEATS,
    SEAT_LABELS,
    EvaluationContractError,
    canonical_hash,
    content_hash,
    default_evaluation_plan,
    evaluator_system_prompt,
    validate_record,
    validate_review_against_request,
)
from se.roles import load_roles  # noqa: E402
from se.runtime import planning_request  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SEATS = ("requirement", "feasibility", "delivery")
SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})
E2E_TIMEOUT_S = 180
E2E_POLL_S = 0.25
ROLE_TEST = "tests/unit/test_roles.py"
E2E_TEST = "tests/e2e/test_run_full_flow.py"
BLOCKING_ID = "eval-0001/requirement/F01"
#: Frozen planning prompt digests pinned by tools/verify/ticket_23.py (#69 baseline).
PLANNING_PROMPT_HASHES = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
    "P-SPEC": "d64eeec65b7f9997b71086c04ee3a05e1b6c8db4504c0192a5723e66d3fbd2b2",
    "P-DESIGN": "8c16ea082e30660c499a9e0aa7ecd13c2b831b7574f404296a6367afe2950dbe",
    "P-TEST": "dea345505f1fef58550fbb5130d4206b48c6469044c900fb9d213f1d7b6576d8",
    "P-TASK": "c36aec86f4b884fc989fa90dd3f8d9247d3bf514c95a7aff30d5be3e0f9d4fb8",
}


def _assert(condition: bool, message: str) -> None:
    if not condition:
        prefix = "#72 " if not message.startswith("#72") else ""
        raise AssertionError(f"{prefix}{message}")


def _is_sensitive_env(name: str) -> bool:
    upper = name.upper()
    return (
        upper.startswith(SENSITIVE_PREFIXES)
        or upper in PROVIDER_SWITCHES
        or upper.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
    )


def _isolated_env() -> dict[str, str]:
    """Copy host env without provider switches or secret values (names only filtered)."""
    env: dict[str, str] = {}
    for name in list(os.environ):
        if not _is_sensitive_env(name):
            env[name] = os.environ[name]
    return env


def _normalize_prompt(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def _check_system_prompts() -> list[str]:
    _assert(tuple(EVALUATION_SEATS) == SEATS, f"评审席位集合变化：{EVALUATION_SEATS!r}")
    roles = load_roles()
    evaluator = roles.get("evaluator")
    _assert(evaluator is not None, "load_roles() 缺少 evaluator 角色")
    prompt_file = REPO / "roles" / "evaluator" / "prompt.md"
    _assert(prompt_file.is_file(), f"缺少角色提示词文件：{prompt_file}")
    raw = prompt_file.read_text(encoding="utf-8-sig")
    _assert(
        evaluator.prompt == raw,
        "load_roles()['evaluator'].prompt 与 roles/evaluator/prompt.md 不一致",
    )

    duties = (
        "【你是谁】",
        "【职责】",
        "【不负责事项】",
        "【只读与安全】",
        "【输出结构】",
        "不得修改任何文件",
        "不读取本轮其他席位的评审输出",
        "只返回一个 JSON 对象（schema: se.evaluation.review.v1）",
    )
    bindings = (
        "review_id=<evaluation_id>/<seat>/R<round_no>",
        "所有包装字段必须逐字采用 user prompt 给出的绑定值",
        "findings[].id 必须为 <evaluation_id>/<seat>/F<编号>",
        "prior_finding_reviews 必须恰好覆盖 user prompt 列出的本席全部旧阻断项",
        "不得漏写、多写或复核其他席位",
        "无则为 []",
    )
    for seat in SEATS:
        marker = f"<!-- se-evaluator-prompt: {seat} -->"
        _assert(marker in raw, f"roles/evaluator/prompt.md 缺少 {seat} 提示块起始标记")
        system = evaluator_system_prompt(seat)
        _assert(system in raw, f"evaluator_system_prompt({seat!r}) 不是文件中的对应提示块")
        _assert(SEAT_LABELS[seat] in system, f"{seat} 提示词缺少席位标签 {SEAT_LABELS[seat]!r}")
        for needle in bindings:
            _assert(needle in system, f"{seat} 系统提示词缺少输出绑定规则片段 {needle!r}")
        for needle in duties:
            _assert(needle in system, f"{seat} 系统提示词丢失既有职责/只读约束片段 {needle!r}")

    for task_id, expected in PLANNING_PROMPT_HASHES.items():
        system = _normalize_prompt(planning_request(task_id)["system"])
        actual = hashlib.sha256(system.encode("utf-8")).hexdigest()
        _assert(
            actual == expected,
            f"六个规划 prompt 冻结哈希被触碰：{task_id} {actual} != {expected}",
        )
    return list(SEATS)


def _blocking_finding(eid: str, seat: str, revision_id: str) -> dict[str, Any]:
    return {
        "id": f"{eid}/{seat}/F01",
        "seat": seat,
        "severity": "blocking",
        "kind": "fixable",
        "category": "scope",
        "target": {
            "artifact": "proposal",
            "revision": revision_id,
            "anchor": "## Proposed Solution",
            "quote": "离线假 provider 复现 #72 规划文档契约",
        },
        "claim": "方案缺少离线验收说明",
        "evidence": [
            {
                "source": "goal",
                "ref": "goal-0001#G-01",
                "quote": "离线验收目标",
            }
        ],
        "rationale": "确认目标要求验收可追溯，方案需要给出对应说明",
        "missing_material": "",
        "required_change": "在方案中补充离线验收说明",
        "affected_goal_or_rule": "G-01",
        "status": "open",
    }


def _binding_json(user: str, key: str) -> dict[str, Any] | None:
    prefix = f"- {key}="
    for line in user.splitlines():
        if line.startswith(prefix):
            try:
                value = json.loads(line[len(prefix) :].strip())
            except ValueError:
                return None
            return value if isinstance(value, dict) else None
    return None


def _prior_list_from_prompt(user: str) -> list[str] | None:
    prefix = "prior_finding_reviews 必须恰好覆盖本席旧阻断项 id："
    for line in user.splitlines():
        if prefix in line:
            raw = line.split(prefix, 1)[1].split("（", 1)[0]
            try:
                value = json.loads(raw)
            except ValueError:
                return None
            if isinstance(value, list) and all(isinstance(item, str) for item in value):
                return value
            return None
    return None


def _proposal_full_text(user: str) -> str | None:
    start_marker = "方案全文：\n"
    end_marker = "\n【输出绑定"
    start = user.find(start_marker)
    if start == -1:
        return None
    start += len(start_marker)
    end = user.find(end_marker, start)
    if end == -1:
        return None
    return user[start:end]


class StrictBindingProvider(ticket_30.FakeProvider):
    """Offline provider that enforces #72 bindings before emitting a valid review."""

    def __init__(self, reviewer_prompt: str, *, blocking_seat: str | None = None) -> None:
        super().__init__([ticket_30._review_content("PASSED")], reviewer_prompt)
        self.blocking_seat = blocking_seat
        self.eval_requests: list[dict[str, Any]] = []
        self.accepted: list[dict[str, Any]] = []
        self.rejected: list[dict[str, Any]] = []
        self._seat_counts: dict[str, int] = {}

    def respond(self, body: dict[str, Any]) -> str:
        messages = body.get("messages") or []
        system, user = ticket_30._split_messages(messages)
        schema = ticket_15e._extract_schema(system)
        if ticket_15e._is_evaluation_schema(schema):
            return self._respond_review(body, messages, system, user)
        return super().respond(body)

    def _review_payload(
        self,
        *,
        eid: str,
        round_no: int,
        seat: str,
        rev: str,
        target: dict[str, Any],
        plan_ref: dict[str, Any],
        prior_ids: list[str],
    ) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []
        if self.blocking_seat == seat and round_no == 1:
            findings = [_blocking_finding(eid, seat, rev)]
        prior_reviews = [
            {
                "finding_id": fid,
                "resolution": "resolved",
                "reason": "作者修订已补充方案说明",
                "evidence": [
                    {
                        "source": "proposal",
                        "ref": f"targets/{rev}.md#Proposed Solution",
                        "quote": "已补充",
                    }
                ],
            }
            for fid in prior_ids
        ]
        return {
            "schema_version": "se.evaluation.review.v1",
            "review_id": f"{eid}/{seat}/R{round_no}",
            "evaluation_id": eid,
            "cycle_id": "ecycle-0001",
            "round_no": round_no,
            "seat": seat,
            "target": target,
            "plan_ref": plan_ref,
            "status": "complete",
            "findings": findings,
            "prior_finding_reviews": prior_reviews,
            "notes": [],
        }

    def _respond_review(
        self,
        body: dict[str, Any],
        messages: Any,
        system: str,
        user: str,
    ) -> str:
        seat_match = re.search(r"seat:\s*(requirement|feasibility|delivery)", system)
        seat = seat_match.group(1) if seat_match else ticket_15e._seat_from_prompt(system, user)
        with self._lock:
            round_no = self._seat_counts.get(seat, 0) + 1
            self._seat_counts[seat] = round_no
            self.eval_requests.append(
                {
                    "model": body.get("model"),
                    "messages": messages,
                    "system": system,
                    "user": user,
                }
            )
        eid = f"eval-{round_no:04d}"
        rev = f"proposal-0001-r{round_no}"
        prior_ids: list[str] = []
        if self.blocking_seat == seat and round_no >= 2:
            prior_ids = [BLOCKING_ID]

        failures: list[str] = []
        required = {
            "evaluation_id": f'evaluation_id="{eid}"',
            "cycle_id": 'cycle_id="ecycle-0001"',
            "seat": f'seat="{seat}"',
            "review_id": f'review_id="{eid}/{seat}/R{round_no}"',
            "findings_prefix": f'findings[].id 必须以 "{eid}/{seat}/F" 开头',
            "prior_list": (
                "prior_finding_reviews 必须恰好覆盖本席旧阻断项 id："
                f"{json.dumps(prior_ids, ensure_ascii=False)}"
            ),
        }
        for key, needle in required.items():
            if needle not in user:
                failures.append(f"{key} 缺少 {needle!r}")
        if re.search(rf"round_no={round_no}(?![0-9])", user) is None:
            failures.append(f"round_no={round_no} 缺失")
        if "se.evaluation.review.v1" not in user:
            failures.append("schema_version se.evaluation.review.v1 缺失")
        if re.search(r'status="?complete"?', user) is None:
            failures.append('status="complete" 缺失')
        if f'"proposal_revision_id": "{rev}"' not in user:
            failures.append(f"target proposal_revision_id {rev!r} 缺失")
        if '"plan_id": "evalplan-0001"' not in user:
            failures.append('plan_ref plan_id "evalplan-0001" 缺失')

        target = _binding_json(user, "target")
        if target is None:
            failures.append("target 绑定行无法解析为 JSON 对象")
        else:
            if set(target) != {"proposal_revision_id", "content_hash"}:
                failures.append(f"target 绑定字段集异常：{sorted(target)}")
            if target.get("proposal_revision_id") != rev:
                failures.append(
                    f"target.proposal_revision_id={target.get('proposal_revision_id')!r}"
                )
            full_text = _proposal_full_text(user)
            if full_text is None:
                failures.append("方案全文块缺失，无法核对 target.content_hash")
            elif target.get("content_hash") != content_hash(full_text):
                failures.append("target.content_hash 与方案全文 content_hash 不一致")

        plan_ref = _binding_json(user, "plan_ref")
        expected_plan_hash = canonical_hash(default_evaluation_plan(2))
        if plan_ref is None:
            failures.append("plan_ref 绑定行无法解析为 JSON 对象")
        else:
            if set(plan_ref) != {"plan_id", "content_hash"}:
                failures.append(f"plan_ref 绑定字段集异常：{sorted(plan_ref)}")
            if plan_ref.get("plan_id") != "evalplan-0001":
                failures.append(f"plan_ref.plan_id={plan_ref.get('plan_id')!r}")
            if plan_ref.get("content_hash") != expected_plan_hash:
                failures.append("plan_ref.content_hash 与默认 plan canonical_hash 不一致")

        if failures:
            with self._lock:
                self.rejected.append({"eid": eid, "seat": seat, "failures": failures})
            return json.dumps(
                {"error": "review binding rejected", "details": failures}, ensure_ascii=False
            )

        assert target is not None and plan_ref is not None
        payload = self._review_payload(
            eid=eid,
            round_no=round_no,
            seat=seat,
            rev=rev,
            target=target,
            plan_ref=plan_ref,
            prior_ids=prior_ids,
        )
        with self._lock:
            self.accepted.append({"round_no": round_no, "seat": seat, "review": payload})
        return json.dumps(payload, ensure_ascii=False)


def _write_config(work: Path, *, base_url: str, script: Path) -> None:
    lines = [
        "[model]",
        'provider = "openai"',
        f"base_url = {json.dumps(base_url)}",
        'name = "offline-doc-model"',
        'api_key_env = "SE_FAKE_KEY"',
        "",
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(script))}]",
        "",
    ]
    (work / "se.toml").write_text("\n".join(lines), encoding="utf-8")


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _blocked_run_summary(work: Path) -> str | None:
    runs_dir = work / "runs"
    if not runs_dir.is_dir():
        return None
    for state_path in sorted(runs_dir.glob("*/state.json")):
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        status = data.get("status")
        blocked = [
            task.get("id")
            for task in data.get("tasks") or []
            if isinstance(task, dict) and task.get("status") == "NEEDS_HUMAN"
        ]
        evaluation = data.get("evaluation")
        waiting = isinstance(evaluation, dict) and evaluation.get("status") == "waiting_human"
        if status in {"needs_human", "paused", "failed"} or blocked or waiting:
            return (
                f"run={state_path.parent.name} status={status!r} "
                f"needs_human_tasks={blocked!r} evaluation_waiting_human={waiting}"
            )
    return None


def _run_se(
    work: Path, idea: str, *, timeout_s: float = E2E_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    _assert(shutil.which("uv") is not None, "找不到 uv，无法启动离线 se run")
    env = _isolated_env()
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    cmd = ["uv", "run", "--project", str(REPO), "se", "run", "--idea", idea]
    stdout_path = work / "se-run.stdout.log"
    stderr_path = work / "se-run.stderr.log"
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    failure: str | None = None
    with (
        stdout_path.open("w", encoding="utf-8", errors="replace") as stdout_file,
        stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file,
    ):
        proc = subprocess.Popen(
            cmd,
            cwd=work,
            env=env,
            stdout=stdout_file,
            stderr=stderr_file,
            **popen_kwargs,
        )
        deadline = time.monotonic() + timeout_s
        while True:
            if proc.poll() is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_process_tree(proc)
                failure = f"超过 {timeout_s:g}s 未结束"
                break
            blocked = _blocked_run_summary(work)
            if blocked is not None:
                _kill_process_tree(proc)
                failure = f"进入需人工/失败状态（{blocked}）"
                break
            try:
                proc.wait(timeout=min(E2E_POLL_S, remaining))
            except subprocess.TimeoutExpired:
                pass
        returncode = proc.poll()
    stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
    if failure is not None:
        raise AssertionError(
            f"#72 离线 se run {failure}；已终止进程树\n"
            f"STDOUT:\n{stdout[-2000:]}\nSTDERR:\n{stderr[-2000:]}"
        )
    _assert(returncode is not None, f"离线 se run 未产生退出码；STDOUT={stdout[-500:]!r}")
    return subprocess.CompletedProcess(cmd, int(returncode), stdout, stderr)


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"缺少 {label}：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise AssertionError(f"#72 {label} 不是合法 JSON：{path}：{exc}") from exc
    _assert(isinstance(data, dict), f"{label} 顶层不是对象：{type(data).__name__}")
    return data


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"缺少 events.jsonl：{path}")
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            value = json.loads(line)
            _assert(isinstance(value, dict), "events.jsonl 行不是 JSON 对象")
            events.append(value)
    return events


def _expect_contract_error(
    review: dict[str, Any],
    request: dict[str, Any],
    prior: list[dict[str, Any]],
    fragment: str,
    label: str,
) -> None:
    try:
        validate_review_against_request(review, request, prior)
    except EvaluationContractError as exc:
        _assert(fragment in str(exc), f"{label}: 期望错误含 {fragment!r}，实际：{exc}")
        return
    raise AssertionError(f"#72 {label}: 非法评审未被 validate_review_against_request 拒绝")


def _assert_run_complete(run_dir: Path, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    state = _read_json(run_dir / "state.json", "state.json")
    manifest = _read_json(run_dir / "manifest.json", "manifest.json")
    events = _read_events(run_dir)
    _assert(
        state.get("status") == "completed",
        f"run {run_id} state.status={state.get('status')!r}，期望 'completed'",
    )
    _assert(bool(manifest.get("sealed_at")), f"run {run_id} manifest.sealed_at 为空")
    unfinished = [
        task.get("id")
        for task in state.get("tasks") or []
        if isinstance(task, dict) and task.get("status") in {"NEEDS_HUMAN", "PAUSED"}
    ]
    _assert(not unfinished, f"run {run_id} 存在未处理任务 {unfinished!r}")
    names = [str(event.get("event") or "") for event in events]
    _assert(
        "run_completed" in names,
        f"run {run_id} events 缺少 run_completed；末尾事件={names[-10:]!r}",
    )
    return state, manifest


def _assert_user_binding(
    user: str,
    *,
    eid: str,
    round_no: int,
    seat: str,
    revision_id: str,
    target_hash: str,
    plan_hash: str,
    prior_ids: list[str],
) -> None:
    _assert(f'evaluation_id="{eid}"' in user, f"{eid}/{seat} prompt 缺少 evaluation_id 绑定")
    _assert('cycle_id="ecycle-0001"' in user, f"{eid}/{seat} prompt 缺少 cycle_id 绑定")
    _assert(
        re.search(rf"round_no={round_no}(?![0-9])", user) is not None,
        f"{eid}/{seat} prompt 缺少 round_no={round_no} 绑定",
    )
    _assert(f'seat="{seat}"' in user, f"{eid}/{seat} prompt 缺少 seat 绑定")
    _assert(
        f'review_id="{eid}/{seat}/R{round_no}"' in user,
        f"{eid}/{seat} prompt 缺少 review_id 绑定",
    )
    _assert(
        f'"proposal_revision_id": "{revision_id}"' in user,
        f"{eid}/{seat} prompt 缺少 target proposal_revision_id 绑定",
    )
    _assert(
        '"plan_id": "evalplan-0001"' in user,
        f"{eid}/{seat} prompt 缺少 plan_ref plan_id 绑定",
    )
    _assert(
        f'findings[].id 必须以 "{eid}/{seat}/F" 开头' in user,
        f"{eid}/{seat} prompt 缺少 findings id 前缀绑定",
    )
    expected_prior = json.dumps(prior_ids, ensure_ascii=False)
    _assert(
        f"prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：{expected_prior}" in user,
        f"{eid}/{seat} prompt 缺少 prior_finding_reviews 绑定列表 {expected_prior}",
    )
    _assert(
        _prior_list_from_prompt(user) == prior_ids,
        f"{eid}/{seat} prompt 的 prior 绑定列表解析为 "
        f"{_prior_list_from_prompt(user)!r}，期望 {prior_ids!r}",
    )
    target = _binding_json(user, "target")
    _assert(
        target == {"proposal_revision_id": revision_id, "content_hash": target_hash},
        f"{eid}/{seat} prompt target 绑定={target!r}，期望 "
        f"proposal_revision_id={revision_id!r} 且 content_hash={target_hash!r}",
    )
    plan_ref = _binding_json(user, "plan_ref")
    _assert(
        plan_ref == {"plan_id": "evalplan-0001", "content_hash": plan_hash},
        f"{eid}/{seat} prompt plan_ref 绑定={plan_ref!r}，期望 hash={plan_hash!r}",
    )
    full_text = _proposal_full_text(user)
    _assert(full_text is not None, f"{eid}/{seat} prompt 缺少方案全文块")
    assert full_text is not None
    _assert(
        content_hash(full_text) == target_hash,
        f"{eid}/{seat} prompt 方案全文 hash 与 target.content_hash 不一致",
    )


def _check_review_negative(
    request: dict[str, Any], review: dict[str, Any], prior: list[dict[str, Any]]
) -> None:
    validate_review_against_request(review, request, prior)

    def _mut(fn: Any) -> dict[str, Any]:
        bad = copy.deepcopy(review)
        fn(bad)
        return bad

    cases: list[tuple[str, Any, str]] = [
        (
            "review_id 失配",
            lambda r: r.update(review_id="eval-0001/requirement/R2"),
            "review_id",
        ),
        (
            "evaluation_id 失配",
            lambda r: r.update(evaluation_id="eval-0002", review_id="eval-0002/requirement/R1"),
            "evaluation_id 与输入不一致",
        ),
        (
            "cycle_id 失配",
            lambda r: r.update(cycle_id="ecycle-0002"),
            "cycle_id 与输入不一致",
        ),
        (
            "round_no 失配",
            lambda r: r.update(round_no=2, review_id="eval-0001/requirement/R2"),
            "round_no 与输入不一致",
        ),
        (
            "target 失配",
            lambda r: r["target"].update(content_hash="sha256:" + "0" * 64),
            "target 与输入不一致",
        ),
        (
            "plan_ref 失配",
            lambda r: r["plan_ref"].update(content_hash="sha256:" + "1" * 64),
            "plan_ref 与输入不一致",
        ),
    ]
    for label, mutator, fragment in cases:
        _expect_contract_error(_mut(mutator), request, prior, fragment, label)


def _run_first_round_scenario() -> dict[str, Any]:
    ticket_15e.PROPOSAL_HASHES.clear()
    provider = StrictBindingProvider(ticket_30._reviewer_prompt_text())
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_30._make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-72-round1-") as raw_tmp:
            work = Path(raw_tmp)
            script = ticket_30._write_fake_claude(work)
            _write_config(work, base_url=base_url, script=script)
            proc = _run_se(work, "72：评审输出绑定离线验收 round1")
            _assert(
                proc.returncode == 0,
                f"round1 离线 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            run_id = ticket_30._run_id(proc)
            _assert(run_id is not None, f"round1 se run 未打印 run-id；STDOUT={proc.stdout!r}")
            assert run_id is not None
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"round1 run 目录不存在：{run_dir}")
            state, _manifest = _assert_run_complete(run_dir, run_id)
            _assert(not provider.rejected, f"round1 provider 拒绝了绑定请求：{provider.rejected!r}")
            _assert(
                len(provider.eval_requests) == len(SEATS),
                f"round1 期望 {len(SEATS)} 次 evaluation_review 请求，实际 "
                f"{len(provider.eval_requests)} 次",
            )
            _assert(
                sorted(entry["seat"] for entry in provider.accepted) == sorted(SEATS),
                f"round1 接受评审席位异常：{[e['seat'] for e in provider.accepted]!r}",
            )
            target_path = run_dir / "targets" / "proposal-0001-r1.md"
            _assert(target_path.is_file(), f"缺少 proposal 快照：{target_path}")
            target_hash = content_hash(target_path.read_text(encoding="utf-8"))
            eval_dir = run_dir / "evaluations" / "eval-0001"
            plan = _read_json(eval_dir / "plan.json", "eval-0001 plan.json")
            plan_hash = canonical_hash(plan)
            request = _read_json(eval_dir / "request.json", "eval-0001 request.json")
            _assert(
                request["proposal"]["revision_id"] == "proposal-0001-r1",
                f"eval-0001 request.proposal.revision_id={request['proposal']['revision_id']!r}",
            )
            _assert(
                request["proposal"]["content_hash"] == target_hash,
                "eval-0001 request.proposal.content_hash 与快照哈希不一致",
            )
            for seat in SEATS:
                record = next(
                    item
                    for item in provider.eval_requests
                    if ticket_15e._seat_from_prompt(item["system"], item["user"]) == seat
                )
                user = str(record["user"])
                _assert_user_binding(
                    user,
                    eid="eval-0001",
                    round_no=1,
                    seat=seat,
                    revision_id="proposal-0001-r1",
                    target_hash=target_hash,
                    plan_hash=plan_hash,
                    prior_ids=[],
                )
                _assert(
                    'evaluation_id="eval-0001"' in user,
                    f'round1 {seat} prompt 缺少 evaluation_id="eval-0001"',
                )
                _assert(
                    f'seat="{seat}"' in user and f'review_id="eval-0001/{seat}/R1"' in user,
                    f"round1 {seat} prompt 缺少 seat/review_id 精确绑定",
                )
                _assert(
                    f'findings[].id 必须以 "eval-0001/{seat}/F" 开头' in user,
                    f"round1 {seat} prompt 缺少 findings id 前缀绑定",
                )
                _assert(
                    "prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：[]" in user,
                    f"round1 {seat} prompt 缺少 prior=[] 绑定",
                )
                _assert(
                    evaluator_system_prompt(seat) in str(record["system"]),
                    f"round1 {seat} 请求 system 未携带 evaluator 系统提示词",
                )
                review_path = eval_dir / "reviews" / f"{seat}.json"
                review = _read_json(review_path, f"eval-0001/{seat} review")
                _assert(
                    review["review_id"] == f"eval-0001/{seat}/R1",
                    f"round1 {seat} review_id={review['review_id']!r}",
                )
                _assert(
                    review["seat"] == seat and review["round_no"] == 1,
                    f"round1 {seat} review seat/round_no 异常",
                )
                _assert(
                    review["findings"] == [] and review["prior_finding_reviews"] == [],
                    f"round1 {seat} review findings/prior 非空",
                )
                validate_review_against_request(review, request, [])

            requirement_review = _read_json(
                eval_dir / "reviews" / "requirement.json", "eval-0001/requirement review"
            )
            _check_review_negative(request, requirement_review, [])
            decision = _read_json(eval_dir / "decision.json", "eval-0001 decision.json")
            _assert(
                decision.get("outcome") == "pass",
                f"round1 decision.outcome={decision.get('outcome')!r}，期望 'pass'",
            )
            evaluation = state.get("evaluation") or {}
            _assert(
                evaluation.get("current_evaluation_id") == "eval-0001",
                f"round1 state.evaluation.current_evaluation_id="
                f"{evaluation.get('current_evaluation_id')!r}",
            )
            acceptance = _read_json(run_dir / "acceptances" / "acceptance-0001.json", "acceptance")
            _assert(
                acceptance.get("evaluation_id") == "eval-0001",
                f"round1 acceptance.evaluation_id={acceptance.get('evaluation_id')!r}",
            )
            return {"run_id": run_id, "requests": len(provider.eval_requests)}
    finally:
        server.shutdown()
        server.server_close()


def _run_revision_scenario() -> dict[str, Any]:
    ticket_15e.PROPOSAL_HASHES.clear()
    provider = StrictBindingProvider(ticket_30._reviewer_prompt_text(), blocking_seat="requirement")
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_30._make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-72-revision-") as raw_tmp:
            work = Path(raw_tmp)
            script = ticket_30._write_fake_claude(work)
            _write_config(work, base_url=base_url, script=script)
            proc = _run_se(work, "72：评审输出绑定离线验收 revision")
            _assert(
                proc.returncode == 0,
                f"revision 离线 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            run_id = ticket_30._run_id(proc)
            _assert(run_id is not None, f"revision se run 未打印 run-id；STDOUT={proc.stdout!r}")
            assert run_id is not None
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"revision run 目录不存在：{run_dir}")
            state, _manifest = _assert_run_complete(run_dir, run_id)
            _assert(
                not provider.rejected, f"revision provider 拒绝了绑定请求：{provider.rejected!r}"
            )
            _assert(
                len(provider.eval_requests) == 2 * len(SEATS),
                f"revision 期望两轮共 {2 * len(SEATS)} 次 evaluation_review 请求，实际 "
                f"{len(provider.eval_requests)} 次",
            )

            eval1 = run_dir / "evaluations" / "eval-0001"
            eval2 = run_dir / "evaluations" / "eval-0002"
            for path in (eval1, eval2):
                _assert(path.is_dir(), f"缺少评价目录：{path}")
            request1 = _read_json(eval1 / "request.json", "eval-0001 request.json")
            request2 = _read_json(eval2 / "request.json", "eval-0002 request.json")
            plan1 = _read_json(eval1 / "plan.json", "eval-0001 plan.json")
            plan2 = _read_json(eval2 / "plan.json", "eval-0002 plan.json")
            expected_plan_hash = canonical_hash(default_evaluation_plan(2))
            _assert(
                canonical_hash(plan1) == expected_plan_hash
                and canonical_hash(plan2) == expected_plan_hash,
                "两轮 plan.json 的 canonical_hash 与默认评价计划不一致",
            )
            _assert(
                request1["proposal"]["revision_id"] == "proposal-0001-r1",
                f"eval-0001 proposal revision={request1['proposal']['revision_id']!r}",
            )
            _assert(
                request2["proposal"]["revision_id"] == "proposal-0001-r2",
                f"eval-0002 proposal revision={request2['proposal']['revision_id']!r}",
            )
            target1_hash = content_hash(
                (run_dir / "targets" / "proposal-0001-r1.md").read_text(encoding="utf-8")
            )
            target2_hash = content_hash(
                (run_dir / "targets" / "proposal-0001-r2.md").read_text(encoding="utf-8")
            )
            _assert(
                request1["proposal"]["content_hash"] == target1_hash
                and request2["proposal"]["content_hash"] == target2_hash,
                "两轮 request.proposal.content_hash 与快照哈希不一致",
            )

            review1 = _read_json(eval1 / "reviews" / "requirement.json", "eval-0001 requirement")
            _assert(
                review1["prior_finding_reviews"] == [],
                f"eval-0001 requirement prior={review1['prior_finding_reviews']!r}，期望 []",
            )
            findings1 = review1["findings"]
            _assert(
                len(findings1) == 1 and findings1[0]["id"] == BLOCKING_ID,
                f"eval-0001 requirement findings={[f.get('id') for f in findings1]!r}，"
                f"期望 [{BLOCKING_ID!r}]",
            )
            validate_review_against_request(review1, request1, [])
            decision1 = _read_json(eval1 / "decision.json", "eval-0001 decision.json")
            _assert(
                decision1.get("outcome") == "revise"
                and decision1.get("open_blocking_finding_ids") == [BLOCKING_ID],
                f"eval-0001 decision outcome/ids 异常：{decision1.get('outcome')!r}/"
                f"{decision1.get('open_blocking_finding_ids')!r}",
            )
            author_response = _read_json(
                eval1 / "author-response.json", "eval-0001 author-response.json"
            )
            validate_record("author_response", author_response)
            _assert(
                author_response["evaluation_id"] == "eval-0001"
                and author_response["round_no"] == 1
                and author_response["proposal_revision_id"] == "proposal-0001-r2",
                f"eval-0001 author_response 绑定异常：{author_response!r}",
            )
            _assert(
                {item["finding_id"] for item in author_response["items"]} == {BLOCKING_ID},
                "eval-0001 author_response 未覆盖阻断 finding",
            )

            prior = _read_json(eval2 / "request.json", "eval-0002 request.json")[
                "prior_blocking_findings"
            ]
            _assert(
                [item["id"] for item in prior] == [BLOCKING_ID],
                f"eval-0002 prior_blocking_findings={[i.get('id') for i in prior]!r}",
            )

            round2_records = [
                item
                for item in provider.eval_requests
                if item["user"].find('evaluation_id="eval-0002"') != -1
            ]
            _assert(
                len(round2_records) == len(SEATS),
                f"revision 第 2 轮 evaluation_review 请求数={len(round2_records)}，期望 {len(SEATS)}",
            )
            plan2_hash = canonical_hash(plan2)
            for seat in SEATS:
                expected_prior = [BLOCKING_ID] if seat == "requirement" else []
                record = next(
                    item
                    for item in round2_records
                    if ticket_15e._seat_from_prompt(item["system"], item["user"]) == seat
                )
                user = str(record["user"])
                _assert_user_binding(
                    user,
                    eid="eval-0002",
                    round_no=2,
                    seat=seat,
                    revision_id="proposal-0001-r2",
                    target_hash=target2_hash,
                    plan_hash=plan2_hash,
                    prior_ids=expected_prior,
                )
                review = _read_json(eval2 / "reviews" / f"{seat}.json", f"eval-0002/{seat} review")
                _assert(
                    review["review_id"] == f"eval-0002/{seat}/R2",
                    f"eval-0002 {seat} review_id={review['review_id']!r}",
                )
                prior_entries = review["prior_finding_reviews"]
                _assert(
                    [entry["finding_id"] for entry in prior_entries] == expected_prior,
                    f"eval-0002 {seat} prior_finding_reviews="
                    f"{[e.get('finding_id') for e in prior_entries]!r}，期望 {expected_prior!r}",
                )
                if seat == "requirement":
                    _assert(
                        prior_entries[0].get("resolution") == "resolved",
                        f"eval-0002 requirement prior resolution="
                        f"{prior_entries[0].get('resolution')!r}，期望 'resolved'",
                    )
                validate_review_against_request(review, request2, prior)

            requirement2 = _read_json(
                eval2 / "reviews" / "requirement.json", "eval-0002 requirement review"
            )
            feasibility2 = _read_json(
                eval2 / "reviews" / "feasibility.json", "eval-0002 feasibility review"
            )
            missing_prior = copy.deepcopy(requirement2)
            missing_prior["prior_finding_reviews"] = []
            _expect_contract_error(
                missing_prior, request2, prior, "漏写本席旧阻断复核", "漏写旧阻断"
            )
            cross_seat = copy.deepcopy(feasibility2)
            cross_seat["prior_finding_reviews"] = copy.deepcopy(
                requirement2["prior_finding_reviews"]
            )
            _expect_contract_error(
                cross_seat, request2, prior, "不得越席复核", "越席复核他席旧阻断"
            )
            extra_prior = copy.deepcopy(requirement2)
            extra_prior["prior_finding_reviews"].append(
                {
                    "finding_id": "eval-0001/requirement/F99",
                    "resolution": "resolved",
                    "reason": "多写不存在的旧阻断",
                    "evidence": [
                        {"source": "proposal", "ref": "targets/proposal-0001-r2.md", "quote": "x"}
                    ],
                }
            )
            _expect_contract_error(
                extra_prior, request2, prior, "非 prior open finding", "多写未知旧阻断"
            )

            decision2 = _read_json(eval2 / "decision.json", "eval-0002 decision.json")
            _assert(
                decision2.get("outcome") == "pass",
                f"eval-0002 decision.outcome={decision2.get('outcome')!r}，期望 'pass'",
            )
            evaluation = state.get("evaluation") or {}
            _assert(
                evaluation.get("current_evaluation_id") == "eval-0002",
                f"revision state.evaluation.current_evaluation_id="
                f"{evaluation.get('current_evaluation_id')!r}",
            )
            _assert(
                evaluation.get("revisions_used") == 1,
                f"revision state.evaluation.revisions_used={evaluation.get('revisions_used')!r}，"
                "期望 1",
            )
            acceptance = _read_json(
                run_dir / "acceptances" / "acceptance-0001.json", "acceptance-0001.json"
            )
            _assert(
                acceptance.get("evaluation_id") == "eval-0002",
                f"revision acceptance.evaluation_id={acceptance.get('evaluation_id')!r}，"
                "期望 'eval-0002'",
            )
            _assert(
                (eval1 / "evaluation.md").is_file() and (eval2 / "evaluation.md").is_file(),
                "两轮评价报告 evaluation.md 不齐全",
            )
            return {"run_id": run_id, "requests": len(provider.eval_requests)}
    finally:
        server.shutdown()
        server.server_close()


def _check_test_files() -> None:
    roles_path = REPO / ROLE_TEST
    _assert(roles_path.is_file(), f"缺少测试文件：{roles_path}")
    roles_text = roles_path.read_text(encoding="utf-8-sig")
    for needle in (
        "def test_evaluator_system_prompts_require_explicit_output_binding(",
        "EVALUATION_SEATS",
        "evaluator_system_prompt",
        "review_id=<evaluation_id>/<seat>/R<round_no>",
        "prior_finding_reviews",
        "不得漏写、多写或复核其他席位",
    ):
        _assert(needle in roles_text, f"{ROLE_TEST} 缺少新增断言片段 {needle!r}")

    e2e_path = REPO / E2E_TEST
    _assert(e2e_path.is_file(), f"缺少测试文件：{e2e_path}")
    e2e_text = e2e_path.read_text(encoding="utf-8-sig")
    for needle in (
        "evaluator_tickets",
        'response_kind") == "evaluation_review"',
        'review_id="eval-0001/{seat}/R1"',
        '"proposal_revision_id": "proposal-0001-r1"',
        '"plan_id": "evalplan-0001"',
        'findings[].id 必须以 "eval-0001/{seat}/F" 开头',
        "prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：[]",
    ):
        _assert(needle in e2e_text, f"{E2E_TEST} 缺少新增断言片段 {needle!r}")


def _run_regression_tests() -> str:
    env = _isolated_env()
    proc = subprocess.run(
        ["uv", "run", "pytest", "-q", ROLE_TEST, E2E_TEST],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    _assert(
        proc.returncode == 0,
        f"回归 pytest 退出码 {proc.returncode}，期望 0\n"
        f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def main() -> int:
    try:
        seats = _check_system_prompts()
        round1 = _run_first_round_scenario()
        revision = _run_revision_scenario()
        _check_test_files()
        pytest_summary = _run_regression_tests()
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#72 未预期异常 {type(exc).__name__}: {exc}") from exc
    print(
        f"OK #72 seats={len(seats)} round1_run={round1['run_id']} "
        f"round1_requests={round1['requests']} revision_run={revision['run_id']} "
        f"revision_requests={revision['requests']} prior={BLOCKING_ID} "
        f"status=completed sealed=true pytest={pytest_summary!r}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
