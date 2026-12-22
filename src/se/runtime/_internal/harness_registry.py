"""Registered CLI harness adapters (D-010 / D-111 / #153).

One :class:`HarnessSpec` per registered harness owns everything that differs
between harnesses: headless argv, the stdin-prompt contract, the model flag,
the neutral-capability mapping, version probing and the minimum supported
version, stdout result parsing, child-environment scrubbing and per-ticket
log/session arguments.  Adding a harness is adding a spec here (plus its
capability mapper in :mod:`capabilities`) and tests/docs; the orchestrator does
not change (B0: "加 harness = 加 adapter").

The public entry points live in :mod:`se.runtime`: ``harness_names()``,
``HarnessError`` and ``CliAgentExecutor.preflight()``.  Everything here is
internal except :class:`HarnessError`, which the runtime package root re-exports.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .capabilities import (
    capabilities_to_claude_args,
    capabilities_to_dsh_args,
    capabilities_to_pi_args,
)

#: Keys of the unified output envelope (D-026).  ``result.json`` may carry a
#: partial envelope so status derivation can name the missing keys; stdout
#: fallback (``extract_envelope``) requires the complete four-key envelope so a
#: fragment of prose/JSON is never mistaken for the final result (#153 / D-116).
_ENVELOPE_KEYS = frozenset({"files_modified", "evidence", "payload", "self_report"})

#: First ``major.minor.patch`` token in a ``--version`` reply; a pre-release or
#: build suffix (``0.3.0-rc.3``) is kept in the recorded string and ignored for
#: the minimum-version comparison.
_VERSION_TOKEN = re.compile(r"(?<![\d.])(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z][0-9A-Za-z.-]*)?")
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_FENCE = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.DOTALL | re.IGNORECASE)

#: Bound for the install/version probe; a harness that cannot print its version
#: quickly is treated as unversioned rather than blocking the run indefinitely.
_PROBE_TIMEOUT_S = 15.0

#: Host model overrides that must never leak into any harness child (#27): a
#: child inheriting the host's Claude model aliases rejects the role's model.
BASE_SCRUBBED_ENV = frozenset(
    {
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
    }
)

#: Host DSH session/permission variables that must not leak into a headless DSH
#: child (#153); the child starts its own session and its permission mode must
#: come from the adapter's ``--permission-mode`` capability mapping, never from
#: an inherited ambient override.  ``DSH_HOME`` and credential variables stay so
#: the child reaches the operator's profile and provider.
DSH_SESSION_ENV = frozenset(
    {
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "DSH_PROFILE_DIR",
        "DSH_SHELL",
        "DSH_WEB_URL",
        "DSH_PERMISSION_MODE",
    }
)


class HarnessError(RuntimeError):
    """A registered (or explicit) harness cannot be used (#153).

    ``kind`` is the closed taxonomy documented in ``docs/harness-adapters.md``:
    ``not_installed`` (executable not resolvable), ``version_incompatible``
    (``--version`` below the harness minimum) and ``launch_failed`` (the child
    could not be spawned at start time).
    """

    KINDS = frozenset({"not_installed", "version_incompatible", "launch_failed"})

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        harness: str | None = None,
        executable: str | None = None,
        version: str | None = None,
    ) -> None:
        if kind not in self.KINDS:
            raise ValueError(f"未知的 HarnessError.kind：{kind!r}")
        super().__init__(message)
        self.kind = kind
        self.harness = harness
        self.executable = executable
        self.version = version


@dataclass(frozen=True)
class HarnessSpec:
    """Everything that differs between registered CLI harnesses (#153)."""

    name: str
    #: ``[harness]`` config keys for the executable / appended argv.
    bin_key: str
    args_key: str
    #: Registered headless flags placed before operator ``*_args``.
    headless_args: tuple[str, ...]
    #: Neutral-capability mapper (``capabilities.py``).
    capability_args: Callable[[Iterable[str]], list[str]]
    #: Extract the unified envelope from stdout when ``result.json`` is absent.
    parse_stdout: Callable[[str | None], Any]
    #: Flag carrying the role's ``model.cli``; ``None`` when the harness has no
    #: model flag (DSH takes its model from the DSH profile instead).
    model_flag: str | None
    #: Minimum supported version, compared on the numeric core tuple.
    min_version: tuple[int, int, int]
    min_version_text: str
    version_args: tuple[str, ...] = ("--version",)
    scrub_env: frozenset[str] = frozenset()
    #: Per-ticket argv appended at run time (log/session/result directories).
    run_args: Callable[[Path, Sequence[str]], Sequence[str]] | None = None
    note: str = ""


# --------------------------------------------------------------------------- #
# stdout / text parsing
# --------------------------------------------------------------------------- #


def loads_json(text: str | None) -> Any:
    """Parse JSON, tolerating a banner before the last object line."""
    if not text:
        return None
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except ValueError:
        for line in reversed(stripped.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _jsonl_events(stdout: str | None) -> list[Mapping[str, Any]]:
    """Return every JSON-object line of a ``--json`` NDJSON reply in order."""
    events: list[Mapping[str, Any]] = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, Mapping):
            events.append(value)
    return events


def _assistant_text(message: Any) -> str:
    """Flatten the ``text`` blocks of an assistant message (pi event shape)."""
    if not isinstance(message, Mapping):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, Mapping) or block.get("type") != "text":
                continue
            text = block.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text)
    return "\n".join(parts)


