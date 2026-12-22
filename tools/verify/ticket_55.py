#!/usr/bin/env python3
"""#55 contracts-schema-artifacts 独立验证（D-098，仅标准库）。

通过包根唯一公开入口 ``from se.contracts import check_schema`` 做黑盒验证，覆盖：

1. 公开 API 返回 ``list[dict]``，每项含 ``file`` / ``rule`` / ``path`` / ``message`` 字符串，
   重复调用结果与顺序确定；
2. ``artifacts/`` 白名单、未知文件/子目录、除 ``CHANGELOG.md`` 外全小写；
3. Markdown frontmatter W1/W2/W3、``version`` 与 ``depends_on`` 格式、各文件固定章节、
   ``review/<task-id>.md`` 额外字段与结论枚举；
4. ``task.md`` 行内元数据 W1/W2/W3、``## Phase`` 结构、allowed-files/retry-limit/重复 id；
5. ``test.md`` 的 ``### TC-<id>`` 块与必填字段；
6. ``discussion.md`` 的 ``## R<n>`` / ``### <role>-R<n>`` 结构、发言字段与 evidence；
7. ``changelog.ndjson`` 的 JSON 行、W1/W2/W3、连续 ``seq``；
8. 最小合法产物夹具返回 ``[]``；非法/缺失输入产生 finding 或干净异常而不崩溃；
   检查前后 run 目录文件集合、字节与 mtime 不变（只读）。

在 ``src/se/contracts`` 尚未实现时，导入阶段即失败并退出 1。不访问网络，不写仓库
``runs/`` 或任何受版本控制文件，所有夹具都建在系统临时目录。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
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
    from se.contracts import check_schema
except Exception as exc:  # noqa: BLE001 - report any import-time failure as ticket red
    print(
        f"FAIL #55 无法从包根导入 se.contracts.check_schema：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

REQUIRED_FINDING_KEYS = ("file", "rule", "path", "message")
CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"

PROPOSAL_BODY = """## Context

本 run 验证文档契约检查器。

## Proposed Solution

在 contracts 包内实现只读校验。

## ROI

一次检查覆盖全部产物。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的产物校验入口。

## 核心用户故事

### REQ-01

作为编排器，我希望在落盘前发现契约违约。

## Out of Scope

真实模型调用。

## 验收标准

### AC-01

check_schema 对合法产物返回空列表。"""

SPEC_BODY = """## 1. 接口定义

接口 check_schema(run_dir) -> list[dict]。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

文件缺失返回 finding。"""

DESIGN_BODY = """## 1. 架构总览

contracts 包根暴露 check_schema。

## 2. 模块划分与依赖

src/se/contracts/__init__.py 与 _internal。

## 3. 核心数据结构

finding 含 file/rule/path/message。"""

TEST_BODY = """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: check_schema(run_dir)
expected: 返回空列表
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)" """

