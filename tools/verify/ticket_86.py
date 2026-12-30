#!/usr/bin/env python3
"""Offline black-box verify for ticket #86 (P-TEST test.md document gate).

Drives package-root public entry points only: ``PlanningExecutor.verify`` for
the P-TEST gate, the public ``se.contracts.check_schema`` document contract for
consistency, and a real ``Orchestrator`` flow with an offline fake direct
provider.  No network, real model, or key is touched; provider environment
switches are cleared first.  Scratch runs live under
``.se/ctx/86/verify-<stamp>`` and never touch existing runs/.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / ".se" / "ctx" / "86" / f"verify-{int(time.time() * 1000)}-{os.getpid()}"
for _name in list(os.environ):
    if _name.startswith(("SE_PROVIDER", "SE_MODEL_PROVIDER", "ANTHROPIC_", "OPENAI_")):
        os.environ.pop(_name, None)
sys.path.insert(0, str(ROOT / "src"))

from se import Orchestrator, PlanningExecutor, load_config  # noqa: E402
from se.contracts import check_schema  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

IDEA = "ticket86 离线 P-TEST 契约门禁验证"
FRONTMATTER = (
    "---\n"
    "doc_id: test\n"
    "type: test\n"
    "doc_status: draft\n"
    "version: 00000000\n"
    "depends_on: [spec@00000000]\n"
    "author_role: tester\n"
    "created_at: 2026-12-22T00:00:00Z\n"
    "---\n\n"
)
TC_KEYS = ("requirement", "preconditions", "input", "expected", "deploy_cmd", "probe_cmd")
VALID_DEPLOY = 'python -c "import sys; sys.exit(0)"'
VALID_PROBE = 'python -c "assert 1 == 1"'
BASE_VALUES = {
    "requirement": "REQ-01",
    "preconditions": "干净的工作目录",
    "input": "执行验收探针",
    "expected": "探针退出码为 0",
    "deploy_cmd": VALID_DEPLOY,
    "probe_cmd": VALID_PROBE,
}
DYNAMIC_PROBE = (
    'python -c "\n'
    "import socket,subprocess,sys\n"
    "s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()\n"
    "p=subprocess.Popen([sys.executable,'app.py','--port',str(port)])\n"
    "try:\n"
    "    url=f'http://127.0.0.1:{port}/health'\n"
    "finally:\n"
    "    p.terminate(); p.wait()\n"
    '"'
)
# Reproduces the malformed test.md pattern from the real failed run: a TC
# block with duplicate input lines and no expected/deploy_cmd/probe_cmd.
MALFORMED_TEST = FRONTMATTER + (
    "### TC-01\n"
    "requirement: REQ-01\n"
    "preconditions: 干净 worktree\n"
    "input: POST /api/login 使用管理员账号\n"
    "input: 验证登录成功并返回会话 Cookie\n"
)


class VerifyFailure(AssertionError):
    pass


def check(cond: Any, message: str) -> None:
    if not cond:
        raise VerifyFailure(message)


def fields_with(**overrides: str) -> list[tuple[str, str]]:
    values = dict(BASE_VALUES)
    values.update(overrides)
    return [(key, values[key]) for key in TC_KEYS]


def tc_block(tc_id: str, fields: list[tuple[str, str]]) -> str:
    lines = [f"### {tc_id}"]
    for key, value in fields:
        lines.append(f"{key}: {value}" if value else f"{key}:")
    return "\n".join(lines) + "\n"


def test_doc(*blocks: str, body: str | None = None) -> str:
    if body is not None:
        return FRONTMATTER + body
    return FRONTMATTER + "\n".join(blocks)


def valid_doc() -> str:
    return test_doc(tc_block("TC-01", fields_with()))


def direct_case(case_dir: Path, name: str, text: str, *, expect_ok: bool) -> None:
    artifacts = case_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "test.md").write_text(text, encoding="utf-8")
    rc = PlanningExecutor.verify({"task_id": "P-TEST"}, case_dir)
    findings = [item for item in check_schema(case_dir) if item.get("file") == "artifacts/test.md"]
    if expect_ok:
        check(rc == 0, f"direct {name}: 合法 test.md 应返回 0，实际 {rc}；findings={findings}")
        check(not findings, f"direct {name}: check_schema 对合法 test.md 报错 {findings}")
        return
    check(rc != 0, f"direct {name}: 非法 test.md 应返回非 0，实际 0")
    check(bool(findings), f"direct {name}: check_schema 未报告该 test.md 契约问题")


def direct_scenarios() -> list[str]:
    passed: list[str] = []

    def run_case(name: str, text: str, *, expect_ok: bool = False) -> None:
        direct_case(CASE / "direct" / name, name, text, expect_ok=expect_ok)
        passed.append(name)

    run_case("real-malformed-pattern", MALFORMED_TEST)
    for field in TC_KEYS:
        missing = [(key, value) for key, value in fields_with() if key != field]
        run_case(f"missing-{field}", test_doc(tc_block("TC-01", missing)))
        run_case(f"empty-{field}", test_doc(tc_block("TC-01", fields_with(**{field: ""}))))
    run_case(
        "duplicate-tc-id",
        test_doc(tc_block("TC-01", fields_with()), tc_block("TC-01", fields_with())),
    )
    run_case(
        "invalid-tc-id",
        test_doc(tc_block("TC-01", fields_with()), tc_block("TC-02_bad", fields_with())),
    )
    unknown = fields_with()
    unknown.insert(1, ("owner", "nobody"))
    run_case("unknown-tc-field", test_doc(tc_block("TC-01", unknown)))
    run_case(
        "no-tc-blocks",
        test_doc(body="# 验收测试用例\n\n本文件故意不包含任何 TC 块。\n"),
    )
    run_case(
        "w2-syntax-deploy",
        test_doc(tc_block("TC-01", fields_with(deploy_cmd='python -c "print(1"'))),
    )
    run_case(
        "w2-syntax-probe",
        test_doc(tc_block("TC-01", fields_with(probe_cmd='python -c "x=1; def f(): return 1"'))),
    )
    run_case(
        "w5-background-deploy",
        test_doc(
            tc_block(
                "TC-01",
                fields_with(
                    deploy_cmd=(
                        'python -c "import subprocess,sys; '
                        "subprocess.Popen([sys.executable,'app.py'])\""
                    )
                ),
            )
        ),
    )
    run_case(
        "w6-fixed-port-probe",
        test_doc(
            tc_block(
                "TC-01",
                fields_with(probe_cmd="python -c \"base='http://127.0.0.1:8172'\""),
            )
        ),
    )
    run_case(
        "w7-non-stdlib-probe",
        test_doc(tc_block("TC-01", fields_with(probe_cmd='python -c "import cookiejar"'))),
    )
    run_case("valid-minimal", valid_doc(), expect_ok=True)
    run_case(
        "valid-dynamic-port",
        test_doc(tc_block("TC-01", fields_with(probe_cmd=DYNAMIC_PROBE))),
        expect_ok=True,
    )
    return passed


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_snapshot(run_dir: Path) -> dict[str, Any]:
    state = read_json(run_dir / "state.json")
    graph = read_json(run_dir / "graph.json")
    manifest = read_json(run_dir / "manifest.json")
    tasks = {
        str(task["id"]): {
            "status": task.get("status"),
            "attempts": [item.get("outcome") for item in task.get("attempts") or []],
        }
        for task in state.get("tasks") or []
    }
    tickets = [
        {
            "id": ticket.get("id"),
            "task_id": ticket.get("task_id"),
            "status": ticket.get("status"),
            "kind": ticket.get("kind"),
        }
        for ticket in state.get("tickets") or []
    ]
    return {
        "status": state.get("status"),
        "tasks": tasks,
        "tickets": tickets,
        "graph_sealed_at": graph.get("task_graph_sealed_at"),
        "graph_kinds": [task.get("kind") for task in graph.get("tasks") or []],
        "manifest_sealed_at": manifest.get("sealed_at"),
    }


class FakePlanningProvider:
    """Offline direct executor: real planning documents, scripted P-TEST replies."""

    def __init__(self, test_documents: list[str]) -> None:
        self._base = PlanningExecutor()
        self._documents = list(test_documents)
        self.test_calls = 0
        self.test_snapshots: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("task_id") != "P-TEST":
            return self._base.run(ticket, run_dir, on_start=on_start)
        self.test_snapshots.append(run_snapshot(run_dir))
        index = min(self.test_calls, len(self._documents) - 1)
        self.test_calls += 1
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [{"type": "artifact", "ref": "artifacts/test.md"}],
                "payload": {"artifact": "test.md", "content": self._documents[index]},
                "self_report": "offline fake provider test.md",
            },
        }


def run_orchestrated(
    case_dir: Path, test_documents: list[str]
) -> tuple[Path, FakePlanningProvider]:
    case_dir.mkdir(parents=True, exist_ok=True)
    provider = FakePlanningProvider(test_documents)
    orchestrator = Orchestrator(
        case_dir / "runs",
        config=load_config(case_dir / "missing.toml"),
        direct_executor=provider,
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run: 0,
    )
    run_dir = Path(orchestrator.run_to_completion(IDEA))
    return run_dir, provider


def task_by_id(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    return next(
        (dict(task) for task in state.get("tasks") or [] if task.get("id") == task_id),
        {},
    )


def tickets_by_task(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    return [
        dict(ticket) for ticket in state.get("tickets") or [] if ticket.get("task_id") == task_id
    ]


def assert_not_sealed_or_done(snapshot: Mapping[str, Any], label: str) -> None:
    p_test = snapshot["tasks"].get("P-TEST") or {}
    p_task = snapshot["tasks"].get("P-TASK") or {}
    check(p_test.get("status") != "DONE", f"{label}: P-TEST 不得在无效 test.md 后 DONE: {p_test}")
    check(p_task.get("status") != "DONE", f"{label}: P-TASK 不得在 P-TEST 未通过时 DONE: {p_task}")
    check(
        not any(t.get("task_id") == "P-TASK" for t in snapshot["tickets"]),
        f"{label}: P-TASK 不得被派发: {snapshot['tickets']}",
    )
    check(
        not any(kind in {"coding", "test-code"} for kind in snapshot["graph_kinds"]),
        f"{label}: 任务图不得追加 coding 任务: {snapshot['graph_kinds']}",
    )
    check(snapshot["graph_sealed_at"] is None, f"{label}: 任务图不得封存")
    check(snapshot["manifest_sealed_at"] is None, f"{label}: manifest 不得封存")


def retry_success_scenario(case_dir: Path) -> str:
    run_dir, provider = run_orchestrated(case_dir, [MALFORMED_TEST, valid_doc()])
    check(
        provider.test_calls == 2, f"应恰好调用 P-TEST 两次（失败后重试成功）: {provider.test_calls}"
    )
    check(
        len(provider.test_snapshots) == 2,
        f"应记录两次 P-TEST 调用前快照: {len(provider.test_snapshots)}",
    )
    before_second = provider.test_snapshots[1]
    p_test_before = before_second["tasks"].get("P-TEST") or {}
    check(
        p_test_before.get("attempts") == ["FAIL_CONTRACT"],
        f"第二次 P-TEST 调用前应已落盘失败 attempt: {p_test_before}",
    )
    assert_not_sealed_or_done(before_second, "retry-before-second")

    state = read_json(run_dir / "state.json")
    graph = read_json(run_dir / "graph.json")
    manifest = read_json(run_dir / "manifest.json")
    p_test = task_by_id(state, "P-TEST")
    attempts = [item.get("outcome") for item in p_test.get("attempts") or []]
    check(
        attempts == ["FAIL_CONTRACT", "PASS"],
        f"P-TEST 应先 FAIL_CONTRACT 后 PASS: {attempts}",
    )
    check(p_test.get("status") == "DONE", f"P-TEST 最终应 DONE: {p_test}")
    p_task = task_by_id(state, "P-TASK")
    check(p_task.get("status") == "DONE", f"P-TASK 应继续并 DONE: {p_task}")
    p_task_tickets = tickets_by_task(state, "P-TASK")
    check(
        any(ticket.get("status") == "DONE" for ticket in p_task_tickets),
        f"P-TASK 应被派发并完成: {p_task_tickets}",
    )
    check(bool(graph.get("task_graph_sealed_at")), "成功后任务图应封存")
    coding = [
        task for task in graph.get("tasks") or [] if task.get("kind") in {"coding", "test-code"}
    ]
    check(bool(coding), f"封存任务图应包含 task.md 的 coding 任务: {graph.get('tasks')}")
    check(state.get("status") == "completed", f"run 应 completed: {state.get('status')}")
    check(bool(manifest.get("sealed_at")), "成功完成后 manifest.sealed_at 应非空")
    return (
        "retry-success: malformed attempt -> FAIL_CONTRACT, no seal/dispatch, valid retry -> DONE"
    )


def exhaustion_scenario(case_dir: Path) -> str:
    run_dir, provider = run_orchestrated(case_dir, [MALFORMED_TEST])
    check(provider.test_calls == 3, f"P-TEST 应在重试预算 3 内重试并停止: {provider.test_calls}")
    state = read_json(run_dir / "state.json")
    graph = read_json(run_dir / "graph.json")
    manifest = read_json(run_dir / "manifest.json")
    p_test = task_by_id(state, "P-TEST")
    attempts = [item.get("outcome") for item in p_test.get("attempts") or []]
    check(
        attempts == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"],
        f"耗尽场景 P-TEST attempts 应全是 FAIL_CONTRACT: {attempts}",
    )
    check(p_test.get("status") == "NEEDS_HUMAN", f"耗尽后 P-TEST 应 NEEDS_HUMAN: {p_test}")
    p_test_tickets = tickets_by_task(state, "P-TEST")
    check(
        [ticket.get("status") for ticket in p_test_tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"],
        f"P-TEST ticket 状态异常: {p_test_tickets}",
    )
    check(
        all(ticket.get("error") for ticket in p_test_tickets),
        f"失败 P-TEST ticket 应带错误原因: {p_test_tickets}",
    )
    check(state.get("status") == "needs_human", f"耗尽后 run 应 needs_human: {state.get('status')}")
    check(not tickets_by_task(state, "P-TASK"), "耗尽后不得派发 P-TASK")
    assert_not_sealed_or_done(
        {
            "tasks": {
                "P-TEST": {"status": p_test.get("status")},
                "P-TASK": {"status": task_by_id(state, "P-TASK").get("status")},
            },
            "tickets": [{"task_id": t.get("task_id")} for t in state.get("tickets") or []],
            "graph_kinds": [t.get("kind") for t in graph.get("tasks") or []],
            "graph_sealed_at": graph.get("task_graph_sealed_at"),
            "manifest_sealed_at": manifest.get("sealed_at"),
        },
        "exhaustion-final",
    )
    return "exhaustion: 3/3 malformed -> needs_human, unsealed, no P-TASK/coding"


def main() -> int:
    CASE.mkdir(parents=True, exist_ok=True)
    passed: list[str] = []
    try:
        direct = direct_scenarios()
        passed.append(f"direct({len(direct)} cases)")
        print(f"[86 verify] PASS direct — {len(direct)} verify/check_schema cases", flush=True)
        for label, fn in (
            ("retry-success", retry_success_scenario),
            ("exhaustion", exhaustion_scenario),
        ):
            summary = fn(CASE / label)
            passed.append(label)
            print(f"[86 verify] PASS {label} — {summary}", flush=True)
        print(f"[86 verify] ALL PASS ({len(passed)} groups): #86 verified.", flush=True)
        return 0
    except BaseException as exc:  # noqa: BLE001 - verifier surfaces precise red reason
        print(f"[86 verify] FAIL — {type(exc).__name__}: {exc}", flush=True)
        if not isinstance(exc, (VerifyFailure, AssertionError)):
            traceback.print_exc()
        print(f"[86 verify] groups passed before failure: {len(passed)}", flush=True)
        return 1
    finally:
        if os.environ.get("T86_KEEP") == "1":
            print(f"[86 verify] kept temp dir for diagnosis: {CASE}", flush=True)
        else:
            for _ in range(3):
                try:
                    shutil.rmtree(CASE)
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.1)
            print(f"[86 verify] temp dir cleaned: {not CASE.exists()}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
