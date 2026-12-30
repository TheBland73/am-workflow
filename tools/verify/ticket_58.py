#!/usr/bin/env python3
"""#58 contracts-refs-artifacts 独立验证（D-098，仅标准库 + 公开 API）。

通过包根唯一公开入口 ``from se.contracts import check_refs`` 做黑盒验证，覆盖
``docs/spec-doc-contracts.md`` §1、§2、§3.1–§3.8、§6 W1–W4、§7 ``check-refs``、§8：

1. ``check_refs(run_dir) -> list[dict]``，每项含字符串键 ``file`` / ``rule`` / ``path`` /
   ``message``（file/rule/message 非空）；重复调用结果确定；只读（文件集合、字节、mtime 不变）；
   缺失 run/artifacts、损坏文件/JSON 干净处理（finding 或已知干净异常，不崩溃）。
2. ``depends_on``：目标存在；``@version`` 等于目标当前 frontmatter ``version``；无环
   （自环与多节点环）；缺失目标 / 版本不符 / 环在违规文件上产生 finding。
3. ``design-section``：编号在 ``design.md`` 中按「数字 token 精确相等」唯一命中
   （``1`` 不匹配 ``1.2``；重复编号算歧义），缺失 / 歧义产生 finding。
4. ``test-cases``：任务引用的每个 TC 在 ``test.md`` 有 ``### TC-<id>`` 块；每个 TC 块至少被
   一个任务项引用；未知引用 / 未引用 TC / 空值 / 空 test.md 干净处理。
5. ``task.md``：``deps`` 目标存在；``allowed-files`` 非空；``kind`` 与
   ``test-cases`` / ``allowed-files`` 组合合法（两种 kind 均需非空二者）。
   （任务 deps 环不在本票 acceptance / §7 ``check-refs`` 明文内，故不强制。）
6. ``review/<task-id>.md``：frontmatter ``task_id`` 属于任务项；文件名 stem 与 ``task_id``
   一致；review 与任务项一一对应（孤儿 / 失配 / 重复 / 缺失）；大写任务 ID ``T1.1`` 合法。
7. ``discussion.md``：``## open_questions`` 存在且恰好一次、位于最后一节；内容 ``无``
   表示无条目；否则每条五字段（question / positions / default_choice / recheck_trigger /
   rechecker）齐全且非空；多条合法条目可接受。
8. 回归烟测：合法夹具 ``check_schema`` 返回 ``[]``。
9. 完整合法 artifacts 夹具（7 份 Markdown 产物 + review + changelog）返回 ``[]``；
   changelog 的 task/commit 一致性属于 #59，本验证断言 #58 不因其内容报错。

在 ``src/se/contracts`` 尚未暴露 ``check_refs`` 时，导入阶段即失败并退出 1。
不访问网络，不写仓库文件，所有夹具建在系统临时目录。
"""

from __future__ import annotations

import json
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

CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"

DISCUSSION_VERSION = "11111111"
PROPOSAL_VERSION = "22222222"
REQUIREMENT_VERSION = "33333333"
SPEC_VERSION = "44444444"
DESIGN_VERSION = "55555555"
TEST_VERSION = "66666666"
TASK_VERSION = "77777777"
REVIEW_VERSION = "88888888"
REVIEW2_VERSION = "99999999"
REVIEW_DUP_VERSION = "aaaaaaaa"

PROPOSAL_BODY = """## Context

本 run 验证文档契约引用检查器。

## Proposed Solution

在 contracts 包内实现只读引用校验。

## ROI

一次检查覆盖全部产物引用。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的产物引用校验入口。

## 核心用户故事

### REQ-01

作为编排器，我希望在落盘前发现断链引用。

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

TEST_TC02_BODY = """### TC-02

requirement: REQ-01
preconditions: 临时目录
input: check_refs(run_dir) 带第二个用例
expected: 返回空列表
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)"
"""

TASK_BODY = (
    "## Phase 1\n\n"
    "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->\n"
)

TASK_LINE_PREFIX = "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; "

DISCUSSION_ROUND = """## R1

### pm-R1

claim: 按最小闭环推进
evidence:
- ref: docs/spec-doc-contracts.md#3.8
  quote: 每轮一个 R
risk:
response_to: null
stop: true"""

DISCUSSION_R2 = """## R2

### pm-R2

claim: 第二轮发言
evidence:
- ref: docs/spec-doc-contracts.md#3.8
  quote: 末节
risk:
response_to: null
stop: true"""

DISCUSSION_BODY = f"{DISCUSSION_ROUND}\n\n## open_questions\n\n无\n"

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

## [run-58]

### Added

- T1.1 @ abcdef123456 — src/app.py

### Changed

- 无

### Fixed

- 无

### Removed

- 无
"""

OPEN_FIELDS = ("question", "positions", "default_choice", "recheck_trigger", "rechecker")

OPEN_VALUES = {
    "question": "问题一",
    "positions": "pm：方案A；architect：方案B",
    "default_choice": "先按 pm 推进",
    "recheck_trigger": "进入 P-REQUIREMENT 前",
    "rechecker": "human",
}

