"""Shared command parsing helpers for probe execution and static validation.

``ProbeRunner`` splits a ``test.md`` command with :func:`split_command` before
executing it.  The C-domain schema checks and the planning gate use the same
helpers to extract inline ``python -c`` code, so static validation can never
drift from runtime command semantics.
"""

from __future__ import annotations

import re
import shlex
import sys

#: A TC block heading: ``### TC-<id>`` with no trailing prose.
_TC_HEADING = re.compile(r"^###\s+(TC-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\s*$")
#: A known TC field line; any other non-heading line continues the active field.
_FIELD = re.compile(r"^(requirement|preconditions|input|expected|deploy_cmd|probe_cmd)\s*:\s?(.*)$")
#: Python executable basenames (``python``, ``python3``, ``python3.13``, ``pythonw``).
_PYTHON_BASENAME = re.compile(r"^pythonw?(?:\d+(?:\.\d+)*)?$")


def parse_blocks(text: str) -> dict[str, dict[str, str]]:
    """Map ``TC-<id>`` to its fields; non-field lines continue the active field.

    A long ``probe_cmd`` may be written as a single-line ``python -c "..."`` or
    as a first line followed by Python continuation lines until the next known
    field line or TC heading.  Continuation lines keep their newlines so the
    quoted code stays valid Python for ``python -c`` while ``shlex`` parses it
    as one argv item.
    """
    blocks: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    active: str | None = None
    lines: list[str] = []

    def flush() -> None:
        nonlocal active, lines
        if current is not None and active is not None:
            current[active] = "\n".join(lines).strip()
        active = None
        lines = []

    for raw in text.splitlines():
        line = raw.rstrip("\r")
        heading = _TC_HEADING.match(line)
        if heading is not None:
            flush()
            current = blocks.setdefault(heading.group(1), {})
            continue
        if line.startswith("### "):
            flush()
            current = None
            continue
        if current is None:
            continue
        field = _FIELD.match(line)
        if field is not None:
            flush()
            active = field.group(1)
            lines = [field.group(2).strip()]
            continue
        if active is not None:
            lines.append(line)
    flush()
    return blocks


_SHELL_OPERATORS = frozenset("|&;<>")


