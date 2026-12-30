#!/usr/bin/env python3
"""#60 cli-check 独立黑盒验证（D-098，仅标准库；不导入 se 内部实现）。

通过真实 CLI 子进程 ``python -m se ...``（带 ``PYTHONPATH=<worktree>/src``）验收
``docs/spec-infra.md`` §1.4、``docs/spec-doc-contracts.md`` §7、``CLAUDE.md`` 与
BACKLOG #60：

1. ``--help`` 退出 0，列出 ``run`` 与 ``check`` 且带描述；``run --help`` 仍可用。
2. 临时 cwd 下默认 ``runs`` 与 ``paths.runs_dir`` 配置解析；合法夹具运行三个检查器
   后退出 0、stdout 无 finding、无 traceback；已封存 run（manifest.sealed_at）整个
   目录字节与 mtime 不变（只读）。
3. 三个检查器分别可被独立触发（schema 未知产物、vocab 禁用 token、refs design-section
   缺失），退出 1，stdout 每行一个合法 JSON {file,rule,path,message}；重复运行输出确定；
   只读不变。
4. 聚合用例同时覆盖三个检查器的 findings；多行输出确定且覆盖全部文件。
5. 非法/穿越 run-id 与缺失 run：清晰报错、退出 1、无 traceback、不读 runs 外夹具、
   不修改任何文件。按 BACKLOG acceptance 严格断言退出 1。

当前 #60 未实现（无 check 子命令）时本脚本失败退出 1。
不访问网络；所有夹具建在系统临时目录。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"
VALID_RUN_ID = "20261220T000000000000Z-abcdef12"
MISSING_RUN_ID = "20261220T000000000000Z-deadbeef"
FINDING_KEYS = ("file", "rule", "path", "message")

DISCUSSION_VERSION = "11111111"
PROPOSAL_VERSION = "22222222"
REQUIREMENT_VERSION = "33333333"
SPEC_VERSION = "44444444"
DESIGN_VERSION = "55555555"
TEST_VERSION = "66666666"
TASK_VERSION = "77777777"
REVIEW_VERSION = "88888888"

PROPOSAL_BODY = """## Context

本 run 验证 CLI check 验收。

## Proposed Solution

在 cli 包内接入三个只读检查器。

## ROI

一次命令覆盖全部 C 域检查。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的产物检查入口。

## 核心用户故事

### REQ-01

作为操作员，我希望一条命令看到全部检查结果。

## Out of Scope

真实模型调用。

## 验收标准

### AC-01

合法产物干净退出 0。"""

SPEC_BODY = """## 1. 接口定义

CLI check <run-id>。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

发现问题退出 1。"""

DESIGN_BODY = """## 1. 架构总览

cli 调用 contracts 包根三个检查器。

## 1.2 子模块

子模块编号用于验证精确边界。

## 2. 模块划分与依赖

src/se/cli/__init__.py 与 contracts。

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

CHANGELOG_MD = """# Changelog

## [run-60]

### Added

- T1.1 @ abcdef123456 — src/app.py

### Changed

- 无

### Fixed

- 无

### Removed

- 无
"""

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


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _clip(value: Any, limit: int = 500) -> str:
    return " ".join(str(value).split())[:limit]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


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


def write_run(run_dir: Path, *, sealed: bool = True) -> None:
    """Write the complete valid artifacts fixture under ``run_dir``."""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    docs = [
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
    _write(artifacts / "changelog.ndjson", json.dumps(CHANGELOG_ENTRY, ensure_ascii=False) + "\n")
    _write(artifacts / "CHANGELOG.md", CHANGELOG_MD)
    if sealed:
        _write(
            run_dir / "manifest.json",
            json.dumps(
                {"run_id": run_dir.name, "idea": "ticket-60 fixture", "sealed_at": CREATED_AT},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    """Capture every entry under ``root`` (and root itself): bytes + mtime."""
    root = Path(root)
    entries = [root, *sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix())]
    snap: dict[str, tuple[Any, ...]] = {}
    for path in entries:
        rel = "." if path == root else path.relative_to(root).as_posix()
        stat = path.lstat()
        if path.is_dir():
            snap[rel] = ("dir", stat.st_mtime_ns)
        elif path.is_file():
            snap[rel] = ("file", stat.st_mtime_ns, stat.st_size, path.read_bytes())
        else:
            snap[rel] = ("other", stat.st_mtime_ns)
    return snap


def _diff(before: dict[str, Any], after: dict[str, Any]) -> str:
    keys = sorted(set(before) | set(after))
    changed = [key for key in keys if before.get(key) != after.get(key)]
    return ", ".join(changed[:8]) if changed else ""


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(SRC), existing or "") if p)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "se", *args],
        cwd=cwd,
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


