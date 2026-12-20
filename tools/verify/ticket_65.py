#!/usr/bin/env python3
"""#65 clean-clone-gate 独立黑盒验证（仅标准库）。

验收 BACKLOG #65：

1. ``tools/clean_clone_check.py`` 存在，并从 git ``HEAD`` 取干净副本到临时目录，
   不复制外层 ``.venv`` / ``node_modules`` / ``.se`` / ``runs`` 等忽略状态。
2. 干净副本里执行全部门禁：``uv sync --locked``、``npm ci``、UI build、
   ruff check/format、mypy、全量 ``pytest -q``、UI test。
3. 清空 provider/key 环境，用临时离线假 harness 冒烟 ``se --help`` /
   ``se run`` / ``se check`` / ``se seal`` / ``se gc --dry-run``；成功后打印
   ``CLEAN CLONE CHECK OK`` 并清理临时目录；失败输出原始错误并非零退出。

本验证只读外层仓库（除系统临时目录外），先做结构扫描，然后真实执行一次
``python tools/clean_clone_check.py``（允许 900 秒），并在隔离的临时根、
生效的系统临时根（``%LOCALAPPDATA%/Temp`` / ``/tmp``）的 ``se-c-*`` / ``t-*``
条目、以及脚本日志里的 ``exporting committed HEAD to <path>`` 路径上
检查成功/失败两条路径都不泄漏临时目录、不改动外层已跟踪文件。

当前 #65 未实现（脚本不存在）时必须失败退出 1。
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "clean_clone_check.py"
MARKER = "CLEAN CLONE CHECK OK"
MAIN_TIMEOUT_S = 900
FAILURE_TIMEOUT_S = 180
OUTPUT_TAIL_LINES = 20
FULL_OUTPUT_LIMIT = 120_000
RESIDUE_PRINT_LIMIT = 30
TEMP_ENTRY_PREFIXES = ("se-c-", "t-")
EXPORT_PATH_RE = re.compile(r"exporting committed HEAD to\s+(.+?)\s*$", re.IGNORECASE)

HOSTILE_ENV = {
    "SE_PROVIDER": "1",
    "ANTHROPIC_API_KEY": "verify-fake-anthropic-key",
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
    "DEEPSEEK_API_KEY": "verify-fake-deepseek-key",
    "OPENAI_API_KEY": "verify-fake-openai-key",
}

FAKE_PROJECT = """\
[project]
name = "clean-clone-failure-fixture"
version = "0.1.0"
requires-python = ">=3.13"
"""


def _record(failures: list[str], condition: bool, label: str) -> None:
    if condition:
        print(f"PASS: {label}", flush=True)
    else:
        print(f"FAIL: {label}", flush=True)
        failures.append(label)


def _kill_process_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    try:
        process.kill()
    except OSError:
        pass


def _run_process(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: int,
) -> tuple[int | None, str, str, bool]:
    try:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        return None, "", f"无法启动进程：{exc}", False
    timed_out = False
    try:
        raw_out, raw_err = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(process)
        try:
            raw_out, raw_err = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            raw_out, raw_err = process.communicate()
    stdout = raw_out.decode("utf-8", errors="replace")
    stderr = raw_err.decode("utf-8", errors="replace")
    return process.returncode, stdout, stderr, timed_out


def _print_block(title: str, text: str) -> None:
    if not text:
        return
    print(f"--- {title} ---")
    if len(text) <= FULL_OUTPUT_LIMIT:
        print(text)
        return
    head = FULL_OUTPUT_LIMIT // 6
    tail = FULL_OUTPUT_LIMIT - head
    print(text[:head])
    print(f"... [省略 {len(text) - FULL_OUTPUT_LIMIT} 字符] ...")
    print(text[-tail:])


def _print_tail(label: str, text: str, lines: int = OUTPUT_TAIL_LINES) -> None:
    content = [line for line in text.splitlines() if line.strip()]
    if not content:
        return
    print(f"--- {label}（末 {min(lines, len(content))} 行） ---")
    for line in content[-lines:]:
        print(line)


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _snapshot_repo() -> tuple[str, str, dict[str, str]]:
    head = _git("rev-parse", "HEAD").stdout.decode("utf-8", "replace").strip()
    status = _git("status", "--porcelain=v1", "--untracked-files=all").stdout.decode(
        "utf-8", "replace"
    )
    listed = _git("ls-files", "-z").stdout
    hashes: dict[str, str] = {}
    for raw in listed.split(b"\0"):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        try:
            hashes[relative] = hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
        except OSError as exc:
            hashes[relative] = f"<error:{exc}>"
    return head, status, hashes


def _snapshot_difference(
    before: tuple[str, str, dict[str, str]],
    after: tuple[str, str, dict[str, str]],
) -> list[str]:
    problems: list[str] = []
    if before[0] != after[0]:
        problems.append(f"HEAD changed: {before[0]} -> {after[0]}")
    if before[1] != after[1]:
        problems.append(f"git status changed:\nbefore:\n{before[1]}\nafter:\n{after[1]}")
    changed = sorted(
        path for path in set(before[2]) | set(after[2]) if before[2].get(path) != after[2].get(path)
    )
    if changed:
        problems.append("tracked file contents changed: " + ", ".join(changed[:20]))
    return problems


def _executable_source(source: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            del body[0]
            if not body:
                body.append(ast.Pass())
    return ast.unparse(tree)


def _flatten(text: str) -> str:
    lowered = re.sub(r"\\[nrt]", " ", text.lower())
    cleaned = re.sub(r"[\"'`,()\[\]{}\\]+", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _structural_checks(source: str, failures: list[str]) -> None:
    try:
        code = _executable_source(source)
    except SyntaxError as exc:
        _record(failures, False, f"clean_clone_check.py parses as Python: {exc}")
        code = source
    else:
        _record(failures, True, "clean_clone_check.py parses as Python")

    norm = _flatten(code)

    def has(pattern: str) -> bool:
        return re.search(pattern, norm) is not None

    def se_cmd(subcommand: str) -> str:
        return rf"(?<![a-z0-9])se[a-z_0-9]*\s+{re.escape(subcommand)}\b"

    _record(
        failures,
        has(r"(?<![a-z0-9])git\b")
        and has(r"\bhead\b")
        and has(r"\b(?:archive|clone|ls-tree|worktree)\b"),
        "clean copy comes from git HEAD (archive/clone/ls-tree/worktree)",
    )
    _record(
        failures,
        has(r"temporarydirectory|mkdtemp"),
        "creates the clean copy under a temporary directory",
    )
    _record(
        failures,
        has(r"temporarydirectory|rmtree"),
        "cleans up its temporary directory",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9-])sync\b") and has(r"--locked\b") and has(r"(?<![a-z0-9])uv\b"),
        "contains command uv sync --locked",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9])npm\b") and has(r"\bci\b"),
        "contains command npm ci",
    )
    _record(
        failures,
        has(r"src\s*/\s*ui\b"),
        "targets the src/ui frontend",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9])npm\b") and has(r"\bbuild\b"),
        "contains UI build command (npm ... run build)",
    )
    _record(
        failures,
        has(r"ruff[a-z_0-9]*\s+check\b"),
        "contains command ruff check",
    )
    _record(
        failures,
        has(r"ruff[a-z_0-9]*\s+format\b") and has(r"--check\b"),
        "contains command ruff format --check",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9])mypy\b") and has(r"src\s*/\s*se\b"),
        "contains command mypy src/se",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9])pytest\b") and has(r"pytest\b.{0,120}\s-q\b"),
        "contains full pytest -q command",
    )
    _record(
        failures,
        has(r"--no-sync\b"),
        "uv run gates use --no-sync",
    )
    bad_pytest = re.search(
        r"pytest\b.{0,120}(?:\s-m\b|\s--ignore\b|\s--deselect\b|\s-k\b)",
        norm,
    )
    _record(
        failures,
        bad_pytest is None,
        "pytest command has no marker exclusion (-m/--ignore/--deselect/-k)",
    )
    _record(
        failures,
        has(r"(?<![a-z0-9])npm[a-z_0-9]*\b.{0,120}\btest\b"),
        "contains UI test command (npm ... test)",
    )
    _record(
        failures,
        has(se_cmd("--help")),
        "smokes se --help",
    )
    _record(
        failures,
        has(se_cmd("run")) and has(r"--idea\b"),
        "smokes se run --idea",
    )
    _record(
        failures,
        has(se_cmd("check")),
        "smokes se check <run-id>",
    )
    _record(
        failures,
        has(se_cmd("seal")),
        "smokes se seal <run-id>",
    )
    _record(
        failures,
        has(se_cmd("gc")),
        "smokes se gc",
    )
    _record(
        failures,
        has(r"--runs-dir\b")
        and has(r"--all-sealed\b")
        and has(r"--dry-run\b")
        and has(r"--json\b")
        and has(r"\bdry_run\b")
        and has(r"\bdeleted\b")
        and has(r"\bskipped\b"),
        "se gc uses --runs-dir/--all-sealed/--dry-run/--json and checks "
        "dry_run/deleted/skipped JSON keys",
    )
    _record(
        failures,
        has(r"\bharness\b")
        and has(r"claude_bin\b")
        and has(r"claude_args\b")
        and has(r"\bdefault\b"),
        "writes temporary [harness] config with default/claude_bin/claude_args",
    )
    _record(
        failures,
        has(r"\benviron\b") or has(r"\benv\b\s*[=:]"),
        "constructs a sanitized subprocess environment",
    )
    key_match = re.search(r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}", source)
    _record(
        failures,
        key_match is None,
        "clean_clone_check.py contains no real API key literal",
    )
    bad_copy = False
    for line in code.splitlines():
        lowered = line.lower()
        copy_op = re.search(
            r"copytree|robocopy|rsync|xcopy|['\"]cp['\"]|cp\s+-[a-z]*a",
            lowered,
        )
        forbidden = re.search(r"\.venv|node_modules|\.se\b|\bruns\b", lowered)
        if copy_op and forbidden:
            bad_copy = True
            break
    _record(
        failures,
        not bad_copy,
        "does not copy outer .venv/node_modules/.se/runs into the clean copy",
    )


def _entries_under(root: Path) -> list[str]:
    entries = [str(path.relative_to(root)) for path in sorted(root.rglob("*"))]
    return entries[:RESIDUE_PRINT_LIMIT] + (
        [f"... 另有 {len(entries) - RESIDUE_PRINT_LIMIT} 项"]
        if len(entries) > RESIDUE_PRINT_LIMIT
        else []
    )


def _os_temp_roots() -> list[Path]:
    roots: list[Path] = []

    def add(path: Path) -> None:
        try:
            if not path.is_dir():
                return
            resolved = path.resolve()
        except OSError:
            return
        if resolved not in roots:
            roots.append(resolved)

    add(Path(tempfile.gettempdir()))
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            add(Path(local) / "Temp")
    else:
        add(Path("/tmp"))
    return roots


def _temp_prefix_snapshot() -> set[str]:
    entries: set[str] = set()
    for root in _os_temp_roots():
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if child.name.startswith(TEMP_ENTRY_PREFIXES):
                entries.add(f"{root}::{child.name}")
    return entries


def _logged_export_paths(text: str) -> list[Path]:
    paths: list[Path] = []
    for line in text.splitlines():
        match = EXPORT_PATH_RE.search(line)
        if match is None:
            continue
        raw = match.group(1).strip().strip("\"'")
        if raw:
            paths.append(Path(raw))
    return paths


def _check_os_temp_cleanup(
    failures: list[str],
    label: str,
    before: set[str],
    after: set[str],
    combined: str,
) -> None:
    leaked = sorted(after - before)
    _record(
        failures,
        not leaked,
        f"{label}: no new se-c-*/t-* entries remain under OS temp",
    )
    if leaked:
        print("FAIL leaked OS temp entries: " + ", ".join(leaked))
    export_paths = _logged_export_paths(combined)
    remaining = [str(path) for path in export_paths if os.path.lexists(str(path))]
    _record(
        failures,
        not remaining,
        f"{label}: {len(export_paths)} logged export path(s) removed"
        if export_paths
        else f"{label}: no export path left behind (no export path logged)",
    )
    if remaining:
        print("FAIL exported clone still exists: " + ", ".join(remaining))


def _main_env(work_parent: Path, child_tmp: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(HOSTILE_ENV)
    env["VIRTUAL_ENV"] = str(work_parent / "bogus-venv")
    env["PYTHONPATH"] = str(work_parent / "bogus-pythonpath")
    env["NODE_PATH"] = str(work_parent / "bogus-node-path")
    env["TMP"] = str(child_tmp)
    env["TEMP"] = str(child_tmp)
    env["TMPDIR"] = str(child_tmp)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _failure_fixture_env(fail_tmp: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["TMP"] = str(fail_tmp)
    env["TEMP"] = str(fail_tmp)
    env["TMPDIR"] = str(fail_tmp)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_failure_fixture(work_parent: Path, fail_tmp: Path, failures: list[str]) -> None:
    fixture = work_parent / "failure-fixture"
    try:
        (fixture / "tools").mkdir(parents=True)
        shutil.copyfile(SCRIPT, fixture / "tools" / "clean_clone_check.py")
        (fixture / "README.md").write_text("# verify 65 failure fixture\n", encoding="utf-8")
        (fixture / "pyproject.toml").write_text(FAKE_PROJECT, encoding="utf-8")
        init = subprocess.run(
            ["git", "init", "-q", str(fixture)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if init.returncode != 0:
            raise RuntimeError(
                "git init failed: " + init.stderr.decode("utf-8", errors="replace").strip()
            )
        add = subprocess.run(
            ["git", "-C", str(fixture), "add", "-A"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if add.returncode != 0:
            raise RuntimeError(
                "git add failed: " + add.stderr.decode("utf-8", errors="replace").strip()
            )
        commit_env = os.environ.copy()
        commit_env.update(
            {
                "GIT_AUTHOR_NAME": "verify65",
                "GIT_AUTHOR_EMAIL": "verify65@example.invalid",
                "GIT_COMMITTER_NAME": "verify65",
                "GIT_COMMITTER_EMAIL": "verify65@example.invalid",
            }
        )
        commit = subprocess.run(
            [
                "git",
                "-C",
                str(fixture),
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-q",
                "-m",
                "verify failure fixture",
            ],
            env=commit_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if commit.returncode != 0:
            raise RuntimeError(
                "git commit failed: " + commit.stderr.decode("utf-8", errors="replace").strip()
            )
    except (OSError, RuntimeError) as exc:
        _record(failures, False, f"build failure-path fixture: {exc}")
        return
    _record(failures, True, "build failure-path fixture repository")

    command = [sys.executable, str(fixture / "tools" / "clean_clone_check.py")]
    print("INFO: running clean_clone_check.py in failure fixture (missing uv.lock)", flush=True)
    temp_before = _temp_prefix_snapshot()
    returncode, stdout, stderr, timed_out = _run_process(
        command,
        cwd=fixture,
        env=_failure_fixture_env(fail_tmp),
        timeout_s=FAILURE_TIMEOUT_S,
    )
    temp_after = _temp_prefix_snapshot()
    combined = stdout + "\n" + stderr
    _record(
        failures,
        not timed_out,
        f"failure fixture terminates before {FAILURE_TIMEOUT_S}s",
    )
    _record(
        failures,
        returncode not in (None, 0),
        f"failure fixture step failure exits non-zero (returncode={returncode})",
    )
    _record(
        failures,
        bool(combined.strip())
        and any(token in combined.lower() for token in ("error", "failed", "失败", "traceback")),
        "failure path prints original failure output to stdout/stderr",
    )
    if returncode not in (None, 0) or timed_out:
        _print_tail("failure fixture output", combined, lines=10)
    residue = _entries_under(fail_tmp)
    _record(
        failures,
        not residue,
        "failure path removes its temporary clone directory",
    )
    if residue:
        print("FAIL residue: " + ", ".join(residue))
    _check_os_temp_cleanup(
        failures,
        "failure path",
        temp_before,
        temp_after,
        combined,
    )


def _cleanup_path(path: Path) -> None:
    def _on_error(function: Callable[..., Any], target: str, _exc: BaseException) -> None:
        try:
            os.chmod(target, 0o700)
            function(target)
        except OSError:
            pass

    if path.exists():
        shutil.rmtree(path, onexc=_on_error)


def main() -> int:
    print("verify #65 clean-clone-gate", flush=True)
    if not SCRIPT.is_file():
        print(f"FAIL: missing {SCRIPT}", flush=True)
        print("verify #65 result: FAIL (tools/clean_clone_check.py absent)", flush=True)
        return 1

    failures: list[str] = []
    try:
        source = SCRIPT.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"FAIL: cannot read {SCRIPT}: {exc}", flush=True)
        print("verify #65 result: FAIL", flush=True)
        return 1

    before_snapshot: tuple[str, str, dict[str, str]] | None = None
    try:
        before_snapshot = _snapshot_repo()
    except OSError as exc:
        _record(failures, False, f"snapshot outer repository before run: {exc}")

    _structural_checks(source, failures)

    work_parent = Path(tempfile.mkdtemp(prefix="se-verify65-"))
    try:
        child_tmp = work_parent / "child-tmp"
        child_tmp.mkdir()
        print(
            f"INFO: running tools/clean_clone_check.py (timeout {MAIN_TIMEOUT_S}s); "
            "npm ci + full pytest may take several minutes",
            flush=True,
        )
        temp_before = _temp_prefix_snapshot()
        returncode, stdout, stderr, timed_out = _run_process(
            [sys.executable, "tools/clean_clone_check.py"],
            cwd=REPO,
            env=_main_env(work_parent, child_tmp),
            timeout_s=MAIN_TIMEOUT_S,
        )
        temp_after = _temp_prefix_snapshot()
        combined = stdout + "\n" + stderr
        _record(
            failures,
            not timed_out,
            f"clean_clone_check.py finishes within {MAIN_TIMEOUT_S}s",
        )
        _record(
            failures,
            returncode == 0,
            f"clean_clone_check.py exits 0 (returncode={returncode})",
        )
        if returncode == 0 and not timed_out:
            _record(
                failures,
                MARKER in combined,
                f"success output contains final marker {MARKER!r}",
            )
            nonempty = [line for line in combined.splitlines() if line.strip()]
            _record(
                failures,
                len(nonempty) >= 2,
                "success output contains progress lines in addition to the marker",
            )
            _print_tail("clean clone check stdout/stderr", combined)
        else:
            _print_block("clean clone check stdout", stdout)
            _print_block("clean clone check stderr", stderr)

        residue = _entries_under(child_tmp)
        _record(
            failures,
            not residue,
            "success path leaves no temp files/directories under isolated temp root",
        )
        if residue:
            print("FAIL residue: " + ", ".join(residue))
        _check_os_temp_cleanup(
            failures,
            "main run",
            temp_before,
            temp_after,
            combined,
        )

        fail_tmp = work_parent / "fail-tmp"
        fail_tmp.mkdir()
        _run_failure_fixture(work_parent, fail_tmp, failures)
    finally:
        _cleanup_path(work_parent)

    if before_snapshot is not None:
        after_snapshot = _snapshot_repo()
        differences = _snapshot_difference(before_snapshot, after_snapshot)
        _record(
            failures,
            not differences,
            "outer worktree/repo tracked files unchanged by clean_clone_check.py",
        )
        for difference in differences:
            print("FAIL detail: " + difference)

    if failures:
        print(f"verify #65 result: FAIL ({len(failures)} failed checks)", flush=True)
        return 1
    print("verify #65 result: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
