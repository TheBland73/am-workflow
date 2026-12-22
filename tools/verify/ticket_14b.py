#!/usr/bin/env python3
"""#14b 验收：尝试循环（三次上限、干净重切、失败记录）。

断言从 tools/verify/ticket_14.py 的验收里按层切出：T1.1 的 attempt /
attempts / outcome。当前 main 未接受 direct_executor/doc_verify 时以
AssertionError 报「未实现」，不得是语法错误。exit_code 的可观察证据由 14d 断言。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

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
    f"#14b 未实现：Orchestrator / CliAgentExecutor / ProbeRunner / "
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


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-14b-"))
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
        assert False, f"#14b 未实现：Orchestrator 尚未接受 direct_executor/doc_verify：{exc}"

    run_dir = orch.run_to_completion("第二批 #14b 验收")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    task = next((item for item in state["tasks"] if item["id"] == "T1.1"), None)
    assert task is not None, f"T1.1 未进入 state.tasks：{[t['id'] for t in state['tasks']]}"
    assert task["attempt"] == 3, f"T1.1.attempt={task.get('attempt')!r}"
    assert len(task["attempts"]) == 3, f"attempts={len(task['attempts'])}"
    assert [item["outcome"] for item in task["attempts"]] == ["FAIL_CONTRACT"] * 3, (
        f"outcomes={[item['outcome'] for item in task['attempts']]!r}"
    )
    print("OK", run_dir.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
