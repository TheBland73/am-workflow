#!/usr/bin/env python
"""Acceptance script for #23 roles-loader (D-098: written by the non-implementer).

Run from the repository root::

    uv run python tools/verify/ticket_23.py

On unmodified ``main`` this script must fail with an ``AssertionError`` because
``roles/`` does not exist yet; it must never leak ``FileNotFoundError`` or
``ImportError``.  The assertions below cover the ticket's acceptance:

1. ``roles/`` has exactly the eight lower-case role directories (#44a / D-105
   added the eighth role ``evaluator``; the original seven remain).
2. Every directory contains ``role.yaml`` / ``prompt.md`` / ``output.schema.json``.
3. ``se.roles.load_roles()`` returns a dict keyed by role code.
4. Six single-point mutations of a temporary ``roles/`` copy are rejected:
   unknown field, unknown capability, ``harness`` on a ``direct`` role, a
   ``cli`` role without ``harness`` and without ``default_harness``, unknown
   input slice, unknown output type.
5. The six document planning system prompts are byte-identical (after
   line-ending / trailing-whitespace normalisation) to the pre-migration
   baseline, and each one appears verbatim in at least one ``roles/*/prompt.md``.
   (The old single-shot ``P-DISCUSSION`` document prompt is superseded by the
   per-speech discussion protocol in #38/#39a and is intentionally removed.)
"""

from __future__ import annotations

import hashlib
import inspect
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "roles"

EXPECTED_ROLES = (
    "architect",
    "coder",
    "evaluator",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
)
ROLE_FILES = ("role.yaml", "prompt.md", "output.schema.json")

#: SHA-256 of the six document planning system prompts produced by
#: ``se.runtime.planning_request`` immediately before #23's migration.  The
#: normalisation function is :func:`_normalize`; the baseline is frozen here so
#: the implementation cannot silently reword a prompt while moving it to
#: ``roles/*/prompt.md`` (acceptance e).  ``P-DISCUSSION`` is no longer a
#: single-shot document prompt under the #38/#39a discussion protocol.
BASELINE_SHA256 = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
    # #69/#75 reworded P-SPEC / P-DESIGN / P-TEST / P-TASK
    # to be project-agnostic; these frozen digests were updated with that
    # deliberate prompt-contract change (the two untouched prompts still match
    # the pre-migration baseline).
    "P-SPEC": "d64eeec65b7f9997b71086c04ee3a05e1b6c8db4504c0192a5723e66d3fbd2b2",
    # #32e6c51 expanded the design prompt after #79; the baseline had drifted.
    "P-DESIGN": "e789c1a3193b7cb2d9ca11d2ff3ea1ef3489e38827c12d40e2831f9f3a80d68b",
    "P-TEST": "c433fbd9fa31f66a500926243e8b0683b7160f712d6f38e281418b1d3165b26d",
    # #273 added the optional change-type to the task.md contract.
    "P-TASK": "8bbcafdd0baa169fa22ce38819c48ae0f5fb2f3d76840a6119585557517cc225",
}


def _normalize(text: str) -> str:
    """Normalise line endings and trailing whitespace for a stable digest."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip("\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _set_top_level_block(text: str, key: str, block: str) -> str:
    """Replace a top-level YAML key and its block with *block*.

    The verify script deliberately does not add a YAML dependency; the real
    ``role.yaml`` files are top-level mappings, so a line-oriented replacement
    is sufficient and keeps the script runnable with the repository's current
    dependencies.
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        line = lines[i]
        if not replaced and re.match(rf"^{re.escape(key)}\s*:", line):
            out.append(block.rstrip("\n"))
            i += 1
            while i < len(lines):
                nxt = lines[i]
                # Indented scalars / mappings, blank lines, and indentation-less
                # sequences (``- item`` at column 0) belong to the old block.
                if nxt.strip() == "" or nxt[0] in " \t-":
                    i += 1
                    continue
                break
            replaced = True
            continue
        out.append(line)
        i += 1
    if not replaced:
        out.append(block.rstrip("\n"))
    return "\n".join(out).rstrip("\n") + "\n"


