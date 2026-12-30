#!/usr/bin/env python3
"""#59 contracts-refs-changelog 独立验证（D-098，仅标准库 + 公开 API）。

通过包根唯一公开入口 ``from se.contracts import check_refs``（另用 ``check_schema``
做回归烟测）做黑盒验证，覆盖 ``docs/spec-doc-contracts.md`` §1、§3.9、§6 W4、§7
``check-refs`` 的 ``changelog.ndjson`` 条目与 §8：

1. ``changelog.ndjson`` 一致性（扩展已有 ``check_refs``）：
   - 每个合法 JSON 对象行：``task_id`` 可在 ``state.json`` 的 ``tasks[].id`` 找到；
     ``ticket_id`` 可在 ``tickets[].id`` 找到；未知 / 缺失 / 损坏 state 产生 finding
     或已知干净异常（不崩溃；返回列表时不得为 []）；多行逐行检查。
   - ``commit`` 在 ``run_dir/project`` git 仓库存在；缺失 / 非 git / 损坏 / 空仓库 /
     未知 commit / 非哈希字符串产生 finding 不崩溃。
   - ``files_modified`` 与 ``git diff --name-status --no-renames <commit>^1 <commit>``
     一致（A→created、D→deleted、其余→modified）。比较按 **（path, change）多重集**
     定义：忽略顺序，但条目缺失 / 多余 / 路径不符 / change 不符 / 重复均视为不符。
     本脚本的合法夹具与 git diff 同序，且不单独断言「仅顺序不同」的接受或拒绝，
     以免对未在验收中定义的顺序语义过约束；重复条目用例也不单独构造。
   - 畸形 JSON 行由 ``check_schema`` 负责报错；``check_refs`` 必须干净跳过（返回 []
     或合法 finding 均可，不得崩溃）。
   - 每次调用只读（run 目录与 project 仓库文件字节 / mtime 不变）、结果确定可重复。
2. 回归：合法完整 artifacts 夹具（7 份 Markdown + review + CHANGELOG.md）在
   state/project/changelog 一致时返回 []，``check_schema`` 返回 []；changelog 缺失或
   state/project 未生成时保持旧行为返回 []；非 changelog 规则（缺 test.md、
   design-section 缺失）仍产生 finding。
3. 输出始终为 ``list[dict]``，每项含字符串键 ``file`` / ``rule`` / ``path`` /
   ``message``，且 file / rule / message 非空。
4. 缺失 run/artifacts 等路径异常：已知干净异常或 finding。

在 ``check_refs`` 尚未实现 changelog 一致性时（#58 状态）本脚本失败退出 1。
不访问网络；只在系统临时目录建夹具（含离线临时 git 仓库）。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

try:
    from se.contracts import check_refs
except Exception as exc:  # noqa: BLE001 - import failure is a red state
    print(
        f"FAIL #59 无法从包根导入 se.contracts.check_refs：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

try:
    from se.contracts import check_schema
except Exception as exc:  # noqa: BLE001 - regression smoke dependency
    print(
        f"FAIL #59 无法从包根导入 se.contracts.check_schema：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

CREATED_AT = "2026-12-20T00:00:00Z"
DISCUSSION_VERSION = "11111111"
PROPOSAL_VERSION = "22222222"
REQUIREMENT_VERSION = "33333333"
SPEC_VERSION = "44444444"
DESIGN_VERSION = "55555555"
TEST_VERSION = "66666666"
TASK_VERSION = "77777777"
REVIEW_VERSION = "88888888"

PROPOSAL_BODY = """## Context

本 run 验证 changelog 引用一致性检查器。

## Proposed Solution

在 contracts 包内扩展只读引用校验。

## ROI

一次检查覆盖 changelog 与 state/commit/diff 一致性。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的变更日志一致性校验。

## 核心用户故事

### REQ-01

作为编排器，我希望在落盘前发现 changelog 断链引用。

## Out of Scope

真实模型调用。

## 验收标准

### AC-01

check_refs 对合法产物返回空列表。"""

SPEC_BODY = """## 1. 接口定义

