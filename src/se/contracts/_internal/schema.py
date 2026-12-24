from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

from ...probe._internal import (
    command_error,
    inline_python_code,
    parse_blocks,
    python_syntax_error,
)
from . import common as c
from .eval_schema import check_evaluation

_ARTIFACT_FILES = frozenset(
    "proposal.md requirement.md spec.md design.md task.md test.md discussion.md "
    "changelog.ndjson CHANGELOG.md".split()
)


def _read(path: Path, rel: str, result: list[dict[str, Any]]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        result.append(c.issue(rel, "W1", "file", f"cannot read: {exc}"))
        return None


def _frontmatter(rel: str, text: str, doc_type: str, result: list[dict[str, Any]]) -> str:
    extra = c.REVIEW_FM if doc_type == "review" else ()
    lines, body = c.split_frontmatter(text)
    if lines is None:
        result.append(c.issue(rel, "W1", "frontmatter", "missing/unterminated frontmatter"))
        return body
    fields, errors = c.parse_header(lines)
    for rule, path, message in errors:
        result.append(c.issue(rel, rule, path, message))
    for key in (*c.BASE_FM, *extra):
        if not fields.get(key):
            result.append(c.issue(rel, "W1", f"frontmatter.{key}", f"missing field: {key}"))
    for key in sorted(set(fields) - set(c.BASE_FM) - set(extra)):
        result.append(c.issue(rel, "W3", f"frontmatter.{key}", f"unknown field: {key}"))
    checks = (
        ("doc_id", lambda v: c.ID_RE.fullmatch(v) is not None, "invalid doc_id"),
        ("type", lambda v: v in c.DOC_TYPES and v == doc_type, "type enum/mismatch"),
        ("doc_status", lambda v: v in c.DOC_STATUSES, "doc_status enum"),
        (
            "author_role",
            lambda v: v in c.AUTHOR_ROLES and v == c.DOC_ROLES[doc_type],
            "author_role enum",
        ),
        ("version", lambda v: c.VERSION_RE.fullmatch(v) is not None, "invalid version format"),
    )
    for key, predicate, message in checks:
        value = fields.get(key)
        if value and not predicate(value):
            result.append(c.issue(rel, "W2", f"frontmatter.{key}", message))
    if fields.get("depends_on") is not None:
        _, dep_errors = c.parse_depends(fields["depends_on"])
        if dep_errors:
            result.append(c.issue(rel, "W2", "frontmatter.depends_on", "; ".join(dep_errors)))
    if doc_type == "review":
        task_id = fields.get("task_id")
        if task_id and not c.TASK_ID_RE.fullmatch(task_id):
            result.append(c.issue(rel, "W2", "frontmatter.task_id", "invalid task_id"))
        attempt = fields.get("attempt")
        if attempt:
            try:
                number = int(attempt)
            except ValueError:
                number = 0
            if number < 1:
                result.append(c.issue(rel, "W2", "frontmatter.attempt", "attempt must be >= 1"))
    return body


def _check_test(rel: str, body: str, result: list[dict[str, Any]]) -> None:
    blocks: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in body.splitlines():
        if line.startswith("### "):
            current = (line[4:].strip(), [])
            blocks.append(current)
        elif current is not None:
            current[1].append(line)
    if not blocks:
        result.append(c.issue(rel, "W1", "tc", "test.md contains no TC blocks"))
        return
    seen: set[str] = set()
    for tc_id, lines in blocks:
        base = f"tc.{tc_id}"
        if not c.TC_ID_RE.fullmatch(tc_id):
            result.append(c.issue(rel, "W2", base, f"invalid TC id: {tc_id!r}"))
        if tc_id in seen:
            result.append(c.issue(rel, "W4", base, f"duplicate TC id: {tc_id}"))
        seen.add(tc_id)
        fields: dict[str, str] = {}
        active: str | None = None
        for raw in lines:
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", raw.strip())
            if match is not None and match.group(1) in c.TC_FIELDS:
                active = match.group(1)
                fields[active] = match.group(2).strip()
                continue
            if active in {"deploy_cmd", "probe_cmd"}:
                # Multi-line Python continuation of deploy_cmd / probe_cmd.
                if raw.strip():
                    fields[active] = f"{fields[active]}\n{raw.rstrip()}".strip()
                continue
            if match is None:
                continue
            key = match.group(1)
            result.append(c.issue(rel, "W3", f"{base}.{key}", f"unknown TC field: {key}"))
        for field in c.TC_REQUIRED:
            if not fields.get(field):
                result.append(c.issue(rel, "W1", f"{base}.{field}", f"missing TC field: {field}"))
        result.extend(_syntax_findings(rel, tc_id, fields))


_PORT_FLAG_RE = re.compile(r"(?i)--port\b['\"]?\s*(?:[=,]\s*)?['\"]?\s*(\d+)")
_PORT_KEYWORD_RE = re.compile(r"(?i)\bport\s*=\s*['\"]?(\d+)")
_PORT_URL_RE = re.compile(r"(?i)(?:https?://)?(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\]):(\d+)")
_BACKGROUND_CALLS = frozenset(
    {
        "subprocess.Popen",
        "multiprocessing.Process",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
    }
)
_STDLIB_MODULE_ROOTS = (
    frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names) | {"__future__"}
)


