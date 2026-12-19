#!/usr/bin/env python3
"""#48b 页面服务读取白名单与控制校验模块验证（D-098 独立编写，仅标准库）。

覆盖：
1. 模块拆分：``src/ui/server/control.ts`` 存在且导出 ``validateControl``；
   ``src/ui/server/index.ts`` 从 ``./control`` 导入 ``validateControl``，且不再内联定义；
2. ``uv run pytest -q tests/e2e/ui`` 全部通过（新增白名单/控制命令 E2E 与旧页面服务 E2E）。

未实现 #48b 时本脚本应在第 1 步报告缺失模块，并因新增白名单断言失败；
不访问外网、不修改任何受版本控制的文件。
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

CONTROL_TS = REPO / "src" / "ui" / "server" / "control.ts"
INDEX_TS = REPO / "src" / "ui" / "server" / "index.ts"

EXPORT_VALIDATE_CONTROL = (
    re.compile(r"\bexport\s+(?:async\s+)?function\s+validateControl\b"),
    re.compile(r"\bexport\s+(?:const|let|var)\s+validateControl\b"),
    re.compile(r"\bexport\s*\{[^}]*\bvalidateControl\b[^}]*\}", re.DOTALL),
)
IMPORT_FROM_CONTROL = re.compile(
    r"""\bimport\b[^;]*?\bfrom\s*["']\./control(?:\.ts|\.js)?["']""", re.DOTALL
)
INLINE_DEFINITION = (
    re.compile(r"\bfunction\s+validateControl\b"),
    re.compile(r"\b(?:const|let|var)\s+validateControl\s*="),
)


def _check_module_split() -> list[str]:
    errors: list[str] = []
    if not CONTROL_TS.is_file():
        errors.append(f"缺少独立控制校验模块 {CONTROL_TS}")
    else:
        control_text = CONTROL_TS.read_text(encoding="utf-8")
        if not any(pattern.search(control_text) for pattern in EXPORT_VALIDATE_CONTROL):
            errors.append(f"{CONTROL_TS} 必须导出 validateControl")
    if not INDEX_TS.is_file():
        errors.append(f"缺少 {INDEX_TS}")
        return errors
    index_text = INDEX_TS.read_text(encoding="utf-8")
    if any(pattern.search(index_text) for pattern in INLINE_DEFINITION):
        errors.append(f"{INDEX_TS} 仍内联定义 validateControl，未抽到独立模块")
    import_match = IMPORT_FROM_CONTROL.search(index_text)
    if import_match is None:
        errors.append(f"{INDEX_TS} 未从 ./control 导入校验模块")
    elif "validateControl" not in import_match.group(0) and not re.search(
        r"\.\s*validateControl\b", index_text
    ):
        errors.append(f"{INDEX_TS} 未从 ./control 使用 validateControl")
    if not errors:
        print("module split OK: control.ts exports validateControl; index.ts imports ./control")
    return errors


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
        print(f"FAIL #48b {label} 无法启动：{error}", file=sys.stderr)
        return 127
    except subprocess.TimeoutExpired as error:
        out = error.stdout or ""
        err = error.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        print(out, end="")
        print(err, end="", file=sys.stderr)
        print(f"FAIL #48b {label} 超时（{timeout}s）", file=sys.stderr)
        return 124
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr, flush=True)
    if proc.returncode != 0:
        print(f"FAIL #48b {label} 失败（exit {proc.returncode}）", file=sys.stderr)
    return proc.returncode


def _ensure_ui_dist() -> int:
    dist_index = REPO / "src" / "ui" / "dist" / "index.html"
    if dist_index.is_file():
        return 0
    npm = shutil.which("npm") or "npm"
    if not (REPO / "src" / "ui" / "node_modules").is_dir():
        code = _run(
            [npm, "--prefix", "src/ui", "ci"],
            label="npm --prefix src/ui ci",
            timeout=600,
        )
        if code != 0:
            return code
    code = _run(
        [npm, "--prefix", "src/ui", "run", "build"],
        label="npm --prefix src/ui run build",
        timeout=300,
    )
    if code != 0:
        return code
    if not dist_index.is_file():
        print(f"FAIL #48b build 后缺少 {dist_index}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    module_errors = _check_module_split()
    for error in module_errors:
        print(f"FAIL #48b {error}", file=sys.stderr)
    dist_code = _ensure_ui_dist()
    uv = shutil.which("uv") or "uv"
    pytest_code = _run(
        [uv, "run", "pytest", "-q", "tests/e2e/ui"],
        label="uv run pytest -q tests/e2e/ui",
        timeout=600,
    )
    if pytest_code != 0:
        print(
            f"FAIL #48b uv run pytest -q tests/e2e/ui failed (exit {pytest_code})",
            file=sys.stderr,
        )
    if module_errors or dist_code != 0 or pytest_code != 0:
        print("FAIL #48b verify failed", file=sys.stderr)
        return 1
    print(
        "OK #48b page server whitelist: control.ts split, "
        "tests/e2e/ui passed (whitelist + control compatibility + existing server tests)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
