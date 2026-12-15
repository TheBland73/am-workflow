#!/usr/bin/env python3
"""#12 验收：真执行器起 CLI 子进程、收结构化结果、杀进程树。

原 bash 对照：tools/verify/ticket_12.bash.bak
运行：uv run python tools/verify/ticket_12.py
未实现时应以 AssertionError 失败；导入失败也转成断言失败。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    from se.runtime import CliAgentExecutor
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    CliAgentExecutor = None
    _IMPORT_ERROR = exc

assert CliAgentExecutor is not None, (
    f"#12 未实现：se.runtime.CliAgentExecutor 不可用："
    f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：CliAgentExecutor 可从包根公开入口导入；依据：acceptance 1


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-12-"))
    script = work / "real_harness.py"
    script.write_text(
        """
import json, os, subprocess, sys, time
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
result_path = Path(request["result_path"])
mode = os.environ["HARNESS_MODE"]
if mode == "timeout":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path(request["run_dir"], "grandchild.pid").write_text(str(child.pid), encoding="utf-8")
    time.sleep(60)
result_path.parent.mkdir(parents=True, exist_ok=True)
result_path.write_text(json.dumps({"pid": os.getpid(), "envelope": {"files_modified": [], "evidence": [], "payload": {}, "self_report": "real"}}), encoding="utf-8")
raise SystemExit(0 if mode == "ok" else 7)
""",
        encoding="utf-8",
    )
    ticket = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    run_dir = work / "run"

    def run(mode: str, timeout_s: float = 10.0) -> dict:
        os.environ["HARNESS_MODE"] = mode
        return CliAgentExecutor([sys.executable, str(script)], timeout_s=timeout_s).run(
            ticket, run_dir
        )

    ok = run("ok")
    assert ok["returncode"] == 0, f"ok 模式 returncode={ok.get('returncode')!r}"
    # 断言：真实子进程 exit 0 原样回报；依据：acceptance 1
    assert ok["result"]["self_report"] == "real", f"result={ok.get('result')!r}"
    # 断言：result.json 的结构化信封被解析；依据：acceptance 1
    logs = run_dir / "logs" / ticket["id"]
    assert (logs / "input.json").is_file(), f"缺 {logs / 'input.json'}"
    # 断言：票输入落盘到 logs/<ticket-id>/input.json；依据：acceptance 1
    assert (logs / "stdout.log").is_file(), f"缺 {logs / 'stdout.log'}"
    # 断言：子进程 stdout 日志落盘；依据：acceptance 1

    fail = run("fail")
    assert fail["returncode"] == 7, f"fail 模式 returncode={fail.get('returncode')!r}"
    # 断言：脚本 exit 7 时 adapter 回报 7（退出码不被吞）；依据：acceptance 2

    started = time.monotonic()
    timed = run("timeout", timeout_s=1.0)
    elapsed = time.monotonic() - started
    assert timed.get("timed_out") is True, f"timeout 模式 timed_out={timed.get('timed_out')!r}"
    # 断言：超时被标记为 timed_out；依据：acceptance 3
    assert elapsed < 10, f"timeout 模式耗时 {elapsed:.1f}s，期望 < 10s"
    # 断言：超时后调用方及时返回；依据：acceptance 3

    pid = int((run_dir / "grandchild.pid").read_text(encoding="utf-8"))
    if sys.platform == "win32":
        found = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert str(pid) not in found.stdout, f"孙进程 {pid} 仍存活：{found.stdout}"
        # 断言：Windows 上 taskkill /T 杀掉孙进程；依据：acceptance 3
    else:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            pass
        else:
            assert False, f"孙进程 {pid} 仍存活"
            # 断言：POSIX 上 killpg 杀掉孙进程；依据：acceptance 3

    assert UV is not None, "找不到 uv，无法跑 pytest"
    # 断言：uv 在 PATH 上；依据：acceptance 4
    catalog = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_cli_agent.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )
    # 断言：执行器测试通过；依据：acceptance 4

    print("OK", ok["returncode"], fail["returncode"], timed["timed_out"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