def _inline_import_violations(code: str) -> list[str]:
    """Return forbidden inline imports (non-stdlib roots or relative imports)."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return []
    imports = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
    imports.sort(key=lambda node: (node.lineno, node.col_offset))
    violations: list[str] = []
    for node in imports:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in _STDLIB_MODULE_ROOTS and alias.name not in violations:
                    violations.append(alias.name)
            continue
        if node.level:
            relative = "." * node.level + (node.module or "")
            if relative not in violations:
                violations.append(relative)
            continue
        module = node.module or ""
        root = module.split(".", 1)[0]
        if root not in _STDLIB_MODULE_ROOTS and (module or "<missing module>") not in violations:
            violations.append(module or "<missing module>")
    return violations


def _qualified_name(node: ast.AST, aliases: dict[str, str]) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    parts.append(aliases.get(node.id, node.id))
    return ".".join(reversed(parts))


def _background_calls(code: str) -> list[str]:
    """Return banned service-launch calls used by inline ``deploy_cmd`` Python."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    root = alias.name.split(".", 1)[0]
                    aliases[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    calls: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        qualified = _qualified_name(node.func, aliases)
        if not qualified:
            continue
        root, _, leaf = qualified.rpartition(".")
        banned = (
            qualified in _BACKGROUND_CALLS
            or (
                leaf in {"Popen", "Process"}
                and root.split(".", 1)[0] in {"subprocess", "multiprocessing"}
            )
            or (
                leaf in {"create_subprocess_exec", "create_subprocess_shell"}
                and root.split(".", 1)[0] == "asyncio"
            )
        )
        if banned and qualified not in calls:
            calls.append(qualified)
    return calls


def _fixed_ports(command: str) -> list[str]:
    """Return fixed non-zero port literals mentioned by a deploy/probe command."""
    found: list[str] = []
    for label, pattern in (
        ("--port flag", _PORT_FLAG_RE),
        ("port assignment", _PORT_KEYWORD_RE),
        ("URL", _PORT_URL_RE),
    ):
        for match in pattern.finditer(command):
            try:
                port = int(match.group(1))
            except ValueError:
                continue
            if port <= 0:
                continue
            text = f"{label} {match.group(0).strip()}"
            if text not in found:
                found.append(text)
    return found


def _syntax_findings(rel: str, tc_id: str, fields: dict[str, str]) -> list[dict[str, Any]]:
    """Run static syntax and HTTP-probe contract checks over deploy/probe commands."""
    findings: list[dict[str, Any]] = []
    for field in ("deploy_cmd", "probe_cmd"):
        command = fields.get(field)
        if not command:
            continue
        path = f"tc.{tc_id}.{field}"
        command_issue = command_error(command)
        if command_issue is not None:
            findings.append(c.issue(rel, "W2", path, command_issue))
            continue
        syntax_error = python_syntax_error(command)
        if syntax_error is not None:
            findings.append(c.issue(rel, "W2", path, syntax_error))
        code = inline_python_code(command)
        if field == "deploy_cmd" and code is not None:
            for call in _background_calls(code):
                findings.append(
                    c.issue(
                        rel,
                        "W5",
                        path,
                        f"deploy_cmd must not start a background/long-running service via "
                        f"{call}; keep deploy_cmd lightweight and fast-exiting, and start/"
                        f"stop HTTP services only inside probe_cmd (close them in finally/atexit)",
                    )
                )
        if code is not None and syntax_error is None:
            for imported in _inline_import_violations(code):
                if imported.startswith("."):
                    detail = (
                        f"inline {field} contains forbidden relative import {imported!r}; "
                        f"only Python standard library top-level modules are allowed; "
                        f"use HTTP, subprocess, or a script file for project code"
                    )
                else:
                    detail = (
                        f"inline {field} imports non-stdlib module {imported!r}; only Python "
                        f"standard library top-level modules (sys.stdlib_module_names / "
                        f"sys.builtin_module_names / __future__) are allowed; use HTTP, "
                        f"subprocess, or a script file for project code (for cookies use "
                        f"'from http import cookiejar' or 'import http.cookiejar')"
                    )
                findings.append(c.issue(rel, "W7", path, detail))
        for port in _fixed_ports(command):
            findings.append(
                c.issue(
                    rel,
                    "W6",
                    path,
                    f"fixed local port literal is forbidden in {field} ({port}); "
                    f"bind a free loopback port at runtime (e.g. socket ('127.0.0.1', 0)) "
                    f"and pass the resulting variable to the service and client",
                )
            )
    return findings


def check_test_syntax(text: str) -> list[dict[str, Any]]:
    """Run the C-domain Python syntax gate over a ``test.md`` document.

    The planning P-TEST gate calls this before freeze so invalid inline commands
    are rejected before any coding task exists.  Only ``compile`` runs.
    """
    _, body = c.split_frontmatter(text)
    findings: list[dict[str, Any]] = []
    for tc_id, fields in parse_blocks(body).items():
        findings.extend(_syntax_findings("artifacts/test.md", tc_id, fields))
    findings.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    return findings


def check_test_document(text: str) -> list[dict[str, Any]]:
    """Run the full C-domain ``test.md`` contract check for the P-TEST gate."""
    _, body = c.split_frontmatter(text)
    findings: list[dict[str, Any]] = []
    _check_test("artifacts/test.md", body, findings)
    findings.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    return findings


def _check_task(rel: str, body: str, result: list[dict[str, Any]]) -> None:
    phase: str | None = None
    seen: set[str] = set()
    count = 0
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("## Phase"):
            match = re.fullmatch(r"## Phase (\S+)\s*", stripped)
            if match is None:
                result.append(c.issue(rel, "W1", "task.phase", f"malformed Phase: {line!r}"))
            else:
                phase = match.group(1)
            continue
        if not re.match(r"^\s*-\s*\[[ xX]\]", line):
            continue
        match = c.TASK_LINE_RE.match(line)
        if match is None:
            result.append(c.issue(rel, "W1", "task.line", f"malformed task line: {line!r}"))
            continue
        box, line_id, raw = match.groups()
        base = f"task.{line_id}"
        count += 1
        if box != " ":
            result.append(c.issue(rel, "W2", f"{base}.checkbox", "task must be unchecked"))
        if phase is None:
            result.append(c.issue(rel, "W1", f"{base}.phase", "task before ## Phase"))
        metadata: dict[str, str] = {}
        for chunk in raw.split(";"):
            if not chunk.strip():
                continue
            if ":" not in chunk:
                result.append(c.issue(rel, "W1", f"{base}.metadata", f"malformed: {chunk!r}"))
                continue
            key, value = (part.strip() for part in chunk.split(":", 1))
            if key not in c.TASK_KEYS:
                result.append(c.issue(rel, "W3", f"{base}.{key}", f"unknown key: {key}"))
            elif key in metadata:
                result.append(c.issue(rel, "W3", f"{base}.{key}", f"duplicate key: {key}"))
            else:
                metadata[key] = value
        for key in c.TASK_REQUIRED:
            if key not in metadata or (key != "deps" and not metadata[key]):
                result.append(c.issue(rel, "W1", f"{base}.{key}", f"missing metadata: {key}"))
        task_id = metadata.get("id") or line_id
        if not c.TASK_ID_RE.fullmatch(task_id):
            result.append(c.issue(rel, "W2", f"{base}.id", f"invalid task id: {task_id!r}"))
        if task_id in seen:
            result.append(c.issue(rel, "W4", f"{base}.id", f"duplicate task id: {task_id}"))
        seen.add(task_id)
        if metadata.get("kind") not in c.TASK_KINDS and metadata.get("kind"):
            result.append(c.issue(rel, "W2", f"{base}.kind", "invalid kind"))
        playbook = metadata.get("playbook")
        if playbook and playbook not in c.PLAYBOOKS:
            result.append(c.issue(rel, "W2", f"{base}.playbook", "invalid playbook"))
        if "allowed-files" in metadata and not [
            p for p in metadata["allowed-files"].split(",") if p.strip()
        ]:
            result.append(c.issue(rel, "W1", f"{base}.allowed-files", "allowed-files empty"))
        if "retry-limit" in metadata:
            try:
                retry = int(metadata["retry-limit"])
            except ValueError:
                retry = 0
            if not 1 <= retry <= 10:
                result.append(c.issue(rel, "W2", f"{base}.retry-limit", "retry-limit out of range"))
    if count == 0:
        result.append(c.issue(rel, "W1", "task", "task.md contains no task items"))


def _check_discussion(rel: str, body: str, result: list[dict[str, Any]]) -> None:
    lines = body.splitlines()
    rounds: list[int] = []
    open_at: list[int] = []
    headings_all: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("## "):
            continue
        headings_all.append((idx, stripped))
        match = c.ROUND_RE.fullmatch(stripped)
        if match is not None:
            rounds.append(int(match.group(1)))
        elif stripped == "## open_questions":
            open_at.append(idx)
        else:
            result.append(c.issue(rel, "W1", "discussion.heading", f"unexpected: {stripped}"))
    if not rounds:
        result.append(c.issue(rel, "W1", "discussion.rounds", "no ## R<n> rounds"))
    if len(open_at) != 1:
        result.append(c.issue(rel, "W1", "open_questions", "need one ## open_questions"))
    elif headings_all and headings_all[-1][0] != open_at[0]:
        result.append(c.issue(rel, "W1", "open_questions", "open_questions must be last"))
    if open_at and not "\n".join(lines[open_at[0] + 1 :]).strip():
        result.append(c.issue(rel, "W1", "open_questions", "open_questions empty"))
    seen: set[str] = set()
    for idx, line in enumerate(lines):
        if not line.startswith("### "):
            continue
        sid = line[4:].strip()
        base = f"speech.{sid}"
        match = c.SPEECH_RE.fullmatch(sid)
        if match is None:
            result.append(c.issue(rel, "W1", base, f"malformed speech id: {sid!r}"))
            continue
        if sid in seen:
            result.append(c.issue(rel, "W4", base, f"duplicate speech id: {sid}"))
        seen.add(sid)
        if int(match.group(2)) not in rounds:
            result.append(c.issue(rel, "W1", base, "speech round missing ## R<n>"))
        values: dict[str, str] = {}
        evidence: list[dict[str, str]] = []
        in_evidence = False
        for after in lines[idx + 1 :]:
            if after.startswith("### ") or after.startswith("## "):
                break
            stripped = after.strip()
            field_match = re.match(r"^(claim|evidence|risk|response_to|stop):\s*(.*)$", stripped)
            if field_match:
                key, val = field_match.groups()
                values[key] = val.strip()
                in_evidence = key == "evidence"
            elif in_evidence and stripped.startswith("- ref:"):
                evidence.append({"ref": stripped.partition(":")[2].strip(), "quote": ""})
            elif in_evidence and stripped.startswith("quote:") and evidence:
                evidence[-1]["quote"] = stripped.partition(":")[2].strip()
        for field in ("claim", "evidence", "risk", "response_to", "stop"):
            if field not in values:
                result.append(c.issue(rel, "W1", f"{base}.{field}", f"missing {field}"))
        if "claim" in values and not values["claim"]:
            result.append(c.issue(rel, "W1", f"{base}.claim", "claim is empty"))
        if values.get("stop") not in {None, "true", "false"}:
            result.append(c.issue(rel, "W2", f"{base}.stop", "stop must be true/false"))
        response = values.get("response_to")
        if response not in {None, "null"} and not c.SPEECH_RE.fullmatch(response or ""):
            result.append(c.issue(rel, "W2", f"{base}.response_to", "invalid response_to"))
        if "evidence" in values:
            if not evidence:
                result.append(c.issue(rel, "W1", f"{base}.evidence", "evidence empty"))
            for pos, item in enumerate(evidence):
                if not item["ref"] or not item["quote"]:
                    result.append(c.issue(rel, "W1", f"{base}.evidence[{pos}]", "bad evidence"))


def _check_changelog(rel: str, text: str, result: list[dict[str, Any]]) -> None:
    expected = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw.strip():
            continue
        expected += 1
        try:
            entry = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            result.append(c.issue(rel, "W1", f"line{expected}", f"invalid JSON: {exc}"))
            continue
        if not isinstance(entry, dict):
            result.append(c.issue(rel, "W1", f"line{expected}", "line must be an object"))
            continue
        for key in c.CHANGELOG_REQUIRED:
            if key not in entry:
                result.append(c.issue(rel, "W1", f"line{expected}.{key}", f"missing {key}"))
        for key in sorted(set(entry) - c.CHANGELOG_ALLOWED):
            result.append(c.issue(rel, "W3", f"line{expected}.{key}", f"unknown field: {key}"))
        if "seq" in entry and (type(entry["seq"]) is not int or entry["seq"] != expected):
            result.append(c.issue(rel, "W1", f"line{expected}.seq", "seq not contiguous"))
        if "attempt" in entry and (type(entry["attempt"]) is not int or entry["attempt"] < 1):
            result.append(c.issue(rel, "W1", f"line{expected}.attempt", "attempt must be >= 1"))
        for key in ("ts", "task_id", "ticket_id", "reason", "commit"):
            value = entry.get(key)
            if key in entry and (not isinstance(value, str) or not value.strip()):
                result.append(c.issue(rel, "W1", f"line{expected}.{key}", f"{key} empty"))
        enums = (
            ("agent_role", c.AGENT_ROLES),
            ("status", c.CHANGELOG_STATUSES),
            ("source", {"code"}),
        )
        for key, allowed in enums:
            value = entry.get(key)
            if key in entry and (not isinstance(value, str) or value not in allowed):
                result.append(c.issue(rel, "W2", f"line{expected}.{key}", f"invalid {key}"))
        if "review_evidence" in entry and not isinstance(entry["review_evidence"], str):
            result.append(c.issue(rel, "W1", f"line{expected}.review_evidence", "must be text"))
        if "human_accept" in entry and type(entry["human_accept"]) is not bool:
            result.append(c.issue(rel, "W1", f"line{expected}.human_accept", "must be bool"))
        if "files_modified" in entry:
            files = entry["files_modified"]
            if not isinstance(files, list):
                result.append(c.issue(rel, "W1", f"line{expected}.files_modified", "must be list"))
                continue
            for idx, item in enumerate(files):
                base = f"line{expected}.files_modified[{idx}]"
                if not isinstance(item, dict):
                    result.append(c.issue(rel, "W1", base, "must be object"))
                    continue
                for key in sorted(set(item) - {"path", "change"}):
                    result.append(c.issue(rel, "W3", f"{base}.{key}", f"unknown field: {key}"))
                for key in ("path", "change"):
                    value = item.get(key)
                    if not isinstance(value, str) or not value.strip():
                        result.append(c.issue(rel, "W1", f"{base}.{key}", f"missing {key}"))
                change = item.get("change")
                if isinstance(change, str) and change not in c.CHANGELOG_CHANGES:
                    result.append(c.issue(rel, "W2", f"{base}.change", "invalid change"))


def _check_md(rel: str, doc_type: str, path: Path, result: list[dict[str, Any]]) -> None:
    text = _read(path, rel, result)
    if text is None:
        return
    body = _frontmatter(rel, text, doc_type, result)
    if doc_type == "design":
        for heading in c.headings(body):
            if not re.match(r"^##\s+\d+(?:\.\d+)*\.?\s+\S", heading):
                result.append(c.issue(rel, "W1", "sections", f"unnumbered heading: {heading}"))
    for heading in c.DOC_SECTIONS.get(doc_type, ()):
        if heading not in c.headings(body):
            result.append(c.issue(rel, "W1", "sections", f"missing section: {heading}"))
    if doc_type == "review":
        section = c.section_text(body, "## 结论")
        if section is not None:
            lines = [line.strip() for line in section.splitlines() if line.strip()]
            if not lines:
                result.append(c.issue(rel, "W1", "sections.结论", "conclusion empty"))
            elif lines[0] not in {"PASSED", "NOT_CONFIRMED"}:
                result.append(c.issue(rel, "W2", "sections.结论", f"invalid verdict: {lines[0]!r}"))
    elif doc_type == "test":
        _check_test(rel, body, result)
    elif doc_type == "task":
        _check_task(rel, body, result)
    elif doc_type == "discussion":
        _check_discussion(rel, body, result)


def check_schema(run_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(run_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory does not exist: {root}")
    artifacts = root / "artifacts"
    if not artifacts.is_dir():
        raise NotADirectoryError(f"artifacts directory does not exist: {artifacts}")
    result: list[dict[str, Any]] = []
    for entry in sorted(artifacts.iterdir(), key=lambda p: p.name):
        rel = f"artifacts/{entry.name}"
        if entry.is_dir():
            if entry.name != "review":
                result.append(c.issue(rel, "W4", "path", f"unknown dir: {entry.name}"))
                continue
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                crel = f"{rel}/{child.name}"
                bad = (
                    child.is_dir()
                    or child.suffix != ".md"
                    or not c.TASK_ID_RE.fullmatch(child.stem)
                )
                if bad:
                    result.append(c.issue(crel, "W4", "path", "invalid review entry"))
                    continue
                _check_md(crel, "review", child, result)
            continue
        if entry.name not in _ARTIFACT_FILES:
            result.append(c.issue(rel, "W4", "path", f"not whitelisted: {entry.name}"))
        elif entry.name != "CHANGELOG.md" and entry.name != entry.name.lower():
            result.append(c.issue(rel, "W4", "path", "filename must be lowercase"))
        elif entry.name == "changelog.ndjson":
            text = _read(entry, rel, result)
            if text is not None:
                _check_changelog(rel, text, result)
        elif entry.name != "CHANGELOG.md":
            _check_md(rel, entry.name[:-3], entry, result)
    check_evaluation(root, result)
    result.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    return result