OPEN_TWO_ENTRIES = """- question: 问题一
  positions: pm：方案A；architect：方案B
  default_choice: 先按 pm 推进
  recheck_trigger: 进入 P-REQUIREMENT 前
  rechecker: human
- question: 问题二
  positions: tester：先写用例
  default_choice: 先写用例
  recheck_trigger: 封存前
  rechecker: architect
"""


def _open_block(overrides: dict[str, str] | None = None, omit: tuple[str, ...] = ()) -> str:
    values = dict(OPEN_VALUES)
    if overrides is not None:
        values.update(overrides)
    lines: list[str] = []
    for index, field in enumerate(OPEN_FIELDS):
        if field in omit:
            continue
        if not lines:
            lines.append(f"- {field}: {values[field]}".rstrip())
        else:
            lines.append(f"  {field}: {values[field]}".rstrip())
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# fixture builders (all files under a temporary run directory)
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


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


def _write_review(
    run_dir: Path,
    *,
    filename: str,
    doc_id: str,
    version: str,
    task_id: str,
    attempt: int = 1,
) -> None:
    _write(
        run_dir / "artifacts" / "review" / filename,
        _render_document(
            doc_id=doc_id,
            doc_type="review",
            version=version,
            depends_on=[f"task@{TASK_VERSION}", f"test@{TEST_VERSION}"],
            author_role="reviewer",
            body=REVIEW_BODY,
            doc_status="approved",
            extra_fm=[f"task_id: {task_id}", f"attempt: {attempt}"],
        ),
    )


def write_full_fixture(run_dir: Path) -> None:
    """Full valid artifacts fixture: 7 markdown docs + review + changelog."""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    docs: list[tuple[str, str, str, str, list[str], str, str, list[str] | None]] = [
        (
            "discussion.md",
            "discussion",
            "discussion",
            DISCUSSION_VERSION,
            [],
            "orchestrator",
            DISCUSSION_BODY,
            None,
        ),
        (
            "proposal.md",
            "proposal",
            "proposal",
            PROPOSAL_VERSION,
            [f"discussion@{DISCUSSION_VERSION}"],
            "pm",
            PROPOSAL_BODY,
            None,
        ),
        (
            "requirement.md",
            "requirement",
            "requirement",
            REQUIREMENT_VERSION,
            [f"proposal@{PROPOSAL_VERSION}", f"discussion@{DISCUSSION_VERSION}"],
            "pm",
            REQUIREMENT_BODY,
            None,
        ),
        (
            "spec.md",
            "spec",
            "spec",
            SPEC_VERSION,
            [f"requirement@{REQUIREMENT_VERSION}"],
            "pm",
            SPEC_BODY,
            None,
        ),
        (
            "design.md",
            "design",
            "design",
            DESIGN_VERSION,
            [f"spec@{SPEC_VERSION}"],
            "architect",
            DESIGN_BODY,
            None,
        ),
        (
            "test.md",
            "test",
            "test",
            TEST_VERSION,
            [f"spec@{SPEC_VERSION}"],
            "tester",
            TEST_BODY,
            None,
        ),
        (
            "task.md",
            "task",
            "task",
            TASK_VERSION,
            [f"design@{DESIGN_VERSION}", f"test@{TEST_VERSION}"],
            "planner",
            TASK_BODY,
            None,
        ),
    ]
    for filename, doc_id, doc_type, version, depends, role, body, extra in docs:
        _write(
            artifacts / filename,
            _render_document(
                doc_id=doc_id,
                doc_type=doc_type,
                version=version,
                depends_on=depends,
                author_role=role,
                body=body,
                extra_fm=extra,
            ),
        )
    _write_review(
        run_dir,
        filename="T1.1.md",
        doc_id="review-t1-1",
        version=REVIEW_VERSION,
        task_id="T1.1",
        attempt=1,
    )
    _write(
        artifacts / "changelog.ndjson",
        json.dumps(CHANGELOG_ENTRY, ensure_ascii=False) + "\n",
    )
    _write(artifacts / "CHANGELOG.md", CHANGELOG_MD)


# === api import ===

try:
    from se.contracts import check_refs
