#!/usr/bin/env python3
"""#11 验收：真探针执行 test.md 命令并按退出码判定。

原 bash 对照：tools/verify/ticket_11.bash.bak
运行：uv run python tools/verify/ticket_11.py
未实现时应以 AssertionError 失败；导入失败也转成断言失败。
"""

from __future__ import annotations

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
    from se.probe import ProbeRunner
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    ProbeRunner = None
    _IMPORT_ERROR = exc

assert ProbeRunner is not None, (
    f"#11 未实现：se.probe.ProbeRunner 不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：ProbeRunner 可从包根公开入口导入；依据：acceptance 1 / 4


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-11-"))
    artifacts = work / "artifacts"
    artifacts.mkdir(parents=True)
    python = sys.executable
    ok = f'"{python}" -c "raise SystemExit(0)"'
    fail = f'"{python}" -c "raise SystemExit(7)"'
    slow = f'"{python}" -c "import time; time.sleep(30)"'

    def block(tc_id: str, probe: str) -> str:
        return (
            f"### {tc_id}\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
            f"expected: observable\ndeploy_cmd: {ok}\nprobe_cmd: {probe}\n\n"
        )

    (artifacts / "test.md").write_text(
        block("TC-01", ok) + block("TC-02", fail) + block("TC-03", slow),
        encoding="utf-8",
    )
    try:
        runner = ProbeRunner(timeout_s=1.0)
    except TypeError as exc:
        assert False, f"ProbeRunner 构造签名不匹配：{exc}"
        # 断言：ProbeRunner 接受 timeout_s；依据：acceptance 2

    def code(tc_id: str) -> int:
        return runner.run(
            {
                "id": "T1.1-a1-N_gate",
                "task_id": "T1.1",
                "anchors": {"test_cases": [tc_id]},
            },
            work,
        )

    assert code("TC-01") == 0, f"TC-01 返回 {code('TC-01')}，期望 0"
    # 断言：deploy_cmd + probe_cmd 都 exit 0 时探针返回 0；依据：acceptance 1
    assert code("TC-02") != 0, f"TC-02 返回 {code('TC-02')}，期望非 0"
    # 断言：probe_cmd exit 7 时探针返回非 0；依据：acceptance 1
    started = time.monotonic()
    assert code("TC-03") != 0, f"TC-03 返回 {code('TC-03')}，期望超时非 0"
    # 断言：超过 timeout_s 的 probe_cmd 返回非 0；依据：acceptance 2
    elapsed = time.monotonic() - started
    assert elapsed < 10, f"TC-03 超时后耗时 {elapsed:.1f}s，期望 < 10s"
    # 断言：超时被杀进程，不挂死调用方；依据：acceptance 2

    fakes = (REPO / "src" / "se" / "runtime" / "_fakes.py").read_text(encoding="utf-8")
    assert "def probe" not in fakes, "FakeCliHarness.probe 仍存在"
    # 断言：假探针已从 _fakes.py 删除；依据：acceptance 3
    planning = (REPO / "src" / "se" / "runtime" / "_internal" / "planning.py").read_text(
        encoding="utf-8"
    )
    assert "test -f runs" not in planning, "planning.py 仍生成不可执行的假 probe_cmd"
    # 断言：规划模板不再使用 test -f runs/*/state.json；依据：acceptance 3 / 5

    assert UV is not None, "找不到 uv，无法跑 pytest"
    # 断言：uv 在 PATH 上；依据：acceptance 4
    catalog = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_probe.py", "tests/unit/test_fakes.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )
    # 断言：新增/更新的探针测试通过；依据：acceptance 4

    print("OK", code("TC-01"), code("TC-02"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
