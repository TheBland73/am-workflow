#!/usr/bin/env python3
"""#14c 验收：熔断与隔离区（NEEDS_HUMAN、只读隔离、worktree 注册）。

断言从 tools/verify/ticket_14.py 的验收里按层切出：NEEDS_HUMAN / needs_human /
sealed_at=None / quarantine 内容与权限，并补 B8 的 worktree 注册保留。
当前 main 未接受 direct_executor/doc_verify 时以 AssertionError 报「未实现」。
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
GIT = shutil.which("git")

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
    f"#14c 未实现：Orchestrator / CliAgentExecutor / ProbeRunner / "
    f"PlanningExecutor 不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)

HARNESS = """
import json, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
attempt = request["ticket"]["attempt_no"]
if Path("leak.txt").exists():
    raise SystemExit(99)
Path("leak.txt").write_text(str(attempt), encoding="utf-8")
raise SystemExit(1)
"""


def _git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    assert GIT is not None
    return subprocess.run(
        [GIT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def main() -> int:
    assert GIT is not None, "找不到 git，无法验收隔离区 worktree 注册"
    work = Path(tempfile.mkdtemp(prefix="se-verify-14c-"))
    script = work / "fail_harness.py"
    script.write_text(HARNESS, encoding="utf-8")
    try:
        orch = Orchestrator(
            work / "runs",
            executor=CliAgentExecutor([sys.executable, str(script)], timeout_s=30.0),
            direct_executor=PlanningExecutor(),
            probe=ProbeRunner(timeout_s=30.0),
            doc_verify=PlanningExecutor.verify,
        )
    except TypeError as exc:
        assert False, f"#14c 未实现：Orchestrator 尚未接受 direct_executor/doc_verify：{exc}"

    run_dir = orch.run_to_completion("第二批 #14c 验收")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    task = next((item for item in state["tasks"] if item["id"] == "T1.1"), None)
    assert task is not None, f"T1.1 未进入 state.tasks：{[t['id'] for t in state['tasks']]}"
    assert task["status"] == "NEEDS_HUMAN", f"T1.1.status={task.get('status')!r}"
    assert state["status"] == "needs_human", f"run.status={state.get('status')!r}"
    assert task["attempt"] == 3, f"T1.1.attempt={task.get('attempt')!r}"

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sealed_at"] is None, f"manifest.sealed_at={manifest.get('sealed_at')!r}"

    quarantine = run_dir / "quarantine" / "T1.1"
    leak = quarantine / "leak.txt"
    assert leak.is_file(), f"缺隔离区文件 {leak}"
    assert leak.read_text(encoding="utf-8").strip() == "3", leak.read_text(encoding="utf-8")
    mode = stat.S_IMODE(leak.stat().st_mode)
    assert mode & 0o222 == 0, f"隔离区文件权限仍可写：{oct(mode)}"

    # B8 / D-056：隔离区必须是仍注册的 worktree，不能是复制后悬空的 .git。
    inside = _git("rev-parse", "--is-inside-work-tree", cwd=quarantine)
    assert inside.returncode == 0 and inside.stdout.strip() == "true", (
        "隔离区 worktree 注册已失效（D-056）："
        f"exit={inside.returncode} stdout={inside.stdout!r} stderr={inside.stderr!r}"
    )
    project = run_dir / "project"
    listed = _git("worktree", "list", "--porcelain", cwd=project)
    assert listed.returncode == 0, listed.stderr
    wanted = str(quarantine.resolve()).replace("\\", "/").lower()
    haystack = listed.stdout.replace("\\", "/").lower()
    assert wanted in haystack, (
        f"git worktree list 看不到隔离路径：wanted={wanted!r}\n{listed.stdout}"
    )

    worktrees = work / ".se" / "worktrees" / run_dir.name
    assert not worktrees.exists() or not any(worktrees.iterdir()), list(worktrees.glob("*"))

    print("OK", run_dir.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
