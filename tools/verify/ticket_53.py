#!/usr/bin/env python3
"""#53 interventions 验证（D-098 独立编写，仅标准库）。

覆盖：
1. ``src/ui/src/__tests__/ticket_53.test.tsx`` 存在且至少 8 个测试用例；
2. ``tests/e2e/ui/test_page_server_evaluation_decision.py`` 存在且包含 evaluation-decision 用例；
3. 缺少 ``src/ui/node_modules`` 时先 ``npm --prefix src/ui ci``；
4. ``npm --prefix src/ui run build`` 成功；
5. ``sys.executable -m pytest -q`` 运行本票 Python E2E 与既有 page server E2E；
6. ``npm --prefix src/ui test -- src/__tests__/ticket_53.test.tsx`` 通过；
7. 回归 ``ticket_52b/52a/51b/51a/50b/50a/49/48a``。

未实现 #53（服务端 evaluation-decision、前端五表单）时第 5、6 步自然失败；任何一步失败都
打印原始输出并返回非 0。不访问外网、不修改任何受版本控制的文件。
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

UI_DIR = REPO / "src" / "ui"
TEST_FILE = UI_DIR / "src" / "__tests__" / "ticket_53.test.tsx"
E2E_FILE = REPO / "tests" / "e2e" / "ui" / "test_page_server_evaluation_decision.py"
E2E_FILES = [
    "tests/e2e/ui/test_page_server_evaluation_decision.py",
    "tests/e2e/ui/test_page_server.py",
    "tests/e2e/ui/test_page_server_whitelist.py",
]
REGRESSION_TEST_FILES = [
    UI_DIR / "src" / "__tests__" / "ticket_52b.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_52a.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_51b.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_51a.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_50b.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_50a.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_49.test.tsx",
    UI_DIR / "src" / "__tests__" / "ticket_48a.test.tsx",
]
MIN_TEST_CASES = 8


def _find_npm() -> str:
    for name in ("npm", "npm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    return "npm"


def _fail(message: str) -> None:
    print(f"FAIL #53 {message}", file=sys.stderr)
    raise SystemExit(1)


def _check_test_files() -> int:
    if not TEST_FILE.is_file():
        _fail(f"缺少 {TEST_FILE}")
    text = TEST_FILE.read_text(encoding="utf-8")
    count = len(re.findall(r"\b(?:it|test)\s*\(", text))
    if count < MIN_TEST_CASES:
        _fail(f"{TEST_FILE} 测试用例过少（{count} < {MIN_TEST_CASES}）")
    print(f"test file OK: {TEST_FILE.name} contains {count} test cases")

    if not E2E_FILE.is_file():
        _fail(f"缺少 {E2E_FILE}")
    e2e_text = E2E_FILE.read_text(encoding="utf-8")
    e2e_count = len(re.findall(r"^def test_", e2e_text, flags=re.MULTILINE))
    if "evaluation-decision" not in e2e_text or e2e_count < 1:
        _fail(f"{E2E_FILE} 未包含 evaluation-decision 测试")
    print(f"e2e OK: {E2E_FILE.name} contains {e2e_count} test functions")
    for relative in E2E_FILES:
        if not (REPO / relative).is_file():
            _fail(f"缺少 E2E 文件 {relative}")
    for regression in REGRESSION_TEST_FILES:
        if not regression.is_file():
            _fail(f"缺少回归测试 {regression}")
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
        print(f"FAIL #53 {label} 无法启动：{error}", file=sys.stderr)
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
        print(f"FAIL #53 {label} 超时（{timeout}s）", file=sys.stderr)
        return 124
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr, flush=True)
    if proc.returncode != 0:
        print(f"FAIL #53 {label} 失败（exit {proc.returncode}）", file=sys.stderr)
    return proc.returncode


def main() -> int:
    npm = _find_npm()
    test_count = _check_test_files()

    if not (UI_DIR / "node_modules").is_dir():
        code = _run(
            [npm, "--prefix", "src/ui", "ci"],
            label="npm --prefix src/ui ci",
            timeout=600,
        )
        if code != 0:
            _fail("npm ci failed")
    else:
        print("node_modules OK: present")

    code = _run(
        [npm, "--prefix", "src/ui", "run", "build"],
        label="npm --prefix src/ui run build",
        timeout=300,
    )
    if code != 0:
        _fail("npm run build failed")
    if not (UI_DIR / "dist" / "index.html").is_file():
        _fail(f"build 后缺少 {UI_DIR / 'dist' / 'index.html'}")
    print("build OK: src/ui/dist/index.html exists")

    py_code = _run(
        [sys.executable, "-m", "pytest", "-q", *E2E_FILES],
        label="python -m pytest -q page server e2e",
        timeout=600,
    )
    ui_code = _run(
        [npm, "--prefix", "src/ui", "test", "--", "src/__tests__/ticket_53.test.tsx"],
        label="npm --prefix src/ui test -- src/__tests__/ticket_53.test.tsx",
        timeout=600,
    )
    if py_code != 0:
        print(f"FAIL #53 Python E2E failed (exit {py_code})", file=sys.stderr)
    if ui_code != 0:
        print(f"FAIL #53 ticket_53.test.tsx failed (exit {ui_code})", file=sys.stderr)
    if py_code != 0 or ui_code != 0:
        print("FAIL #53 verify failed", file=sys.stderr)
        return 1

    for regression in REGRESSION_TEST_FILES:
        rel = regression.relative_to(UI_DIR).as_posix()
        code = _run(
            [npm, "--prefix", "src/ui", "test", "--", rel],
            label=f"npm --prefix src/ui test -- {rel}",
            timeout=300,
        )
        if code != 0:
            _fail(f"{regression.name} regression tests failed (exit {code})")

    print(
        f"OK #53 interventions: build dist/index.html, Python E2E "
        f"({', '.join(E2E_FILES)}), ticket_53.test.tsx ({test_count} cases), "
        f"and ticket_52b/52a/51b/51a/50b/50a/49/48a regressions passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
