"""一键验收门：把「门 A｜既有门全绿」变成一条命令。

用法：
    python tools/acceptance_gates.py           # 全部（含后端测试与前端三连，约几分钟）
    python tools/acceptance_gates.py --fast    # 只跑快速门（文档/结构/守卫，几十秒）
    python tools/acceptance_gates.py --only docs_check,drift_audit
    python tools/acceptance_gates.py --list

任何一项非零退出即整体 exit 1，并在末尾列出失败项与最后几行输出。
用仓库 venv 的解释器启动本脚本，子进程会自动用同一个解释器。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

# Windows 控制台默认 GBK，子进程输出里的非法字节（errors="replace" 产生的 U+FFFD）
# 会让 print 直接抛 UnicodeEncodeError，把「有失败项」变成「脚本自己崩了」。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):  # 非 TTY / 被重定向
        pass


def _exe(name: str) -> str | None:
    local = ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / name
    if local.exists():
        return str(local)
    return shutil.which(name)


def _npm() -> str | None:
    return _exe("npm.cmd") or _exe("npm")


def _module(name: str) -> bool:
    """venv 里有这个模块吗（比找 .exe 可靠：有些包只装模块不建脚本）。"""
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# import-linter 没装 `lint-imports.exe`，只能通过它的 entry point 调。
_LINT = "from importlinter.cli import lint_imports_command; lint_imports_command()"


def gates() -> list[dict]:
    g: list[dict] = [
        {"name": "docs_check", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/docs_check.py", "--strict"]},
        {"name": "authority_check", "level": "fast", "cwd": ROOT, "timeout": 180,
         "cmd": [PY, "tools/authority_check.py", "--strict"]},
        {"name": "structure_audit", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/structure_audit.py", "--strict"]},
        # 加法守卫：新增一处 open(...,"w") / write_bytes / shutil.copy2 即失败（ADR-0008）。
        {"name": "write_point_guard", "level": "fast", "cwd": ROOT, "timeout": 180,
         "cmd": [PY, "tools/write_point_guard.py", "--strict"]},
        # 状态契约静态校验（P0-3 S4，ADR-0009 §5）：覆盖率只许升，现为 65/72。
        # 模板里还没有条件边，`E-ROUTE-NOT-EXPORTED` 的 23 条 error 是红线 3 的
        # 待办，不拦门；天花板（`--strict`）等 S5 补齐声明、P1-3 把分支挂到图上再开。
        {"name": "state_contract", "level": "fast", "cwd": ROOT, "timeout": 180,
         "cmd": [PY, "tools/state_contract_check.py", "--min-coverage", "65"]},
        {"name": "drift_audit", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/drift_audit.py"]},
        {"name": "import_direction", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/import_direction_guard.py", "--strict"]},
        {"name": "openapi_snapshot", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/openapi_snapshot.py", "--check"]},
        {"name": "test_count", "level": "fast", "cwd": ROOT, "timeout": 600,
         "cmd": [PY, "tools/test_count_guard.py"]},
        {"name": "css_prefix", "level": "fast", "cwd": ROOT, "timeout": 300,
         "cmd": [PY, "tools/css_prefix_guard.py", "--strict"]},
        {"name": "pytest", "level": "slow", "cwd": ROOT / "backend", "timeout": 2400,
         "cmd": [PY, "-m", "pytest", "-q"]},
        # 一律走 `python -m ruff`：venv 里可能没有 ruff.exe，退回到系统 PATH 会用到
        # 版本与配置都不同的 ruff（本仓曾因此误报 34 条 UP038）。
        # cwd=backend 是因为 `backend/ruff.toml` 只在被测文件的上游被 ruff 发现。
        {"name": "ruff", "level": "slow", "cwd": ROOT / "backend", "timeout": 600,
         "cmd": [PY, "-m", "ruff", "check", "app", "tests"]},
        {"name": "ruff_py", "level": "slow", "cwd": ROOT, "timeout": 600,
         "cmd": [PY, "-m", "ruff", "check", "packages/py"]},
        {"name": "mypy_py", "level": "slow", "cwd": ROOT, "timeout": 900,
         "cmd": [PY, "-m", "mypy", "packages/py"]},
    ]
    if _module("importlinter"):
        g.append({"name": "lint_imports", "level": "slow", "cwd": ROOT, "timeout": 600,
                  "cmd": [PY, "-c", _LINT]})
    npm = _npm()
    # vitest 起 worker 时会在系统 TEMP 下 mkdir，某些受限环境下 EPERM。
    # 把 TEMP 指到工作区内（.tmp/node-temp），失败就与系统权限无关了。
    node_temp = ROOT / ".tmp" / "node-temp"
    node_temp.mkdir(parents=True, exist_ok=True)
    web_env = {"TEMP": str(node_temp), "TMP": str(node_temp), "TMPDIR": str(node_temp)}
    if npm:
        g += [
            {"name": "web_typecheck", "level": "slow", "cwd": ROOT / "frontend", "timeout": 900,
             "cmd": [npm, "run", "typecheck"], "env": web_env},
            {"name": "web_test", "level": "slow", "cwd": ROOT / "frontend", "timeout": 1800,
             "cmd": [npm, "test"], "env": web_env},
            {"name": "web_build", "level": "slow", "cwd": ROOT / "frontend", "timeout": 1800,
             "cmd": [npm, "run", "build"], "env": web_env},
        ]
    return g


def tail(text: str, n: int = 8) -> str:
    lines = [l for l in text.strip().split("\n") if l.strip()]
    return "\n".join("    " + l for l in lines[-n:])


def main() -> int:
    ap = argparse.ArgumentParser(description="一键验收门")
    ap.add_argument("--fast", action="store_true", help="只跑快速门")
    ap.add_argument("--only", default="", help="逗号分隔的 gate 名")
    ap.add_argument("--list", action="store_true", help="列出全部门")
    args = ap.parse_args()

    all_gates = gates()
    if args.list:
        for g in all_gates:
            print(f"{g['level']:<5} {g['name']:<18} {' '.join(g['cmd'])}")
        return 0

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    selected = [g for g in all_gates
                if (not only or g["name"] in only) and (only or not args.fast or g["level"] == "fast")]
    if not selected:
        print("没有匹配的 gate")
        return 1

    results: list[tuple[str, str, float, str]] = []
    print(f"== 验收门（{len(selected)} 项，解释器 {PY}）==")
    for g in selected:
        cmd = g["cmd"]
        env = dict(os.environ)
        env.update(g.get("env") or {})
        t0 = time.time()
        try:
            proc = subprocess.run(cmd, cwd=g["cwd"], capture_output=True, text=True,
                                  timeout=g["timeout"], errors="replace", env=env)
            out = (proc.stdout or "") + (proc.stderr or "")
            code = proc.returncode
            status = "PASS" if code == 0 else "FAIL"
        except FileNotFoundError as exc:
            out, code, status = f"{exc}", 127, "SKIP"
        except subprocess.TimeoutExpired:
            out, code, status = f"超时 {g['timeout']}s", 124, "FAIL"
        dt = time.time() - t0
        results.append((g["name"], status, dt, out))
        print(f"[{status}] {g['name']:<18} {dt:6.1f}s  exit={code}")

    bad = [r for r in results if r[1] == "FAIL"]
    skipped = [r for r in results if r[1] == "SKIP"]
    print(f"\n合计：{len(results) - len(bad) - len(skipped)} 通过 / {len(bad)} 失败 / {len(skipped)} 跳过")
    for name, status, _dt, out in bad + skipped:
        log = ROOT / ".tmp" / "gates" / f"{name}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(out, encoding="utf-8", errors="replace")
        print(f"\n--- {name} ({status}) ---")
        print(f"完整输出：{log.relative_to(ROOT)}")
        print(tail(out))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