def _split_windows(command: str) -> tuple[list[str] | None, str | None]:
    """Tokenize the supported Windows argv subset without invoking a shell.

    Backslash runs before ``"`` follow Windows argv rules (pairs collapse to
    literal backslashes; an odd trailing backslash escapes the quote). Other
    backslashes, including unquoted native paths, stay literal. Single quotes
    group an argument for compatibility with existing ``python -c '...'``
    fixtures when they wrap a whole argument (``-c 'pass'``); apostrophes in
    the middle of an unquoted token (``O'Brien``, ``rock'n'roll``) are literal
    characters. Operators outside quotes are rejected instead of becoming argv
    items that a child could silently ignore.
    """
    tokens: list[str] = []
    buf: list[str] = []
    started = False
    quote: str | None = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote is None:
            if ch.isspace():
                if started:
                    tokens.append("".join(buf))
                    buf = []
                    started = False
                i += 1
                continue
            if ch == '"':
                quote = ch
                started = True
                i += 1
                continue
            if ch == "'":
                if started:
                    # A bare apostrophe is ordinary Windows argv data.  Only a
                    # leading quote opts into the legacy whole-token wrapper;
                    # otherwise ``O'Brien`` pairs with a later apostrophe and
                    # swallows whitespace between native argv items.
                    buf.append(ch)
                else:
                    quote = ch
                    started = True
                i += 1
                continue
            if ch in _SHELL_OPERATORS:
                return None, (
                    f"unsupported shell operator {ch!r} outside quotes; "
                    "pass an explicit argv executable and arguments instead"
                )
            if ch == "\\":
                j = i
                while j < len(command) and command[j] == "\\":
                    j += 1
                count = j - i
                if j < len(command) and command[j] == '"':
                    started = True
                    buf.append("\\" * (count // 2))
                    if count % 2:
                        buf.append('"')
                        i = j + 1
                    else:
                        i = j
                    continue
                buf.append("\\" * count)
                started = True
                i = j
                continue
            buf.append(ch)
            started = True
            i += 1
            continue
        if quote == '"':
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "\\":
                j = i
                while j < len(command) and command[j] == "\\":
                    j += 1
                count = j - i
                if j < len(command) and command[j] == '"':
                    buf.append("\\" * (count // 2))
                    if count % 2:
                        buf.append('"')
                    else:
                        quote = None
                    i = j + 1
                    continue
                buf.append("\\" * count)
                i = j
                continue
            buf.append(ch)
            i += 1
            continue
        # Single-quoted compatibility argument: each character stays literal
        # until the matching single quote (Windows paths inside keep '\').
        if ch == "'":
            quote = None
        else:
            buf.append(ch)
        i += 1
    if quote is not None:
        return None, f"command has an unclosed {quote} quote"
    if started:
        tokens.append("".join(buf))
    if not tokens:
        return None, "command is empty"
    return tokens, None


def _posix_command_error(command: str) -> str | None:
    """Reject unquoted shell operators and report quote/tokenization errors."""
    quote: str | None = None
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            continue
        if ch == "\\":
            escaped = True
            continue
        if quote == '"':
            if ch == '"':
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch in _SHELL_OPERATORS:
            return (
                f"unsupported shell operator {ch!r} outside quotes; "
                "pass an explicit argv executable and arguments instead"
            )
    if quote is not None:
        return f"command has an unclosed {quote} quote"
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        return "command has unmatched quotes or a trailing escape"
    return None if argv else "command is empty"


def command_error(command: str) -> str | None:
    """Return a safe, argument-free reason why *command* cannot be executed."""
    if not command.strip():
        return "command is empty"
    if sys.platform == "win32":
        _, error = _split_windows(command)
        return error
    return _posix_command_error(command)


def split_command(command: str) -> list[str] | None:
    """Split one command line into argv without a shell (quotes and spaces kept).

    POSIX ``shlex`` treats ``\\`` as an escape, which silently mangles unquoted
    Windows paths (``C:\\Python313\\python.exe`` -> ``C:Python313python.exe``).
    On Windows split in non-POSIX mode so separators survive, then remove the
    surrounding quotes that mode leaves on quoted arguments.
    """
    if command_error(command) is not None:
        return None
    if sys.platform == "win32":
        argv, _ = _split_windows(command)
        return argv
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        return None
    return argv or None


def _is_python_executable(token: str) -> bool:
    basename = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if basename.endswith(".exe"):
        basename = basename[: -len(".exe")]
    return _PYTHON_BASENAME.fullmatch(basename) is not None


def inline_python_code(command: str) -> str | None:
    """Return the code argument of an inline ``python [-<opts>] -c <code>`` command.

    Uses :func:`split_command` — the exact argv ``ProbeRunner`` executes — so
    quoted code, executable paths and multiline continuations are extracted
    identically.  Returns ``None`` for non-Python commands, ``-m`` / script
    invocations and commands without ``-c``.
    """
    argv = split_command(command)
    if argv is None or not _is_python_executable(argv[0]):
        return None
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg == "-c":
            return argv[index + 1] if index + 1 < len(argv) else None
        if arg in {"-m", "-", "--"} or not arg.startswith("-"):
            return None
        if arg in {"-W", "-X"}:
            index += 2
            continue
        index += 1
    return None


def python_syntax_error(command: str) -> str | None:
    """Statically compile inline ``python -c`` code; return a message on SyntaxError.

    Only ``compile`` runs — no ``exec``, subprocess, network or model.  Commands
    that are not inline Python return ``None`` (no false positives).
    """
    code = inline_python_code(command)
    if code is None:
        return None
    try:
        compile(code, "<test-probe>", "exec")
    except SyntaxError as exc:
        detail = exc.msg or str(exc)
        where = f" (line {exc.lineno})" if exc.lineno else ""
        return f"Python syntax error: {detail}{where}"
    return None
