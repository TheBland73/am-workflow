#!/usr/bin/env python3
"""#61 se-seal 独立黑盒验证（D-098，仅标准库 + 公开 API）。

通过公开 API ``from se.orchestrator import Sealer``（``Sealer(run_dir).seal()``）
与真实 CLI 子进程 ``python -m se seal <run-id>``（``PYTHONPATH=<worktree>/src``，
cwd 为系统临时目录）验收 ``docs/spec-infra.md`` §1.4、``docs/spec-doc-contracts.md``
§3.10 / §4 / §8、``docs/spec-evaluation.md`` §6.5、``docs/spec-orchestrator.md``
封存顺序、``CLAUDE.md`` 与 BACKLOG #61：

1. 未封存的 ``completed`` / ``failed`` run（``manifest.sealed_at`` 为 null / 缺失 /
   空串）可封存：返回 ISO ``sealed_at``，manifest 精确记录且保留其它字段；已批准
   文档 ``approved -> frozen``（D-069 内容哈希前 8 位、``depends_on`` 指向目标
   frozen 版本、其余行不变）；草稿文档保持 draft；缺失 ``CHANGELOG.md`` 时从
   ``changelog.ndjson`` 生成（含 run-id / task / commit），已存在则不覆盖。
2. 幂等：第二次调用 / 已 sealed run 返回原 ``sealed_at``，run 目录字节与 mtime
   （含目录）完全不变；CLI 同样退出 0 且不再写盘。
3. 顺序：``manifest.sealed_at`` 是最后一次写入（对比文件 mtime），错误路径不留
   任何部分写入（整目录快照不变，不生成 CHANGELOG、不冻结文档）。
4. 错误：缺失 run / 非目录 / 缺失或损坏的 manifest/state / 非对象 JSON / 非终态或
   非法 status 均以干净异常（FileNotFoundError/NotADirectoryError/ValueError/OSError）
   报错且不修改文件；CLI 退出 1、非空错误信息、无 traceback。
5. CLI 路径安全与 ``se check`` 一致：拒绝路径穿越、绝对路径、空串、空白、斜杠、
   尾随点、缺失 run 与 symlink/junction 逃逸，退出 1 且不修改任何文件；默认
   ``runs/`` 与 ``se.toml`` 的 ``[paths] runs_dir`` 均生效；``se --help`` 仍列出
   ``run`` / ``check`` 并新增 ``seal``。

在 #61 未实现（``se.orchestrator`` 无 ``Sealer``、无 ``seal`` 子命令）时本脚本
失败退出 1。不访问网络；所有夹具建在系统临时目录。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.dont_write_bytecode = True

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"
VALID_RUN_ID = "20261220T000000000000Z-abcdef12"
MISSING_RUN_ID = "20261220T000000000000Z-deadbeef"
EXISTING_SEALED_AT = "2026-01-02T03:04:05Z"
OLD_NS = 946684800_000_000_000  # 2000-01-01T00:00:00Z

DOC_ORDER = ("discussion", "proposal", "requirement", "spec", "design", "test", "task")
_ABSENT = object()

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

CHANGELOG_SENTINEL = """# Changelog

## [preexisting]

PRE-EXISTING IMMUTABLE SENTINEL — MUST NOT BE OVERWRITTEN
"""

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

PROPOSAL_BODY = """## Context

本 run 验证 se seal 封存验收。

## Proposed Solution

公开 Sealer 并接入 CLI seal 子命令。

## ROI

一次命令完成幂等补写封存。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的封存入口。

## 核心用户故事

### REQ-01

作为操作员，我希望未封存 run 可幂等补写 sealed_at。

## Out of Scope

真实模型调用。

## 验收标准

### AC-01

已批准文档转 frozen 且生成 CHANGELOG.md。"""

SPEC_BODY = """## 1. 接口定义

Sealer(run_dir).seal() 与 se seal <run-id>。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

非终态或损坏 run 清晰报错退出 1。"""

DESIGN_BODY = """## 1. 架构总览

orchestrator 暴露 Sealer，CLI 调用同一实现。

## 1.2 子模块

子模块编号用于验证精确边界。

## 2. 模块划分与依赖

src/se/orchestrator 与 src/se/cli。

## 3. 核心数据结构

manifest.sealed_at 为最后写入。"""

TEST_BODY = """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: se seal <run-id>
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

REVIEW_BODY = """## 结论

PASSED

## Rubric

- 项1: PASSED — 证据 src/app.py:1

## 修复建议

无
"""

DOCS: dict[str, dict[str, Any]] = {
    "discussion": {
        "doc_id": "discussion",
        "doc_type": "discussion",
        "role": "orchestrator",
        "deps": (),
        "body": DISCUSSION_BODY,
    },
    "proposal": {
        "doc_id": "proposal",
        "doc_type": "proposal",
        "role": "pm",
        "deps": ("discussion",),
        "body": PROPOSAL_BODY,
    },
    "requirement": {
        "doc_id": "requirement",
        "doc_type": "requirement",
        "role": "pm",
        "deps": ("proposal", "discussion"),
        "body": REQUIREMENT_BODY,
    },
    "spec": {
        "doc_id": "spec",
        "doc_type": "spec",
        "role": "pm",
        "deps": ("requirement",),
        "body": SPEC_BODY,
    },
    "design": {
        "doc_id": "design",
        "doc_type": "design",
        "role": "architect",
        "deps": ("spec",),
        "body": DESIGN_BODY,
    },
    "test": {
        "doc_id": "test",
        "doc_type": "test",
        "role": "tester",
        "deps": ("spec",),
        "body": TEST_BODY,
    },
    "task": {
        "doc_id": "task",
        "doc_type": "task",
        "role": "planner",
        "deps": ("design", "test"),
        "body": TASK_BODY,
    },
}


