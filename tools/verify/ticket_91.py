#!/usr/bin/env python3
"""Independent acceptance for #91: two built-in demonstration modules.

The verifier owns only tools/verify/ticket_91*. It reads production sources,
builds the real review preview and an independent fault-injection fixture,
then drives real Chromium over CDP. It never patches production/test files.

Run formally with: uv run python tools/verify/ticket_91.py
The optional --root and --skip-gates switches exist for isolated baseline and
manual mutation debugging; a formal green run uses neither switch.
"""

from __future__ import annotations

import argparse
import difflib
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
WORKTREE = SCRIPT_DIR.parents[1]
BASE = "6079ecbc6ba80cb813db79320d9d6a09d6e2325e"
SAMPLES = ("sample-alpha", "sample-beta")
VIEW_IDS = ("sample-alpha.home", "sample-beta.home")
OFFICIAL_VERIFY = "uv run python tools/verify/ticket_91.py"
FROZEN_PREFIXES = ("src/ui/src/shell/", "src/ui/src/core/registry/")


def find_project_root(start: Path) -> Path:
    """Find the workspace owning the shared uv environment and cache."""
    resolved = start.resolve()
    ancestors = (resolved, *resolved.parents)
    for ancestor in ancestors:
        if (ancestor / ".venv").is_dir() and (ancestor / ".se/uv-cache").is_dir():
            return ancestor
    for ancestor in ancestors:
        if (ancestor / ".venv").is_dir():
            return ancestor
    return resolved


PROJECT_ROOT = find_project_root(WORKTREE)


def runtime_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Use real Node and the repository's uv environment, not the harness Electron."""
    env = os.environ.copy()
    if extra:
        env.update(extra)
    # The operator shell exports these for Electron-hosted tools.  Inheriting them
    # into Vite/esbuild makes Node child processes fail with spawn EPERM.
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.pop("DSH_NODE_EXECUTABLE", None)
    project = PROJECT_ROOT
    env.setdefault("UV_CACHE_DIR", str(project / ".se/uv-cache"))
    env.setdefault("UV_PROJECT_ENVIRONMENT", str(project / ".venv"))
    env["PYTHONUTF8"] = "1"
    return env


def compact(value: Any, limit: int = 1200) -> str:
    """Render evidence as a bounded, stable single-line diagnostic."""
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=False, default=str)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + f"... <+{len(text) - limit} chars>"


class Report:
    """Collect pass/fail facts and print every raw verdict."""

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def add(self, check_id: str, passed: bool, detail: Any = "") -> bool:
        ok = bool(passed)
        rendered = detail if isinstance(detail, str) else compact(detail)
        self.results.append((check_id, ok, rendered))
        prefix = "[PASS]" if ok else "[FAIL]"
        suffix = f" :: {rendered}" if rendered and (not ok or len(rendered) <= 900) else ""
        print(f"{prefix} {check_id}{suffix}", flush=True)
        return ok

    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.results if not ok)


