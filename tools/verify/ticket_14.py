#!/usr/bin/env python3
"""#14 验收：返工 loop 的干净重写、三次上限、隔离区。

原 bash 对照：tools/verify/ticket_14.bash.bak
运行：uv run python tools/verify/ticket_14.py
未实现时应以 AssertionError 失败；导入失败也转成断言失败。
"""

from __future__ import annotations

import json
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    from se.orchestrator import Orchestrator
    from se.probe import ProbeRunner
    from se.runtime import CliAgentExecutor, PlanningExecutor
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    Orchestrator = None
    ProbeRunner = None
    CliAgentExecutor = None
    PlanningExecutor = None
    _IMPORT_ERROR = exc

assert (
    Orchestrator is not None
    and ProbeRunner is not None
    and CliAgentExecutor is not None
    and PlanningExecutor is not None
), (
    f"#14 未实现：Orchestrator / CliAgentExecutor / ProbeRunner / PlanningExecutor "
    f"不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：#14 依赖的公开入口全部可导入；依据：acceptance 1


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-14-"))
    script = work / "fail_harness.py"
    script.write_text(
        """
import json, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
attempt = request["ticket"]["attempt_no"]
if Path("leak.txt").exists():
    raise SystemExit(99)
Path("leak.txt").write_text(str(attempt), encoding="utf-8")
raise SystemExit(1)
""",
        encoding="utf-8",
    )
    try:
        orch = Orchestrator(
            work / "runs",
            executor=CliAgentExecutor([sys.executable, str(script)], timeout_s=30.0),
            direct_executor=PlanningExecutor(),
            probe=ProbeRunner(timeout_s=30.0),
            doc_verify=PlanningExecutor.verify,
        )
    except TypeError as exc:
        assert False, f"Orchestrator 尚未接受 direct_executor/doc_verify：{exc}"
        # 断言：Orchestrator 支持按票型注入执行器/校验器；依据：acceptance 1

    run_dir = orch.run_to_completion("第二批 #14 验收")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    task = next((item for item in state["tasks"] if item["id"] == "T1.1"), None)
    assert task is not None, f"T1.1 未进入 state.tasks：{[t['id'] for t in state['tasks']]}"
    # 断言：封存的 coding 任务进入运行时视图；依据：acceptance 1
    assert task["status"] == "NEEDS_HUMAN", f"T1.1.status={task.get('status')!r}"
    # 断言：尝试耗尽后任务 NEEDS_HUMAN；依据：acceptance 3
    assert task["attempt"] == 3, f"T1.1.attempt={task.get('attempt')!r}"
    # 断言：尝试计数为 3；依据：acceptance 2
    assert len(task["attempts"]) == 3, f"attempts={len(task['attempts'])}"
    # 断言：保留三次尝试历史；依据：acceptance 2
    assert [item["outcome"] for item in task["attempts"]] == ["FAIL_CONTRACT"] * 3, (
        f"outcomes={[item['outcome'] for item in task['attempts']]!r}"
    )
    # 断言：三次都按契约失败；依据：acceptance 2
    assert state["status"] == "needs_human", f"run.status={state.get('status')!r}"
    # 断言：单任务 NEEDS_HUMAN 且无可派发工作 → run needs_human；依据：acceptance 3

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sealed_at"] is None, f"manifest.sealed_at={manifest.get('sealed_at')!r}"
    # 断言：未完成的 run 不封存；依据：acceptance 3

    quarantine = run_dir / "quarantine" / "T1.1"
    leak = quarantine / "leak.txt"
    assert leak.is_file(), f"缺隔离区文件 {leak}"
    # 断言：最后一次失败的 worktree 被隔离；依据：acceptance 3
    assert leak.read_text(encoding="utf-8").strip() == "3", leak.read_text(encoding="utf-8")
    # 断言：隔离的是第 3 次尝试的工作树；依据：acceptance 3
    mode = stat.S_IMODE(leak.stat().st_mode)
    assert mode & 0o222 == 0, f"隔离区文件权限仍可写：{oct(mode)}"
    # 断言：隔离区只读；依据：acceptance 3

    worktrees = work / ".se" / "worktrees" / run_dir.name
    assert not worktrees.exists() or not any(worktrees.iterdir()), list(worktrees.glob("*"))
    # 断言：失败尝试的 worktree 已清理；依据：acceptance 4

    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    names = [event["event"] for event in events]
    assert names.count("retry_scheduled") == 2, f"retry_scheduled={names.count('retry_scheduled')}"
    # 断言：3 次尝试之间安排 2 次返工；依据：acceptance 4
    assert names.count("quarantine_created") == 1, (
        f"quarantine_created={names.count('quarantine_created')}"
    )
    # 断言：耗尽时只建一次隔离区；依据：acceptance 4
    codes = [
        event.get("exit_code")
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    assert codes == [1, 1, 1], f"T1.1 ticket_finished exit_code={codes!r}"
    # 断言：三次都看到干净 worktree（exit 99 表示看到上一轮泄漏）；依据：acceptance 2

    assert UV is not None, "找不到 uv，无法跑 pytest"
    # 断言：uv 在 PATH 上；依据：acceptance 5
    catalog = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_attempts.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )
    # 断言：尝试/熔断单测通过；依据：acceptance 5

    print("OK", run_dir.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
