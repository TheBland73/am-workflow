#!/usr/bin/env python3
"""#41 验收：契约校验失败时跳过产物落盘（D-098 独立编写）。

全部场景经公开入口 ``se.orchestrator.Orchestrator`` / ``se.runtime.PlanningExecutor``
驱动，并以 run 目录中的 file / state.json / events.jsonl / manifest.json 为可观察结果，
不直接调用 orchestrator 的内部私有函数。覆盖：

A. 覆盖保护 + 重试成功：首次 discussion 调用返回未通过角色发言校验的 payload，且
   ``result.payload`` 同时带 ``artifact=ghost.md``、``content=GHOST-OVERWRITE``；executor
   在返回前预置 ``artifacts/ghost.md`` 哨兵。断言哨兵未被覆盖，且原有契约失败/重试
   语义（attempts=[FAIL_CONTRACT,PASS]、attempt=2、票状态、retry_scheduled、run
   completed/sealed、discussion.md 不含无效发言）保持一致。
B. 不新增写文件 + 耗尽语义：持续返回同样无效且带 ghost.md/content 的 discussion
   payload，无哨兵。断言 artifacts/ghost.md 不存在，且 3 次 FAIL_CONTRACT 耗尽、
   NEEDS_HUMAN、run 未封存、2 次 retry_scheduled 与原语义一致。
B2. result_validator 抛异常同样不落盘：executor 返回的 payload 是 Mapping，但迭代时
   抛 RuntimeError，使内部校验抛异常（只吞 ValueError 的 validate_role_payload 不会
   拦截）；baseline 仍会写 ghost.md，修复后不得落盘，且仍按契约失败处理。
C. 正常路径与既有校验：PlanningExecutor 正常产出的 ``artifact+document`` 文档仍落盘
   （无 result_validator 路径）；``artifact+content`` 文档仍精确落盘；``../evil.md``、
  ``notes.txt`` 等非法 artifact 名仍被拒绝且不写文件。
D. 回归：在 worktree 中运行 ticket_39b.py、ticket_40.py 与相关单元测试，任一失败则
   非零退出并打印最后输出。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
# 强制导入当前 worktree 的源码，避免误测 main 仓库的旧实现。
sys.path.insert(0, str(REPO / "src"))
import se  # noqa: E402
from se.config import load_config  # noqa: E402
from se.orchestrator import Orchestrator  # noqa: E402
from se.runtime import PlanningExecutor  # noqa: E402

SENTINEL = "SENTINEL-41"
GHOST_OVERWRITE = "GHOST-OVERWRITE"
INVALID_A = "41-INVALID-SPEECH-A"
INVALID_B = "41-INVALID-SPEECH-B"
EXPLODE_MSG = "41 payload iteration exploded"


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(f"#41 {msg}")


def _state(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def _manifest(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _orchestrator(
    root: Path,
    *,
    direct_executor: Any = None,
    executor: Any = None,
    doc_verify: Callable[[Mapping[str, Any], Path], int] | None = None,
) -> Orchestrator:
    return Orchestrator(
        root / "runs",
        config=load_config(root / "missing.toml"),
        executor=executor,
        direct_executor=direct_executor,
        doc_verify=doc_verify,
        probe=lambda ticket, run_dir: 0,
    )


def _invalid_speech(marker: str) -> dict[str, Any]:
    return {
        "claim": marker,
        "evidence": [],
        "risk": "",
        "response_to": None,
        "stop": "not-a-boolean",
        "artifact": "ghost.md",
        "content": GHOST_OVERWRITE,
    }


class _InvalidOnceGhostExecutor(PlanningExecutor):
    """Scenario A: inject one invalid speech + ghost payload, then behave normally."""

    def __init__(self) -> None:
        self._injected = False
        self.discussion_calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        self.discussion_calls += 1
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if self._injected:
            return outcome
        self._injected = True
        artifacts = Path(run_dir) / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "ghost.md").write_text(SENTINEL, encoding="utf-8")
        result = dict(outcome["result"])
        result["payload"] = _invalid_speech(INVALID_A)
        return dict(outcome, result=result)


class _AlwaysInvalidGhostExecutor(PlanningExecutor):
    """Scenario B: every discussion speech is invalid and carries ghost.md/content."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        outcome = super().run(ticket, run_dir, on_start=on_start)
        result = dict(outcome["result"])
        result["payload"] = _invalid_speech(INVALID_B)
        return dict(outcome, result=result)


