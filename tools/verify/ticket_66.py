#!/usr/bin/env python3
"""#66 stage5-verify 独立黑盒集成验收（D-098，仅标准库 + PyYAML）。

验收阶段 5（BACKLOG #66、docs/spec-infra.md §1.4/§4、CLAUDE.md）：

1. BACKLOG.json 可解析：#55–#65 全部 done（含 #65 clean-clone-gate），#66 为
   stage5-verify verify-only，#67/#68 仍为 TODO；相对 main 不修改
   ``src/se/**/*.py``；README.md / docs/QUICKSTART.md / .python-version(3.13) 存在。
2. CI 配置：唯一 ``.github/workflows/ci.yml``，可解析；push main + pull_request；
   Python ubuntu+windows 矩阵执行 uv sync --locked、ruff check、ruff format --check、
   mypy src/se、全量 pytest -q；UI job 执行 npm ci/build/test；离线 e2e job 执行
   pytest -m e2e；无真实 key/secret、无 ``||``/吞错/伪造未实现工具链步骤。
3. 真实 CLI 子进程 ``python -m se ...``（PYTHONPATH=<repo>/src，隔离短临时根，
   清空 provider/key 环境，超时安全杀进程树）黑盒检查：
   - --help / 各子命令 --help 退出 0；缺参/未知子命令退出 2；
   - se check：干净 artifacts-only run 退出 0 且只读；check_schema/check_vocab/
     check_refs 三类 finding 各自及聚合触发退出 1、JSONL 形状确定、只读；自定义
     runs_dir；非法/穿越/缺失 run-id 退出 1 无 traceback 且不改文件系统；
   - se seal：completed/failed 可封存，先冻结 approved 文档并生成缺失
     CHANGELOG.md，最后写 manifest.sealed_at；draft 不动；已有 CHANGELOG.md 保留；
     幂等；非终态/损坏/缺失 manifest/state 退出 1 无部分写入；非法 run-id 退出 1；
   - se gc：参数错误退出 2；--dry-run [--json] 退出 0 且 JSON 精确形状；缺 --yes
     退出 2；--yes 删除整棵 sealed completed/failed run 树、未封存永不删；损坏 run
     跳过并退出 1 且合法候选继续删除；--older-than 按 UTC 比较；拒绝 ``..``；
     普通文件/symlink/junction/``.se/worktrees`` 不被误删。
4. 真实执行 ``tools/clean_clone_check.py``（超时 900s），断言退出 0、输出
   ``CLEAN CLONE CHECK OK``、OS 临时根无 ``se-c-*``/``t-*`` 残留、日志导出路径已
   删除、外层仓库 HEAD/status/tracked 文件哈希不变。

不访问真实模型 API、不使用真实 key；所有夹具建于短 OS 临时目录并在 finally 清理。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        _reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
BACKLOG = REPO / "BACKLOG.json"
CI_FILE = REPO / ".github" / "workflows" / "ci.yml"
CLEAN_CLONE_SCRIPT = REPO / "tools" / "clean_clone_check.py"
CI_MARKER = "CLEAN CLONE CHECK OK"
CLEAN_TIMEOUT_S = 900
CLI_TIMEOUT_S = 120
TEMP_PREFIXES = ("se-c-", "t-")
EXPORT_PATH_RE = re.compile(r"exporting committed HEAD to\s+(.+?)\s*$", re.IGNORECASE)
FINDING_KEYS = frozenset(("file", "rule", "path", "message"))
REPORT_KEYS = frozenset(("dry_run", "deleted", "skipped"))
SKIP_KEYS = frozenset(("run_id", "reason"))

CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"
VALID_RUN_ID = "20261220T000000000000Z-abcdef12"
MISSING_RUN_ID = "20261220T000000000000Z-deadbeef"
EXISTING_SEALED_AT = "2026-01-02T03:04:05Z"
OLD_SEALED_AT = "2000-01-01T00:00:00Z"
FUTURE_SEALED_AT = "2099-01-01T00:00:00Z"
OLD_NS = 946684800_000_000_000
_ABSENT = object()

DISCUSSION_VERSION = "11111111"
PROPOSAL_VERSION = "22222222"
REQUIREMENT_VERSION = "33333333"
SPEC_VERSION = "44444444"
DESIGN_VERSION = "55555555"
TEST_VERSION = "66666666"
TASK_VERSION = "77777777"
REVIEW_VERSION = "88888888"

DOC_ORDER = ("discussion", "proposal", "requirement", "spec", "design", "test", "task")

PROPOSAL_BODY = """## Context

本 run 用于阶段 5 集成验收。

## Proposed Solution

通过真实 CLI 与干净克隆脚本核对契约。

## ROI

一次验收覆盖文档、门禁与 CLI 边界。

## 决策依据

按 spec-infra §1.4 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

验证阶段 5 全部已交付票的集成行为。

## 核心用户故事

### REQ-01

作为操作员，我希望干净环境可复现且 CLI 边界安全。

## Out of Scope

真实模型调用与真实 key。

## 验收标准

### AC-01

verify 脚本退出 0 并打印 OK。"""

SPEC_BODY = """## 1. 接口定义

se check / seal / gc 参数与退出码。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

非法输入清晰报错并非零退出。"""

DESIGN_BODY = """## 1. 架构总览

CLI 调用 contracts 检查器与 orchestrator 封存。

## 1.2 子模块

子模块编号用于验证精确边界。

## 2. 模块划分与依赖

src/se/cli 与 src/se/contracts。

## 3. 核心数据结构

finding 含 file/rule/path/message。"""

TEST_BODY = """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: se check <run-id>
expected: 退出码符合契约
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)"
"""

TASK_BODY = (
    "## Phase 1\n\n"
    "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->\n"
)

DISCUSSION_BODY = """## R1

### pm-R1

claim: 按最小闭环推进
evidence:
- ref: docs/spec-doc-contracts.md#3.8
  quote: 每轮一个 R
risk:
response_to: null
stop: true

## open_questions

无
"""

REVIEW_BODY = """## 结论

PASSED

## Rubric

- 项1: PASSED — 证据 src/app.py:1

## 修复建议

无
"""

CHANGELOG_ENTRY = {
    "seq": 1,
    "ts": CREATED_AT,
    "task_id": "T1.1",
    "ticket_id": "T1.1-a1-N_code",
    "attempt": 1,
    "agent_role": "coder",
    "status": "SUCCESS",
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "reason": "design-section 1; TC-01",
    "commit": COMMIT,
    "source": "code",
}

NOTES_MD = """---
doc_id: notes-1
type: proposal
doc_status: frozen
version: aaaaaaaa
depends_on: []
author_role: pm
created_at: 2026-12-20T00:00:00Z
---

notes only
"""

CHANGELOG_SENTINEL = """# Changelog

## [preexisting]