def _remove_top_level_block(text: str, key: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    removed = False
    while i < len(lines):
        line = lines[i]
        if not removed and re.match(rf"^{re.escape(key)}\s*:", line):
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "" or nxt[0] in " \t-":
                    i += 1
                    continue
                break
            removed = True
            continue
        out.append(line)
        i += 1
    return "\n".join(out).rstrip("\n") + "\n"


def _role_yaml(role: str) -> str:
    return (ROLES / role / "role.yaml").read_text(encoding="utf-8")


def _mutated_copy(tmp: Path, role: str, new_yaml: str) -> Path:
    target = tmp / "roles"
    shutil.copytree(ROLES, target)
    (target / role / "role.yaml").write_text(new_yaml, encoding="utf-8")
    return target


def _expect_rejected(
    load_roles: Any,
    label: str,
    role: str,
    new_yaml: str,
    *,
    default_harness: str | None,
) -> None:
    with tempfile.TemporaryDirectory(prefix="se-role-neg-") as raw_tmp:
        target = _mutated_copy(Path(raw_tmp), role, new_yaml)
        try:
            load_roles(root=target, default_harness=default_harness)
        except Exception as exc:  # noqa: BLE001 - any startup rejection counts
            print(f"OK negative {label}: {type(exc).__name__}: {exc}")
            return
    raise AssertionError(f"负面用例未抛错：{label}（{role}/role.yaml 应被启动校验拒绝）")


def main() -> int:
    # 6 (first): unmodified main has no roles/ at all.  Check this before any
    # import so a missing package cannot surface as ImportError.
    _assert(ROLES.is_dir(), "#23 未实现：仓库根 roles/ 不存在")

    dirs = sorted(path.name for path in ROLES.iterdir() if path.is_dir())
    _assert(
        dirs == list(EXPECTED_ROLES),
        f"roles/ 子目录必须恰好是 {', '.join(EXPECTED_ROLES)}；实际：{dirs}",
    )
    print(f"OK roles/ 目录：{', '.join(dirs)}")

    for role in EXPECTED_ROLES:
        for filename in ROLE_FILES:
            path = ROLES / role / filename
            _assert(path.is_file(), f"缺少文件：{path.relative_to(ROOT)}")
    print("OK 每个角色目录含 role.yaml / prompt.md / output.schema.json")

    try:
        from se.roles import load_roles
    except ImportError as exc:
        raise AssertionError(
            "#23 未实现：se.roles.load_roles 不可用（加载器应位于 "
            f"src/se/roles/__init__.py）：{exc}"
        ) from None

    try:
        inspect.signature(load_roles).bind(root=ROLES, default_harness="claude")
    except TypeError as exc:
        raise AssertionError(
            "load_roles 必须接受 root= 与 default_harness= 关键字参数（verify 用临时 "
            f"roles/ 副本做负面用例）：{exc}"
        ) from None

    loaded = load_roles()
    _assert(isinstance(loaded, dict), f"load_roles() 必须返回 dict；实际：{type(loaded).__name__}")
    _assert(
        set(loaded) == set(EXPECTED_ROLES),
        f"load_roles() 的键必须是八角色代码；实际：{sorted(loaded)}",
    )
    print(f"OK load_roles()：{len(loaded)} 个角色")

    # Six independent negative cases (acceptance c/d).
    pm_yaml = _role_yaml("pm")
    coder_yaml = _role_yaml("coder")

    _expect_rejected(
        load_roles,
        "unknown field",
        "pm",
        pm_yaml.rstrip("\n") + "\nfoo: 1\n",
        default_harness="claude",
    )
    _expect_rejected(
        load_roles,
        "unknown capability",
        "pm",
        _set_top_level_block(pm_yaml, "capabilities", "capabilities:\n  - fs:exec"),
        default_harness="claude",
    )
    _expect_rejected(
        load_roles,
        "harness on direct role",
        "pm",
        _set_top_level_block(pm_yaml, "harness", "harness: claude"),
        default_harness="claude",
    )
    _expect_rejected(
        load_roles,
        "cli role without harness or default_harness",
        "coder",
        _remove_top_level_block(coder_yaml, "harness"),
        default_harness=None,
    )
    _expect_rejected(
        load_roles,
        "unknown input slice",
        "pm",
        _set_top_level_block(pm_yaml, "inputs", "inputs:\n  - name: files"),
        default_harness="claude",
    )
    _expect_rejected(
        load_roles,
        "unknown output type",
        "pm",
        _set_top_level_block(pm_yaml, "outputs", "outputs:\n  - code"),
        default_harness="claude",
    )

    # Acceptance e: the prompts moved to roles/*/prompt.md must still be the
    # exact system prompts the model received before the migration.
    try:
        from se.runtime import planning_request
    except ImportError as exc:
        raise AssertionError(
            "#23 未实现：se.runtime.planning_request 不可用，无法核对迁移前后的 "
            f"system prompt：{exc}"
        ) from None

    prompt_files = sorted(ROLES.glob("*/prompt.md"))
    prompt_texts = [_normalize(path.read_text(encoding="utf-8")) for path in prompt_files]
    _assert(prompt_texts, "roles/*/prompt.md 为空")

    for task_id, expected_sha in BASELINE_SHA256.items():
        system = _normalize(planning_request(task_id)["system"])
        actual_sha = _sha256(system)
        _assert(
            actual_sha == expected_sha,
            f"{task_id} 的 system prompt 与迁移前不一致：sha256 {actual_sha} != {expected_sha}",
        )
        _assert(
            any(system in text for text in prompt_texts),
            f"{task_id} 的 system prompt 没有逐字出现在任何 roles/*/prompt.md",
        )
        print(f"OK prompt {task_id} sha256={actual_sha[:12]}…")

    print(f"OK #23 roles={len(loaded)} prompts={len(BASELINE_SHA256)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
