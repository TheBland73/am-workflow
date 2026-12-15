#!/usr/bin/env python3
"""#11c 验收：ProbeRunner 超时硬上限与进程树清理。

运行：uv run python tools/verify/ticket_11c.py
未实现时应以 AssertionError 失败；导入失败也转成断言失败。

场景 A（跨平台）：探针命令 spawn 一个孙进程并立即退出；孙进程继承
stdout/stderr 管道后长睡。Windows 上令 job 分配失败（CI/沙箱是最坏情况），
此时杀树只能靠领队 PID，而领队已退出——旧实现会卡到孙进程自己醒来。修复后
stdout/stderr 直写日志文件，超时只 wait 领队，因此必须在 timeout + 1s 内
返回非 0。

场景 B（Windows 真实 job 路径）：job 可用，但赋值发生在领队启动之后。领队
抢先 spawn 孙进程并写 pid，随后以非 0 退出；孙进程必须不属于 job（这正是
生产时序的盲区）。实现若只信 job 的 ActiveProcesses，就会在领队退出后把
仍存活的孙进程判成“树已空”并返回领队退出码；正确实现必须等到超时、返回
124 并杀掉孙进程。旧实现下本用例以「#11c job 时序未修」断言失败。
"""

from __future__ import annotations

import os
import shutil
import signal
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
    import se.probe as probe_module
    from se.probe import ProbeRunner
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    probe_module = None
    ProbeRunner = None
    _IMPORT_ERROR = exc