PRE-EXISTING IMMUTABLE SENTINEL - MUST NOT BE OVERWRITTEN
"""

CHECK_DOCS: list[tuple[str, str, str, str, list[str], str, str]] = [
    (
        "discussion.md",
        "discussion",
        "discussion",
        DISCUSSION_VERSION,
        [],
        "orchestrator",
        DISCUSSION_BODY,
    ),
    (
        "proposal.md",
        "proposal",
        "proposal",
        PROPOSAL_VERSION,
        [f"discussion@{DISCUSSION_VERSION}"],
        "pm",
        PROPOSAL_BODY,
    ),
    (
        "requirement.md",
        "requirement",
        "requirement",
        REQUIREMENT_VERSION,
        [f"proposal@{PROPOSAL_VERSION}", f"discussion@{DISCUSSION_VERSION}"],
        "pm",
        REQUIREMENT_BODY,
    ),
    (
        "spec.md",
        "spec",
        "spec",
        SPEC_VERSION,
        [f"requirement@{REQUIREMENT_VERSION}"],
        "pm",
        SPEC_BODY,
    ),
    (
        "design.md",
        "design",
        "design",
        DESIGN_VERSION,
        [f"spec@{SPEC_VERSION}"],
        "architect",
        DESIGN_BODY,
    ),
    (
        "test.md",
        "test",
        "test",
        TEST_VERSION,
        [f"spec@{SPEC_VERSION}"],
        "tester",
        TEST_BODY,
    ),
    (
        "task.md",
        "task",
        "task",
        TASK_VERSION,
        [f"design@{DESIGN_VERSION}", f"test@{TEST_VERSION}"],
        "planner",
        TASK_BODY,
    ),
]

SEAL_DEPENDS: dict[str, tuple[str, ...]] = {
    "discussion": (),
    "proposal": ("discussion",),
    "requirement": ("proposal", "discussion"),
    "spec": ("requirement",),
    "design": ("spec",),
    "test": ("spec",),
    "task": ("design", "test"),
}
SEAL_TYPES = {
    "discussion": ("discussion", "orchestrator", DISCUSSION_BODY),
    "proposal": ("proposal", "pm", PROPOSAL_BODY),
    "requirement": ("requirement", "pm", REQUIREMENT_BODY),
    "spec": ("spec", "pm", SPEC_BODY),
    "design": ("design", "architect", DESIGN_BODY),
    "test": ("test", "tester", TEST_BODY),
    "task": ("task", "planner", TASK_BODY),
}
SEAL_BASE_VERSIONS = {
    "discussion": DISCUSSION_VERSION,
    "proposal": PROPOSAL_VERSION,
    "requirement": REQUIREMENT_VERSION,
    "spec": SPEC_VERSION,
    "design": DESIGN_VERSION,
    "test": TEST_VERSION,
    "task": TASK_VERSION,
}


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _clip(value: Any, limit: int = 900) -> str:
    return " ".join(str(value).split())[:limit]


def _record(failures: list[str], condition: bool, label: str) -> None:
    if condition:
        print(f"PASS: {label}", flush=True)
    else:
        print(f"FAIL: {label}", flush=True)
        failures.append(label)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, payload: Any) -> None:
    _write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction(path)) if isjunction is not None else False


def _cleanup_path(path: Path) -> None:
    def _on_error(function: Callable[..., Any], target: str, _exc: BaseException) -> None:
        try:
            os.chmod(target, 0o700)
            function(target)
        except OSError:
            pass

    try:
        if _is_link(path):
            try:
                os.unlink(path)
            except OSError:
                os.rmdir(path)
        elif path.exists():
            shutil.rmtree(path, onexc=_on_error)
    except OSError:
        pass


def _short_temp_base() -> str | None:
    """Prefer the OS temp root directly to keep Windows paths short."""
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            base = Path(local) / "Temp"
            if base.is_dir():
                return str(base)
        return None
    base = Path("/tmp")
    return str(base) if base.is_dir() else None


@contextmanager
def _work_area(prefix: str = "se-v66-") -> Iterator[tuple[Path, Path]]:
    base = _short_temp_base()
    outer = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    try:
        work = outer / "w"
        tmp = outer / "t"
        work.mkdir()
        tmp.mkdir()
        yield work, tmp
    finally:
        _cleanup_path(outer)


def _popen_session_kwargs() -> dict[str, Any]:
    return {"start_new_session": True} if os.name != "nt" else {}


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        killpg = getattr(os, "killpg", None)
        getpgid = getattr(os, "getpgid", None)
        sigkill = getattr(signal, "SIGKILL", None)
        if callable(killpg) and callable(getpgid) and sigkill is not None:
            try:
                killpg(getpgid(process.pid), sigkill)
            except OSError:
                pass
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
            **_popen_session_kwargs(),
        )
    except OSError as exc:
        return None, "", f"could not start process: {exc}", False
    timed_out = False
    try:
        raw_out, raw_err = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(process)
        try:
            raw_out, raw_err = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            raw_out, raw_err = process.communicate()
    return (
        process.returncode,
        raw_out.decode("utf-8", errors="replace"),
        raw_err.decode("utf-8", errors="replace"),
        timed_out,
    )


def _run_streaming(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: int,
) -> tuple[int | None, str, bool]:
    print(f"INFO: running {' '.join(command)} (timeout {timeout_s}s)", flush=True)
    try:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **_popen_session_kwargs(),
        )
    except OSError as exc:
        return None, f"could not start process: {exc}", False
    chunks: list[bytes] = []
    lock = threading.Lock()

    def _drain() -> None:
        stream = process.stdout
        if stream is None:
            return
        while True:
            line = stream.readline()
            if not line:
                break
            with lock:
                chunks.append(line)
            text = line.decode("utf-8", errors="replace").rstrip("\r\n")
            if text:
                print(f"  [clean-clone] {text}", flush=True)

    reader = threading.Thread(target=_drain, name="clean-clone-output")
    reader.start()
    timed_out = False
    try:
        returncode: int | None = process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(process)
        try:
            returncode = process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            returncode = process.wait()
    reader.join(timeout=30)
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass
    with lock:
        combined = b"".join(chunks).decode("utf-8", errors="replace")
    return returncode, combined, timed_out


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(
            ["git", *args], 1, b"", f"{type(exc).__name__}: {exc}".encode()
        )


# ---------------------------------------------------------------------------
# snapshots (bytes + mtime; never follow links/junctions)
# ---------------------------------------------------------------------------


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    root = Path(root)
    entries: dict[str, tuple[Any, ...]] = {}
    if not root.exists() and not _is_link(root):
        return {"<missing>": ("missing",)}

    def visit(path: Path, rel: str) -> None:
        st = path.lstat()
        reparse = bool(getattr(st, "st_file_attributes", 0) & 0x400)
        if stat.S_ISLNK(st.st_mode) or reparse:
            target = ""
            try:
                target = os.readlink(path)
            except OSError:
                pass
            entries[rel] = ("link", st.st_mtime_ns, target)
            return
        if stat.S_ISDIR(st.st_mode):
            entries[rel] = ("dir", st.st_mtime_ns)
            with os.scandir(path) as iterator:
                children = sorted(iterator, key=lambda item: item.name)
            for child in children:
                visit(Path(child.path), child.name if rel == "." else f"{rel}/{child.name}")
            return
        if stat.S_ISREG(st.st_mode):
            entries[rel] = ("file", st.st_mtime_ns, st.st_size, path.read_bytes())
            return
        entries[rel] = ("other", st.st_mtime_ns, st.st_size)

    visit(root, ".")
    return entries


def _snapshot_diff(before: Mapping[str, Any], after: Mapping[str, Any], limit: int = 8) -> str:
    keys = sorted(set(before) | set(after))
    changed = [key for key in keys if before.get(key) != after.get(key)]
    return ", ".join(changed[:limit]) if changed else ""


def _assert_unchanged(root: Path, before: Mapping[str, Any], label: str) -> None:
    after = _snapshot(root)
    if before != after:
        raise AssertionError(f"{label}: filesystem changed: {_snapshot_diff(before, after)}")


def _file_state(path: Path) -> tuple[int, bytes]:
    return (path.stat().st_mtime_ns, path.read_bytes())


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def _cli_env(tmp: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "SE_PROVIDER",
        "SE_MODEL_PROVIDER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "VIRTUAL_ENV",
        "UV_PROJECT_ENVIRONMENT",
        "PYTHONPATH",
        "NODE_PATH",
    ):
        env.pop(key, None)
    for key in list(env):
        if key.upper().endswith(("_API_KEY", "_SECRET", "_TOKEN")):
            env.pop(key, None)
    env["PYTHONPATH"] = str(SRC)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NODE_DISABLE_COMPILE_CACHE"] = "1"
    env["TMP"] = str(tmp)
    env["TEMP"] = str(tmp)
    env["TMPDIR"] = str(tmp)
    return env


def _run_cli(cwd: Path, tmp: Path, *args: str, timeout_s: int = CLI_TIMEOUT_S) -> Any:
    command = [sys.executable, "-m", "se", *args]
    returncode, out, err, timed_out = _run_process(
        command, cwd=cwd, env=_cli_env(tmp), timeout_s=timeout_s
    )
    if timed_out:
        raise AssertionError(
            f"se {' '.join(args)} timed out after {timeout_s}s; "
            f"stdout={_clip(out)!r} stderr={_clip(err)!r}"
        )
    return subprocess.CompletedProcess(command, -1 if returncode is None else returncode, out, err)


def _no_traceback(proc: Any, label: str) -> None:
    marker = "Traceback (most recent call last)"
    if marker in proc.stdout or marker in proc.stderr:
        raise AssertionError(
            f"{label}: CLI output contains traceback; stderr={_clip(proc.stderr)!r}"
        )


def _combined(proc: Any) -> str:
    return f"{proc.stdout}\n{proc.stderr}".strip()


def _assert_cli_ok(proc: Any, label: str) -> None:
    _no_traceback(proc, label)
    if proc.returncode != 0:
        raise AssertionError(
            f"{label}: expected exit 0, got {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )


def _assert_gc_known(proc: Any, label: str) -> None:
    if re.search(r"invalid choice:\s*['\"]gc['\"]", _combined(proc)):
        raise AssertionError(f"{label}: gc subcommand is not recognized")


def _assert_cli_error(
    proc: Any,
    label: str,
    *,
    expected: tuple[int, ...] = (1,),
    check_gc: bool = False,
) -> None:
    _no_traceback(proc, label)
    if check_gc:
        _assert_gc_known(proc, label)
    if proc.returncode not in expected:
        raise AssertionError(
            f"{label}: expected exit in {expected}, got {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )
    if not _combined(proc):
        raise AssertionError(f"{label}: missing clear error message")


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


def _render_document(
    *,
    doc_id: str,
    doc_type: str,
    version: str,
    depends_on: list[str],
    author_role: str,
    body: str,
    doc_status: str,
    extra_fm: list[str] | None = None,
) -> str:
    lines = [
        "---",
        f"doc_id: {doc_id}",
        f"type: {doc_type}",
        f"doc_status: {doc_status}",
        f"version: {version}",
        f"depends_on: [{', '.join(depends_on)}]",
        f"author_role: {author_role}",
        f"created_at: {CREATED_AT}",
        *(extra_fm or []),
        "---",
        "",
        *body.split("\n"),
    ]
    return "\n".join(lines) + "\n"


def write_check_run(run_dir: Path) -> None:
    """Write a clean artifacts-only run fixture (no state/project)."""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    for filename, doc_id, doc_type, version, depends, role, body in CHECK_DOCS:
        _write(
            artifacts / filename,
            _render_document(
                doc_id=doc_id,
                doc_type=doc_type,
                version=version,
                depends_on=depends,
                author_role=role,
                body=body,
                doc_status="frozen",
            ),
        )
    review_lines = _render_document(
        doc_id="review-t1-1",
        doc_type="review",
        version=REVIEW_VERSION,
        depends_on=[f"task@{TASK_VERSION}", f"test@{TEST_VERSION}"],
        author_role="reviewer",
        body=REVIEW_BODY,
        doc_status="approved",
        extra_fm=["task_id: T1.1", "attempt: 1"],
    )
    _write(artifacts / "review" / "T1.1.md", review_lines)
    _write(
        artifacts / "changelog.ndjson",
        json.dumps(CHANGELOG_ENTRY, ensure_ascii=False) + "\n",
    )
    _write(
        artifacts / "CHANGELOG.md",
        "# Changelog\n\n## [run-66]\n\n### Added\n\n"
        f"- T1.1 @ {COMMIT} — src/app.py\n\n"
        "### Changed\n\n- 无\n\n### Fixed\n\n- 无\n\n### Removed\n\n- 无\n",
    )


def _seal_doc_lines(stem: str, status: str) -> list[str]:
    doc_type, role, body = SEAL_TYPES[stem]
    deps = ", ".join(f"{dep}@{SEAL_BASE_VERSIONS[dep]}" for dep in SEAL_DEPENDS[stem])
    return [
        "---",
        f"doc_id: {stem}",
        f"type: {doc_type}",
        f"doc_status: {status}",
        f"version: {SEAL_BASE_VERSIONS[stem]}",
        f"depends_on: [{deps}]",
        f"author_role: {role}",
        f"created_at: {CREATED_AT}",
        "---",
        "",
        *body.splitlines(),
    ]


def write_seal_run(
    run_dir: Path,
    *,
    statuses: Mapping[str, str],
    state_status: Any = "completed",
    sealed_at: Any = _ABSENT,
    include_manifest: bool = True,
    include_state: bool = True,
    include_changelog_md: bool = False,
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    run_id = run_dir.name
    if include_manifest:
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "created_at": CREATED_AT,
            "idea": f"ticket-66 fixture for {run_id}",
            "versions": {"se": "0.1.0-fixture"},
        }
        if sealed_at is not _ABSENT:
            manifest["sealed_at"] = sealed_at
        _write_json(run_dir / "manifest.json", manifest)
    if include_state:
        state: dict[str, Any] = {
            "run_id": run_id,
            "seq": 3,
            "tasks": [],
            "tickets": [],
        }
        if state_status is not _ABSENT:
            state["status"] = state_status
        _write_json(run_dir / "state.json", state)
    artifacts = run_dir / "artifacts"
    for stem in DOC_ORDER:
        _write(
            artifacts / f"{stem}.md",
            "\n".join(_seal_doc_lines(stem, statuses[stem])) + "\n",
        )
    review = [
        "---",
        "doc_id: review-t1-1",
        "type: review",
        "doc_status: approved",
        f"version: {REVIEW_VERSION}",
        f"depends_on: [task@{TASK_VERSION}, test@{TEST_VERSION}]",
        "author_role: reviewer",
        f"created_at: {CREATED_AT}",
        "task_id: T1.1",
        "attempt: 1",
        "---",
        "",
        *REVIEW_BODY.splitlines(),
    ]
    _write(artifacts / "review" / "T1.1.md", "\n".join(review) + "\n")
    _write(
        artifacts / "changelog.ndjson",
        json.dumps(CHANGELOG_ENTRY, ensure_ascii=False) + "\n",
    )
    if include_changelog_md:
        _write(artifacts / "CHANGELOG.md", CHANGELOG_SENTINEL)


def _all_statuses(status: str) -> dict[str, str]:
    return {stem: status for stem in DOC_ORDER}


def _d069_version(lines: list[str]) -> str:
    normalized = [line.rstrip() for line in lines if not line.startswith("version:")]
    return hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()[:8]


def _frontmatter_version(lines: list[str]) -> str:
    for line in lines:
        if line.startswith("version:"):
            return line.partition(":")[2].strip()
    raise AssertionError("document has no version line")


def _parse_depends(line: str) -> list[str]:
    raw = line.partition(":")[2].strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        raise AssertionError(f"invalid depends_on line: {line!r}")
    return [ref.strip() for ref in raw[1:-1].split(",") if ref.strip()]


def _expected_frozen(lines: list[str], versions: dict[str, str]) -> tuple[list[str], str]:
    output: list[str] = []
    version_at: int | None = None
    for raw_line in lines:
        if raw_line.startswith("version:"):
            version_at = len(output)
            continue
        line = raw_line.rstrip()
        if line.startswith("doc_status:"):
            line = "doc_status: frozen"
        elif line.startswith("depends_on:"):
            names = [ref.partition("@")[0] for ref in _parse_depends(line)]
            line = "depends_on: [" + ", ".join(f"{name}@{versions[name]}" for name in names) + "]"
        output.append(line)
    if version_at is None:
        raise AssertionError("fixture document missing version line")
    digest = hashlib.sha256("\n".join(output).encode("utf-8")).hexdigest()[:8]
    output.insert(version_at, f"version: {digest}")
    return output, digest


def _capture_seal_docs(run_dir: Path) -> dict[str, dict[str, Any]]:
    artifacts = run_dir / "artifacts"
    captured: dict[str, dict[str, Any]] = {}

    def capture(key: str, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        captured[key] = {
            "text": text,
            "lines": text.splitlines(),
            "state": _file_state(path),
        }

    for stem in DOC_ORDER:
        capture(stem, artifacts / f"{stem}.md")
    capture("review", artifacts / "review" / "T1.1.md")
    return captured


def _assert_sealed_docs(
    run_dir: Path,
    before_docs: Mapping[str, Mapping[str, Any]],
    statuses: Mapping[str, str],
    label: str,
) -> None:
    artifacts = run_dir / "artifacts"
    versions = {stem: _frontmatter_version(list(before_docs[stem]["lines"])) for stem in DOC_ORDER}
    for stem in DOC_ORDER:
        path = artifacts / f"{stem}.md"
        before = before_docs[stem]
        before_lines = list(before["lines"])
        after_text = path.read_text(encoding="utf-8")
        after_lines = after_text.splitlines()
        if statuses[stem] == "approved":
            if "doc_status: approved" not in before_lines:
                raise AssertionError(f"{label}: fixture {stem}.md was not approved before seal")
            expected, digest = _expected_frozen(before_lines, versions)
            versions[stem] = digest
            if after_text != "\n".join(expected) or after_lines != expected:
                raise AssertionError(
                    f"{label}: {stem}.md not frozen per D-069 preserving original content"
                )
            version = _frontmatter_version(after_lines)
            if not re.fullmatch(r"[0-9a-f]{8}", version):
                raise AssertionError(f"{label}: {stem}.md version not 8-hex: {version!r}")
            if version != digest or version != _d069_version(after_lines):
                raise AssertionError(f"{label}: {stem}.md version does not match D-069 hash")
        else:
            if f"doc_status: {statuses[stem]}" not in before_lines:
                raise AssertionError(
                    f"{label}: fixture {stem}.md did not start as {statuses[stem]!r}"
                )
            if _file_state(path) != before["state"]:
                raise AssertionError(f"{label}: draft {stem}.md bytes/mtime changed during seal")
            if after_text != before["text"] or after_lines != before_lines:
                raise AssertionError(f"{label}: draft {stem}.md content changed during seal")
    review_before = before_docs["review"]
    review_path = artifacts / "review" / "T1.1.md"
    review_text = review_path.read_text(encoding="utf-8")
    review_lines = review_text.splitlines()
    if "doc_status: approved" not in review_before["lines"]:
        raise AssertionError(f"{label}: fixture review was not approved before seal")
    expected_review, review_digest = _expected_frozen(list(review_before["lines"]), versions)
    if review_text != "\n".join(expected_review) or review_lines != expected_review:
        raise AssertionError(
            f"{label}: approved review document not frozen preserving original content"
        )
    review_version = _frontmatter_version(review_lines)
    if not re.fullmatch(r"[0-9a-f]{8}", review_version):
        raise AssertionError(f"{label}: review version not 8-hex: {review_version!r}")
    if review_version != review_digest or review_version != _d069_version(review_lines):
        raise AssertionError(f"{label}: review version does not match D-069 hash")


def write_gc_run(
    run_dir: Path,
    *,
    sealed_at: Any = OLD_SEALED_AT,
    state_status: Any = "completed",
    omit_status: bool = False,
    manifest_raw: str | None = None,
    state_raw: str | None = None,
    include_manifest: bool = True,
    include_state: bool = True,
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    run_id = run_dir.name
    if include_manifest:
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "created_at": CREATED_AT,
            "idea": f"ticket-66 gc fixture for {run_id}",
        }
        if sealed_at is not _ABSENT:
            manifest["sealed_at"] = sealed_at
        _write_json(run_dir / "manifest.json", manifest)
    if manifest_raw is not None:
        _write(run_dir / "manifest.json", manifest_raw)
    if include_state:
        state: dict[str, Any] = {"run_id": run_id, "seq": 1}
        if not omit_status:
            state["status"] = state_status
        _write_json(run_dir / "state.json", state)
    if state_raw is not None:
        _write(run_dir / "state.json", state_raw)
    _write(run_dir / "artifacts" / "proposal.md", f"# Proposal {run_id}\n")
    _write(run_dir / "artifacts" / "CHANGELOG.md", f"# Changelog\n\n## [{run_id}]\n")
    _write_json(run_dir / "targets" / "goal.json", {"goal": "gc"})
    _write_json(run_dir / "evaluations" / "eval-0001" / "decision.json", {"outcome": "pass"})
    _write_json(run_dir / "acceptances" / "acceptance-0001.json", {"accepted": True})
    _write_json(run_dir / "control" / "rejected" / "entry.json", {"rejected": True})
    _write(run_dir / "logs" / "run.log", "log line\n")


def _make_dir_link(link: Path, target: Path) -> str:
    errors: list[str] = []
    try:
        os.symlink(target, link, target_is_directory=True)
        if os.path.lexists(link) and _is_link(link):
            return "symlink"
        errors.append("os.symlink returned without creating a recognizable link")
    except (OSError, NotImplementedError) as exc:
        errors.append(f"os.symlink: {type(exc).__name__}: {exc}")
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and os.path.lexists(link) and _is_link(link):
                return "junction"
            detail = (proc.stderr or proc.stdout).strip()
            errors.append(f"mklink /J rc={proc.returncode}: {detail}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"mklink /J: {type(exc).__name__}: {exc}")
    raise AssertionError("cannot create directory symlink/junction: " + "; ".join(errors))


# ---------------------------------------------------------------------------
# static checks: backlog / docs / scope / CI
# ---------------------------------------------------------------------------


def _scope_path_allowed(path: str) -> bool:
    normalized = path.replace("\\", "/")
    if normalized in {
        "tools/verify/ticket_66.py",
        "PROGRESS.md",
        "DEVLOG.md",
        "BACKLOG.json",
        ".se/ctx/stage5/STATUS.md",
        "README.md",
    }:
        return True
    if normalized.startswith("tools/verify/_stage5") and normalized.endswith(".py"):
        return True
    return normalized.startswith("docs/") and normalized.endswith(".md")


def _collect_scope_paths(failures: list[str]) -> set[str] | None:
    commands = (
        ("main...HEAD", ("diff", "--name-only", "main...HEAD")),
        ("HEAD worktree", ("diff", "--name-only", "HEAD")),
        ("untracked", ("ls-files", "--others", "--exclude-standard")),
    )
    ok = True
    paths: set[str] = set()
    for label, args in commands:
        proc = _git(*args)
        if proc.returncode != 0:
            ok = False
            detail = _clip(proc.stderr.decode("utf-8", errors="replace"))
            _record(failures, False, f"git scope check ({label}) failed: {detail}")
            continue
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            path = line.strip().replace("\\", "/")
            if path:
                paths.add(path)
    return paths if ok else None


def _check_backlog_scope_docs(failures: list[str]) -> None:
    try:
        backlog = json.loads(BACKLOG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _record(failures, False, f"BACKLOG.json parses: {exc}")
        return
    _record(failures, isinstance(backlog, list), "BACKLOG.json is a JSON array")
    if not isinstance(backlog, list):
        return
    entries: dict[str, dict[str, Any]] = {}
    for entry in backlog:
        if isinstance(entry, dict) and entry.get("no") is not None:
            entries[str(entry["no"])] = entry
    missing = [str(no) for no in range(55, 66) if str(no) not in entries]
    _record(failures, not missing, f"BACKLOG entries #55-#65 exist (missing={missing})")
    not_done = [
        no
        for no in range(55, 66)
        if str(no) in entries and str(entries[str(no)].get("status", "")).lower() != "done"
    ]
    _record(failures, not not_done, f"BACKLOG #55-#65 are done (not done={not_done})")
    entry65 = entries.get("65", {})
    _record(
        failures,
        entry65.get("slug") == "clean-clone-gate"
        and str(entry65.get("status", "")).lower() == "done",
        "BACKLOG #65 is done clean-clone-gate",
    )
    entry66 = entries.get("66")
    entry66_ok = (
        isinstance(entry66, dict)
        and entry66.get("slug") == "stage5-verify"
        and str(entry66.get("status", "")).lower() in {"todo", "doing", "done"}
        and entry66.get("src_files") == 0
        and "tools/verify/ticket_66.py" in str(entry66.get("verify", ""))
    )
    _record(
        failures,
        entry66_ok,
        "BACKLOG #66 exists as stage5-verify verify-only (src_files=0, ticket_66.py)",
    )
    for no in ("67", "68"):
        entry = entries.get(no)
        _record(
            failures,
            isinstance(entry, dict) and str(entry.get("status", "")).lower() == "todo",
            f"BACKLOG #{no} remains TODO",
        )

    changed = _collect_scope_paths(failures)
    if changed is not None:
        changed_src = sorted(
            path for path in changed if path.startswith("src/se/") and path.endswith(".py")
        )
        _record(
            failures,
            not changed_src,
            f"verify-only scope: no src/se/**/*.py changed vs main (found={changed_src})",
        )
        forbidden = sorted(path for path in changed if not _scope_path_allowed(path))
        _record(
            failures,
            not forbidden,
            f"verify-only scope: only #66 verify script/docs changed (forbidden={forbidden[:20]})",
        )

    for rel in ("README.md", "docs/QUICKSTART.md", ".python-version"):
        _record(failures, (REPO / rel).is_file(), f"required doc exists: {rel}")
    py_version = REPO / ".python-version"
    if py_version.is_file():
        content = py_version.read_text(encoding="utf-8")
        _record(
            failures,
            content.strip() == "3.13",
            f".python-version content is 3.13 (actual={content.strip()!r})",
        )


def _run_lines(job: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    steps = job.get("steps", [])
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and isinstance(step.get("run"), str):
                lines.append(step["run"])
    return lines


def _matrix_os(job: Mapping[str, Any]) -> list[Any]:
    strategy = job.get("strategy")
    matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
    values = matrix.get("os") if isinstance(matrix, dict) else None
    return list(values) if isinstance(values, list) else []


def _command_lines(runs: list[str]) -> list[str]:
    lines: list[str] = []
    for run in runs:
        for raw_line in run.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if re.match(r"^(?:echo|printf)\b", line):
                continue
            lines.append(line)
    return lines


def _has_command(lines: list[str], command: str) -> bool:
    prefixes = ("uv run --no-sync ", "uv run ")
    for line in lines:
        if line == command or line.startswith(command + " "):
            return True
        for prefix in prefixes:
            combined = prefix + command
            if line == combined or line.startswith(combined + " "):
                return True
    return False


def _check_ci_config(failures: list[str]) -> None:
    workflows = sorted(
        [
            *(REPO / ".github" / "workflows").glob("*.yml"),
            *(REPO / ".github" / "workflows").glob("*.yaml"),
        ]
    )
    _record(
        failures,
        [path.name for path in workflows] == ["ci.yml"],
        f"single workflow file is ci.yml (found={[p.name for p in workflows]})",
    )
    if not CI_FILE.is_file():
        _record(failures, False, "CI file .github/workflows/ci.yml exists")
        return
    ci_text = CI_FILE.read_text(encoding="utf-8")
    try:
        import yaml

        data = yaml.safe_load(ci_text)
    except Exception as exc:  # noqa: BLE001
        _record(failures, False, f"ci.yml parses with yaml.safe_load: {exc}")
        return
    _record(failures, isinstance(data, dict), "ci.yml parses to a mapping")
    if not isinstance(data, dict):
        return

    on = data.get("on", data.get(True))
    _record(failures, isinstance(on, dict), "ci.yml has an 'on' trigger mapping")
    if isinstance(on, dict):
        push = on.get("push")
        branches = push.get("branches", []) if isinstance(push, dict) else []
        _record(
            failures,
            isinstance(branches, list) and "main" in branches,
            f"CI push trigger includes main (branches={branches!r})",
        )
        _record(failures, "pull_request" in on, "CI triggers on pull_request")

    jobs = data.get("jobs")
    _record(failures, isinstance(jobs, dict), "ci.yml defines jobs")
    if not isinstance(jobs, dict):
        return
    job_values = [job for job in jobs.values() if isinstance(job, dict)]

    python_jobs = [
        job for job in job_values if {"ubuntu-latest", "windows-latest"} <= set(_matrix_os(job))
    ]
    _record(
        failures,
        len(python_jobs) == 1,
        f"exactly one Python OS matrix job ubuntu+windows (found={len(python_jobs)})",
    )
    all_run_text = ""
    if len(python_jobs) == 1:
        py_job = python_jobs[0]
        py_runs = _run_lines(py_job)
        py_text = "\n".join(py_runs)
        py_cmd_lines = _command_lines(py_runs)
        all_run_text += py_text + "\n"
        _record(
            failures,
            str(py_job.get("runs-on", "")).strip() == "${{ matrix.os }}",
            "Python job runs-on uses matrix.os",
        )
        for command in (
            "uv sync --locked",
            "ruff check .",
            "ruff format --check .",
            "mypy src/se",
            "pytest -q",
        ):
            _record(
                failures,
                _has_command(py_cmd_lines, command),
                f"Python job includes {command!r}",
            )
        pytest_runs = [run for run in py_cmd_lines if "pytest" in run]
        bad_pytest = [
            run
            for run in pytest_runs
            if re.search(r"(?:^|\s)(?:-m|--ignore|--deselect|-k)(?:\s|=|$)", run)
        ]
        _record(
            failures,
            bool(pytest_runs) and not bad_pytest,
            f"Python job pytest -q has no marker exclusion (bad={bad_pytest!r})",
        )

    ui_jobs = [job for job in job_values if str(job.get("name", "")) == "ui"]
    _record(failures, len(ui_jobs) == 1, "exactly one UI job named 'ui'")
    if len(ui_jobs) == 1:
        ui_job = ui_jobs[0]
        ui_runs = _run_lines(ui_job)
        ui_text = "\n".join(ui_runs)
        ui_cmd_lines = _command_lines(ui_runs)
        all_run_text += ui_text + "\n"
        _record(
            failures,
            ui_job.get("runs-on") == "ubuntu-latest",
            "UI job runs on ubuntu-latest",
        )
        for command in (
            "npm ci --prefix src/ui",
            "npm --prefix src/ui run build",
            "npm --prefix src/ui test",
        ):
            _record(
                failures,
                _has_command(ui_cmd_lines, command),
                f"UI job includes {command!r}",
            )

    e2e_jobs = [
        job for job in job_values if _has_command(_command_lines(_run_lines(job)), "pytest -m e2e")
    ]
    _record(failures, len(e2e_jobs) == 1, "exactly one offline e2e job (pytest -m e2e)")
    if len(e2e_jobs) == 1:
        e2e_job = e2e_jobs[0]
        e2e_runs = _run_lines(e2e_job)
        e2e_text = "\n".join(e2e_runs)
        e2e_cmd_lines = _command_lines(e2e_runs)
        all_run_text += e2e_text + "\n"
        _record(failures, e2e_job.get("runs-on") == "ubuntu-latest", "e2e job runs on ubuntu")
        _record(
            failures,
            _has_command(e2e_cmd_lines, "uv sync --locked"),
            "e2e job includes uv sync --locked",
        )
        e2e_pytest_lines = [line for line in e2e_cmd_lines if "pytest" in line]
        bad_e2e_pytest: list[str] = []
        for line in e2e_pytest_lines:
            without_marker = re.sub(r"(?:^|\s)-m\s+['\"]?e2e['\"]?(?=\s|$)", " ", line)
            if re.search(r"(?:^|\s)(?:-m|--ignore|--deselect|-k)(?:\s|=|$)", without_marker):
                bad_e2e_pytest.append(line)
        _record(
            failures,
            bool(e2e_pytest_lines) and not bad_e2e_pytest,
            f"e2e job pytest has no extra marker exclusion (bad={bad_e2e_pytest!r})",
        )
        _record(
            failures,
            "API_KEY" not in e2e_text and "secrets." not in e2e_text,
            "e2e job does not reference API keys or secrets",
        )

    for job in job_values:
        all_run_text += "\n".join(_run_lines(job)) + "\n"
        steps = job.get("steps", [])
        if isinstance(steps, list):
            for step in steps:
                if isinstance(step, dict) and step.get("run") is not None:
                    run = str(step["run"]).strip()
                    if not run:
                        _record(failures, False, f"step in job {job.get('name')} has empty run")
                    if step.get("if") is not None:
                        _record(
                            failures,
                            False,
                            f"CI run step must not be conditional (if={step.get('if')!r})",
                        )
                    if "||" in run:
                        _record(
                            failures,
                            False,
                            f"run command must not swallow errors with ||: {run!r}",
                        )
                    if step.get("continue-on-error") is True:
                        _record(
                            failures,
                            False,
                            f"run step must not use continue-on-error: {run!r}",
                        )

    all_raw_lines = [
        raw_line.strip()
        for job in job_values
        for run in _run_lines(job)
        for raw_line in run.splitlines()
        if raw_line.strip() and not raw_line.strip().startswith("#")
    ]
    echo_lines = [line for line in all_raw_lines if re.match(r"^(?:echo|printf)\b", line)]
    _record(
        failures,
        not echo_lines,
        f"CI has no echo/printf placeholder run commands (found={echo_lines!r})",
    )
    all_command_lines = [line for job in job_values for line in _command_lines(_run_lines(job))]
    bad_shell_lines = [line for line in all_command_lines if re.search(r"&&|\|\||;|`|\$\(", line)]
    _record(
        failures,
        not bad_shell_lines,
        f"CI run commands have no shell metacharacter composition (found={bad_shell_lines!r})",
    )
    _record(
        failures,
        "||" not in all_run_text,
        "no CI run command contains || error swallowing",
    )
    _record(
        failures,
        "secrets." not in ci_text,
        "ci.yml does not reference secrets context",
    )
    _record(
        failures,
        re.search(r"sk-(?:ant-)?[A-Za-z0-9_-]{16,}", ci_text) is None,
        "ci.yml contains no real API key literal",
    )
    _record(
        failures,
        "API_KEY" not in ci_text,
        "ci.yml contains no provider API key environment names",
    )

    unimplemented = (
        "gen_schemas",
        "gen-types",
        "gen:check",
        "typecheck",
        "eslint",
        "prettier",
        "test:unit",
        "test:contract",
        "test:e2e",
    )
    found_fake = [token for token in unimplemented if token in all_run_text]
    _record(
        failures,
        not found_fake,
        f"CI does not fake unimplemented spec toolchain steps (found={found_fake})",
    )
    ui_lint_runs = [
        run for run in all_run_text.splitlines() if re.search(r"\bnpm\b.*\blint\b", run)
    ]
    _record(
        failures,
        not ui_lint_runs,
        f"CI does not fake UI lint step (found={ui_lint_runs!r})",
    )

    package_path = REPO / "src" / "ui" / "package.json"
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _record(failures, False, f"src/ui/package.json parses: {exc}")
        return
    scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
    _record(failures, isinstance(scripts, dict), "src/ui/package.json has scripts object")
    if isinstance(scripts, dict):
        for name in ("build", "test"):
            _record(
                failures,
                isinstance(scripts.get(name), str) and bool(scripts[name].strip()),
                f"UI package script {name!r} exists",
            )
        fake_scripts = [name for name in ("lint", "typecheck", "gen:check") if name in scripts]
        _record(
            failures,
            not fake_scripts,
            f"UI package.json does not fake unimplemented scripts (found={fake_scripts})",
        )
        unknown_scripts = []
        for run in all_run_text.splitlines():
            for match in re.finditer(r"npm\s+(?:--prefix\s+src/ui\s+)?run\s+([\w:-]+)", run):
                script = match.group(1)
                if script not in scripts:
                    unknown_scripts.append(script)
        _record(
            failures,
            not unknown_scripts,
            f"all CI npm run scripts exist in package.json (unknown={unknown_scripts})",
        )


# ---------------------------------------------------------------------------
# CLI cases
# ---------------------------------------------------------------------------


def case_cli_help_and_usage_errors() -> None:
    with _work_area() as (work, tmp):
        before = _snapshot(work)
        help_proc = _run_cli(work, tmp, "--help")
        _assert_cli_ok(help_proc, "se --help")
        for name in ("run", "check", "seal", "gc"):
            if not re.search(rf"(?m)^\s+{re.escape(name)}\s+\S", help_proc.stdout):
                raise AssertionError(f"se --help does not list {name!r}: {help_proc.stdout!r}")
        help_cases: list[tuple[tuple[str, ...], str]] = [
            (("run", "--help"), "--idea"),
            (("check", "--help"), "run-id"),
            (("seal", "--help"), "run-id"),
            (("gc", "--help"), "--all-sealed"),
        ]
        for args, token in help_cases:
            proc = _run_cli(work, tmp, *args)
            _assert_cli_ok(proc, f"se {' '.join(args)}")
            if token not in proc.stdout:
                raise AssertionError(f"se {' '.join(args)} missing {token!r}")
        gc_help = _run_cli(work, tmp, "gc", "--help")
        for flag in (
            "--runs-dir",
            "--older-than",
            "--all-sealed",
            "--dry-run",
            "--yes",
            "--json",
        ):
            if flag not in gc_help.stdout:
                raise AssertionError(f"se gc --help missing {flag}")

        error_cases: list[tuple[tuple[str, ...], str]] = [
            ((), "no args"),
            (("bogus",), "unknown subcommand"),
            (("run",), "run missing --idea"),
            (("check",), "check missing run-id"),
            (("seal",), "seal missing run-id"),
            (("gc", "--all-sealed", "--bogus"), "gc unknown flag"),
        ]
        for args, label in error_cases:
            proc = _run_cli(work, tmp, *args)
            _assert_cli_error(proc, f"usage-{label}", expected=(2,), check_gc=True)
        _assert_unchanged(work, before, "usage-errors")


def _parse_findings(proc: Any, label: str) -> list[dict[str, Any]]:
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"{label}: expected JSONL findings, stdout empty")
    findings: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{label}: line {index + 1} is not JSON: {line!r}") from exc
        if not isinstance(value, dict):
            raise AssertionError(f"{label}: line {index + 1} is not an object")
        if set(value) != FINDING_KEYS:
            raise AssertionError(
                f"{label}: line {index + 1} keys={sorted(value)}, expected={sorted(FINDING_KEYS)}"
            )
        for key in FINDING_KEYS:
            if not isinstance(value[key], str):
                raise AssertionError(f"{label}: line {index + 1} {key} is not a string")
        if not value["file"].strip() or not value["rule"].strip():
            raise AssertionError(f"{label}: line {index + 1} has empty file/rule")
        findings.append(value)
    return findings


def _assert_check_findings(
    work: Path,
    tmp: Path,
    run_id: str,
    label: str,
    predicates: Mapping[str, Callable[[list[dict[str, Any]]], bool]],
) -> list[dict[str, Any]]:
    before = _snapshot(work)
    proc1 = _run_cli(work, tmp, "check", run_id)
    _assert_cli_error(proc1, f"{label}#1")
    findings = _parse_findings(proc1, f"{label}#1")
    after1 = _snapshot(work)
    if before != after1:
        raise AssertionError(f"{label}: run directory changed: {_snapshot_diff(before, after1)}")
    proc2 = _run_cli(work, tmp, "check", run_id)
    _assert_cli_error(proc2, f"{label}#2")
    _parse_findings(proc2, f"{label}#2")
    if proc2.stdout != proc1.stdout:
        raise AssertionError(f"{label}: repeated check output is not deterministic")
    after2 = _snapshot(work)
    if after1 != after2:
        raise AssertionError(
            f"{label}: run directory changed on second check: {_snapshot_diff(after1, after2)}"
        )
    for name, predicate in predicates.items():
        if not predicate(findings):
            raise AssertionError(f"{label}: finding class {name!r} not triggered: {findings!r}")
    return findings


def _schema_hit(findings: list[dict[str, Any]]) -> bool:
    return any(
        "notes.md" in finding["file"] or "notes.md" in finding["message"] for finding in findings
    )


def _vocab_hit(findings: list[dict[str, Any]]) -> bool:
    return any(
        "forbidden token" in finding["message"].lower() and "stale" in finding["message"].lower()
        for finding in findings
    )


def _refs_hit(findings: list[dict[str, Any]]) -> bool:
    return any(
        "design-section" in finding["path"] or "design-section" in finding["message"].lower()
        for finding in findings
    )


def case_check_clean_and_config() -> None:
    with _work_area() as (work, tmp):
        run_dir = work / "runs" / VALID_RUN_ID
        write_check_run(run_dir)
        if (run_dir / "state.json").exists() or (run_dir / "manifest.json").exists():
            raise AssertionError("artifacts-only fixture unexpectedly has state/manifest")
        before = _snapshot(work)
        proc = _run_cli(work, tmp, "check", VALID_RUN_ID)
        _assert_cli_ok(proc, "check-clean")
        if proc.stdout.strip():
            raise AssertionError(f"check-clean: expected empty stdout, got {proc.stdout!r}")
        _assert_unchanged(work, before, "check-clean")

    with _work_area() as (work, tmp):
        _write(work / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        config_run = work / "state" / "runs" / VALID_RUN_ID
        write_check_run(config_run)
        decoy = work / "runs" / VALID_RUN_ID
        write_check_run(decoy)
        _write(decoy / "artifacts" / "notes.md", NOTES_MD)
        before = _snapshot(work)
        proc = _run_cli(work, tmp, "check", VALID_RUN_ID)
        _assert_cli_ok(proc, "check-custom-runs-dir")
        if proc.stdout.strip():
            raise AssertionError(
                f"check-custom-runs-dir: expected empty stdout, got {proc.stdout!r}"
            )
        _assert_unchanged(work, before, "check-custom-runs-dir")


def case_check_finding_classes() -> None:
    with _work_area() as (work, tmp):
        run_dir = work / "runs" / VALID_RUN_ID
        write_check_run(run_dir)
        _write(run_dir / "artifacts" / "notes.md", NOTES_MD)
        _write(
            run_dir / "artifacts" / "proposal.md",
            (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8") + "\nstale\n",
        )
        _write(
            run_dir / "artifacts" / "task.md",
            (run_dir / "artifacts" / "task.md")
            .read_text(encoding="utf-8")
            .replace("design-section: 1;", "design-section: 9;", 1),
        )
        _assert_check_findings(
            work,
            tmp,
            VALID_RUN_ID,
            "check-three-classes-fixture",
            {"check_schema": _schema_hit, "check_vocab": _vocab_hit, "check_refs": _refs_hit},
        )


def case_check_invalid_run_ids() -> None:
    with _work_area() as (work, tmp):
        write_check_run(work / "escape")
        outside = work / "outside" / VALID_RUN_ID
        write_check_run(outside)
        runs = work / "runs"
        runs.mkdir()
        before = _snapshot(work)
        cases = [
            ("../escape", "parent traversal"),
            (f"../outside/{VALID_RUN_ID}", "traversal to outside run"),
            ("..\\escape", "windows traversal"),
            ("..", "dotdot"),
            ("a/b", "nested slash"),
            ("", "empty"),
            (f"{VALID_RUN_ID}.", "trailing dot"),
            (str(outside), "absolute outside"),
            (MISSING_RUN_ID, "missing run"),
        ]
        for run_id, description in cases:
            proc = _run_cli(work, tmp, "check", run_id)
            label = f"check-invalid-{description} ({run_id!r})"
            _assert_cli_error(proc, label)
            _assert_unchanged(work, before, label)


def _assert_manifest_sealed(run_dir: Path, before_manifest: Mapping[str, Any], label: str) -> str:
    after = _read_json(run_dir / "manifest.json")
    if not isinstance(after, dict):
        raise AssertionError(f"{label}: manifest.json is not a JSON object")
    sealed_at = after.get("sealed_at")
    if not isinstance(sealed_at, str) or not sealed_at.strip():
        raise AssertionError(f"{label}: manifest.sealed_at not written: {sealed_at!r}")
    if sealed_at != sealed_at.strip():
        raise AssertionError(f"{label}: manifest.sealed_at has surrounding whitespace")
    candidate = sealed_at[:-1] + "+00:00" if sealed_at.endswith("Z") else sealed_at
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise AssertionError(f"{label}: sealed_at not ISO: {sealed_at!r}") from exc
    if parsed.tzinfo is None:
        raise AssertionError(f"{label}: sealed_at has no timezone: {sealed_at!r}")
    before_other = {k: v for k, v in before_manifest.items() if k != "sealed_at"}
    after_other = {k: v for k, v in after.items() if k != "sealed_at"}
    if before_other != after_other:
        raise AssertionError(f"{label}: manifest fields other than sealed_at changed")
    return sealed_at


def _assert_changelog_generated(run_dir: Path, run_id: str, label: str) -> None:
    path = run_dir / "artifacts" / "CHANGELOG.md"
    if not path.is_file():
        raise AssertionError(f"{label}: missing generated artifacts/CHANGELOG.md")
    text = path.read_text(encoding="utf-8")
    for token in (f"## [{run_id}]", "T1.1", COMMIT, "src/app.py", "### Added"):
        if token not in text:
            raise AssertionError(f"{label}: generated CHANGELOG.md missing {token!r}")


def case_seal_success_and_idempotency() -> None:
    with _work_area() as (work, tmp):
        run_id = VALID_RUN_ID
        run_dir = work / "runs" / run_id
        statuses = _all_statuses("approved")
        statuses["discussion"] = "draft"
        write_seal_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        for path in run_dir.rglob("*"):
            if path.is_file():
                os.utime(path, ns=(OLD_NS, OLD_NS))
        before_docs = _capture_seal_docs(run_dir)
        proc = _run_cli(work, tmp, "seal", run_id)
        _assert_cli_ok(proc, "seal-completed-null")
        sealed_at = _assert_manifest_sealed(run_dir, before_manifest, "seal-completed-null")
        _assert_sealed_docs(run_dir, before_docs, statuses, "seal-completed-null")
        _assert_changelog_generated(run_dir, run_id, "seal-completed-null")
        manifest_mtime = (run_dir / "manifest.json").stat().st_mtime_ns
        if manifest_mtime <= OLD_NS:
            raise AssertionError("seal-completed-null: manifest.json was not rewritten")
        other_mtimes = [
            path.stat().st_mtime_ns
            for path in run_dir.rglob("*")
            if path.is_file() and path.name != "manifest.json"
        ]
        if manifest_mtime < max(other_mtimes):
            raise AssertionError(
                "seal-completed-null: manifest.json not written after frozen docs/CHANGELOG"
            )
        after_first = _snapshot(run_dir)
        proc2 = _run_cli(work, tmp, "seal", run_id)
        _assert_cli_ok(proc2, "seal-idempotent")
        if _read_json(run_dir / "manifest.json").get("sealed_at") != sealed_at:
            raise AssertionError("seal-idempotent: sealed_at changed on second call")
        _assert_unchanged(run_dir, after_first, "seal-idempotent")

    with _work_area() as (work, tmp):
        run_id = "20261220T000000000000Z-fa11ed01"
        run_dir = work / "state" / "runs" / run_id
        _write(work / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        statuses = _all_statuses("approved")
        write_seal_run(run_dir, statuses=statuses, state_status="failed", sealed_at="")
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _capture_seal_docs(run_dir)
        proc = _run_cli(work, tmp, "seal", run_id)
        _assert_cli_ok(proc, "seal-failed-custom-runs-dir")
        _assert_manifest_sealed(run_dir, before_manifest, "seal-failed-custom-runs-dir")
        _assert_sealed_docs(run_dir, before_docs, statuses, "seal-failed-custom-runs-dir")
        _assert_changelog_generated(run_dir, run_id, "seal-failed-custom-runs-dir")
        if _read_json(run_dir / "state.json").get("status") != "failed":
            raise AssertionError("seal-failed-custom-runs-dir: state.status changed")
        if (work / "runs").exists():
            raise AssertionError("seal-failed-custom-runs-dir: default runs/ was created")

    with _work_area() as (work, tmp):
        run_id = "20261220T000000000000Z-exist01"
        run_dir = work / "runs" / run_id
        statuses = _all_statuses("approved")
        write_seal_run(
            run_dir,
            statuses=statuses,
            state_status="completed",
            sealed_at=None,
            include_changelog_md=True,
        )
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _capture_seal_docs(run_dir)
        changelog = run_dir / "artifacts" / "CHANGELOG.md"
        changelog_before = _file_state(changelog)
        proc = _run_cli(work, tmp, "seal", run_id)
        _assert_cli_ok(proc, "seal-existing-changelog")
        _assert_manifest_sealed(run_dir, before_manifest, "seal-existing-changelog")
        _assert_sealed_docs(run_dir, before_docs, statuses, "seal-existing-changelog")
        if _file_state(changelog) != changelog_before:
            raise AssertionError("seal-existing-changelog: existing CHANGELOG.md changed")


def case_seal_errors_and_idempotent_sealed() -> None:
    with _work_area() as (work, tmp):
        run_id = "20261220T000000000000Z-alr001"
        run_dir = work / "runs" / run_id
        statuses = _all_statuses("approved")
        write_seal_run(
            run_dir, statuses=statuses, state_status="completed", sealed_at=EXISTING_SEALED_AT
        )
        before = _snapshot(run_dir)
        proc = _run_cli(work, tmp, "seal", run_id)
        _assert_cli_ok(proc, "seal-already-sealed")
        _assert_unchanged(run_dir, before, "seal-already-sealed")
        if _read_json(run_dir / "manifest.json").get("sealed_at") != EXISTING_SEALED_AT:
            raise AssertionError("seal-already-sealed: sealed_at changed")
        if (run_dir / "artifacts" / "CHANGELOG.md").exists():
            raise AssertionError("seal-already-sealed: no-op generated CHANGELOG.md")

    error_cases: list[tuple[str, Any, str | None, str | None]] = [
        ("running", "running", None, None),
        ("paused", "paused", None, None),
        ("needs-human", "needs_human", None, None),
        ("missing-manifest", "completed", None, "__DELETE_MANIFEST__"),
        ("missing-state", "completed", None, "__DELETE_STATE__"),
        ("malformed-manifest", "completed", "{bad json\n", None),
        ("malformed-state", "completed", None, "{bad json\n"),
    ]
    for index, (name, state_status, manifest_raw, state_raw) in enumerate(error_cases):
        with _work_area() as (work, tmp):
            run_id = f"20261220T000000000000Z-err{index:04d}"
            run_dir = work / "runs" / run_id
            write_seal_run(
                run_dir,
                statuses=_all_statuses("approved"),
                state_status=state_status,
                sealed_at=None,
            )
            if manifest_raw == "__DELETE_MANIFEST__":
                (run_dir / "manifest.json").unlink()
            elif manifest_raw is not None:
                _write(run_dir / "manifest.json", manifest_raw)
            if state_raw == "__DELETE_STATE__":
                (run_dir / "state.json").unlink()
            elif state_raw is not None:
                _write(run_dir / "state.json", state_raw)
            before = _snapshot(work)
            proc = _run_cli(work, tmp, "seal", run_id)
            label = f"seal-error-{name}"
            _assert_cli_error(proc, label)
            _assert_unchanged(work, before, label)
            if (run_dir / "artifacts" / "CHANGELOG.md").exists():
                raise AssertionError(f"{label}: error path generated CHANGELOG.md")
            manifest_path = run_dir / "manifest.json"
            if manifest_path.is_file():
                try:
                    manifest = _read_json(manifest_path)
                except (OSError, ValueError):
                    manifest = None
                if isinstance(manifest, dict) and manifest.get("sealed_at") not in (None, ""):
                    raise AssertionError(f"{label}: error path wrote sealed_at")

    with _work_area() as (work, tmp):
        outside = work / "outside" / VALID_RUN_ID
        write_seal_run(
            outside,
            statuses=_all_statuses("approved"),
            state_status="completed",
            sealed_at=None,
        )
        write_seal_run(
            work / "escape",
            statuses=_all_statuses("approved"),
            state_status="completed",
            sealed_at=None,
        )
        (work / "runs").mkdir()
        before = _snapshot(work)
        cases = [
            ("../escape", "parent traversal"),
            (f"../outside/{VALID_RUN_ID}", "outside traversal"),
            ("..\\escape", "windows traversal"),
            ("..", "dotdot"),
            ("a\\b", "backslash"),
            ("", "empty"),
            (f"{VALID_RUN_ID}.", "trailing dot"),
            (str(outside), "absolute outside"),
            (MISSING_RUN_ID, "missing run"),
        ]
        for run_id, description in cases:
            proc = _run_cli(work, tmp, "seal", run_id)
            label = f"seal-invalid-{description} ({run_id!r})"
            _assert_cli_error(proc, label)
            _assert_unchanged(work, before, label)


def _parse_report(proc: Any, label: str) -> dict[str, Any]:
    raw = proc.stdout.strip()
    if not raw:
        raise AssertionError(f"{label}: --json stdout is empty; stderr={proc.stderr!r}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"{label}: stdout is not a single JSON object: {raw!r}") from exc
    if not isinstance(data, dict):
        raise AssertionError(f"{label}: report is not an object")
    if set(data) != REPORT_KEYS:
        raise AssertionError(f"{label}: report keys={sorted(data)} expected={sorted(REPORT_KEYS)}")
    if type(data["dry_run"]) is not bool:
        raise AssertionError(f"{label}: dry_run is not bool")
    deleted = data["deleted"]
    if not isinstance(deleted, list) or not all(isinstance(i, str) and i for i in deleted):
        raise AssertionError(f"{label}: deleted must be a list of nonempty strings")
    if len(set(deleted)) != len(deleted):
        raise AssertionError(f"{label}: deleted contains duplicates")
    skipped = data["skipped"]
    if not isinstance(skipped, list):
        raise AssertionError(f"{label}: skipped must be a list")
    for index, item in enumerate(skipped):
        if not isinstance(item, dict) or set(item) != SKIP_KEYS:
            raise AssertionError(f"{label}: skipped[{index}] invalid: {item!r}")
        if not isinstance(item["run_id"], str) or not item["run_id"].strip():
            raise AssertionError(f"{label}: skipped[{index}].run_id invalid")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            raise AssertionError(f"{label}: skipped[{index}].reason invalid")
    return data


def _skipped_map(data: Mapping[str, Any]) -> dict[str, str]:
    return {item["run_id"]: item["reason"] for item in data["skipped"]}


def case_gc_arguments_and_help() -> None:
    with _work_area() as (work, tmp):
        run_id = "20261220T000000000000Z-arg0001"
        _write_gc_work_run(work / "runs" / run_id)
        before = _snapshot(work)
        exact_two: list[tuple[tuple[str, ...], str]] = [
            (("gc",), "no args"),
            (("gc", "--runs-dir", "runs"), "missing selection"),
            (("gc", "--all-sealed", "--older-than", "1d", "--yes"), "both selections"),
            (("gc", "--all-sealed", "--bogus"), "unknown flag"),
            (("gc", "--all-sealed", "--yes", "extra"), "extra positional"),
            (("gc", "--older-than", "--yes"), "missing older-than value"),
        ]
        for args, label in exact_two:
            proc = _run_cli(work, tmp, *args)
            _assert_cli_error(proc, f"gc-args-{label}", expected=(2,), check_gc=True)
            _assert_unchanged(work, before, f"gc-args-{label}")
        invalid_durations = ["0d", "-1d", "1", "d", "1s", "1.5d", "01d", ""]
        for value in invalid_durations:
            proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--older-than", value, "--yes")
            label = f"gc-invalid-duration-{value!r}"
            _assert_cli_error(proc, label, expected=(1, 2), check_gc=True)
            _assert_unchanged(work, before, label)


def _write_gc_work_run(
    run_dir: Path,
    *,
    sealed_at: Any = OLD_SEALED_AT,
    state_status: Any = "completed",
) -> None:
    write_gc_run(run_dir, sealed_at=sealed_at, state_status=state_status)


def case_gc_dry_run_and_yes_required() -> None:
    with _work_area() as (work, tmp):
        runs = work / "runs"
        sealed_id = "20261220T000000000000Z-dry0001"
        unsealed_id = "20261220T000000000000Z-dry0002"
        write_gc_run(runs / sealed_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        write_gc_run(runs / unsealed_id, sealed_at=None, state_status="completed")
        before = _snapshot(work)
        proc = _run_cli(
            work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--dry-run", "--json"
        )
        _assert_cli_ok(proc, "gc-dry-run-json")
        data = _parse_report(proc, "gc-dry-run-json")
        if data["dry_run"] is not True:
            raise AssertionError("gc-dry-run-json: dry_run should be true")
        if data["deleted"] != [sealed_id]:
            raise AssertionError(f"gc-dry-run-json: deleted={data['deleted']!r}")
        if unsealed_id not in _skipped_map(data):
            raise AssertionError("gc-dry-run-json: unsealed run missing from skipped")
        _assert_unchanged(work, before, "gc-dry-run-json")

        human = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--dry-run")
        _assert_cli_ok(human, "gc-dry-run-human")
        output = _combined(human)
        for run_id in (sealed_id, unsealed_id):
            if run_id not in output:
                raise AssertionError(f"gc-dry-run-human: output missing {run_id}")
        _assert_unchanged(work, before, "gc-dry-run-human")

        no_yes = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed")
        _assert_cli_error(no_yes, "gc-no-yes", expected=(2,), check_gc=True)
        if sealed_id not in _combined(no_yes):
            raise AssertionError("gc-no-yes: output does not print planned deletion")
        _assert_unchanged(work, before, "gc-no-yes")

        no_yes_json = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--json")
        _assert_cli_error(no_yes_json, "gc-no-yes-json", expected=(2,), check_gc=True)
        report = _parse_report(no_yes_json, "gc-no-yes-json")
        if report["dry_run"] is not True:
            raise AssertionError(
                "gc-no-yes-json: missing --yes must emit a dry-run plan (dry_run=true)"
            )
        if report["deleted"] != [sealed_id]:
            raise AssertionError(
                f"gc-no-yes-json: plan deleted should contain only {sealed_id}: "
                f"{report['deleted']!r}"
            )
        unsealed_skipped = _skipped_map(report)
        if unsealed_id not in unsealed_skipped:
            raise AssertionError(
                f"gc-no-yes-json: plan skipped missing unsealed {unsealed_id}: {report['skipped']!r}"
            )
        _assert_unchanged(work, before, "gc-no-yes-json")


def case_gc_delete_tree_and_keep_unsealed() -> None:
    with _work_area() as (work, tmp):
        runs = work / "runs"
        completed_id = "20261220T000000000000Z-del0001"
        failed_id = "20261220T000000000000Z-del0002"
        write_gc_run(runs / completed_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        write_gc_run(runs / failed_id, sealed_at=OLD_SEALED_AT, state_status="failed")
        unsealed = (
            ("20261220T000000000000Z-uns0001", None, "completed"),
            ("20261220T000000000000Z-uns0002", "", "failed"),
            ("20261220T000000000000Z-uns0003", _ABSENT, "completed"),
            ("20261220T000000000000Z-uns0004", None, "failed"),
        )
        for run_id, sealed_at, status in unsealed:
            write_gc_run(runs / run_id, sealed_at=sealed_at, state_status=status)
        before_unsealed = {run_id: _snapshot(runs / run_id) for run_id, _, _ in unsealed}
        proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_ok(proc, "gc-delete-all-sealed")
        data = _parse_report(proc, "gc-delete-all-sealed")
        if data["dry_run"] is not False:
            raise AssertionError("gc-delete-all-sealed: dry_run should be false")
        if set(data["deleted"]) != {completed_id, failed_id}:
            raise AssertionError(f"gc-delete-all-sealed: deleted={data['deleted']!r}")
        skipped = _skipped_map(data)
        for run_id in (completed_id, failed_id):
            if (runs / run_id).exists():
                raise AssertionError(f"gc-delete-all-sealed: {run_id} not deleted")
        for run_id, _, _ in unsealed:
            if run_id not in skipped:
                raise AssertionError(f"gc-delete-all-sealed: {run_id} not reported skipped")
            if not (runs / run_id).is_dir():
                raise AssertionError(f"gc-delete-all-sealed: unsealed {run_id} was deleted")
            _assert_unchanged(runs / run_id, before_unsealed[run_id], f"unsealed-{run_id}")
        if not runs.is_dir():
            raise AssertionError("gc-delete-all-sealed: runs directory itself was deleted")


def case_gc_corrupt_skipped_valid_deleted() -> None:
    with _work_area() as (work, tmp):
        runs = work / "runs"
        valid_id = "20261220T000000000000Z-val0001"
        write_gc_run(runs / valid_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        corrupts: list[str] = []
        running_id = "20261220T000000000000Z-cor0001"
        write_gc_run(runs / running_id, sealed_at=OLD_SEALED_AT, state_status="running")
        corrupts.append(running_id)
        bad_iso_id = "20261220T000000000000Z-cor0002"
        write_gc_run(runs / bad_iso_id, sealed_at="not-a-date", state_status="completed")
        corrupts.append(bad_iso_id)
        bad_manifest_id = "20261220T000000000000Z-cor0003"
        write_gc_run(
            runs / bad_manifest_id,
            sealed_at=OLD_SEALED_AT,
            manifest_raw="{bad json\n",
        )
        corrupts.append(bad_manifest_id)
        before_corrupt = {run_id: _snapshot(runs / run_id) for run_id in corrupts}
        proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_error(proc, "gc-corrupt-mixed", expected=(1,), check_gc=True)
        data = _parse_report(proc, "gc-corrupt-mixed")
        if data["dry_run"] is not False:
            raise AssertionError("gc-corrupt-mixed: dry_run should be false")
        if data["deleted"] != [valid_id]:
            raise AssertionError(f"gc-corrupt-mixed: deleted={data['deleted']!r}")
        if (runs / valid_id).exists():
            raise AssertionError("gc-corrupt-mixed: valid sealed run not deleted")
        skipped = _skipped_map(data)
        for run_id in corrupts:
            if run_id not in skipped:
                raise AssertionError(f"gc-corrupt-mixed: corrupt {run_id} not skipped")
            _assert_unchanged(runs / run_id, before_corrupt[run_id], f"corrupt-{run_id}")


def case_gc_nested_not_recursed() -> None:
    with _work_area() as (work, tmp):
        runs = work / "runs"
        valid_id = "20261220T000000000000Z-nest0001"
        write_gc_run(runs / valid_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        group = runs / "group"
        nested_id = "20261220T000000000000Z-nest0002"
        nested_dir = group / "deeper" / nested_id
        write_gc_run(nested_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        before_group = _snapshot(group)
        proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_error(proc, "gc-nested-not-recursed", expected=(1,), check_gc=True)
        data = _parse_report(proc, "gc-nested-not-recursed")
        if data["dry_run"] is not False:
            raise AssertionError("gc-nested-not-recursed: dry_run should be false")
        if data["deleted"] != [valid_id]:
            raise AssertionError(
                "gc-nested-not-recursed: deleted should only be direct sealed run "
                f"{valid_id}: {data['deleted']!r}"
            )
        if (runs / valid_id).exists():
            raise AssertionError("gc-nested-not-recursed: direct sealed run not deleted")
        if nested_id in data["deleted"]:
            raise AssertionError("gc-nested-not-recursed: nested run reported deleted")
        skipped = _skipped_map(data)
        if "group" not in skipped:
            raise AssertionError(
                f"gc-nested-not-recursed: direct dir 'group' not skipped: {data['skipped']!r}"
            )
        if nested_id in skipped:
            raise AssertionError("gc-nested-not-recursed: gc descended into nested run")
        if not (nested_dir / "manifest.json").is_file():
            raise AssertionError("gc-nested-not-recursed: nested run tree was removed")
        _assert_unchanged(group, before_group, "gc-nested-not-recursed-group")


def case_gc_older_than_utc_cutoff() -> None:
    with _work_area() as (work, tmp):
        runs = work / "runs"
        old_z_id = "20261220T000000000000Z-oldz001"
        old_offset_id = "20261220T000000000000Z-oldo001"
        young_id = "20261220T000000000000Z-yng0001"
        now = datetime.now(timezone.utc)
        old_offset = (now - timedelta(minutes=10)).astimezone(timezone(timedelta(hours=8)))
        young_offset = (now - timedelta(seconds=30)).astimezone(timezone(timedelta(hours=-8)))
        write_gc_run(runs / old_z_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        write_gc_run(
            runs / old_offset_id,
            sealed_at=old_offset.isoformat(timespec="seconds"),
            state_status="completed",
        )
        write_gc_run(
            runs / young_id,
            sealed_at=young_offset.isoformat(timespec="seconds"),
            state_status="completed",
        )
        before_young = _snapshot(runs / young_id)
        proc = _run_cli(
            work, tmp, "gc", "--runs-dir", "runs", "--older-than", "5m", "--yes", "--json"
        )
        _assert_cli_ok(proc, "gc-older-than-utc")
        data = _parse_report(proc, "gc-older-than-utc")
        if set(data["deleted"]) != {old_z_id, old_offset_id}:
            raise AssertionError(f"gc-older-than-utc: deleted={data['deleted']!r}")
        skipped = _skipped_map(data)
        if young_id not in skipped:
            raise AssertionError("gc-older-than-utc: young run not skipped")
        if (runs / old_z_id).exists() or (runs / old_offset_id).exists():
            raise AssertionError("gc-older-than-utc: old sealed run not deleted")
        _assert_unchanged(runs / young_id, before_young, "gc-older-than-utc-young")


def case_gc_dotdot_and_regular_files() -> None:
    with _work_area() as (work, tmp):
        outer_runs = work / "runs"
        outside_id = "20261220T000000000000Z-out0001"
        write_gc_run(outer_runs / outside_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        proj = work / "proj"
        proj_runs = proj / "runs"
        inside_id = "20261220T000000000000Z-in0001"
        write_gc_run(proj_runs / inside_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        before = _snapshot(work)
        bad_paths = ["../runs", "runs/../runs"]
        for bad in bad_paths:
            proc = _run_cli(proj, tmp, "gc", "--runs-dir", bad, "--all-sealed", "--yes", "--json")
            label = f"gc-runs-dir-dotdot-{bad!r}"
            _assert_cli_error(proc, label, expected=(1, 2), check_gc=True)
            _assert_unchanged(work, before, label)

    with _work_area() as (work, tmp):
        runs = work / "runs"
        runs.mkdir()
        files = [
            runs / "stray.txt",
            runs / "not-a-run.json",
            runs / "20261220T000000000000Z-file001",
        ]
        for path in files:
            _write(path, "plain file content\n")
        states = {path: _file_state(path) for path in files}
        valid_id = "20261220T000000000000Z-real001"
        write_gc_run(runs / valid_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_ok(proc, "gc-direct-files")
        data = _parse_report(proc, "gc-direct-files")
        if data["deleted"] != [valid_id]:
            raise AssertionError(f"gc-direct-files: deleted={data['deleted']!r}")
        if (runs / valid_id).exists():
            raise AssertionError("gc-direct-files: valid run not deleted")
        for path, state in states.items():
            if not path.is_file() or _file_state(path) != state:
                raise AssertionError(f"gc-direct-files: direct file changed: {path.name}")


def case_gc_links_and_worktrees() -> None:
    with _work_area() as (work, tmp):
        outside_id = "20261220T000000000000Z-link001"
        outside_dir = work / "outside" / outside_id
        write_gc_run(outside_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        runs = work / "runs"
        runs.mkdir()
        link = runs / outside_id
        link_kind = _make_dir_link(link, outside_dir)
        print(f"INFO: created directory link via {link_kind}", flush=True)
        if not _is_link(link):
            raise AssertionError("gc-direct-link: created child is not a symlink/junction")
        before_outside = _snapshot(outside_dir)
        before_runs = _snapshot(runs)
        proc = _run_cli(work, tmp, "gc", "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_ok(proc, "gc-direct-link")
        data = _parse_report(proc, "gc-direct-link")
        if outside_id in data["deleted"]:
            raise AssertionError("gc-direct-link: followed symlink/junction child")
        if not os.path.lexists(link) or not _is_link(link):
            raise AssertionError("gc-direct-link: link child was removed")
        _assert_unchanged(outside_dir, before_outside, "gc-direct-link-outside")
        _assert_unchanged(runs, before_runs, "gc-direct-link-runs")

    with _work_area() as (work, tmp):
        runs = work / "runs"
        run_id = "20261220T000000000000Z-wt00001"
        write_gc_run(runs / run_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        se_dir = work / ".se"
        _write(se_dir / "worktrees" / "wt1" / "project" / "file.txt", "worktree file\n")
        write_gc_run(
            se_dir / "worktrees" / "wt1" / "20261220T000000000000Z-wtseal1",
            sealed_at=OLD_SEALED_AT,
            state_status="completed",
        )
        before_se = _snapshot(se_dir)
        proc = _run_cli(work, tmp, "gc", "--all-sealed", "--yes", "--json")
        _assert_cli_ok(proc, "gc-worktrees-default")
        data = _parse_report(proc, "gc-worktrees-default")
        if data["deleted"] != [run_id]:
            raise AssertionError(f"gc-worktrees-default: deleted={data['deleted']!r}")
        if (runs / run_id).exists():
            raise AssertionError("gc-worktrees-default: candidate run not deleted")
        _assert_unchanged(se_dir, before_se, "gc-worktrees-default-se")


CLI_CASES: list[tuple[str, Callable[[], None]]] = [
    ("cli-help-and-usage-errors", case_cli_help_and_usage_errors),
    ("check-clean-artifacts-and-config", case_check_clean_and_config),
    ("check-finding-classes-deterministic", case_check_finding_classes),
    ("check-invalid-and-missing-run-ids", case_check_invalid_run_ids),
    ("seal-success-failed-and-idempotent", case_seal_success_and_idempotency),
    ("seal-errors-and-invalid-run-ids", case_seal_errors_and_idempotent_sealed),
    ("gc-arguments-durations", case_gc_arguments_and_help),
    ("gc-dry-run-and-yes-required", case_gc_dry_run_and_yes_required),
    ("gc-delete-whole-tree-keep-unsealed", case_gc_delete_tree_and_keep_unsealed),
    ("gc-corrupt-mixed-continues", case_gc_corrupt_skipped_valid_deleted),
    ("gc-nested-not-recursed", case_gc_nested_not_recursed),
    ("gc-older-than-utc-cutoff", case_gc_older_than_utc_cutoff),
    ("gc-dotdot-rejected-and-files-safe", case_gc_dotdot_and_regular_files),
    ("gc-link-and-worktrees-safe", case_gc_links_and_worktrees),
]


# ---------------------------------------------------------------------------
# clean clone gate
# ---------------------------------------------------------------------------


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
            if child.name.startswith(TEMP_PREFIXES):
                entries.add(f"{root}::{child.name}")
    return entries


def _work_temp_residue() -> list[str]:
    leftovers: list[str] = []
    for root in _os_temp_roots():
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if child.name.startswith("se-v66-"):
                leftovers.append(str(child))
    return sorted(leftovers)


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


def _clean_clone_env(child_tmp: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "SE_PROVIDER",
        "SE_MODEL_PROVIDER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "NODE_PATH",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "UV_PROJECT_ENVIRONMENT",
    ):
        env.pop(key, None)
    for key in list(env):
        upper = key.upper()
        if upper.endswith(("_API_KEY", "_SECRET", "_TOKEN")):
            env.pop(key, None)
    env.update(
        {
            "SE_PROVIDER": "1",
            "ANTHROPIC_API_KEY": "verify-fake-anthropic-key",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
            "DEEPSEEK_API_KEY": "verify-fake-deepseek-key",
            "OPENAI_API_KEY": "verify-fake-openai-key",
            "VIRTUAL_ENV": str(child_tmp.parent / "bogus-venv"),
            "PYTHONPATH": str(child_tmp.parent / "bogus-pythonpath"),
            "NODE_PATH": str(child_tmp.parent / "bogus-node-path"),
            "TMP": str(child_tmp),
            "TEMP": str(child_tmp),
            "TMPDIR": str(child_tmp),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "NODE_DISABLE_COMPILE_CACHE": "1",
        }
    )
    return env


def _repo_snapshot() -> tuple[str, str, dict[str, str]]:
    head_proc = _git("rev-parse", "HEAD")
    status_proc = _git("status", "--porcelain=v1", "--untracked-files=all")
    listed_proc = _git("ls-files", "-z")
    for name, proc in (
        ("rev-parse", head_proc),
        ("status", status_proc),
        ("ls-files", listed_proc),
    ):
        if proc.returncode != 0:
            raise AssertionError(
                f"git {name} failed while snapshotting repo: "
                + proc.stderr.decode("utf-8", errors="replace").strip()
            )
    head = head_proc.stdout.decode("utf-8", errors="replace").strip()
    status = status_proc.stdout.decode("utf-8", errors="replace")
    hashes: dict[str, str] = {}
    for raw in listed_proc.stdout.split(b"\0"):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        try:
            hashes[relative] = hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
        except OSError as exc:
            hashes[relative] = f"<error:{exc}>"
    return head, status, hashes


def case_clean_clone_gate(failures: list[str]) -> None:
    if not CLEAN_CLONE_SCRIPT.is_file():
        _record(failures, False, f"clean clone script exists: {CLEAN_CLONE_SCRIPT}")
        return
    print(
        "INFO: starting clean clone gate (uv sync + npm ci + full pytest; "
        f"timeout {CLEAN_TIMEOUT_S}s)",
        flush=True,
    )
    with _work_area() as (_work, tmp):
        before_repo: tuple[str, str, dict[str, str]] | None = None
        try:
            before_repo = _repo_snapshot()
        except AssertionError as exc:
            _record(failures, False, f"snapshot outer repo before clean clone: {exc}")
        temp_before = _temp_prefix_snapshot()
        started = time.monotonic()
        returncode, output, timed_out = _run_streaming(
            [sys.executable, "tools/clean_clone_check.py"],
            cwd=REPO,
            env=_clean_clone_env(tmp),
            timeout_s=CLEAN_TIMEOUT_S,
        )
        elapsed = time.monotonic() - started
        temp_after = _temp_prefix_snapshot()
        print(
            f"INFO: clean clone finished returncode={returncode} "
            f"timed_out={timed_out} elapsed={elapsed:.1f}s",
            flush=True,
        )
        _record(
            failures,
            not timed_out,
            f"clean clone finishes within {CLEAN_TIMEOUT_S}s (elapsed {elapsed:.1f}s)",
        )
        _record(failures, returncode == 0, f"clean clone exits 0 (returncode={returncode})")
        _record(
            failures,
            CI_MARKER in output,
            f"clean clone output contains {CI_MARKER!r}",
        )
        leaked = sorted(temp_after - temp_before)
        _record(
            failures,
            not leaked,
            f"no new se-c-*/t-* residue under OS temp roots (leaked={leaked[:10]})",
        )
        export_paths = _logged_export_paths(output)
        _record(
            failures,
            bool(export_paths),
            f"clean clone logged its export path (found={len(export_paths)})",
        )
        remaining = [str(path) for path in export_paths if os.path.lexists(str(path))]
        _record(
            failures,
            not remaining,
            f"logged clean clone export path removed (remaining={remaining[:5]})",
        )
        if returncode != 0 or timed_out:
            tail = [line for line in output.splitlines() if line.strip()][-30:]
            print("--- clean clone output tail ---", flush=True)
            for line in tail:
                print(line, flush=True)
        if before_repo is not None:
            try:
                after_repo = _repo_snapshot()
            except AssertionError as exc:
                _record(failures, False, f"snapshot outer repo after clean clone: {exc}")
            else:
                _record(
                    failures,
                    after_repo[0] == before_repo[0],
                    f"outer repo HEAD unchanged ({before_repo[0]} -> {after_repo[0]})",
                )
                _record(
                    failures,
                    after_repo[1] == before_repo[1],
                    "outer repo git status unchanged",
                )
                changed = sorted(
                    path
                    for path in set(before_repo[2]) | set(after_repo[2])
                    if before_repo[2].get(path) != after_repo[2].get(path)
                )
                _record(
                    failures,
                    not changed,
                    f"outer repo tracked file hashes unchanged (changed={changed[:10]})",
                )


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    print("verify #66 stage5-verify", flush=True)
    failures: list[str] = []
    passed = 0

    _check_backlog_scope_docs(failures)
    _check_ci_config(failures)

    for name, case in CLI_CASES:
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - any failure is a red verification
            label = f"{name}: {_clip(exc, 900)}"
            print(f"FAIL {label}", flush=True)
            failures.append(label)
        else:
            passed += 1
            print(f"PASS {name}", flush=True)

    case_clean_clone_gate(failures)

    residue = _work_temp_residue()
    _record(
        failures,
        not residue,
        f"no se-v66-* work temp residue under OS temp roots (found={residue[:10]})",
    )

    if failures:
        print(f"verify #66 result: FAIL ({len(failures)} failed checks)", flush=True)
        return 1
    print(
        f"verify #66 result: PASS (ticket 66 stage5-verify OK; {passed} CLI case groups)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
