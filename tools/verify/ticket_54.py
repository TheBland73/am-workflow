#!/usr/bin/env python3
"""#54 stage4-e2e 验证（独立编写，仅标准库）。

覆盖：
1. ``src/ui/src/__tests__/ticket_54.test.tsx`` 存在且至少 4 个测试用例，
   ``src/ui/src/test-utils/stage4Fixture.ts`` 与 ``tests/e2e/ui`` 既有文件存在；
2. 缺少 ``src/ui/node_modules`` 时先 ``npm --prefix src/ui ci``；
3. ``npm --prefix src/ui run build`` 成功且产出 ``src/ui/dist/index.html``；
4. 全量 ``npm --prefix src/ui test`` 通过（含 ticket_54）；
5. Python 完整门禁：``ruff check .``、``ruff format --check .``、``mypy src/se``、
   完整 ``pytest -q``；
6. 测试运行前后 ``git status --porcelain`` 一致（测试不留下受控文件改动或新 untracked 文件）；
7. ``git diff --name-only main...HEAD`` 全部属于 verify-only 允许集合
   （``ticket_54.test.tsx`` / ``stage4Fixture.ts`` / ``ticket_54.py`` /
   ``BACKLOG.json`` / ``PROGRESS.md`` / ``DEVLOG.md``），``main`` ref 不可用即失败；
8. ``BACKLOG.json`` 中阶段 4 全部 11 票
   #48a/#48b/#49/#50a/#50b/#51a/#51b/#52a/#52b/#53/#54 均为 DONE。

初始时 #54 仍为 todo，因此本脚本在完整门禁通过后仍会失败并返回 1；任何一步失败都打印
原始输出并返回非 0。不访问外网、不修改任何受版本控制的文件。
"""

from __future__ import annotations

import importlib.util
import json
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
TEST_FILE = UI_DIR / "src" / "__tests__" / "ticket_54.test.tsx"
FIXTURE_FILE = UI_DIR / "src" / "test-utils" / "stage4Fixture.ts"
BACKLOG_FILE = REPO / "BACKLOG.json"
CI_FILE = REPO / ".github" / "workflows" / "ci.yml"
E2E_FILES = [
    REPO / "tests" / "e2e" / "ui" / "test_page_server.py",
    REPO / "tests" / "e2e" / "ui" / "test_page_server_whitelist.py",
    REPO / "tests" / "e2e" / "ui" / "test_page_server_evaluation_decision.py",
]
STAGE4_TICKETS = ["48a", "48b", "49", "50a", "50b", "51a", "51b", "52a", "52b", "53", "54"]
VERIFY_ONLY_ALLOWED = {
    "src/ui/src/__tests__/ticket_54.test.tsx",
    "src/ui/src/test-utils/stage4Fixture.ts",
    "tools/verify/ticket_54.py",
    "BACKLOG.json",
    "PROGRESS.md",
    "DEVLOG.md",
}
MIN_TEST_CASES = 4


def _find_npm() -> str:
    for name in ("npm", "npm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    return "npm"


def _fail(message: str) -> None:
    print(f"FAIL #54 {message}", file=sys.stderr)


def _check_structure() -> int:
    failures: list[str] = []
    if not TEST_FILE.is_file():
        failures.append(f"缺少 {TEST_FILE}")
    if not FIXTURE_FILE.is_file():
        failures.append(f"缺少夹具 {FIXTURE_FILE}")
    for e2e_file in E2E_FILES:
        if not e2e_file.is_file():
            failures.append(f"缺少既有 E2E 文件 {e2e_file}")
    if not CI_FILE.is_file() or "npm --prefix src/ui test" not in CI_FILE.read_text(
        encoding="utf-8"
    ):
        failures.append(f"{CI_FILE} 缺少 npm --prefix src/ui test 步骤")
    count = 0
    if TEST_FILE.is_file():
        text = TEST_FILE.read_text(encoding="utf-8")
        count = len(re.findall(r"\b(?:it|test)\s*\(", text))
        if count < MIN_TEST_CASES:
            failures.append(f"{TEST_FILE} 测试用例过少（{count} < {MIN_TEST_CASES}）")
    if failures:
        for failure in failures:
            _fail(failure)
        raise SystemExit(1)
    print(
        f"structure OK: {TEST_FILE.name} contains {count} test cases, fixture and E2E files present"
    )
    return count


def _python_tool(tool: str) -> list[str]:
    """优先用当前解释器的模块（主 venv 已装 ruff/mypy），缺失时回退到 uv run。"""
    if importlib.util.find_spec(tool) is not None:
        return [sys.executable, "-m", tool]
    return ["uv", "run", "--no-sync", tool]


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
        _fail(f"{label} 无法启动：{error}")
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
        _fail(f"{label} 超时（{timeout}s）")
        return 124
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr, flush=True)
    if proc.returncode != 0:
        _fail(f"{label} 失败（exit {proc.returncode}）")
    return proc.returncode


def _git_status() -> list[str]:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if proc.returncode != 0:
        _fail("git status --porcelain 失败")
        return ["<git status failed>"]
    return [line for line in proc.stdout.splitlines() if line.strip()]


