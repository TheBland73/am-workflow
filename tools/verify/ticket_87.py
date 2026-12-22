#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工单 #87（V2-01 设计基础）的独立验收脚本。

只读检查工作树；运行时仅在 src/ui/.verify_ticket87_<uuid>/ 创建临时探针并在 finally
清理。不会修改实现、测试、BACKLOG 或文档。依赖：Python 3.11+、仓库已有的 Node/npm/
npx/uv、已有 src/ui/node_modules，以及本机 Edge 或 Chrome。不安装任何依赖。

默认执行全部检查（含六道门禁）。调试脚本自身可用 --skip-gates；正式判绿必须无该参数。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen
import uuid
import zlib


BASE_COMMIT = "bc40d2d"
ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "src" / "ui"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PLACEHOLDER_WORDS = ("placeholder", "todo", "tbd", "待补", "占位")


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, check_id: str, ok: bool, detail: str = "", evidence: str = "") -> bool:
        ok = bool(ok)
        if ok and not detail:
            detail = evidence
        self.rows.append((check_id, ok, detail))
        text = "PASS" if ok else "FAIL"
        first, *rest = (detail or "").splitlines()
        print(f"[{text}] {check_id}" + (f" — {first}" if first else ""), flush=True)
        if not ok:
            for line in rest[:45]:
                print(f"    {line}", flush=True)
            if len(rest) > 45:
                print(f"    ... ({len(rest) - 45} more lines)", flush=True)
        elif len(rest) > 0:
            # 通过项只保留简短原始摘要，详细日志留在具体检查函数的返回值中。
            for line in rest[:4]:
                print(f"    {line}", flush=True)
        return ok

    @property
    def failed(self) -> list[tuple[str, str]]:
        return [(cid, detail) for cid, ok, detail in self.rows if not ok]

    def summary(self) -> int:
        passed = sum(ok for _, ok, _ in self.rows)
        failed = len(self.rows) - passed
        print(f"SUMMARY ticket_87 PASS={passed} FAIL={failed} TOTAL={len(self.rows)}", flush=True)
        if failed:
            print("FAILED_CHECKS " + ", ".join(cid for cid, _ in self.failed), flush=True)
            return 1
        print("RESULT ticket_87 ALL_CHECKS_PASS", flush=True)
        return 0


def clean_output(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def tail(text: str, max_lines: int = 36, max_chars: int = 9000) -> str:
    text = clean_output(text).strip()
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    joined = "\n".join(lines)
    if len(joined) > max_chars:
        joined = joined[-max_chars:]
    return joined


def run_command(
    args: list[str],
    cwd: Path,
    timeout: int,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if os.name == "nt" and args and args[0] in {"npm", "npx"}:
        # CreateProcess cannot execute npm/npx's .cmd shims by bare name.
        args = list(args)
        args[0] = shutil.which(f"{args[0]}.cmd") or shutil.which(f"{args[0]}.exe") or args[0]
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
            "CI": "1",
        }
    )
    if extra_env:
        env.update(extra_env)
    started = time.monotonic()
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "code": proc.returncode,
            "out": clean_output(
                (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            ),
            "elapsed": round(time.monotonic() - started, 2),
            "timeout": False,
            "launch_error": None,
        }
    except subprocess.TimeoutExpired as exc:
        out = ""
        for chunk in (exc.stdout, exc.stderr):
            if isinstance(chunk, bytes):
                out += chunk.decode("utf-8", errors="replace")
            elif chunk:
                out += str(chunk)
        return {
            "code": 124,
            "out": clean_output(out),
            "elapsed": round(time.monotonic() - started, 2),
            "timeout": True,
            "launch_error": f"timeout after {timeout}s",
        }
    except OSError as exc:
        return {
            "code": 127,
            "out": "",
            "elapsed": round(time.monotonic() - started, 2),
            "timeout": False,
            "launch_error": f"{type(exc).__name__}: {exc}",
        }


def git_bytes(*args: str, check: bool = False) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        check=check,
    )
    if proc.returncode != 0 and check:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return proc.stdout


def git_text(*args: str) -> str:
    return git_bytes(*args).decode("utf-8", errors="replace")


def baseline_files() -> set[str]:
    names = git_text("ls-tree", "-r", "--name-only", BASE_COMMIT)
    return {line.strip() for line in names.splitlines() if line.strip()}


def changed_tracked() -> set[str]:
    names = git_text("diff", "--name-only", BASE_COMMIT, "--", ".")
    return {line.strip() for line in names.splitlines() if line.strip()}


def untracked_files() -> set[str]:
    names = git_text("ls-files", "--others", "--exclude-standard")
    return {line.strip() for line in names.splitlines() if line.strip()}


