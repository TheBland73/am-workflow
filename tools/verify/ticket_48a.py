#!/usr/bin/env python3
"""#48a UI 基础、测试栈与只读数据契约验证（D-098 独立编写，仅标准库）。

覆盖：
1. ``src/ui/package.json``：``scripts.test`` 非 watch（含 ``vitest run``）、
   ``scripts.build`` 存在、devDependencies 精确锁定且包含 vitest / jsdom /
   @testing-library/react / @testing-library/jest-dom；
2. ``.github/workflows/ci.yml`` 在 ``Build UI`` 之后有 ``npm --prefix src/ui test`` 步骤；
3. ``npm --prefix src/ui run build`` 成功且产出 ``src/ui/dist/index.html``；
4. ``npm --prefix src/ui test -- src/__tests__/ticket_48a.test.tsx`` 通过。

基线（未实现 #48a）时本脚本应在第 1 步自然失败；不访问外网、不修改任何文件。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REQUIRED_DEV_DEPS = (
    "vitest",
    "jsdom",
    "@testing-library/react",
    "@testing-library/jest-dom",
)
NON_EXACT_PREFIXES = ("^", "~", "*")


def _fail(message: str) -> None:
    print(f"FAIL #48a {message}", file=sys.stderr)
    raise SystemExit(1)


def _check_package_json() -> None:
    path = REPO / "src" / "ui" / "package.json"
    if not path.is_file():
        _fail(f"缺少 {path}")
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        _fail(f"无法解析 {path}: {error}")
        return
    if not isinstance(data, dict):
        _fail("package.json 顶层不是对象")
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        _fail("package.json 缺少 scripts 对象")
    test_script = scripts.get("test")
    if not isinstance(test_script, str) or not test_script.strip():
        _fail("package.json 缺少 scripts.test（应运行 vitest run）")
    if "vitest run" not in test_script:
        _fail(f"scripts.test 必须使用 `vitest run`（非 watch）：{test_script!r}")
    if "watch" in test_script:
        _fail(f"scripts.test 不得启用 watch：{test_script!r}")
    build_script = scripts.get("build")
    if not isinstance(build_script, str) or not build_script.strip():
        _fail("package.json 缺少 scripts.build")
    dev = data.get("devDependencies")
    if not isinstance(dev, dict):
        _fail("package.json 缺少 devDependencies 对象")
    missing = [name for name in REQUIRED_DEV_DEPS if name not in dev]
    if missing:
        _fail(f"devDependencies 缺少测试栈依赖：{missing}")
    for name, version in dev.items():
        if not isinstance(version, str) or not version.strip():
            _fail(f"devDependencies.{name} 版本非法：{version!r}")
        stripped = version.strip()
        if stripped.startswith(NON_EXACT_PREFIXES) or stripped == "latest":
            _fail(f"devDependencies.{name} 未精确锁定：{version!r}")
    print(
        "package.json OK: test script, build script, locked devDependencies "
        f"({', '.join(REQUIRED_DEV_DEPS)})"
    )


def _check_ci() -> None:
    path = REPO / ".github" / "workflows" / "ci.yml"
    if not path.is_file():
        _fail(f"缺少 {path}")
    text = path.read_text(encoding="utf-8")
    marker = None
    for line in text.splitlines():
        if line.lstrip().startswith("- name:") and "Build UI" in line:
            marker = line
            break
    if marker is None:
        _fail("ci.yml 缺少 Build UI 步骤")
    index = text.find(marker)
    tail = text[index + len(marker) :]
    if "npm --prefix src/ui test" not in tail:
        _fail("ci.yml 在 Build UI 之后缺少 `npm --prefix src/ui test` 步骤")
    print("ci.yml OK: Test UI step follows Build UI")


def _run(cmd: list[str], *, label: str, timeout: int) -> None:
    print(f"$ {' '.join(cmd)}")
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
        return
    except subprocess.TimeoutExpired as error:
        out = error.stdout or ""
        err = error.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        print(out, end="")
        print(err, end="", file=sys.stderr)
        _fail(f"{label} 超时（{timeout}s）")
        return
    if proc.returncode != 0:
        print(proc.stdout, end="")
        print(proc.stderr, end="", file=sys.stderr)
        _fail(f"{label} 失败（exit {proc.returncode}）")
    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)


def main() -> int:
    npm = shutil.which("npm") or "npm"
    _check_package_json()
    _check_ci()
    _run(
        [npm, "--prefix", "src/ui", "run", "build"],
        label="npm --prefix src/ui run build",
        timeout=300,
    )
    dist_index = REPO / "src" / "ui" / "dist" / "index.html"
    if not dist_index.is_file():
        _fail(f"build 后缺少 {dist_index}")
    print("build OK: src/ui/dist/index.html exists")
    _run(
        [npm, "--prefix", "src/ui", "test", "--", "src/__tests__/ticket_48a.test.tsx"],
        label="npm --prefix src/ui test -- src/__tests__/ticket_48a.test.tsx",
        timeout=300,
    )
    print(
        "OK #48a ui foundation: locked test stack, CI Test UI step, build dist/index.html, "
        "ticket_48a.test.tsx passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
