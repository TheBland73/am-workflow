#!/usr/bin/env python3
"""#14d 验收：返工事件接线（retry_scheduled / quarantine_created / exit_code）。

断言从 tools/verify/ticket_14.py 的验收里按层切出，并补 B4 的 run_status_changed。
当前 main 未接受 direct_executor/doc_verify 时以 AssertionError 报「未实现」。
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
    f"#14d 未实现：Orchestrator / CliAgentExecutor / ProbeRunner / "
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
    work = Path(tempfile.mkdtemp(prefix="se-verify-14d-"))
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
        assert False, f"#14d 未实现：Orchestrator 尚未接受 direct_executor/doc_verify：{exc}"

    run_dir = orch.run_to_completion("第二批 #14d 验收")
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    names = [event["event"] for event in events]
    assert names.count("retry_scheduled") == 2, f"retry_scheduled={names.count('retry_scheduled')}"
    assert names.count("quarantine_created") == 1, (
        f"quarantine_created={names.count('quarantine_created')}"
    )

    codes = [
        event.get("exit_code")
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    assert codes == [1, 1, 1], f"T1.1 ticket_finished exit_code={codes!r}"

    status_events = [event for event in events if event["event"] == "run_status_changed"]
    assert status_events, "events.jsonl 缺 run_status_changed"
    last = status_events[-1]
    assert last.get("to") == "needs_human", f"run_status_changed.to={last.get('to')!r}"
    assert last.get("needs_human_count") == 1, (
        f"run_status_changed.needs_human_count={last.get('needs_human_count')!r}"
    )

    for event in events:
        if event["event"] == "retry_scheduled":
            assert {"task_id", "attempt", "reason", "retry_limit"} <= set(event), event
        if event["event"] == "quarantine_created":
            assert {"task_id", "attempt", "quarantine_path", "outcome"} <= set(event), event

    seqs = [event["seq"] for event in events if isinstance(event.get("seq"), int)]
    assert seqs == sorted(seqs), f"seq 非单调：{seqs!r}"

    print("OK", run_dir.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
