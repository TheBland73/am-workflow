#!/usr/bin/env python3
"""#52b evaluation-cycle 验证（D-098 独立编写，仅标准库）。

覆盖：
1. ``src/ui/src/__tests__/ticket_52b.test.tsx`` 存在且包含至少 10 个测试用例；
2. 缺少 ``src/ui/node_modules`` 时先 ``npm --prefix src/ui ci``；
3. ``npm --prefix src/ui run build`` 成功；
4. ``npm --prefix src/ui test -- src/__tests__/ticket_52b.test.tsx`` 通过；
5. 回归 ``ticket_52a.test.tsx``、``ticket_51b.test.tsx``、``ticket_51a.test.tsx``、
   ``ticket_50b.test.tsx``、``ticket_50a.test.tsx``、``ticket_49.test.tsx`` 与
   ``ticket_48a.test.tsx``。

当前基线（未实现 #52b 评价周期/决策包/报告/接受记录）时第 4 步（ticket_52b）必须自然失败；
任何一步失败都打印原始输出并返回非 0。不访问外网、不修改任何受版本控制的文件。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TEST_FILE = REPO / "src" / "ui" / "src" / "__tests__" / "ticket_52b.test.tsx"
REGRESSION_TEST_FILES = [
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_52a.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_51b.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_51a.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_50b.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_50a.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_49.test.tsx",
    REPO / "src" / "ui" / "src" / "__tests__" / "ticket_48a.test.tsx",
]
MIN_TEST_CASES = 10


def _find_npm() -> str:
    for name in ("npm", "npm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    return "npm"


def _fail(message: str) -> None:
    print(f"FAIL #52b {message}", file=sys.stderr)
    raise SystemExit(1)


def _check_test_file() -> int:
    if not TEST_FILE.is_file():
        _fail(f"缺少 {TEST_FILE}")
    text = TEST_FILE.read_text(encoding="utf-8")
    count = len(re.findall(r"\b(?:it|test)\s*\(", text))
    if count < MIN_TEST_CASES:
        _fail(f"{TEST_FILE} 测试用例过少（{count} < {MIN_TEST_CASES}）")
    print(f"test file OK: {TEST_FILE.name} contains {count} test cases")
    return count


def _run(cmd: list[str], *, label: str, timeout: int) -> int:
    print(f"$ {' '.join(cmd)}", flush=True)
    try:
        proc = subprocess.run(
            cmd,
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as error:
        print(f"FAIL #52b {label} 无法启动：{error}", file=sys.stderr)
        return 127
    except subprocess.TimeoutExpired as error:
        out = error.stdout or ""
        err = error.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        if out:
            print(out, end="", flush=True)
        if err:
            print(err, end="", file=sys.stderr, flush=True)
        print(f"FAIL #52b {label} 超时（{timeout}s）", file=sys.stderr)
        return 124
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr, flush=True)
    if proc.returncode != 0:
        print(f"FAIL #52b {label} 失败（exit {proc.returncode}）", file=sys.stderr)
    return proc.returncode


def main() -> int:
    npm = _find_npm()
    test_count = _check_test_file()

    ui_dir = REPO / "src" / "ui"
    if not (ui_dir / "node_modules").is_dir():
        code = _run([npm, "--prefix", "src/ui", "ci"], label="npm --prefix src/ui ci", timeout=600)
        if code != 0:
            _fail("npm ci failed")
    else:
        print("node_modules OK: present")

    code = _run(
        [npm, "--prefix", "src/ui", "run", "build"],
        label="npm --prefix src/ui run build",
        timeout=300,
    )
    dist_index = ui_dir / "dist" / "index.html"
    if code != 0:
        _fail("npm run build failed")
    if not dist_index.is_file():
        _fail(f"build 后缺少 {dist_index}")
    print("build OK: src/ui/dist/index.html exists")

    code = _run(
        [npm, "--prefix", "src/ui", "test", "--", "src/__tests__/ticket_52b.test.tsx"],
        label="npm --prefix src/ui test -- src/__tests__/ticket_52b.test.tsx",
        timeout=600,
    )
    if code != 0:
        _fail(f"ticket_52b tests failed (exit {code})")

    for regression in REGRESSION_TEST_FILES:
        if not regression.is_file():
            _fail(f"缺少回归测试 {regression}")
        rel = regression.relative_to(ui_dir).as_posix()
        code = _run(
            [npm, "--prefix", "src/ui", "test", "--", rel],
            label=f"npm --prefix src/ui test -- {rel}",
            timeout=300,
        )
        if code != 0:
            _fail(f"{regression.name} regression tests failed (exit {code})")

    print(
        f"OK #52b evaluation-cycle: build dist/index.html, ticket_52b.test.tsx ({test_count} cases) "
        "and ticket_52a/ticket_51b/ticket_51a/ticket_50b/ticket_50a/ticket_49/ticket_48a regressions passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
