#!/usr/bin/env python3
"""#57 contracts-vocab 独立验证（D-098，仅标准库 + 公开 API）。

通过包根唯一公开入口 ``from se.contracts import check_vocab`` 做黑盒验证，覆盖
``docs/spec-doc-contracts.md`` §2、§3.5、§3.7、§3.9、§6 W2、§7 ``check-vocab``、§11.1：

1. ``check_vocab(run_dir) -> list[dict]``，每项含字符串键 ``file`` / ``rule`` / ``path`` /
   ``message``（file/rule/message 非空），重复调用结果顺序确定，且只读（文件集合、字节、
   mtime 不变）。
2. 封闭词表：Markdown frontmatter 的 ``type`` / ``doc_status`` / ``author_role``；
   ``task.md`` 行内 ``kind`` / ``playbook``；``review/<task-id>.md`` ``## 结论``
   （``PASSED`` / ``NOT_CONFIRMED``）；``changelog.ndjson`` 的 ``agent_role`` /
   ``status`` / ``source``（固定 ``code``）/ ``files_modified[].change``。
   全部合法枚举（含所有 type/author_role 成员）返回 ``[]``；非法值产生 finding。
3. 禁用词：``require`` / ``require.md``（文件名、frontmatter type/doc_id、正文独立 token）；
   文档状态 ``in_review`` / ``stale`` / ``archived``（doc_status 值与正文出现）；
   ``outbox`` 出现在产物路径（``artifacts/outbox/...``、``artifacts/foo-outbox.md``、
   run 根 ``outbox/...``）产生 finding。合法 ``requirement`` 词不误报。
4. 合法 artifacts-only run 与最小合法完整 run（artifacts + targets/goal.json +
   evaluations/eval-0001/{plan.json,evaluation.md,human-decisions/hd-0001.md}）均返回 ``[]``。
5. 回归：既有 ``check_schema`` 合法夹具返回 ``[]``，未知产物产生 finding。
6. 损坏/缺失文件与 JSON 干净处理（返回列表或已知干净异常），缺失 run 目录、run 目录
   或 ``artifacts`` 为文件均不产生非预期崩溃。

在 ``src/se/contracts`` 尚未暴露 ``check_vocab`` 时，导入阶段即失败并退出 1。
不访问网络，不写仓库 ``runs/`` 或任何受版本控制文件，所有夹具建在系统临时目录。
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

try:
    from se.contracts import check_vocab
except Exception as exc:  # noqa: BLE001 - import failure is the ticket red state
    print(
        f"FAIL #57 无法从包根导入 se.contracts.check_vocab：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

try:
    from se.contracts import check_schema
except Exception as exc:  # noqa: BLE001 - regression smoke dependency
    print(
        f"FAIL #57 无法从包根导入 se.contracts.check_schema：{type(exc).__name__}: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

REQUIRED_FINDING_KEYS = ("file", "rule", "path", "message")
CREATED_AT = "2026-12-20T00:00:00Z"
COMMIT = "abcdef1234567890abcdef1234567890abcdef12"

PROPOSAL_BODY = """## Context

本 run 验证文档契约词表检查器。

## Proposed Solution

在 contracts 包内实现只读词表校验。

## ROI

一次检查覆盖全部产物。

## 决策依据

按 spec 固定契约实现。"""

REQUIREMENT_BODY = """## 背景与目标

提供可复用的词表校验入口。

## 核心用户故事

### REQ-01

作为编排器，我希望在落盘前发现词表违约。

## Out of Scope

真实模型调用。

## 验收标准

### AC-01

check_vocab 对合法产物返回空列表。"""

SPEC_BODY = """## 1. 接口定义

接口 check_vocab(run_dir) -> list[dict]。

## 2. 业务状态机与规则

文档状态 draft -> approved -> frozen。

## 3. 边界条件与错误码

非法词表值返回 finding。"""

DESIGN_BODY = """## 1. 架构总览

contracts 包根暴露 check_vocab。