接口 check_refs(run_dir) -> list[dict]。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

断链引用返回 finding。"""

DESIGN_BODY = """## 1. 架构总览

contracts 包根暴露 check_refs。

## 1.2 子模块

子模块编号用于验证 1 与 1.2 的精确边界。

## 2. 模块划分与依赖

src/se/contracts/__init__.py 与 _internal。

## 3. 核心数据结构

finding 含 file/rule/path/message。"""

TEST_BODY = """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: check_refs(run_dir)
expected: 返回空列表
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)"
"""

TASK_BODY = (
    "## Phase 1\n\n"
    "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
    "design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py,src/keep.py,src/gone.py,src/new.py; "
    "retry-limit: 3; scope: app -->\n"
)

DISCUSSION_BODY = """## R1

### pm-R1

claim: 按最小闭环推进
evidence:
- ref: docs/spec-doc-contracts.md#3.9
  quote: 一行一个 JSON 对象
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

CHANGELOG_MD = """# Changelog

## [run-59]

### Added

- T1.1 @ abcdef123456 — src/new.py

### Changed

- T1.1 @ 123456abcdef — src/keep.py

### Removed

- 无
"""

REQUIRED_FINDING_KEYS = ("file", "rule", "path", "message")
CLEAN_EXCEPTIONS = (FileNotFoundError, NotADirectoryError, ValueError, OSError)
GIT_ENV: dict[str, str] = {}

# 由 write_base_fixture 填充，供各用例引用真实 git 仓库的 commit/diff。
BASE_INFO: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# git fixture helpers（离线、显式身份、不读系统/全局配置）
# ---------------------------------------------------------------------------