TASK_BODY = (
    "## Phase 1\n\n"
    "- [ ] t1-1 实现最小流程 <!-- id: t1-1; kind: coding; deps: -; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->"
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

无"""

REVIEW_BODY = """## 结论

PASSED

## Rubric

- 项1: PASSED — 证据 src/app.py:1

## 修复建议

无"""

CHANGELOG_MD = """# Changelog

## [run-55]

### Added

- t1-1 @ abcdef123456 — src/app.py

### Changed

- （无）

### Fixed

- （无）

### Removed

- （无）"""


def _render_document(
    *,
    doc_id: str,
    doc_type: str,
    doc_status: str,
    depends_on: list[str],
    author_role: str,
    body: str,
    extra_fm: list[str] | None = None,
) -> tuple[str, str]:
    """Render frontmatter + body and return ``(text, version)`` per spec §8."""
    lines = [
        "---",
        f"doc_id: {doc_id}",
        f"type: {doc_type}",
        f"doc_status: {doc_status}",
        "version: __VERSION__",
        f"depends_on: [{', '.join(depends_on)}]",
        f"author_role: {author_role}",
        f"created_at: {CREATED_AT}",
        *(extra_fm or []),
        "---",
        "",
        *body.split("\n"),
    ]
    without_version = [line for line in lines if not line.startswith("version:")]
    normalized = "\n".join(line.rstrip() for line in without_version)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    rendered = [f"version: {digest}" if line == "version: __VERSION__" else line for line in lines]
    return "\n".join(rendered), digest


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_valid_fixture(run_dir: Path) -> None:
    """Create the minimal fully valid artifact set under ``run_dir/artifacts``."""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    versions: dict[str, str] = {}

    def add(
        filename: str,
        *,
        doc_id: str,
        doc_type: str,
        author_role: str,
        depends_on: list[str],
        body: str,
        extra_fm: list[str] | None = None,
    ) -> None:
        deps = [f"{name}@{versions[name]}" for name in depends_on]
        text, digest = _render_document(
            doc_id=doc_id,
            doc_type=doc_type,
            doc_status="frozen",
            depends_on=deps,
            author_role=author_role,
            body=body,
            extra_fm=extra_fm,
        )
        _write(artifacts / filename, text)
        versions[doc_type] = digest

    add(
        "discussion.md",
        doc_id="discussion",
        doc_type="discussion",
        author_role="orchestrator",
        depends_on=[],
        body=DISCUSSION_BODY,
    )
    add(
        "proposal.md",
        doc_id="proposal",
        doc_type="proposal",
        author_role="pm",
        depends_on=["discussion"],
        body=PROPOSAL_BODY,
    )
    add(
        "requirement.md",
        doc_id="requirement",
        doc_type="requirement",
        author_role="pm",
        depends_on=["proposal", "discussion"],
        body=REQUIREMENT_BODY,
    )
    add(
        "spec.md",
        doc_id="spec",
        doc_type="spec",
        author_role="pm",
        depends_on=["requirement"],
        body=SPEC_BODY,
    )
    add(
        "design.md",
        doc_id="design",
        doc_type="design",
        author_role="architect",
        depends_on=["spec"],
        body=DESIGN_BODY,
    )
    add(
        "test.md",
        doc_id="test",
        doc_type="test",
        author_role="tester",
        depends_on=["spec"],
        body=TEST_BODY,
    )
    add(
        "task.md",
        doc_id="task",
        doc_type="task",
        author_role="planner",
        depends_on=["design", "test"],
        body=TASK_BODY,
    )
    add(
        "review/t1-1.md",
        doc_id="review-t1-1",
        doc_type="review",
        author_role="reviewer",
        depends_on=["task", "test"],
        body=REVIEW_BODY,
        extra_fm=["task_id: t1-1", "attempt: 1"],
    )

    ndjson_entries = [
        {
            "seq": 1,
            "ts": CREATED_AT,
            "task_id": "t1-1",
            "ticket_id": "t1-1-a1-N_code",
            "attempt": 1,
            "agent_role": "coder",
            "status": "SUCCESS",
            "files_modified": [{"path": "src/app.py", "change": "created"}],
            "reason": "design-section 1",
            "commit": COMMIT,
            "source": "code",
        },
        {
            "seq": 2,
            "ts": CREATED_AT,
            "task_id": "t1-1",
            "ticket_id": "t1-1-a2-N_fix",
            "attempt": 2,
            "agent_role": "fixer",
            "status": "FIXED",
            "files_modified": [{"path": "src/app.py", "change": "modified"}],
            "reason": "TC-01",
            "commit": COMMIT,
            "review_evidence": "artifacts/review/t1-1.md:1",
            "source": "code",
        },
    ]
    _write(
        artifacts / "changelog.ndjson",
        "\n".join(json.dumps(entry, ensure_ascii=False) for entry in ndjson_entries) + "\n",
    )
    _write(artifacts / "CHANGELOG.md", CHANGELOG_MD + "\n")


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


def _norm(value: str) -> str:
    return value.replace("\\", "/").lower()


def _findings_for(findings: list[dict[str, Any]], file_needle: str) -> list[dict[str, Any]]:
    needle = _norm(file_needle)
    matched = []
    for finding in findings:
        combined = " ".join(str(finding.get(key, "")) for key in ("file", "path", "message"))
        if needle in _norm(str(finding["file"])) or needle in _norm(combined):
            matched.append(finding)
    return matched


def _assert_finding(
    findings: list[dict[str, Any]],
    *,
    context: str,
    file_needle: str,
    rule_any: tuple[str, ...] | None = None,
) -> None:
    matched = _findings_for(findings, file_needle)
    if not matched:
        raise AssertionError(
            f"{context}: 期望针对 {file_needle!r} 的 finding，实际 findings={findings!r}"
        )
    if rule_any:
        normalized_rules = [finding["rule"].upper() for finding in matched]
        if not any(token.upper() in rule for token in rule_any for rule in normalized_rules):
            raise AssertionError(
                f"{context}: 期望 {file_needle!r} 的 rule 含 {rule_any}，"
                f"实际 rule={[f['rule'] for f in matched]!r}"
            )


def _assert_no_finding_for(
    findings: list[dict[str, Any]], *, context: str, file_needle: str
) -> None:
    matched = _findings_for(findings, file_needle)
    if matched:
        raise AssertionError(f"{context}: 不应针对 {file_needle!r} 报 finding，实际 {matched!r}")


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    snapshot: dict[str, tuple[Any, ...]] = {}
    root_stat = root.stat()
    snapshot["."] = ("dir", root_stat.st_mtime_ns)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        stat = path.stat()
        if path.is_dir():
            snapshot[rel] = ("dir", stat.st_mtime_ns)
        else:
            snapshot[rel] = ("file", path.read_bytes(), stat.st_mtime_ns)
    return snapshot


def _fresh(base: Path, cases_root: Path, name: str) -> Path:
    destination = cases_root / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(base, destination)
    return destination


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"夹具编辑失败：{path} 中找不到 {old!r}")
    _write(path, text.replace(old, new, 1))


def _refresh_version(path: Path) -> None:
    """Recompute the §8 content hash after a fixture mutation."""
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    if not lines or lines[0] != "---" or not any(line.startswith("version:") for line in lines):
        return
    without_version = [line for line in lines if not line.startswith("version:")]
    normalized = "\n".join(line.rstrip() for line in without_version)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    updated = [f"version: {digest}" if line.startswith("version:") else line for line in lines]
    _write(path, "\n".join(updated))


def _read_lines(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _write_changelog_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    _write(
        path,
        "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n",
    )


def _mutate(
    *,
    base: Path,
    cases_root: Path,
    name: str,
    rel: str,
    edit: Callable[[Path], None],
    expect_file: str | None,
    rule_any: tuple[str, ...] | None = None,
    refresh: bool = True,
    expect_findings: bool = True,
) -> None:
    run_dir = _fresh(base, cases_root, name)
    target = run_dir / "artifacts" / rel
    edit(target)
    if refresh and target.suffix.lower() == ".md":
        _refresh_version(target)
    before = _snapshot(run_dir)
    findings = _validate_findings(check_schema(run_dir), name)
    after = _snapshot(run_dir)
    if before != after:
        raise AssertionError(f"{name}: check_schema 修改了 run 目录（只读契约违约）")
    if expect_findings:
        if expect_file is None:
            if not findings:
                raise AssertionError(f"{name}: 期望 finding，实际为空")
        else:
            _assert_finding(findings, context=name, file_needle=expect_file, rule_any=rule_any)
    else:
        if findings:
            raise AssertionError(f"{name}: 期望无 finding，实际 {findings!r}")
    print(f"  ok {name}: findings={len(findings)}", flush=True)


def main() -> int:
    passed = 0
    failed: list[str] = []

    def record(name: str, func: Callable[[], None]) -> None:
        nonlocal passed
        try:
            func()
        except Exception as exc:  # noqa: BLE001 - one failing check must not abort the rest
            failed.append(name)
            print(f"FAIL #55 {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS #55 {name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="ticket55-verify-") as temp_name:
        temp_root = Path(temp_name)
        base = temp_root / "base_run"
        cases_root = temp_root / "cases"
        write_valid_fixture(base)

        def check_valid_fixture() -> None:
            run_dir = _fresh(base, cases_root, "valid")
            before = _snapshot(run_dir)
            first = _validate_findings(check_schema(run_dir), "valid#1")
            second = _validate_findings(check_schema(run_dir), "valid#2")
            after = _snapshot(run_dir)
            if before != after:
                raise AssertionError("合法夹具：check_schema 修改了 run 目录（只读违约）")
            if first != []:
                raise AssertionError(f"合法夹具应返回 []，实际 {first!r}")
            if first != second:
                raise AssertionError(f"重复调用不确定：{first!r} != {second!r}")

        record("valid-fixture-empty-and-deterministic", check_valid_fixture)

        def check_invalid_readonly_and_deterministic() -> None:
            run_dir = _fresh(base, cases_root, "invalid-readonly")
            _write(run_dir / "artifacts" / "notes.md", "# notes\n")
            before = _snapshot(run_dir)
            first = _validate_findings(check_schema(run_dir), "invalid#1")
            second = _validate_findings(check_schema(run_dir), "invalid#2")
            after = _snapshot(run_dir)
            if before != after:
                raise AssertionError("非法夹具：check_schema 修改了 run 目录（只读违约）")
            if not first:
                raise AssertionError("非法夹具应产生 finding，实际为 []")
            if first != second:
                raise AssertionError(f"重复调用不确定：{first!r} != {second!r}")
            _assert_finding(first, context="invalid-readonly", file_needle="notes.md")

        record("invalid-fixture-readonly-deterministic", check_invalid_readonly_and_deterministic)

        def check_whitelist_and_case() -> None:
            run_dir = _fresh(base, cases_root, "whitelist-extra-file")
            _write(run_dir / "artifacts" / "notes.md", "# notes\n")
            findings = _validate_findings(check_schema(run_dir), "extra-file")
            _assert_finding(findings, context="extra-file", file_needle="notes.md")

            run_dir = _fresh(base, cases_root, "whitelist-extra-dir")
            _write(run_dir / "artifacts" / "extra" / "foo.md", "# foo\n")
            findings = _validate_findings(check_schema(run_dir), "extra-dir")
            _assert_finding(findings, context="extra-dir", file_needle="extra")

            run_dir = _fresh(base, cases_root, "whitelist-review-extension")
            _write(run_dir / "artifacts" / "review" / "t1-1.txt", "bad\n")
            findings = _validate_findings(check_schema(run_dir), "review-extension")
            _assert_finding(findings, context="review-extension", file_needle="t1-1.txt")

            run_dir = _fresh(base, cases_root, "case-uppercase-artifact")
            task_text = (run_dir / "artifacts" / "task.md").read_text(encoding="utf-8")
            (run_dir / "artifacts" / "task.md").unlink()
            _write(run_dir / "artifacts" / "Task.md", task_text)
            findings = _validate_findings(check_schema(run_dir), "uppercase-artifact")
            _assert_finding(findings, context="uppercase-artifact", file_needle="task.md")

            run_dir = _fresh(base, cases_root, "case-uppercase-extension")
            ndjson_text = (run_dir / "artifacts" / "changelog.ndjson").read_text(encoding="utf-8")
            (run_dir / "artifacts" / "changelog.ndjson").unlink()
            _write(run_dir / "artifacts" / "changelog.NDJSON", ndjson_text)
            findings = _validate_findings(check_schema(run_dir), "uppercase-extension")
            _assert_finding(findings, context="uppercase-extension", file_needle="changelog.ndjson")

            run_dir = _fresh(base, cases_root, "case-uppercase-review-dir")
            review_text = (run_dir / "artifacts" / "review" / "t1-1.md").read_text(encoding="utf-8")
            shutil.rmtree(run_dir / "artifacts" / "review")
            _write(run_dir / "artifacts" / "REVIEW" / "t1-1.md", review_text)
            findings = _validate_findings(check_schema(run_dir), "uppercase-review-dir")
            _assert_finding(findings, context="uppercase-review-dir", file_needle="review")

        record("whitelist-and-case-rules", check_whitelist_and_case)

        # --- Markdown frontmatter (spec §2 / §6 / §7) ---
        frontmatter_cases: list[
            tuple[str, str, Callable[[Path], None], str, tuple[str, ...] | None, bool]
        ] = [
            (
                "fm-missing-author-role",
                "proposal.md",
                lambda p: _edit(p, "author_role: pm\n", ""),
                "proposal.md",
                ("W1",),
                True,
            ),
            (
                "fm-missing-block",
                "proposal.md",
                lambda p: _write(
                    p,
                    re.sub(
                        r"\A---\n.*?\n---\n\n",
                        "",
                        p.read_text(encoding="utf-8"),
                        count=1,
                        flags=re.S,
                    ),
                ),
                "proposal.md",
                None,
                False,
            ),
            (
                "fm-type-enum",
                "proposal.md",
                lambda p: _edit(p, "type: proposal", "type: unknown"),
                "proposal.md",
                ("W2",),
                True,
            ),
            (
                "fm-doc-status-enum",
                "proposal.md",
                lambda p: _edit(p, "doc_status: frozen", "doc_status: in_review"),
                "proposal.md",
                ("W2",),
                True,
            ),
            (
                "fm-author-role-enum",
                "proposal.md",
                lambda p: _edit(p, "author_role: pm", "author_role: wizard"),
                "proposal.md",
                ("W2",),
                True,
            ),
            (
                "fm-unknown-key",
                "proposal.md",
                lambda p: _edit(
                    p,
                    f"created_at: {CREATED_AT}\n---",
                    f"created_at: {CREATED_AT}\nowner: pm\n---",
                ),
                "proposal.md",
                ("W3",),
                True,
            ),
            (
                "fm-version-format",
                "proposal.md",
                lambda p: _write(
                    p,
                    re.sub(
                        r"(?m)^version: .*$",
                        "version: XYZ12345",
                        p.read_text(encoding="utf-8"),
                        count=1,
                    ),
                ),
                "proposal.md",
                None,
                False,
            ),
            (
                "fm-depends-on-format",
                "proposal.md",
                lambda p: _write(
                    p,
                    re.sub(
                        r"(?m)^depends_on: .*$",
                        "depends_on: [Discussion@aaaaaaaa]",
                        p.read_text(encoding="utf-8"),
                        count=1,
                    ),
                ),
                "proposal.md",
                None,
                True,
            ),
        ]
        for name, rel, edit, expect_file, rule_any, refresh in frontmatter_cases:

            def make_check(
                name: str = name,
                rel: str = rel,
                edit: Callable[[Path], None] = edit,
                expect_file: str = expect_file,
                rule_any: tuple[str, ...] | None = rule_any,
                refresh: bool = refresh,
            ) -> Callable[[], None]:
                return lambda: _mutate(
                    base=base,
                    cases_root=cases_root,
                    name=name,
                    rel=rel,
                    edit=edit,
                    expect_file=expect_file,
                    rule_any=rule_any,
                    refresh=refresh,
                )

            record(name, make_check())

        # --- Fixed sections per file type ---
        section_cases: list[
            tuple[str, str, Callable[[Path], None], str, tuple[str, ...] | None]
        ] = [
            (
                "proposal-missing-roi",
                "proposal.md",
                lambda p: _edit(p, "## ROI\n", ""),
                "proposal.md",
                ("W1",),
            ),
            (
                "requirement-missing-out-of-scope",
                "requirement.md",
                lambda p: _edit(p, "## Out of Scope\n", ""),
                "requirement.md",
                ("W1",),
            ),
            (
                "spec-missing-state-machine",
                "spec.md",
                lambda p: _edit(p, "## 2. 业务状态机与规则\n", ""),
                "spec.md",
                ("W1",),
            ),
            (
                "design-missing-section",
                "design.md",
                lambda p: _edit(p, "## 2. 模块划分与依赖\n", ""),
                "design.md",
                ("W1",),
            ),
            (
                "design-unnumbered-heading",
                "design.md",
                lambda p: _edit(p, "## 2. 模块划分与依赖", "## 模块划分与依赖"),
                "design.md",
                None,
            ),
            (
                "review-missing-rubric",
                "review/t1-1.md",
                lambda p: _edit(p, "## Rubric\n", ""),
                "review/t1-1.md",
                ("W1",),
            ),
            (
                "review-invalid-verdict",
                "review/t1-1.md",
                lambda p: _edit(p, "## 结论\n\nPASSED", "## 结论\n\nMAYBE"),
                "review/t1-1.md",
                ("W2",),
            ),
            (
                "review-missing-task-id",
                "review/t1-1.md",
                lambda p: _edit(p, "task_id: t1-1\n", ""),
                "review/t1-1.md",
                ("W1",),
            ),
            (
                "review-attempt-zero",
                "review/t1-1.md",
                lambda p: _edit(p, "attempt: 1", "attempt: 0"),
                "review/t1-1.md",
                ("W1", "W2"),
            ),
            (
                "test-no-tc-blocks",
                "test.md",
                lambda p: _write(
                    p,
                    re.sub(
                        r"(?m)^### TC-.*$\n?",
                        "",
                        p.read_text(encoding="utf-8"),
                    ),
                ),
                "test.md",
                None,
            ),
            (
                "test-missing-field",
                "test.md",
                lambda p: _edit(p, "expected: 返回空列表\n", ""),
                "test.md",
                ("W1",),
            ),
            (
                "test-empty-field",
                "test.md",
                lambda p: _edit(p, "input: check_schema(run_dir)", "input:"),
                "test.md",
                None,
            ),
        ]
        for name, rel, edit, expect_file, rule_any in section_cases:

            def make_section_check(
                name: str = name,
                rel: str = rel,
                edit: Callable[[Path], None] = edit,
                expect_file: str = expect_file,
                rule_any: tuple[str, ...] | None = rule_any,
            ) -> Callable[[], None]:
                return lambda: _mutate(
                    base=base,
                    cases_root=cases_root,
                    name=name,
                    rel=rel,
                    edit=edit,
                    expect_file=expect_file,
                    rule_any=rule_any,
                )

            record(name, make_section_check())

        def check_review_not_confirmed_accepted() -> None:
            run_dir = _fresh(base, cases_root, "review-not-confirmed-valid")
            target = run_dir / "artifacts" / "review" / "t1-1.md"
            _edit(target, "doc_status: frozen", "doc_status: draft")
            _edit(target, "## 结论\n\nPASSED", "## 结论\n\nNOT_CONFIRMED")
            _refresh_version(target)
            before = _snapshot(run_dir)
            findings = _validate_findings(check_schema(run_dir), "not-confirmed")
            after = _snapshot(run_dir)
            if before != after:
                raise AssertionError("review NOT_CONFIRMED：check_schema 修改了 run 目录")
            if findings:
                raise AssertionError(f"review NOT_CONFIRMED 合法夹具应无 finding：{findings!r}")

        record("review-not-confirmed-accepted", check_review_not_confirmed_accepted)

        # --- discussion.md structure ---
        discussion_cases = [
            (
                "discussion-missing-claim",
                lambda p: _edit(p, "claim: 按最小闭环推进\n", ""),
                ("W1",),
            ),
            (
                "discussion-missing-risk",
                lambda p: _edit(p, "risk:\n", ""),
                ("W1",),
            ),
            (
                "discussion-missing-response-to",
                lambda p: _edit(p, "response_to: null\n", ""),
                ("W1",),
            ),
            (
                "discussion-missing-stop",
                lambda p: _edit(p, "stop: true\n", ""),
                ("W1",),
            ),
            (
                "discussion-invalid-stop",
                lambda p: _edit(p, "stop: true", "stop: maybe"),
                None,
            ),
            (
                "discussion-empty-evidence",
                lambda p: _edit(
                    p,
                    "evidence:\n- ref: docs/spec-doc-contracts.md#3.8\n  quote: 每轮一个 R\n",
                    "evidence:\n",
                ),
                None,
            ),
            (
                "discussion-evidence-missing-quote",
                lambda p: _edit(p, "  quote: 每轮一个 R\n", ""),
                None,
            ),
            (
                "discussion-malformed-speech-id",
                lambda p: _edit(p, "### pm-R1", "### pm_R1"),
                None,
            ),
            (
                "discussion-missing-round-heading",
                lambda p: _edit(p, "## R1\n", ""),
                None,
            ),
            (
                "discussion-malformed-round-heading",
                lambda p: _edit(p, "## R1", "## Round 1"),
                None,
            ),
        ]
        for name, edit, rule_any in discussion_cases:

            def make_discussion_check(
                name: str = name,
                edit: Callable[[Path], None] = edit,
                rule_any: tuple[str, ...] | None = rule_any,
            ) -> Callable[[], None]:
                return lambda: _mutate(
                    base=base,
                    cases_root=cases_root,
                    name=name,
                    rel="discussion.md",
                    edit=edit,
                    expect_file="discussion.md",
                    rule_any=rule_any,
                )

            record(name, make_discussion_check())

        # --- task.md line metadata ---
        task_cases: list[tuple[str, Callable[[Path], None], tuple[str, ...] | None]] = [
            (
                "task-malformed-line",
                lambda p: _write(
                    p,
                    re.sub(
                        r"(?m)^- \[ \].*$",
                        "- [ ] t1-1 实现最小流程",
                        p.read_text(encoding="utf-8"),
                        count=1,
                    ),
                ),
                None,
            ),
            (
                "task-unknown-metadata-key",
                lambda p: _edit(p, "scope: app -->", "scope: app; owner: me -->"),
                ("W3",),
            ),
            (
                "task-missing-required-metadata",
                lambda p: _edit(p, "; allowed-files: src/app.py", ""),
                ("W1",),
            ),
            (
                "task-malformed-metadata-chunk",
                lambda p: _edit(p, "kind: coding", "kind coding"),
                None,
            ),
            (
                "task-invalid-kind",
                lambda p: _edit(p, "kind: coding", "kind: docs"),
                ("W2",),
            ),
            (
                "task-invalid-playbook",
                lambda p: _edit(p, "scope: app -->", "scope: app; playbook: coding.v2 -->"),
                ("W2",),
            ),
            (
                "task-empty-allowed-files",
                lambda p: _edit(p, "allowed-files: src/app.py", "allowed-files: "),
                None,
            ),
            (
                "task-duplicate-ids",
                lambda p: _write(
                    p,
                    p.read_text(encoding="utf-8")
                    + "\n- [ ] t1-1 重复 <!-- id: t1-1; kind: coding; deps: -; "
                    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
                    "retry-limit: 3; scope: app -->",
                ),
                None,
            ),
            (
                "task-retry-limit-zero",
                lambda p: _edit(p, "retry-limit: 3", "retry-limit: 0"),
                None,
            ),
            (
                "task-retry-limit-non-numeric",
                lambda p: _edit(p, "retry-limit: 3", "retry-limit: abc"),
                None,
            ),
            (
                "task-malformed-phase-heading",
                lambda p: _edit(p, "## Phase 1", "## Phase"),
                None,
            ),
        ]
        for name, edit, rule_any in task_cases:

            def make_task_check(
                name: str = name,
                edit: Callable[[Path], None] = edit,
                rule_any: tuple[str, ...] | None = rule_any,
            ) -> Callable[[], None]:
                return lambda: _mutate(
                    base=base,
                    cases_root=cases_root,
                    name=name,
                    rel="task.md",
                    edit=edit,
                    expect_file="task.md",
                    rule_any=rule_any,
                )

            record(name, make_task_check())

        # --- changelog.ndjson ---
        def make_changelog_check(
            name: str,
            mutate_entries: Callable[[list[dict[str, Any]]], None],
            *,
            rule_any: tuple[str, ...] | None = None,
            malformed_line: str | None = None,
        ) -> Callable[[], None]:
            def check() -> None:
                run_dir = _fresh(base, cases_root, name)
                path = run_dir / "artifacts" / "changelog.ndjson"
                if malformed_line is not None:
                    text = path.read_text(encoding="utf-8")
                    _write(path, text + malformed_line)
                else:
                    entries = _read_lines(path)
                    mutate_entries(entries)
                    _write_changelog_entries(path, entries)
                before = _snapshot(run_dir)
                findings = _validate_findings(check_schema(run_dir), name)
                after = _snapshot(run_dir)
                if before != after:
                    raise AssertionError(f"{name}: check_schema 修改了 run 目录")
                _assert_finding(
                    findings,
                    context=name,
                    file_needle="changelog.ndjson",
                    rule_any=rule_any,
                )

            return check

        record(
            "changelog-malformed-json",
            make_changelog_check(
                "changelog-malformed-json",
                lambda entries: None,
                malformed_line="{not valid json\n",
            ),
        )
        record(
            "changelog-non-object-line",
            make_changelog_check(
                "changelog-non-object-line",
                lambda entries: None,
                malformed_line="[1, 2, 3]\n",
            ),
        )
        record(
            "changelog-missing-required-key",
            make_changelog_check(
                "changelog-missing-required-key",
                lambda entries: entries[0].pop("reason"),
                rule_any=("W1",),
            ),
        )
        record(
            "changelog-unknown-key",
            make_changelog_check(
                "changelog-unknown-key",
                lambda entries: entries[0].__setitem__("owner", "pm"),
                rule_any=("W3",),
            ),
        )
        record(
            "changelog-invalid-status",
            make_changelog_check(
                "changelog-invalid-status",
                lambda entries: entries[0].__setitem__("status", "DONE"),
                rule_any=("W2",),
            ),
        )
        record(
            "changelog-invalid-source",
            make_changelog_check(
                "changelog-invalid-source",
                lambda entries: entries[0].__setitem__("source", "model"),
                rule_any=("W2",),
            ),
        )
        record(
            "changelog-invalid-agent-role",
            make_changelog_check(
                "changelog-invalid-agent-role",
                lambda entries: entries[0].__setitem__("agent_role", "planner-x"),
                rule_any=("W2",),
            ),
        )
        record(
            "changelog-invalid-change",
            make_changelog_check(
                "changelog-invalid-change",
                lambda entries: entries[0]["files_modified"][0].__setitem__("change", "renamed"),
                rule_any=("W2",),
            ),
        )
        record(
            "changelog-seq-gap",
            make_changelog_check(
                "changelog-seq-gap",
                lambda entries: entries[1].__setitem__("seq", 3),
            ),
        )
        record(
            "changelog-seq-start-zero",
            make_changelog_check(
                "changelog-seq-start-zero",
                lambda entries: (
                    entries[0].__setitem__("seq", 0),
                    entries[1].__setitem__("seq", 1),
                ),
            ),
        )
        record(
            "changelog-seq-duplicate",
            make_changelog_check(
                "changelog-seq-duplicate",
                lambda entries: entries[1].__setitem__("seq", 1),
            ),
        )

        # --- missing / invalid run_dir inputs ---
        def check_missing_run_dir() -> None:
            missing = temp_root / "does-not-exist-55"
            try:
                result = check_schema(missing)
            except (FileNotFoundError, ValueError, OSError):
                return
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"缺失 run_dir 抛出了非预期异常 {type(exc).__name__}: {exc}"
                ) from exc
            findings = _validate_findings(result, "missing-run-dir")
            if not findings:
                raise AssertionError("缺失 run_dir 既未抛干净异常也未返回 finding")

        record("missing-run-dir-clean-handling", check_missing_run_dir)

        def check_empty_run_dir() -> None:
            empty = temp_root / "empty-run-55"
            empty.mkdir()
            try:
                result = check_schema(empty)
            except (FileNotFoundError, ValueError, OSError):
                return
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"缺失 artifacts 抛出了非预期异常 {type(exc).__name__}: {exc}"
                ) from exc
            findings = _validate_findings(result, "empty-run-dir")
            if not findings:
                raise AssertionError("缺失 artifacts 目录应产生 finding 或干净异常，实际为 []")

        record("missing-artifacts-dir-handling", check_empty_run_dir)

        def check_artifacts_is_file() -> None:
            not_dir = temp_root / "artifacts-is-file-55"
            not_dir.mkdir()
            _write(not_dir / "artifacts", "not a directory\n")
            try:
                result = check_schema(not_dir)
            except (FileNotFoundError, ValueError, OSError, NotADirectoryError):
                return
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"artifacts 为文件时抛出非预期异常 {type(exc).__name__}: {exc}"
                ) from exc
            findings = _validate_findings(result, "artifacts-is-file")
            if not findings:
                raise AssertionError("artifacts 为文件时应产生 finding 或干净异常，实际为 []")

        record("artifacts-path-is-file-clean-handling", check_artifacts_is_file)

    if failed:
        print(
            f"FAIL #55 {len(failed)} 项检查失败，{passed} 项通过：{', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    print(f"PASS #55 全部 {passed} 项检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