def _envelope_of(value: Any, *, depth: int) -> Mapping[str, Any] | None:
    """Return the complete unified envelope carried by *value*, or ``None``.

    Only all four envelope keys are accepted on the stdout fallback path; a
    partial mapping (allowed in ``result.json``) is not a usable final result.
    """
    if isinstance(value, Mapping):
        inner = value.get("envelope")
        if isinstance(inner, Mapping) and _ENVELOPE_KEYS <= set(inner):
            return inner
        if _ENVELOPE_KEYS <= set(value):
            return value
        return None
    if isinstance(value, str) and depth < 2:
        return extract_envelope(value, depth=depth + 1)
    return None


def extract_envelope(text: str | None, *, depth: int = 0) -> Mapping[str, Any] | None:
    """Extract a unified envelope from free-form final-answer text.

    Handles a bare JSON object, a fenced ``json`` block, and a JSON object
    embedded in prose (the last parseable object wins).  Only objects carrying
    the complete four-key unified envelope are accepted, so unrelated JSON or a
    partial fragment in the final answer is never mistaken for the result.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    stripped = text.strip()
    envelope = _envelope_of(loads_json(stripped), depth=depth)
    if envelope is not None:
        return envelope
    for block in _FENCE.findall(stripped):
        envelope = _envelope_of(loads_json(block.strip()), depth=depth)
        if envelope is not None:
            return envelope
    decoder = json.JSONDecoder()
    objects: list[Any] = []
    index = 0
    while True:
        position = stripped.find("{", index)
        if position < 0:
            break
        try:
            value, end = decoder.raw_decode(stripped, position)
        except ValueError:
            index = position + 1
            continue
        objects.append(value)
        index = max(end, position + 1)
    for value in reversed(objects):
        envelope = _envelope_of(value, depth=depth)
        if envelope is not None:
            return envelope
    return None


def as_bare_envelope(loaded: Any) -> Mapping[str, Any] | None:
    """Accept the bare unified envelope the stdin prompt asks for (D-026).

    A stdin harness is told to write ``{files_modified, evidence, payload,
    self_report}`` directly to ``result.json``; only the argv-path contract uses
    the ``{"envelope": ...}`` wrapper.  A partial envelope is still returned so
    contract derivation can name the missing keys.
    """
    if isinstance(loaded, Mapping) and _ENVELOPE_KEYS & set(loaded):
        return loaded
    return None


def result_from_claude_stdout(stdout: str | None) -> Any:
    """Extract the final result from a ``claude --output-format json`` reply.

    Kept byte-for-byte compatible with the v1 parser (#153): the reply may wrap
    the envelope under ``envelope`` or carry it as a JSON string in ``result``.
    """
    reply = loads_json(stdout)
    if not isinstance(reply, Mapping):
        return None
    envelope = reply.get("envelope")
    if isinstance(envelope, Mapping):
        return envelope
    result = reply.get("result")
    if isinstance(result, str):
        parsed = loads_json(result)
        if isinstance(parsed, Mapping):
            inner = parsed.get("envelope")
            return inner if isinstance(inner, Mapping) else parsed
    return result


def result_from_pi_stdout(stdout: str | None) -> Any:
    """Extract the envelope from a ``pi --mode json`` JSONL event stream.

    Only the **last assistant message** of the stream is considered: later
    ``message_end`` / ``turn_end`` messages (and the assistant entries of
    ``agent_end.messages``) replace earlier ones in stream order.  An envelope
    printed in an earlier assistant message (a plan, a quoted example, a
    retracted draft) must never become the ticket result (#153 / D-116); tool
    events and streaming ``message_update`` events are ignored.
    """
    final_text: str | None = None
    for event in _jsonl_events(stdout):
        kind = event.get("type")
        if kind in {"message_end", "turn_end"}:
            message = event.get("message")
            if isinstance(message, Mapping) and message.get("role") == "assistant":
                final_text = _assistant_text(message)
        elif kind == "agent_end":
            messages = event.get("messages")
            if isinstance(messages, list):
                for message in messages:
                    if isinstance(message, Mapping) and message.get("role") == "assistant":
                        final_text = _assistant_text(message)
    if final_text is None or not final_text.strip():
        return None
    return extract_envelope(final_text)


def result_from_dsh_stdout(stdout: str | None) -> Any:
    """Extract the envelope from a ``dsh headless --json`` JSONL event stream.

    The last ``final.text`` is the final answer.  Only when a run has **no**
    ``final`` event at all are the streaming ``text`` events concatenated as the
    fallback; an earlier ``text`` event must not win over a final answer that
    lacks an envelope (#153 / D-116).
    """
    last_final_text: str | None = None
    texts: list[str] = []
    has_final = False
    for event in _jsonl_events(stdout):
        kind = event.get("type")
        if kind == "final":
            has_final = True
            text = event.get("text")
            last_final_text = text if isinstance(text, str) else None
        elif kind == "text" and isinstance(event.get("text"), str):
            texts.append(event["text"])
    if has_final:
        return extract_envelope(last_final_text) if last_final_text is not None else None
    if not texts:
        return None
    return extract_envelope("".join(texts))


# --------------------------------------------------------------------------- #
# version probing
# --------------------------------------------------------------------------- #


#: Lines mentioning a host runtime are wrapper banners, not the harness version.
_RUNTIME_LINE_MARKERS = ("node", "python", "npm", "pnpm", "bun", "deno")


def parse_version(text: str | None) -> tuple[str, tuple[int, int, int]] | None:
    """Return ``(recorded_version, numeric_core)`` from a ``--version`` reply.

    Lines mentioning a runtime (``node`` / ``python`` / ``npm`` ...) are treated
    as wrapper banners and skipped, so a wrapper printing
    ``Node v22.19.0\\npi 1.8.0`` records ``1.8.0`` rather than the Node version.
    The first version on the remaining lines wins.  If every line is a runtime
    banner (e.g. a wrapper that only printed ``Node v22.19.0``) the reply is
    unparsable: the banner version is never adopted as the harness version.
    """
    if not text:
        return None
    cleaned = _ANSI_ESCAPE.sub("", text)
    lines = cleaned.splitlines()
    filtered = [
        line
        for line in lines
        if not any(marker in line.lower() for marker in _RUNTIME_LINE_MARKERS)
    ]
    for line in filtered:
        match = _VERSION_TOKEN.search(line)
        if match is not None:
            token = match.group(0)
            return token, (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    return None


def version_core(version: str | None) -> tuple[int, int, int] | None:
    parsed = parse_version(version)
    return None if parsed is None else parsed[1]


def _probe_env(spec: HarnessSpec) -> dict[str, str]:
    scrubbed = BASE_SCRUBBED_ENV | spec.scrub_env
    return {name: value for name, value in os.environ.items() if name not in scrubbed}


def _probe_version(spec: HarnessSpec, executable: str) -> str | None:
    try:
        completed = subprocess.run(
            [executable, *spec.version_args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_PROBE_TIMEOUT_S,
            env=_probe_env(spec),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = _ANSI_ESCAPE.sub("", f"{completed.stdout or ''}\n{completed.stderr or ''}")
    parsed = parse_version(text)
    return None if parsed is None else parsed[0]


def _resolve(token: str) -> tuple[str, bool]:
    """Resolve an executable through PATH/PATHEXT; report whether it exists."""
    found = shutil.which(token)
    if found is not None:
        return found, True
    candidate = Path(token)
    if candidate.is_file():
        return str(candidate), True
    return token, False


def resolve_executable(token: str) -> str:
    """Resolve a harness executable through PATH/PATHEXT (spawn-time argv[0]).

    ``CreateProcess`` only appends ``.exe``: an npm-installed ``claude.CMD`` is
    invisible to ``Popen(["claude", ...])`` but is found by ``shutil.which``.
    """
    return _resolve(token)[0]


def _not_installed_message(spec: HarnessSpec, binary: str) -> str:
    return (
        f"harness {spec.name!r} 不可用（not_installed）：找不到可执行文件 {binary!r}"
        f"（PATH 中未找到）。请安装 {spec.name} 并确保它可执行，"
        f"或在 se.toml 里用 harness.{spec.bin_key} 指定可执行文件路径。"
    )


def _version_message(spec: HarnessSpec, version: str, executable: str) -> str:
    return (
        f"harness {spec.name!r} 不可用（version_incompatible）：当前版本 {version} "
        f"低于最低支持版本 {spec.min_version_text}（要求 >= {spec.min_version_text}；"
        f"可执行文件：{executable}）。请升级 {spec.name} 后重试。"
    )


def probe_harness(harness: str | None, binary: str) -> dict[str, Any]:
    """Run the install/version preflight for a registered or explicit harness.

    Raises :class:`HarnessError` (``not_installed`` / ``version_incompatible``)
    before any run directory or child process exists.  A ``--version`` reply the
    parser cannot understand is recorded as unversioned and does not block
    (fake/wrapped harnesses keep working).
    """
    resolved, exists = _resolve(binary)
    if not exists:
        if harness is None:
            raise HarnessError(
                "not_installed",
                f"harness 可执行文件未找到（not_installed）：{binary!r}。请检查命令路径或 PATH。",
                harness=None,
                executable=binary,
            )
        spec = harness_spec(harness)
        raise HarnessError(
            "not_installed",
            _not_installed_message(spec, binary),
            harness=spec.name,
            executable=binary,
        )
    if harness is None:
        return {
            "harness": None,
            "version": None,
            "executable": resolved,
            "mode": "explicit",
            "min_version": None,
        }
    spec = harness_spec(harness)
    version = _probe_version(spec, resolved)
    core = version_core(version)
    if core is not None and core < spec.min_version:
        raise HarnessError(
            "version_incompatible",
            _version_message(spec, version or "", resolved),
            harness=spec.name,
            executable=resolved,
            version=version,
        )
    return {
        "harness": spec.name,
        "version": version,
        "executable": resolved,
        "mode": "registered",
        "min_version": spec.min_version_text,
    }


# --------------------------------------------------------------------------- #
# per-ticket run arguments
# --------------------------------------------------------------------------- #


def _pi_run_args(log_dir: Path, command: Sequence[str]) -> Sequence[str]:
    """Keep pi's session transcript inside the ticket log directory (#153)."""
    if any(
        token in {"--session-dir", "--no-session"} or token.startswith("--session-dir=")
        for token in command
    ):
        return ()
    return ("--session-dir", str(log_dir / "pi-session"))


def _dsh_run_args(log_dir: Path, command: Sequence[str]) -> Sequence[str]:
    """Allow the DSH child to write ``result.json`` into its log directory.

    DSH headless defaults to the workspace-write sandbox; the result path lives
    outside the worktree, so the ticket log directory is added explicitly.
    """
    del command
    return ("--add-dir", str(log_dir))


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #

_CLAUDE = HarnessSpec(
    name="claude",
    bin_key="claude_bin",
    args_key="claude_args",
    headless_args=("-p", "--output-format", "json", "--permission-mode", "acceptEdits"),
    capability_args=capabilities_to_claude_args,
    parse_stdout=result_from_claude_stdout,
    model_flag="--model",
    min_version=(2, 0, 0),
    min_version_text="2.0.0",
    note="v1 首个 harness（D-010）；前检只做版本记录，兼容下限 2.0.0。",
)

_PI = HarnessSpec(
    name="pi",
    bin_key="pi_bin",
    args_key="pi_args",
    headless_args=("-p", "--mode", "json", "--no-mcp"),
    capability_args=capabilities_to_pi_args,
    parse_stdout=result_from_pi_stdout,
    model_flag="--model",
    min_version=(1, 8, 0),
    min_version_text="1.8.0",
    run_args=_pi_run_args,
    note="pi 1.8.0 headless；--no-mcp 维持 v1 无 MCP 边界（D-041）。",
)

_DSH = HarnessSpec(
    name="dsh",
    bin_key="dsh_bin",
    args_key="dsh_args",
    headless_args=("--profile", "headless", "--json", "--approval-policy", "never"),
    capability_args=capabilities_to_dsh_args,
    parse_stdout=result_from_dsh_stdout,
    model_flag=None,
    min_version=(0, 3, 0),
    min_version_text="0.3.0",
    scrub_env=DSH_SESSION_ENV,
    run_args=_dsh_run_args,
    note="DSH 0.3.0 headless profile；模型由 DSH profile 决定，不注入 --model。",
)

HARNESS_SPECS: dict[str, HarnessSpec] = {spec.name: spec for spec in (_CLAUDE, _PI, _DSH)}


def harness_names() -> tuple[str, ...]:
    """Return the registered harness names in stable (sorted) order."""
    return tuple(sorted(HARNESS_SPECS))


def harness_spec(name: str) -> HarnessSpec:
    """Return the spec for a registered harness name, or raise ``ValueError``."""
    spec = HARNESS_SPECS.get(name)
    if spec is None:
        raise ValueError(f"未注册 harness：{name!r}（已注册：{'、'.join(harness_names())}）")
    return spec


def harness_key(command: str) -> str | None:
    """Map an exact registry name *or* a path to a registered harness name.

    ``harness.pi_bin`` defaults to ``"pi"`` but an operator may set a path such
    as ``C:\\tools\\pi.exe`` or the npm shim ``pi.CMD``; both keep the
    registered headless flags.  A bare unknown name such as ``"codex"`` is
    still rejected at construction.
    """
    if command in HARNESS_SPECS:
        return command
    candidate = Path(command.replace("\\", "/"))
    stem = candidate.stem.lower()
    if stem in HARNESS_SPECS and (
        candidate.parent != Path(".")
        or candidate.suffix.lower() in {".exe", ".cmd", ".bat", ".com"}
    ):
        return stem
    return None


__all__ = [
    "BASE_SCRUBBED_ENV",
    "DSH_SESSION_ENV",
    "HARNESS_SPECS",
    "HarnessError",
    "HarnessSpec",
    "as_bare_envelope",
    "extract_envelope",
    "harness_key",
    "harness_names",
    "harness_spec",
    "loads_json",
    "parse_version",
    "probe_harness",
    "resolve_executable",
    "result_from_claude_stdout",
    "result_from_dsh_stdout",
    "result_from_pi_stdout",
    "version_core",
]