# ---------------------------------------------------------------------------
# public API access
# ---------------------------------------------------------------------------


def _sealer_class() -> Any:
    try:
        from se.orchestrator import Sealer  # noqa: PLC0415 - initial red must be clean
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"公开 API se.orchestrator.Sealer 不可导入：{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(Sealer, type):
        raise AssertionError(f"se.orchestrator.Sealer 应为类，实际 {Sealer!r}")
    return Sealer


def _seal(run_dir: Path | str) -> str:
    sealer = _sealer_class()(run_dir)
    result = sealer.seal()
    if not isinstance(result, str):
        raise AssertionError(f"Sealer.seal() 应返回 str，实际 {type(result).__name__}: {result!r}")
    return result


# ---------------------------------------------------------------------------
# fixtures / generic helpers
# ---------------------------------------------------------------------------


def _clip(value: Any, limit: int = 600) -> str:
    return " ".join(str(value).split())[:limit]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, payload: Any) -> None:
    _write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _d069_version(lines: list[str]) -> str:
    """D-069: UTF-8, LF, rstrip each line, drop version line, sha256 first 8."""
    normalized = [line.rstrip() for line in lines if not line.startswith("version:")]
    return hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()[:8]


def _set_version(lines: list[str], version: str) -> list[str]:
    result = list(lines)
    index = next(i for i, line in enumerate(result) if line.startswith("version:"))
    result[index] = f"version: {version}"
    return result


def _doc_lines(
    stem: str, status: str, dep_versions: Mapping[str, str], version: str = "00000000"
) -> list[str]:
    meta = DOCS[stem]
    depends = ", ".join(f"{dep}@{dep_versions[dep]}" for dep in meta["deps"])
    return [
        "---",
        f"doc_id: {meta['doc_id']}",
        f"type: {meta['doc_type']}",
        f"doc_status: {status}",
        f"version: {version}",
        f"depends_on: [{depends}]",
        f"author_role: {meta['role']}",
        f"created_at: {CREATED_AT}",
        "---",
        "",
        *meta["body"].splitlines(),
    ]


def _review_lines(task_version: str, test_version: str, version: str = "00000000") -> list[str]:
    return [
        "---",
        "doc_id: review-t1-1",
        "type: review",
        "doc_status: approved",
        f"version: {version}",
        f"depends_on: [task@{task_version}, test@{test_version}]",
        "author_role: reviewer",
        f"created_at: {CREATED_AT}",
        "task_id: T1.1",
        "attempt: 1",
        "---",
        "",
        *REVIEW_BODY.splitlines(),
    ]


def _write_documents(run_dir: Path, statuses: Mapping[str, str]) -> dict[str, str]:
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    versions: dict[str, str] = {}
    for stem in DOC_ORDER:
        deps = DOCS[stem]["deps"]
        dep_versions = {dep: versions[dep] for dep in deps}
        lines = _doc_lines(stem, statuses[stem], dep_versions)
        version = _d069_version(lines)
        lines = _set_version(lines, version)
        versions[stem] = version
        _write(artifacts / f"{stem}.md", "\n".join(lines) + "\n")
    review = _review_lines(versions["task"], versions["test"])
    review = _set_version(review, _d069_version(review))
    _write(artifacts / "review" / "T1.1.md", "\n".join(review) + "\n")
    return versions


def _all_status(status: str) -> dict[str, str]:
    return {stem: status for stem in DOC_ORDER}