def _parse_findings(proc: subprocess.CompletedProcess[str], label: str) -> list[dict[str, Any]]:
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(
            f"{label}: 期望至少一行 finding JSON，stdout 为空; stderr={_clip(proc.stderr)!r}"
        )
    findings: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        try:
            value = json.loads(line)
        except (json.JSONDecodeError, ValueError) as exc:
            raise AssertionError(
                f"{label}: stdout 第 {index + 1} 行不是合法 JSON: {line!r} ({exc})"
            ) from exc
        if not isinstance(value, dict):
            raise AssertionError(
                f"{label}: stdout 第 {index + 1} 行应为 JSON object，实际 {value!r}"
            )
        missing = [key for key in FINDING_KEYS if key not in value]
        if missing:
            raise AssertionError(
                f"{label}: 第 {index + 1} 行缺少键 {missing!r}，实际键 {sorted(value)}"
            )
        for key in FINDING_KEYS:
            if not isinstance(value[key], str):
                raise AssertionError(
                    f"{label}: 第 {index + 1} 行 {key} 应为字符串，实际 {value[key]!r}"
                )
        if not value["file"].strip() or not value["rule"].strip():
            raise AssertionError(f"{label}: 第 {index + 1} 行 file/rule 不得为空: {value!r}")
        findings.append(value)
    return findings


def _mentions(finding: dict[str, Any], token: str) -> bool:
    return any(token in finding[key] for key in FINDING_KEYS)


def _run_check_clean(cwd: Path, run_dir: Path, run_id: str, label: str) -> None:
    before = _snapshot(run_dir)
    for attempt in (1, 2):
        proc = _run_cli(cwd, "check", run_id)
        _no_traceback(proc, f"{label}#{attempt}")
        if proc.returncode != 0:
            raise AssertionError(
                f"{label}#{attempt}: 期望退出 0，实际 {proc.returncode}; "
                f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
            )
        if proc.stdout.strip():
            raise AssertionError(
                f"{label}#{attempt}: 干净 run 的 stdout 应无输出，实际 {proc.stdout!r}"
            )
        after = _snapshot(run_dir)
        if before != after:
            raise AssertionError(
                f"{label}#{attempt}: run 目录被修改（只读违约），变更: {_diff(before, after)}"
            )


def _run_check_findings(cwd: Path, run_dir: Path, run_id: str, label: str) -> list[dict[str, Any]]:
    before = _snapshot(run_dir)
    proc1 = _run_cli(cwd, "check", run_id)
    after1 = _snapshot(run_dir)
    _no_traceback(proc1, f"{label}#1")
    if proc1.returncode != 1:
        raise AssertionError(
            f"{label}#1: 有问题时期望退出 1，实际 {proc1.returncode}; "
            f"stdout={_clip(proc1.stdout)!r} stderr={_clip(proc1.stderr)!r}"
        )
    if before != after1:
        raise AssertionError(
            f"{label}#1: run 目录被修改（只读违约），变更: {_diff(before, after1)}"
        )
    findings = _parse_findings(proc1, f"{label}#1")
    proc2 = _run_cli(cwd, "check", run_id)
    after2 = _snapshot(run_dir)
    _no_traceback(proc2, f"{label}#2")
    if proc2.returncode != 1:
        raise AssertionError(f"{label}#2: 第二次期望退出 1，实际 {proc2.returncode}")
    if proc2.stdout != proc1.stdout:
        raise AssertionError(
            f"{label}: 两次运行 stdout 不确定; #1={_clip(proc1.stdout)!r} #2={_clip(proc2.stdout)!r}"
        )
    _parse_findings(proc2, f"{label}#2")
    if after1 != after2:
        raise AssertionError(
            f"{label}#2: run 目录被修改（只读违约），变更: {_diff(after1, after2)}"
        )
    return findings


def _listed_with_description(help_text: str, name: str) -> bool:
    return re.search(rf"(?m)^\s+(?:se\s+)?{re.escape(name)}\s+\S", help_text) is not None


# ---------------------------------------------------------------------------
# cases
# ---------------------------------------------------------------------------


def case_help_lists_commands() -> None:
    proc = _run_cli(REPO, "--help")
    _no_traceback(proc, "--help")
    if proc.returncode != 0:
        raise AssertionError(
            f"se --help 应退出 0，实际 {proc.returncode}; stderr={_clip(proc.stderr)!r}"
        )
    for name in ("run", "check"):
        if not _listed_with_description(proc.stdout, name):
            raise AssertionError(
                f"se --help 未列出带描述的 {name!r}; stdout={_clip(proc.stdout)!r}"
            )
    run_help = _run_cli(REPO, "run", "--help")
    _no_traceback(run_help, "run --help")
    if run_help.returncode != 0:
        raise AssertionError(f"se run --help 应退出 0，实际 {run_help.returncode}")
    if "--idea" not in run_help.stdout:
        raise AssertionError(f"se run --help 缺少 --idea; stdout={_clip(run_help.stdout)!r}")


def case_clean_default_runs_dir() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-clean-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(run_dir, sealed=True)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        if not manifest.get("sealed_at"):
            raise AssertionError("夹具 manifest 缺少 sealed_at")
        _run_check_clean(root, run_dir, VALID_RUN_ID, "clean-default-runs")