def _configure_git_env(temp_root: Path) -> None:
    global GIT_ENV
    empty = temp_root / "gitconfig-empty"
    empty.write_text("", encoding="utf-8")
    env = dict(os.environ)
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        env.pop(key, None)
    env.update(
        {
            "GIT_AUTHOR_NAME": "SE Verify",
            "GIT_AUTHOR_EMAIL": "verify@example.invalid",
            "GIT_COMMITTER_NAME": "SE Verify",
            "GIT_COMMITTER_EMAIL": "verify@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(empty),
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    GIT_ENV = env


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=GIT_ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"夹具 git 命令失败：git -C {repo} {' '.join(args)}；"
            f"rc={completed.returncode} stderr={completed.stderr.strip()!r}"
        )
    return completed.stdout


def _diff_changes(repo: Path, commit: str) -> list[dict[str, str]]:
    """按 producer ``merged_changes`` 的 git 命令与映射语义生成真实 diff。"""
    output = _git(
        repo,
        "-c",
        "core.quotepath=false",
        "diff",
        "--name-status",
        "--no-renames",
        f"{commit}^1",
        commit,
    )
    changes: list[dict[str, str]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        status, _, path = line.partition("\t")
        if not path:
            continue
        code = status[:1]
        change = "created" if code == "A" else "deleted" if code == "D" else "modified"
        changes.append({"path": path, "change": change})
    return changes


def _build_project_repo(project: Path) -> dict[str, Any]:
    """创建含真实 merge 与 regular commit 的临时 git 仓库。"""
    project.mkdir(parents=True)
    _git(project, "init", "-q")
    _git(project, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(project, "config", "user.name", "SE Verify")
    _git(project, "config", "user.email", "verify@example.invalid")
    _git(project, "config", "commit.gpgsign", "false")
    _git(project, "config", "core.autocrlf", "false")
    for rel, text in (
        ("src/keep.py", "value = 1\n"),
        ("src/gone.py", "gone = True\n"),
    ):
        _write(project / rel, text)
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-verify", "-m", "base")

    _git(project, "checkout", "-q", "-b", "feature")
    _write(project / "src" / "new.py", "new = True\n")
    _write(project / "src" / "keep.py", "value = 2\n")
    (project / "src" / "gone.py").unlink()
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-verify", "-m", "feat: feature change")

    _git(project, "checkout", "-q", "main")
    _git(project, "merge", "-q", "--no-ff", "--no-edit", "-m", "merge feature", "feature")
    merge_sha = _git(project, "rev-parse", "HEAD").strip()
    merge_changes = _diff_changes(project, merge_sha)

    _write(project / "src" / "keep.py", "value = 3\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-verify", "-m", "regular change")
    regular_sha = _git(project, "rev-parse", "HEAD").strip()
    regular_changes = _diff_changes(project, regular_sha)
    return {
        "merge_sha": merge_sha,
        "merge_changes": merge_changes,
        "regular_sha": regular_sha,
        "regular_changes": regular_changes,
    }


# ---------------------------------------------------------------------------
# fixture builders
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, value: Any) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _render_document(
    *,
    doc_id: str,
    doc_type: str,
    version: str,
    depends_on: list[str],
    author_role: str,
    body: str,
    doc_status: str = "frozen",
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


def _entry(
    seq: int,
    *,
    task_id: str,
    ticket_id: str,
    attempt: int,
    commit: str,
    files_modified: list[dict[str, str]],
    status: str = "SUCCESS",
    agent_role: str = "coder",
    reason: str = "design §1; TC-01",
    review_evidence: str | None = "artifacts/review/T1.1.md",
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "seq": seq,
        "ts": CREATED_AT,
        "task_id": task_id,
        "ticket_id": ticket_id,
        "attempt": attempt,
        "agent_role": agent_role,
        "status": status,
        "files_modified": [dict(item) for item in files_modified],
        "reason": reason,
        "commit": commit,
        "source": "code",
    }
    if review_evidence is not None:
        entry["review_evidence"] = review_evidence
    return entry


def _ndjson(entries: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries)


def write_base_fixture(run_dir: Path) -> None:
    """合法完整夹具：7 份 Markdown + review + state + project repo + 2 条 changelog。"""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    docs: list[tuple[str, str, str, str, list[str], str, str]] = [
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
    for filename, doc_id, doc_type, version, depends, role, body in docs:
        _write(
            artifacts / filename,
            _render_document(
                doc_id=doc_id,
                doc_type=doc_type,
                version=version,
                depends_on=depends,
                author_role=role,
                body=body,
            ),
        )
    _write(
        artifacts / "review" / "T1.1.md",
        _render_document(
            doc_id="review-t1-1",
            doc_type="review",
            version=REVIEW_VERSION,
            depends_on=[f"task@{TASK_VERSION}", f"test@{TEST_VERSION}"],
            author_role="reviewer",
            body=REVIEW_BODY,
            doc_status="approved",
            extra_fm=["task_id: T1.1", "attempt: 1"],
        ),
    )

    state = {
        "run_id": "run-59",
        "status": "completed",
        "tasks": [{"id": "T1.1", "kind": "coding", "status": "DONE"}],
        "tickets": [
            {
                "id": "T1.1-a1-N_code",
                "task_id": "T1.1",
                "attempt_no": 1,
                "node_id": "N_code",
                "role": "coder",
                "status": "DONE",
            },
            {
                "id": "T1.1-a2-N_code",
                "task_id": "T1.1",
                "attempt_no": 2,
                "node_id": "N_code",
                "role": "coder",
                "status": "DONE",
            },
        ],
    }
    _write_json(run_dir / "state.json", state)

    info = _build_project_repo(run_dir / "project")
    BASE_INFO.update(info)
    entries = [
        _entry(
            1,
            task_id="T1.1",
            ticket_id="T1.1-a1-N_code",
            attempt=1,
            commit=info["merge_sha"],
            files_modified=info["merge_changes"],
        ),
        _entry(
            2,
            task_id="T1.1",
            ticket_id="T1.1-a2-N_code",
            attempt=2,
            commit=info["regular_sha"],
            files_modified=info["regular_changes"],
        ),
    ]
    _write(artifacts / "changelog.ndjson", _ndjson(entries))
    _write(artifacts / "CHANGELOG.md", CHANGELOG_MD)


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _validate_findings(result: Any, context: str) -> list[dict[str, Any]]:
    if not isinstance(result, list):
        raise AssertionError(f"{context}: 返回值应为 list，实际为 {type(result).__name__}")
    for index, item in enumerate(result):
        if not isinstance(item, dict):
            raise AssertionError(f"{context}: findings[{index}] 应为 dict，实际为 {item!r}")
        missing = [key for key in REQUIRED_FINDING_KEYS if key not in item]
        if missing:
            raise AssertionError(
                f"{context}: findings[{index}] 缺少键 {missing!r}，实际键 {sorted(item)}"
            )
        for key in REQUIRED_FINDING_KEYS:
            if not isinstance(item[key], str):
                raise AssertionError(
                    f"{context}: findings[{index}][{key!r}] 应为 str，实际为 {item[key]!r}"
                )
        if not item["file"].strip() or not item["rule"].strip() or not item["message"].strip():
            raise AssertionError(f"{context}: findings[{index}] 的 file/rule/message 不得为空")
    return result


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    snapshot: dict[str, tuple[Any, ...]] = {}
    snapshot["."] = ("dir", root.stat().st_mtime_ns)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        stat = path.stat()
        if path.is_dir():
            snapshot[rel] = ("dir", stat.st_mtime_ns)
        else:
            snapshot[rel] = ("file", path.read_bytes(), stat.st_mtime_ns)
    return snapshot


def _snap_path(path: Path) -> tuple[Any, ...]:
    if path.is_dir():
        return ("dir", _snapshot(path))
    if path.is_file():
        stat = path.stat()
        return ("file", path.read_bytes(), stat.st_mtime_ns)
    return ("missing",)


def _check_refs_stable(run_dir: Path, context: str) -> list[dict[str, Any]]:
    before = _snap_path(run_dir)
    first = _validate_findings(check_refs(run_dir), f"{context} (call 1)")
    middle = _snap_path(run_dir)
    second = _validate_findings(check_refs(run_dir), f"{context} (call 2)")
    after = _snap_path(run_dir)
    if before != middle or before != after:
        raise AssertionError(f"{context}: check_refs 修改了 run/project 目录（只读契约违约）")
    if first != second:
        raise AssertionError(f"{context}: 重复调用结果/顺序不确定：{first!r} != {second!r}")
    return first


def _stable_calls(
    run_dir: Path,
    context: str,
    *,
    allow_clean_exception: bool,
    require_nonempty_list: bool,
) -> tuple[str, Any]:
    """Allow validated findings / known clean exception; enforce stable + read-only."""
    before = _snap_path(run_dir)
    outcomes: list[tuple[str, Any]] = []
    for call in (1, 2):
        try:
            result = check_refs(run_dir)
        except CLEAN_EXCEPTIONS as exc:
            if not allow_clean_exception:
                raise AssertionError(
                    f"{context}: 不应抛已知干净异常 {type(exc).__name__}: {exc}"
                ) from exc
            outcomes.append(("exception", type(exc).__name__))
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"{context}: 抛出了非预期异常 {type(exc).__name__}: {exc}"
            ) from exc
        else:
            findings = _validate_findings(result, f"{context} (call {call})")
            if require_nonempty_list and not findings:
                raise AssertionError(
                    f"{context}: 期望 finding 或已知干净异常，实际返回合法空列表 []"
                )
            outcomes.append(("list", findings))
    if before != _snap_path(run_dir):
        raise AssertionError(f"{context}: check_refs 修改了 run/project 目录（只读契约违约）")
    if outcomes[0] != outcomes[1]:
        raise AssertionError(f"{context}: 重复调用结果不确定：{outcomes[0]!r} != {outcomes[1]!r}")
    return outcomes[0]


def _check_schema_stable(run_dir: Path, context: str) -> list[dict[str, Any]]:
    before = _snap_path(run_dir)
    first = _validate_findings(check_schema(run_dir), f"{context} (call 1)")
    second = _validate_findings(check_schema(run_dir), f"{context} (call 2)")
    if before != _snap_path(run_dir):
        raise AssertionError(f"{context}: check_schema 修改了 run 目录（只读契约违约）")
    if first != second:
        raise AssertionError(f"{context}: check_schema 重复调用结果不确定")
    return first


def _norm(value: Any) -> str:
    return str(value).replace("\\", "/").lower()


def _findings_for(
    findings: list[dict[str, Any]],
    *,
    files: tuple[str, ...] = (),
    texts: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for finding in findings:
        if files:
            file_value = _norm(finding["file"])
            if not any(_norm(needle) in file_value for needle in files):
                continue
        if texts:
            combined = " ".join(str(finding.get(key, "")) for key in ("file", "path", "message"))
            if not any(_norm(text) in _norm(combined) for text in texts):
                continue
        matched.append(finding)
    return matched


def _assert_finding(
    findings: list[dict[str, Any]],
    context: str,
    *,
    files: tuple[str, ...] = (),
    texts: tuple[str, ...] = (),
) -> None:
    if not _findings_for(findings, files=files, texts=texts):
        raise AssertionError(
            f"{context}: 期望匹配 files={files!r} texts={texts!r} 的 finding，"
            f"实际 findings={findings!r}"
        )


def _force_rmtree(path: Path) -> None:
    """Remove a temp tree even when Windows git objects are read-only."""
    if not path.exists() and not path.is_symlink():
        return
    if path.is_file() or path.is_symlink():
        try:
            os.chmod(path, stat.S_IWRITE)
        except OSError:
            pass
        path.unlink()
        return

    def _onexc(func: Any, target: str, _exc: Any) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    shutil.rmtree(path, onexc=_onexc)


def _fresh(base: Path, cases_root: Path, name: str) -> Path:
    destination = cases_root / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        _force_rmtree(destination)
    shutil.copytree(base, destination)
    return destination


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"夹具编辑失败：{path} 中找不到 {old!r}")
    _write(path, text.replace(old, new, 1))


def _read_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise AssertionError(f"夹具 changelog 行不是对象：{item!r}")
        entries.append(item)
    return entries


def _write_entries(run_dir: Path, entries: list[dict[str, Any]]) -> None:
    _write(run_dir / "artifacts" / "changelog.ndjson", _ndjson(entries))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    passed = 0
    failed: list[str] = []

    def record(name: str, func: Callable[[], None]) -> None:
        nonlocal passed
        try:
            func()
        except Exception as exc:  # noqa: BLE001 - one failing check must not abort the rest
            failed.append(name)
            print(f"FAIL #59 {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS #59 {name}", flush=True)

    with tempfile.TemporaryDirectory(
        prefix="ticket59-verify-", ignore_cleanup_errors=True
    ) as temp_name:
        temp_root = Path(temp_name)
        _configure_git_env(temp_root)
        cases_root = temp_root / "cases"
        base = temp_root / "base_full"
        write_base_fixture(base)

        def mutate_case(
            name: str,
            edit: Callable[[Path], None],
            *,
            files: tuple[str, ...] = (),
            texts: tuple[str, ...] = (),
        ) -> list[dict[str, Any]]:
            run_dir = _fresh(base, cases_root, name)
            edit(run_dir)
            findings = _check_refs_stable(run_dir, name)
            if not findings:
                raise AssertionError(f"{name}: 期望 finding，实际返回 []")
            _assert_finding(findings, name, files=files, texts=texts)
            return findings

        def valid_case(name: str, edit: Callable[[Path], None] | None = None) -> None:
            run_dir = _fresh(base, cases_root, name)
            if edit is not None:
                edit(run_dir)
            findings = _check_refs_stable(run_dir, name)
            if findings:
                raise AssertionError(f"{name}: 期望无 finding，实际 {findings!r}")

        # --- 0. fixture self-check ----------------------------------------
        def check_fixture_self() -> None:
            if not BASE_INFO:
                raise AssertionError("fixture 未写入 BASE_INFO")
            merge_changes = BASE_INFO["merge_changes"]
            kinds = {item["change"] for item in merge_changes}
            if kinds != {"created", "modified", "deleted"} or len(merge_changes) < 2:
                raise AssertionError(f"merge 夹具 diff 未覆盖三类变更：{merge_changes!r}")
            if not BASE_INFO["regular_changes"]:
                raise AssertionError("regular commit 夹具 diff 为空")

        record("fixture-merge-and-regular-commit-self-check", check_fixture_self)

        # --- 1. valid baseline --------------------------------------------
        def check_valid_full() -> None:
            before = _snap_path(base)
            findings = _check_refs_stable(base, "valid-full-fixture")
            if before != _snap_path(base):
                raise AssertionError("valid-full-fixture: 修改了 run/project 目录")
            if findings:
                raise AssertionError(f"合法完整夹具应返回 []，实际 {findings!r}")

        record("valid-full-fixture-empty-readonly-deterministic", check_valid_full)

        def check_valid_full_schema() -> None:
            findings = _check_schema_stable(base, "valid-full-fixture-schema")
            if findings:
                raise AssertionError(f"合法完整夹具 check_schema 应返回 []，实际 {findings!r}")

        record("valid-full-fixture-check-schema-empty", check_valid_full_schema)

        def single_regular_entry(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            regular = entries[1]
            regular["seq"] = 1
            regular["ticket_id"] = "T1.1-a1-N_code"
            regular["attempt"] = 1
            _write_entries(run_dir, [regular])

        record(
            "valid-regular-commit-single-entry",
            lambda: valid_case("valid-regular-commit-single-entry", single_regular_entry),
        )

        record(
            "valid-changelog-absent-returns-empty",
            lambda: valid_case(
                "valid-changelog-absent",
                lambda r: (r / "artifacts" / "changelog.ndjson").unlink(),
            ),
        )

        def remove_changelog_state_project(run_dir: Path) -> None:
            (run_dir / "artifacts" / "changelog.ndjson").unlink()
            (run_dir / "state.json").unlink()
            _force_rmtree(run_dir / "project")

        record(
            "valid-artifacts-only-no-state-project-changelog-returns-empty",
            lambda: valid_case("valid-artifacts-only", remove_changelog_state_project),
        )

        # --- 2. changelog refs: task_id / ticket_id -----------------------
        def edit_entry(index: int, key: str, value: Any) -> Callable[[Path], None]:
            def apply(run_dir: Path) -> None:
                entries = _read_entries(run_dir)
                entries[index][key] = value
                _write_entries(run_dir, entries)

            return apply

        record(
            "changelog-unknown-task-id-finding",
            lambda: mutate_case(
                "changelog-unknown-task-id",
                edit_entry(0, "task_id", "GHOST.T1"),
                files=("artifacts/changelog.ndjson",),
                texts=("ghost", "task"),
            ),
        )

        record(
            "changelog-unknown-ticket-id-finding",
            lambda: mutate_case(
                "changelog-unknown-ticket-id",
                edit_entry(0, "ticket_id", "T1.1-a9-GHOST"),
                files=("artifacts/changelog.ndjson",),
                texts=("t1.1-a9-ghost", "ticket"),
            ),
        )

        record(
            "changelog-unknown-commit-40hex-finding",
            lambda: mutate_case(
                "changelog-unknown-commit-40hex",
                edit_entry(0, "commit", "0" * 40),
                files=("artifacts/changelog.ndjson",),
            ),
        )

        record(
            "changelog-malformed-commit-string-finding",
            lambda: mutate_case(
                "changelog-malformed-commit-string",
                edit_entry(0, "commit", "not-a-commit"),
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def second_entry_invalid_task(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            entries[1]["task_id"] = "GHOST.T2"
            _write_entries(run_dir, entries)

        record(
            "changelog-multiple-entries-second-invalid-finding",
            lambda: mutate_case(
                "changelog-multiple-second-invalid",
                second_entry_invalid_task,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        # --- 3. changelog files_modified vs git diff ----------------------
        def edit_first_file(**changes: Any) -> Callable[[Path], None]:
            def apply(run_dir: Path) -> None:
                entries = _read_entries(run_dir)
                entries[0]["files_modified"][0].update(changes)
                _write_entries(run_dir, entries)

            return apply

        record(
            "changelog-files-path-mismatch-finding",
            lambda: mutate_case(
                "changelog-files-path-mismatch",
                edit_first_file(path="src/other.py"),
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def change_mismatch(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            item = entries[0]["files_modified"][0]
            item["change"] = "modified" if item["change"] != "modified" else "created"
            _write_entries(run_dir, entries)

        record(
            "changelog-files-change-mismatch-finding",
            lambda: mutate_case(
                "changelog-files-change-mismatch",
                change_mismatch,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def missing_entry(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            entries[0]["files_modified"].pop()
            _write_entries(run_dir, entries)

        record(
            "changelog-files-missing-entry-finding",
            lambda: mutate_case(
                "changelog-files-missing-entry",
                missing_entry,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def extra_entry(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            entries[0]["files_modified"].append({"path": "src/extra.py", "change": "created"})
            _write_entries(run_dir, entries)

        record(
            "changelog-files-extra-entry-finding",
            lambda: mutate_case(
                "changelog-files-extra-entry",
                extra_entry,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def empty_files(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            entries[0]["files_modified"] = []
            _write_entries(run_dir, entries)

        record(
            "changelog-files-empty-list-finding",
            lambda: mutate_case(
                "changelog-files-empty-list",
                empty_files,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        def second_entry_bad_path(run_dir: Path) -> None:
            entries = _read_entries(run_dir)
            entries[1]["files_modified"][0]["path"] = "src/wrong.py"
            _write_entries(run_dir, entries)

        record(
            "changelog-second-entry-files-path-mismatch-finding",
            lambda: mutate_case(
                "changelog-second-entry-files-path-mismatch",
                second_entry_bad_path,
                files=("artifacts/changelog.ndjson",),
            ),
        )

        # --- 4. state.json missing / malformed / incomplete ----------------
        def check_state_invalid(
            name: str,
            edit: Callable[[Path], None],
            *,
            allow_clean_exception: bool,
        ) -> None:
            run_dir = _fresh(base, cases_root, name)
            edit(run_dir)
            _stable_calls(
                run_dir,
                name,
                allow_clean_exception=allow_clean_exception,
                require_nonempty_list=True,
            )

        record(
            "state-absent-finding-or-clean-handling",
            lambda: check_state_invalid(
                "state-absent",
                lambda r: (r / "state.json").unlink(),
                allow_clean_exception=True,
            ),
        )

        record(
            "state-malformed-json-finding-or-clean-handling",
            lambda: check_state_invalid(
                "state-malformed-json",
                lambda r: _write(r / "state.json", "{broken\n"),
                allow_clean_exception=True,
            ),
        )

        record(
            "state-empty-object-unknown-refs-finding",
            lambda: check_state_invalid(
                "state-empty-object",
                lambda r: _write(r / "state.json", "{}\n"),
                allow_clean_exception=True,
            ),
        )

        record(
            "state-json-array-finding-or-clean-handling",
            lambda: check_state_invalid(
                "state-json-array",
                lambda r: _write(r / "state.json", "[]\n"),
                allow_clean_exception=True,
            ),
        )

        # --- 5. project repo missing / not git / corrupt / empty -----------
        record(
            "project-absent-finding-no-crash",
            lambda: mutate_case(
                "project-absent",
                lambda r: _force_rmtree(r / "project"),
            ),
        )

        def project_not_git(run_dir: Path) -> None:
            _force_rmtree(run_dir / "project" / ".git")
            _write(run_dir / "project" / "README.txt", "not a git repo\n")

        record(
            "project-not-git-finding-no-crash",
            lambda: mutate_case("project-not-git", project_not_git),
        )

        def project_corrupt_git(run_dir: Path) -> None:
            _force_rmtree(run_dir / "project" / ".git")
            _write(run_dir / "project" / ".git", "gitdir: does-not-exist\n")

        record(
            "project-corrupt-git-finding-no-crash",
            lambda: mutate_case("project-corrupt-git", project_corrupt_git),
        )

        def project_empty_git(run_dir: Path) -> None:
            _force_rmtree(run_dir / "project")
            (run_dir / "project").mkdir()
            _git(run_dir / "project", "init", "-q")

        record(
            "project-empty-git-repo-unknown-commit-finding",
            lambda: mutate_case("project-empty-git", project_empty_git),
        )

        # --- 6. malformed / non-object changelog JSON lines ----------------
        def check_malformed_line() -> None:
            name = "changelog-malformed-json-line"
            run_dir = _fresh(base, cases_root, name)
            path = run_dir / "artifacts" / "changelog.ndjson"
            _write(path, path.read_text(encoding="utf-8") + "{broken\n")
            _stable_calls(
                run_dir,
                name,
                allow_clean_exception=False,
                require_nonempty_list=False,
            )
            schema = _check_schema_stable(run_dir, f"{name}-schema")
            if not schema:
                raise AssertionError(f"{name}: check_schema 应报告畸形 JSON 行，实际 []")
            _assert_finding(schema, f"{name}-schema", files=("artifacts/changelog.ndjson",))

        record("changelog-malformed-json-line-skipped-cleanly", check_malformed_line)

        def check_non_object_line() -> None:
            name = "changelog-non-object-json-line"
            run_dir = _fresh(base, cases_root, name)
            path = run_dir / "artifacts" / "changelog.ndjson"
            _write(path, path.read_text(encoding="utf-8") + "[1, 2]\n")
            _stable_calls(
                run_dir,
                name,
                allow_clean_exception=False,
                require_nonempty_list=False,
            )
            schema = _check_schema_stable(run_dir, f"{name}-schema")
            if not schema:
                raise AssertionError(f"{name}: check_schema 应报告非对象 JSON 行，实际 []")

        record("changelog-non-object-json-line-clean", check_non_object_line)

        # --- 7. missing paths (run / artifacts) ----------------------------
        def check_missing_paths() -> None:
            missing = temp_root / "missing-run-59"
            _stable_calls(
                missing,
                "missing-run-dir",
                allow_clean_exception=True,
                require_nonempty_list=True,
            )
            empty = temp_root / "empty-run-59"
            empty.mkdir()
            _stable_calls(
                empty,
                "empty-run-no-artifacts",
                allow_clean_exception=True,
                require_nonempty_list=True,
            )
            artifacts_file = temp_root / "artifacts-is-file-59"
            artifacts_file.mkdir()
            _write(artifacts_file / "artifacts", "not a directory\n")
            _stable_calls(
                artifacts_file,
                "artifacts-is-file",
                allow_clean_exception=True,
                require_nonempty_list=True,
            )
            run_file = temp_root / "run-is-file-59"
            _write(run_file, "not a directory\n")
            _stable_calls(
                run_file,
                "run-dir-is-file",
                allow_clean_exception=True,
                require_nonempty_list=True,
            )

        record("missing-run-artifacts-clean-exception-or-finding", check_missing_paths)

        # --- 8. non-changelog regression -----------------------------------
        record(
            "regression-missing-test-md-still-finding",
            lambda: mutate_case(
                "regression-missing-test-md",
                lambda r: (r / "artifacts" / "test.md").unlink(),
                files=("artifacts/test.md", "artifacts/task.md"),
            ),
        )

        record(
            "regression-task-design-section-missing-still-finding",
            lambda: mutate_case(
                "regression-task-design-section-missing",
                lambda r: _edit(
                    r / "artifacts" / "task.md", "design-section: 1;", "design-section: 9;"
                ),
                files=("artifacts/task.md", "artifacts/design.md"),
            ),
        )

        def check_schema_unknown_artifact() -> None:
            name = "regression-check-schema-unknown-artifact"
            run_dir = _fresh(base, cases_root, name)
            _write(run_dir / "artifacts" / "notes.md", "# notes\n")
            findings = _check_schema_stable(run_dir, name)
            if not findings:
                raise AssertionError(f"{name}: check_schema 应报告未知产物，实际 []")
            _assert_finding(findings, name, files=("artifacts/notes.md",))

        record("regression-check-schema-unknown-artifact-finding", check_schema_unknown_artifact)
        _force_rmtree(temp_root)

    if failed:
        print(
            f"FAIL #59 {len(failed)} 项检查失败，{passed} 项通过：{', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    print(f"PASS #59 全部 {passed} 项检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