def _git_text(args: list[str], *, label: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        _fail(f"{label} 失败：{error}")
        return None
    if proc.returncode != 0 or proc.stdout.strip() == "":
        detail = proc.stderr.strip() or proc.stdout.strip()
        suffix = f": {detail}" if detail else ""
        _fail(f"{label} 失败（exit {proc.returncode}）{suffix}")
        return None
    return proc.stdout


def _check_verify_only_boundary() -> bool:
    main_ref = _git_text(
        ["rev-parse", "--verify", "--quiet", "main^{commit}"],
        label="main ref 可用性检查（main ref 不可用）",
    )
    if main_ref is None:
        _fail("main ref 不可用，无法检查 verify-only 变更边界")
        return False
    base = _git_text(["merge-base", "main", "HEAD"], label="git merge-base main HEAD")
    if base is None:
        return False
    diff = _git_text(
        ["diff", "--name-only", "main...HEAD"], label="git diff --name-only main...HEAD"
    )
    if diff is None:
        return False
    changed = sorted(
        {line.strip().replace("\\", "/") for line in diff.splitlines() if line.strip()}
    )
    disallowed = [path for path in changed if path not in VERIFY_ONLY_ALLOWED]
    print(f"verify-only boundary: {len(changed)} changed file(s) between main and HEAD")
    for path in changed:
        marker = "OK" if path in VERIFY_ONLY_ALLOWED else "FORBIDDEN"
        print(f"  {marker} {path}")
    if disallowed:
        for path in disallowed:
            _fail(f"verify-only 边界违规：{path} 不在允许集合 {sorted(VERIFY_ONLY_ALLOWED)}")
        return False
    return True


def _check_backlog() -> bool:
    try:
        entries = json.loads(BACKLOG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        _fail(f"无法读取 {BACKLOG_FILE}: {error}")
        return False
    if not isinstance(entries, list):
        _fail(f"{BACKLOG_FILE} 顶层不是数组")
        return False
    statuses: dict[str, str] = {}
    for item in entries:
        if isinstance(item, dict) and "no" in item:
            statuses[str(item["no"])] = str(item.get("status", "")).strip()
    ok = True
    for ticket in STAGE4_TICKETS:
        status = statuses.get(ticket, "<missing>")
        print(f"stage-4 ticket #{ticket} status={status}")
        if status.lower() != "done":
            _fail(f"#{ticket} stage4-e2e 依赖票状态不是 DONE（实际 {status}）")
            ok = False
    return ok


def main() -> int:
    npm = _find_npm()
    test_count = _check_structure()
    print("git status before gate:")
    before_status = _git_status()
    for line in before_status or ["(empty)"]:
        print(line)

    if not (UI_DIR / "node_modules").is_dir():
        code = _run([npm, "--prefix", "src/ui", "ci"], label="npm --prefix src/ui ci", timeout=600)
        if code != 0:
            print("FAIL #54 verify failed", file=sys.stderr)
            return 1
    else:
        print("node_modules OK: present")

    failures: list[str] = []

    build_code = _run([npm, "--prefix", "src/ui", "run", "build"], label="build UI", timeout=300)
    dist_index = UI_DIR / "dist" / "index.html"
    if build_code != 0:
        failures.append(f"build exit {build_code}")
    elif not dist_index.is_file():
        _fail(f"build 后缺少 {dist_index}")
        failures.append("dist/index.html missing")
    else:
        print(f"build OK: {dist_index.relative_to(REPO)} exists")

    test_code = _run([npm, "--prefix", "src/ui", "test"], label="full frontend tests", timeout=600)
    if test_code != 0:
        failures.append(f"frontend tests exit {test_code}")

    for label, tool, args, timeout in [
        ("ruff check .", "ruff", ["check", "."], 300),
        ("ruff format --check .", "ruff", ["format", "--check", "."], 300),
        ("mypy src/se", "mypy", ["src/se"], 600),
    ]:
        code = _run(_python_tool(tool) + args, label=label, timeout=timeout)
        if code != 0:
            failures.append(f"{label} exit {code}")

    pytest_code = _run([sys.executable, "-m", "pytest", "-q"], label="pytest -q", timeout=900)
    if pytest_code != 0:
        failures.append(f"pytest exit {pytest_code}")

    print("git status after gate:")
    after_status = _git_status()
    for line in after_status or ["(empty)"]:
        print(line)
    if sorted(before_status) != sorted(after_status):
        _fail(
            "测试运行后 git status --porcelain 与运行前不一致（遗留受控文件改动或新 untracked 文件）"
        )
        failures.append("git status changed during gate")
    else:
        print("git status stable: no tracked modifications or new untracked files left by the gate")

    boundary_ok = _check_verify_only_boundary()
    if not boundary_ok:
        failures.append("verify-only boundary violated or git baseline unavailable")

    backlog_ok = _check_backlog()
    if not backlog_ok:
        failures.append("stage-4 tickets not all DONE")

    if failures:
        _fail("verify failed: " + "; ".join(failures))
        print("FAIL #54 verify failed", file=sys.stderr)
        return 1

    print(
        f"OK #54 stage4-e2e: full frontend tests, complete gate, ticket_54 integration "
        f"({test_count} cases) and all stage-4 tickets DONE"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