def run_command(
    command: list[str],
    cwd: Path,
    timeout: int,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Run one command and return combined UTF-8 output without hiding failures."""
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            env=runtime_env(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
        return completed.returncode, completed.stdout.decode("utf-8", errors="replace")
    except FileNotFoundError as exc:
        return 127, f"command not found: {command[0]}: {exc}"
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else ""
        return 124, f"timeout after {timeout}s: {' '.join(command)}\n{raw}"


def git_output(args: list[str], binary: bool = False) -> bytes | str:
    """Read git state relative to the actual #91 worktree."""
    completed = subprocess.run(
        ["git", "-C", str(WORKTREE), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout if binary else completed.stdout.decode("utf-8", errors="replace")


def revision_bytes(revision: str, path: str) -> bytes:
    data = git_output(["show", f"{revision}:{path}"], binary=True)
    if not isinstance(data, bytes):
        raise RuntimeError("binary git output was not bytes")
    return data


def baseline_bytes(path: str) -> bytes:
    return revision_bytes(BASE, path)


def revision_paths(revision: str) -> set[str]:
    data = git_output(["ls-tree", "-r", "--name-only", "-z", revision], binary=True)
    if not isinstance(data, bytes):
        raise RuntimeError("binary git output was not bytes")
    return {item.decode("utf-8") for item in data.split(b"\0") if item}


def baseline_paths() -> set[str]:
    return revision_paths(BASE)


def collect_changes(root: Path, compare_base: str = BASE) -> list[tuple[str, str]]:
    """Return branch/worktree changes attributed from the comparison revision."""
    if root.resolve() == WORKTREE.resolve():
        raw = git_output(["diff", "--name-status", "-z", compare_base, "--"], binary=True)
        if not isinstance(raw, bytes):
            raise RuntimeError("binary git output was not bytes")
        tokens = [item.decode("utf-8") for item in raw.split(b"\0") if item]
        changes: list[tuple[str, str]] = []
        index = 0
        while index < len(tokens):
            status = tokens[index]
            index += 1
            if status[:1] in {"R", "C"}:
                old_path, new_path = tokens[index], tokens[index + 1]
                index += 2
                changes.append((status[:1] + ":old", old_path))
                changes.append((status[:1] + ":new", new_path))
            else:
                changes.append((status[:1], tokens[index]))
                index += 1
        untracked = git_output(["ls-files", "--others", "--exclude-standard", "-z"], binary=True)
        if not isinstance(untracked, bytes):
            raise RuntimeError("binary git output was not bytes")
        changes.extend(("A", item.decode("utf-8")) for item in untracked.split(b"\0") if item)
        return sorted(changes, key=lambda entry: entry[1])

    base = revision_paths(compare_base)
    skip_dirs = {
        ".git",
        ".se",
        "node_modules",
        ".shell-preview-build",
        "dist",
        ".vite",
        ".pytest_cache",
        "__pycache__",
        ".venv",
        ".mypy_cache",
        ".ruff_cache",
        "coverage",
        "test-results",
        "playwright-report",
    }
    current: set[str] = set()
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in skip_dirs]
        for filename in filenames:
            path = Path(directory) / filename
            current.add(path.relative_to(root).as_posix())
    changes = []
    for path in sorted(base):
        candidate = root / path
        if not candidate.is_file():
            changes.append(("D", path))
        elif candidate.read_bytes() != revision_bytes(compare_base, path):
            changes.append(("M", path))
    changes.extend(("A", path) for path in sorted(current - base))
    return sorted(changes, key=lambda entry: entry[1])


def current_baseline_ref() -> str:
    """Prefer the current main ref available in this checkout."""
    for ref in ("main", "origin/main"):
        try:
            git_output(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
            return ref
        except RuntimeError:
            continue
    return "HEAD"


def attribution_base() -> str:
    """The merge-base attributes branch contributions, excluding landed main work."""
    baseline_ref = current_baseline_ref()
    try:
        return str(git_output(["merge-base", "HEAD", baseline_ref])).strip()
    except RuntimeError:
        return str(git_output(["rev-parse", baseline_ref])).strip()


def allowed_change(status: str, path: str) -> bool:
    """The complete writable surface for #91, including independent verifier fixtures."""
    if status not in {"A", "M"}:
        return False
    if path in {
        "BACKLOG.json",
        "PROGRESS.md",
        "DEVLOG.md",
        "docs/shell-preview.md",
        "docs/module-demo.md",
        "src/ui/src/modules/index.ts",
        "src/ui/src/preview-shell-main.tsx",
        "src/ui/src/__tests__/ticket_89_shell_registry.test.tsx",
        "src/ui/src/__tests__/ticket_91_module_demo.test.tsx",
        "tools/verify/ticket_91.py",
        "tools/verify/ticket_91_fixture.tsx",
        "tools/verify/ticket_91_driver.mjs",
    }:
        return True
    if re.fullmatch(r"docs/assets/shell-91-[a-z0-9-]+\.png", path):
        return True
    for sample in SAMPLES:
        prefix = f"src/ui/src/modules/{sample}/"
        if path.startswith(prefix) and Path(path).suffix in {".ts", ".tsx", ".css"}:
            return path.count("..") == 0
    return False


def is_existing_test(path: str, baseline: set[str]) -> bool:
    if path not in baseline:
        return False
    return (
        path.startswith("src/ui/src/__tests__/")
        or path.startswith("tests/")
        or "/__tests__/" in path
        or Path(path).name.startswith("test_")
        or ".test." in Path(path).name
    )


def check_ticket89_assertion(root: Path) -> tuple[bool, bool, str]:
    """Only the obsolete empty aggregate expectation may change in existing tests."""
    path = "src/ui/src/__tests__/ticket_89_shell_registry.test.tsx"
    old_text = baseline_bytes(path).decode("utf-8")
    candidate = root / path
    if not candidate.is_file():
        return False, False, "existing #89 test file is missing"
    new_text = candidate.read_text(encoding="utf-8")
    if old_text == new_text:
        return True, False, "the obsolete expect(builtInModules).toEqual([]) was not updated"
    matcher = difflib.SequenceMatcher(
        None, old_text.splitlines(), new_text.splitlines(), autojunk=False
    )
    changed = [op for op in matcher.get_opcodes() if op[0] != "equal"]
    if len(changed) != 1 or changed[0][0] != "replace":
        return False, False, {"changed_blocks": changed}
    _, old_start, old_end, new_start, new_end = changed[0]
    old_lines = old_text.splitlines()[old_start:old_end]
    new_lines = new_text.splitlines()[new_start:new_end]
    if [line.strip() for line in old_lines] != ["expect(builtInModules).toEqual([]);"]:
        return False, False, {"removed": old_lines, "added": new_lines}
    if not new_lines:
        return False, False, {"added": new_lines}
    comments, code_lines = new_lines[:-1], [new_lines[-1]]
    if not all(line.lstrip().startswith("//") for line in comments) or len(code_lines) != 1:
        return False, False, {"added": new_lines}
    squash = re.sub(r"\s+", "", code_lines[0])
    match = re.fullmatch(
        r"expect\(builtInModules\.map\((?:\((\w+)\)|(\w+))=>(\w+)\.id\)\)"
        r'\.toEqual\(\["sample-alpha","sample-beta"\]\);',
        squash,
    )
    if not match:
        return False, False, {"added": new_lines}
    param = match.group(1) or match.group(2)
    if not param or match.group(3) != param:
        return False, False, {"added": new_lines}
    return True, True, {"removed": old_lines, "added": new_lines}


def read_backlog(root: Path, compare_base: str) -> tuple[Any, Any] | None:
    try:
        old: Any = json.loads(revision_bytes(compare_base, "BACKLOG.json").decode("utf-8"))
        current: Any = json.loads((root / "BACKLOG.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return None
    return old, current


def ticket91_doc_violations(old_text: str, current_text: str, name: str) -> list[dict[str, Any]]:
    """Non-empty changed lines outside the #91-owned doc region are unattributed."""
    old_lines, new_lines = old_text.splitlines(), current_text.splitlines()

    def owned(lines: list[str]) -> list[bool]:
        if name == "PROGRESS.md":
            return [bool(re.match(r"^\|\s*91\s*\|", line)) for line in lines]
        flags: list[bool] = []
        active = False
        for line in lines:
            if line.startswith("## "):
                active = bool(re.match(r"^## #91(?:\D|$)", line))
            flags.append(active)
        return flags

    old_owned, new_owned = owned(old_lines), owned(new_lines)
    violations: list[dict[str, Any]] = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        for index in range(old_start, old_end):
            if not old_owned[index]:
                violations.append(
                    {"side": "base", "line": index + 1, "text": old_lines[index][:160]}
                )
        for index in range(new_start, new_end):
            if not new_owned[index]:
                violations.append(
                    {"side": "current", "line": index + 1, "text": new_lines[index][:160]}
                )
    return violations


def ticket91_devlog_section(text: str) -> str:
    """Select only the #91 top-level section for final evidence checks."""
    parts: list[str] = []
    active = False
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            active = bool(re.match(r"^## #91(?:\D|$)", line))
        if active:
            parts.append(line)
    return "".join(parts)


def static_checks(root: Path, report: Report) -> None:
    """Audit scope, public wiring, local-only samples and final documentation."""
    try:
        compare_base = attribution_base()
        changes = collect_changes(root, compare_base)
        baseline = baseline_paths()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("scope.git_state_readable", False, str(exc))
        return
    print(f"INFO verify91 attribution_base={compare_base}", flush=True)
    paths = [path for _, path in changes]
    unexpected = [(status, path) for status, path in changes if not allowed_change(status, path)]
    report.add("scope.only_whitelisted_changes", not unexpected, unexpected[:30])
    report.add(
        "scope.app_shell_and_registry_zero_diff",
        not any(path.startswith(FROZEN_PREFIXES) for path in paths),
        [path for path in paths if path.startswith(FROZEN_PREFIXES)],
    )
    dependency_files = {
        "pyproject.toml",
        "uv.lock",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "src/ui/package.json",
        "src/ui/package-lock.json",
        "src/desktop/package.json",
        "src/desktop/package-lock.json",
    }
    report.add(
        "scope.no_dependency_changes",
        not any(path in dependency_files for path in paths),
        sorted(dependency_files.intersection(paths)),
    )
    valid_89, updated_89, detail_89 = check_ticket89_assertion(root)
    allowed_89 = "src/ui/src/__tests__/ticket_89_shell_registry.test.tsx"
    old_test_changes = sorted(path for path in paths if is_existing_test(path, baseline))
    report.add(
        "scope.existing_tests_only_obsolescent_89_assertion",
        valid_89 and all(path == allowed_89 for path in old_test_changes),
        {"changed_existing_tests": old_test_changes, "historical_update_valid": valid_89},
    )
    report.add("scope.ticket_89_diff_is_exact_allowed_change", valid_89, detail_89)
    report.add(
        "contract.ticket_89_obsolete_expectation_updated", valid_89 and updated_89, detail_89
    )

    # Frozen shell and registry source must not even mention a sample identifier.
    shell_root = root / "src/ui/src"
    special: list[dict[str, Any]] = []
    token_re = re.compile(
        r"sample-alpha|sample-beta|sampleAlpha|sampleBeta|AlphaView|BetaView|示例 Alpha|示例 Beta"
    )
    for frozen in ("shell", "core/registry"):
        for source in sorted((shell_root / frozen).rglob("*")):
            if source.is_file() and source.suffix in {".ts", ".tsx", ".css"}:
                text = source.read_text(encoding="utf-8")
                for match in token_re.finditer(text):
                    special.append(
                        {"file": source.relative_to(root).as_posix(), "token": match.group(0)}
                    )
    report.add("scope.no_sample_special_cases_in_shell_or_registry", not special, special[:20])

    preview_host = root / "src/ui/src/preview-shell-main.tsx"
    host_text = preview_host.read_text(encoding="utf-8") if preview_host.is_file() else ""
    host_imports = re.findall(r"""from\s+["']([^"']+)["']""", host_text)
    host_ok = (
        "builtInModules" in host_text
        and "validateRegistry" in host_text
        and "./modules" in host_imports
        and not any("modules/sample-" in item for item in host_imports)
    )
    report.add(
        "contract.preview_host_uses_public_aggregate_only",
        host_ok,
        {"imports": host_imports, "hasBuiltInModules": "builtInModules" in host_text},
    )

    # Sample source boundaries: only React, shared UI primitives, registry types and own files.
    samples_ok = True
    sample_detail: dict[str, Any] = {}
    import_re = re.compile(r"""(?:from\s+|import\s*\(\s*|import\s+)["']([^"']+)["']""")
    lazy_re = re.compile(r"""lazy\(\s*\(\s*\)\s*=>\s*import\(\s*["']\.\/[^"']+["']\s*\)\s*\)""")
    risky_re = re.compile(
        r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|axios|localStorage|"
        r"sessionStorage|indexedDB|writeFile|writeFileSync|appendFile|appendFileSync|"
        r"readFile|readFileSync|createWriteStream|require)\s*\("
    )
    for sample in SAMPLES:
        folder = shell_root / "modules" / sample
        manifest = folder / "manifest.ts"
        files = (
            sorted(path for path in folder.rglob("*") if path.is_file()) if folder.is_dir() else []
        )
        names = [path.name for path in files]
        manifest_text = manifest.read_text(encoding="utf-8") if manifest.is_file() else ""
        tsx_views = [path for path in files if path.suffix == ".tsx"]
        sample_checks: dict[str, Any] = {
            "files": names,
            "hasManifest": manifest.is_file(),
            "hasTsxView": bool(tsx_views),
            "lazyImportInManifest": bool(lazy_re.search(manifest_text)),
            "manifestMentionsNotifyCommand": "context.notify" in manifest_text
            and "run(" in manifest_text,
            "badImports": [],
            "riskyCalls": [],
        }
        for path in files:
            if path.suffix not in {".ts", ".tsx", ".css"}:
                samples_ok = False
                sample_checks["badFiles"] = names
                continue
            source = path.read_text(encoding="utf-8")
            if path.suffix == ".css" and re.search(r"@import|url\(\s*[\"']?https?:", source):
                samples_ok = False
                sample_checks["riskyCalls"].append({"file": path.name, "kind": "css_import"})
            if path.suffix not in {".ts", ".tsx"}:
                continue
            for specifier in import_re.findall(source):
                imported_ok = specifier == "react" or specifier.startswith("react/")
                if specifier.startswith("./"):
                    resolved = (path.parent / specifier).resolve()
                    imported_ok = (
                        resolved == folder.resolve() or folder.resolve() in resolved.parents
                    )
                if specifier in {"../../core/registry", "../../shared/ui"}:
                    imported_ok = True
                if not imported_ok:
                    sample_checks["badImports"].append({"file": path.name, "specifier": specifier})
                    samples_ok = False
            for risky in risky_re.finditer(source):
                sample_checks["riskyCalls"].append({"file": path.name, "call": risky.group(1)})
                samples_ok = False
        if not all(
            (
                sample_checks["hasManifest"],
                sample_checks["hasTsxView"],
                sample_checks["lazyImportInManifest"],
                sample_checks["manifestMentionsNotifyCommand"],
            )
        ):
            samples_ok = False
        sample_detail[sample] = sample_checks
    report.add("contract.samples_static_boundaries_lazy_and_local_only", samples_ok, sample_detail)

    index_path = shell_root / "modules/index.ts"
    index_text = index_path.read_text(encoding="utf-8") if index_path.is_file() else ""
    index_imports = import_re.findall(index_text)
    index_expected_imports = {
        "../core/registry",
        "./sample-alpha/manifest",
        "./sample-beta/manifest",
    }
    aggregate_match = re.search(
        r"export\s+const\s+builtInModules\s*:[^=]+=\s*\[\s*(\w+)\s*,\s*(\w+)\s*\]",
        index_text,
    )
    import_names = re.findall(
        r"import\s+\{\s*(sample(?:Alpha|Beta)Module)\s*\}\s+from\s+[\"']([^\"']+)[\"']",
        index_text,
    )
    import_names_ok = import_names == [
        ("sampleAlphaModule", "./sample-alpha/manifest"),
        ("sampleBetaModule", "./sample-beta/manifest"),
    ]
    report.add(
        "contract.modules_index_aggregates_only_own_manifests",
        set(index_imports) == index_expected_imports
        and import_names_ok
        and aggregate_match is not None
        and aggregate_match.groups() == ("sampleAlphaModule", "sampleBetaModule"),
        {
            "imports": index_imports,
            "aggregateMatch": aggregate_match.groups() if aggregate_match else None,
        },
    )

    # Backlog integrity and final state.
    backlog = read_backlog(root, compare_base)
    if backlog is None:
        report.add("docs.backlog_parseable", False, "BACKLOG.json unavailable")
    else:
        old_backlog, current_backlog = backlog
        items = current_backlog if isinstance(current_backlog, dict) else {}
        old_items = old_backlog if isinstance(old_backlog, dict) else {}
        reports_new = items.get("reports", []) if isinstance(items.get("reports"), list) else []
        old_candidates = (
            old_items.get("reports", []) if isinstance(old_items.get("reports"), list) else []
        )
        old_reports = [entry for entry in old_candidates if str(entry.get("no")) != "91"]
        ticket = next((entry for entry in reports_new if str(entry.get("no")) == "91"), None)
        others = [entry for entry in reports_new if str(entry.get("no")) != "91"]
        # BACKLOG revisions may be stored under a list root or a {"reports": []} object.
        if not reports_new and isinstance(current_backlog, list):
            reports_new = current_backlog
            old_reports = (
                [entry for entry in old_backlog if str(entry.get("no")) != "91"]
                if isinstance(old_backlog, list)
                else []
            )
            ticket = next((entry for entry in reports_new if str(entry.get("no")) == "91"), None)
            others = [entry for entry in reports_new if str(entry.get("no")) != "91"]
        report.add(
            "docs.backlog_other_entries_unchanged",
            others == old_reports,
            f"non-#91 entries compared to attribution base {compare_base}",
        )
        registered = (
            isinstance(ticket, dict)
            and ticket.get("slug") == "module-demo"
            and ticket.get("verify") == OFFICIAL_VERIFY
        )
        report.add("docs.backlog_91_registered", registered, ticket)
        final_done = (
            registered
            and str(ticket.get("status", "")).lower() == "done"
            and ticket.get("verify_placeholder") is False
        )
        report.add(
            "docs.backlog_91_final_done_and_placeholder_false",
            final_done,
            {
                "status": ticket.get("status") if isinstance(ticket, dict) else None,
                "verify_placeholder": ticket.get("verify_placeholder")
                if isinstance(ticket, dict)
                else None,
            },
        )

    # Preserve landed history, allow only #91-owned doc changes, and require D-098 evidence.
    for name in ("PROGRESS.md", "DEVLOG.md"):
        path = root / name
        base_text = baseline_bytes(name).decode("utf-8").rstrip("\r\n")
        current_text = path.read_text(encoding="utf-8") if path.is_file() else ""
        prefix_ok = current_text.startswith(base_text)
        attributed_text = revision_bytes(compare_base, name).decode("utf-8")
        violations = ticket91_doc_violations(attributed_text, current_text, name)
        report.add(
            f"docs.{name}_preserves_existing_history",
            prefix_ok and not violations,
            {
                "historicalPrefix": prefix_ok,
                "attributionBase": compare_base[:12],
                "nonTicket91Changes": violations[:8],
            },
        )
        if name == "PROGRESS.md":
            ticket91_text = "\n".join(
                line
                for line in current_text.splitlines()
                if re.match(r"^\|\s*91\s*\|\s*DONE\s*\|", line)
            )
            has_row = bool(ticket91_text)
            evidence = (
                has_row
                and "ticket_91" in ticket91_text
                and ("#91" in ticket91_text or "V2-03" in ticket91_text)
            )
            report.add(
                "docs.PROGRESS_91_final_row_with_verify_evidence", evidence, ticket91_text[:900]
            )
        else:
            ticket91_text = ticket91_devlog_section(current_text)
            evidence = (
                "#91" in ticket91_text
                and "ticket_91" in ticket91_text
                and ("变异" in ticket91_text or "mutation" in ticket91_text.lower())
                and ("恢复" in ticket91_text or "restor" in ticket91_text.lower())
                and len(re.findall(r"\b[0-9a-fA-F]{64}\b", ticket91_text)) >= 2
                and ("红" in ticket91_text and "绿" in ticket91_text)
            )
            report.add(
                "docs.DEVLOG_91_includes_d098_mutation_and_restore_hashes",
                evidence,
                ticket91_text[:1400],
            )

    docs_check(root, report)


def docs_check(root: Path, report: Report) -> None:
    """Documentation must be a working reproduction and extension guide."""
    guide = root / "docs/module-demo.md"
    text = guide.read_text(encoding="utf-8") if guide.is_file() else ""
    required = [
        "sample-alpha",
        "sample-beta",
        "suite=builtin",
        "preview:shell",
        "npm --prefix src/ui run build",
        "ticket_91_module_demo.test.tsx",
        "以后新增内置模块",
        "不需要改",
        "lazy(",
        "notify",
        "崩溃",
        "隔离",
        "应用壳",
        "注册表",
    ]
    missing = [token for token in required if token not in text]
    command_guide = any(token in text for token in ("命令面板", "Ctrl+K", "命令"))
    report.add(
        "docs.module_demo_guide_repro_extension_and_isolation",
        guide.is_file() and not missing and command_guide,
        {"bytes": len(text.encode("utf-8")), "missing": missing, "commandGuide": command_guide},
    )
    preview_doc = root / "docs/shell-preview.md"
    preview_text = preview_doc.read_text(encoding="utf-8") if preview_doc.is_file() else ""
    report.add(
        "docs.shell_preview_links_builtin_suite_without_replacing_fixture",
        "suite=builtin" in preview_text
        and "module-demo.md" in preview_text
        and "默认入口仍保留" in preview_text,
        {
            "mentionsSuite": "suite=builtin" in preview_text,
            "mentionsGuide": "module-demo.md" in preview_text,
        },
    )
    assets = sorted((root / "docs/assets").glob("shell-91-*.png"))
    hashes: dict[str, str] = {}
    signatures: list[bool] = []
    for asset in assets:
        raw = asset.read_bytes()
        signatures.append(raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) > 5000)
        hashes[asset.name] = hashlib.sha256(raw).hexdigest()
    report.add(
        "docs.three_distinct_real_png_specimens",
        len(assets) == 3 and all(signatures) and len(set(hashes.values())) == 3,
        {"files": hashes},
    )
    test_file = root / "src/ui/src/__tests__/ticket_91_module_demo.test.tsx"
    test_text = test_file.read_text(encoding="utf-8") if test_file.is_file() else ""
    test_tokens = [
        "sample-alpha",
        "sample-beta",
        "builtInModules",
        "lazy",
    ]
    behavior_patterns = {
        "lazyView": r"lazy\s*\(",
        "commandPanel": r"命令|command",
        "notification": r"通知|notify|已就绪|验收标记",
        "isolatedFailure": r"throw\s+|reject\s*\(|模拟渲染失败",
        "accessibleError": (
            r"""(?:find|get|query)(?:All)?ByRole\(\s*["']alert["']\s*\)"""
            r"""|role\s*=\s*["']alert["']"""
        ),
    }
    behavior_hits = {
        name: bool(re.search(pattern, test_text, re.IGNORECASE))
        for name, pattern in behavior_patterns.items()
    }
    report.add(
        "contract.existing_contract_test_file_covers_required_behaviors",
        test_file.is_file()
        and all(token in test_text for token in test_tokens)
        and all(behavior_hits.values())
        and len(re.findall(r"\b(?:it|test)\(", test_text)) >= 4,
        {
            "bytes": len(test_text.encode("utf-8")),
            "missing": [token for token in test_tokens if token not in test_text],
            "behaviorHits": behavior_hits,
        },
    )


def check_contract(report: Report, meta: dict[str, Any] | None) -> None:
    """Validate the independently bundled public aggregate's actual runtime shape."""
    if not isinstance(meta, dict):
        report.add("contract.fixture_runtime_metadata_present", False, meta)
        return
    contract = meta.get("contract")
    if not isinstance(contract, dict):
        report.add("contract.fixture_runtime_metadata_present", False, meta)
        return
    modules = contract.get("modules")
    modules = modules if isinstance(modules, list) else []
    ids = [module.get("id") for module in modules if isinstance(module, dict)]
    report.add(
        "contract.builtin_ids_exact_stable_order",
        contract.get("moduleCount") == 2 and ids == list(SAMPLES),
        ids,
    )
    validation = contract.get("validation") if isinstance(contract.get("validation"), dict) else {}
    report.add(
        "contract.aggregate_validates_under_public_registry",
        validation.get("ok") is True
        and validation.get("ids") == list(SAMPLES)
        and isinstance(contract.get("declaredCapabilities"), list),
        validation,
    )
    enabled = contract.get("enabledUnderPreview")
    enabled_ok = (
        isinstance(enabled, list)
        and len(enabled) == 2
        and all(
            entry.get("id") == sample and entry.get("enabled") is True
            for entry, sample in zip(enabled, SAMPLES, strict=False)
        )
    )
    report.add("contract.both_samples_enabled_without_capabilities", enabled_ok, enabled)
    module_ok = len(modules) == 2
    module_detail: list[dict[str, Any]] = []
    for index, (module, sample, view_id, marker) in enumerate(
        zip(modules, SAMPLES, VIEW_IDS, ("alpha", "beta"), strict=False)
    ):
        if not isinstance(module, dict):
            module_ok = False
            continue
        views = module.get("views") if isinstance(module.get("views"), list) else []
        commands = module.get("commands") if isinstance(module.get("commands"), list) else []
        nav = module.get("nav") if isinstance(module.get("nav"), dict) else {}
        order = module.get("order")
        command = commands[0] if len(commands) == 1 and isinstance(commands[0], dict) else {}
        search_text = f"{command.get('title', '')} {' '.join(command.get('keywords', []))}".lower()
        one_ok = (
            module.get("id") == sample
            and module.get("scope") == "app"
            and module.get("requires") == []
            and isinstance(order, (int, float))
            and len(views) == 1
            and views[0].get("id") == view_id
            and views[0].get("componentIsReactLazy") is True
            and len(commands) == 1
            and command.get("runType") == "function"
            and bool(command.get("id"))
            and marker in search_text
            and nav.get("group") == "library"
            and nav.get("viewId") == view_id
        )
        module_detail.append(
            {
                "id": module.get("id"),
                "order": order,
                "view": views[0] if views else None,
                "command": command,
                "nav": nav,
            }
        )
        module_ok = module_ok and one_ok
    if len(modules) == 2 and all(
        isinstance(module.get("order"), (int, float)) for module in modules
    ):
        module_ok = module_ok and modules[0]["order"] < modules[1]["order"]
    report.add(
        "contract.each_module_one_react_lazy_view_one_notify_command_and_independent",
        module_ok,
        module_detail,
    )
    navigation = contract.get("navigation")
    nav_ok = (
        isinstance(navigation, list)
        and len(navigation) == 2
        and all(
            entry.get("moduleId") == sample
            and entry.get("viewId") == view_id
            and entry.get("group") == "library"
            and marker in f"{entry.get('title', '')} {entry.get('moduleId', '')}".lower()
            for entry, sample, view_id, marker in zip(
                navigation, SAMPLES, VIEW_IDS, ("alpha", "beta"), strict=False
            )
        )
    )
    report.add("contract.public_navigation_two_library_views_in_order", nav_ok, navigation)
    commands = contract.get("commands")
    commands_ok = (
        isinstance(commands, list)
        and len(commands) == 2
        and all(
            entry.get("moduleId") == sample
            and marker in f"{entry.get('title', '')} {' '.join(entry.get('keywords', []))}".lower()
            for entry, sample, marker in zip(commands, SAMPLES, ("alpha", "beta"), strict=False)
        )
    )
    report.add("contract.public_commands_searchable_two_in_order", commands_ok, commands)
    resolved = contract.get("resolved")
    resolved_ok = (
        isinstance(resolved, list)
        and len(resolved) == 2
        and all(
            entry.get("status") == "available"
            and entry.get("moduleId") == sample
            and entry.get("viewId") == view_id
            and entry.get("hasInspector") is False
            for entry, sample, view_id in zip(resolved, SAMPLES, VIEW_IDS, strict=False)
        )
    )
    report.add("contract.views_resolve_available_from_public_registry", resolved_ok, resolved)
    flags = meta.get("goodLazyFlags") if isinstance(meta.get("goodLazyFlags"), dict) else {}
    report.add(
        "contract.fixture_react_lazy_probe_sanity",
        flags.get("alpha") is True and flags.get("beta") is True,
        flags,
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def kill_process_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(process.pid), 15)
            except OSError:
                process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()


def bundle_fixture(root: Path, destination: Path) -> tuple[bool, str]:
    """Compile our independent public-entry harness against the target root's sources."""
    fixture = SCRIPT_DIR / "ticket_91_fixture.tsx"
    entry = fixture
    copied: Path | None = None
    if root.resolve() != WORKTREE.resolve():
        copied = root / "tools/verify/ticket_91_fixture.tsx"
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fixture, copied)
        entry = copied
    node = shutil.which("node")
    esbuild_exe = root / "src/ui/node_modules/@esbuild/win32-x64/esbuild.exe"
    esbuild_js = root / "src/ui/node_modules/esbuild/bin/esbuild"
    if os.name == "nt" and esbuild_exe.is_file():
        compiler = [str(esbuild_exe)]
    elif node and esbuild_js.is_file():
        compiler = [node, str(esbuild_js)]
    else:
        if copied is not None:
            copied.unlink(missing_ok=True)
        return False, {"node": node, "esbuild": str(esbuild_exe)}
    env = runtime_env({"NODE_PATH": str(root / "src/ui/node_modules")})
    try:
        code, output = run_command(
            [
                *compiler,
                str(entry),
                "--bundle",
                "--format=iife",
                "--platform=browser",
                f"--outfile={destination / 'bundle.js'}",
                "--jsx=automatic",
                '--define:process.env.NODE_ENV="production"',
                "--log-level=warning",
            ],
            root,
            120,
            env,
        )
    finally:
        if copied is not None:
            copied.unlink(missing_ok=True)
    bundle = destination / "bundle.js"
    css = destination / "bundle.css"
    ok = code == 0 and bundle.is_file() and css.is_file() and bundle.stat().st_size > 10000
    detail = {
        "exit": code,
        "bundle": bundle.stat().st_size if bundle.is_file() else 0,
        "css": css.stat().st_size if css.is_file() else 0,
        "output": output[-4000:],
    }
    return ok, detail


def start_preview(root: Path, npm: str) -> dict[str, Any]:
    """Build and serve the real preview:shell via the package script."""
    port = free_port()
    log_handle = tempfile.NamedTemporaryFile(
        prefix="se-verify91-preview-", suffix=".log", delete=False
    )
    log_path = Path(log_handle.name)
    creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    process = subprocess.Popen(
        [
            npm,
            "--prefix",
            "src/ui",
            "run",
            "preview:shell",
            "--",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--strictPort",
        ],
        cwd=str(root),
        env=runtime_env(),
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        creationflags=creation,
    )
    url = f"http://127.0.0.1:{port}/"
    deadline = time.monotonic() + 80
    ready = False
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            with urllib.request.urlopen(url, timeout=1.5) as response:
                if response.status == 200:
                    ready = True
                    break
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(0.25)
    log_handle.flush()
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    if (
        not ready
        and "spawn EPERM" in log_text
        and "esbuild" in log_text
        and process.poll() is not None
        and (root / "src/ui/.shell-preview-build/index.html").is_file()
    ):
        # Delegated sandboxed shells can deny Node's esbuild child process even
        # though the real package script already produced this preview. Serve
        # that exact production build for the browser checks and disclose it.
        try:
            log_handle.close()
        except OSError:
            pass
        log_path.unlink(missing_ok=True)
        directory = root / "src/ui/.shell-preview-build"

        class PreviewHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

        static_server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", port),
            functools.partial(PreviewHandler, directory=str(directory)),
        )
        threading.Thread(target=static_server.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                ready = response.status == 200
        except (urllib.error.URLError, OSError, TimeoutError):
            ready = False
        return {
            "process": None,
            "handle": None,
            "logPath": None,
            "httpd": static_server,
            "port": port,
            "url": url,
            "ready": ready,
            "log": log_text[-5000:],
            "fallback": "prebuilt-static-after-sandbox-spawn-EPERM",
        }
    return {
        "process": process,
        "handle": log_handle,
        "logPath": log_path,
        "port": port,
        "url": url,
        "ready": ready,
        "log": log_text[-5000:],
    }


def stop_preview(server: dict[str, Any] | None) -> None:
    if not server:
        return
    process = server.get("process")
    if process is not None:
        kill_process_tree(process)
    handle = server.get("handle")
    if handle is not None:
        try:
            handle.close()
        except OSError:
            pass
    log_path = server.get("logPath")
    if isinstance(log_path, Path):
        log_path.unlink(missing_ok=True)
    httpd = server.get("httpd")
    if httpd is not None:
        httpd.shutdown()
        httpd.server_close()


def find_browser() -> Path | None:
    override = os.environ.get("SE_VERIFY_BROWSER")
    candidates = [Path(override)] if override else []
    candidates.extend(
        [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        ]
    )
    for name in ("chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    return next((path for path in candidates if path.is_file()), None)


def start_browser(browser: Path, profile: Path, port: int) -> subprocess.Popen[bytes]:
    """Start real headless Chromium, isolated to a unique temporary profile."""
    creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    command = [
        str(browser),
        "--headless=new",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        "--no-sandbox",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-gpu",
        "--window-size=1440,1100",
        "--force-device-scale-factor=1",
        "--hide-scrollbars",
        "about:blank",
    ]
    return subprocess.Popen(
        command,
        env=runtime_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation,
    )


def browser_ws_url(port: int, deadline: float) -> str:
    endpoint = f"http://127.0.0.1:{port}/json/list"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(endpoint, timeout=1.5) as response:
                pages = json.loads(response.read().decode("utf-8"))
            page = next(
                (
                    item
                    for item in pages
                    if isinstance(item, dict)
                    and item.get("type") == "page"
                    and item.get("webSocketDebuggerUrl")
                ),
                None,
            )
            if page:
                return str(page["webSocketDebuggerUrl"])
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            pass
        time.sleep(0.2)
    return ""


def create_attached_page(port: int) -> tuple[str, str]:
    """Open a fresh tab in a caller-supplied existing Chromium (sandboxed CI)."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT")
    with urllib.request.urlopen(request, timeout=4) as response:
        target = json.loads(response.read().decode("utf-8"))
    return str(target.get("id", "")), str(target.get("webSocketDebuggerUrl", ""))


def close_attached_page(port: int, target_id: str) -> None:
    if not target_id:
        return
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{target_id}", timeout=3):
            pass
    except (urllib.error.URLError, OSError, TimeoutError):
        pass


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


class ManualTemporaryDirectory:
    """Delay Windows profile cleanup until Chromium has actually terminated."""

    def __enter__(self) -> str:
        work = PROJECT_ROOT / ".se/ctx/91"
        work.mkdir(parents=True, exist_ok=True)
        path = work / f"verify91-work-{os.getpid()}-{time.time_ns()}"
        path.mkdir()
        return str(path)

    def __exit__(self, *_exc: object) -> bool:
        return False


def parse_asset_plan(root: Path, report: Report) -> dict[str, Any] | None:
    """Map actual manifest declarations to Rollup's dynamic view chunks."""
    preview = root / "src/ui/.shell-preview-build"
    index = preview / "index.html"
    assets = preview / "assets"
    if not index.is_file() or not assets.is_dir():
        report.add("browser.real_preview_build_assets_present", False, str(preview))
        return None
    html = index.read_text(encoding="utf-8")
    entry_urls = re.findall(r"""<script[^>]+src=["']([^"']+\.js)["']""", html)
    entry_names = [Path(urllib.parse.urlsplit(url).path).name for url in entry_urls]
    entry_text = ""
    for name in entry_names:
        path = assets / name
        if path.is_file():
            entry_text += path.read_text(encoding="utf-8")
    dynamic_names = set(
        Path(specifier).name
        for specifier in re.findall(r"""import\(\s*["']([^"']+\.js)["']\s*\)""", entry_text)
    )
    chunks: dict[str, str | None] = {}
    for sample in SAMPLES:
        chunk: str | None = None
        for marker in re.finditer(
            r"""id\s*:\s*["']""" + re.escape(sample) + r"""["']""", entry_text
        ):
            segment = entry_text[marker.end() : marker.end() + 2400]
            found = re.search(r"""import\(\s*["']([^"']+\.js)["']\s*\)""", segment)
            if found:
                basename = Path(found.group(1)).name
                if basename in dynamic_names:
                    chunk = basename
                    break
        chunks[sample] = chunk
    alpha, beta = chunks.get("sample-alpha"), chunks.get("sample-beta")
    static_refs = [name for name in (alpha, beta) if name and name in html]
    chunk_texts_ok = False
    if alpha and beta and alpha != beta:
        alpha_path, beta_path = assets / alpha, assets / beta
        if alpha_path.is_file() and beta_path.is_file():
            alpha_source = alpha_path.read_text(encoding="utf-8")
            beta_source = beta_path.read_text(encoding="utf-8")
            chunk_texts_ok = (
                "sample-alpha" in alpha_source
                and "sample-alpha" not in beta_source
                and "sample-beta" in beta_source
                and "data-sample-module" in alpha_source
                and "data-sample-module" in beta_source
                and len(entry_text) > max(len(alpha_source), len(beta_source)) * 4
            )
    valid = (
        len(entry_names) >= 1
        and all((assets / name).is_file() for name in entry_names)
        and bool(dynamic_names)
        and all(chunks.values())
        and alpha != beta
        and not static_refs
        and chunk_texts_ok
    )
    detail = {
        "indexEntries": entry_names,
        "dynamicChunks": sorted(dynamic_names),
        "alphaChunk": alpha,
        "betaChunk": beta,
        "staticRefs": static_refs,
        "chunkTextsOk": chunk_texts_ok,
    }
    report.add("browser.real_built_views_are_separate_lazy_chunks", valid, detail)
    return detail if valid else None


def request_basename(url: str) -> str:
    return Path(urllib.parse.urlsplit(url).path).name


def request_matches(requests: list[dict[str, Any]], basename: str | None) -> list[dict[str, Any]]:
    if not basename:
        return []
    return [
        request for request in requests if request_basename(str(request.get("url", ""))) == basename
    ]


def request_loaded_ok(request: dict[str, Any]) -> bool:
    return (
        request.get("status") == 200
        and request.get("finished") is True
        and request.get("failed") is False
        and "javascript" in str(request.get("mime", ""))
    )


def all_requests_local(requests: list[dict[str, Any]], allowed_host: str) -> bool:
    return all(
        urllib.parse.urlsplit(str(request.get("url", ""))).hostname in {"127.0.0.1", allowed_host}
        for request in requests
    )


def evaluate_browser(
    report: Report, result: dict[str, Any], assets: dict[str, Any] | None, ports: dict[str, int]
) -> None:
    """Independently check CDP evidence for real build, lazy loading and isolation."""
    cdp = result.get("cdp") if isinstance(result.get("cdp"), dict) else {}
    report.add(
        "browser.real_chromium_cdp",
        bool(re.search(r"Chrome|Chromium", str(cdp.get("browser", "")))),
        cdp,
    )
    report.add(
        "browser.driver_completed_without_protocol_error",
        result.get("driverError") is None,
        result.get("driverError"),
    )

    builtin = result.get("builtin") if isinstance(result.get("builtin"), dict) else {}
    builtin_checks = builtin.get("checks") if isinstance(builtin.get("checks"), list) else []
    for check in builtin_checks:
        if isinstance(check, dict):
            report.add(f"browser.{check.get('id')}", check.get("ok") is True, check.get("detail"))
    evidence = builtin.get("evidence") if isinstance(builtin.get("evidence"), dict) else {}
    requests = evidence.get("requests") if isinstance(evidence.get("requests"), list) else []
    marks = evidence.get("marks") if isinstance(evidence.get("marks"), dict) else {}
    report.add(
        "browser.builtin.same_document_all_phases",
        isinstance(evidence.get("markers"), dict)
        and all(
            isinstance(marker, dict)
            and marker.get("sameDocument") is True
            and marker.get("sameShell") is True
            and marker.get("markerMatch") is True
            for marker in evidence.get("markers", {}).values()
            if isinstance(marker, dict) and "sameDocument" in marker
        )
        and isinstance(evidence.get("markers"), dict)
        and len(evidence.get("markers", {})) >= 4,
        evidence.get("markers"),
    )
    report.add(
        "browser.builtin.only_local_preview_requests",
        bool(requests) and all_requests_local(requests, f"127.0.0.1:{ports['preview']}"),
        sorted({str(request.get("url", "")) for request in requests})[:20],
    )

    if assets is not None and requests:
        entry_names = assets.get("indexEntries", [])
        alpha = assets.get("alphaChunk")
        beta = assets.get("betaChunk")
        initial_end = marks.get("initialEnd", 0)
        beta_start = marks.get("betaStart", 0)
        beta_end = marks.get("betaEnd", 0)
        initial = requests[:initial_end]
        before_beta = requests[:beta_start]
        during_beta = requests[beta_start:beta_end]
        initial_doc = [
            request
            for request in initial
            if request_basename(str(request.get("url", ""))) == ""
            and request.get("type") == "Document"
        ]
        entry_loaded = [
            request
            for entry in entry_names
            for request in request_matches(initial, entry)
            if request_loaded_ok(request)
        ]
        alpha_loaded = [
            request for request in request_matches(initial, alpha) if request_loaded_ok(request)
        ]
        beta_before = request_matches(before_beta, beta)
        beta_during = [
            request for request in request_matches(during_beta, beta) if request_loaded_ok(request)
        ]
        report.add(
            "browser.lazy.initial_document_entry_and_alpha_chunk_loaded",
            len(initial_doc) == 1
            and initial_doc[0].get("status") == 200
            and len(entry_loaded) >= len(entry_names)
            and len(alpha_loaded) == 1,
            {
                "initialCount": len(initial),
                "entryLoaded": entry_names,
                "alphaChunk": alpha,
                "initialUrls": [request.get("url") for request in initial],
            },
        )
        report.add(
            "browser.lazy.beta_chunk_not_loaded_before_click",
            not beta_before,
            {"betaChunk": beta, "beforeClickCount": len(before_beta), "matches": beta_before},
        )
        report.add(
            "browser.lazy.beta_chunk_loaded_on_click",
            len(beta_during) == 1 and beta_during[0].get("url", "").startswith("http://127.0.0.1:"),
            {"betaChunk": beta, "duringClick": request_matches(during_beta, beta)},
        )
        phase_bounds = [
            ("alpha_local", marks.get("initialEnd", 0), marks.get("alphaLocalEnd", 0)),
            ("beta_local", marks.get("betaEnd", 0), marks.get("betaLocalEnd", 0)),
            ("commands", marks.get("commandsStart", 0), marks.get("commandsEnd", 0)),
        ]
        phases = {
            name: [
                {"url": request.get("url"), "type": request.get("type")}
                for request in requests[start:end]
            ]
            for name, start, end in phase_bounds
        }
        report.add(
            "browser.local_interactions_and_commands_emit_no_network_requests",
            all(not entries for entries in phases.values()),
            {"phaseRequests": phases, "marks": marks},
        )
    else:
        report.add(
            "browser.lazy.initial_document_entry_and_alpha_chunk_loaded",
            False,
            "asset plan unavailable",
        )
        report.add(
            "browser.lazy.beta_chunk_not_loaded_before_click", False, "asset plan unavailable"
        )
        report.add("browser.lazy.beta_chunk_loaded_on_click", False, "asset plan unavailable")
        report.add(
            "browser.local_interactions_and_commands_emit_no_network_requests",
            False,
            "asset plan unavailable",
        )

    default = result.get("defaultPreview") if isinstance(result.get("defaultPreview"), dict) else {}
    default_checks = default.get("checks") if isinstance(default.get("checks"), list) else []
    for check in default_checks:
        if isinstance(check, dict):
            report.add(f"browser.{check.get('id')}", check.get("ok") is True, check.get("detail"))
    default_evidence = default.get("evidence") if isinstance(default.get("evidence"), dict) else {}
    default_requests = (
        default_evidence.get("requests")
        if isinstance(default_evidence.get("requests"), list)
        else []
    )
    no_lazy_default = True
    if assets is not None and default_requests:
        no_lazy_default = not any(
            request_matches(default_requests, assets.get("alphaChunk"))
            or request_matches(default_requests, assets.get("betaChunk"))
        )
    report.add(
        "browser.default.fixture_view_loads_no_sample_chunks_or_external_urls",
        bool(default_requests)
        and no_lazy_default
        and all_requests_local(default_requests, f"127.0.0.1:{ports['preview']}"),
        {"requests": [request.get("url") for request in default_requests][:20]},
    )

    faults = result.get("faults") if isinstance(result.get("faults"), dict) else {}
    contract_meta = None
    for mode in ("none", "alpha", "beta"):
        item = faults.get(mode) if isinstance(faults.get(mode), dict) else {}
        if contract_meta is None and isinstance(item.get("meta"), dict):
            contract_meta = item.get("meta")
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        fault_requests = item.get("requests") if isinstance(item.get("requests"), list) else []
        report.add(
            f"browser.fault.{mode}.harness_ready_public_contract_and_runtime_registry",
            item.get("ready") is True
            and item.get("mode") == mode
            and meta.get("fault") == mode
            and meta.get("runtimeError") is None
            and isinstance(meta.get("contract"), dict)
            and meta["contract"].get("moduleCount") == 2,
            {
                "ready": item.get("ready"),
                "mode": item.get("mode"),
                "fault": meta.get("fault"),
                "runtimeError": meta.get("runtimeError"),
            },
        )
        report.add(
            f"browser.fault.{mode}.harness_requests_local_only",
            bool(fault_requests)
            and all_requests_local(fault_requests, f"127.0.0.1:{ports['harness']}"),
            [request.get("url") for request in fault_requests][:12],
        )
        initial = item.get("initial") if isinstance(item.get("initial"), dict) else {}
        labels = [
            str(entry.get("label", ""))
            for entry in (initial.get("nav") if isinstance(initial.get("nav"), list) else [])
            if isinstance(entry, dict)
        ]
        shell_stays = (
            initial.get("shell") is True
            and len(labels) == 2
            and "alpha" in labels[0].lower()
            and "beta" in labels[1].lower()
        )
        markers = item.get("markers") if isinstance(item.get("markers"), dict) else {}
        final_marker = markers.get("final") if isinstance(markers.get("final"), dict) else {}
        same_document = (
            final_marker.get("sameDocument") is True
            and final_marker.get("sameShell") is True
            and final_marker.get("markerMatch") is True
            and final_marker.get("perfNavCount") == 1
        )
        report.add(
            f"browser.fault.{mode}.shell_navigation_remains_available_and_same_document",
            shell_stays and same_document,
            {"labels": labels, "marker": final_marker},
        )

        def state_ok(state: Any, active: str, body: str, alert: str | None) -> bool:
            if (
                not isinstance(state, dict)
                or state.get("shell") is not True
                or state.get("loading") is True
            ):
                return False
            alerts = state.get("alerts") if isinstance(state.get("alerts"), list) else []
            if active.lower() not in str(state.get("active", "")).lower():
                return False
            if alert is None:
                return bool(re.search(body, str(state.get("mainText", "")))) and not alerts
            return len(alerts) == 1 and alert in str(alerts[0])

        if mode == "none":
            sequence_ok = (
                state_ok(item.get("initial"), "alpha", r"ALPHA", None)
                and state_ok(item.get("afterSwitch"), "beta", r"BETA", None)
                and state_ok(item.get("afterReturn"), "alpha", r"ALPHA", None)
            )
            report.add(
                "browser.fault.none.control_both_real_views_normal_and_switchable",
                sequence_ok,
                {
                    "initial": item.get("initial"),
                    "afterSwitch": item.get("afterSwitch"),
                    "afterReturn": item.get("afterReturn"),
                },
            )
        elif mode == "alpha":
            injected = "VERIFY91_INJECTED_FAULT_sample-alpha"
            sequence_ok = (
                state_ok(item.get("initial"), "alpha", "", injected)
                and state_ok(item.get("afterSwitch"), "beta", r"BETA", None)
                and state_ok(item.get("afterReturn"), "alpha", "", injected)
                and state_ok(item.get("afterFaultAgain"), "beta", r"BETA", None)
            )
            report.add(
                "browser.fault.alpha.throwing_alpha_view_isolated_beta_stays_usable_and_return_isolated",
                sequence_ok,
                {
                    "initial": item.get("initial"),
                    "afterSwitch": item.get("afterSwitch"),
                    "afterReturn": item.get("afterReturn"),
                    "afterFaultAgain": item.get("afterFaultAgain"),
                },
            )
        else:
            injected = "VERIFY91_INJECTED_FAULT_sample-beta"
            sequence_ok = (
                state_ok(item.get("initial"), "alpha", r"ALPHA", None)
                and state_ok(item.get("afterSwitch"), "beta", "", injected)
                and state_ok(item.get("afterReturn"), "alpha", r"ALPHA", None)
            )
            report.add(
                "browser.fault.beta.throwing_beta_view_isolated_alpha_stays_usable",
                sequence_ok,
                {
                    "initial": item.get("initial"),
                    "afterSwitch": item.get("afterSwitch"),
                    "afterReturn": item.get("afterReturn"),
                },
            )
    check_contract(report, contract_meta)


def browser_checks(root: Path, report: Report) -> None:
    """Execute real build preview and harness in real Chromium."""
    npm = shutil.which("npm")
    node = shutil.which("node")
    browser = find_browser()
    if not npm or not node:
        report.add("browser.runtime_tools_available", False, {"npm": npm, "node": node})
        return
    if browser is None:
        report.add(
            "browser.chromium_available", False, "set SE_VERIFY_BROWSER to a Chromium executable"
        )
        return
    report.add("browser.chromium_available", True, str(browser))
    preview: dict[str, Any] | None = None
    harness_server: http.server.ThreadingHTTPServer | None = None
    browser_process: subprocess.Popen[bytes] | None = None
    temp: Path | None = None
    profile: Path | None = None
    attached_port: int | None = None
    attached_target = ""
    try:
        preview = start_preview(root, npm)
        report.add(
            "browser.preview_shell_ready",
            preview["ready"] is True,
            {
                "url": preview["url"],
                "fallback": preview.get("fallback"),
                "logTail": preview["log"][-1200:],
            },
        )
        if not preview["ready"]:
            return
        assets = parse_asset_plan(root, report)
        with ManualTemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            harness_dir = temp
            profile = Path(f"{temp}-profile")
            profile.mkdir()
            ok, bundle_detail = bundle_fixture(root, harness_dir)
            report.add("browser.independent_fixture_bundle_ready", ok, bundle_detail)
            if not ok:
                return
            (harness_dir / "harness.html").write_text(
                '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                "<title>SE91 Independent Fault Harness</title>"
                '<link rel="stylesheet" href="./bundle.css"></head><body>'
                '<div id="root"></div><script src="./bundle.js"></script></body></html>',
                encoding="utf-8",
            )
            handler = functools.partial(QuietHandler, directory=str(harness_dir))
            harness_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            harness_port = int(harness_server.server_address[1])
            thread = threading.Thread(target=harness_server.serve_forever, daemon=True)
            thread.start()
            attached = os.environ.get("SE_VERIFY_CDP_PORT", "").strip()
            if attached:
                attached_port = int(attached)
                cdp_port = attached_port
                attached_target, ws_url = create_attached_page(cdp_port)
            else:
                cdp_port = free_port()
                browser_process = start_browser(browser, profile, cdp_port)
                ws_url = browser_ws_url(cdp_port, time.monotonic() + 25)
            report.add(
                "browser.chromium_cdp_endpoint_ready",
                bool(ws_url),
                {
                    "ws": bool(ws_url),
                    "port": cdp_port,
                    "attached": attached_port is not None,
                },
            )
            if not ws_url:
                return
            config = {
                "wsUrl": ws_url,
                "previewUrl": preview["url"],
                "builtinUrl": preview["url"] + "?suite=builtin",
                "harnessUrl": f"http://127.0.0.1:{harness_port}/harness.html",
            }
            env = runtime_env({"SE91_CDP_CONFIG": json.dumps(config)})
            code, output = run_command(
                [node, str(SCRIPT_DIR / "ticket_91_driver.mjs")], root, 150, env
            )
            match = re.search(
                r"@@V91_JSON_BEGIN@@\s*(\{.*\})\s*@@V91_JSON_END@@", output, re.DOTALL
            )
            if code != 0 or not match:
                report.add(
                    "browser.driver_output_parseable",
                    False,
                    {"exit": code, "output": output[-4000:]},
                )
                return
            try:
                parsed = json.loads(match.group(1))
            except ValueError as exc:
                report.add(
                    "browser.driver_output_parseable",
                    False,
                    {"error": str(exc), "output": output[-2000:]},
                )
                return
            report.add(
                "browser.driver_output_parseable", True, {"exit": code, "bytes": len(output)}
            )
            evaluate_browser(
                report,
                parsed,
                assets,
                {"preview": int(preview["port"]), "harness": harness_port, "cdp": cdp_port},
            )
    except Exception as exc:  # noqa: BLE001 - report an unexpected orchestration failure as a red check
        report.add(
            "browser.orchestration_completed",
            False,
            f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-3000:]}",
        )
    finally:
        if browser_process is not None:
            kill_process_tree(browser_process)
        if attached_port is not None:
            close_attached_page(attached_port, attached_target)
        if harness_server is not None:
            harness_server.shutdown()
            harness_server.server_close()
        stop_preview(preview)
        if temp is not None:
            time.sleep(0.5)
            shutil.rmtree(temp, ignore_errors=True)
        if profile is not None:
            shutil.rmtree(profile, ignore_errors=True)
        print(
            f"INFO browser.cleanup_complete preview_port={preview['port'] if preview else None}",
            flush=True,
        )


def run_gates(root: Path, report: Report) -> None:
    """Run the formal build/type/test/format gates without skipping e2e."""
    npm = shutil.which("npm")
    npx = shutil.which("npx")
    uv = shutil.which("uv")
    if not npm or not npx or not uv:
        report.add("gates.toolchain_available", False, {"npm": npm, "npx": npx, "uv": uv})
        return
    gates: list[tuple[str, list[str], int]] = [
        ("gate.ui.build", [npm, "--prefix", "src/ui", "run", "build"], 240),
        ("gate.ui.test", [npm, "--prefix", "src/ui", "test"], 420),
        ("gate.ui.tsc", [npx, "tsc", "--noEmit"], 240),
        ("gate.ruff.check", [uv, "run", "ruff", "check", "."], 180),
        ("gate.ruff.format", [uv, "run", "ruff", "format", "--check", "."], 180),
        ("gate.mypy", [uv, "run", "mypy", "src/se"], 300),
        ("gate.pytest", [uv, "run", "pytest", "-q"], 600),
    ]
    env = runtime_env()
    for gate_id, command, timeout in gates:
        print(f"\n===== {gate_id}: {' '.join(command)} =====", flush=True)
        started = time.monotonic()
        gate_cwd = root / "src/ui" if gate_id == "gate.ui.tsc" else root
        try:
            code, output = run_command(command, gate_cwd, timeout, env)
        except OSError as exc:
            code, output = 127, f"{type(exc).__name__}: {exc}"
        elapsed = time.monotonic() - started
        print(output, end="" if output.endswith("\n") else "\n", flush=True)
        print(f"===== {gate_id} exit={code} elapsed={elapsed:.1f}s =====", flush=True)
        report.add(
            gate_id, code == 0, {"exit": code, "elapsed": round(elapsed, 1), "tail": output[-600:]}
        )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-gates",
        action="store_true",
        help="debug/mutation only: skip formal build/test/lint/pytest gates",
    )
    parser.add_argument(
        "--root", type=Path, default=WORKTREE, help="target checkout (default: this #91 worktree)"
    )
    args = parser.parse_args()
    root = args.root.resolve()
    report = Report()
    started = time.monotonic()
    print(f"VERIFY91 root={root} base={BASE} skip_gates={args.skip_gates}", flush=True)
    static_checks(root, report)
    if not args.skip_gates:
        run_gates(root, report)
    else:
        print("INFO gates skipped by --skip-gates (debug or manual mutation only)", flush=True)
    browser_checks(root, report)
    failures = report.failed()
    total = len(report.results)
    elapsed = time.monotonic() - started
    print(
        f"SUMMARY ticket_91 PASS={total - failures} FAIL={failures} TOTAL={total} "
        f"SKIP_GATES={args.skip_gates} elapsed={elapsed:.1f}s",
        flush=True,
    )
    if failures:
        print(
            "FAILED_CHECKS " + ", ".join(check_id for check_id, ok, _ in report.results if not ok),
            flush=True,
        )
        return 1
    print("VERIFY_91_OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