def case_clean_custom_runs_dir() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-cfg-") as tmp:
        root = Path(tmp)
        _write(root / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        run_dir = root / "state" / "runs" / VALID_RUN_ID
        write_run(run_dir, sealed=True)
        _run_check_clean(root, run_dir, VALID_RUN_ID, "clean-custom-runs-dir")


def case_schema_finding_unknown_artifact() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-schema-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(run_dir)
        _write(run_dir / "artifacts" / "notes.md", NOTES_MD)
        findings = _run_check_findings(root, run_dir, VALID_RUN_ID, "schema-unknown-artifact")
        if not any(_mentions(item, "notes.md") for item in findings):
            raise AssertionError(f"未出现引用 notes.md 的 finding: {findings!r}")


def case_vocab_finding_forbidden_token() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-vocab-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(run_dir)
        proposal = run_dir / "artifacts" / "proposal.md"
        proposal.write_text(
            proposal.read_text(encoding="utf-8") + "\nstale\n", encoding="utf-8", newline="\n"
        )
        findings = _run_check_findings(root, run_dir, VALID_RUN_ID, "vocab-forbidden-token")
        hit = any(
            _mentions(item, "proposal.md")
            and ("stale" in item["message"].lower() or "token" in item["path"].lower())
            for item in findings
        )
        if not hit:
            raise AssertionError(f"未出现引用 proposal.md 的 vocab finding: {findings!r}")


def case_refs_finding_design_section() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-refs-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(run_dir)
        task = run_dir / "artifacts" / "task.md"
        text = task.read_text(encoding="utf-8")
        if "design-section: 1;" not in text:
            raise AssertionError("夹具 task.md 缺少 design-section: 1")
        task.write_text(
            text.replace("design-section: 1;", "design-section: 9;", 1),
            encoding="utf-8",
            newline="\n",
        )
        findings = _run_check_findings(root, run_dir, VALID_RUN_ID, "refs-design-section")
        hit = any(
            (_mentions(item, "task.md") or _mentions(item, "design.md"))
            and ("design-section" in item["path"] or "design-section" in item["message"])
            for item in findings
        )
        if not hit:
            raise AssertionError(f"未出现引用 task.md/design.md 的 refs finding: {findings!r}")


def case_aggregate_all_checkers() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-agg-") as tmp:
        root = Path(tmp)
        run_dir = root / "runs" / VALID_RUN_ID
        write_run(run_dir)
        _write(run_dir / "artifacts" / "notes.md", NOTES_MD)
        proposal = run_dir / "artifacts" / "proposal.md"
        proposal.write_text(
            proposal.read_text(encoding="utf-8") + "\nstale\n", encoding="utf-8", newline="\n"
        )
        task = run_dir / "artifacts" / "task.md"
        task.write_text(
            task.read_text(encoding="utf-8").replace("design-section: 1;", "design-section: 9;", 1),
            encoding="utf-8",
            newline="\n",
        )
        findings = _run_check_findings(root, run_dir, VALID_RUN_ID, "aggregate-all-checkers")
        if len(findings) < 3:
            raise AssertionError(
                f"聚合用例期望至少 3 条 finding，实际 {len(findings)}: {findings!r}"
            )
        for token in ("notes.md", "proposal.md", "task.md"):
            if not any(_mentions(item, token) for item in findings):
                raise AssertionError(f"聚合 findings 未覆盖 {token!r}: {findings!r}")


def case_invalid_and_missing_run_ids() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t60-invalid-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        runs.mkdir()
        # Valid fixtures outside / nested under runs: a naive join would accept them.
        write_run(root / "escape")
        write_run(root / "outside" / VALID_RUN_ID)
        write_run(runs / "a" / "b")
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
            (str(root / "outside" / VALID_RUN_ID), "absolute path outside runs"),
            (MISSING_RUN_ID, "nonexistent run-id"),
        ]
        for run_id, description in cases:
            proc = _run_cli(root, "check", run_id)
            label = f"{description} ({run_id!r})"
            _no_traceback(proc, label)
            if proc.returncode != 1:
                raise AssertionError(
                    f"{label}: 期望退出 1，实际 {proc.returncode}; "
                    f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
                )
            if not (proc.stderr.strip() or proc.stdout.strip()):
                raise AssertionError(f"{label}: 缺少清晰错误信息")
            after = _snapshot(root)
            if before != after:
                raise AssertionError(
                    f"{label}: 非法调用修改了文件系统，变更: {_diff(before, after)}"
                )


CASES: list[tuple[str, Callable[[], None]]] = [
    ("help-lists-run-and-check", case_help_lists_commands),
    ("clean-default-runs-dir-readonly", case_clean_default_runs_dir),
    ("clean-custom-runs-dir-readonly", case_clean_custom_runs_dir),
    ("schema-unknown-artifact-finding", case_schema_finding_unknown_artifact),
    ("vocab-forbidden-token-finding", case_vocab_finding_forbidden_token),
    ("refs-design-section-finding", case_refs_finding_design_section),
    ("aggregate-all-checkers-deterministic", case_aggregate_all_checkers),
    ("invalid-and-missing-run-ids", case_invalid_and_missing_run_ids),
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