class _ExplodingPayload(dict[str, Any]):
    """A Mapping whose .get works (so _write_payload can see artifact/content)."""

    def __iter__(self) -> Any:
        raise RuntimeError(EXPLODE_MSG)


class _ValidatorRaisingExecutor(PlanningExecutor):
    """Scenario B2: a Mapping payload makes result_validator raise RuntimeError."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        outcome = super().run(ticket, run_dir, on_start=on_start)
        result = dict(outcome["result"])
        result["payload"] = _ExplodingPayload(
            {
                "claim": "41 valid-looking speech",
                "evidence": [{"ref": "docs/spec-execution.md#4.6", "quote": "quote"}],
                "risk": "",
                "response_to": None,
                "stop": False,
                "artifact": "ghost.md",
                "content": GHOST_OVERWRITE,
            }
        )
        return dict(outcome, result=result)


class _StaticPayloadExecutor:
    """Return a fixed document payload for scenario C seeded doc tickets."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self._payload = dict(payload)

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": dict(self._payload),
                "self_report": "41 static payload",
            },
        }


def _run_discussion(root: Path, executor: PlanningExecutor) -> Path:
    return _orchestrator(
        root,
        direct_executor=executor,
        doc_verify=PlanningExecutor.verify,
    ).run_to_completion("41 discussion")


def _discussion_task(state: Mapping[str, Any]) -> Mapping[str, Any]:
    return next(item for item in state["tasks"] if item.get("id") == "P-DISCUSSION")


def _scenario_a() -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-41-a-") as tmp:
        executor = _InvalidOnceGhostExecutor()
        run_dir = _run_discussion(Path(tmp), executor)
        ghost = run_dir / "artifacts" / "ghost.md"
        _assert(ghost.is_file(), "场景 A artifacts/ghost.md 不存在")
        content = ghost.read_text(encoding="utf-8")
        _assert(content == SENTINEL, f"场景 A 哨兵 ghost.md 被覆盖为 {content!r}")
        state, events = _state(run_dir), _events(run_dir)
        task = _discussion_task(state)
        _assert(
            task.get("status") == "DONE" and task.get("attempt") == 2,
            f"场景 A P-DISCUSSION 状态异常：status={task.get('status')!r} "
            f"attempt={task.get('attempt')!r}",
        )
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts", [])]
        _assert(outcomes == ["FAIL_CONTRACT", "PASS"], f"场景 A attempts={outcomes!r}")
        tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
        _assert(
            [item.get("attempt_no") for item in tickets] == [1, 2, 2, 2],
            f"场景 A 讨论票 attempt_no 异常：{[i.get('attempt_no') for i in tickets]}",
        )
        _assert(
            [item.get("status") for item in tickets] == ["FAILED", "DONE", "DONE", "DONE"],
            f"场景 A 讨论票状态异常：{[i.get('status') for i in tickets]}",
        )
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-DISCUSSION"
        ]
        _assert(
            len(retries) == 1 and retries[0].get("attempt") == 2,
            f"场景 A retry_scheduled 异常：{retries!r}",
        )
        _assert(
            any(event.get("event") == "run_completed" for event in events),
            "场景 A 缺少 run_completed 事件",
        )
        _assert(state.get("status") == "completed", f"场景 A run status={state.get('status')!r}")
        _assert(bool(_manifest(run_dir).get("sealed_at")), "场景 A manifest 未封存")
        discussion = run_dir / "artifacts" / "discussion.md"
        _assert(discussion.is_file(), "场景 A artifacts/discussion.md 不存在")
        text = discussion.read_text(encoding="utf-8")
        _assert(INVALID_A not in text, "场景 A discussion.md 含无效发言文本")
        _assert(GHOST_OVERWRITE not in text, "场景 A discussion.md 含 ghost 内容")
        _assert(
            executor.discussion_calls == 4, f"场景 A discussion 调用数 {executor.discussion_calls}"
        )