def write_run(
    run_dir: Path,
    *,
    statuses: Mapping[str, str] | None = None,
    state_status: Any = "completed",
    sealed_at: Any = _ABSENT,
    include_manifest: bool = True,
    include_state: bool = True,
    include_docs: bool = True,
    include_ndjson: bool = True,
    include_changelog_md: bool = False,
) -> None:
    """Write a run fixture (manifest/state + optional docs and changelog pair)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    run_id = run_dir.name
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "created_at": CREATED_AT,
        "idea": f"ticket-61 fixture for {run_id}",
        "project_path": (run_dir / "project").as_posix(),
        "config": {"run": {"max_concurrency": 2, "attempt_limit": 3}},
        "versions": {"se": "9.9.9-fixture"},
        "roles": ["pm", "architect", "planner", "tester", "reviewer", "coder", "fixer"],
    }
    if sealed_at is not _ABSENT:
        manifest["sealed_at"] = sealed_at
    state: dict[str, Any] = {
        "run_id": run_id,
        "seq": 3,
        "project_path": (run_dir / "project").as_posix(),
        "graph_ref": "graph.json",
        "config": {"run": {"max_concurrency": 2, "attempt_limit": 3}},
        "versions": {"se": "9.9.9-fixture"},
        "tasks": [],
        "tickets": [],
        "running": [],
        "queue": [],
        "quarantine": [],
    }
    if state_status is not _ABSENT:
        state["status"] = state_status
    if include_manifest:
        _write_json(run_dir / "manifest.json", manifest)
    if include_state:
        _write_json(run_dir / "state.json", state)
    if include_docs:
        if statuses is None:
            raise AssertionError("include_docs=True 需要 statuses")
        _write_documents(run_dir, statuses)
    if include_ndjson:
        _write(
            run_dir / "artifacts" / "changelog.ndjson",
            json.dumps(CHANGELOG_ENTRY, ensure_ascii=False) + "\n",
        )
    if include_changelog_md:
        _write(run_dir / "artifacts" / "CHANGELOG.md", CHANGELOG_SENTINEL)


def _docs_snapshot(run_dir: Path) -> dict[str, list[str]]:
    return {
        stem: (run_dir / "artifacts" / f"{stem}.md").read_text(encoding="utf-8").splitlines()
        for stem in DOC_ORDER
    }


def _parse_depends(line: str) -> list[str]:
    raw = line.removeprefix("depends_on:").strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        raise AssertionError(f"非法 depends_on 行：{line!r}")
    return [ref.strip() for ref in raw[1:-1].split(",") if ref.strip()]


def _frontmatter_version(lines: list[str]) -> str:
    for line in lines:
        if line.startswith("version:"):
            return line.partition(":")[2].strip()
    raise AssertionError("文档缺少 version 行")


def _expected_docs_after(
    before_docs: Mapping[str, list[str]],
    statuses: Mapping[str, str],
    transition: set[str],
    *,
    target: str = "frozen",
) -> dict[str, list[str]]:
    """Mirror freeze_documents for every ``approved`` doc; other docs stay as-is."""
    versions = {stem: _frontmatter_version(before_docs[stem]) for stem in DOC_ORDER}
    expected: dict[str, list[str]] = {}
    for stem in DOC_ORDER:
        if stem not in transition:
            expected[stem] = [line.rstrip() for line in before_docs[stem]]
            continue
        output: list[str] = []
        version_at: int | None = None
        for raw_line in before_docs[stem]:
            line = raw_line.rstrip()
            if line.startswith("version:"):
                version_at = len(output)
                continue
            if line.startswith("doc_status:"):
                line = f"doc_status: {target}"
            elif line.startswith("depends_on:"):
                refs = _parse_depends(line)
                names = [ref.partition("@")[0] for ref in refs]
                line = (
                    "depends_on: [" + ", ".join(f"{name}@{versions[name]}" for name in names) + "]"
                )
            output.append(line)
        if version_at is None:
            raise AssertionError(f"夹具 {stem}.md 缺少 version 行")
        digest = hashlib.sha256("\n".join(output).encode("utf-8")).hexdigest()[:8]
        output.insert(version_at, f"version: {digest}")
        expected[stem] = output
        versions[stem] = digest
    return expected


def _assert_docs(
    run_dir: Path,
    before_docs: Mapping[str, list[str]],
    statuses: Mapping[str, str],
    label: str,
) -> None:
    transition = {stem for stem, status in statuses.items() if status == "approved"}
    expected = _expected_docs_after(before_docs, statuses, transition)
    for stem in DOC_ORDER:
        path = run_dir / "artifacts" / f"{stem}.md"
        if not path.is_file():
            raise AssertionError(f"{label}: 缺少文档 {path.name}")
        actual = [line.rstrip() for line in path.read_text(encoding="utf-8").splitlines()]
        if actual == expected[stem]:
            continue
        # Find the first differing line for a compact diagnostic.
        limit = max(len(actual), len(expected[stem]))
        detail = next(
            (
                f"line {i + 1}: actual={actual[i] if i < len(actual) else '<eof>'!r} "
                f"expected={expected[stem][i] if i < len(expected[stem]) else '<eof>'!r}"
                for i in range(limit)
                if (actual[i] if i < len(actual) else None)
                != (expected[stem][i] if i < len(expected[stem]) else None)
            ),
            "length differs",
        )
        raise AssertionError(f"{label}: {stem}.md 内容不符 ({detail})")


def _assert_manifest_sealed(
    run_dir: Path,
    before_manifest: Mapping[str, Any],
    returned: str,
    label: str,
) -> dict[str, Any]:
    _assert_iso(returned, label)
    after = _read_json(run_dir / "manifest.json")
    if not isinstance(after, dict):
        raise AssertionError(f"{label}: manifest.json 不是 JSON object: {after!r}")
    if after.get("sealed_at") != returned:
        raise AssertionError(
            f"{label}: manifest.sealed_at 应等于返回值 {returned!r}，实际 {after.get('sealed_at')!r}"
        )
    before_other = {key: value for key, value in before_manifest.items() if key != "sealed_at"}
    after_other = {key: value for key, value in after.items() if key != "sealed_at"}
    if before_other != after_other:
        raise AssertionError(f"{label}: 除 sealed_at 外的 manifest 字段未被原样保留")
    return after


def _assert_iso(value: str, label: str) -> None:
    text = value.strip() if isinstance(value, str) else ""
    if not text or text != value:
        raise AssertionError(f"{label}: sealed_at 应为非空 ISO 字符串，实际 {value!r}")
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise AssertionError(f"{label}: sealed_at 不是合法 ISO 时间：{value!r}") from exc
    if parsed.tzinfo is None:
        raise AssertionError(f"{label}: sealed_at 必须带时区：{value!r}")


def _assert_changelog_generated(
    run_dir: Path,
    run_id: str,
    label: str,
    *,
    expect_entry: bool,
) -> None:
    path = run_dir / "artifacts" / "CHANGELOG.md"
    if not path.is_file():
        raise AssertionError(f"{label}: 缺少生成的 artifacts/CHANGELOG.md")
    text = path.read_text(encoding="utf-8")
    if f"## [{run_id}]" not in text:
        raise AssertionError(f"{label}: CHANGELOG.md 缺少 '## [{run_id}]'")
    if expect_entry:
        for token in ("T1.1", COMMIT, "src/app.py", "### Added"):
            if token not in text:
                raise AssertionError(f"{label}: CHANGELOG.md 缺少 {token!r} 条目内容")


def _file_state(path: Path) -> tuple[int, bytes]:
    return (path.stat().st_mtime_ns, path.read_bytes())


# ---------------------------------------------------------------------------
# snapshots (bytes + mtime; never follow links/junctions)
# ---------------------------------------------------------------------------


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    root = Path(root)
    entries: dict[str, tuple[Any, ...]] = {}
    if not root.exists() and not root.is_symlink():
        return {"<missing>": ("missing",)}

    def visit(path: Path, rel: str) -> None:
        st = path.lstat()
        reparse = bool(getattr(st, "st_file_attributes", 0) & 0x400)
        if stat.S_ISLNK(st.st_mode) or reparse:
            entries[rel] = ("link", st.st_mtime_ns)
            return
        if stat.S_ISDIR(st.st_mode):
            entries[rel] = ("dir", st.st_mtime_ns)
            with os.scandir(path) as iterator:
                children = sorted(iterator, key=lambda item: item.name)
            for child in children:
                child_rel = child.name if rel == "." else f"{rel}/{child.name}"
                visit(Path(child.path), child_rel)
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


def _assert_snapshot_unchanged(root: Path, before: Mapping[str, Any], label: str) -> None:
    after = _snapshot(root)
    if before != after:
        raise AssertionError(f"{label}: 文件系统被修改，变更: {_snapshot_diff(before, after)}")


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), existing or "") if part)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "se", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _no_traceback(proc: subprocess.CompletedProcess[str], label: str) -> None:
    marker = "Traceback (most recent call last)"
    if marker in proc.stdout or marker in proc.stderr:
        raise AssertionError(f"{label}: CLI 输出含 traceback; stderr={_clip(proc.stderr)!r}")


def _assert_cli_error(
    proc: subprocess.CompletedProcess[str], label: str, *, expected: int = 1
) -> None:
    _no_traceback(proc, label)
    if proc.returncode != expected:
        raise AssertionError(
            f"{label}: 期望退出 {expected}，实际 {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )
    if not (proc.stderr.strip() or proc.stdout.strip()):
        raise AssertionError(f"{label}: 缺少清晰错误信息")


def _assert_cli_ok(proc: subprocess.CompletedProcess[str], label: str) -> None:
    _no_traceback(proc, label)
    if proc.returncode != 0:
        raise AssertionError(
            f"{label}: 期望退出 0，实际 {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )


def _listed_with_description(help_text: str, name: str) -> bool:
    return re.search(rf"(?m)^\s+(?:se\s+)?{re.escape(name)}\s+\S", help_text) is not None


def _expect_seal_error(run_dir: Path | str, label: str) -> BaseException:
    allowed = (FileNotFoundError, NotADirectoryError, ValueError, OSError)
    try:
        result = _seal(run_dir)
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, allowed):
            raise AssertionError(
                f"{label}: 期望干净异常 {tuple(t.__name__ for t in allowed)}，"
                f"实际 {type(exc).__name__}: {exc}"
            ) from exc
        if not str(exc).strip():
            raise AssertionError(f"{label}: 异常信息为空 ({type(exc).__name__})") from exc
        return exc
    raise AssertionError(f"{label}: 期望报错，实际返回 {result!r}")


def _make_dir_link(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link, target_is_directory=True)
        if link.exists():
            return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and link.exists():
            return True
    return False


# ---------------------------------------------------------------------------
# cases
# ---------------------------------------------------------------------------


def case_help_lists_run_check_seal() -> None:
    proc = _run_cli(REPO, "--help")
    _assert_cli_ok(proc, "--help")
    for name in ("run", "check", "seal"):
        if not _listed_with_description(proc.stdout, name):
            raise AssertionError(
                f"se --help 未列出带描述的 {name!r}; stdout={_clip(proc.stdout)!r}"
            )
    seal_help = _run_cli(REPO, "seal", "--help")
    _assert_cli_ok(seal_help, "seal --help")
    if "seal" not in seal_help.stdout.lower():
        raise AssertionError(f"se seal --help 输出异常: {_clip(seal_help.stdout)!r}")
    run_help = _run_cli(REPO, "run", "--help")
    _assert_cli_ok(run_help, "run --help")
    if "--idea" not in run_help.stdout:
        raise AssertionError(f"se run --help 缺少 --idea; stdout={_clip(run_help.stdout)!r}")
    check_help = _run_cli(REPO, "check", "--help")
    _assert_cli_ok(check_help, "check --help")


def case_seal_full_completed_direct() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-full-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)
        ndjson_before = (run_dir / "artifacts" / "changelog.ndjson").read_bytes()

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "full-completed")
        _assert_docs(run_dir, before_docs, statuses, "full-completed")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "full-completed", expect_entry=True)
        if (run_dir / "artifacts" / "changelog.ndjson").read_bytes() != ndjson_before:
            raise AssertionError("full-completed: 封存不应修改 changelog.ndjson 真源")
        # Explicit D-069 spot check on the first and last docs (all 7 checked above).
        for stem in (DOC_ORDER[0], DOC_ORDER[-1]):
            lines = (run_dir / "artifacts" / f"{stem}.md").read_text(encoding="utf-8").splitlines()
            version = _frontmatter_version(lines)
            if not re.fullmatch(r"[0-9a-f]{8}", version):
                raise AssertionError(
                    f"full-completed: {stem}.md version 非 8 位小写 hex: {version!r}"
                )
            if version != _d069_version(lines):
                raise AssertionError(f"full-completed: {stem}.md version 不符合 D-069")


def case_seal_sealed_at_absent_str_path() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-absent-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=_ABSENT)
        before_manifest = _read_json(run_dir / "manifest.json")
        if "sealed_at" in before_manifest:
            raise AssertionError("夹具应缺少 sealed_at 键")
        before_docs = _docs_snapshot(run_dir)

        returned = _seal(str(run_dir))

        after = _assert_manifest_sealed(run_dir, before_manifest, returned, "absent-sealed-at")
        if "sealed_at" not in after:
            raise AssertionError("absent-sealed-at: 封存后 manifest 缺少 sealed_at")
        _assert_docs(run_dir, before_docs, statuses, "absent-sealed-at")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "absent-sealed-at", expect_entry=True)


def case_seal_failed_run_empty_sealed_at() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-failed-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="failed", sealed_at="")
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "failed-run")
        _assert_docs(run_dir, before_docs, statuses, "failed-run")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "failed-run", expect_entry=True)
        if _read_json(run_dir / "state.json").get("status") != "failed":
            raise AssertionError("failed-run: 封存后 state.status 应保持 failed")


def case_seal_existing_changelog_not_overwritten() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-immutable-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(
            run_dir,
            statuses=statuses,
            state_status="completed",
            sealed_at=None,
            include_changelog_md=True,
        )
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)
        changelog = run_dir / "artifacts" / "CHANGELOG.md"
        changelog_before = _file_state(changelog)

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "existing-changelog")
        _assert_docs(run_dir, before_docs, statuses, "existing-changelog")
        if _file_state(changelog) != changelog_before:
            raise AssertionError("existing-changelog: 已存在的 CHANGELOG.md 被覆盖或重写（不可变）")


def case_seal_draft_docs_stay_draft() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-draft-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("draft")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "draft-docs")
        _assert_docs(run_dir, before_docs, statuses, "draft-docs")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "draft-docs", expect_entry=False)


def case_seal_mixed_approved_draft() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-mixed-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = {stem: "draft" for stem in DOC_ORDER}
        statuses["discussion"] = "approved"
        statuses["proposal"] = "approved"
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "mixed-docs")
        _assert_docs(run_dir, before_docs, statuses, "mixed-docs")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "mixed-docs", expect_entry=True)


def case_seal_no_docs_creates_changelog() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-nodocs-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(
            run_dir,
            include_docs=False,
            include_ndjson=False,
            state_status="completed",
            sealed_at=None,
        )
        if (run_dir / "artifacts").exists():
            raise AssertionError("夹具不应有 artifacts 目录")
        before_manifest = _read_json(run_dir / "manifest.json")

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "no-docs")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "no-docs", expect_entry=False)
        for stem in DOC_ORDER:
            if (run_dir / "artifacts" / f"{stem}.md").exists():
                raise AssertionError(f"no-docs: 不应凭空生成 {stem}.md")


def case_seal_noop_already_sealed_direct() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-sealed-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(
            run_dir,
            statuses=statuses,
            state_status="completed",
            sealed_at=EXISTING_SEALED_AT,
        )
        before = _snapshot(run_dir)

        returned = _seal(run_dir)

        if returned != EXISTING_SEALED_AT:
            raise AssertionError(
                f"already-sealed: 期望返回原 sealed_at {EXISTING_SEALED_AT!r}，实际 {returned!r}"
            )
        _assert_snapshot_unchanged(run_dir, before, "already-sealed")
        # Explicitly: docs stay approved and no CHANGELOG.md appears.
        for stem in DOC_ORDER:
            lines = (run_dir / "artifacts" / f"{stem}.md").read_text(encoding="utf-8").splitlines()
            if "doc_status: approved" not in lines:
                raise AssertionError(f"already-sealed: {stem}.md 不应从 approved 变更")
        if (run_dir / "artifacts" / "CHANGELOG.md").exists():
            raise AssertionError("already-sealed: no-op 不应生成 CHANGELOG.md")


def case_seal_idempotent_second_call_no_writes() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-idem-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)

        first = _seal(run_dir)
        after_first = _snapshot(run_dir)
        second = _seal(run_dir)

        if second != first:
            raise AssertionError(f"idempotent: 第二次返回 {second!r} != 第一次 {first!r}")
        _assert_snapshot_unchanged(run_dir, after_first, "idempotent-second-call")


def case_seal_ordering_manifest_last() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-order-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        for path in run_dir.rglob("*"):
            if path.is_file():
                os.utime(path, ns=(OLD_NS, OLD_NS))
        old_bytes = {
            path.relative_to(run_dir).as_posix(): path.read_bytes()
            for path in run_dir.rglob("*")
            if path.is_file()
        }

        returned = _seal(run_dir)

        _assert_manifest_sealed(run_dir, before_manifest, returned, "ordering")
        _assert_docs(run_dir, before_docs, statuses, "ordering")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "ordering", expect_entry=True)
        new_bytes = {
            path.relative_to(run_dir).as_posix(): path.read_bytes()
            for path in run_dir.rglob("*")
            if path.is_file()
        }
        modified = sorted(
            rel
            for rel in set(old_bytes) | set(new_bytes)
            if old_bytes.get(rel) != new_bytes.get(rel)
        )
        if "manifest.json" not in modified:
            raise AssertionError("ordering: manifest.json 未被写入")
        for stem in DOC_ORDER:
            rel = f"artifacts/{stem}.md"
            if rel not in modified:
                raise AssertionError(f"ordering: 期望 {rel} 在封存中更新")
        if "artifacts/CHANGELOG.md" not in modified:
            raise AssertionError("ordering: 期望 artifacts/CHANGELOG.md 在封存中生成")
        mtimes = {rel: (run_dir / rel).stat().st_mtime_ns for rel in modified}
        manifest_mtime = mtimes["manifest.json"]
        if manifest_mtime <= OLD_NS:
            raise AssertionError(
                f"ordering: manifest.json mtime 仍为旧值 ({manifest_mtime})，未重写"
            )
        others = {rel: value for rel, value in mtimes.items() if rel != "manifest.json"}
        latest_other = max(others.items(), key=lambda item: item[1])
        if manifest_mtime < latest_other[1]:
            raise AssertionError(
                "ordering: manifest.sealed_at 应为最后一次写入，"
                f"但 manifest mtime={manifest_mtime} < {latest_other[0]} mtime={latest_other[1]}"
            )


def case_cli_seal_default_runs_and_idempotent() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-default-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="completed", sealed_at=None)
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        proc1 = _run_cli(root, "seal", VALID_RUN_ID)
        _assert_cli_ok(proc1, "cli-seal-default#1")
        after_manifest = _read_json(run_dir / "manifest.json")
        sealed_at = after_manifest.get("sealed_at")
        if not isinstance(sealed_at, str):
            raise AssertionError(f"cli-seal-default: manifest.sealed_at 非字符串: {sealed_at!r}")
        _assert_manifest_sealed(run_dir, before_manifest, sealed_at, "cli-seal-default")
        _assert_docs(run_dir, before_docs, statuses, "cli-seal-default")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "cli-seal-default", expect_entry=True)

        after_first = _snapshot(run_dir)
        proc2 = _run_cli(root, "seal", VALID_RUN_ID)
        _assert_cli_ok(proc2, "cli-seal-default#2")
        after_second = _read_json(run_dir / "manifest.json")
        if after_second.get("sealed_at") != sealed_at:
            raise AssertionError(
                f"cli-seal-default#2: sealed_at 变化 {sealed_at!r} -> {after_second.get('sealed_at')!r}"
            )
        _assert_snapshot_unchanged(run_dir, after_first, "cli-seal-default#2")


def case_cli_seal_custom_runs_dir_failed_run() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-cfg-") as tmp:
        root = Path(tmp)
        _write(root / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        run_dir = root / "state" / "runs" / VALID_RUN_ID
        statuses = _all_status("approved")
        write_run(run_dir, statuses=statuses, state_status="failed", sealed_at="")
        before_manifest = _read_json(run_dir / "manifest.json")
        before_docs = _docs_snapshot(run_dir)

        proc = _run_cli(root, "seal", VALID_RUN_ID)
        _assert_cli_ok(proc, "cli-seal-custom")
        after_manifest = _read_json(run_dir / "manifest.json")
        sealed_at = after_manifest.get("sealed_at")
        if not isinstance(sealed_at, str):
            raise AssertionError(f"cli-seal-custom: manifest.sealed_at 非字符串: {sealed_at!r}")
        _assert_manifest_sealed(run_dir, before_manifest, sealed_at, "cli-seal-custom")
        _assert_docs(run_dir, before_docs, statuses, "cli-seal-custom")
        _assert_changelog_generated(run_dir, VALID_RUN_ID, "cli-seal-custom", expect_entry=True)
        if (root / "runs").exists():
            raise AssertionError(
                "cli-seal-custom: 应使用 se.toml 配置的 runs_dir，未创建默认 runs/"
            )


def case_cli_seal_already_sealed_noop() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-sealed-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(
            run_dir,
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=EXISTING_SEALED_AT,
        )
        before = _snapshot(run_dir)

        proc = _run_cli(root, "seal", VALID_RUN_ID)

        _assert_cli_ok(proc, "cli-seal-already-sealed")
        _assert_snapshot_unchanged(run_dir, before, "cli-seal-already-sealed")
        if _read_json(run_dir / "manifest.json").get("sealed_at") != EXISTING_SEALED_AT:
            raise AssertionError("cli-seal-already-sealed: sealed_at 应保持原值")
        if (run_dir / "artifacts" / "CHANGELOG.md").exists():
            raise AssertionError("cli-seal-already-sealed: no-op 不应生成 CHANGELOG.md")


def case_sealer_error_missing_run_and_not_directory() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-missing-") as tmp:
        root = Path(tmp)
        (root / "runs").mkdir()
        missing = root / "runs" / MISSING_RUN_ID
        before = _snapshot(root)
        _expect_seal_error(missing, "missing-run")
        _assert_snapshot_unchanged(root, before, "missing-run")

        not_dir = root / "runs" / "not-a-directory"
        _write(not_dir, "plain file\n")
        before_file = _snapshot(root)
        _expect_seal_error(not_dir, "not-a-directory")
        _assert_snapshot_unchanged(root, before_file, "not-a-directory")


def case_sealer_error_missing_manifest_or_state() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-missing-files-") as tmp:
        root = Path(tmp)
        for name, target in (
            ("missing-manifest", "manifest.json"),
            ("missing-state", "state.json"),
        ):
            run_dir = root / name / VALID_RUN_ID
            write_run(
                run_dir, statuses=_all_status("approved"), state_status="completed", sealed_at=None
            )
            (run_dir / target).unlink()
            before = _snapshot(run_dir)
            _expect_seal_error(run_dir, name)
            _assert_snapshot_unchanged(run_dir, before, name)


def case_sealer_error_malformed_json() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-bad-json-") as tmp:
        root = Path(tmp)
        for name, target in (
            ("malformed-manifest", "manifest.json"),
            ("malformed-state", "state.json"),
        ):
            run_dir = root / name / VALID_RUN_ID
            write_run(
                run_dir, statuses=_all_status("approved"), state_status="completed", sealed_at=None
            )
            _write(run_dir / target, "{not valid json\n")
            before = _snapshot(run_dir)
            _expect_seal_error(run_dir, name)
            _assert_snapshot_unchanged(run_dir, before, name)
            if (run_dir / "artifacts" / "CHANGELOG.md").exists():
                raise AssertionError(f"{name}: 错误路径不应生成 CHANGELOG.md")


def case_sealer_error_non_object_json() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-nonobject-") as tmp:
        root = Path(tmp)
        payloads = ("[]\n", "null\n", '"running"\n')
        for target in ("manifest.json", "state.json"):
            for index, payload in enumerate(payloads):
                name = f"nonobject-{target}-{index}"
                run_dir = root / name / VALID_RUN_ID
                write_run(
                    run_dir,
                    statuses=_all_status("approved"),
                    state_status="completed",
                    sealed_at=None,
                )
                _write(run_dir / target, payload)
                before = _snapshot(run_dir)
                _expect_seal_error(run_dir, name)
                _assert_snapshot_unchanged(run_dir, before, name)
                if (run_dir / "artifacts" / "CHANGELOG.md").exists():
                    raise AssertionError(f"{name}: 错误路径不应生成 CHANGELOG.md")


def case_sealer_error_nonterminal_and_invalid_status() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-status-") as tmp:
        root = Path(tmp)
        variants: list[tuple[str, Any]] = [
            ("running", "running"),
            ("paused", "paused"),
            ("needs_human", "needs_human"),
            ("unknown", "unknown"),
            ("empty", ""),
            ("int", 123),
            ("null", None),
            ("missing", _ABSENT),
        ]
        for index, (name, status) in enumerate(variants):
            run_dir = root / f"v{index}" / VALID_RUN_ID
            write_run(
                run_dir,
                statuses=_all_status("approved"),
                state_status=status,
                sealed_at=None,
            )
            before = _snapshot(run_dir)
            _expect_seal_error(run_dir, f"status-{name}")
            _assert_snapshot_unchanged(run_dir, before, f"status-{name}")
            manifest = _read_json(run_dir / "manifest.json")
            if manifest.get("sealed_at") is not None:
                raise AssertionError(f"status-{name}: 错误路径不应写入 sealed_at")
            if (run_dir / "artifacts" / "CHANGELOG.md").exists():
                raise AssertionError(f"status-{name}: 错误路径不应生成 CHANGELOG.md")


def case_cli_error_missing_corrupt_run_or_status() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-errors-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        runs.mkdir()
        cases: list[tuple[str, str, Any, Callable[[Path], None] | None]] = []

        def remove_manifest(run_dir: Path) -> None:
            (run_dir / "manifest.json").unlink()

        def remove_state(run_dir: Path) -> None:
            (run_dir / "state.json").unlink()

        def bad_manifest(run_dir: Path) -> None:
            _write(run_dir / "manifest.json", "{broken\n")

        def bad_state(run_dir: Path) -> None:
            _write(run_dir / "state.json", "{broken\n")

        def array_manifest(run_dir: Path) -> None:
            _write(run_dir / "manifest.json", "[]\n")

        def array_state(run_dir: Path) -> None:
            _write(run_dir / "state.json", "[]\n")

        cases.extend(
            [
                ("missing-run", MISSING_RUN_ID, "completed", None),
                (
                    "missing-manifest",
                    "20261220T000000000000Z-aaaa0001",
                    "completed",
                    remove_manifest,
                ),
                ("missing-state", "20261220T000000000000Z-aaaa0002", "completed", remove_state),
                (
                    "malformed-manifest",
                    "20261220T000000000000Z-aaaa0003",
                    "completed",
                    bad_manifest,
                ),
                ("malformed-state", "20261220T000000000000Z-aaaa0004", "completed", bad_state),
                (
                    "nonobject-manifest",
                    "20261220T000000000000Z-aaaa0005",
                    "completed",
                    array_manifest,
                ),
                ("nonobject-state", "20261220T000000000000Z-aaaa0006", "completed", array_state),
                ("status-running", "20261220T000000000000Z-bbbb0007", "running", None),
                ("status-paused", "20261220T000000000000Z-bbbb0008", "paused", None),
                ("status-needs_human", "20261220T000000000000Z-bbbb0009", "needs_human", None),
                ("status-unknown", "20261220T000000000000Z-bbbb0010", "unknown", None),
            ]
        )

        for label, run_id, state_status, mutate in cases:
            run_dir = runs / run_id
            if label != "missing-run":
                write_run(
                    run_dir,
                    statuses=_all_status("approved"),
                    state_status=state_status,
                    sealed_at=None,
                )
                if mutate is not None:
                    mutate(run_dir)
            before = _snapshot(root)
            proc = _run_cli(root, "seal", run_id)
            _assert_cli_error(proc, f"cli-error-{label}")
            _assert_snapshot_unchanged(root, before, f"cli-error-{label}")
            if (run_dir / "artifacts" / "CHANGELOG.md").exists():
                raise AssertionError(f"cli-error-{label}: 错误路径不应生成 CHANGELOG.md")


def case_cli_invalid_and_missing_run_ids() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-invalid-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        runs.mkdir()
        # Valid fixtures outside / nested under runs: a naive join would accept them.
        write_run(
            root / "escape",
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=None,
        )
        outside_run = root / "outside" / VALID_RUN_ID
        write_run(
            outside_run,
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=None,
        )
        write_run(
            runs / "a" / "b",
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=None,
        )
        # Real run at the canonical path: Windows strips trailing dots/spaces, so
        # an unchecked id could alias and seal this fixture.
        write_run(
            runs / VALID_RUN_ID,
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=None,
        )
        before = _snapshot(root)
        cases: list[tuple[str, str]] = [
            ("../escape", "parent traversal to escape"),
            (f"../outside/{VALID_RUN_ID}", "parent traversal to outside run"),
            ("..\\escape", "windows parent traversal"),
            ("..", "dotdot"),
            (".", "dot"),
            ("a/b", "slash nested valid run"),
            ("a\\b", "backslash nested valid run"),
            ("", "empty run-id"),
            ("   ", "whitespace run-id"),
            (f"{VALID_RUN_ID} ", "trailing-space run-id"),
            (f"{VALID_RUN_ID}.", "trailing-dot run-id"),
            (str(outside_run), "absolute path outside runs"),
            (MISSING_RUN_ID, "nonexistent run-id"),
        ]
        for run_id, description in cases:
            label = f"{description} ({run_id!r})"
            proc = _run_cli(root, "seal", run_id)
            _assert_cli_error(proc, label)
            _assert_snapshot_unchanged(root, before, label)


def case_cli_symlink_escape_rejected() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t61-cli-link-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        runs.mkdir()
        outside_run = root / "outside" / VALID_RUN_ID
        write_run(
            outside_run,
            statuses=_all_status("approved"),
            state_status="completed",
            sealed_at=None,
        )
        link = runs / VALID_RUN_ID
        if not _make_dir_link(link, outside_run):
            return  # environment cannot create symlink/junction; case is skipped
        before_root = _snapshot(root)
        before_outside = _snapshot(outside_run)

        proc = _run_cli(root, "seal", VALID_RUN_ID)

        _assert_cli_error(proc, "cli-symlink-escape")
        _assert_snapshot_unchanged(root, before_root, "cli-symlink-escape-root")
        _assert_snapshot_unchanged(outside_run, before_outside, "cli-symlink-escape-outside")


CASES: list[tuple[str, Callable[[], None]]] = [
    ("help-lists-run-check-seal", case_help_lists_run_check_seal),
    ("seal-full-completed-direct", case_seal_full_completed_direct),
    ("seal-sealed-at-absent-str-path", case_seal_sealed_at_absent_str_path),
    ("seal-failed-run-empty-sealed-at", case_seal_failed_run_empty_sealed_at),
    ("seal-existing-changelog-not-overwritten", case_seal_existing_changelog_not_overwritten),
    ("seal-draft-docs-stay-draft", case_seal_draft_docs_stay_draft),
    ("seal-mixed-approved-draft", case_seal_mixed_approved_draft),
    ("seal-no-docs-creates-changelog", case_seal_no_docs_creates_changelog),
    ("seal-noop-already-sealed-direct", case_seal_noop_already_sealed_direct),
    ("seal-idempotent-second-call-no-writes", case_seal_idempotent_second_call_no_writes),
    ("seal-ordering-manifest-last", case_seal_ordering_manifest_last),
    ("cli-seal-default-runs-and-idempotent", case_cli_seal_default_runs_and_idempotent),
    ("cli-seal-custom-runs-dir-failed", case_cli_seal_custom_runs_dir_failed_run),
    ("cli-seal-already-sealed-noop", case_cli_seal_already_sealed_noop),
    ("sealer-error-missing-run-and-not-dir", case_sealer_error_missing_run_and_not_directory),
    ("sealer-error-missing-manifest-or-state", case_sealer_error_missing_manifest_or_state),
    ("sealer-error-malformed-json", case_sealer_error_malformed_json),
    ("sealer-error-non-object-json", case_sealer_error_non_object_json),
    ("sealer-error-nonterminal-invalid-status", case_sealer_error_nonterminal_and_invalid_status),
    ("cli-error-missing-corrupt-run-status", case_cli_error_missing_corrupt_run_or_status),
    ("cli-invalid-and-missing-run-ids", case_cli_invalid_and_missing_run_ids),
    ("cli-symlink-escape-rejected", case_cli_symlink_escape_rejected),
]


def main() -> int:
    passed = 0
    for name, case in CASES:
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - any failure is a red verification
            print(f"FAIL {name}: {_clip(exc, 900)}", flush=True)
        else:
            passed += 1
            print(f"PASS {name}", flush=True)
    print(f"summary: {passed}/{len(CASES)} passed", flush=True)
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