## 2. 模块划分与依赖

src/se/contracts/__init__.py 与 _internal。

## 3. 核心数据结构

finding 含 file/rule/path/message。"""

TEST_BODY = """### TC-01

requirement: REQ-01
preconditions: 临时目录
input: check_vocab(run_dir)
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

## [run-57]

### Added

- t1-1 @ abcdef123456 — src/app.py

### Changed

- （无）

### Fixed

- （无）

### Removed

- （无）"""

PLAN = {
    "schema_version": "se.evaluation.plan.v1",
    "plan_id": "evalplan-0001",
    "policy_version": "se-evaluation-policy-v1",
    "checklist_version": "se-evaluation-checks-v1",
    "template_version": "se.evaluation.report.v1",
    "max_revisions": 2,
    "seats": ["requirement", "feasibility", "delivery"],
    "severity_levels": ["blocking", "advisory"],
    "finding_kinds": ["fixable", "owner_decision"],
    "finding_statuses": ["open", "resolved", "withdrawn", "waived"],
    "seat_checks": {
        "requirement": [{"id": "requirement-01", "description": "需求与范围检查"}],
        "feasibility": [{"id": "feasibility-01", "description": "技术可行性与风险检查"}],
        "delivery": [{"id": "delivery-01", "description": "交付与验证检查"}],
    },
}

GOAL = {
    "schema_version": "se.evaluation.goal.v1",
    "goal_id": "goal-0001",
    "idea": "验证评价记录契约",
    "confirmed_goals": [{"id": "G-01", "statement": "目标一"}],
    "scope": {"in": ["评价记录契约"], "out": []},
    "constraints": [{"id": "CON-01", "statement": "约束一"}],
    "decision_criteria": [{"id": "DC-01", "statement": "可复核的验证步骤"}],
    "acceptance_expectations": [{"id": "AE-01", "statement": "非法输入产生 finding"}],
    "clarifications": [],
    "open_questions": [],
}

REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)
HD_HEADINGS = (
    "## 决定",
    "## 理由",
    "## 豁免的问题与接受的风险",
    "## 下游约束",
    "## 对应自动评价",
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, value: Any) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _render_document(
    *,
    doc_id: str,
    doc_type: str,
    doc_status: str,
    depends_on: list[str],
    author_role: str,
    body: str,
    extra_fm: list[str] | None = None,
) -> str:
    lines = [
        "---",
        f"doc_id: {doc_id}",
        f"type: {doc_type}",
        f"doc_status: {doc_status}",
        "version: 12345678",
        f"depends_on: [{', '.join(depends_on)}]",
        f"author_role: {author_role}",
        f"created_at: {CREATED_AT}",
        *(extra_fm or []),
        "---",
        "",
        *body.split("\n"),
    ]
    return "\n".join(lines)


def write_valid_artifacts(run_dir: Path) -> None:
    """Minimal script-valid artifact set covering all 8 types and all 6 author roles."""
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    docs = [
        ("discussion.md", "discussion", "discussion", "orchestrator", [], DISCUSSION_BODY, None),
        ("proposal.md", "proposal", "proposal", "pm", ["discussion@12345678"], PROPOSAL_BODY, None),
        (
            "requirement.md",
            "requirement",
            "requirement",
            "pm",
            ["proposal@12345678", "discussion@12345678"],
            REQUIREMENT_BODY,
            None,
        ),
        ("spec.md", "spec", "spec", "pm", ["requirement@12345678"], SPEC_BODY, None),
        ("design.md", "design", "design", "architect", ["spec@12345678"], DESIGN_BODY, None),
        ("test.md", "test", "test", "tester", ["spec@12345678"], TEST_BODY, None),
        (
            "task.md",
            "task",
            "task",
            "planner",
            ["design@12345678", "test@12345678"],
            TASK_BODY,
            None,
        ),
        (
            "review/t1-1.md",
            "review-t1-1",
            "review",
            "reviewer",
            ["task@12345678", "test@12345678"],
            REVIEW_BODY,
            ["task_id: t1-1", "attempt: 1"],
        ),
    ]
    for filename, doc_id, doc_type, role, deps, body, extra in docs:
        _write(
            artifacts / filename,
            _render_document(
                doc_id=doc_id,
                doc_type=doc_type,
                doc_status="frozen",
                depends_on=deps,
                author_role=role,
                body=body,
                extra_fm=extra,
            )
            + "\n",
        )
    entries = [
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
        "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n",
    )
    _write(artifacts / "CHANGELOG.md", CHANGELOG_MD + "\n")


def write_minimal_valid_full_run(run_dir: Path) -> None:
    """Valid artifacts + targets/goal.json + minimal valid evaluation dir."""
    write_valid_artifacts(run_dir)
    _write_json(run_dir / "targets" / "goal.json", GOAL)
    eval_dir = run_dir / "evaluations" / "eval-0001"
    _write_json(eval_dir / "plan.json", PLAN)
    sections = [
        f"{heading}\n\n第 {index} 节内容。" for index, heading in enumerate(REPORT_HEADINGS, 1)
    ]
    _write(
        eval_dir / "evaluation.md",
        "report_type: evaluation\n"
        "report_version: se.evaluation.report.v1\n"
        "evaluation_id: eval-0001\n\n"
        "# 多智能体评价报告\n\n" + "\n\n".join(sections) + "\n",
    )
    hd_sections = [
        f"{heading}\n\n第 {index} 节内容。" for index, heading in enumerate(HD_HEADINGS, 1)
    ]
    _write(
        eval_dir / "human-decisions" / "hd-0001.md",
        "# 人工决定报告\n\n" + "\n\n".join(hd_sections) + "\n",
    )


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


def _findings_for(findings: list[dict[str, Any]], needle: str) -> list[dict[str, Any]]:
    target = _norm(needle)
    matched = []
    for finding in findings:
        combined = " ".join(str(finding.get(key, "")) for key in ("file", "path", "message"))
        if target in _norm(combined):
            matched.append(finding)
    return matched


def _assert_finding(findings: list[dict[str, Any]], context: str, needle: str) -> None:
    if not _findings_for(findings, needle):
        raise AssertionError(f"{context}: 期望含 {needle!r} 的 finding，实际 {findings!r}")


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


def _append(path: Path, extra: str) -> None:
    _write(path, path.read_text(encoding="utf-8") + extra)


def _read_entries(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _write_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    _write(path, "\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n")


def _clean_call(func: Callable[[Path], Any], run_dir: Path, context: str) -> Any:
    """For malformed/missing inputs: accept list findings or a known clean exception."""
    try:
        result = func(run_dir)
    except (FileNotFoundError, NotADirectoryError, ValueError, OSError):
        return None
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"{context}: 抛出了非预期异常 {type(exc).__name__}: {exc}") from exc
    return _validate_findings(result, context)


def _vocab_stable(run_dir: Path, context: str) -> list[dict[str, Any]]:
    before = _snapshot(run_dir)
    first = _validate_findings(check_vocab(run_dir), f"{context} (call 1)")
    middle = _snapshot(run_dir)
    second = _validate_findings(check_vocab(run_dir), f"{context} (call 2)")
    after = _snapshot(run_dir)
    if before != middle or before != after:
        raise AssertionError(f"{context}: check_vocab 修改了 run 目录（只读契约违约）")
    if first != second:
        raise AssertionError(f"{context}: 重复调用结果/顺序不确定：{first!r} != {second!r}")
    return first


def main() -> int:
    passed = 0
    failed: list[str] = []

    def record(name: str, func: Callable[[], None]) -> None:
        nonlocal passed
        try:
            func()
        except Exception as exc:  # noqa: BLE001 - one failing check must not abort the rest
            failed.append(name)
            print(f"FAIL #57 {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS #57 {name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="ticket57-verify-") as temp_name:
        temp_root = Path(temp_name)
        cases_root = temp_root / "cases"
        base = temp_root / "base_artifacts"
        write_valid_artifacts(base)
        full = temp_root / "base_full"
        write_minimal_valid_full_run(full)

        def check_empty(name: str, edit: Callable[[Path], None]) -> None:
            run_dir = _fresh(base, cases_root, name)
            edit(run_dir)
            findings = _vocab_stable(run_dir, name)
            if findings:
                raise AssertionError(f"{name}: 期望无 finding，实际 {findings!r}")

        def check_finding(name: str, edit: Callable[[Path], None], needle: str) -> None:
            run_dir = _fresh(base, cases_root, name)
            edit(run_dir)
            findings = _vocab_stable(run_dir, name)
            _assert_finding(findings, name, needle)

        def md_edit(rel: str, old: str, new: str) -> Callable[[Path], None]:
            return lambda run_dir: _edit(run_dir / "artifacts" / rel, old, new)

        def changelog_edit(
            transform: Callable[[list[dict[str, Any]]], None],
        ) -> Callable[[Path], None]:
            def apply(run_dir: Path) -> None:
                path = run_dir / "artifacts" / "changelog.ndjson"
                entries = _read_entries(path)
                transform(entries)
                _write_entries(path, entries)

            return apply

        # --- 1. valid fixtures: empty, deterministic, read-only ------------
        def check_valid_artifacts_only() -> None:
            before = _snapshot(base)
            findings = _vocab_stable(base, "valid-artifacts-only")
            if before != _snapshot(base):
                raise AssertionError("valid-artifacts-only: check_vocab 修改了 run 目录")
            if findings:
                raise AssertionError(f"合法 artifacts-only 夹具应返回 []，实际 {findings!r}")

        record("valid-artifacts-only-empty-and-readonly", check_valid_artifacts_only)

        def check_valid_full_run() -> None:
            findings = _vocab_stable(full, "valid-full-run")
            if findings:
                raise AssertionError(f"合法最小完整 run 应返回 []，实际 {findings!r}")
            schema = _validate_findings(check_schema(full), "valid-full-schema")
            if schema:
                raise AssertionError(f"合法最小完整 run check_schema 应返回 []，实际 {schema!r}")

        record("valid-minimal-full-run-empty", check_valid_full_run)

        def check_valid_word_requirement() -> None:
            def edit(r: Path) -> None:
                _append(r / "artifacts" / "proposal.md", "\n\nrequirement word remains valid.\n")

            check_empty("valid-requirement-word-in-body", edit)

        record("valid-requirement-word-no-false-positive", check_valid_word_requirement)

        # --- 2. closed vocabularies: valid alternatives ---------------------
        record(
            "fm-doc-status-draft-valid",
            lambda: check_empty(
                "fm-doc-status-draft-valid",
                md_edit("proposal.md", "doc_status: frozen", "doc_status: draft"),
            ),
        )
        record(
            "fm-doc-status-approved-valid",
            lambda: check_empty(
                "fm-doc-status-approved-valid",
                md_edit("proposal.md", "doc_status: frozen", "doc_status: approved"),
            ),
        )

        def task_test_code_valid(run_dir: Path) -> None:
            path = run_dir / "artifacts" / "task.md"
            _edit(path, "kind: coding", "kind: test-code")
            _edit(path, "scope: app -->", "scope: app; playbook: test-code.v1 -->")

        record(
            "task-kind-test-code-playbook-valid",
            lambda: check_empty("task-kind-test-code-playbook-valid", task_test_code_valid),
        )

        record(
            "task-playbook-coding-valid",
            lambda: check_empty(
                "task-playbook-coding-valid",
                md_edit("task.md", "scope: app -->", "scope: app; playbook: coding.v1 -->"),
            ),
        )
        record(
            "review-not-confirmed-valid",
            lambda: check_empty(
                "review-not-confirmed-valid",
                md_edit("review/t1-1.md", "## 结论\n\nPASSED", "## 结论\n\nNOT_CONFIRMED"),
            ),
        )

        def valid_alt_changelog(run_dir: Path) -> None:
            entries = [
                {
                    "seq": 1,
                    "ts": CREATED_AT,
                    "task_id": "t1-1",
                    "ticket_id": "t1-1-a1-N_code",
                    "attempt": 1,
                    "agent_role": "coder",
                    "status": "FAILED",
                    "files_modified": [{"path": "src/a.py", "change": "deleted"}],
                    "reason": "TC-01",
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
                    "status": "ROLLBACK",
                    "files_modified": [{"path": "src/a.py", "change": "created"}],
                    "reason": "design-section 1",
                    "commit": COMMIT,
                    "source": "code",
                },
                {
                    "seq": 3,
                    "ts": CREATED_AT,
                    "task_id": "t1-1",
                    "ticket_id": "t1-1-a3-N_review",
                    "attempt": 3,
                    "agent_role": "reviewer",
                    "status": "HUMAN_ACCEPT",
                    "files_modified": [{"path": "src/a.py", "change": "modified"}],
                    "reason": "TC-01",
                    "commit": COMMIT,
                    "source": "code",
                },
                {
                    "seq": 4,
                    "ts": CREATED_AT,
                    "task_id": "t1-1",
                    "ticket_id": "t1-1-a4-N_orch",
                    "attempt": 4,
                    "agent_role": "orchestrator",
                    "status": "SUCCESS",
                    "files_modified": [],
                    "reason": "design-section 1",
                    "commit": COMMIT,
                    "source": "code",
                },
            ]
            _write_entries(run_dir / "artifacts" / "changelog.ndjson", entries)

        record(
            "changelog-all-valid-enums",
            lambda: check_empty("changelog-all-valid-enums", valid_alt_changelog),
        )

        # --- 3. closed vocabularies: invalid values -> findings -------------
        invalid_md_cases = [
            ("fm-type-unknown", "proposal.md", "type: proposal", "type: unknown"),
            ("fm-type-changelog", "proposal.md", "type: proposal", "type: changelog"),
            ("fm-type-uppercase", "proposal.md", "type: proposal", "type: Proposal"),
            (
                "fm-doc-status-in_review",
                "proposal.md",
                "doc_status: frozen",
                "doc_status: in_review",
            ),
            ("fm-doc-status-stale", "proposal.md", "doc_status: frozen", "doc_status: stale"),
            ("fm-doc-status-archived", "proposal.md", "doc_status: frozen", "doc_status: archived"),
            ("fm-doc-status-pending", "proposal.md", "doc_status: frozen", "doc_status: pending"),
            ("fm-author-role-coder", "proposal.md", "author_role: pm", "author_role: coder"),
            (
                "fm-author-role-evaluator",
                "proposal.md",
                "author_role: pm",
                "author_role: evaluator",
            ),
            ("fm-author-role-wizard", "proposal.md", "author_role: pm", "author_role: wizard"),
            ("task-kind-docs", "task.md", "kind: coding", "kind: docs"),
            ("task-kind-requirement", "task.md", "kind: coding", "kind: requirement"),
            ("review-verdict-maybe", "review/t1-1.md", "## 结论\n\nPASSED", "## 结论\n\nMAYBE"),
            (
                "review-verdict-lowercase",
                "review/t1-1.md",
                "## 结论\n\nPASSED",
                "## 结论\n\npassed",
            ),
        ]
        for name, rel, old, new in invalid_md_cases:
            record(
                name,
                (
                    lambda n=name, r=rel, o=old, v=new: check_finding(
                        n, md_edit(r, o, v), r.rsplit("/", 1)[-1]
                    )
                ),
            )

        record(
            "task-playbook-invalid",
            lambda: check_finding(
                "task-playbook-invalid",
                md_edit("task.md", "scope: app -->", "scope: app; playbook: coding.v2 -->"),
                "task.md",
            ),
        )

        changelog_invalid_cases: list[tuple[str, Callable[[list[dict[str, Any]]], None]]] = [
            (
                "changelog-agent-role-evaluator",
                lambda e: e[0].__setitem__("agent_role", "evaluator"),
            ),
            ("changelog-agent-role-unknown", lambda e: e[0].__setitem__("agent_role", "planner")),
            ("changelog-status-DONE", lambda e: e[0].__setitem__("status", "DONE")),
            ("changelog-status-lowercase", lambda e: e[0].__setitem__("status", "success")),
            ("changelog-source-model", lambda e: e[0].__setitem__("source", "model")),
            ("changelog-source-uppercase", lambda e: e[0].__setitem__("source", "Code")),
            (
                "changelog-change-renamed",
                lambda e: e[0]["files_modified"][0].__setitem__("change", "renamed"),
            ),
            (
                "changelog-change-added",
                lambda e: e[0]["files_modified"][0].__setitem__("change", "added"),
            ),
        ]
        for name, transform in changelog_invalid_cases:
            record(
                name,
                (
                    lambda n=name, t=transform: check_finding(
                        n, changelog_edit(t), "changelog.ndjson"
                    )
                ),
            )

        # --- 4. forbidden tokens -------------------------------------------
        def add_require_md(run_dir: Path) -> None:
            _write(
                run_dir / "artifacts" / "require.md",
                _render_document(
                    doc_id="require",
                    doc_type="requirement",
                    doc_status="frozen",
                    depends_on=[],
                    author_role="pm",
                    body=REQUIREMENT_BODY,
                )
                + "\n",
            )

        record(
            "forbidden-require-md-file",
            lambda: check_finding("forbidden-require-md-file", add_require_md, "require.md"),
        )
        record(
            "forbidden-frontmatter-type-require",
            lambda: check_finding(
                "forbidden-frontmatter-type-require",
                md_edit("requirement.md", "type: requirement", "type: require"),
                "requirement.md",
            ),
        )
        record(
            "forbidden-frontmatter-doc-id-require",
            lambda: check_finding(
                "forbidden-frontmatter-doc-id-require",
                md_edit("proposal.md", "doc_id: proposal", "doc_id: require"),
                "proposal.md",
            ),
        )
        record(
            "forbidden-content-require-token",
            lambda: check_finding(
                "forbidden-content-require-token",
                lambda r: _append(
                    r / "artifacts" / "proposal.md", "\n\nlegacy token: require is banned.\n"
                ),
                "proposal.md",
            ),
        )

        forbidden_content_cases = [
            (
                "forbidden-content-in_review",
                "proposal.md",
                "\n\nstate mention in_review in prose.\n",
            ),
            (
                "forbidden-content-stale",
                "discussion.md",
                "\n\nstatus note stale.\n",
            ),
            (
                "forbidden-content-archived",
                "requirement.md",
                "\n\narchived marker.\n",
            ),
        ]
        for name, rel, extra in forbidden_content_cases:
            record(
                name,
                (
                    lambda n=name, r=rel, x=extra: check_finding(
                        n, lambda run: _append(run / "artifacts" / r, x), r
                    )
                ),
            )

        def write_json_file(path: Path) -> Callable[[Path], None]:
            def apply(run_dir: Path) -> None:
                _write_json(run_dir / path, {"note": "unexpected"})

            return apply

        record(
            "forbidden-outbox-dir",
            lambda: check_finding(
                "forbidden-outbox-dir",
                write_json_file(Path("artifacts/outbox/result.json")),
                "outbox",
            ),
        )
        record(
            "forbidden-outbox-filename",
            lambda: check_finding(
                "forbidden-outbox-filename",
                write_json_file(Path("artifacts/foo-outbox.md")),
                "outbox",
            ),
        )
        record(
            "forbidden-outbox-run-root",
            lambda: check_finding(
                "forbidden-outbox-run-root", write_json_file(Path("outbox/result.json")), "outbox"
            ),
        )

        # --- 5. malformed / missing files & JSON clean handling -------------
        def malformed_cases() -> None:
            def check_malformed(name: str, edit: Callable[[Path], None]) -> None:
                run_dir = _fresh(base, cases_root, name)
                edit(run_dir)
                try:
                    result = check_vocab(run_dir)
                except Exception as exc:  # noqa: BLE001 - malformed content must not crash
                    raise AssertionError(
                        f"{name}: 损坏/缺失文件抛出了非预期异常 {type(exc).__name__}: {exc}"
                    ) from exc
                _validate_findings(result, name)

            def break_frontmatter(run_dir: Path) -> None:
                path = run_dir / "artifacts" / "proposal.md"
                text = path.read_text(encoding="utf-8")
                _write(path, text.replace("\n---\n", "\n", 1))

            cases: list[tuple[str, Callable[[Path], None]]] = [
                ("malformed-frontmatter", break_frontmatter),
                (
                    "malformed-ndjson-line",
                    lambda r: _append(r / "artifacts" / "changelog.ndjson", "{broken\n"),
                ),
                (
                    "ndjson-invalid-all",
                    lambda r: _write(r / "artifacts" / "changelog.ndjson", "{not json\n"),
                ),
                (
                    "ndjson-non-object",
                    lambda r: _write(r / "artifacts" / "changelog.ndjson", "[1, 2, 3]\n"),
                ),
                (
                    "binary-artifact",
                    lambda r: (r / "artifacts" / "proposal.md").write_bytes(b"\xff\xfe\x00bad"),
                ),
                ("missing-artifact-file", lambda r: (r / "artifacts" / "requirement.md").unlink()),
                (
                    "empty-artifacts-dir",
                    lambda r: [
                        shutil.rmtree(p) if p.is_dir() else p.unlink()
                        for p in list((r / "artifacts").iterdir())
                    ],
                ),
            ]
            for name, edit in cases:
                check_malformed(name, edit)

        record("malformed-and-missing-files-clean", malformed_cases)

        def check_missing_and_file_paths() -> None:
            missing = temp_root / "missing-run-57"
            result = _clean_call(check_vocab, missing, "missing-run-dir")
            if result is not None and not result:
                raise AssertionError("缺失 run_dir 返回空列表：既非干净异常也非 finding")

            empty = temp_root / "empty-run-57"
            empty.mkdir()
            _clean_call(check_vocab, empty, "empty-run-no-artifacts")

            not_dir = temp_root / "artifacts-is-file-57"
            not_dir.mkdir()
            _write(not_dir / "artifacts", "not a directory\n")
            _clean_call(check_vocab, not_dir, "artifacts-is-file")

            run_is_file = temp_root / "run-is-file-57"
            _write(run_is_file, "not a directory\n")
            _clean_call(check_vocab, run_is_file, "run-dir-is-file")

        record("missing-and-path-is-file-clean", check_missing_and_file_paths)

        # --- 6. regression smoke: existing check_schema still works --------
        def check_schema_regression() -> None:
            before = _snapshot(base)
            first = _validate_findings(check_schema(base), "schema-valid-1")
            second = _validate_findings(check_schema(base), "schema-valid-2")
            if before != _snapshot(base):
                raise AssertionError("check_schema 修改了 run 目录")
            if first or second:
                raise AssertionError(f"check_schema 对合法夹具应返回 []，实际 {first!r}")

            bad = _fresh(base, cases_root, "schema-unknown-artifact")
            _write(bad / "artifacts" / "notes.md", "# notes\n")
            findings = _validate_findings(check_schema(bad), "schema-unknown-artifact")
            _assert_finding(findings, "schema-unknown-artifact", "notes.md")

        record("check-schema-regression-smoke", check_schema_regression)

    if failed:
        print(
            f"FAIL #57 {len(failed)} 项检查失败，{passed} 项通过：{', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    print(f"PASS #57 全部 {passed} 项检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