def _scenario_b() -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-41-b-") as tmp:
        run_dir = _run_discussion(Path(tmp), _AlwaysInvalidGhostExecutor())
        ghost = run_dir / "artifacts" / "ghost.md"
        _assert(not ghost.exists(), f"场景 B 不应新增 artifacts/ghost.md：{ghost}")
        state, events = _state(run_dir), _events(run_dir)
        _assert(state.get("status") == "needs_human", f"场景 B run status={state.get('status')!r}")
        _assert(_manifest(run_dir).get("sealed_at") is None, "场景 B 不应封存")
        task = _discussion_task(state)
        _assert(task.get("status") == "NEEDS_HUMAN", f"场景 B task status={task.get('status')!r}")
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts", [])]
        _assert(outcomes == ["FAIL_CONTRACT"] * 3, f"场景 B attempts={outcomes!r}")
        tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
        _assert(
            [item.get("attempt_no") for item in tickets] == [1, 2, 3],
            f"场景 B 讨论票 attempt_no 异常：{[i.get('attempt_no') for i in tickets]}",
        )
        _assert(
            [item.get("status") for item in tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"],
            f"场景 B 讨论票状态异常：{[i.get('status') for i in tickets]}",
        )
        retries = [
            event
            for event in events
            if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-DISCUSSION"
        ]
        _assert(
            [event.get("attempt") for event in retries] == [2, 3],
            f"场景 B retry_scheduled 异常：{retries!r}",
        )
        _assert(
            not any(event.get("event") == "run_completed" for event in events),
            "场景 B 不应出现 run_completed",
        )
        _assert(
            not (run_dir / "artifacts" / "discussion.md").exists(),
            "场景 B 不应残留 artifacts/discussion.md",
        )


def _scenario_b2() -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-41-b2-") as tmp:
        run_dir = _run_discussion(Path(tmp), _ValidatorRaisingExecutor())
        ghost = run_dir / "artifacts" / "ghost.md"
        _assert(not ghost.exists(), f"场景 B2 validator 抛异常时不应落盘：{ghost}")
        state = _state(run_dir)
        _assert(state.get("status") == "needs_human", f"场景 B2 run status={state.get('status')!r}")
        _assert(_manifest(run_dir).get("sealed_at") is None, "场景 B2 不应封存")
        task = _discussion_task(state)
        outcomes = [attempt.get("outcome") for attempt in task.get("attempts", [])]
        _assert(outcomes == ["FAIL_CONTRACT"] * 3, f"场景 B2 attempts={outcomes!r}")
        tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
        errors = [str(item.get("error") or "") for item in tickets]
        _assert(
            all(EXPLODE_MSG in error for error in errors),
            f"场景 B2 应在错误中保留 validator 异常：{errors!r}",
        )


def _scenario_c() -> None:
    # C1: PlanningExecutor default (artifact+document, no result_validator) flow.
    with tempfile.TemporaryDirectory(prefix="se-verify-41-c1-") as tmp:
        root = Path(tmp)
        run_dir = _orchestrator(
            root,
            direct_executor=PlanningExecutor(),
            doc_verify=PlanningExecutor.verify,
        ).run_to_completion("41 scenario C document")
        state = _state(run_dir)
        _assert(state.get("status") == "completed", f"场景 C1 status={state.get('status')!r}")
        _assert(bool(_manifest(run_dir).get("sealed_at")), "场景 C1 manifest 未封存")
        proposal = run_dir / "artifacts" / "proposal.md"
        _assert(proposal.is_file(), "场景 C1 proposal.md 未落盘")
        ptext = proposal.read_text(encoding="utf-8")
        _assert(
            "## Context" in ptext and "doc_id: proposal" in ptext, "场景 C1 proposal.md 内容异常"
        )
        requirement = run_dir / "artifacts" / "requirement.md"
        _assert(
            requirement.is_file() and "## 背景与目标" in requirement.read_text(encoding="utf-8"),
            "场景 C1 requirement.md 未正确落盘",
        )

    # C2: legal artifact+content payload writes exact file content.
    with tempfile.TemporaryDirectory(prefix="se-verify-41-c2-") as tmp:
        root = Path(tmp)
        content = "# 41 content\nbody line\n"
        executor = _StaticPayloadExecutor({"artifact": "c-content.md", "content": content})
        orchestrator = _orchestrator(root, executor=executor)
        run_dir = orchestrator.start(
            "41 scenario C content",
            tickets=[
                {
                    "id": "T41-a1-N_doc",
                    "task_id": "T41",
                    "attempt_no": 1,
                    "node_id": "N_doc",
                    "kind": "doc",
                    "role": "pm",
                    "executor": "direct",
                }
            ],
        )
        result = orchestrator.run_once()
        _assert(
            result is not None
            and result.get("status") == "DONE"
            and result.get("outcome") == "PASS",
            f"场景 C2 run_once 结果异常：{result!r}",
        )
        target = run_dir / "artifacts" / "c-content.md"
        _assert(target.is_file(), "场景 C2 artifacts/c-content.md 未落盘")
        _assert(
            target.read_text(encoding="utf-8") == content,
            f"场景 C2 写入内容不一致：{target.read_text(encoding='utf-8')!r}",
        )

    # C3: invalid artifact names are still rejected and write nothing.
    for bad in ("../evil.md", "notes.txt"):
        with tempfile.TemporaryDirectory(prefix="se-verify-41-c3-") as tmp:
            root = Path(tmp)
            executor = _StaticPayloadExecutor({"artifact": bad, "content": "EVIL-41"})
            orchestrator = _orchestrator(root, executor=executor)
            run_dir = orchestrator.start(
                f"41 scenario C invalid {bad}",
                tickets=[
                    {
                        "id": "T41-a1-N_doc",
                        "task_id": "T41",
                        "attempt_no": 1,
                        "node_id": "N_doc",
                        "kind": "doc",
                        "role": "pm",
                        "executor": "direct",
                    }
                ],
            )
            result = orchestrator.run_once()
            _assert(
                result is not None
                and result.get("status") == "FAILED"
                and result.get("outcome") == "FAIL_CONTRACT",
                f"场景 C3 非法 artifact {bad!r} 结果异常：{result!r}",
            )
            _assert(
                result.get("error") == "executor payload has an invalid artifact name",
                f"场景 C3 非法 artifact {bad!r} error={result.get('error')!r}",
            )
            leaked = [
                path
                for path in run_dir.rglob("*")
                if path.is_file() and path.name == Path(bad).name
            ]
            _assert(not leaked, f"场景 C3 非法 artifact {bad!r} 不应写文件：{leaked}")
            _assert(
                not (run_dir / "artifacts" / Path(bad).name).exists(),
                f"场景 C3 不应存在 artifacts/{Path(bad).name}",
            )
            if bad.startswith("../"):
                _assert(not (run_dir / "evil.md").exists(), "场景 C3 不应越界写 run_dir/evil.md")


def _run_regression(label: str, cmd: list[str], env: dict[str, str]) -> bool:
    timeout = 600 if "ticket_3" in label or "ticket_4" in label else 300
    try:
        proc = subprocess.run(
            cmd,
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        print(f"TIMEOUT #41 回归 {label}: {exc}")
        return False
    output = f"{proc.stdout or ''}{proc.stderr or ''}"
    if proc.returncode != 0:
        print(f"FAIL #41 回归 {label} rc={proc.returncode}")
        print(output[-8000:])
        return False
    tail = [line.strip() for line in output.splitlines() if line.strip()][-5:]
    print(f"OK #41 回归 {label} rc=0: {' | '.join(tail)}")
    return True


def _regressions() -> None:
    env = os.environ.copy()
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([str(REPO / "src"), *([current] if current else [])])
    env["PYTHONIOENCODING"] = "utf-8"
    commands = [
        ("ticket_39b.py", [sys.executable, str(REPO / "tools" / "verify" / "ticket_39b.py")]),
        ("ticket_40.py", [sys.executable, str(REPO / "tools" / "verify" / "ticket_40.py")]),
        (
            "pytest unit",
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/unit/test_payload_write_guard.py",
                "tests/unit/test_discussion_runner.py",
                "tests/unit/test_discussion_contract.py",
                "tests/unit/test_orchestrator.py",
            ],
        ),
    ]
    for label, cmd in commands:
        if not _run_regression(label, cmd, env):
            raise AssertionError(f"#41 回归验证失败：{label}")


def main() -> int:
    se_file = Path(se.__file__).resolve()
    _assert(
        se_file.is_relative_to(REPO.resolve()),
        f"se 导入路径不在当前 worktree：{se_file}（期望位于 {REPO}）",
    )
    print(f"#41 using se from {se_file}")
    scenarios = [
        ("场景 A 覆盖保护+重试成功", _scenario_a),
        ("场景 B 不新增写文件+耗尽语义", _scenario_b),
        ("场景 B2 validator 抛异常不落盘", _scenario_b2),
        ("场景 C 正常路径+非法 artifact", _scenario_c),
    ]
    failures: list[str] = []
    for label, fn in scenarios:
        try:
            fn()
        except AssertionError as exc:
            message = str(exc)
            if not message.startswith("#41"):
                message = f"#41 {message}"
            failures.append(f"{label}: {message}")
            print(f"FAIL {label}: {message}")
        else:
            print(f"OK #41 {label}")
    if failures:
        raise AssertionError("#41 场景验收失败：\n" + "\n".join(failures))
    _regressions()
    print(
        "OK #41 payload write guard: ghost sentinel kept; persistent invalid + validator "
        "exception write nothing; document content/document shapes written; invalid artifact "
        "names rejected; stage-3 regressions green"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