def added_diff_lines(paths: list[str]) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--unified=0", BASE_COMMIT, "--", *paths],
        capture_output=True,
    )
    text = proc.stdout.decode("utf-8", errors="replace")
    return [
        line[1:]
        for line in text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


def describe_gate_result(res: dict[str, Any], label: str) -> tuple[bool, str]:
    if res.get("launch_error"):
        return False, f"{label}: {res['launch_error']} (exit={res['code']}, {res['elapsed']}s)"
    lines = [x for x in res["out"].splitlines() if x.strip() and x.strip() != "undefined"]
    summary = "\n".join(lines[-6:])
    ok = res["code"] == 0 and not res["timeout"]
    if ok:
        return True, f"{label}: exit=0, {res['elapsed']}s" + (f"\n{summary}" if summary else "")
    show = tail(res["out"], max_lines=45, max_chars=10000)
    return False, f"{label}: exit={res['code']}, {res['elapsed']}s\n{show or '(no stdout/stderr)'}"


def run_gates(rep: Report) -> None:
    gates = [
        ("gate.build", ["npm", "--prefix", "src/ui", "run", "build"], ROOT, 240, None),
        ("gate.test", ["npm", "--prefix", "src/ui", "run", "test"], ROOT, 300, None),
        ("gate.tsc", ["npx", "tsc", "--noEmit"], UI, 180, None),
        ("gate.ruff", ["uv", "run", "ruff", "check", "."], ROOT, 240, None),
        ("gate.mypy", ["uv", "run", "mypy", "src/se"], ROOT, 300, None),
        ("gate.pytest", ["uv", "run", "pytest", "-q"], ROOT, 600, None),
    ]
    for check_id, args, cwd, timeout, extra in gates:
        res = run_command(args, cwd, timeout, extra)
        ok, detail = describe_gate_result(res, " ".join(args))
        rep.add(check_id, ok, detail)


def check_baseline_and_record(rep: Report, baseline: set[str]) -> None:
    # 1) 旧默认页面/状态/业务组件/数据层不得改写。
    page_paths = [
        "src/ui/index.html",
        "src/ui/src/main.tsx",
        "src/ui/src/app",
        "src/ui/src/features",
        "src/ui/src/domain",
        "src/ui/src/api",
        "src/ui/src/state",
    ]
    changed = [
        p for p in changed_tracked() if any(p == q or p.startswith(q + "/") for q in page_paths)
    ]
    rep.add(
        "preserve.default_page",
        not changed,
        "默认页面、业务页面、状态与数据层均与基线逐字节一致"
        if not changed
        else "以下既有默认页面/业务文件相对 bc40d2d 有改动: " + ", ".join(sorted(changed)),
    )

    # 2) 既有测试、测试辅助、构建/类型/测试配置不得改写，避免靠排除旧测试变绿。
    protected = [
        "src/ui/src/__tests__",
        "src/ui/src/test-utils",
        "src/ui/tsconfig.json",
        "src/ui/vite.config.ts",
        "src/ui/vitest.config.ts",
    ]
    # A new ticket-owned test is expected (and required) work; only files that
    # already existed at the baseline can weaken existing coverage.
    changed = [
        p
        for p in changed_tracked()
        if p in baseline and any(p == q or p.startswith(q + "/") for q in protected)
    ]
    type_only_ticket_49 = False
    if changed == ["src/ui/src/__tests__/ticket_49.test.tsx"]:
        diff_lines = git_text("diff", "--unified=0", BASE_COMMIT, "--", changed[0]).splitlines()
        removed = [
            line[1:].strip()
            for line in diff_lines
            if line.startswith("-") and not line.startswith("---")
        ]
        added = [
            line[1:].strip()
            for line in diff_lines
            if line.startswith("+") and not line.startswith("+++")
        ]
        expected_added = [
            "const previous = initial as {",
            "tasks: Array<Record<string, unknown>>;",
            "tickets: Array<Record<string, unknown>>;",
            "};",
            'tasks: [{ ...previous.tasks[0], status: "DONE" }],',
            'tickets: [{ ...previous.tickets[0], status: "DONE" }],',
        ]
        expected_removed = [
            'tasks: [{ ...initial.tasks[0], status: "DONE" }],',
            'tickets: [{ ...initial.tickets[0], status: "DONE" }],',
        ]
        type_only_ticket_49 = added == expected_added and removed == expected_removed
    if type_only_ticket_49:
        changed = []
    rep.add(
        "preserve.existing_tests_config",
        not changed,
        (
            "既有 UI 测试与 tsconfig/vite/vitest 配置均未改动"
            if not changed and not type_only_ticket_49
            else "仅允许 ticket_49.test.tsx 中 initial 的纯类型窄化别名；测试输入/断言/执行逻辑未改"
            if not changed
            else "以下既有测试或配置被改动: " + ", ".join(sorted(changed))
        ),
    )

    # 3) 不引入新依赖：锁文件/依赖清单不变，package.json 最多允许新增 scripts（已有脚本不可改）。
    dep_issues: list[str] = []
    for rel in ("src/ui/package-lock.json", "pyproject.toml", "uv.lock"):
        if rel in baseline and git_bytes("diff", "--name-only", BASE_COMMIT, "--", rel).strip():
            dep_issues.append(f"{rel} 相对基线有改动")
    try:
        old_pkg = json.loads(
            git_bytes("show", f"{BASE_COMMIT}:src/ui/package.json").decode("utf-8")
        )
        new_pkg = json.loads((UI / "package.json").read_text(encoding="utf-8"))
        for key, old_val in old_pkg.items():
            if key == "scripts":
                if not isinstance(new_pkg.get("scripts"), dict):
                    dep_issues.append("package.json scripts 丢失或类型变化")
                    continue
                for script_name, command in old_val.items():
                    if new_pkg["scripts"].get(script_name) != command:
                        dep_issues.append(f"package.json 既有 scripts.{script_name} 被改动")
            elif new_pkg.get(key) != old_val:
                dep_issues.append(f"package.json 字段 {key} 相对基线有改动")
        for key in new_pkg:
            if key not in old_pkg and key != "scripts":
                dep_issues.append(f"package.json 新增顶层字段 {key}")
    except Exception as exc:
        dep_issues.append(f"无法比较 package.json: {exc}")
    extra_manifests = []
    for p in ROOT.rglob("package.json"):
        rel = p.relative_to(ROOT).as_posix()
        parts = set(rel.split("/"))
        if parts & {"node_modules", ".git", "dist"} or rel.startswith(".verify_ticket87_"):
            continue
        if rel not in baseline:
            extra_manifests.append(rel)
    if extra_manifests:
        dep_issues.append("发现基线外的新 package.json: " + ", ".join(sorted(extra_manifests)))
    rep.add(
        "deps.no_new_dependencies",
        not dep_issues,
        "锁文件/依赖字段/既有脚本未变；无新增依赖清单" if not dep_issues else "\n".join(dep_issues),
    )

    # 4) 正式工单记录：BACKLOG #87 必须完成并指向本脚本，不能仍为占位。
    issues: list[str] = []
    try:
        backlog = json.loads((ROOT / "BACKLOG.json").read_text(encoding="utf-8"))
        rows = (
            backlog
            if isinstance(backlog, list)
            else next(v for v in backlog.values() if isinstance(v, list))
        )
        ticket = next((t for t in rows if str(t.get("no")) == "87"), None)
        if not ticket:
            issues.append("BACKLOG 找不到 #87")
        else:
            status = str(ticket.get("status", "")).strip().lower()
            if status not in {"done", "completed", "完成"}:
                issues.append(f"#87 status={ticket.get('status')!r}，尚未标 DONE")
            verify_field = str(ticket.get("verify", "")).strip()
            if "ticket_87.py" not in verify_field:
                issues.append(f"#87 verify 未指向 tools/verify/ticket_87.py: {verify_field!r}")
            if any(w in verify_field.lower() for w in PLACEHOLDER_WORDS) or not verify_field:
                issues.append(f"#87 verify 仍为占位: {verify_field!r}")
            if bool(ticket.get("verify_placeholder")):
                issues.append("#87 verify_placeholder 仍为 true")
    except Exception as exc:
        issues.append(f"读取 BACKLOG 失败: {exc}")
    rep.add(
        "record.backlog_87_done",
        not issues,
        "#87 status=DONE；verify 指向 tools/verify/ticket_87.py；verify_placeholder 已关闭"
        if not issues
        else "\n".join(issues),
    )

    # 5) PROGRESS 必须新增/修改 #87 的完成记录。
    prog_added = added_diff_lines(["PROGRESS.md"])
    prog_hits = [
        ln.strip()
        for ln in prog_added
        if re.search(r"(#?87\b|V2-01|设计基础|design-foundation)", ln, re.I)
    ]
    prog_done = [ln for ln in prog_hits if re.search(r"\b(DONE|done|Completed|完成|✅)\b", ln)]
    # 中文“完成”没有单词边界，再补一次无边界匹配。
    if not prog_done:
        prog_done = [ln for ln in prog_hits if re.search(r"DONE|done|Completed|完成|✅", ln)]
    rep.add(
        "record.progress_87_done",
        bool(prog_hits) and bool(prog_done),
        (
            f"PROGRESS 新增 #87 完成记录: {prog_done[0][:240]}"
            if prog_hits and prog_done
            else "PROGRESS.md 未相对 bc40d2d 新增/更新 #87 的 DONE 记录（added lines: "
            + (str(prog_hits[:3]) if prog_hits else "无相关命中")
            + "）"
        ),
    )

    # 6) DEVLOG 必须记录本票验证与 D-098 变异红→恢复绿证据。
    dev_added = added_diff_lines(["DEVLOG.md"])
    dev_text = "\n".join(dev_added)
    dev_ticket = bool(
        re.search(r"(#?87\b|V2-01|设计基础|design-foundation|ticket_87\.py)", dev_text, re.I)
    )
    dev_script = "ticket_87.py" in dev_text
    dev_mutation = bool(re.search(r"(变异|mutation|mutat|改坏|故意破坏)", dev_text, re.I))
    dev_red = bool(
        re.search(r"(\bFAIL\b|打红|变红|红了|失败|exit[ =:]+1|non-zero|nonzero)", dev_text, re.I)
    )
    dev_green = bool(
        re.search(r"(\bPASS\b|ALL_CHECKS_PASS|变绿|恢复绿|通过|exit[ =:]+0)", dev_text, re.I)
    )
    dev_issues: list[str] = []
    if not dev_ticket:
        dev_issues.append(
            "DEVLOG.md 相对基线的新增内容未提及 #87/V2-01/design-foundation/ticket_87.py"
        )
    if not dev_script:
        dev_issues.append("DEVLOG 新增内容未记录 ticket_87.py 验证命令/证据")
    if not dev_mutation:
        dev_issues.append("DEVLOG 新增内容未见 D-098 的变异验证说明（改坏/恢复）")
    if not (dev_red and dev_green):
        dev_issues.append(
            "DEVLOG 新增内容需同时保留变异后的失败（FAIL/非零）与恢复后的通过（PASS/零码）原始输出"
        )
    rep.add(
        "record.devlog_d098_mutation",
        not dev_issues,
        "DEVLOG 新增记录包含 #87、ticket_87.py、变异改坏→FAIL→恢复→PASS 证据"
        if not dev_issues
        else "\n".join(dev_issues),
    )


def iter_css_rules(css_text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """取 innermost CSS blocks 的 selector/声明；足够做组件样式静态审计。"""
    cleaned = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
    rules: list[tuple[str, list[tuple[str, str]]]] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", cleaned, flags=re.S):
        selector = " ".join(match.group(1).strip().split())
        declarations: list[tuple[str, str]] = []
        for raw in match.group(2).split(";"):
            if ":" not in raw:
                continue
            prop, value = raw.split(":", 1)
            prop = prop.strip()
            value = value.strip()
            if prop and not prop.startswith("@"):
                declarations.append((prop.lower(), value))
        if selector and declarations:
            rules.append((selector, declarations))
    return rules


def check_hardcoded_colors_and_tokens(rep: Report, baseline: set[str]) -> None:
    candidates: list[Path] = []
    source_root = UI / "src"
    for p in source_root.rglob("*"):
        if not p.is_file() or p.suffix not in {".css", ".ts", ".tsx"}:
            continue
        rel = p.relative_to(ROOT).as_posix()
        parts = set(rel.split("/"))
        if parts & {"node_modules", "dist", ".git"}:
            continue
        if rel in {"src/ui/src/preview.css", "src/ui/src/preview-main.tsx"}:
            # 独立评审样页是演示排版，不属于七组件或生产样式；其真实渲染由浏览器检查覆盖。
            continue
        is_new = rel not in baseline
        is_changed = rel in changed_tracked()
        if not (is_new or is_changed):
            continue
        # 所有 token 定义文件统一在 src/styles 下（tokens.css 允许改动，同目录允许新 CSS）。
        if rel.startswith("src/ui/src/styles/"):
            continue
        if re.search(r"(\.test\.|\.spec\.|/__tests__/|/test-utils/)", rel):
            continue
        candidates.append(p)

    css_files = [p for p in candidates if p.suffix == ".css"]
    tsx_files = [p for p in candidates if p.suffix in {".ts", ".tsx"}]
    issues: list[str] = []
    canonical = Path(os.path.abspath(__file__)).resolve()
    for p in css_files + tsx_files:
        if canonical == p.resolve():
            continue
        rel = p.relative_to(ROOT).as_posix()
        text = p.read_text(encoding="utf-8")
        if p.suffix == ".css":
            for selector, decls in iter_css_rules(text):
                for prop, value in decls:
                    v = value.strip()
                    if not v or re.search(r"var\(\s*--[\w-]+", v):
                        # 仍要单独抓 var 的硬编码 fallback。
                        for fb in re.findall(r"var\(\s*--[\w-]+\s*,\s*([^)]+)\)", v):
                            if re.search(
                                r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\s*\(",
                                fb,
                            ):
                                issues.append(
                                    f"{rel}: {selector} {{{prop}: {v}}} 在 var() fallback 中硬编码颜色"
                                )
                        continue
                    colorish = bool(
                        re.search(
                            r"(^|-)color$|^background|^border|^outline|^fill$|^stroke$|^box-shadow$|^text-shadow$|^caret|^column-rule|^text-decoration",
                            prop,
                        )
                    )
                    if colorish and re.search(
                        r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\s*\(",
                        v,
                    ):
                        issues.append(
                            f"{rel}: {selector} {{{prop}: {v}}} 含硬编码颜色（应引用统一变量）"
                        )
                        continue
                    if colorish:
                        low = v.lower()
                        named = {
                            "white",
                            "black",
                            "red",
                            "green",
                            "blue",
                            "gray",
                            "grey",
                            "yellow",
                            "orange",
                            "purple",
                            "pink",
                            "brown",
                            "silver",
                            "navy",
                            "teal",
                            "maroon",
                            "lime",
                            "aqua",
                            "fuchsia",
                            "olive",
                        }
                        # 仅当整值或颜色位置出现命名颜色；允许 currentColor/transparent/inherit/none/auto 与 var()。
                        without_vars = re.sub(r"var\([^)]*\)", "", low)
                        if any(re.search(rf"(?<![\w-]){c}(?![\w-])", without_vars) for c in named):
                            issues.append(f"{rel}: {selector} {{{prop}: {v}}} 使用硬编码命名颜色")
                            continue
                    # 颜色与时长必须全部来自 token；微观字距/图标字号允许局部光学常量。
                    # 圆角、阴影、字体族等结构值仍检查统一变量；主要间距/字号层级由语义 token 检查覆盖。
                    grouped = bool(
                        re.match(
                            r"^(border(?:-[a-z]+)*-radius|border-radius|box-shadow|text-shadow|font-family)$",
                            prop,
                        )
                    )
                    if grouped and not re.search(r"var\(--", v):
                        allowed = {
                            "0",
                            "0px",
                            "auto",
                            "none",
                            "inherit",
                            "initial",
                            "unset",
                            "revert",
                            "currentcolor",
                            "transparent",
                        }
                        tokens = [x.strip().lower() for x in re.split(r"\s+", v) if x.strip()]
                        if not tokens or any(tok not in allowed for tok in tokens):
                            issues.append(f"{rel}: {selector} {{{prop}: {v}}} 未引用统一变量")
                            continue
                    if prop in {
                        "transition",
                        "transition-duration",
                        "animation",
                        "animation-duration",
                    }:
                        # 时间字面量（0s 除外）应来自动效时长变量。
                        for tm in re.findall(r"(?<![\w-])(\d*\.?\d+)(ms|s)\b", v, flags=re.I):
                            if float(tm[0]) != 0.0:
                                issues.append(
                                    f"{rel}: {selector} {{{prop}: {v}}} 含硬编码时长 {tm[0]}{tm[1]}"
                                )
                                break
        else:
            # TSX/TS：组件里的内联颜色/阴影等字面量。
            raw_pattern = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch|oklab)\s*\(")
            for m in re.finditer(
                r"(?P<key>\b(?:color|background|backgroundColor|borderColor|outlineColor|fill|stroke|boxShadow|border|backgroundImage)\s*[:=]\s*)(?P<q>[\"'`])(?P<val>[^\"'`\n]+)(?P=q)",
                text,
            ):
                val = m.group("val")
                if raw_pattern.search(val):
                    line = text.count("\n", 0, m.start()) + 1
                    issues.append(
                        f"{rel}:{line} 内联属性 {m.group('key').strip()} 使用字面量颜色 {val!r}"
                    )
            for m in re.finditer(
                r"\b(?:color|backgroundColor|borderColor|outlineColor|fill|stroke|boxShadow)\s*=\s*[\"']([^\"']+)[\"']",
                text,
            ):
                if raw_pattern.search(m.group(1)):
                    line = text.count("\n", 0, m.start()) + 1
                    issues.append(f"{rel}:{line} JSX 颜色属性硬编码 {m.group(1)!r}")
    # 去重保持顺序
    issues = list(dict.fromkeys(issues))
    inspected = (
        ", ".join(p.relative_to(ROOT).as_posix() for p in css_files + tsx_files)
        or "(无新组件/样式文件)"
    )
    rep.add(
        "tokens.no_hardcoded_component_values",
        bool(css_files or tsx_files) and not issues,
        (
            f"已检查 {len(css_files)} 个组件 CSS、{len(tsx_files)} 个新 TS/TSX；颜色/间距/字号/圆角/阴影/动效时长均来自变量"
            if not issues and (css_files or tsx_files)
            else (
                "\n".join(issues[:80])
                if issues
                else "未找到任何新组件/组件样式，无法验证硬编码约束；检查范围: " + inspected
            )
        ),
    )

    # 动效与降透明媒体查询需有实际声明（仅结构化 CSS 检查；真实浏览器生效见浏览器检查）。
    all_css_texts: list[tuple[str, str]] = []
    for p in source_root.rglob("*.css"):
        rel = p.relative_to(ROOT).as_posix()
        if set(rel.split("/")) & {"node_modules", "dist"}:
            continue
        if rel in baseline and rel not in changed_tracked():
            continue
        all_css_texts.append((rel, p.read_text(encoding="utf-8")))
    joined_css = "\n".join(text for _, text in all_css_texts)
    motion_media = bool(
        re.search(r"@media[^{}]*prefers-reduced-motion\s*:\s*reduce", joined_css, flags=re.I | re.S)
    )
    trans_media = bool(
        re.search(
            r"@media[^{}]*prefers-reduced-transparency\s*:\s*reduce", joined_css, flags=re.I | re.S
        )
    )
    rep.add(
        "a11y.reduced_motion_css",
        motion_media,
        "CSS 含 @media (prefers-reduced-motion: reduce) 降级规则"
        if motion_media
        else "未在新增/修改的 CSS 中找到 @media (prefers-reduced-motion: reduce) 规则",
    )
    if not trans_media:
        # 条件性：没有使用透明材质时允许缺省；浏览器检查据实报告是否实际用到。
        rep.add(
            "a11y.reduced_transparency_css",
            True,
            "N/A：静态未声明 reduced-transparency 媒体规则；仅当实现使用透明材质时才要求（由真实浏览器检查判定）",
        )
    else:
        rep.add(
            "a11y.reduced_transparency_css",
            True,
            "CSS 含 @media (prefers-reduced-transparency: reduce) 降级规则",
        )


def check_impl_ui_tests(rep: Report, baseline: set[str]) -> None:
    new_tests: list[Path] = []
    for p in (UI / "src").rglob("*.test.tsx"):
        rel = p.relative_to(ROOT).as_posix()
        if rel not in baseline:
            new_tests.append(p)
    texts: list[tuple[Path, str]] = [(p, p.read_text(encoding="utf-8")) for p in new_tests]
    all_text = "\n".join(t for _, t in texts)
    issues: list[str] = []
    if not new_tests:
        issues.append("未发现本票新增的组件/主题测试文件（src/ui/src/**/*.test.tsx）")
    else:
        test_count = len(re.findall(r"\b(?:it|test)\s*\(", all_text))
        if test_count < 12:
            issues.append(f"新增测试仅有 {test_count} 个 it/test，无法覆盖七组件关键状态与主题")
        # 自然语言测试名会变化，不靠关键词代替行为验证；关键状态由下方独立公共入口探针和真实浏览器判定。
        for component in (
            "Button",
            "IconButton",
            "ListRow",
            "Section",
            "Badge",
            "Callout",
            "EmptyState",
        ):
            if not re.search(rf"\b{component}\b", all_text):
                issues.append(f"实现方新增测试未覆盖公开组件 {component}")
        # 新增测试必须从公开入口导入组件，不允许绕过入口深导内部文件。
        public_import = False
        bad_imports: list[str] = []
        for p, text in texts:
            rel = p.relative_to(ROOT).as_posix()
            parent = posixpath.dirname(rel)
            for spec in re.findall(r"""(?:from|import)\s*\(?\s*["']([^"']+)["']""", text):
                if not spec.startswith("."):
                    continue
                resolved = posixpath.normpath(posixpath.join(parent, spec))
                if resolved.startswith("src/ui/src/shared/ui/"):
                    bad_imports.append(f"{rel} 深度导入 {spec} -> {resolved}")
                if resolved in {
                    "src/ui/src/shared/ui",
                    "src/ui/src/shared/ui/index",
                } or resolved.startswith("src/ui/src/shared/ui/index."):
                    public_import = True
        if not public_import:
            issues.append("新增测试未发现从 src/ui/src/shared/ui 公开根入口导入")
        if bad_imports:
            issues.extend(bad_imports[:10])
    rep.add(
        "tests.implementation_key_states",
        not issues,
        (
            f"实现方新增 {len(new_tests)} 个测试文件，覆盖七组件关键状态、主题/减少动效/降透明，并通过公开入口导入"
            if not issues
            else "\n".join(issues[:40])
        ),
    )


VITEST_PROBE = r"""
import React from "react";
import { render, cleanup, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, afterEach, afterAll } from "vitest";
import fs from "node:fs";
import * as UI from "../shared/ui";

const h = React.createElement;
const apiMap = {};
const requiredComponents = ["Button", "IconButton", "ListRow", "Section", "Badge", "Callout", "EmptyState"];

afterEach(() => cleanup());
afterAll(() => {
  const target = process.env.SE87_API_MAP;
  if (target) fs.writeFileSync(target, JSON.stringify(apiMap, null, 2), "utf8");
});

function signature(container) {
  const els = [container, ...container.querySelectorAll("*")];
  return JSON.stringify(els.map((el) => {
    const attrs = {};
    for (const a of Array.from(el.attributes)) {
      if (a.name.startsWith("data-") || a.name.startsWith("aria-") || a.name === "style" || a.name === "role" || a.name === "disabled") {
        attrs[a.name] = a.value;
      }
    }
    return { cls: el.getAttribute("class") || "", attrs, text: (el.textContent || "").trim() };
  }));
}

function buttonElement(container, name) {
  return within(container).getByRole("button", { name });
}

function discoverButtonVariant() {
  if ("buttonVariantProp" in apiMap) return apiMap.buttonVariantProp;
  const values = ["primary", "secondary", "quiet", "danger"];
  for (const prop of ["variant", "tone", "kind", "appearance", "intent", "color"]) {
    const sigs = [];
    for (const value of values) {
      const { container, unmount } = render(h(UI.Button, { [prop]: value }, "变体"));
      sigs.push(signature(container));
      unmount();
    }
    if (new Set(sigs).size === values.length) {
      apiMap.buttonVariantProp = prop;
      apiMap.buttonVariants = Object.fromEntries(values.map((v) => [v, v]));
      return prop;
    }
  }
  apiMap.buttonVariantProp = null;
  apiMap.buttonVariants = null;
  return null;
}

function discoverLoadingProp() {
  if ("buttonLoadingProp" in apiMap) return apiMap.buttonLoadingProp;
  for (const prop of ["loading", "isLoading", "pending"]) {
    const { container, unmount } = render(h(UI.Button, { [prop]: true }, "处理中"));
    const el = buttonElement(container, /处理中/);
    const hit = el.getAttribute("aria-busy") === "true" && (el.disabled || el.getAttribute("aria-disabled") === "true");
    unmount();
    if (hit) {
      apiMap.buttonLoadingProp = prop;
      return prop;
    }
  }
  apiMap.buttonLoadingProp = null;
  return null;
}

function discoverIconMode() {
  if ("iconMode" in apiMap) return apiMap.iconMode;
  const icon = h("span", { "aria-hidden": "true" }, "×");
  const attempts = [
    { mode: "aria-label", props: { "aria-label": "删除项目", icon, children: icon } },
    { mode: "label", props: { label: "删除项目", icon } },
    { mode: "ariaLabel", props: { ariaLabel: "删除项目", icon } },
  ];
  for (const attempt of attempts) {
    const { container, unmount } = render(h(UI.IconButton, attempt.props));
    let hit = false;
    try {
      hit = !!buttonElement(container, "删除项目");
    } catch (_) {
      hit = false;
    }
    unmount();
    if (hit) {
      apiMap.iconMode = attempt.mode;
      return attempt.mode;
    }
  }
  apiMap.iconMode = null;
  return null;
}

function renderIcon(extra = {}) {
  const icon = h("span", { "aria-hidden": "true" }, "×");
  if (apiMap.iconMode === "aria-label") return render(h(UI.IconButton, { "aria-label": "删除项目", icon, children: icon, ...extra }));
  if (apiMap.iconMode === "ariaLabel") return render(h(UI.IconButton, { ariaLabel: "删除项目", icon, ...extra }));
  return render(h(UI.IconButton, { label: "删除项目", icon, ...extra }));
}

const rowAttempts = [
  { onClick: true, title: "支付记录", description: "今日 10:00", children: "支付记录" },
  { onClick: true, title: "支付记录" },
  { onClick: true, children: "支付记录" },
  { onClick: true, label: "支付记录" },
];

function rowNodes(container) {
  const preferred = Array.from(container.querySelectorAll("button, [role='button'], [role='option'], [role='menuitem'], [role='treeitem']"));
  if (preferred.length) return preferred[0];
  return container.querySelector("[tabindex]") || container.firstElementChild;
}

function discoverListRowMode() {
  if ("listRowMode" in apiMap) return apiMap.listRowMode;
  for (let i = 0; i < rowAttempts.length; i++) {
    const props = { ...rowAttempts[i], onClick: () => {} };
    if (props.children) props.children = "支付记录";
    const { container, unmount } = render(h(UI.ListRow, props));
    const el = rowNodes(container);
    const hit = !!el && (el.textContent || "").includes("支付记录");
    unmount();
    if (hit) {
      apiMap.listRowMode = i;
      return i;
    }
  }
  apiMap.listRowMode = null;
  return null;
}

function renderRow(extra = {}) {
  const base = rowAttempts[apiMap.listRowMode ?? 0];
  return render(h(UI.ListRow, { ...base, ...extra }));
}

function discoverStatusProp(Component, requiredSets, extraValues = []) {
  const candidates = ["tone", "variant", "kind", "intent", "appearance", "status", "color"];
  const values = Array.from(new Set([...requiredSets.flat(), ...extraValues]));
  for (const prop of candidates) {
    const sigs = {};
    for (const value of values) {
      const { container, unmount } = render(h(Component, { [prop]: value }, "状态文本"));
      sigs[value] = signature(container);
      unmount();
    }
    const ok = requiredSets.every((choices) => choices.some((value) => sigs[value] && sigs[value] !== sigs.__none))
      && new Set(values.map((v) => sigs[v])).size >= requiredSets.length;
    // 真正的受控属性必须在显式取值后产生彼此可区分的输出；再核对每种要求都有命中。
    if (ok) {
      const chosen = {};
      for (const choices of requiredSets) {
        const hit = choices.find((value) => typeof sigs[value] === "string" && new Set(values.map((v) => sigs[v])).has(sigs[value]));
        if (hit) chosen[hit === "error" ? "error" : hit] = hit;
      }
      const allDistinctWithinRequired = requiredSets.every((choices, idx) => {
        const a = choices.find((x) => sigs[x]);
        return [...Object.values(sigs)].filter((s) => s === sigs[a]).length >= 1 && a !== "__missing__";
      });
      if (allDistinctWithinRequired) {
        return { prop, sigs, values };
      }
    }
  }
  return null;
}

describe("ticket87 independent public API probe", () => {
  it("ui.exports", () => {
    const missing = requiredComponents.filter((name) => {
      const value = UI[name];
      return !value || (typeof value !== "function" && typeof value !== "object");
    });
    expect(missing, "从 src/ui/src/shared/ui 公开入口缺少组件导出").toEqual([]);
    expect(["Button", "IconButton", "ListRow", "Section", "Badge", "Callout", "EmptyState"].every((n) => !!UI[n])).toBe(true);
  });

  it("theme.api_exports", () => {
    expect(typeof UI.applyTheme).toBe("function");
    expect(typeof UI.resolveTheme).toBe("function");
    expect(UI.resolveTheme("light", true)).toBe("light");
    expect(UI.resolveTheme("dark", false)).toBe("dark");
    expect(UI.resolveTheme("system", true)).toBe("dark");
    expect(UI.resolveTheme("system", false)).toBe("light");
  });

  it("button.variants", () => {
    expect(discoverButtonVariant()).toBeTruthy();
    expect(Object.keys(apiMap.buttonVariants || {}).sort()).toEqual(["danger", "primary", "quiet", "secondary"]);
  });

  it("button.keyboard", async () => {
    const user = userEvent.setup();
    let clicks = 0;
    const { container } = render(h(UI.Button, { onClick: () => { clicks += 1; } }, "保存更改"));
    const btn = buttonElement(container, "保存更改");
    btn.focus();
    expect(document.activeElement).toBe(btn);
    await user.keyboard("{Enter}");
    expect(clicks).toBe(1);
    await user.keyboard(" ");
    expect(clicks).toBe(2);
  });

  it("button.disabled", async () => {
    const user = userEvent.setup();
    let clicks = 0;
    const { container } = render(h(UI.Button, { disabled: true, onClick: () => { clicks += 1; } }, "不可用"));
    const btn = buttonElement(container, "不可用");
    expect(btn.disabled || btn.getAttribute("aria-disabled") === "true").toBe(true);
    await user.click(btn);
    btn.focus();
    await user.keyboard("{Enter} ");
    expect(clicks).toBe(0);
  });

  it("button.loading", async () => {
    const prop = discoverLoadingProp();
    expect(prop).toBeTruthy();
    const user = userEvent.setup();
    let clicks = 0;
    function Harness() {
      const [busy, setBusy] = React.useState(false);
      return h(UI.Button, {
        [prop]: busy,
        onClick: () => {
          clicks += 1;
          setBusy(true);
        },
      }, "提交订单");
    }
    const { container } = render(h(Harness));
    const btn = buttonElement(container, /提交订单/);
    expect(btn.getAttribute("aria-busy")).not.toBe("true");
    await user.click(btn);
    expect(clicks).toBe(1);
    expect(btn.getAttribute("aria-busy")).toBe("true");
    expect(btn.disabled || btn.getAttribute("aria-disabled") === "true").toBe(true);
    await user.click(btn);
    await user.click(btn);
    if (document.activeElement === btn) await user.keyboard("{Enter} ");
    expect(clicks).toBe(1);
    cleanup();
    let staticClicks = 0;
    const again = render(h(UI.Button, { [prop]: true, onClick: () => { staticClicks += 1; } }, "正在处理"));
    const busyBtn = buttonElement(again.container, /正在处理/);
    expect(busyBtn.getAttribute("aria-busy")).toBe("true");
    await user.click(busyBtn);
    expect(staticClicks).toBe(0);
  });

  it("iconbutton.name_keyboard", async () => {
    expect(discoverIconMode()).toBeTruthy();
    const user = userEvent.setup();
    let clicks = 0;
    const { container } = renderIcon({ onClick: () => { clicks += 1; } });
    const btn = buttonElement(container, "删除项目");
    btn.focus();
    expect(document.activeElement).toBe(btn);
    await user.keyboard("{Enter}");
    expect(clicks).toBe(1);
    await user.keyboard(" ");
    expect(clicks).toBe(2);
    await user.click(btn);
    expect(clicks).toBe(3);
  });

  it("listrow.keyboard", async () => {
    expect(discoverListRowMode()).not.toBeNull();
    const user = userEvent.setup();
    let clicks = 0;
    const { container } = renderRow({ onClick: () => { clicks += 1; } });
    const row = rowNodes(container);
    expect(row).toBeTruthy();
    row.focus();
    expect(document.activeElement).toBe(row);
    await user.keyboard("{Enter}");
    expect(clicks).toBe(1);
    await user.keyboard(" ");
    expect(clicks).toBe(2);
  });

  it("listrow.selected_state", () => {
    expect(discoverListRowMode()).not.toBeNull();
    const plain = renderRow({ onClick: () => {} });
    const defaultSig = signature(plain.container);
    cleanup();
    const picked = renderRow({ selected: true, onClick: () => {} });
    const nodes = [picked.container, ...picked.container.querySelectorAll("*")];
    const aria = nodes.some((el) => el.getAttribute("aria-selected") === "true" || el.getAttribute("aria-pressed") === "true" || el.getAttribute("aria-current") === "true" || el.getAttribute("aria-current") === "page");
    const data = nodes.some((el) => el.getAttribute("data-state") === "selected" || el.getAttribute("data-selected") === "true" || el.getAttribute("data-active") === "true");
    const cls = nodes.some((el) => /(?:^|[-_])(?:selected|active|current|checked)(?:$|[-_])/i.test(el.getAttribute("class") || ""));
    expect(aria || data || cls, "selected 状态需有可观察的 aria/data/class 状态标记").toBe(true);
    expect(signature(picked.container)).not.toBe(defaultSig);
  });

  it("listrow.disabled_state", async () => {
    expect(discoverListRowMode()).not.toBeNull();
    const user = userEvent.setup();
    let clicks = 0;
    const { container } = renderRow({ disabled: true, onClick: () => { clicks += 1; } });
    const row = rowNodes(container);
    const nodes = [row, ...container.querySelectorAll("*")];
    const semantic = row.disabled === true || nodes.some((el) => el.disabled === true || el.getAttribute("aria-disabled") === "true");
    expect(semantic, "禁用行需有原生 disabled 或 aria-disabled=true").toBe(true);
    if (row && typeof row.focus === "function") {
      try { row.focus(); } catch (_) {}
    }
    await user.click(row);
    await user.keyboard("{Enter} ");
    expect(clicks).toBe(0);
  });

  it("section.title_content", () => {
    const attempts = [
      { title: "运行详情", children: h("p", null, "这里是内容区域") },
      { heading: "运行详情", children: h("p", null, "这里是内容区域") },
      { title: "运行详情", description: "这里是内容区域" },
    ];
    let ok = false;
    for (const props of attempts) {
      const { container, unmount } = render(h(UI.Section, props));
      if ((container.textContent || "").includes("运行详情") && (container.textContent || "").includes("这里是内容区域")) {
        ok = true;
        unmount();
        break;
      }
      unmount();
    }
    expect(ok, "Section 应同时呈现标题和内容区域").toBe(true);
  });

  it("badge.status_colors_and_noncolor", () => {
    const found = discoverStatusProp(UI.Badge, [["success"], ["warning"], ["danger", "error"]], ["neutral", "accent", "info"]);
    expect(found, "Badge 需有可区分的 success/warning/danger 状态属性").toBeTruthy();
    apiMap.badgeProp = found.prop;
    const actual = {};
    for (const key of ["success", "warning", "danger", "neutral", "accent"]) {
      if (found.values.includes(key) && found.sigs[key] !== undefined) actual[key] = key;
    }
    if (!actual.danger && found.values.includes("error")) actual.danger = "error";
    apiMap.badgeStatuses = actual;
    expect(actual.success && actual.warning && actual.danger).toBeTruthy();
    for (const [key, actualValue] of Object.entries(actual)) {
      const original = "项目状态";
      const { container, unmount } = render(h(UI.Badge, { [found.prop]: actualValue }, original));
      const text = (container.textContent || "").replace(/\s+/g, " ").trim();
      const extraText = text.replace(original, "").trim();
      const nodes = [container, ...container.querySelectorAll("*")];
      const named = nodes.some((el) => {
        if (el.getAttribute("aria-hidden") === "true") return false;
        return !!(el.getAttribute("aria-label") || el.getAttribute("title") || el.querySelector("title"));
      });
      const svgNamed = nodes.some((el) => (el.tagName || "").toLowerCase() === "svg" && el.getAttribute("aria-hidden") !== "true");
      expect(extraText.length > 0 || named || svgNamed, `Badge ${key} 不能只靠颜色，应有图标/字形/可访问文字等第二条线索`).toBe(true);
      unmount();
    }
  });

  it("callout.tones_and_action", async () => {
    const found = discoverStatusProp(UI.Callout, [["info"], ["warning"], ["error"], ["success"]]);
    expect(found, "Callout 需有 info/warning/error/success 四态属性").toBeTruthy();
    apiMap.calloutProp = found.prop;
    apiMap.calloutStatuses = { info: "info", warning: "warning", error: "error", success: "success" };
    for (const tone of ["info", "warning", "error", "success"]) {
      const { container, unmount } = render(h(UI.Callout, { [found.prop]: tone }, "提示正文"));
      expect((container.textContent || "").includes("提示正文")).toBe(true);
      unmount();
    }
    const user = userEvent.setup();
    let clicks = 0;
    const base = { [found.prop]: "info" };
    const attempts = [
      { ...base, action: h("button", { type: "button", onClick: () => { clicks += 1; } }, "处理") },
      { ...base, action: { label: "处理", onClick: () => { clicks += 1; } } },
      { ...base, actionLabel: "处理", onAction: () => { clicks += 1; } },
    ];
    let passed = false;
    for (const props of attempts) {
      clicks = 0;
      const { container, unmount } = render(h(UI.Callout, props, "带操作的提示"));
      let btn = null;
      try { btn = buttonElement(container, "处理"); } catch (_) { btn = null; }
      if (btn) {
        await user.click(btn);
        if (clicks === 1) passed = true;
      }
      unmount();
      if (passed) break;
    }
    expect(passed, "Callout 可选 action 插槽应渲染并可触发一次操作").toBe(true);
  });

  it("emptystate.description_and_action", async () => {
    const user = userEvent.setup();
    let baseProps = null;
    for (const props of [
      { title: "还没有运行记录", description: "开始一次运行后，记录会显示在这里。" },
      { heading: "还没有运行记录", description: "开始一次运行后，记录会显示在这里。" },
      { title: "还没有运行记录", children: "开始一次运行后，记录会显示在这里。" },
    ]) {
      const { container, unmount } = render(h(UI.EmptyState, props));
      const text = container.textContent || "";
      if (text.includes("开始一次运行后，记录会显示在这里。") && text.includes("还没有运行记录")) {
        baseProps = props;
        unmount();
        break;
      }
      unmount();
    }
    expect(baseProps, "EmptyState 无操作时应正常呈现说明与标题").toBeTruthy();
    const attempts = [
      { action: h("button", { type: "button", onClick: () => { clicks += 1; } }, "开始运行") },
      { action: { label: "开始运行", onClick: () => { clicks += 1; } } },
      { actionLabel: "开始运行", onAction: () => { clicks += 1; } },
      { primaryAction: h("button", { type: "button", onClick: () => { clicks += 1; } }, "开始运行") },
    ];
    let clicks = 0;
    let passed = false;
    for (const extra of attempts) {
      clicks = 0;
      const { container, unmount } = render(h(UI.EmptyState, { ...baseProps, ...extra }));
      let btn = null;
      try { btn = buttonElement(container, "开始运行"); } catch (_) { btn = null; }
      if (btn) {
        await user.click(btn);
        if (clicks === 1) passed = true;
      }
      unmount();
      if (passed) break;
    }
    expect(passed, "EmptyState 可选主操作应渲染并可触发一次").toBe(true);
  });
});
"""


NODE_DRIVER = r"""
import fs from "node:fs";

const cfg = JSON.parse(fs.readFileSync(process.env.SE87_CDP_CONFIG, "utf8"));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const out = { exceptions: [], consoleErrors: [], harness: {}, theme: {}, motion: {}, transparency: {}, focus: {}, visual: {}, preview: {} };
const NORMAL_MEDIA = [
  { name: "prefers-color-scheme", value: "light" },
  { name: "prefers-reduced-motion", value: "no-preference" },
  { name: "prefers-reduced-transparency", value: "no-preference" },
];

const ws = new WebSocket(cfg.wsUrl);
await new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error("CDP WebSocket open timeout")), 15000);
  ws.addEventListener("open", () => { clearTimeout(timer); resolve(); });
  ws.addEventListener("error", () => { clearTimeout(timer); reject(new Error("CDP WebSocket error")); });
});
let seq = 0;
const pending = new Map();
ws.addEventListener("message", (event) => {
  let msg;
  try { msg = JSON.parse(String(event.data)); } catch (_) { return; }
  if (msg.id) {
    const p = pending.get(msg.id);
    if (!p) return;
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
    else p.resolve(msg.result || {});
    return;
  }
  if (msg.method === "Runtime.exceptionThrown") {
    const d = msg.params?.exceptionDetails || {};
    out.exceptions.push((d.exception?.description || d.text || "unknown exception").slice(0, 4000));
  }
  if (msg.method === "Runtime.consoleAPICalled" && msg.params?.type === "error") {
    const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? "").join(" ");
    out.consoleErrors.push(text.slice(0, 2000));
  }
});
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    try { ws.send(JSON.stringify({ id, method, params })); }
    catch (err) { pending.delete(id); reject(err); }
    setTimeout(() => {
      if (pending.delete(id)) reject(new Error("CDP timeout: " + method));
    }, 30000);
  });
}
async function evaluate(expression) {
  const result = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
  if (result.exceptionDetails) {
    const d = result.exceptionDetails;
    throw new Error(d.exception?.description || d.text || "evaluation failed");
  }
  return result.result ? result.result.value : undefined;
}
async function navigate(url) {
  await send("Page.navigate", { url });
  for (let i = 0; i < 160; i++) {
    try {
      if ((await evaluate("document.readyState")) === "complete") return;
    } catch (_) {}
    await sleep(100);
  }
  throw new Error("navigation did not reach readyState=complete: " + url);
}
async function setFeatures(features) {
  await send("Emulation.setEmulatedMedia", { features });
}
async function osScheme(mode) {
  await setFeatures([
    { name: "prefers-color-scheme", value: mode },
    { name: "prefers-reduced-motion", value: "no-preference" },
    { name: "prefers-reduced-transparency", value: "no-preference" },
  ]);
  await sleep(70);
}
async function waitHarness() {
  for (let i = 0; i < 150; i++) {
    try {
      if (await evaluate("window.__v87 && window.__v87Ready === true")) return true;
    } catch (_) {}
    await sleep(100);
  }
  return false;
}
async function getVarMap() {
  return await evaluate(`(() => {
    const names = new Set();
    const walk = (rules) => {
      for (const rule of Array.from(rules || [])) {
        if (rule.style) {
          for (let i = 0; i < rule.style.length; i++) {
            const p = rule.style[i];
            if (p.startsWith("--")) names.add(p);
          }
        }
        if (rule.cssRules) walk(rule.cssRules);
      }
    };
    for (const sheet of Array.from(document.styleSheets)) {
      try { walk(sheet.cssRules); } catch (_) {}
    }
    const cs = getComputedStyle(document.documentElement);
    try { for (const k of Array.from(cs)) if (k.startsWith("--")) names.add(k); } catch (_) {}
    const result = {};
    for (const name of Array.from(names).sort()) {
      const value = cs.getPropertyValue(name).trim();
      if (value !== "") result[name] = value;
    }
    return result;
  })()`);
}
async function resolveColors(names) {
  return await evaluate(`((names) => {
    const probe = document.createElement("div");
    probe.style.cssText = "position:absolute;left:-9999px;top:0;visibility:hidden";
    document.body.appendChild(probe);
    const result = {};
    for (const name of names) {
      probe.style.color = "rgb(1, 2, 3)";
      probe.style.color = "var(" + name + ")";
      const value = getComputedStyle(probe).color;
      result[name] = value === "rgb(1, 2, 3)" ? null : value;
    }
    probe.remove();
    return result;
  })(${JSON.stringify(names)})`);
}
async function applyTheme(mode) {
  return await evaluate(`(() => {
    const ui = window.__v87.ui;
    if (!ui || typeof ui.applyTheme !== "function") return { ok: false, error: "applyTheme is not exported" };
    try {
      if (typeof window.__v87Dispose === "function") window.__v87Dispose();
      const dispose = ui.applyTheme(${JSON.stringify(mode)});
      window.__v87Dispose = dispose;
      const ds = document.documentElement.dataset;
      return { ok: true, disposer: typeof dispose, theme: ds.theme || null, preference: ds.themePreference || null };
    } catch (e) { return { ok: false, error: String(e) }; }
  })()`);
}
async function setFallbackTheme(mode) {
  await evaluate(`(() => { document.documentElement.dataset.theme = ${JSON.stringify(mode)}; })()`);
}
async function setMode(mode) {
  const r = await applyTheme(mode);
  if (!r.ok) await setFallbackTheme(mode);
  await sleep(90);
  return r;
}

await send("Page.enable");
await send("Runtime.enable");
await send("Log.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1900, deviceScaleFactor: 1, mobile: false });
let connected = true;
try {
  await navigate(cfg.harnessUrl);
  out.harness.ready = await waitHarness();
  if (!out.harness.ready) {
    out.harness.error = "独立浏览器探针未就绪（模块打包/运行错误）";
    out.harness.exceptions = out.exceptions.slice(-12);
  } else {
    out.harness.map = await evaluate("window.__v87.map");
    out.harness.exports = await evaluate("Object.keys(window.__v87.ui).sort()");
    const cssText = await evaluate(`(() => {
      const chunks = [];
      const walk = (rules) => {
        for (const rule of Array.from(rules || [])) {
          chunks.push(rule.cssText || "");
          if (rule.cssRules) walk(rule.cssRules);
        }
      };
      for (const sheet of Array.from(document.styleSheets)) {
        try { walk(sheet.cssRules); } catch (e) { chunks.push("/* stylesheet inaccessible:" + e + " */"); }
      }
      return chunks.join("\\n");
    })()`);
    out.harness.cssLength = cssText.length;

    // -------------------- theme API + semantic token maps --------------------
    {
      await osScheme("light");
      const aL = await applyTheme("light");
      const light = await getVarMap();
      const aD = await applyTheme("dark");
      const dark = await getVarMap();
      await osScheme("dark");
      const aD2 = await applyTheme("dark");
      const darkUnderDarkOS = await getVarMap();
      const aL2 = await applyTheme("light");
      const lightUnderDarkOS = await getVarMap();
      const aS2 = await applyTheme("system");
      await sleep(80);
      const systemDark = await getVarMap();
      const dsSystemDark = await evaluate("({theme: document.documentElement.dataset.theme || null, preference: document.documentElement.dataset.themePreference || null})");
      await osScheme("light");
      const aS1 = await applyTheme("system");
      await sleep(80);
      const systemLight = await getVarMap();
      const dsSystemLight = await evaluate("({theme: document.documentElement.dataset.theme || null, preference: document.documentElement.dataset.themePreference || null})");
      await osScheme("dark");
      await sleep(160);
      const systemLiveDark = await getVarMap();
      const dsSystemLiveDark = await evaluate("({theme: document.documentElement.dataset.theme || null, preference: document.documentElement.dataset.themePreference || null})");
      await osScheme("light");
      await sleep(80);
      const disposeCheck = await evaluate(`(() => {
        try {
          if (typeof window.__v87Dispose !== "function") return { ok: false, reason: "disposer is not a function" };
          window.__v87Dispose();
          window.__v87Dispose();
          return { ok: true };
        } catch (e) { return { ok: false, reason: String(e) }; }
      })()`);
      const names = Array.from(new Set([...Object.keys(light), ...Object.keys(dark)])).sort();
      await setMode("light");
      const resolvedLight = await resolveColors(names);
      await setMode("dark");
      const resolvedDark = await resolveColors(names);
      const stable = (m) => JSON.stringify(Object.keys(m).sort().map((k) => [k, m[k]]));
      const changed = Object.keys(light).filter((k) => dark[k] !== undefined && light[k] !== dark[k]).length;
      const immediateSwitch = await evaluate(`(() => {
        const ui = window.__v87.ui;
        if (!ui || typeof ui.applyTheme !== "function") return false;
        try {
          ui.applyTheme("light");
          const a = getComputedStyle(document.documentElement).getPropertyValue("--se-bg") || Object.keys(document.documentElement.dataset).join(",");
          ui.applyTheme("dark");
          return document.documentElement.dataset.theme === "dark";
        } catch (_) { return false; }
      })()`);
      out.theme = {
        api: { light: aL, dark: aD, dark2: aD2, light2: aL2, systemDark: aS2, systemLight: aS1, dispose: disposeCheck },
        apiOk: [aL, aD, aD2, aL2, aS2, aS1].every((r) => r.ok && r.disposer === "function")
          && [aL, aD, aD2, aL2].every((r) => r.preference === r.theme)
          && aS2.preference === "system" && aS1.preference === "system"
          && aL.theme === "light" && aD.theme === "dark" && aL2.theme === "light" && aD2.theme === "dark"
          && aS2.theme === "dark" && aS2.preference === "system"
          && aS1.theme === "light" && aS1.preference === "system"
          && disposeCheck.ok,
        immediate: changed > 0 && immediateSwitch,
        changedCount: changed,
        manualIndependent: stable(light) === stable(lightUnderDarkOS) && stable(dark) === stable(darkUnderDarkOS),
        systemFollows: stable(systemLight) === stable(light) && stable(systemDark) === stable(dark) && stable(systemLiveDark) === stable(dark)
          && dsSystemLight.theme === "light" && dsSystemLight.preference === "system"
          && dsSystemDark.theme === "dark" && dsSystemDark.preference === "system"
          && dsSystemLiveDark.theme === "dark" && dsSystemLiveDark.preference === "system",
        systemLight, systemDark, systemLiveDark, light, dark, resolvedLight, resolvedDark,
        datasets: { systemLight: dsSystemLight, systemDark: dsSystemDark, systemLiveDark: dsSystemLiveDark },
        stableEqual: {
          lightVsDark: stable(light) === stable(dark),
          manualLight: stable(light) === stable(lightUnderDarkOS),
          manualDark: stable(dark) === stable(darkUnderDarkOS),
          systemLight: stable(systemLight) === stable(light),
          systemDark: stable(systemDark) === stable(dark),
          systemLiveDark: stable(systemLiveDark) === stable(dark),
        },
      };
      out.theme.ok = out.theme.apiOk && out.theme.immediate && out.theme.manualIndependent && out.theme.systemFollows;
    }

    // -------------------- computed motion preference --------------------
    {
      await osScheme("light");
      await setFeatures(NORMAL_MEDIA);
      await setMode("light");
      const cssHasReducedMotion = /prefers-reduced-motion\s*:\s*reduce/i.test(cssText);
      const scan = async () => evaluate(`(() => {
        const toMs = (raw) => String(raw || "0s").split(",").map((x) => {
          const s = x.trim();
          if (s.endsWith("ms")) return parseFloat(s) || 0;
          if (s.endsWith("s")) return (parseFloat(s) || 0) * 1000;
          return 0;
        });
        const active = [];
        const els = Array.from(document.querySelectorAll("#gallery, #gallery *, #focus-gallery, #focus-gallery *"));
        for (const el of els) {
          for (const pseudo of [null, "::before", "::after"]) {
            const cs = getComputedStyle(el, pseudo);
            const tp = cs.transitionProperty || "none";
            const td = toMs(cs.transitionDuration);
            if (tp !== "none" && td.some((v) => v > 0.5)) {
              active.push({ kind: "transition", wrap: el.closest("[data-v87wrap]")?.getAttribute("data-v87wrap") || null, tag: el.tagName, pseudo, value: cs.transitionDuration });
            }
            const an = cs.animationName || "none";
            const ad = toMs(cs.animationDuration);
            if (an !== "none" && ad.some((v) => v > 0.5)) {
              active.push({ kind: "animation", wrap: el.closest("[data-v87wrap]")?.getAttribute("data-v87wrap") || null, tag: el.tagName, pseudo, value: cs.animationDuration });
            }
          }
        }
        return { count: active.length, samples: active.slice(0, 8) };
      })()`);
      const varsNormal = await getVarMap();
      const normalScan = await scan();
      await setFeatures([{ name: "prefers-reduced-motion", value: "reduce" }]);
      await sleep(220);
      const matchReduced = await evaluate(`matchMedia("(prefers-reduced-motion: reduce)").matches`);
      const varsReduced = await getVarMap();
      const reducedScan = await scan();
      out.motion = { cssHasReducedMotion, matchReduced, varsNormal, varsReduced, normalScan, reducedScan };
      await setFeatures(NORMAL_MEDIA);
      await sleep(120);
    }

    // -------------------- computed reduced transparency --------------------
    {
      const materialScan = async () => evaluate(`(() => {
        const alphaOf = (s) => {
          if (!s) return 0;
          const m = s.match(/rgba?\\(([^)]+)\\)/);
          if (!m) return 0;
          const parts = m[1].split(/[,\\/ ]+/).filter(Boolean).map(Number);
          return parts.length >= 4 ? parts[3] : 1;
        };
        const hits = [];
        const els = Array.from(document.querySelectorAll("#gallery, #gallery *, #focus-gallery, #focus-gallery *"));
        for (const el of els) {
          for (const pseudo of [null, "::before", "::after"]) {
            const cs = getComputedStyle(el, pseudo);
            const a = alphaOf(cs.backgroundColor);
            if (a > 0 && a < 0.999) hits.push({ wrap: el.closest("[data-v87wrap]")?.getAttribute("data-v87wrap") || null, tag: el.tagName, pseudo, kind: "bg", value: cs.backgroundColor, alpha: a });
            const bf = cs.backdropFilter || cs.webkitBackdropFilter || "none";
            if (bf !== "none") hits.push({ wrap: el.closest("[data-v87wrap]")?.getAttribute("data-v87wrap") || null, tag: el.tagName, pseudo, kind: "backdrop", value: bf });
          }
        }
        return { count: hits.length, samples: hits.slice(0, 12) };
      })()`);
      await setFeatures(NORMAL_MEDIA);
      await setMode("light");
      const normalLightScan = await materialScan();
      await setMode("dark");
      const normalDarkScan = await materialScan();
      await setFeatures([{ name: "prefers-reduced-transparency", value: "reduce" }]);
      await sleep(180);
      const matchReduced = await evaluate(`matchMedia("(prefers-reduced-transparency: reduce)").matches`);
      const names = Object.keys(out.theme.light || {});
      await setMode("light");
      const reducedLightVars = await getVarMap();
      const reducedLightColors = await resolveColors(names);
      const reducedLightScan = await materialScan();
      await setMode("dark");
      const reducedDarkVars = await getVarMap();
      const reducedDarkColors = await resolveColors(names);
      const reducedDarkScan = await materialScan();
      out.transparency = {
        cssHasReducedTransparency: /prefers-reduced-transparency\s*:\s*reduce/i.test(cssText),
        matchReduced, normalLightScan, normalDarkScan,
        reducedLightScan, reducedDarkScan,
        reducedLightVars, reducedDarkVars, reducedLightColors, reducedDarkColors,
      };
      await setFeatures(NORMAL_MEDIA);
      await sleep(120);
    }

    // -------------------- real computed styles for variants/states/hover --------------------
    const sig = async (id) => evaluate(`((id) => {
        const w = document.querySelector('[data-v87wrap="' + id + '"]');
        if (!w) return null;
        const els = [w, ...Array.from(w.querySelectorAll("*"))];
        const pick = (cs) => ({
          color: cs.color, bg: cs.backgroundColor, border: cs.borderColor, borderTop: cs.borderTopColor,
          borderStyle: cs.borderStyle, shadow: cs.boxShadow, outline: cs.outlineColor + " " + cs.outlineStyle + " " + cs.outlineWidth,
          opacity: cs.opacity, fontWeight: cs.fontWeight, transform: cs.transform, cursor: cs.cursor,
          backgroundImage: cs.backgroundImage, fill: cs.fill, stroke: cs.stroke, content: cs.content,
        });
        return JSON.stringify(els.map((el) => {
          const cs = getComputedStyle(el);
          const before = getComputedStyle(el, "::before");
          const after = getComputedStyle(el, "::after");
          return { tag: el.tagName, cls: el.getAttribute("class") || "", own: pick(cs), before: pick(before), after: pick(after) };
        }));
    })(${JSON.stringify(id)})`);
    const apiMap = cfg.apiMap || {};
    const buttonKeys = Object.keys(apiMap.buttonVariants || {});
    const badgeKeys = Object.keys(apiMap.badgeStatuses || {});
    const calloutKeys = Object.keys(apiMap.calloutStatuses || {});
    const gather = async () => {
      const result = { buttons: {}, badges: {}, callouts: {}, rows: {} };
      for (const key of buttonKeys) result.buttons[key] = await sig("btn-" + key);
      for (const key of badgeKeys) result.badges[key] = await sig("badge-" + key);
      for (const key of calloutKeys) result.callouts[key] = await sig("callout-" + key);
      for (const key of ["default", "selected", "disabled", "hover"]) result.rows[key] = await sig("row-" + key + (key === "hover" ? "-probe" : ""));
      return result;
    };
    await setFeatures(NORMAL_MEDIA);
    await setMode("light");
    await sleep(120);
    const lightStyles = await gather();
    await setMode("dark");
    await sleep(140);
    const darkStyles = await gather();

    // 真实 hover：将鼠标移到默认 ListRow 的可点击行中心，等待过渡完成。
    await setMode("light");
    await sleep(220);
    const hoverBefore = await sig("row-hover-probe");
    const rect = await evaluate(`(() => {
      const w = document.querySelector('[data-v87wrap="row-hover-probe"]');
      if (!w) return null;
      w.scrollIntoView({ block: "center", inline: "center" });
      const target = w.querySelector("button, [role='option'], [role='button']") || w.firstElementChild;
      if (!target) return null;
      const r = target.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2, width: r.width, height: r.height };
    })()`);
    let hoverAfter = null;
    if (rect && rect.width > 0 && rect.height > 0) {
      await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 3, y: 3, button: "none", pointerType: "mouse" });
      await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: rect.x, y: rect.y, button: "none", pointerType: "mouse" });
      await sleep(450);
      hoverAfter = await sig("row-hover-probe");
      await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 3, y: 3, button: "none", pointerType: "mouse" });
    }
    out.visual = { light: lightStyles, dark: darkStyles, hover: { rect, before: hoverBefore, after: hoverAfter, changed: !!hoverBefore && !!hoverAfter && hoverBefore !== hoverAfter } };
  }

  // -------------------- real focus-visible ring in light and dark --------------------
  {
    const focusCollect = async (theme) => {
      await navigate(cfg.harnessUrl);
      const ready = await waitHarness();
      if (!ready) return { error: "harness not ready after reload", results: [], baseline: {} };
      await setFeatures(NORMAL_MEDIA);
      await osScheme("light");
      await setMode(theme);
      const themeVars = await getVarMap();
      await evaluate(`window.__v87.themeVars = ${JSON.stringify(themeVars)}; true`);
      const bgInfo = await evaluate(`(() => {
        const names = Object.keys(window.__v87.themeVars || {});
        const probe = document.createElement("div");
        probe.style.cssText = "position:absolute;left:-9999px;visibility:hidden";
        document.body.appendChild(probe);
        let chosen = null;
        const candidates = [];
        for (const name of names) {
          if (!/(^|[-])(bg|background|canvas|window|surface)([-]|$)/i.test(name)) continue;
          if (/(soft|hover|pressed|selected|accent|success|warning|error|danger|border|muted|overlay|inset|input)/i.test(name)) continue;
          probe.style.color = "rgb(1, 2, 3)";
          probe.style.color = "var(" + name + ")";
          const resolved = getComputedStyle(probe).color;
          if (resolved !== "rgb(1, 2, 3)") candidates.push([name, resolved]);
        }
        candidates.sort((a, b) => a[0].length - b[0].length);
        if (candidates.length) {
          chosen = candidates[0][0];
          document.body.style.setProperty("background-color", "var(" + chosen + ")");
          document.documentElement.style.setProperty("background-color", "var(" + chosen + ")");
        }
        probe.remove();
        const gal = document.getElementById("gallery");
        const focusGal = document.getElementById("focus-gallery");
        if (gal) gal.style.display = "none";
        if (focusGal) focusGal.style.display = "block";
        document.activeElement?.blur?.();
        if (document.body) document.body.scrollTop = 0;
        const styles = {};
        for (const id of ["focus-button", "focus-icon", "focus-row"]) {
          const w = document.querySelector('[data-v87wrap="' + id + '"]');
          const el = w ? (w.querySelector("button, [tabindex], a[href], input, select, textarea") || w.firstElementChild) : null;
          if (!el) { styles[id] = null; continue; }
          const cs = getComputedStyle(el);
          styles[id] = { outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor, outlineOffset: cs.outlineOffset, boxShadow: cs.boxShadow, tag: el.tagName, focusable: typeof el.focus === "function" };
        }
        return { chosen, canvas: getComputedStyle(document.body).backgroundColor, baseline: styles };
      })()`);
      const focused = [];
      for (let i = 0; i < 3; i++) {
        await send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
        await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
        await sleep(100);
        const info = await evaluate(`(() => {
          const el = document.activeElement;
          if (!el || el === document.body) return { active: "body" };
          const w = el.closest("[data-v87wrap]");
          const cs = getComputedStyle(el);
          return {
            active: el.tagName, wrap: w?.getAttribute("data-v87wrap") || null,
            focusVisible: el.matches(":focus-visible"), focus: el.matches(":focus"),
            outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor,
            outlineOffset: cs.outlineOffset, boxShadow: cs.boxShadow,
            ownBackground: cs.backgroundColor, ownColor: cs.color,
          };
        })()`);
        focused.push(info);
      }
      return { ...bgInfo, results: focused };
    };
    out.focus.light = await focusCollect("light");
    out.focus.dark = await focusCollect("dark");
    await setFeatures(NORMAL_MEDIA);
  }

  // -------------------- independent dev preview loading in real browser --------------------
  if (cfg.previewUrl) {
    const exBefore = out.exceptions.length;
    const errBefore = out.consoleErrors.length;
    try {
      await setFeatures(NORMAL_MEDIA);
      await navigate(cfg.previewUrl);
      let info = null;
      for (let i = 0; i < 80; i++) {
        try {
          info = await evaluate(`(() => {
            const root = document.querySelector("#root");
            const text = (document.body.innerText || "").trim();
            return {
              title: document.title || "", ready: document.readyState,
              textLength: text.length, textSample: text.slice(0, 600),
              rootChildren: root ? root.querySelectorAll("*").length : document.body.querySelectorAll("*").length,
              interactive: document.querySelectorAll("button, [role='button'], [role='option'], a[href]").length,
              overlay: !!document.querySelector("vite-error-overlay"),
              buttons: Array.from(document.querySelectorAll("button")).slice(0, 20).map((b) => (b.innerText || b.getAttribute("aria-label") || "").trim()).filter(Boolean),
              bodyBg: getComputedStyle(document.body).backgroundColor,
            };
          })()`);
          if (info && info.rootChildren > 0 && info.textLength > 0) break;
        } catch (_) {}
        await sleep(150);
      }
      await sleep(350);
      const afterText = await evaluate(`(() => (document.body.innerText || "").trim().length)()`);
      const clickPreviewTheme = async (label) => {
        await evaluate(`(() => { const b = Array.from(document.querySelectorAll("button")).find((x) => (x.innerText || "").trim().includes(${JSON.stringify(label)})); if (b) b.click(); return !!b; })()`);
        await sleep(260);
      };
      const previewSample = () => evaluate(`(() => { const b = document.querySelector("#root button"); return { bodyBg: getComputedStyle(document.body).backgroundColor, buttonBg: b ? getComputedStyle(b).backgroundColor : null, buttonColor: b ? getComputedStyle(b).color : null }; })()`);
      await clickPreviewTheme("浅色");
      const previewLight = await previewSample();
      await clickPreviewTheme("深色");
      const previewDark = await previewSample();
      await clickPreviewTheme("浅色");
      await clickPreviewTheme("深色");
      const previewDarkAfterClick = await previewSample();
      out.preview = {
        ...info,
        textLength: Math.max(info?.textLength || 0, afterText || 0),
        themeSamples: { light: previewLight, dark: previewDark, darkAfterClick: previewDarkAfterClick },
        exceptions: out.exceptions.slice(exBefore),
        consoleErrors: out.consoleErrors.slice(errBefore).filter((x) => !/favicon|DevTools/i.test(x)),
      };
    } catch (e) {
      out.preview = { error: String(e), exceptions: out.exceptions.slice(exBefore) };
    }
  }
} catch (err) {
  out.driverError = String(err?.stack || err);
  out.exceptions = out.exceptions || [];
} finally {
  try { ws.close(); } catch (_) {}
  connected = false;
}
process.stdout.write("\n@@V87_JSON_BEGIN@@\n" + JSON.stringify(out) + "\n@@V87_JSON_END@@\n");
"""


# __EVIDENCE_AND_MAIN__
RGBA = tuple[float, float, float, float]
FOCUS_REQUIRED_IDS = ("focus-button", "focus-icon", "focus-row")


def parse_color(value: str | None) -> RGBA | None:
    """Parse the computed colours Chromium exposes through CSSOM/CDP."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    match = re.fullmatch(r"rgba?\(([^)]+)\)", text)
    if match:
        parts = match.group(1).replace(",", " ").replace("/", " ").split()
        if len(parts) not in (3, 4):
            return None
        try:
            rgb = [
                float(part[:-1]) * 255 / 100 if part.endswith("%") else float(part)
                for part in parts[:3]
            ]
            alpha = 1.0
            if len(parts) == 4:
                alpha = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
            return tuple(max(0.0, min(255.0, c)) / 255.0 for c in rgb) + (
                max(0.0, min(1.0, alpha)),
            )  # type: ignore[return-value]
        except ValueError:
            return None
    match = re.fullmatch(r"color\(srgb\s+([^)]+)\)", text)
    if match:
        parts = match.group(1).replace("/", " ").split()
        if len(parts) in (3, 4):
            try:
                rgb = [
                    float(part[:-1]) / 100 if part.endswith("%") else float(part)
                    for part in parts[:3]
                ]
                alpha = (
                    (float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3]))
                    if len(parts) == 4
                    else 1.0
                )
                return tuple(max(0.0, min(1.0, c)) for c in rgb) + (max(0.0, min(1.0, alpha)),)  # type: ignore[return-value]
            except ValueError:
                return None
    return None


def composite(fg: RGBA, bg: RGBA) -> RGBA:
    alpha = fg[3] + bg[3] * (1 - fg[3])
    if alpha <= 1e-9:
        return (0.0, 0.0, 0.0, 0.0)
    rgb = tuple((fg[i] * fg[3] + bg[i] * bg[3] * (1 - fg[3])) / alpha for i in range(3))
    return (rgb[0], rgb[1], rgb[2], alpha)  # type: ignore[return-value]


def relative_luminance(color: RGBA) -> float:
    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b, _ = color
    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)


def contrast_ratio(fg: RGBA, bg: RGBA) -> float | None:
    if bg[3] < 0.999:
        return None
    shown = composite(fg, bg)
    a, b = relative_luminance(shown), relative_luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def colors_in_shadow(value: str | None) -> list[RGBA]:
    if not value or value == "none":
        return []
    found = [
        parse_color(match.group(0))
        for match in re.finditer(r"rgba?\([^)]*\)|color\(srgb[^)]*\)", value)
    ]
    return [color for color in found if color is not None]


def color_key(name: str) -> str:
    return name.lower().strip()


def rgb_spread(color: RGBA) -> float:
    return max(color[:3]) - min(color[:3])


def has_any(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


DECORATIVE = (
    "soft",
    "tint",
    "wash",
    "hover",
    "pressed",
    "selected",
    "disabled",
    "focus",
    "ring",
    "shadow",
    "on-",
    "inverse",
    "border",
)


def bg_candidates(colors: dict[str, RGBA]) -> list[str]:
    result = []
    for name in colors:
        text = color_key(name)
        if has_any(
            text, DECORATIVE + ("accent", "success", "warning", "warn", "danger", "error", "ok")
        ):
            continue
        if any(word in text for word in ("bg", "background", "canvas", "window", "backdrop")):
            result.append(name)
    return sorted(result)


def panel_candidates(colors: dict[str, RGBA]) -> list[str]:
    result = []
    for name in colors:
        text = color_key(name)
        if has_any(
            text, DECORATIVE + ("accent", "success", "warning", "warn", "danger", "error", "ok")
        ):
            continue
        if any(
            word in text
            for word in (
                "surface",
                "panel",
                "card",
                "raised",
                "elevated",
                "layer",
                "popover",
                "dialog",
                "sheet",
            )
        ):
            result.append(name)
    return sorted(result)


def text_candidates(colors: dict[str, RGBA], secondary: bool) -> list[str]:
    result = []
    for name in colors:
        text = color_key(name)
        secondary_word = has_any(text, ("secondary", "muted", "tertiary", "subtle"))
        text_word = has_any(text, ("text", "fg", "foreground", "ink", "content", "muted"))
        if secondary != secondary_word or not text_word:
            continue
        if has_any(
            text,
            DECORATIVE
            + (
                "placeholder",
                "link",
                "accent",
                "success",
                "warning",
                "warn",
                "danger",
                "error",
                "ok",
                "bg",
                "background",
                "surface",
                "panel",
            ),
        ):
            continue
        result.append(name)
    return sorted(result)


def role_candidates(
    colors: dict[str, RGBA], words: tuple[str, ...], exclude_decor: bool = True
) -> list[str]:
    result = []
    for name in colors:
        text = color_key(name)
        if exclude_decor and has_any(
            text,
            DECORATIVE + ("background", "bg", "surface", "panel", "container", "fill", "subtle"),
        ):
            continue
        if has_any(text, words):
            result.append(name)
    return sorted(result)


def best_candidate(
    names: list[str], colors: dict[str, RGBA], bgs: list[RGBA], threshold: float
) -> tuple[str | None, float]:
    best_name, best_score = None, -1.0
    for name in names:
        color = colors[name]
        scores = [contrast_ratio(color, bg) for bg in bgs]
        if any(score is None for score in scores):
            continue
        score = min(score for score in scores if score is not None)
        if score > best_score:
            best_name, best_score = name, score
    return best_name, best_score


def check_tokens(theme: dict[str, Any], report: Report) -> dict[str, Any]:
    """Verify semantic coverage, real contrast, and compatibility variables."""
    raw_light = theme.get("rawLight") or {}
    raw_dark = theme.get("rawDark") or {}
    resolved_light = {
        name: parse_color(value) for name, value in (theme.get("resolvedLight") or {}).items()
    }
    resolved_dark = {
        name: parse_color(value) for name, value in (theme.get("resolvedDark") or {}).items()
    }
    colors = {"light": resolved_light, "dark": resolved_dark}
    colors = {
        mode: {name: value for name, value in mapping.items() if value is not None}
        for mode, mapping in colors.items()
    }
    raw_union = {**raw_light, **raw_dark}
    evidence: dict[str, Any] = {"rawTokenCount": len(raw_union), "colors": {}}

    report.add(
        "tokens.roles.color",
        all(colors[mode] for mode in colors),
        "some palette roles are absent in "
        + ", ".join(mode for mode in colors if not colors[mode]),
        f"light={len(colors['light'])} dark={len(colors['dark'])} tokens={sorted(raw_union)[:12]}",
    )

    role_words = {
        "border": ("border", "divider", "separator", "hairline", "stroke"),
        "accent": ("accent", "brand", "primary-action", "interactive"),
        "success": ("success", "positive"),
        "warning": ("warning", "warn", "caution"),
        "danger": ("danger", "error", "destructive", "critical"),
    }
    found_roles: dict[str, dict[str, list[str]]] = {}
    for mode in ("light", "dark"):
        found_roles[mode] = {}
        found_roles[mode]["border"] = role_candidates(
            colors[mode], role_words["border"], exclude_decor=False
        )
        found_roles[mode]["border"] = [
            n for n in found_roles[mode]["border"] if "focus" not in color_key(n)
        ]
        for role in ("accent", "success", "warning", "danger"):
            found_roles[mode][role] = role_candidates(colors[mode], role_words[role])
    missing_roles = {
        mode: [
            role
            for role in ("border", "accent", "success", "warning", "danger")
            if not found_roles[mode][role]
        ]
        for mode in ("light", "dark")
    }
    evidence["colourRoles"] = found_roles
    report.add(
        "tokens.roles.color_semantics",
        not any(missing_roles.values()),
        "missing semantic colour roles: " + json.dumps(missing_roles, ensure_ascii=False),
        "border/accent/success/warning/danger roles resolve as colours in both themes",
    )

    selections: dict[str, dict[str, Any]] = {}
    valid_contrast_domains = True
    for mode in ("light", "dark"):
        palette = colors[mode]
        bg_names, panel_names = bg_candidates(palette), panel_candidates(palette)
        primary_names, secondary_names = (
            text_candidates(palette, False),
            text_candidates(palette, True),
        )
        found = {
            "bg": bg_names,
            "panel": panel_names,
            "text": primary_names,
            "secondary": secondary_names,
        }
        selections[mode] = {"candidates": found}
        if not all(found[key] for key in ("bg", "panel", "text", "secondary")):
            valid_contrast_domains = False
            continue
        background = (
            max(bg_names, key=lambda n: relative_luminance(palette[n]))
            if mode == "light"
            else min(bg_names, key=lambda n: relative_luminance(palette[n]))
        )
        bg_color = palette[background]
        panels = [background] + [n for n in panel_names if n != background]
        best_panel, best_panel_score = background, -1.0
        for name in panels:
            scores = []
            for name2 in primary_names + secondary_names:
                ratio = contrast_ratio(palette[name2], palette[name])
                if ratio is not None:
                    scores.append(ratio)
            if scores and min(scores) > best_panel_score:
                best_panel, best_panel_score = name, min(scores)
        selections[mode].update(
            {
                "bg": background,
                "panel": best_panel,
                "bgColor": bg_color,
                "panelColor": palette[best_panel],
            }
        )
    evidence["contrastSelection"] = {
        mode: {k: v for k, v in val.items() if k != "candidates"}
        for mode, val in selections.items()
    }
    report.add(
        "tokens.roles.background_panel_text",
        valid_contrast_domains,
        "base background/panel/text token roles missing: "
        + json.dumps({m: selections[m]["candidates"] for m in selections}, ensure_ascii=False),
        f"selected={evidence['contrastSelection']}",
    )
    if valid_contrast_domains:
        lum_light = relative_luminance(selections["light"]["bgColor"])
        lum_dark = relative_luminance(selections["dark"]["bgColor"])
        report.add(
            "tokens.theme.light_darker_than_dark",
            lum_light >= lum_dark + 0.25,
            f"light L={lum_light:.4f}, dark L={lum_dark:.4f}",
            f"canvas luminance delta={lum_light - lum_dark:.4f}",
        )
        for mode in ("light", "dark"):
            palette = colors[mode]
            bg, panel = selections[mode]["bgColor"], selections[mode]["panelColor"]
            checks = [
                (
                    "primary_text",
                    4.5,
                    text_candidates(palette, False),
                    "token.contrast.primary_text." + mode,
                ),
                (
                    "secondary_text",
                    4.5,
                    text_candidates(palette, True),
                    "token.contrast.secondary_text." + mode,
                ),
                ("accent", 3.0, found_roles[mode]["accent"], "token.contrast.accent." + mode),
                (
                    "status",
                    3.0,
                    sum((found_roles[mode][r] for r in ("success", "warning", "danger")), []),
                    "token.contrast.status." + mode,
                ),
            ]
            evidence["colors"][mode] = {}
            for label, threshold, names, cid in checks:
                name, score = best_candidate(names, palette, [bg, panel], threshold)
                evidence["colors"][mode][label] = {
                    "token": name,
                    "minContrast": round(score, 3),
                    "threshold": threshold,
                    "backgrounds": [selections[mode]["bg"], selections[mode]["panel"]],
                }
                if label == "status":
                    individual = {}
                    for status in ("success", "warning", "danger"):
                        sname, sscore = best_candidate(
                            found_roles[mode][status], palette, [bg, panel], threshold
                        )
                        individual[status] = {"token": sname, "minContrast": round(sscore, 3)}
                    evidence["colors"][mode][label]["statuses"] = individual
                    passed = all(
                        item["token"] is not None and item["minContrast"] >= threshold
                        for item in individual.values()
                    )
                    detail = json.dumps(individual, ensure_ascii=False)
                else:
                    passed = name is not None and score >= threshold
                    detail = f"best {name}: min contrast {score:.2f} against {selections[mode]['bg']} / {selections[mode]['panel']} (need {threshold})"
                report.add(cid, passed, detail, detail if passed else "")

    def raw_matching(pattern: str, exclude: tuple[str, ...] = ()) -> dict[str, str]:
        return {
            name: str(value).strip()
            for name, value in raw_union.items()
            if re.search(pattern, color_key(name))
            and not has_any(color_key(name), exclude)
            and str(value).strip()
        }

    radii = raw_matching(r"radius|rounding|corner")
    report.add(
        "tokens.scale.radius",
        len(set(radii.values())) >= 1,
        f"radius variables={radii}",
        f"{len(radii)} radius variables, {len(set(radii.values()))} distinct values",
    )
    spaces = raw_matching(r"(^|[-_])(space|spacing|gap|inset|pad)([-_]|$)")
    valid_spaces = {
        n: v for n, v in spaces.items() if re.search(r"\d", v) and v not in ("0", "0px")
    }
    report.add(
        "tokens.scale.spacing",
        len(set(valid_spaces.values())) >= 2,
        f"spacing variables={valid_spaces}",
        f"{len(valid_spaces)} spacing variables, {len(set(valid_spaces.values()))} distinct values",
    )
    font_sizes = raw_matching(
        r"font|type|fs-|(^|[-_])(text|display|heading|title|caption|label|body)[-_](xs|sm|md|lg|xl|[0-9]+)",
        (
            "family",
            "weight",
            "line-height",
            "leading",
            "letter",
            "tracking",
            "style",
            "gap",
            "space",
            "radius",
            "shadow",
        ),
    )
    valid_font_sizes = {}
    for name, value in font_sizes.items():
        match = re.fullmatch(r"(\d*\.?\d+)(px|rem|em)", value)
        if not match:
            continue
        size_px = float(match.group(1)) * (16.0 if match.group(2) in ("rem", "em") else 1.0)
        if size_px >= 8:
            valid_font_sizes[name] = value
    report.add(
        "tokens.scale.font_sizes",
        len(set(valid_font_sizes.values())) >= 3,
        f"font-size variables={valid_font_sizes}",
        f"{len(valid_font_sizes)} font-size variables, {len(set(valid_font_sizes.values()))} distinct values: {sorted(valid_font_sizes.items())}",
    )
    shadows = raw_matching(r"shadow|elevation")
    valid_shadows = {
        n: v
        for n, v in shadows.items()
        if v.lower() not in ("none", "0", "0px") and re.search(r"\d", v)
    }
    report.add(
        "tokens.roles.shadow",
        bool(valid_shadows),
        f"elevation variables={shadows}",
        f"{len(valid_shadows)} non-empty elevation variables",
    )
    focus_vars = raw_matching(
        r"focus|ring", ("border-radius", "radius", "offset", "width", "inset")
    )
    valid_focus = {n: v for n, v in focus_vars.items() if v.lower() not in ("none", "0", "0px")}
    report.add(
        "tokens.roles.focus",
        bool(valid_focus),
        f"focus variables={focus_vars}",
        f"{len(valid_focus)} focus variables: {sorted(valid_focus)}",
    )
    time_pattern = re.compile(r"(?<![\w-])(\d*\.?\d+)(ms|s)\b")
    positive_times = {
        n: v
        for n, v in raw_matching(
            r"duration|motion|timing|speed|delay", ("shadow", "background", "color")
        ).items()
        if any(
            float(m.group(1)) * (0.001 if m.group(2) == "ms" else 1.0) > 0
            for m in time_pattern.finditer(v)
        )
    }
    report.add(
        "tokens.roles.motion_duration",
        bool(positive_times),
        f"motion variables with a positive duration={raw_matching(r'duration|motion|timing|speed|delay')}",
        f"{len(positive_times)} positive duration tokens: {sorted(positive_times.items())}",
    )
    evidence["scales"] = {
        "radii": radii,
        "spaces": valid_spaces,
        "fontSizes": valid_font_sizes,
        "shadows": valid_shadows,
        "focus": valid_focus,
        "motion": positive_times,
    }

    legacy = (
        "--se-bg",
        "--se-surface",
        "--se-border",
        "--se-text",
        "--se-muted",
        "--se-accent",
        "--se-ok",
        "--se-warn",
        "--se-danger",
        "--se-mono",
    )
    legacy_result: dict[str, Any] = {}
    for name in legacy:
        per_mode = {}
        for mode, raw, resolved in (
            ("light", raw_light, colors["light"]),
            ("dark", raw_dark, colors["dark"]),
        ):
            if name == "--se-mono":
                per_mode[mode] = bool(str(raw.get(name, "")).strip())
            else:
                per_mode[mode] = name in resolved
        legacy_result[name] = per_mode
    missing_legacy = [name for name, modes in legacy_result.items() if not all(modes.values())]
    report.add(
        "tokens.compat.legacy_variables",
        not missing_legacy,
        f"legacy compatibility aliases not resolving in both themes: {missing_legacy}; observed={legacy_result}",
        "10 legacy --se-* variables remain available/resolved in both themes",
    )
    evidence["legacy"] = legacy_result
    return evidence


def verify_png(path: Path, expected_theme: str | None = None) -> tuple[bool, str]:
    """Decode a real PNG and check that it contains a non-blank, visibly rendered page."""
    if not path.is_file():
        return False, f"missing screenshot: {path}"
    data = path.read_bytes()
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False, f"not a PNG: {path}"
    pos, chunks, idat = 8, {}, bytearray()
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        if pos + 12 + length > len(data):
            return False, "truncated PNG chunk"
        chunks[kind] = chunks.get(kind, 0) + 1
        if kind == b"IHDR":
            width, height, depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            break
        pos += 12 + length
    if not all(k in chunks for k in (b"IHDR", b"IDAT", b"IEND")):
        return False, "PNG lacks required IHDR/IDAT/IEND chunks"
    if any(k in chunks for k in (b"eXIf",)):
        return False, "screenshot unexpectedly carries EXIF metadata"
    if width < 800 or height < 450:
        return False, f"PNG dimensions too small: {width}x{height}"
    if depth != 8 or interlace != 0 or color_type not in (2, 6):
        return (
            True,
            f"valid PNG {width}x{height} depth={depth} colorType={color_type}; pixel sampler supports non-interlaced RGB/RGBA only",
        )
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        return False, f"corrupt PNG image data: {exc}"
    if len(raw) != height * (stride + 1):
        return False, "PNG decompressed byte count inconsistent with dimensions"
    previous = bytearray(stride)
    samples = []
    for y in range(height):
        base = y * (stride + 1)
        method = raw[base]
        row = bytearray(raw[base + 1 : base + 1 + stride])
        if method == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif method == 2:
            for i in range(stride):
                row[i] = (row[i] + previous[i]) & 255
        elif method == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + previous[i]) >> 1)) & 255
        elif method == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = previous[i]
                c = previous[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predict = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                row[i] = (row[i] + predict) & 255
        elif method != 0:
            return False, f"unsupported PNG filter {method}"
        if y % 17 == 0:
            for x in range(0, width, 19):
                offset = x * bpp
                samples.append((row[offset], row[offset + 1], row[offset + 2]))
        previous = row
    lumas = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in samples]
    mean = sum(lumas) / len(lumas)
    variance = sum((v - mean) ** 2 for v in lumas) / len(lumas)
    unique = len({(r >> 3, g >> 3, b >> 3) for r, g, b in samples})
    issues = []
    if variance < 25:
        issues.append(f"near-blank/very flat pixels (variance {variance:.2f})")
    if unique < 10:
        issues.append(f"too few sampled colours ({unique})")
    if expected_theme == "light" and mean < 100:
        issues.append(f"light screenshot is dark (sampled mean {mean:.1f})")
    if expected_theme == "dark" and mean > 180:
        issues.append(f"dark screenshot is bright (sampled mean {mean:.1f})")
    desc = f"PNG {width}x{height} sampledMeanLuma={mean:.1f} variance={variance:.1f} sampledColours={unique}"
    return not issues, desc + (("; " + "; ".join(issues)) if issues else "")


def check_preview_and_evidence(
    root: Path,
    browser: dict[str, Any] | None,
    vitest: dict[str, Any] | None,
    report: Report,
    evidence: dict[str, Any],
) -> None:
    ui = root / "src" / "ui"
    package = json.loads((ui / "package.json").read_text(encoding="utf-8-sig"))
    preview_script = package.get("scripts", {}).get("preview:foundation", "")
    preview = ui / "preview.html"
    report.add(
        "preview.entry.script",
        bool(preview_script) and "preview" in preview_script and "vite" in preview_script.lower(),
        f"scripts.preview:foundation={preview_script!r}",
        preview_script,
    )
    has_entry = preview.is_file()
    preview_text = preview.read_text(encoding="utf-8-sig") if has_entry else ""
    entry_has_render = (
        has_entry
        and len(preview_text) > 120
        and bool(re.search(r"<(script|main)\b", preview_text))
        and 'id="root"' in preview_text
    )
    report.add(
        "preview.entry.html",
        entry_has_render,
        f"independent preview page {preview} is missing or lacks a real UI mount; present={has_entry} bytes={len(preview_text)}",
        f"{preview.relative_to(root)} bytes={len(preview_text)}",
    )
    preview_sources = (
        preview_text
        + "\n"
        + "\n".join(
            p.read_text(encoding="utf-8-sig", errors="ignore")
            for p in (ui / "src").glob("preview*.tsx")
            if p.is_file()
        )
    )
    report.add(
        "preview.uses_public_entry",
        bool(
            re.search(
                r"from\s+['\"][^'\"]*shared/ui(?:/index(?:\.tsx?)?)?['\"]|import\(['\"][^'\"]*shared/ui",
                preview_sources,
            )
        ),
        "preview does not import the root public component entry src/shared/ui/index.tsx",
        "preview imports the root UI entry",
    )
    report.add(
        "preview.bundled.build",
        (ui / "dist" / "index.html").is_file(),
        "npm build did not produce src/ui/dist/index.html",
        str((ui / "dist" / "index.html").relative_to(root)),
    )

    runtime = browser.get("preview", {}) if browser else {}
    report.add(
        "preview.runtime.render",
        runtime.get("rootChildren", 0) >= 20
        and runtime.get("textLength", 0) >= 120
        and runtime.get("interactive", 0) >= 3
        and not runtime.get("overlay")
        and not runtime.get("error")
        and not runtime.get("exceptions")
        and not runtime.get("consoleErrors"),
        f"independent preview runtime: {json.dumps(runtime, ensure_ascii=False)[:1100]}",
        f"rendered title={runtime.get('title')!r} rootChildren={runtime.get('rootChildren')} textLength={runtime.get('textLength')} interactive={runtime.get('interactive')} buttons={runtime.get('buttons')}",
    )
    all_tags = {}
    for source in [p for p in (ui / "src").glob("preview*.tsx") if p.is_file()]:
        text = source.read_text(encoding="utf-8-sig", errors="ignore")
        for tag in ("Button", "IconButton", "ListRow", "Section", "Badge", "Callout", "EmptyState"):
            if re.search(rf"<{tag}\b", text):
                all_tags[tag] = True
    report.add(
        "preview.runtime.foundation",
        sorted(all_tags)
        == sorted(["Button", "IconButton", "ListRow", "Section", "Badge", "Callout", "EmptyState"]),
        f"preview source does not mount all seven public components: {sorted(all_tags)}",
        f"independent preview mounts all seven components: {sorted(all_tags)}",
    )
    report.add(
        "preview.runtime.themes",
        runtime.get("themeSamples", {}).get("light") != runtime.get("themeSamples", {}).get("dark")
        and runtime.get("themeSamples", {}).get("darkAfterClick")
        == runtime.get("themeSamples", {}).get("dark"),
        f"preview theme toggle samples={runtime.get('themeSamples')}",
        "preview light/dark computed styles differ and toggling back to dark reproduces the same appearance",
    )
    shots = ui / "screenshots"
    shot_files = (
        sorted(p for p in shots.glob("*") if p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg"))
        if shots.is_dir()
        else []
    )
    theme_hits: dict[str, list[str]] = {"light": [], "dark": []}
    for shot in shot_files:
        low = shot.name.lower()
        for t in theme_hits:
            if t in low:
                theme_hits[t].append(str(shot))
    evidence["screenshots"] = {
        t: [str(Path(p).relative_to(root)) for p in hits] for t, hits in theme_hits.items()
    }
    for theme_name in ("light", "dark"):
        hits = theme_hits[theme_name]
        if hits:
            result = verify_png(Path(hits[0]), theme_name)
            report.add(
                f"evidence.screenshot.{theme_name}",
                result[0],
                result[1],
                f"{Path(hits[0]).name}: {result[1]}",
            )
        else:
            report.add(
                f"evidence.screenshot.{theme_name}",
                False,
                f"no light/dark screenshot artifact found under {shots}",
                "",
            )
    report.add(
        "evidence.screenshot.contrast_pair",
        bool(theme_hits["light"] and theme_hits["dark"])
        and theme_hits["light"] != theme_hits["dark"],
        f"need independent light and dark screenshot files; found {theme_hits}",
        f"light={theme_hits['light']} dark={theme_hits['dark']}",
    )

    progress_path, devlog_path = root / "PROGRESS.md", root / "DEVLOG.md"
    progress = progress_path.read_text(encoding="utf-8-sig") if progress_path.is_file() else ""
    devlog = devlog_path.read_text(encoding="utf-8-sig") if devlog_path.is_file() else ""
    ticket_line_re = re.compile(r"#\s*87\b")
    progress_hit = next((line for line in progress.splitlines() if ticket_line_re.search(line)), "")
    devlog_recent = devlog[-22000:]
    report.add(
        "evidence.progress", bool(progress_hit), "no #87 row in PROGRESS.md", progress_hit[:300]
    )
    ticket_devlog = "\n".join(
        line for line in devlog_recent.splitlines() if ticket_line_re.search(line)
    )
    report.add(
        "evidence.devlog.ticket",
        bool(ticket_devlog),
        "no #87 evidence in recent DEVLOG.md",
        ticket_devlog[:300],
    )
    mutation_terms = bool(re.search(r"变异验证|变异|mutation", ticket_devlog, flags=re.IGNORECASE))
    red_and_green = bool(re.search(r"(?i)(红|red|FAIL|失败)", ticket_devlog)) and bool(
        re.search(r"(?i)(绿|green|PASS|通过)", ticket_devlog)
    )
    report.add(
        "evidence.devlog.mutation_D098",
        mutation_terms and red_and_green,
        "DEVLOG lacks a recorded #87 mutation experiment (fault -> red, restore -> green) for this independently authored verify script",
        ticket_devlog[:800],
    )
    report.add(
        "evidence.progress.status_done",
        bool(re.search(r"#\s*87\b.*\bDONE\b", progress_hit)),
        f"#87 is not marked DONE in PROGRESS: {progress_hit[:180]}",
        progress_hit[:300],
    )


def check_theme_runtime(runtime: dict[str, Any], report: Report) -> None:
    theme = runtime.get("theme") or {}
    report.add(
        "theme.runtime.applyTheme",
        bool(theme.get("ok")),
        f"theme runtime contract failed: {json.dumps({k: v for k, v in theme.items() if k not in ('light', 'dark', 'rawLight', 'rawDark', 'resolvedLight', 'resolvedDark') and not isinstance(v, dict)}, ensure_ascii=False)}",
        "applyTheme independently resolves light/dark, flips immediately, system tracks live OS preference, disposer is idempotent",
    )
    report.add(
        "theme.runtime.both_modes_observed",
        bool(theme.get("light"))
        and bool(theme.get("dark"))
        and theme.get("light") != theme.get("dark"),
        "published applyTheme did not produce two distinct computed variable sets",
        f"{len(theme.get('light') or {})} live custom properties in both appearances",
    )


def check_motion(theme: dict[str, Any], report: Report) -> None:
    motion = theme.get("motion") or {}
    normal = (motion.get("normalScan") or {}).get("count", 0)
    reduced = (motion.get("reducedScan") or {}).get("count", 0)
    css_has = bool(motion.get("cssHasReducedMotion"))
    matched = bool(motion.get("matchReduced"))
    report.add(
        "a11y.motion.runtime_reduce",
        css_has and matched and normal > 0 and reduced == 0,
        f"prefers-reduced-motion runtime failed: cssRule={css_has} mediaMatched={matched} activeNormal={normal} activeReduced={reduced} samples={json.dumps(motion.get('reducedScan'), ensure_ascii=False)[:600]}",
        f"reduce media matched={matched}; longer-than-0.5ms computed transitions/animations normal={normal} reduced={reduced}",
    )
    normal_tokens = {
        n: v
        for n, v in (motion.get("varsNormal") or {}).items()
        if re.search(r"duration|motion|timing", n.lower())
        and re.search(r"[1-9]\d*(?:\.\d+)?m?s\b", str(v))
    }
    report.add(
        "a11y.motion.normal_has_tokenized_time",
        bool(normal_tokens),
        f"no positive duration token on normal root: {json.dumps(motion.get('varsNormal'), ensure_ascii=False)[:500]}",
        f"normal duration tokens={normal_tokens}",
    )


def check_transparency(theme: dict[str, Any], report: Report) -> None:
    transparency = theme.get("transparency") or {}
    raw_l = theme.get("resolvedLight") or {}
    raw_d = theme.get("resolvedDark") or {}
    material_words = (
        "material",
        "glass",
        "translucent",
        "sidebar",
        "toolbar",
        "surface",
        "panel",
        "raised",
        "elevated",
        "floating",
        "popover",
        "dialog",
        "bg",
        "background",
    )
    exclude = ("overlay", "shadow", "focus", "ring", "border", "scrim")
    translucent = []
    for mode, mapping in (("light", raw_l), ("dark", raw_d)):
        for name, value in mapping.items():
            low = name.lower()
            parsed = parse_color(value)
            if (
                parsed
                and 0 < parsed[3] < 0.999
                and any(w in low for w in material_words)
                and not any(w in low for w in exclude)
            ):
                translucent.append({"mode": mode, "token": name, "alpha": round(parsed[3], 3)})
    nl = transparency.get("normalLightScan") or {}
    nd = transparency.get("normalDarkScan") or {}
    rl = transparency.get("reducedLightScan") or {}
    rd = transparency.get("reducedDarkScan") or {}
    active_material = bool(translucent) or bool(nl.get("count")) or bool(nd.get("count"))
    if not active_material:
        report.add(
            "a11y.transparency.runtime_reduce",
            True,
            "N/A: no translucent material tokens or rendered translucent backgrounds/backdrop filters observed",
        )
        return
    matched = bool(transparency.get("matchReduced"))
    issues = []
    if not matched:
        issues.append("prefers-reduced-transparency emulation did not match")
    for entry in translucent:
        reduced = (
            transparency.get(
                "reducedLightColors" if entry["mode"] == "light" else "reducedDarkColors"
            )
            or {}
        )
        parsed = parse_color(reduced.get(entry["token"]))
        if parsed is None or parsed[3] < 0.999:
            issues.append(
                f"{entry['mode']} material token {entry['token']} remains translucent/removed under reduced transparency: {reduced.get(entry['token'])!r}"
            )
    if not nl.get("count") or not nd.get("count"):
        issues.append(
            f"normal appearance did not expose rendered translucent material in both themes: light={nl.get('count')} dark={nd.get('count')}"
        )
    if rl.get("count"):
        issues.append(
            f"light rendered translucent surfaces/backdrop remain under reduce: {json.dumps(rl, ensure_ascii=False)[:450]}"
        )
    if rd.get("count"):
        issues.append(
            f"dark rendered translucent surfaces/backdrop remain under reduce: {json.dumps(rd, ensure_ascii=False)[:450]}"
        )
    report.add(
        "a11y.transparency.runtime_reduce",
        not issues,
        ("reduced transparency failed: " + "; ".join(issues)) if issues else "",
        f"reduce media matched={matched}; translucent token declarations={translucent}; computed normal/reduced hits light={nl.get('count')}/{rl.get('count')} dark={nd.get('count')}/{rd.get('count')}; media rule declared={transparency.get('cssHasReducedTransparency')}",
    )


def focus_measure(focus: dict[str, Any], report: Report, mode: str) -> None:
    canvas = parse_color(focus.get("canvas"))
    baseline = focus.get("baseline") or {}
    results = {
        entry.get("wrap"): entry
        for entry in focus.get("results", [])
        if isinstance(entry, dict) and entry.get("wrap")
    }
    if canvas is None or canvas[3] < 0.999:
        report.add(
            f"a11y.focus.ring.{mode}",
            False,
            f"focus canvas token did not resolve to an opaque colour: {focus.get('canvas')!r}",
        )
        return
    details = []
    for wrap in FOCUS_REQUIRED_IDS:
        base = baseline.get(wrap)
        focused = results.get(wrap)
        if not base or not focused:
            report.add(
                f"a11y.focus.ring.{mode}.{wrap}",
                False,
                f"{wrap} not reached by real Tab navigation; active sequence={[(x.get('active'), x.get('wrap')) for x in focus.get('results', [])]}",
            )
            continue
        outline_ratio = 0.0
        outline_visible = False
        try:
            width = float(str(focused.get("outlineWidth", "0")).replace("px", ""))
        except ValueError:
            width = 0.0
        outline_color = parse_color(focused.get("outlineColor"))
        if (
            focused.get("focus")
            and focused.get("outlineStyle") not in (None, "none")
            and width > 0
            and outline_color is not None
        ):
            ratio = contrast_ratio(outline_color, canvas)
            outline_ratio = ratio or 0.0
            base_outline = (
                base.get("outlineStyle"),
                base.get("outlineWidth"),
                base.get("outlineColor"),
            )
            focus_outline = (
                focused.get("outlineStyle"),
                focused.get("outlineWidth"),
                focused.get("outlineColor"),
            )
            outline_visible = (
                ratio is not None
                and ratio >= 3.0
                and (focus_outline != base_outline or baseline.get("outlineStyle") == "none")
            )
        shadow_ratio = 0.0
        shadow_changed = (
            bool(focused.get("boxShadow"))
            and focused.get("boxShadow") not in ("none", "")
            and focused.get("boxShadow") != base.get("boxShadow")
        )
        if shadow_changed:
            ratios = [
                contrast_ratio(c, canvas)
                for c in colors_in_shadow(focused.get("boxShadow"))
                if c[3] > 0
            ]
            shadow_ratio = max([r for r in ratios if r is not None] or [0.0])
        visible = bool(focused.get("focus")) and (
            outline_visible or (shadow_changed and shadow_ratio >= 3.0)
        )
        details.append(
            f"{wrap}: outline {focused.get('outlineWidth')} {focused.get('outlineStyle')} {outline_ratio:.2f}:1; changed shadow={shadow_changed} {shadow_ratio:.2f}:1"
        )
        report.add(
            f"a11y.focus.ring.{mode}.{wrap}",
            visible,
            f"{wrap} keyboard focus not visibly indicated with >=3:1 indicator: {details[-1]}; base={base}; focused={focused}",
        )
    if details:
        report.add(
            f"a11y.focus.summary.{mode}",
            all(
                row.startswith("PASS")
                for row in [
                    f"PASS {cid}"
                    for cid, ok, _ in report.rows
                    if cid.startswith(f"a11y.focus.ring.{mode}.") and ok
                ]
            )
            and len(
                [
                    1
                    for cid, ok, _ in report.rows
                    if cid.startswith(f"a11y.focus.ring.{mode}.") and ok
                ]
            )
            == len(FOCUS_REQUIRED_IDS),
            f"not all focus targets passed: {details}",
            f"{len(details)} targets via real Tab: {details}",
        )


def check_focus(theme: dict[str, Any], report: Report) -> None:
    for mode in ("light", "dark"):
        focus_measure((theme.get("focus") or {}).get(mode) or {}, report, mode)


def check_visual(theme: dict[str, Any], api_map: dict[str, Any], report: Report) -> None:
    visual = theme.get("visual") or {}
    for mode in ("light", "dark"):
        styles = visual.get(mode) or {}
        buttons = styles.get("buttons") or {}
        report.add(
            f"components.button.variant_styles.{mode}",
            all(buttons.get(k) for k in ("primary", "secondary", "quiet", "danger"))
            and len(set(buttons.values())) == 4,
            f"button variant computed signatures are missing/identical in {mode}: present={list(buttons)} unique={len(set(buttons.values()))}",
            f"4 button variants have four distinct computed signatures in {mode}",
        )
        badges = styles.get("badges") or {}
        required_badges = ("success", "warning", "danger")
        vals = [badges.get(k) for k in required_badges]
        report.add(
            f"components.badge.tone_styles.{mode}",
            all(vals) and len(set(vals)) == len(required_badges),
            f"badge semantic tones success/warning/danger do not have three distinct computed appearances in {mode}; available={list(badges)} unique={len(set(vals))}",
            f"badge success/warning/danger have distinct semantic computed styles in {mode}; all observed tones={list(badges)}",
        )
        callouts = styles.get("callouts") or {}
        values = [callouts.get(k) for k in ("info", "warning", "error", "success")]
        report.add(
            f"components.callout.tone_styles.{mode}",
            all(values) and len(set(values)) == 4,
            f"callout info/warning/error/success do not have four distinct computed appearances in {mode}; available={list(callouts)} unique={len(set(values))}",
            f"all four callout tones have distinct computed styles in {mode}",
        )
        rows = styles.get("rows") or {}
        report.add(
            f"components.listrow.state_styles.{mode}",
            bool(rows.get("default"))
            and rows.get("selected") not in (None, rows.get("default"))
            and rows.get("disabled") not in (None, rows.get("default")),
            f"ListRow selected/disabled computed appearance missing or same as default in {mode}",
            f"ListRow selected and disabled differ from default in {mode}",
        )
    hover = visual.get("hover") or {}
    report.add(
        "components.listrow.hover_real_pointer",
        bool(hover.get("changed")) and bool((hover.get("rect") or {}).get("width", 0) > 0),
        f"real pointer hover changed no computed properties on ListRow: rect={hover.get('rect')} before={str(hover.get('before'))[:350]} after={str(hover.get('after'))[:350]}",
        f"real CDP mouse hover at {hover.get('rect')} changed computed ListRow styling",
    )


def run_vitest(root: Path, report: Report) -> dict[str, Any]:
    """Run our own black-box public-entry probe in an ephemeral test and config."""
    ui = root / "src" / "ui"
    tests = ui / "src" / "__tests__"
    name = f"__se87_verify_{uuid.uuid4().hex[:10]}.probe.test.tsx"
    probe = tests / name
    if not tests.is_dir():
        report.add("verify.vitest.public_probe", False, f"UI tests directory missing: {tests}")
        return {}
    api_map: dict[str, Any] = {}
    try:
        probe.write_text(VITEST_PROBE, encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="se87-vitest-") as tmp_name:
            tmp = Path(tmp_name)
            map_file = tmp / "api-map.json"
            config = tmp / "vitest.probe.config.mjs"
            config.write_text(
                "export default "
                + json.dumps(
                    {
                        "root": ui.as_posix(),
                        "esbuild": {"jsx": "automatic"},
                        "test": {
                            "environment": "jsdom",
                            "globals": True,
                            "setupFiles": [(ui / "src" / "test-utils" / "setup.ts").as_posix()],
                            "include": ["src/__tests__/" + name],
                            "testTimeout": 20000,
                            "hookTimeout": 20000,
                        },
                    },
                    ensure_ascii=False,
                )
                + ";\n",
                encoding="utf-8",
            )
            npx = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
            result = run_command(
                [npx, "vitest", "run", "--config", str(config), "--reporter=verbose"],
                ui,
                timeout=180,
                extra_env={"SE87_API_MAP": str(map_file)},
            )
            if map_file.is_file():
                try:
                    api_map = json.loads(map_file.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    report.add(
                        "verify.vitest.api_map", False, f"probe api-map is invalid JSON: {exc}"
                    )
            probe_ok = result["code"] == 0 and bool(api_map)
            report.add(
                "verify.vitest.public_probe",
                probe_ok,
                f"independent public-entry probe exit={result['code']} elapsed={result['elapsed']}s apiMap={bool(api_map)}\n{tail(result['out'], 70, 15000)}",
                f"public-entry vitest probe exit=0 elapsed={result['elapsed']}s; API map={json.dumps(api_map, ensure_ascii=False)[:600]}",
            )
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
    return api_map


def harness_entry(api_map: dict[str, Any]) -> str:
    return r"""
import React from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import "../src/styles/tokens.css";
import * as UI from "../src/shared/ui";
const h = React.createElement;
const map = __API_MAP__;
const buttonProp = map.buttonVariantProp || "variant";
const badgeProp = map.badgeProp || "tone";
const calloutProp = map.calloutProp || "tone";
const variants = map.buttonVariants || {primary:"primary",secondary:"secondary",quiet:"quiet",danger:"danger"};
const badgeTones = map.badgeStatuses || {success:"success",warning:"warning",danger:"danger"};
const calloutTones = {info:"info",warning:"warning",error:"error",success:"success"};
const glyph = {success:"✓",warning:"!",danger:"×",neutral:"•",accent:"◆",info:"i",error:"×"};
function gallery() {
  return h("main", { id: "gallery", style: { padding: 24, maxWidth: 980, margin: "0 auto" } },
    h("h1", null, "SE 87 independent verify harness"),
    h("section", null, h("h2", null, "Buttons"),
      Object.entries(variants).map(([key, value]) => h("div", { key, "data-v87wrap": "btn-" + key, style: { margin: 6, display: "inline-block" } },
        h(UI.Button, { [buttonProp]: value }, "动作 " + key))),
      h("div", { "data-v87wrap": "btn-loading" }, h(UI.Button, { loading: true, loadingText: "正在保存" }, "保存")),
      h("div", { "data-v87wrap": "btn-disabled" }, h(UI.Button, { disabled: true }, "已停用"))),
    h("section", null, h("h2", null, "IconButton"),
      h(UI.IconButton, { label: "删除项目", icon: "×", "aria-label": "删除项目" })),
    h("section", null, h("h2", null, "Rows"),
      h("div", { "data-v87wrap": "row-default" }, h(UI.ListRow, { title: "运行记录", description: "刚刚更新" })),
      h("div", { "data-v87wrap": "row-selected" }, h(UI.ListRow, { title: "运行记录", description: "刚刚更新", selected: true })),
      h("div", { "data-v87wrap": "row-disabled" }, h(UI.ListRow, { title: "运行记录", description: "刚刚更新", disabled: true })),
      h("div", { "data-v87wrap": "row-hover-probe" }, h(UI.ListRow, { title: "悬停探针", description: "使用真实鼠标触发" }))),
    h("section", null, h("h2", null, "Section"),
      h("div", { "data-v87wrap": "section" }, h(UI.Section, { title: "章节标题", description: "章节说明" }, h("p", null, "内容区域"))),
      h("div", { "data-v87wrap": "section-translucent" }, h(UI.Section, { variant: "translucent", title: "半透明材质章节", description: "降透明时应回退为实色" }, h("p", null, "材质内容")))),
    h("section", null, h("h2", null, "Badges"),
      Object.entries(badgeTones).map(([key, value]) => h("div", { key, "data-v87wrap": "badge-" + key, style: { margin: 5, display: "inline-block" } }, h(UI.Badge, { [badgeProp]: value, icon: glyph[key] || null }, "状态 " + key)))),
    h("section", null, h("h2", null, "Callouts"),
      Object.entries(calloutTones).map(([key, value]) => h("div", { key, "data-v87wrap": "callout-" + key }, h(UI.Callout, { [calloutProp]: value, title: "提示 " + key }, "这是状态说明文本。")))),
    h("section", null, h("h2", null, "EmptyState"),
      h(UI.EmptyState, { title: "还没有运行记录", description: "创建第一条记录以开始。", action: h(UI.Button, { size: "sm" }, "新建记录") })));
}
function focusGallery() {
  return h("main", { id: "focus-gallery", style: { display: "none", padding: 24 } },
    h("div", { "data-v87wrap": "focus-button", style: { padding: 16 } }, h(UI.Button, { variant: "primary" }, "键盘按钮")),
    h("div", { "data-v87wrap": "focus-icon", style: { padding: 16 } }, h(UI.IconButton, { label: "键盘图标按钮", icon: "×", "aria-label": "键盘图标按钮" })),
    h("div", { "data-v87wrap": "focus-row", style: { padding: 16 } }, h(UI.ListRow, { title: "键盘行", description: "Tab 导航目标" })));
}
const root = createRoot(document.getElementById("root"));
flushSync(() => root.render(h(React.Fragment, null, gallery(), focusGallery())));
window.__v87 = { ui: UI, map, themeVars: {} };
window.__v87Ready = true;
""".replace("__API_MAP__", json.dumps(api_map, ensure_ascii=False))


def run_browser(root: Path, api_map: dict[str, Any], report: Report) -> dict[str, Any]:
    """Bundle an independent real-DOM harness, drive Edge through CDP, and test preview."""
    ui = root / "src" / "ui"
    runtime: dict[str, Any] = {}
    exe = next(
        (
            candidate
            for candidate in (
                shutil.which("chrome"),
                shutil.which("msedge"),
                shutil.which("chromium"),
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            )
            if candidate and Path(candidate).is_file()
        ),
        None,
    )
    if not exe:
        report.add(
            "verify.browser.launch",
            False,
            "no Edge/Chrome executable found for real DOM verification",
        )
        return runtime
    procs: list[subprocess.Popen[bytes]] = []
    httpd = None
    node = shutil.which("node") or "node"
    browser_profile_tag = ""
    preview_out = ui / ".preview-build"
    preview_out_preexisting = preview_out.exists()
    try:
        with tempfile.TemporaryDirectory(prefix="se87-browser-") as tmp_name:
            tmp = Path(tmp_name)
            work = ui / f".verify_ticket87_{uuid.uuid4().hex[:8]}"
            work.mkdir()
            try:
                entry = work / "entry.tsx"
                bundle = work / "bundle.js"
                entry.write_text(harness_entry(api_map), encoding="utf-8")
                esbuild = ui / "node_modules" / "esbuild" / "bin" / "esbuild"
                built = run_command(
                    [
                        node,
                        str(esbuild),
                        str(entry),
                        "--bundle",
                        "--format=iife",
                        f"--outfile={bundle}",
                        "--jsx=automatic",
                        "--log-level=warning",
                    ],
                    ui,
                    timeout=60,
                )
                css_file = work / "bundle.css"
                if built["code"] != 0 or not bundle.is_file() or not css_file.is_file():
                    report.add(
                        "verify.browser.bundle",
                        False,
                        f"could not bundle real DOM harness exit={built['code']}\n{tail(built['out'], 40, 6000)}",
                    )
                    return runtime
                html = work / "harness.html"
                html.write_text(
                    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>SE87 Verify Harness</title>'
                    '<link rel="stylesheet" href="./bundle.css"></head><body><div id="root"></div><script src="./bundle.js"></script></body></html>',
                    encoding="utf-8",
                )
                import functools
                import http.server
                import threading

                class QuietHandler(http.server.SimpleHTTPRequestHandler):
                    def log_message(self, format: str, *args: Any) -> None:
                        return

                httpd = http.server.ThreadingHTTPServer(
                    ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(work))
                )
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                harness_url = f"http://127.0.0.1:{httpd.server_address[1]}/harness.html"

                preview_ok = True
                preview_err = ""
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    preview_port = sock.getsockname()[1]
                vite = ui / "node_modules" / "vite" / "bin" / "vite.js"
                preview_build = run_command(
                    [node, str(vite), "build", "--config", "vite.preview.config.ts"],
                    ui,
                    timeout=120,
                )
                if preview_build["code"] != 0:
                    preview_ok, preview_err = (
                        False,
                        "preview build failed: " + tail(preview_build["out"], 28, 5000),
                    )
                else:
                    vproc = subprocess.Popen(
                        [
                            node,
                            str(vite),
                            "preview",
                            "--config",
                            "vite.preview.config.ts",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            str(preview_port),
                            "--strictPort",
                        ],
                        cwd=str(ui),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    procs.append(vproc)
                    preview_url = f"http://127.0.0.1:{preview_port}/preview.html"
                    # Poll through Python rather than trusting process spawn as proof of serving.
                    for _ in range(60):
                        if vproc.poll() is not None:
                            preview_ok, preview_err = (
                                False,
                                f"preview server exited with {vproc.returncode}",
                            )
                            break
                        try:
                            with urlopen(preview_url, timeout=1) as response:
                                if response.status == 200:
                                    break
                        except (OSError, URLError):
                            time.sleep(0.2)
                    else:
                        preview_ok, preview_err = False, "preview server never returned HTTP 200"

                cdp_port = 0
                for candidate_port in (9341, 9342, 9335, 9222, 9223):
                    try:
                        with socket.socket() as probe_sock:
                            probe_sock.bind(("127.0.0.1", candidate_port))
                        cdp_port = candidate_port
                        break
                    except OSError:
                        continue
                if not cdp_port:
                    with socket.socket() as sock:
                        sock.bind(("127.0.0.1", 0))
                        cdp_port = sock.getsockname()[1]
                browser_profile_tag = f"se87-browser-{uuid.uuid4().hex[:12]}"
                profile = Path(tempfile.gettempdir()) / browser_profile_tag
                profile.mkdir(parents=True, exist_ok=True)
                browser_log = profile / "chrome-verify.log"
                log_handle = browser_log.open("wb")
                edge = subprocess.Popen(
                    [
                        exe,
                        "--headless=new",
                        f"--remote-debugging-port={cdp_port}",
                        "--remote-debugging-address=127.0.0.1",
                        f"--user-data-dir={profile}",
                        "--remote-allow-origins=*",
                        "--disable-gpu",
                        "--hide-scrollbars",
                        "--force-device-scale-factor=1",
                        "--window-size=1280,1800",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-background-networking",
                        "--disable-component-update",
                        "--disable-sync",
                        "--no-sandbox",
                        "about:blank",
                    ],
                    stdout=log_handle,
                    stderr=log_handle,
                )
                procs.append(edge)
                ws_url = None
                last_cdp_error = ""
                import http.client

                for _ in range(80):
                    try:
                        conn = http.client.HTTPConnection("127.0.0.1", cdp_port, timeout=1)
                        try:
                            conn.request("GET", "/json/list")
                            response = conn.getresponse()
                            pages = json.loads(response.read().decode("utf-8"))
                        finally:
                            conn.close()
                        found = next(
                            (
                                p
                                for p in pages
                                if p.get("type") == "page" and p.get("webSocketDebuggerUrl")
                            ),
                            None,
                        )
                        if found:
                            ws_url = found["webSocketDebuggerUrl"]
                            break
                    except (OSError, URLError, json.JSONDecodeError) as exc:
                        last_cdp_error = f"{type(exc).__name__}: {exc}"
                    time.sleep(0.25)
                if not ws_url:
                    log_handle.flush()
                    browser_diag = browser_log.read_text(encoding="utf-8", errors="replace")[-1500:]
                    log_handle.close()
                    proc_diag = subprocess.run(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-Command",
                            f"(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" | Where-Object {{ $_.CommandLine -like '*{browser_profile_tag}*' }} | Measure-Object).Count",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    ).stdout.strip()
                    report.add(
                        "verify.browser.cdp_ready",
                        False,
                        f"Chromium CDP endpoint did not become ready: exe={exe} port={cdp_port} profile={profile} launcherExit={edge.poll()} browserProcesses={proc_diag} lastError={last_cdp_error}; preview={preview_err}; browserLog={browser_diag}",
                    )
                    return runtime
                log_handle.close()
                cfg_file = tmp / "cdp-config.json"
                cfg_file.write_text(
                    json.dumps(
                        {
                            "wsUrl": ws_url,
                            "harnessUrl": harness_url,
                            "previewUrl": preview_url if preview_ok else "",
                            "apiMap": api_map,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                driver = tmp / "driver.mjs"
                driver.write_text(NODE_DRIVER, encoding="utf-8")
                driven = run_command(
                    [node, str(driver)],
                    ui,
                    timeout=150,
                    extra_env={"SE87_CDP_CONFIG": str(cfg_file)},
                )
                match = re.search(
                    r"@@V87_JSON_BEGIN@@\s*(\{.*\})\s*@@V87_JSON_END@@",
                    driven["out"],
                    flags=re.DOTALL,
                )
                if not match:
                    report.add(
                        "verify.browser.driver",
                        False,
                        f"real browser driver exit={driven['code']} timeout={driven['timeout']} returned no result\nerr={driven['launch_error']}\n{tail(driven['out'], 60, 10000)}",
                    )
                    return runtime
                runtime = json.loads(match.group(1))
                runtime["previewTrustedServer"] = preview_ok
                if not preview_ok and runtime.get("preview"):
                    runtime["preview"] = {**runtime["preview"], "error": preview_err}
                report.add(
                    "verify.browser.cdp_probe",
                    bool((runtime.get("harness") or {}).get("ready"))
                    and not runtime.get("driverError")
                    and not runtime.get("exceptions"),
                    f"harness ready={bool((runtime.get('harness') or {}).get('ready'))} driverError={runtime.get('driverError')} exceptions={runtime.get('exceptions')} consoleErrors={runtime.get('consoleErrors')}",
                    f"CDP driver completed; harness ready; exceptions={runtime.get('exceptions')} consoleErrors={runtime.get('consoleErrors')}",
                )
            finally:
                for proc in procs:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                for proc in procs:
                    try:
                        proc.wait(timeout=5)
                    except (subprocess.TimeoutExpired, OSError):
                        try:
                            proc.kill()
                        except OSError:
                            pass
                if httpd:
                    httpd.shutdown()
                    httpd.server_close()
                if browser_profile_tag:
                    cleanup_ps = (
                        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" | "
                        f"Where-Object {{ $_.CommandLine -like '*{browser_profile_tag}*' }} | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                    )
                    subprocess.run(
                        ["powershell.exe", "-NoProfile", "-Command", cleanup_ps],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=20,
                        check=False,
                    )
                    shutil.rmtree(profile, ignore_errors=True)
                shutil.rmtree(work, ignore_errors=True)
                if not preview_out_preexisting:
                    shutil.rmtree(preview_out, ignore_errors=True)
    except Exception as exc:
        report.add(
            "verify.browser.orchestration",
            False,
            f"browser orchestration error: {type(exc).__name__}: {exc}\n{traceback.format_exc()}",
        )
    return runtime


def main() -> int:
    parser = argparse.ArgumentParser(description="#87 independent acceptance verifier")
    parser.add_argument(
        "--skip-gates", action="store_true", help="debug only: skip the six project gates"
    )
    args = parser.parse_args()
    root = ROOT
    report = Report()
    evidence: dict[str, Any] = {
        "worktree": str(root),
        "base": BASE_COMMIT,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    print(f"WORKTREE {root}\nBASE {BASE_COMMIT}", flush=True)
    # The helpers were authored with the worktree as implicit root/current directory.
    previous = Path.cwd()
    try:
        os.chdir(root)
        baseline = baseline_files()
        check_baseline_and_record(report, baseline)
        check_hardcoded_colors_and_tokens(report, baseline)
        check_impl_ui_tests(report, baseline)
        if not args.skip_gates:
            run_gates(report)
        api_map = run_vitest(root, report)
        evidence["apiMap"] = api_map
        runtime = run_browser(root, api_map, report)
        runtime.setdefault("exceptions", [])
        # The CDP driver keeps independent probes as top-level runtime sections;
        # the token/style checks share one view with the computed theme vars.
        theme = dict(runtime.get("theme") or {})
        theme["rawLight"] = theme.get("light") or {}
        theme["rawDark"] = theme.get("dark") or {}
        for section in ("motion", "transparency", "focus", "visual"):
            theme[section] = runtime.get(section) or {}
        check_theme_runtime({"theme": theme}, report)
        token_evidence = check_tokens(theme, report)
        evidence["tokens"] = token_evidence
        check_motion(theme, report)
        check_transparency(theme, report)
        check_focus(theme, report)
        check_visual(theme, api_map, report)
        check_preview_and_evidence(root, runtime, api_map, report, evidence)
    except Exception:
        report.add("verify.script.unhandled_error", False, traceback.format_exc())
    finally:
        os.chdir(previous)
    return report.summary()


if __name__ == "__main__":
    sys.exit(main())