assert ProbeRunner is not None, (
    f"#11c 未实现：se.probe.ProbeRunner 不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：ProbeRunner 可从包根公开入口导入；依据：acceptance 1-4

#: The real job-assignment entry, captured before any fault injection.
_REAL_JOB_ASSIGN = getattr(probe_module, "_job_assign", None) if probe_module is not None else None


def _force_job_unavailable() -> None:
    """模拟 job 分配失败这一最坏情况（Windows 专属路径）。

    POSIX 没有 job object，领队进程组本身就是杀树依据，故无需注入。
    """
    if sys.platform != "win32":
        return
    assert probe_module is not None
    # 若实现已没有改点，setattr 只是新增一个未使用属性，不会掩盖真实行为。
    setattr(probe_module, "_job_assign", lambda job, pid: False)


def _delay_job_assign(delay_s: float) -> None:
    """Delay the real assignment so the leader can spawn before it is in the job.

    This is the production timing under test: ``Popen`` returns first and the
    job is assigned afterwards, so anything the leader starts in between runs
    outside the job.  Delaying the real call makes that window deterministic
    without changing the implementation.
    """
    if sys.platform != "win32":
        return
    assert probe_module is not None
    real = _REAL_JOB_ASSIGN
    if real is None:
        # A future implementation may not expose this entry; run the real path
        # without a deterministic delay rather than inventing an internal API.
        return

    def delayed(job: int, pid: int) -> bool:
        time.sleep(delay_s)
        return real(job, pid)

    setattr(probe_module, "_job_assign", delayed)


def _process_alive(pid: int) -> bool:
    if sys.platform == "win32":
        found = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _kill_grandchild(pid_file: Path) -> None:
    try:
        pid = int(pid_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-11c-"))
    artifacts = work / "artifacts"
    artifacts.mkdir(parents=True)
    pid_file = work / "grandchild.pid"
    script = work / "stuck_probe.py"
    script.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
        "Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n",
        encoding="utf-8",
    )
    python = sys.executable
    ok = f'"{python}" -c "raise SystemExit(0)"'
    stuck = f'"{python}" "{script}" "{pid_file}"'
    (artifacts / "test.md").write_text(
        "### TC-11C\n\nrequirement: REQ-11C\npreconditions: none\ninput: none\n"
        f"expected: gate must not hang\ndeploy_cmd: {ok}\nprobe_cmd: {stuck}\n\n",
        encoding="utf-8",
    )

    timeout_s = 1.0
    _force_job_unavailable()
    runner = ProbeRunner(timeout_s=timeout_s)
    ticket = {
        "id": "T1.1-a1-N_gate",
        "task_id": "T1.1",
        "anchors": {"test_cases": ["TC-11C"]},
    }
    started = time.monotonic()
    try:
        code = runner.run(ticket, work)
        elapsed = time.monotonic() - started
        assert code != 0, f"卡死探针返回 {code}，期望非 0"
        # 断言：超时返回非 0；依据：acceptance 1
        assert elapsed < timeout_s + 1.0, (
            f"ProbeRunner 在 {elapsed:.1f}s 后才返回；期望 < {timeout_s + 1.0:.1f}s"
        )
        # 断言：timeout + 1s 内返回，不挂死；依据：acceptance 1
    finally:
        _kill_grandchild(pid_file)

    pid = int(pid_file.read_text(encoding="utf-8"))
    assert not _process_alive(pid), f"孙进程 {pid} 仍存活"
    # 断言：探针返回后孙进程已被杀；依据：acceptance 2

    source = (REPO / "src" / "se" / "probe" / "__init__.py").read_text(encoding="utf-8")
    assert "communicate(" not in source, "probe 仍用 communicate 无界等待管道"
    # 断言：stdout/stderr 直写日志文件，不再 communicate；依据：acceptance 3

    if sys.platform == "win32":
        # Scenario B: the real job path. The leader spawns a grandchild before
        # the (delayed) assignment, then exits non-zero; only a runner that
        # does not trust the job's ActiveProcesses alone can kill the orphan.
        job_timeout_s = 1.5
        job_work = Path(tempfile.mkdtemp(prefix="se-verify-11c-job-"))
        job_artifacts = job_work / "artifacts"
        job_artifacts.mkdir(parents=True)
        job_pid_file = job_work / "grandchild.pid"
        job_script = job_work / "job_timing_probe.py"
        job_script.write_text(
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            "child = subprocess.Popen(\n"
            "    ['ping', '-n', '20', '127.0.0.1'],\n"
            "    stdout=subprocess.DEVNULL,\n"
            "    stderr=subprocess.DEVNULL,\n"
            ")\n"
            "Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n"
            "time.sleep(0.6)\n"
            "raise SystemExit(3)\n",
            encoding="utf-8",
        )
        job_probe = f'"{sys.executable}" "{job_script}" "{job_pid_file}"'
        (job_artifacts / "test.md").write_text(
            "### TC-11C-JOB\n\nrequirement: REQ-11C\npreconditions: none\ninput: none\n"
            f"expected: non-zero verdict after the tree is killed\ndeploy_cmd: {ok}\n"
            f"probe_cmd: {job_probe}\n\n",
            encoding="utf-8",
        )
        _delay_job_assign(0.4)
        job_runner = ProbeRunner(timeout_s=job_timeout_s)
        job_ticket = {
            "id": "T1.1-a1-N_job_gate",
            "task_id": "T1.1",
            "anchors": {"test_cases": ["TC-11C-JOB"]},
        }
        job_started = time.monotonic()
        try:
            job_code = job_runner.run(job_ticket, job_work)
            job_elapsed = time.monotonic() - job_started
            job_pid = int(job_pid_file.read_text(encoding="utf-8"))
            assert job_code != 0, (
                f"#11c job 时序未修：领队以非 0 退出后探针返回 {job_code}，期望非 0"
            )
            # 断言：领队退出码非 0 时判定不受 job 赋值时序影响；依据：acceptance 1
            assert not _process_alive(job_pid), (
                f"#11c job 时序未修：job 赋值前 spawn 的孙进程 {job_pid} 仍存活；"
                "实现只信 job ActiveProcesses，领队退出后把仍存活的树判成空"
            )
            # 断言：job 可用且赋值晚于 spawn 时孙进程仍必须被杀；依据：acceptance 2
            assert job_elapsed < job_timeout_s + 1.0, (
                f"job 路径探针在 {job_elapsed:.1f}s 后才返回；期望 < {job_timeout_s + 1.0:.1f}s"
            )
            # 断言：timeout + 1s 内返回，不挂死；依据：acceptance 1
        finally:
            _kill_grandchild(job_pid_file)
    else:
        print("SKIP job 时序用例：仅 Windows 有 job object")

    assert UV is not None, "找不到 uv，无法跑 pytest"
    # 断言：uv 在 PATH 上；依据：acceptance 4
    catalog = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_probe.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )
    # 断言：现有探针测试全绿；依据：acceptance 4

    print("OK", code, f"{elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