except Exception as exc:  # noqa: BLE001 - import failure is the ticket red state
    print(
        f"FAIL #58 无法从包根导入 se.contracts.check_refs：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

try:
    from se.contracts import check_schema
except Exception as exc:  # noqa: BLE001 - regression smoke dependency
    print(
        f"FAIL #58 无法从包根导入 se.contracts.check_schema：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

REQUIRED_FINDING_KEYS = ("file", "rule", "path", "message")
CLEAN_EXCEPTIONS = (FileNotFoundError, NotADirectoryError, ValueError, OSError)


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


def _norm(value: Any) -> str:
    return str(value).replace("\\", "/").lower()


def _combined(finding: dict[str, Any]) -> str:
    return " ".join(str(finding.get(key, "")) for key in ("file", "path", "message"))


def _file_matches(finding: dict[str, Any], files: tuple[str, ...]) -> bool:
    file_value = _norm(finding["file"])
    return any(_norm(needle) in file_value for needle in files)


def _findings_for(
    findings: list[dict[str, Any]],
    *,
    files: tuple[str, ...] = (),
    texts: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for finding in findings:
        if files and not _file_matches(finding, files):
            continue
        if texts:
            combined = _norm(_combined(finding))
            if not any(_norm(text) in combined for text in texts):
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


def _assert_finding_any(
    findings: list[dict[str, Any]],
    context: str,
    predicate: Callable[[dict[str, Any]], bool],
    description: str,
) -> None:
    if not any(predicate(finding) for finding in findings):
        raise AssertionError(
            f"{context}: 期望存在 finding 满足 {description}，实际 findings={findings!r}"
        )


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


def _check_refs_stable(run_dir: Path, context: str) -> list[dict[str, Any]]:
    before = _snapshot(run_dir)
    first = _validate_findings(check_refs(run_dir), f"{context} (call 1)")
    middle = _snapshot(run_dir)
    second = _validate_findings(check_refs(run_dir), f"{context} (call 2)")
    after = _snapshot(run_dir)
    if before != middle or before != after:
        raise AssertionError(f"{context}: check_refs 修改了 run 目录（只读契约违约）")
    if first != second:
        raise AssertionError(f"{context}: 重复调用结果/顺序不确定：{first!r} != {second!r}")
    return first


def _clean_stable(
    run_dir: Path,
    context: str,
    *,
    require_finding_on_return: bool = False,
) -> list[dict[str, Any]] | None:
    """Accept a finding list (validated/deterministic/read-only) or known clean exception."""
    before = _snapshot(run_dir)
    outcomes: list[tuple[str, Any]] = []
    for call in (1, 2):
        try:
            result = check_refs(run_dir)
        except CLEAN_EXCEPTIONS as exc:
            outcomes.append(("exception", type(exc).__name__))
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"{context}: 抛出了非预期异常 {type(exc).__name__}: {exc}"
            ) from exc
        else:
            findings = _validate_findings(result, f"{context} (call {call})")
            if require_finding_on_return and not findings:
                raise AssertionError(f"{context}: 应以 finding 或已知干净异常处理，实际返回 []")
            outcomes.append(("list", findings))
    after = _snapshot(run_dir)
    if before != after:
        raise AssertionError(f"{context}: check_refs 修改了 run 目录（只读契约违约）")
    if outcomes[0] != outcomes[1]:
        raise AssertionError(f"{context}: 重复调用结果不确定：{outcomes[0]!r} != {outcomes[1]!r}")
    if outcomes[0][0] == "list":
        return outcomes[0][1]
    return None


def _clean_missing(
    path: Path,
    context: str,
    *,
    require_finding_on_return: bool = True,
) -> list[dict[str, Any]] | None:
    try:
        result = check_refs(path)
    except CLEAN_EXCEPTIONS:
        return None
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"{context}: 抛出了非预期异常 {type(exc).__name__}: {exc}") from exc
    findings = _validate_findings(result, context)
    if require_finding_on_return and not findings:
        raise AssertionError(f"{context}: 应以 finding 或已知干净异常处理，实际返回 []")
    return findings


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


def _append(path: Path, extra: str) -> None:
    _write(path, path.read_text(encoding="utf-8") + extra)


def _discussion_with_open(text: str) -> Callable[[Path], None]:
    def apply(run_dir: Path) -> None:
        path = run_dir / "artifacts" / "discussion.md"
        _edit(path, "## open_questions\n\n无", f"## open_questions\n\n{text}")

    return apply


def _add_second_task(run_dir: Path, kind: str = "coding", design: str = "1") -> None:
    _write(
        run_dir / "artifacts" / "task.md",
        (run_dir / "artifacts" / "task.md").read_text(encoding="utf-8").rstrip("\n")
        + "\n\n## Phase 2\n\n"
        + "- [ ] T1.2 实现第二步 <!-- id: T1.2; kind: "
        + kind
        + f"; deps: T1.1; design-section: {design}; test-cases: TC-01; "
        + "allowed-files: tests/test_app.py -->\n",
    )


def _check_schema_clean(run_dir: Path, context: str) -> list[dict[str, Any]]:
    before = _snapshot(run_dir)
    first = _validate_findings(check_schema(run_dir), f"{context} (call 1)")
    second = _validate_findings(check_schema(run_dir), f"{context} (call 2)")
    if before != _snapshot(run_dir):
        raise AssertionError(f"{context}: check_schema 修改了 run 目录")
    if first != second:
        raise AssertionError(f"{context}: check_schema 重复调用结果不确定")
    return first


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
            print(f"FAIL #58 {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS #58 {name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="ticket58-verify-") as temp_name:
        temp_root = Path(temp_name)
        cases_root = temp_root / "cases"
        base = temp_root / "base_full"
        write_full_fixture(base)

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
                raise AssertionError(f"{name}: 期望产生 finding，实际为 []")
            _assert_finding(findings, name, files=files, texts=texts)
            return findings

        def valid_case(name: str, edit: Callable[[Path], None] | None = None) -> None:
            run_dir = _fresh(base, cases_root, name)
            if edit is not None:
                edit(run_dir)
            findings = _check_refs_stable(run_dir, name)
            if findings:
                raise AssertionError(f"{name}: 期望无 finding，实际 {findings!r}")

        # --- 1. valid full fixture: empty, deterministic, read-only --------
        def check_valid_full() -> None:
            before = _snapshot(base)
            findings = _check_refs_stable(base, "valid-full")
            if before != _snapshot(base):
                raise AssertionError("valid-full: check_refs 修改了 run 目录")
            if findings:
                raise AssertionError(f"合法完整夹具应返回 []，实际 {findings!r}")
            schema = _check_schema_clean(base, "valid-full-schema")
            if schema:
                raise AssertionError(f"合法完整夹具 check_schema 应返回 []，实际 {schema!r}")

        record("valid-full-fixture-empty-readonly-deterministic", check_valid_full)

        record(
            "design-section-exact-number-with-dotted-sibling-valid",
            lambda: valid_case("design-section-exact-number-with-dotted-sibling-valid"),
        )

        # --- 2. depends_on -------------------------------------------------
        record(
            "depends-on-version-mismatch-in-ref",
            lambda: mutate_case(
                "depends-on-version-mismatch-in-ref",
                lambda r: _edit(
                    r / "artifacts" / "proposal.md",
                    f"depends_on: [discussion@{DISCUSSION_VERSION}]",
                    "depends_on: [discussion@22222222]",
                ),
                files=("artifacts/proposal.md",),
            ),
        )

        def target_version_changed(run_dir: Path) -> None:
            _edit(
                run_dir / "artifacts" / "discussion.md",
                f"version: {DISCUSSION_VERSION}",
                "version: aaaaaaaa",
            )

        record(
            "depends-on-target-current-version-changed",
            lambda: mutate_case(
                "depends-on-target-current-version-changed",
                target_version_changed,
                files=("artifacts/proposal.md",),
            ),
        )

        def check_target_version_changed_both_dependents() -> None:
            run_dir = _fresh(base, cases_root, "depends-on-target-version-both-dependents")
            target_version_changed(run_dir)
            findings = _check_refs_stable(run_dir, "depends-on-target-version-both-dependents")
            _assert_finding(
                findings,
                "depends-on-target-version-both-dependents",
                files=("artifacts/proposal.md",),
            )
            _assert_finding(
                findings,
                "depends-on-target-version-both-dependents",
                files=("artifacts/requirement.md",),
            )

        record(
            "depends-on-target-version-all-dependents-flagged",
            check_target_version_changed_both_dependents,
        )

        record(
            "depends-on-missing-target-name",
            lambda: mutate_case(
                "depends-on-missing-target-name",
                lambda r: _edit(
                    r / "artifacts" / "proposal.md",
                    f"depends_on: [discussion@{DISCUSSION_VERSION}]",
                    "depends_on: [ghost@11111111]",
                ),
                files=("artifacts/proposal.md",),
            ),
        )

        record(
            "depends-on-target-file-missing",
            lambda: mutate_case(
                "depends-on-target-file-missing",
                lambda r: (r / "artifacts" / "design.md").unlink(),
                files=("artifacts/task.md",),
            ),
        )

        record(
            "depends-on-self-cycle",
            lambda: mutate_case(
                "depends-on-self-cycle",
                lambda r: _edit(
                    r / "artifacts" / "proposal.md",
                    f"depends_on: [discussion@{DISCUSSION_VERSION}]",
                    f"depends_on: [proposal@{PROPOSAL_VERSION}]",
                ),
                files=("artifacts/proposal.md",),
            ),
        )

        def multi_cycle(run_dir: Path) -> None:
            _edit(
                run_dir / "artifacts" / "discussion.md",
                "depends_on: []",
                f"depends_on: [proposal@{PROPOSAL_VERSION}]",
            )

        def check_multi_node_cycle() -> None:
            run_dir = _fresh(base, cases_root, "depends-on-multi-node-cycle")
            multi_cycle(run_dir)
            findings = _check_refs_stable(run_dir, "depends-on-multi-node-cycle")
            if not findings:
                raise AssertionError("depends-on-multi-node-cycle: 期望检测到环 finding")
            _assert_finding_any(
                findings,
                "depends-on-multi-node-cycle",
                lambda f: (
                    _file_matches(f, ("artifacts/proposal.md", "artifacts/discussion.md"))
                    or "cycle" in _norm(_combined(f))
                    or "环" in _combined(f)
                ),
                "file in {proposal.md, discussion.md} 或含 cycle/环",
            )

        record("depends-on-multi-node-cycle", check_multi_node_cycle)

        def check_malformed_depends_clean() -> None:
            run_dir = _fresh(base, cases_root, "depends-on-malformed-entry-clean")
            _edit(
                run_dir / "artifacts" / "proposal.md",
                f"depends_on: [discussion@{DISCUSSION_VERSION}]",
                "depends_on: [not-a-valid-ref]",
            )
            _clean_stable(run_dir, "depends-on-malformed-entry-clean")

            run_dir2 = _fresh(base, cases_root, "depends-on-non-list-clean")
            _edit(
                run_dir2 / "artifacts" / "proposal.md",
                f"depends_on: [discussion@{DISCUSSION_VERSION}]",
                "depends_on: discussion",
            )
            _clean_stable(run_dir2, "depends-on-non-list-clean")

        record("depends-on-malformed-refs-clean", check_malformed_depends_clean)

        # --- 3. design-section ---------------------------------------------
        record(
            "design-section-missing",
            lambda: mutate_case(
                "design-section-missing",
                lambda r: _edit(
                    r / "artifacts" / "task.md", "design-section: 1;", "design-section: 9;"
                ),
                files=("artifacts/task.md", "artifacts/design.md"),
            ),
        )

        record(
            "design-section-ambiguous-duplicate-number",
            lambda: mutate_case(
                "design-section-ambiguous-duplicate-number",
                lambda r: _append(
                    r / "artifacts" / "design.md",
                    "\n\n## 1. 重复架构总览\n\n重复编号用于验证歧义。\n",
                ),
                files=("artifacts/task.md", "artifacts/design.md"),
            ),
        )

        def check_design_section_multipart_valid() -> None:
            run_dir = _fresh(base, cases_root, "design-section-multipart-valid")
            _edit(run_dir / "artifacts" / "task.md", "design-section: 1;", "design-section: 1.2;")
            findings = _check_refs_stable(run_dir, "design-section-multipart-valid")
            if findings:
                raise AssertionError(f"design-section 1.2 应唯一命中，实际 {findings!r}")

        record("design-section-multipart-valid", check_design_section_multipart_valid)

        # --- 4. test-cases -------------------------------------------------
        record(
            "test-cases-unknown-referenced-id",
            lambda: mutate_case(
                "test-cases-unknown-referenced-id",
                lambda r: _edit(
                    r / "artifacts" / "task.md",
                    "test-cases: TC-01;",
                    "test-cases: TC-01,TC-99;",
                ),
                files=("artifacts/task.md", "artifacts/test.md"),
            ),
        )

        record(
            "test-cases-unreferenced-tc",
            lambda: mutate_case(
                "test-cases-unreferenced-tc",
                lambda r: _append(r / "artifacts" / "test.md", "\n" + TEST_TC02_BODY),
                files=("artifacts/test.md", "artifacts/task.md"),
            ),
        )

        def check_valid_multiple_tcs() -> None:
            run_dir = _fresh(base, cases_root, "test-cases-multiple-valid")
            _append(run_dir / "artifacts" / "test.md", "\n" + TEST_TC02_BODY)
            _edit(
                run_dir / "artifacts" / "task.md",
                "test-cases: TC-01;",
                "test-cases: TC-01,TC-02;",
            )
            findings = _check_refs_stable(run_dir, "test-cases-multiple-valid")
            if findings:
                raise AssertionError(f"多 TC 合法夹具应返回 []，实际 {findings!r}")
            schema = _check_schema_clean(run_dir, "test-cases-multiple-valid-schema")
            if schema:
                raise AssertionError(f"多 TC 合法夹具 check_schema 应返回 []，实际 {schema!r}")

        record("test-cases-multiple-valid", check_valid_multiple_tcs)

        record(
            "test-cases-empty-marker",
            lambda: mutate_case(
                "test-cases-empty-marker",
                lambda r: _edit(
                    r / "artifacts" / "task.md", "test-cases: TC-01;", "test-cases: -;"
                ),
                files=("artifacts/task.md",),
            ),
        )

        record(
            "test-cases-empty-value",
            lambda: mutate_case(
                "test-cases-empty-value",
                lambda r: _edit(r / "artifacts" / "task.md", "test-cases: TC-01;", "test-cases: ;"),
                files=("artifacts/task.md",),
            ),
        )

        record(
            "test-cases-key-missing",
            lambda: mutate_case(
                "test-cases-key-missing",
                lambda r: _edit(r / "artifacts" / "task.md", "test-cases: TC-01; ", ""),
                files=("artifacts/task.md",),
            ),
        )

        def check_empty_test_md() -> None:
            run_dir = _fresh(base, cases_root, "test-cases-empty-test-md")
            path = run_dir / "artifacts" / "test.md"
            text = path.read_text(encoding="utf-8")
            head = text.split("\n---\n", 1)[0] + "\n---\n"
            _write(path, head)
            findings = _clean_stable(run_dir, "test-cases-empty-test-md")
            if not findings:
                raise AssertionError("test-cases-empty-test-md: 期望 finding，实际 []")
            _assert_finding(
                findings,
                "test-cases-empty-test-md",
                files=("artifacts/task.md", "artifacts/test.md"),
            )

        record("test-cases-empty-test-md-clean-finding", check_empty_test_md)

        # --- 5. task.md metadata -------------------------------------------
        record(
            "task-deps-missing-target",
            lambda: mutate_case(
                "task-deps-missing-target",
                lambda r: _edit(r / "artifacts" / "task.md", "deps: -;", "deps: T9.9;"),
                files=("artifacts/task.md",),
            ),
        )

        record(
            "task-allowed-files-empty",
            lambda: mutate_case(
                "task-allowed-files-empty",
                lambda r: _edit(
                    r / "artifacts" / "task.md", "allowed-files: src/app.py;", "allowed-files: ;"
                ),
                files=("artifacts/task.md",),
            ),
        )

        record(
            "task-allowed-files-comma-only",
            lambda: mutate_case(
                "task-allowed-files-comma-only",
                lambda r: _edit(
                    r / "artifacts" / "task.md", "allowed-files: src/app.py;", "allowed-files: ,;"
                ),
                files=("artifacts/task.md",),
            ),
        )

        def coding_empty_allowed(run_dir: Path) -> None:
            _edit(
                run_dir / "artifacts" / "task.md", "allowed-files: src/app.py;", "allowed-files: ;"
            )

        record(
            "task-coding-empty-allowed-files",
            lambda: mutate_case(
                "task-coding-empty-allowed-files",
                coding_empty_allowed,
                files=("artifacts/task.md",),
            ),
        )

        def test_code_empty_allowed(run_dir: Path) -> None:
            path = run_dir / "artifacts" / "task.md"
            _edit(path, "kind: coding;", "kind: test-code;")
            _edit(path, "allowed-files: src/app.py;", "allowed-files: ;")

        record(
            "task-test-code-empty-allowed-files",
            lambda: mutate_case(
                "task-test-code-empty-allowed-files",
                test_code_empty_allowed,
                files=("artifacts/task.md",),
            ),
        )

        def test_code_empty_test_cases(run_dir: Path) -> None:
            path = run_dir / "artifacts" / "task.md"
            _edit(path, "kind: coding;", "kind: test-code;")
            _edit(path, "test-cases: TC-01;", "test-cases: -;")

        record(
            "task-test-code-empty-test-cases",
            lambda: mutate_case(
                "task-test-code-empty-test-cases",
                test_code_empty_test_cases,
                files=("artifacts/task.md",),
            ),
        )

        def check_valid_multi_task_testcode() -> None:
            run_dir = _fresh(base, cases_root, "task-multi-valid-testcode")
            _add_second_task(run_dir, kind="test-code", design="1.2")
            _write_review(
                run_dir,
                filename="T1.2.md",
                doc_id="review-t1-2",
                version=REVIEW2_VERSION,
                task_id="T1.2",
                attempt=1,
            )
            findings = _check_refs_stable(run_dir, "task-multi-valid-testcode")
            if findings:
                raise AssertionError(f"合法双任务/task-deps/1.2 夹具返回 finding：{findings!r}")
            schema = _check_schema_clean(run_dir, "task-multi-valid-testcode-schema")
            if schema:
                raise AssertionError(
                    f"合法双任务/task-deps/1.2 夹具 check_schema 返回 finding：{schema!r}"
                )

        record("task-multi-valid-testcode-deps-design12", check_valid_multi_task_testcode)

        def check_valid_single_testcode() -> None:
            run_dir = _fresh(base, cases_root, "task-single-testcode-valid")
            _edit(run_dir / "artifacts" / "task.md", "kind: coding;", "kind: test-code;")
            findings = _check_refs_stable(run_dir, "task-single-testcode-valid")
            if findings:
                raise AssertionError(f"test-code 合法夹具应返回 []，实际 {findings!r}")

        record("task-single-testcode-valid", check_valid_single_testcode)

        # --- 6. review/<task-id>.md ----------------------------------------
        record(
            "review-orphan-task-not-in-task-md",
            lambda: mutate_case(
                "review-orphan-task-not-in-task-md",
                lambda r: _write_review(
                    r,
                    filename="T9.9.md",
                    doc_id="review-t9-9",
                    version=REVIEW2_VERSION,
                    task_id="T9.9",
                    attempt=1,
                ),
                files=("artifacts/review/T9.9.md", "artifacts/task.md"),
            ),
        )

        def rename_review(run_dir: Path) -> None:
            old = run_dir / "artifacts" / "review" / "T1.1.md"
            new = run_dir / "artifacts" / "review" / "T1.2.md"
            _write(new, old.read_text(encoding="utf-8"))
            old.unlink()

        record(
            "review-filename-stem-mismatch",
            lambda: mutate_case(
                "review-filename-stem-mismatch",
                rename_review,
                files=("artifacts/review/T1.2.md", "artifacts/task.md"),
            ),
        )

        record(
            "review-frontmatter-task-id-mismatch",
            lambda: mutate_case(
                "review-frontmatter-task-id-mismatch",
                lambda r: _edit(
                    r / "artifacts" / "review" / "T1.1.md", "task_id: T1.1", "task_id: T9.9"
                ),
                files=("artifacts/review/T1.1.md", "artifacts/task.md"),
            ),
        )

        def check_missing_review_for_task() -> None:
            run_dir = _fresh(base, cases_root, "review-missing-for-task")
            _add_second_task(run_dir, kind="coding", design="1")
            findings = _check_refs_stable(run_dir, "review-missing-for-task")
            if not findings:
                raise AssertionError("review-missing-for-task: 期望 finding，实际 []")
            _assert_finding_any(
                findings,
                "review-missing-for-task",
                lambda f: (
                    _file_matches(f, ("artifacts/task.md", "artifacts/review/T1.2.md"))
                    or "t1.2" in _norm(_combined(f))
                ),
                "file task.md/review/T1.2.md 或文本含 t1.2",
            )

        record("review-missing-for-task", check_missing_review_for_task)

        def check_review_file_missing() -> None:
            run_dir = _fresh(base, cases_root, "review-file-missing")
            (run_dir / "artifacts" / "review" / "T1.1.md").unlink()
            findings = _check_refs_stable(run_dir, "review-file-missing")
            if not findings:
                raise AssertionError("review-file-missing: 期望 finding，实际 []")
            _assert_finding_any(
                findings,
                "review-file-missing",
                lambda f: (
                    _file_matches(f, ("artifacts/task.md", "artifacts/review/T1.1.md"))
                    or "t1.1" in _norm(_combined(f))
                ),
                "file task.md/review/T1.1.md 或文本含 t1.1",
            )

        record("review-file-missing", check_review_file_missing)

        record(
            "review-duplicate-for-same-task",
            lambda: mutate_case(
                "review-duplicate-for-same-task",
                lambda r: _write_review(
                    r,
                    filename="T1.1-dup.md",
                    doc_id="review-t1-1-dup",
                    version=REVIEW_DUP_VERSION,
                    task_id="T1.1",
                    attempt=2,
                ),
                files=(
                    "artifacts/review/T1.1-dup.md",
                    "artifacts/review/T1.1.md",
                    "artifacts/task.md",
                ),
            ),
        )

        # --- 7. discussion.md open_questions -------------------------------
        record(
            "discussion-multi-open-questions-valid",
            lambda: valid_case(
                "discussion-multi-open-questions-valid",
                _discussion_with_open(OPEN_TWO_ENTRIES.rstrip("\n")),
            ),
        )

        def remove_open_questions(run_dir: Path) -> None:
            path = run_dir / "artifacts" / "discussion.md"
            _edit(path, "\n\n## open_questions\n\n无\n", "\n")

        record(
            "discussion-missing-open-questions",
            lambda: mutate_case(
                "discussion-missing-open-questions",
                remove_open_questions,
                files=("artifacts/discussion.md",),
            ),
        )

        record(
            "discussion-duplicate-open-questions",
            lambda: mutate_case(
                "discussion-duplicate-open-questions",
                lambda r: _append(r / "artifacts" / "discussion.md", "\n## open_questions\n\n无\n"),
                files=("artifacts/discussion.md",),
            ),
        )

        record(
            "discussion-open-questions-not-last",
            lambda: mutate_case(
                "discussion-open-questions-not-last",
                lambda r: _append(r / "artifacts" / "discussion.md", f"\n\n{DISCUSSION_R2}\n"),
                files=("artifacts/discussion.md",),
            ),
        )

        def check_open_question_empty_fields() -> None:
            for field in OPEN_FIELDS:
                name = f"discussion-open-question-empty-{field}"
                run_dir = _fresh(base, cases_root, name)
                block = _open_block(overrides={field: ""})
                _discussion_with_open(block)(run_dir)
                findings = _check_refs_stable(run_dir, name)
                _assert_finding(findings, name, files=("artifacts/discussion.md",))

        record(
            "discussion-open-question-all-empty-fields-flagged", check_open_question_empty_fields
        )

        def check_open_question_missing_fields() -> None:
            for field in OPEN_FIELDS:
                name = f"discussion-open-question-missing-{field}"
                run_dir = _fresh(base, cases_root, name)
                block = _open_block(omit=(field,))
                _discussion_with_open(block)(run_dir)
                findings = _check_refs_stable(run_dir, name)
                _assert_finding(findings, name, files=("artifacts/discussion.md",))

        record(
            "discussion-open-question-all-missing-fields-flagged",
            check_open_question_missing_fields,
        )

        def check_empty_open_questions_section_clean() -> None:
            run_dir = _fresh(base, cases_root, "discussion-open-questions-empty-section")
            _edit(
                run_dir / "artifacts" / "discussion.md",
                "## open_questions\n\n无",
                "## open_questions\n\n",
            )
            _clean_stable(run_dir, "discussion-open-questions-empty-section")

        record(
            "discussion-open-questions-empty-section-clean",
            check_empty_open_questions_section_clean,
        )

        # --- 8. malformed / missing files & JSON ---------------------------
        def check_malformed_proposal_frontmatter() -> None:
            run_dir = _fresh(base, cases_root, "malformed-proposal-frontmatter")
            path = run_dir / "artifacts" / "proposal.md"
            text = path.read_text(encoding="utf-8")
            if "\n---\n" not in text:
                raise AssertionError("夹具缺少 frontmatter 结束行")
            _write(path, text.replace("\n---\n", "\n", 1))
            _clean_stable(run_dir, "malformed-proposal-frontmatter", require_finding_on_return=True)

        record("malformed-proposal-frontmatter-clean", check_malformed_proposal_frontmatter)

        def check_malformed_task_line() -> None:
            run_dir = _fresh(base, cases_root, "malformed-task-line")
            _edit(run_dir / "artifacts" / "task.md", "<!-- id:", "<! -- id:")
            _clean_stable(run_dir, "malformed-task-line", require_finding_on_return=True)

        record("malformed-task-line-clean", check_malformed_task_line)

        def check_binary_artifact() -> None:
            run_dir = _fresh(base, cases_root, "binary-proposal-artifact")
            _write_bytes(run_dir / "artifacts" / "proposal.md", b"\xff\xfe\x00bad")
            _clean_stable(run_dir, "binary-proposal-artifact", require_finding_on_return=True)

        record("malformed-binary-artifact-clean", check_binary_artifact)

        def check_malformed_changelog_json() -> None:
            run_dir = _fresh(base, cases_root, "malformed-changelog-json")
            _write(run_dir / "artifacts" / "changelog.ndjson", "{broken\n")
            _clean_stable(run_dir, "malformed-changelog-json")

        record("malformed-changelog-json-clean", check_malformed_changelog_json)

        def check_malformed_state_json() -> None:
            run_dir = _fresh(base, cases_root, "malformed-state-json")
            _write(run_dir / "state.json", "{broken\n")
            _write(run_dir / "targets" / "goal.json", "{broken\n")
            _clean_stable(run_dir, "malformed-state-json")

        record("malformed-state-json-clean", check_malformed_state_json)

        def check_changelog_ignored() -> None:
            run_dir = _fresh(base, cases_root, "changelog-ignored-unknown-refs")
            entry = dict(CHANGELOG_ENTRY)
            entry["task_id"] = "GHOST"
            entry["ticket_id"] = "GHOST-a9-N_x"
            entry["commit"] = "not-a-real-commit"
            _write(
                run_dir / "artifacts" / "changelog.ndjson",
                json.dumps(entry, ensure_ascii=False) + "\n",
            )
            findings = _check_refs_stable(run_dir, "changelog-ignored-unknown-refs")
            if findings:
                raise AssertionError(
                    f"changelog 一致性属于 #59，check_refs 不应报 finding：{findings!r}"
                )

        record("changelog-ignored-by-refs", check_changelog_ignored)

        def check_missing_paths() -> None:
            _clean_missing(temp_root / "missing-run-58", "missing-run-dir")
            empty = temp_root / "empty-run-58"
            empty.mkdir()
            _clean_missing(empty, "empty-run-no-artifacts")
            artifacts_file = temp_root / "artifacts-is-file-58"
            artifacts_file.mkdir()
            _write(artifacts_file / "artifacts", "not a directory\n")
            _clean_missing(artifacts_file, "artifacts-is-file")
            run_file = temp_root / "run-is-file-58"
            _write(run_file, "not a directory\n")
            _clean_missing(run_file, "run-dir-is-file")

        record("missing-and-path-is-file-clean", check_missing_paths)

        def check_missing_test_md() -> None:
            run_dir = _fresh(base, cases_root, "missing-test-md")
            (run_dir / "artifacts" / "test.md").unlink()
            findings = _check_refs_stable(run_dir, "missing-test-md")
            if not findings:
                raise AssertionError("missing-test-md: 期望 finding，实际 []")

        record("missing-test-md-finding", check_missing_test_md)

        # --- 9. check_schema regression smoke ------------------------------
        def check_schema_regression() -> None:
            findings = _check_schema_clean(base, "schema-valid")
            if findings:
                raise AssertionError(f"check_schema 对合法夹具应返回 []，实际 {findings!r}")
            bad = _fresh(base, cases_root, "schema-unknown-artifact")
            _write(bad / "artifacts" / "notes.md", "# notes\n")
            schema_bad = _validate_findings(check_schema(bad), "schema-unknown-artifact")
            _assert_finding(schema_bad, "schema-unknown-artifact", files=("notes.md",))

        record("check-schema-regression-smoke", check_schema_regression)

    if failed:
        print(
            f"FAIL #58 {len(failed)} 项检查失败，{passed} 项通过：{', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    print(f"PASS #58 全部 {passed} 项检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
