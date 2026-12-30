from __future__ import annotations

import re
from typing import Any

DOC_TYPES = frozenset("proposal requirement spec design task test review discussion".split())
DOC_STATUSES = frozenset("draft approved frozen".split())
AUTHOR_ROLES = frozenset("pm architect planner tester reviewer orchestrator".split())
TASK_KINDS = frozenset(("coding", "test-code"))
PLAYBOOKS = frozenset(("coding.v1", "test-code.v1"))
AGENT_ROLES = frozenset("coder fixer reviewer orchestrator".split())
CHANGELOG_STATUSES = frozenset("SUCCESS FAILED FIXED ROLLBACK HUMAN_ACCEPT".split())
CHANGELOG_CHANGES = frozenset("created modified deleted".split())
CHANGE_TYPES = frozenset("feature improvement fix removal".split())
BASE_FM = tuple("doc_id type doc_status version depends_on author_role created_at".split())
REVIEW_FM = ("task_id", "attempt")
TASK_KEYS = frozenset(
    (
        "id kind deps design-section test-cases allowed-files retry-limit scope playbook "
        "change-type"
    ).split()
)
TASK_REQUIRED = tuple("id kind deps design-section test-cases allowed-files".split())
TC_REQUIRED = tuple("requirement preconditions input expected deploy_cmd probe_cmd".split())
TC_FIELDS = frozenset(TC_REQUIRED)
CHANGELOG_REQUIRED = tuple(
    "seq ts task_id ticket_id attempt agent_role status files_modified reason commit source".split()
)
CHANGELOG_ALLOWED = frozenset(
    (*CHANGELOG_REQUIRED, "review_evidence", "human_accept", "title", "change_type")
)
REPORT_VERSION = "se.evaluation.report.v1"
ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
VERSION_RE = re.compile(r"^[0-9a-f]{8}$")
DEP_RE = re.compile(r"^[a-z][a-z0-9-]*@[0-9a-f]{8}$")
TASK_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*$")
TC_ID_RE = re.compile(r"^TC-[A-Za-z0-9]+(-[A-Za-z0-9]+)*$")
SPEECH_RE = re.compile(r"^([a-z][a-z0-9-]*)-R(\d+)$")
ROUND_RE = re.compile(r"^##\s+R(\d+)\s*$")
TASK_LINE_RE = re.compile(r"^\s*-\s*\[([ xX])\]\s+(\S+)\s+.*?<!--(.*?)-->\s*$")
# Unlike the legacy checker regex, this capture keeps the human title separate
# from the machine metadata.  It is deliberately narrower: title is mandatory.
TASK_ITEM_RE = re.compile(
    r"^\s*-\s*\[(?P<box>[ xX])\]\s+(?P<id>\S+)\s+(?P<title>.+?)\s*<!--(?P<meta>.*?)-->\s*$"
)
DOC_SECTIONS = {
    "proposal": ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"),
    "requirement": ("## 背景与目标", "## 核心用户故事", "## Out of Scope", "## 验收标准"),
    "spec": ("## 1. 接口定义", "## 2. 业务状态机与规则", "## 3. 边界条件与错误码"),
    "design": ("## 1. 架构总览", "## 2. 模块划分与依赖", "## 3. 核心数据结构"),
    "review": ("## 结论", "## Rubric", "## 修复建议"),
}
DOC_ROLES = dict(
    pair.split(":")
    for pair in "proposal:pm requirement:pm spec:pm design:architect task:planner "
    "test:tester review:reviewer discussion:orchestrator".split()
)


def issue(file: str, rule: str, path: str, message: str) -> dict[str, Any]:
    return {"file": file, "rule": rule, "path": path, "message": message}


def split_frontmatter(text: str) -> tuple[list[str] | None, str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None, text
    for end in range(1, len(lines)):
        if lines[end].strip() == "---":
            return lines[1:end], "\n".join(lines[end + 1 :])
    return None, text


def parse_header(lines: list[str]) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    fields: dict[str, str] = {}
    errors: list[tuple[str, str, str]] = []
    for offset, raw in enumerate(lines, 2):
        if not raw.strip():
            continue
        if ":" not in raw:
            errors.append(("W1", f"frontmatter.line{offset}", f"not key:value: {raw!r}"))
            continue
        key, _, value = raw.partition(":")
        key, value = key.strip(), value.strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            errors.append(("W1", f"frontmatter.line{offset}", f"invalid key: {key!r}"))
            continue
        if key in fields:
            errors.append(("W3", f"frontmatter.{key}", f"duplicate key: {key}"))
        fields[key] = value
    return fields, errors


def parse_depends(raw: str) -> tuple[list[tuple[str, str]], list[str]]:
    value = raw.strip()
    if not (value.startswith("[") and value.endswith("]")):
        return [], ["depends_on must be a bracketed list"]
    items: list[tuple[str, str]] = []
    errors: list[str] = []
    for chunk in value[1:-1].split(","):
        ref = chunk.strip()
        if not ref:
            continue
        if not DEP_RE.fullmatch(ref):
            errors.append(f"invalid depends_on entry: {ref!r}")
            continue
        name, version = ref.split("@", 1)
        items.append((name, version))
    return items, errors


def headings(body: str) -> list[str]:
    return [line.strip() for line in body.splitlines() if line.startswith("## ")]


def section_text(body: str, heading: str) -> str | None:
    lines = body.splitlines()
    for idx, line in enumerate(lines):
        if line.strip() == heading:
            out: list[str] = []
            for after in lines[idx + 1 :]:
                if after.startswith("## ") or after.startswith("### "):
                    break
                out.append(after)
            return "\n".join(out)
    return None
