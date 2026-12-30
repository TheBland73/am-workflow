#!/usr/bin/env python3
"""#64 clean-env-docs 独立黑盒验证（仅标准库）。

验收 BACKLOG #64 与 ``docs/spec-infra.md`` §1.2 / §1.5 / §3.4：

1. 仓库根存在 ``README.md``、``docs/QUICKSTART.md``、``.python-version``，
   且 ``.python-version`` 只有一行 ``3.13``。
2. 两份文档（内容可分摊）写明前置：Python 3.13、uv、Node 22。
3. 真实命令与仓库一致：``uv sync --locked``、UI ``npm ci`` / build / test、
   ruff / format / mypy / pytest、UI serve（``--run``，含 ``--port 4173`` 说明）、
   离线 ``uv run se run --idea``。
4. 四条 CLI 命令 ``se run`` / ``se seal <run-id>`` / ``se check <run-id>`` /
   ``se gc`` 均在文档出现；``se --help`` 的实际子命令集合包含这四条且全部见于文档。
5. ``SE_PROVIDER`` 显式开关：默认离线 / 确定性、不联网、不需要 key；
   仅 ``SE_PROVIDER=1``（true/yes/on 可选说明）进入真实模型并通过环境变量提供 key；
   文档不得宣称默认走付费 / 联网模型，也不得让默认流程设置真实 provider/key。
6. 文档与仓库根已提交配置（``se.toml``、``pyproject.toml``、CI workflow）不含
   真实 key / secret（``sk-...``、长 hex/base64、``api_key = "<real>"`` 等）；
   ``DEEPSEEK_API_KEY`` 只能作为环境变量名出现。
7. 所有 fenced shell / 行内命令中调用仓库入口或脚本的命令均合法：
   npm 脚本必须存在于 ``src/ui/package.json``（当前仅 ``build`` / ``serve`` /
   ``test``），``se`` 子命令必须真实存在，脚本路径必须真实存在；
   未实现的 UI ``lint`` / ``typecheck`` / ``gen:check`` 或 ``rust`` 命令
   不得作为当前可用命令宣传（除非明确标注 future / spec gap / 未实现）。

只读、确定性、不联网；不读任何真实 key。当前 #64 未实现时应失败退出 1。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]
README = REPO / "README.md"
QUICKSTART = REPO / "docs" / "QUICKSTART.md"
PYVERSION = REPO / ".python-version"
UI_DIR = REPO / "src" / "ui"
PACKAGE_JSON = UI_DIR / "package.json"
SE_TOML = REPO / "se.toml"
PYPROJECT = REPO / "pyproject.toml"

BASELINE_CLI = ("run", "seal", "check", "gc")
SHELL_LANGS = {
    "",
    "sh",
    "bash",
    "zsh",
    "shell",
    "console",
    "shell-session",
    "powershell",
    "ps",
    "ps1",
    "pwsh",
    "cmd",
    "bat",
    "batch",
    "fish",
    "terminal",
}
NON_SHELL_LANGS = {
    "text",
    "txt",
    "plain",
    "output",
    "json",
    "jsonc",
    "toml",
    "yaml",
    "yml",
    "ini",
    "python",
    "py",
    "typescript",
    "ts",
    "tsx",
    "js",
    "javascript",
    "md",
    "markdown",
    "diff",
    "csv",
    "html",
    "css",
    "sql",
    "xml",
    "log",
}
FUTURE_RE = re.compile(
    r"(?i)\b(?:future|planned|planning|todo|not\s+(?:yet\s+)?implemented|"
    r"not\s+available|unavailable|upcoming|spec\s*gap|roadmap|later)\b|"
    r"尚未实现|未实现|暂未|暂未实现|后续|未来|规划|待实现|规范差距|还没有|暂不支持"
)
PROVIDER_ENABLE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])SE_PROVIDER\s*=\s*[\"']?(?:1|true|yes|on)(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_])(?:ANTHROPIC|DEEPSEEK|OPENAI)_API_KEY\s*="
)
ENV_ONLY_RE = re.compile(
    r"^(?:(?:export|set)\s+)?(?:\$env:)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s;]+)\s*;?\s*$"
)


@dataclass
class Fence:
    source: str
    lang: str
    body: str
    start_line: int
    lead: str = ""
    tail: str = ""


@dataclass
class ProseBlock:
    source: str
    start_line: int
    lines: list[tuple[int, str]] = field(default_factory=list)
    context: str = ""


@dataclass
class InlineSpan:
    source: str
    line_no: int
    span: str
    line: str
    context: str


@dataclass
class Document:
    name: str
    text: str
    fences: list[Fence]
    prose: list[ProseBlock]
    inline: list[InlineSpan]


RESULTS: list[tuple[str, bool, str]] = []


def record(check_id: str, problems: Iterable[str] | None, ok_detail: str) -> None:
    problems = list(problems or [])
    if problems:
        RESULTS.append((check_id, False, "; ".join(problems)))
    else:
        RESULTS.append((check_id, True, ok_detail))


def read_utf8(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def parse_markdown(name: str, text: str) -> Document:
    lines = text.splitlines()
    fences: list[Fence] = []
    masked = [False] * len(lines)
    index = 0
    while index < len(lines):
        match = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})[ \t]*(.*)$", lines[index])
        if not match:
            index += 1
            continue
        marker = match.group(1)
        info = match.group(2).strip()
        lang = info.split()[0].lower() if info else ""
        start = index
        cursor = index + 1
        body: list[str] = []
        close_re = re.compile(
            r"^[ \t]{0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}[ \t]*$"
        )
        while cursor < len(lines) and not close_re.match(lines[cursor]):
            body.append(lines[cursor])
            cursor += 1
        end = cursor if cursor < len(lines) else len(lines) - 1
        lead_lines: list[str] = []
        back = start - 1
        while back >= 0 and len(lead_lines) < 2:
            if lines[back].strip() and not masked[back]:
                lead_lines.append(lines[back])
            back -= 1
        tail_lines: list[str] = []
        forward = end + 1
        while forward < len(lines) and len(tail_lines) < 1:
            if lines[forward].strip():
                tail_lines.append(lines[forward])
                break
            forward += 1
        fences.append(
            Fence(
                source=name,
                lang=lang,
                body="\n".join(body),
                start_line=start + 1,
                lead="\n".join(reversed(lead_lines)),
                tail="\n".join(tail_lines),
            )
        )
        for marked in range(start, min(cursor + 1, len(lines))):
            masked[marked] = True
        index = cursor + 1

    prose: list[ProseBlock] = []
    current_lines: list[tuple[int, str]] = []
    current_start = 0
    previous_line = ""

    def flush_prose() -> None:
        nonlocal current_lines, current_start, previous_line
        if not current_lines:
            return
        block_text = "\n".join(line for _, line in current_lines)
        context = (previous_line + "\n" + block_text) if previous_line else block_text
        prose.append(
            ProseBlock(
                source=name,
                start_line=current_start,
                lines=current_lines,
                context=context,
            )
        )
        previous_line = current_lines[-1][1]
        current_lines = []
        current_start = 0

    for offset, line in enumerate(lines):
        if masked[offset]:
            flush_prose()
            continue
        if not line.strip():
            flush_prose()
            continue
        if not current_lines:
            current_start = offset + 1
        current_lines.append((offset + 1, line))
    flush_prose()

    inline: list[InlineSpan] = []
    for block in prose:
        for line_no, line in block.lines:
            for match in re.finditer(r"`+([^`\n]+)`+", line):
                span = match.group(1).strip()
                if span:
                    inline.append(
                        InlineSpan(
                            source=name,
                            line_no=line_no,
                            span=span,
                            line=line,
                            context=block.context,
                        )
                    )
    return Document(name=name, text=text, fences=fences, prose=prose, inline=inline)


def parse_documents() -> tuple[dict[Path, str], list[Document]]:
    docs: list[Document] = []
    missing: list[Path] = []
    raw: dict[Path, str] = {}
    for path in (README, QUICKSTART):
        text = read_utf8(path) if path.is_file() else None
        if text is None:
            missing.append(path)
            continue
        raw[path] = text
        name = path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else path.name
        docs.append(parse_markdown(name, text))
    return raw, docs


def combined_docs(docs: list[Document]) -> str:
    return "\n\n".join(doc.text for doc in docs)


def get_cli_help() -> tuple[str, list[str], str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["NO_COLOR"] = "1"
    candidates: list[list[str]] = []
    if os.name == "nt":
        exe = REPO / ".venv" / "Scripts" / "se.exe"
    else:
        exe = REPO / ".venv" / "bin" / "se"
    if exe.exists():
        candidates.append([str(exe), "--help"])
    candidates.extend(
        [
            ["uv", "run", "--no-sync", "se", "--help"],
            ["uv", "run", "se", "--help"],
        ]
    )
    errors: list[str] = []
    for command in candidates:
        try:
            proc = subprocess.run(
                command,
                cwd=str(REPO),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                env=env,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{' '.join(command)}: {exc}")
            continue
        if proc.returncode == 0 and "usage:" in proc.stdout:
            output = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
            names: list[str] = []
            match = re.search(r"\{([^}]+)\}", output)
            if match:
                names = [part.strip() for part in match.group(1).split(",") if part.strip()]
            if not names:
                names = [name for name in BASELINE_CLI if re.search(rf"\b{name}\b", output)]
            return output, names, ""
        errors.append(
            f"{' '.join(command)} -> exit {proc.returncode}: "
            f"{(proc.stderr or proc.stdout).strip()[:160]}"
        )
    return "", [], "; ".join(errors)


def load_ui_scripts() -> tuple[set[str], str]:
    text = read_utf8(PACKAGE_JSON)
    if text is None:
        return set(), "src/ui/package.json 不存在或不可读"
    try:
        payload = json.loads(text)
    except ValueError as exc:
        return set(), f"src/ui/package.json 无法解析: {exc}"
    scripts = payload.get("scripts")
    if not isinstance(scripts, dict):
        return set(), "src/ui/package.json 缺少 scripts 对象"
    result: set[str] = set()
    for key, value in scripts.items():
        if isinstance(key, str) and isinstance(value, str) and value.strip():
            result.add(key)
    return result, ""


def load_pyproject_scripts() -> set[str]:
    text = read_utf8(PYPROJECT)
    if not text:
        return set()
    names: set[str] = set()
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[project.scripts]"
            continue
        if in_section:
            match = re.match(r"^([A-Za-z0-9_.-]+)\s*=", stripped)
            if match:
                names.add(match.group(1))
    return names


def has_future_marker(text: str) -> bool:
    return bool(FUTURE_RE.search(text or ""))


def normalize_inline_command(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def split_chains(line: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            buf.append(char)
            if char == "\\" and quote == '"' and index + 1 < len(line):
                buf.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            buf.append(char)
            index += 1
            continue
        two = line[index : index + 2]
        if two in ("&&", "||"):
            parts.append("".join(buf))
            buf = []
            index += 2
            continue
        if char == ";":
            parts.append("".join(buf))
            buf = []
            index += 1
            continue
        if char == "|" and not (index + 1 < len(line) and line[index + 1] == "|"):
            parts.append("".join(buf))
            buf = []
            index += 1
            continue
        buf.append(char)
        index += 1
    parts.append("".join(buf))
    return [part.strip() for part in parts if part.strip()]


def strip_prompts_and_env(command: str) -> str:
    text = command.strip()
    while True:
        before = text
        text = re.sub(r"^(?:\$\s+|PS(?:\s+[^>]*)?>\s+|[A-Za-z]:\\[^>]*>\s+)", "", text)
        text = re.sub(
            r"^(?:\$env:[A-Za-z_][A-Za-z0-9_]*\s*=\s*"
            r"(?:\"[^\"]*\"|'[^']*'|[^\s;]+)\s*;?\s*)+",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"^(?:export|set)\s+(?=[A-Za-z_][A-Za-z0-9_]*=)", "", text, flags=re.IGNORECASE
        )
        text = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s]+)\s+)+", "", text)
        text = text.strip()
        if text == before:
            break
    return text.strip()


def tokenize(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return command.split()


UV_RUN_VALUE_OPTS = {
    "--with",
    "--with-editable",
    "--with-requirements",
    "--python",
    "-p",
    "--directory",
    "--project",
    "--env-file",
    "--group",
    "--extra",
    "--index",
    "--extra-index-url",
    "--find-links",
    "--config-file",
    "--cache-dir",
    "--link-mode",
    "--python-preference",
    "--python-fetch",
    "--resolution",
    "--prerelease",
    "--refresh-package",
    "--constraint",
    "--overrides",
    "--exclude-newer",
    "--fork-strategy",
    "--no-binary",
    "--only-binary",
    "--index-strategy",
    "--keyring-provider",
    "--script",
    "--gui-script",
    "--env",
    "--package",
    "--node",
}

NPM_VALUE_OPTS = {
    "--prefix",
    "-C",
    "--workspace",
    "-w",
    "--userconfig",
    "--globalconfig",
    "--cache",
    "--registry",
    "--tag",
    "--omit",
    "--include",
    "--install-strategy",
    "--location",
    "--loglevel",
}

NPM_BUILTINS = {
    "ci",
    "clean-install",
    "install",
    "i",
    "install-test",
    "it",
    "ls",
    "list",
    "ll",
    "la",
    "version",
    "help",
    "view",
    "info",
    "show",
    "audit",
    "config",
    "cache",
    "pack",
    "publish",
    "exec",
    "x",
    "init",
    "outdated",
    "update",
    "up",
    "upgrade",
    "prune",
    "dedupe",
    "why",
    "explain",
    "fund",
    "doctor",
    "bugs",
    "repo",
    "docs",
    "search",
    "login",
    "logout",
    "whoami",
    "owner",
    "access",
    "token",
    "profile",
    "query",
    "sbom",
    "shrinkwrap",
    "hook",
    "org",
    "team",
    "ping",
    "prefix",
    "root",
    "bin",
    "link",
    "unlink",
    "rebuild",
    "query",
}


def _is_ui_target(prefix: str | None, cwd_ui: bool) -> bool:
    if prefix is None:
        return cwd_ui
    cleaned = prefix.strip().strip("\"'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/") == "src/ui"


def _validate_se_args(
    args: list[str],
    cli_names: set[str],
    future_ok: bool,
    where: str,
) -> list[str]:
    if not args:
        return []
    first = args[0]
    if first in ("-h", "--help"):
        return []
    if first.startswith("-"):
        return [f"{where}: 未知 se 选项 {first!r}"]
    if first not in cli_names:
        if future_ok:
            return []
        return [f"{where}: se 子命令 {first!r} 不存在（实际: {', '.join(sorted(cli_names))}）"]
    return []


def _validate_npm(
    tokens: list[str],
    cwd_ui: bool,
    future_ok: bool,
    package_scripts: set[str],
    where: str,
) -> list[str]:
    problems: list[str] = []
    prefix: str | None = None
    positional: list[str] = []
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            break
        if token.startswith("--prefix="):
            prefix = token.split("=", 1)[1]
            index += 1
            continue
        if token in NPM_VALUE_OPTS:
            if token == "--prefix" and index + 1 < len(tokens):
                prefix = tokens[index + 1]
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        positional.append(token)
        index += 1
    if not positional:
        return problems
    sub = positional[0]
    target_ok = _is_ui_target(prefix, cwd_ui)
    if sub in {"ci", "clean-install", "install", "i"}:
        if not target_ok:
            problems.append(
                f"{where}: npm {sub} 未指向 src/ui（仓库根无 package.json；用 --prefix src/ui 或 cd src/ui）"
            )
        return problems
    if sub in {"test", "start", "stop", "restart"}:
        script = sub
    elif sub in {"run", "run-script"}:
        if len(positional) < 2:
            problems.append(f"{where}: npm {sub} 缺少脚本名")
            return problems
        script = positional[1]
    elif sub in NPM_BUILTINS:
        return problems
    else:
        script = sub
    if not target_ok:
        problems.append(
            f"{where}: npm 脚本 {script!r} 未指定 src/ui（用 --prefix src/ui 或 cd src/ui）"
        )
        return problems
    if script not in package_scripts:
        if future_ok:
            return problems
        problems.append(
            f"{where}: npm 脚本 {script!r} 未在 src/ui/package.json 定义"
            f"（实际: {', '.join(sorted(package_scripts)) or '无'}）"
        )
    return problems


def _validate_uv(
    tokens: list[str],
    cwd_ui: bool,
    future_ok: bool,
    package_scripts: set[str],
    cli_names: set[str],
    pyproject_scripts: set[str],
    where: str,
) -> list[str]:
    if len(tokens) < 2:
        return []
    action = tokens[1]
    if action != "run":
        return []
    args = tokens[2:]
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            index += 1
            break
        if any(token.startswith(opt + "=") for opt in UV_RUN_VALUE_OPTS if opt.startswith("--")):
            index += 1
            continue
        if token in UV_RUN_VALUE_OPTS:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        break
    if index >= len(args):
        return []
    target = args[index]
    remaining = args[index + 1 :]
    target_base = target.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if target_base in {"se", "se.exe"}:
        return _validate_se_args(remaining, cli_names, future_ok, where)
    if target_base in {"python", "python3", "python.exe"}:
        if not remaining:
            return []
        cursor = 0
        while cursor < len(remaining):
            arg = remaining[cursor]
            if arg in ("-c", "-m"):
                return []
            if arg == "-u":
                cursor += 1
                continue
            if arg.startswith("-"):
                cursor += 1
                continue
            script_arg = arg.strip("\"'").replace("\\", "/")
            if not (script_arg.endswith((".py", ".pyw")) or "/" in script_arg):
                return []
            if script_arg.startswith(("<", "$")):
                return []
            candidate = Path(script_arg)
            path = candidate if candidate.is_absolute() else (REPO / candidate)
            if not path.exists():
                if future_ok:
                    return []
                return [f"{where}: 文档引用的脚本文件不存在: {script_arg}"]
            return []
        return []
    allowed = {"ruff", "mypy", "pytest"} | pyproject_scripts
    if target_base in allowed or target_base in {"ruff.exe", "mypy.exe", "pytest.exe"}:
        return []
    if target.endswith((".py", ".pyw")):
        candidate = Path(target)
        path = candidate if candidate.is_absolute() else (REPO / candidate)
        if path.exists() or future_ok:
            return []
        return [f"{where}: 文档引用的脚本文件不存在: {target}"]
    if future_ok:
        return []
    return [
        f"{where}: uv run 目标 {target!r} 不是仓库入口/已验证工具"
        f"（允许: se, python, ruff, mypy, pytest）"
    ]


def strip_shell_comment(command: str) -> str:
    """Remove an unquoted shell comment beginning with whitespace + '#'."""
    quote: str | None = None
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            if char == "\\" and quote == '"' and index + 1 < len(command):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "#" and (index == 0 or command[index - 1].isspace()):
            return command[:index].rstrip()
        index += 1
    return command.rstrip()


def validate_simple_command(
    command: str,
    cwd_ui: bool,
    future_ok: bool,
    package_scripts: set[str],
    cli_names: set[str],
    pyproject_scripts: set[str],
    where: str,
) -> list[str]:
    stripped = strip_shell_comment(strip_prompts_and_env(command)).strip().strip("()").strip()
    if not stripped or stripped.startswith(("#", "REM ", "::")):
        return []
    tokens = tokenize(stripped)
    if not tokens:
        return []
    first = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if first in {"npm", "npm.cmd"}:
        return _validate_npm(tokens, cwd_ui, future_ok, package_scripts, where)
    if first == "uv":
        return _validate_uv(
            tokens,
            cwd_ui,
            future_ok,
            package_scripts,
            cli_names,
            pyproject_scripts,
            where,
        )
    if first in {"se", "se.exe"}:
        return _validate_se_args(tokens[1:], cli_names, future_ok, where)
    if first in {"cargo", "rustc", "rustup"}:
        if future_ok:
            return []
        return [f"{where}: 文档宣传了未实现/不存在的 Rust 命令 {first!r}"]
    return []


def logical_fence_lines(body: str) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    buf = ""
    start: int | None = None
    for offset, raw in enumerate(body.splitlines()):
        line = raw.rstrip()
        if start is None:
            start = offset
        stripped_right = line.rstrip()
        if stripped_right.endswith("\\"):
            buf += stripped_right[:-1] + " "
            continue
        if stripped_right.endswith("`") and not stripped_right.endswith("``"):
            buf += stripped_right[:-1] + " "
            continue
        buf += line
        result.append((start, buf.strip()))
        buf = ""
        start = None
    if buf.strip():
        result.append((start or 0, buf.strip()))
    return result


def is_shell_fence(fence: Fence) -> bool:
    if fence.lang in SHELL_LANGS:
        return True
    if fence.lang in NON_SHELL_LANGS:
        return False
    for line in fence.body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//")):
            continue
        if re.match(
            r"^(?:\$\s+|PS(?:\s+[^>]*)?>\s+)?"
            r"(?:uv\b|npm\b|se\b|cd\b|export\b|node\b|npx\b|python\b|bash\b|sh\b|"
            r"git\b|powershell\b|\$env:|\()",
            stripped,
        ):
            return True
        return False
    return False


def lookup_context_for_line(doc: Document, line_no: int) -> str:
    for fence in doc.fences:
        end = fence.start_line + len(fence.body.splitlines()) + 1
        if fence.start_line <= line_no <= end:
            return "\n".join((fence.lead, fence.body, fence.tail))
    for block in doc.prose:
        for number, _ in block.lines:
            if number == line_no:
                return block.context
    return ""


def command_units(docs: list[Document]) -> list[tuple[str, str, str, bool]]:
    """Return (source, text, context, is_shell) for each command-ish fragment."""
    units: list[tuple[str, str, str, bool]] = []
    for doc in docs:
        for fence in doc.fences:
            context = "\n".join((fence.lead, fence.body, fence.tail))
            for _, logical in logical_fence_lines(fence.body):
                if logical.strip():
                    units.append(
                        (
                            f"{fence.source}:{fence.start_line}",
                            logical,
                            context,
                            is_shell_fence(fence),
                        )
                    )
        for span in doc.inline:
            stripped = span.span.strip()
            probe = strip_prompts_and_env(stripped)
            if not probe:
                continue
            first = probe.split(None, 1)[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
            if first in {
                "npm",
                "npm.cmd",
                "uv",
                "se",
                "se.exe",
                "cargo",
                "rustc",
                "rustup",
                "cd",
            }:
                units.append((f"{span.source}:{span.line_no}", stripped, span.context, True))
    return units


def validate_commands(
    docs: list[Document],
    package_scripts: set[str],
    cli_names: set[str],
    pyproject_scripts: set[str],
) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for doc in docs:
        for fence in doc.fences:
            if not is_shell_fence(fence):
                continue
            context = "\n".join((fence.lead, fence.body, fence.tail))
            future_ok = has_future_marker(context)
            cwd_ui = False
            for offset, logical in logical_fence_lines(fence.body):
                line_no = fence.start_line + 1 + offset
                where = f"{fence.source}:{line_no}"
                if logical.strip().startswith(("#", "REM ", "::")):
                    continue
                logical = strip_shell_comment(logical)
                if not logical.strip():
                    continue
                for chain in split_chains(logical):
                    cwd_match = re.match(r"(?i)^\(?\s*cd\s+(.+)$", chain)
                    if cwd_match:
                        target = (
                            cwd_match.group(1).strip().rstrip(")").strip("\"'").replace("\\", "/")
                        )
                        while target.startswith("./"):
                            target = target[2:]
                        target = target.rstrip("/")
                        if target == "src/ui":
                            cwd_ui = True
                        elif target in {"..", "../..", ".", "src"}:
                            cwd_ui = False
                        continue
                    for item in validate_simple_command(
                        chain,
                        cwd_ui=cwd_ui,
                        future_ok=future_ok,
                        package_scripts=package_scripts,
                        cli_names=cli_names,
                        pyproject_scripts=pyproject_scripts,
                        where=where,
                    ):
                        if item not in seen:
                            seen.add(item)
                            problems.append(item)
        for span in doc.inline:
            stripped = span.span.strip()
            probe = strip_prompts_and_env(stripped)
            if not probe:
                continue
            first = probe.split(None, 1)[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
            if first not in {
                "npm",
                "npm.cmd",
                "uv",
                "se",
                "se.exe",
                "cargo",
                "rustc",
                "rustup",
            }:
                continue
            future_ok = has_future_marker(span.context)
            where = f"{span.source}:{span.line_no}"
            for chain in split_chains(stripped):
                for item in validate_simple_command(
                    chain,
                    cwd_ui=False,
                    future_ok=future_ok,
                    package_scripts=package_scripts,
                    cli_names=cli_names,
                    pyproject_scripts=pyproject_scripts,
                    where=where,
                ):
                    if item not in seen:
                        seen.add(item)
                        problems.append(item)
    return problems


def scan_missing_script_mentions(docs: list[Document]) -> list[str]:
    problems: list[str] = []
    pattern = re.compile(
        r"(?i)\bnpm\b[^\n]{0,100}\b(?:run\s+)?(?:lint|typecheck|gen:check)\b|"
        r"\b(?:run|execute|invoke|执行|运行)\s+(?:cargo|rustc|rustup)\b|"
        r"(?:^|\s)(?:cargo|rustc|rustup)\s+(?:build|check|test|run|--version)\b"
    )
    for doc in docs:
        for fence in doc.fences:
            context = "\n".join((fence.lead, fence.body, fence.tail))
            if has_future_marker(context):
                continue
            for offset, line in enumerate(fence.body.splitlines()):
                if pattern.search(line):
                    line_no = fence.start_line + 1 + offset
                    problems.append(
                        f"{fence.source}:{line_no}: 未实现的命令被当作现行命令宣传"
                        f"（且未标注 future/spec gap）: {line.strip()[:120]}"
                    )
        for block in doc.prose:
            if has_future_marker(block.context):
                continue
            for line_no, line in block.lines:
                if pattern.search(line):
                    problems.append(
                        f"{block.source}:{line_no}: 未实现的命令被当作现行命令宣传"
                        f"（且未标注 future/spec gap）: {line.strip()[:120]}"
                    )
    return problems


def secret_problems(path: Path, text: str) -> list[str]:
    problems: list[str] = []
    rel = path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else str(path)
    lines = text.splitlines()

    def placeholder_like(value: str) -> bool:
        raw = value.strip().strip("\"'").rstrip(".,;)]}")
        if not raw:
            return True
        lower = raw.lower()
        if lower in {
            "test",
            "dummy",
            "fake",
            "none",
            "null",
            "todo",
            "redacted",
            "placeholder",
            "changeme",
            "change_me",
            "example",
            "xxx",
            "******",
        }:
            return True
        if re.search(r"[<>]", raw):
            return True
        if raw.startswith(("$", "${", "env:", "ENV:")):
            return True
        if "os.environ" in raw or "os.getenv" in raw or "process.env" in raw:
            return True
        if re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", raw) and any(
            word in raw for word in ("KEY", "TOKEN", "SECRET")
        ):
            return True
        if lower.startswith(
            (
                "your",
                "example",
                "placeholder",
                "replace",
                "change",
                "dummy",
                "fake",
                "test",
                "todo",
                "redacted",
                "xxx",
                "env",
            )
        ):
            return True
        if re.fullmatch(r"[*xX._-]{3,}", raw):
            return True
        return False

    for line_no, line in enumerate(lines, 1):
        # OpenAI/Anthropic/DeepSeek style keys.
        for match in re.finditer(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}", line):
            token = match.group(0)
            if not placeholder_like(token):
                problems.append(f"{rel}:{line_no}: 疑似 sk- API key（长度 {len(token)}，已脱敏）")
        for name, token_re in (
            ("AWS access key", r"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])"),
            ("GitHub token", r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
            ("Slack token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        ):
            for match in re.finditer(token_re, line):
                if not placeholder_like(match.group(0)):
                    problems.append(f"{rel}:{line_no}: 疑似 {name}（已脱敏）")
        # key/secret/password assignments.
        assignment_re = re.compile(
            r"(?i)(?<![A-Za-z0-9_])(?:api[_-]?key|secret|token|password|access[_-]?key)"
            r"(?![A-Za-z0-9_])\s*[\"']?\s*[:=]\s*(?P<q>[\"']?)(?P<val>[^\"'\s,;}]+)(?P=q)"
        )
        for match in assignment_re.finditer(line):
            value = match.group("val")
            if not placeholder_like(value):
                problems.append(
                    f"{rel}:{line_no}: 疑似硬编码密钥赋值（值长度 {len(value)}，已脱敏）"
                )
        # DEEPSEEK_API_KEY must only be a variable name, never a real value.
        deepseek_assign = re.compile(
            r"(?i)\bDEEPSEEK_API_KEY\b\s*[:=]\s*(?P<q>[\"']?)(?P<val>[^\"'\s,;]+)(?P=q)"
        )
        for match in deepseek_assign.finditer(line):
            value = match.group("val")
            if not placeholder_like(value):
                problems.append(
                    f"{rel}:{line_no}: DEEPSEEK_API_KEY 被赋予疑似真实值"
                    f"（长度 {len(value)}，已脱敏）"
                )
        # Long hex / base64 secrets.
        for match in re.finditer(
            r"(?<![A-Za-z0-9/+_-])([A-Fa-f0-9]{32,}|[A-Za-z0-9+/]{32,}={0,2})"
            r"(?![A-Za-z0-9/+_-])",
            line,
        ):
            token = match.group(1)
            if placeholder_like(token):
                continue
            if re.fullmatch(r"[A-Fa-f0-9]{32,}", token):
                if len(set(token.lower())) <= 2:
                    continue
                problems.append(f"{rel}:{line_no}: 疑似长 hex 密钥（长度 {len(token)}，已脱敏）")
                continue
            has_digit = any(ch.isdigit() for ch in token)
            has_upper = any(ch.isupper() for ch in token)
            has_lower = any(ch.islower() for ch in token)
            if (has_digit and has_upper and has_lower) or token.endswith("="):
                if not token.startswith(("http", "HTTP")):
                    problems.append(
                        f"{rel}:{line_no}: 疑似长 base64 密钥（长度 {len(token)}，已脱敏）"
                    )
    # De-duplicate messages for same file/line/type.
    deduped: list[str] = []
    seen: set[str] = set()
    for item in problems:
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def docs_default_claim_problem(docs_text: str) -> str | None:
    """Reject claims that the default path uses a real/paid/network model."""
    default_words = re.compile(r"(?i)\b(?:by\s+default|default(?:s)?\s+to|default(?:ly)?)\b|默认")
    positive = re.compile(
        r"(?i)\b(?:uses?|calls?|requires?|needs?)\s+(?:the\s+|an?\s+)?"
        r"(?:real|live|remote|paid|network|online|Anthropic|OpenAI|API|provider|model|LLM)\b|"
        r"\b(?:uses?|calls?|requires?|needs?)\s+(?:an?\s+)?(?:API\s+|provider\s+|model\s+)?keys?\b|"
        r"\b(?:real\s+model|real\s+provider|model\s+provider|network|online|paid|remote)\b|"
        r"联网|真实模型|真实\s*provider|收费|付费|API\s*key|密钥"
    )
    negation = re.compile(
        r"(?i)\b(?:not|no|never|without|offline|deterministic|fake|unset|disabled|"
        r"doesn't|don't|isn't|aren't)\b|不|无|未|离线|确定性|假|无需|不需要"
    )
    contrast = re.compile(r"(?i)\b(?:only|unless|except|but|when|if)\b|只有|才|除非|但是|而")
    for match in default_words.finditer(docs_text):
        tail = docs_text[match.end() : match.end() + 140]
        cut = contrast.search(tail)
        if cut:
            tail = tail[: cut.start()]
        pos = positive.search(tail)
        if not pos:
            continue
        prefix = tail[: pos.start()]
        # Ignore negated predicates like "does not call network" / "不需要 key".
        if negation.search(prefix) or negation.search(pos.group(0)):
            continue
        snippet = docs_text[match.start() : match.end() + pos.end()].replace("\n", " ")
        return snippet[:180]
    return None


def check_provider(docs: list[Document], combined: str) -> tuple[list[str], list[str]]:
    default_problems: list[str] = []
    switch_problems: list[str] = []
    if not combined.strip():
        return (
            ["README.md / docs/QUICKSTART.md 缺失，无法验证默认离线声明"],
            ["README.md / docs/QUICKSTART.md 缺失，无法验证 SE_PROVIDER 显式开关"],
        )

    se_provider_present = bool(re.search(r"SE_PROVIDER", combined))
    default_ctx = re.compile(
        r"(?i)\b(?:by\s+default|defaults?|unset|not\s+set|unless|without\s+(?:setting\s+)?SE_PROVIDER)\b|"
        r"默认|不设(?:置)?|没有设置|未设置|未开启|不启用"
    )
    offline = re.compile(
        r"(?i)\boffline\b|\bdeterministic\b|\bPlanningExecutor\b|\bfake\s+planner\b|"
        r"\bfake\s+harness\b|\bno\s+network\b|\bwithout\s+network\b|"
        r"\b(?:does\s+not|doesn't|do\s+not|don't)\s+(?:call|access|use|touch)\s+"
        r"(?:the\s+)?(?:network|internet)\b|"
        r"离线|确定性|不联网|无网络|不调用网络|不访问网络|假规划|假模型"
    )
    nokey = re.compile(
        r"(?i)\bno\s+(?:(?:network|internet|credential|credentials)\s*(?:or|/|,|and)\s*)?"
        r"(?:an?\s+)?(?:API\s+|provider\s+|model\s+)?keys?\b|"
        r"\bwithout\s+(?:(?:network|internet|credential|credentials)\s*(?:or|/|,|and)\s*)?"
        r"(?:an?\s+|any\s+)?(?:API\s+|provider\s+|model\s+)?keys?\b|"
        r"\b(?:does\s+not|doesn't|do\s+not|don't)\s+(?:need|require)\b[^\n]{0,50}\bkeys?\b|"
        r"\b(?:needs?|requires?)\s+no\s+(?:API\s+)?keys?\b|"
        r"\b(?:API\s+|provider\s+|model\s+)?keys?\s+(?:is\s+|are\s+)?not\s+(?:needed|required)\b|"
        r"不需要[^\n。；;]{0,30}(?:API\s*)?(?:key|密钥)|"
        r"无需[^\n。；;]{0,30}(?:API\s*)?(?:key|密钥)|"
        r"不依赖[^\n。；;]{0,30}(?:key|密钥)"
    )
    default_ok = False
    if se_provider_present:
        for match in default_ctx.finditer(combined):
            window = combined[max(0, match.start() - 260) : match.end() + 320]
            if offline.search(window) and nokey.search(window):
                default_ok = True
                break
        if not default_ok:
            # Fallback: default/offline/no-key statement and SE_PROVIDER elsewhere.
            for match in default_ctx.finditer(combined):
                window = combined[max(0, match.start() - 120) : match.end() + 240]
                if offline.search(window) and nokey.search(window):
                    default_ok = True
                    break
    if not se_provider_present:
        default_problems.append("文档未提及 SE_PROVIDER")
    if not default_ok:
        default_problems.append(
            "文档未明确声明默认（不设 SE_PROVIDER）为离线/确定性且不联网、不需要 API key"
        )
    claim = docs_default_claim_problem(combined)
    if claim:
        default_problems.append(f"文档疑似宣称默认走真实/联网/付费模型: {claim}")
    if not offline.search(combined):
        default_problems.append("文档未说明离线/确定性假规划器（offline/deterministic/fake）")

    # Offline `se run --idea` command occurrence without provider/key opt-in.
    offline_run_ok = False
    offline_run_seen = False
    for doc in docs:
        for fence in doc.fences:
            pending_env: list[str] = []
            for _, logical in logical_fence_lines(fence.body):
                stripped = logical.strip()
                if not stripped:
                    continue
                if stripped.startswith("#"):
                    # Comment lines commonly separate examples; reset pending env.
                    pending_env = []
                    continue
                env_probe = strip_prompts_and_env(stripped)
                if not env_probe and ENV_ONLY_RE.match(stripped):
                    pending_env.append(stripped)
                    continue
                is_run = bool(
                    re.search(
                        r"(?:^|\s)(?:uv\s+run\s+)?se\s+run\s+--idea(?:=|\s+)\S+",
                        stripped,
                    )
                )
                if is_run:
                    offline_run_seen = True
                    env_text = "\n".join(pending_env + [stripped])
                    if not PROVIDER_ENABLE_RE.search(env_text):
                        offline_run_ok = True
                pending_env = []
        for span in doc.inline:
            if re.search(
                r"(?:^|\s)(?:uv\s+run\s+)?se\s+run\s+--idea(?:=|\s+)\S+",
                span.span,
            ):
                offline_run_seen = True
                if not PROVIDER_ENABLE_RE.search(span.span):
                    offline_run_ok = True
        for block in doc.prose:
            for _, line in block.lines:
                if re.search(
                    r"(?:^|\s)(?:uv\s+run\s+)?se\s+run\s+--idea(?:=|\s+)\S+",
                    line,
                ) and not PROVIDER_ENABLE_RE.search(line):
                    offline_run_seen = True
                    offline_run_ok = True
    if not offline_run_seen:
        default_problems.append("文档缺少离线 se run --idea 命令示例")
    elif not offline_run_ok:
        default_problems.append(
            "se run --idea 示例全部被 SE_PROVIDER=1/API key 包裹，未展示默认离线用法"
        )

    # Explicit switch to real provider.
    if not re.search(r"(?i)(?<![A-Za-z0-9_])SE_PROVIDER\s*=\s*1(?![A-Za-z0-9_])", combined):
        switch_problems.append("文档未给出 SE_PROVIDER=1 显式开关")
    real_model = re.compile(
        r"(?i)\breal\s+(?:model|provider|LLM|API)\b|\b(?:actual|live)\s+model\b|"
        r"\bDirectModelExecutor\b|\bmodel\s+provider\b|\bAnthropic\b|\bOpenAI\b|"
        r"真实模型|真实\s*provider|真实\s*LLM|模型\s*provider|模型提供方|调用真实"
    )
    key_ref = re.compile(r"(?i)\bAPI[_\s-]?KEY\b|\bkey\b|凭据|credential|密钥|api_key_env")
    env_ref = re.compile(
        r"(?i)\benv(?:ironment)?\b|环境变量|export|\bprovided\s+by\b|由环境|"
        r"用户提供|自行提供|设置|set\s+`?SE_PROVIDER|"
        r"\b(?:ANTHROPIC|DEEPSEEK|OPENAI)_API_KEY\b|api_key_env"
    )
    switch_ok = False
    for match in re.finditer(r"SE_PROVIDER", combined):
        window = combined[max(0, match.start() - 320) : match.end() + 380]
        if (
            re.search(r"(?i)SE_PROVIDER\s*=\s*(?:1|true|yes|on)\b", window)
            and real_model.search(window)
            and key_ref.search(window)
            and env_ref.search(window)
        ):
            switch_ok = True
            break
    if not switch_ok:
        switch_problems.append(
            "文档未明确说明 SE_PROVIDER=1 才启用真实模型，且需要用户通过环境变量提供 key"
        )
    return default_problems, switch_problems


OFFLINE_RUN_RE = re.compile(r"(?:^|\s)(?:uv\s+run\s+)?se\s+run\s+--idea(?:=|\s+)\S+")
CAVEAT_HARNESS_RE = re.compile(
    r"(?i)\bharness\b|\bfake_harness_toml\b|\bfake\s+harness\b|\bFakeCliHarness\b|"
    r"\bclaude_bin\b|\bclaude_args\b|假\s*CLI|本地\s*CLI|本地离线假|\blocal\s+CLI\b"
)
CAVEAT_DETAIL_RE = re.compile(
    r"(?i)编码票|\bcoding\b|完整离线|complete(?:ly)?\s+offline|等待人工|needs[_\s]+human|"
    r"\bclaude_bin\b|\bclaude_args\b|需要本机|本机已安装|needs?\s+(?:a\s+)?local\s+CLI|"
    r"\blocal\s+CLI\b"
)
GC_WARNING_RE = re.compile(
    r"(?i)警告|warning|caution|危险|会删除|删除所有|将被删除|deletes?\s+all|"
    r"irreversible|不可恢复|确认不再需要|only\s+when\s+you\s+no\s+longer|destructive"
)
GC_CLEANUP_RE = re.compile(r"(?i)清理|cleanup|清理已封存|可选清理|删除|delete|runs/|--dry-run")


def _requires_git_prerequisite(text: str) -> bool:
    lines = text.splitlines()
    strong = re.compile(
        r"(?i)前置|prereq|requirement|要求|需要|必需|required|requires?|install|安装|"
        r"worktree|隔离|合并|版本|version|>=|≥|\bgit\s+\d+\.\d+"
    )
    for index, line in enumerate(lines):
        stripped = line.strip()
        if re.match(r"(?i)^(?:[$>]\s*)?git\s+(?:--version|version|-v)\b", stripped):
            continue
        if not re.search(r"(?i)\bgit\b", line):
            continue
        if strong.search(line):
            return True
        previous = "\n".join(lines[max(0, index - 3) : index])
        if re.search(r"(?i)前置|prereq|requirements?|环境要求", previous):
            return True
    return False


def _requires_node_226(text: str) -> bool:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not re.search(r"(?i)\bnode(?:\.?js)?\b", line):
            continue
        if not re.search(r"\b22\.6(?:\.\d+)?\b", line):
            continue
        window = "\n".join(lines[max(0, index - 3) : index + 4])
        if re.search(
            r"(?i)\b22\.6(?:\.\d+)?\+|必须|要求|至少|min(?:imum)?|>=|≥|"
            r"or\s+(?:newer|later)|或更新|以上|required|requires?|prereq|前置|环境要求",
            window,
        ):
            return True
    return False


def _offline_run_examples(
    docs: list[Document],
) -> list[tuple[Document, int, str, str]]:
    occurrences: list[tuple[Document, int, str, str]] = []
    for doc in docs:
        for fence in doc.fences:
            pending_env: list[str] = []
            for offset, logical in logical_fence_lines(fence.body):
                line_no = fence.start_line + 1 + offset
                stripped = logical.strip()
                if not stripped:
                    continue
                if stripped.startswith("#"):
                    pending_env = []
                    continue
                env_probe = strip_prompts_and_env(stripped)
                if not env_probe and ENV_ONLY_RE.match(stripped):
                    pending_env.append(stripped)
                    continue
                if OFFLINE_RUN_RE.search(stripped):
                    env_text = "\n".join(pending_env + [stripped])
                    if not PROVIDER_ENABLE_RE.search(env_text):
                        occurrences.append((doc, line_no, "fence", stripped))
                pending_env = []
        for span in doc.inline:
            if OFFLINE_RUN_RE.search(span.span) and not PROVIDER_ENABLE_RE.search(span.span):
                occurrences.append((doc, span.line_no, "inline", span.span))
        for block in doc.prose:
            for line_no, line in block.lines:
                if OFFLINE_RUN_RE.search(line) and not PROVIDER_ENABLE_RE.search(line):
                    occurrences.append((doc, line_no, "prose", line))
    return occurrences


def check_offline_harness_caveat(docs: list[Document]) -> list[str]:
    if not docs:
        return ["README.md 与/或 docs/QUICKSTART.md 缺失，无法验证离线 harness 注意事项"]
    occurrences = _offline_run_examples(docs)
    if not occurrences:
        return ["未找到离线 se run --idea 示例，无法验证 harness/本地 CLI 注意事项"]
    problems: list[str] = []
    seen: set[tuple[str, int]] = set()
    for doc, line_no, _, _ in occurrences:
        key = (doc.name, line_no)
        if key in seen:
            continue
        seen.add(key)
        lines = doc.text.splitlines()
        window = "\n".join(lines[max(0, line_no - 11) : line_no + 10])
        if CAVEAT_HARNESS_RE.search(window) and CAVEAT_DETAIL_RE.search(window):
            continue
        problems.append(
            f"{doc.name}:{line_no}: 离线 se run --idea 示例附近未说明 "
            "harness/本地假 CLI 约束（不能把默认规划离线写成完整 se run 离线）"
        )
    return problems


def _iter_command_fragments(docs: list[Document]) -> list[tuple[Document, int, str]]:
    fragments: list[tuple[Document, int, str]] = []
    for doc in docs:
        for fence in doc.fences:
            if fence.body.strip():
                fragments.append((doc, fence.start_line, fence.body))
        for span in doc.inline:
            fragments.append((doc, span.line_no, span.span))
        for block in doc.prose:
            for line_no, line in block.lines:
                stripped = line.strip().lstrip("-*+> ").strip()
                if re.match(
                    r"(?i)^(?:[$>]\s*)?(?:[A-Za-z_][A-Za-z0-9_]*=|export\s|set\s|"
                    r"\$env:|uv\s+run\s+se\b|se\s+run\b)",
                    stripped,
                ):
                    fragments.append((doc, line_no, line))
    return fragments


def _explains_model_switch(text: str) -> bool:
    for match in re.finditer(r"SE_MODEL_PROVIDER", text):
        window = text[max(0, match.start() - 150) : match.end() + 450]
        if "[model]" not in window:
            continue
        if not re.search(r"(?i)修改|更改|change|modify|edit|update|switch|切换", window):
            continue
        if not re.search(
            r"(?i)同时|只能|只覆盖|仅|alone|only|insufficient|not\s+enough|also|并|需",
            window,
        ):
            continue
        if re.search(r"(?i)\bprovider\b|协议", window):
            return True
    return False


def check_provider_repo_semantics(docs: list[Document], combined: str) -> list[str]:
    if not docs:
        return ["README.md 与/或 docs/QUICKSTART.md 缺失，无法验证仓库 provider 语义"]
    problems: list[str] = []
    if not re.search(r"\bDEEPSEEK_API_KEY\b", combined):
        problems.append("文档未引用仓库实际环境变量 DEEPSEEK_API_KEY")
    if not re.search(r"se\.toml", combined) or "[model]" not in combined:
        problems.append("文档未说明真实 provider 由 se.toml 的 [model] 段配置")
    model_ok = False
    for match in re.finditer(r"\[model\]", combined):
        window = combined[max(0, match.start() - 350) : match.end() + 450]
        if (
            re.search(r"(?i)\bprovider\b", window)
            and re.search(r"(?i)openai", window)
            and re.search(r"(?i)api_key_env|DEEPSEEK_API_KEY", window)
        ):
            model_ok = True
            break
    if not model_ok:
        problems.append(
            "文档未围绕 se.toml [model] 说明仓库实际的 provider=openai / api_key_env 语义"
        )
    if not _explains_model_switch(combined):
        problems.append(
            "文档未说明 SE_MODEL_PROVIDER 仅覆盖协议选择，切换协议需同时修改 se.toml [model]"
        )
    provider_truthy = r"(?i)SE_PROVIDER\s*=\s*(?:1|true|yes|on)\b"
    example_ok = False
    for _, _, text in _iter_command_fragments(docs):
        if (
            re.search(provider_truthy, text)
            and "DEEPSEEK_API_KEY" in text
            and re.search(r"(?i)(?:uv\s+run\s+)?se\s+run\b", text)
        ):
            example_ok = True
            break
    if not example_ok:
        problems.append(
            "缺少与仓库 se.toml 一致的现行示例："
            "SE_PROVIDER=1 DEEPSEEK_API_KEY=<key> uv run se run --idea ..."
        )
    return problems


def check_active_anthropic_example(docs: list[Document], combined: str) -> list[str]:
    if not docs:
        return ["README.md 与/或 docs/QUICKSTART.md 缺失，无法检查 Anthropic provider 示例"]
    found: list[tuple[str, int]] = []
    for doc, line_no, text in _iter_command_fragments(docs):
        if not re.search(r"(?i)SE_PROVIDER\s*=\s*(?:1|true|yes|on)\b", text):
            continue
        if "ANTHROPIC_API_KEY" not in text:
            continue
        if not re.search(r"(?i)(?:uv\s+run\s+)?se\s+run\b", text):
            continue
        found.append((doc.name, line_no))
    if found and not _explains_model_switch(combined):
        return [
            f"{found[0][0]}:{found[0][1]}: 文档给出 SE_PROVIDER=1 + ANTHROPIC_API_KEY "
            "的现行示例，但未说明需同时修改 se.toml [model]"
        ]
    return []


def _gc_yes_occurrences(doc: Document) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for fence in doc.fences:
        for offset, logical in logical_fence_lines(fence.body):
            line_no = fence.start_line + 1 + offset
            if re.search(r"\b(?:uv\s+run\s+)?se\s+gc\b", logical) and re.search(
                r"(?:^|\s)--yes\b", logical
            ):
                found.append((line_no, logical))
    for span in doc.inline:
        if re.search(r"\b(?:uv\s+run\s+)?se\s+gc\b", span.span) and re.search(
            r"(?:^|\s)--yes\b", span.span
        ):
            found.append((span.line_no, span.span))
    for block in doc.prose:
        for line_no, line in block.lines:
            stripped = line.strip().lstrip("-*+> ").strip().strip("`").strip()
            if re.match(r"(?i)^(?:[$>]\s*)?(?:uv\s+run\s+)?se\s+gc\b", stripped) and re.search(
                r"(?:^|\s)--yes\b", stripped
            ):
                found.append((line_no, stripped))
    return found


def _ui_section_line(doc: Document) -> int | None:
    for line_no, line in enumerate(doc.text.splitlines(), 1):
        if re.match(r"^#{1,6}\s", line) and re.search(
            r"(?i)\bUI\b|本地\s*UI|页面服务|local\s+UI", line
        ):
            return line_no
    return None


def check_gc_destructive(docs: list[Document]) -> list[str]:
    if not docs:
        return ["README.md 与/或 docs/QUICKSTART.md 缺失，无法检查 se gc 破坏性命令说明"]
    problems: list[str] = []
    all_sealed_yes = False
    for doc in docs:
        lines = doc.text.splitlines()
        ui_line = _ui_section_line(doc)
        for line_no, text in _gc_yes_occurrences(doc):
            window = "\n".join(lines[max(0, line_no - 13) : line_no + 12])
            has_warning = bool(GC_WARNING_RE.search(window))
            has_cleanup = bool(GC_CLEANUP_RE.search(window))
            if has_warning and has_cleanup and "--all-sealed" in text:
                all_sealed_yes = True
            if not (has_warning and has_cleanup):
                where = "UI 之前的" if ui_line is not None and line_no < ui_line else ""
                problems.append(
                    f"{doc.name}:{line_no}: {where}破坏性 se gc --yes 命令缺少删除警告/清理说明"
                )
    if not all_sealed_yes:
        problems.append("文档未给出位于清理警告上下文的 se gc --all-sealed --yes 示例")
    return problems


def main() -> int:
    missing_files: list[str] = []
    for path in (README, QUICKSTART, PYVERSION):
        if not path.is_file():
            missing_files.append(path.relative_to(REPO).as_posix())
    record(
        "docs-files",
        [f"缺少仓库根文件: {name}" for name in missing_files],
        "README.md、docs/QUICKSTART.md、.python-version 均存在",
    )

    pyversion_problems: list[str] = []
    if not PYVERSION.is_file():
        pyversion_problems.append("缺少 .python-version")
    else:
        raw_pyversion = read_utf8(PYVERSION)
        if raw_pyversion is None:
            pyversion_problems.append(".python-version 不是可读 UTF-8")
        else:
            stripped = raw_pyversion.strip()
            lines = raw_pyversion.splitlines()
            if stripped != "3.13":
                pyversion_problems.append(
                    f".python-version 内容必须为 3.13，实际为 {raw_pyversion!r}"
                )
            if len(lines) > 1:
                pyversion_problems.append(f".python-version 必须只有一行，实际 {len(lines)} 行")
    record(
        "python-version",
        pyversion_problems,
        ".python-version 为单行 3.13",
    )

    raw_docs, docs = parse_documents()
    combined = combined_docs(docs)
    docs_missing = len(docs) < 2

    # 2. Prerequisites.
    prereq_problems: list[str] = []
    if docs_missing:
        prereq_problems.append("README.md 与/或 docs/QUICKSTART.md 缺失，无法检查前置条件")
    else:
        python_313 = re.search(
            r"(?i)\bPython\s*(?:>=|≥|==|\^|~=)?\s*3\.13\b", combined
        ) or re.search(r"(?i)\b3\.13\b[^\n]{0,30}\bPython\b", combined)
        if not python_313:
            prereq_problems.append("未写明前置 Python 3.13")
        if not re.search(r"(?i)(?<![\w-])uv(?![\w-])", combined):
            prereq_problems.append("未写明前置工具 uv")
        node_22 = re.search(
            r"(?i)\bNode(?:\.?js)?\b[^\n]{0,40}\b22(?:\.\d+)?\b", combined
        ) or re.search(r"(?i)\b22(?:\.\d+)?\b[^\n]{0,25}\bNode(?:\.?js)?\b", combined)
        if not node_22:
            prereq_problems.append("未写明前置 Node 22")
        if not _requires_node_226(combined):
            prereq_problems.append("未写明 Node 22.6/22.6+ 最低版本要求")
        if not _requires_git_prerequisite(combined):
            prereq_problems.append("未写明前置 Git")
    record(
        "prerequisites",
        prereq_problems,
        "文档写明 Python 3.13、uv、Node 22（≥22.6）、Git",
    )

    # 3. Required setup/build/test commands in code segments.
    code_parts: list[str] = []
    for doc in docs:
        for fence in doc.fences:
            code_parts.append(fence.body)
        for span in doc.inline:
            code_parts.append(span.span)
    code_flat = normalize_inline_command("\n".join(code_parts))
    code_flat = re.sub(r"\\\n", " ", code_flat)
    presence_flat = normalize_inline_command(code_flat + "\n" + combined)
    command_problems: list[str] = []

    def require_command(label: str, patterns: Iterable[str]) -> None:
        if any(re.search(pattern, presence_flat, re.IGNORECASE) for pattern in patterns):
            return
        command_problems.append(f"缺少命令: {label}")

    if docs_missing:
        command_problems.append("README.md 与/或 docs/QUICKSTART.md 缺失，无法检查命令")
    else:
        require_command("uv sync --locked", [r"\buv\s+sync\s+--locked\b"])
        require_command(
            "npm ci --prefix src/ui（或等价 cd src/ui && npm ci）",
            [
                r"\bnpm\s+ci\s+--prefix(?:=|\s+)(?:\./)?src/ui\b",
                r"\bnpm\s+--prefix(?:=|\s+)(?:\./)?src/ui\s+ci\b",
                r"\bcd\s+(?:\./)?src/ui(?:\s*&&\s*|\s*;\s*|\s+)npm\s+ci\b",
            ],
        )
        require_command(
            "npm --prefix src/ui run build",
            [
                r"\bnpm\s+--prefix(?:=|\s+)(?:\./)?src/ui\s+run\s+build\b",
                r"\bnpm\s+run\s+build\s+--prefix(?:=|\s+)(?:\./)?src/ui\b",
                r"\bcd\s+(?:\./)?src/ui(?:\s*&&\s*|\s*;\s*|\s+)npm\s+run\s+build\b",
            ],
        )
        require_command("uv run ruff check .", [r"\buv\s+run\s+ruff\s+check\s+\.(?:\s|$)"])
        require_command(
            "uv run ruff format --check .",
            [r"\buv\s+run\s+ruff\s+format\s+--check\s+\.(?:\s|$)"],
        )
        require_command("uv run mypy src/se", [r"\buv\s+run\s+mypy\s+src/se\b"])
        require_command(
            "uv run pytest -q",
            [r"\buv\s+run\s+pytest\b[^\n]{0,120}\s-q\b"],
        )
        require_command(
            "npm --prefix src/ui test",
            [
                r"\bnpm\s+--prefix(?:=|\s+)(?:\./)?src/ui\s+(?:test|run\s+test)\b",
                r"\bnpm\s+(?:test|run\s+test)\s+--prefix(?:=|\s+)(?:\./)?src/ui\b",
                r"\bcd\s+(?:\./)?src/ui(?:\s*&&\s*|\s*;\s*|\s+)npm\s+(?:test|run\s+test)\b",
            ],
        )
    record(
        "setup-build-test-commands",
        command_problems,
        "setup / build / lint / type / test 命令均与仓库一致",
    )

    # 4. UI serve command and port documentation.
    serve_problems: list[str] = []
    serve_ok = False
    serve_attempts: list[str] = []
    if docs_missing:
        serve_problems.append("README.md 与/或 docs/QUICKSTART.md 缺失，无法检查 UI serve")
    else:
        source_fragments: list[tuple[str, bool]] = []
        cd_ui_re = re.compile(r"\bcd\s+(?:\./)?src/ui(?:\s|$|$|[;&|])")
        for doc in docs:
            for fence in doc.fences:
                cwd_ui = False
                for _, logical in logical_fence_lines(fence.body):
                    stripped_line = strip_shell_comment(logical).strip()
                    if not stripped_line:
                        continue
                    if re.match(r"^\(?cd\s+(?:\./)?src/ui(?:\s|$|[);&|])", stripped_line):
                        cwd_ui = True
                    elif re.match(r"^\(?cd\s+(?:\.\.|\.|/)", stripped_line):
                        cwd_ui = False
                    source_fragments.append((logical, bool(cd_ui_re.search(logical)) or cwd_ui))
            for span in doc.inline:
                source_fragments.append((span.span, bool(cd_ui_re.search(span.span))))
        for raw_fragment, has_cd_ui in source_fragments:
            for segment in split_chains(strip_shell_comment(raw_fragment)):
                if "serve" not in segment or "npm" not in segment:
                    continue
                stripped = strip_shell_comment(strip_prompts_and_env(segment))
                stripped = stripped.strip().strip("()").strip()
                tokens = tokenize(stripped)
                if not tokens:
                    continue
                if tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower() not in {
                    "npm",
                    "npm.cmd",
                }:
                    continue
                try:
                    serve_pos = next(
                        i
                        for i in range(len(tokens) - 1)
                        if tokens[i] == "run" and tokens[i + 1] == "serve"
                    )
                except StopIteration:
                    continue
                # Require npm target src/ui (prefix anywhere before '--' or cd).
                prefix_value = None
                for i, tok in enumerate(tokens):
                    if tok == "--prefix" and i + 1 < len(tokens):
                        prefix_value = tokens[i + 1]
                    elif tok.startswith("--prefix="):
                        prefix_value = tok.split("=", 1)[1]
                if not _is_ui_target(prefix_value, has_cd_ui):
                    serve_attempts.append(f"未指向 src/ui: {stripped[:100]}")
                    continue
                after_serve = tokens[serve_pos + 2 :]
                if "--" not in after_serve:
                    serve_attempts.append(f"缺少 npm 参数分隔符 --: {stripped[:100]}")
                    continue
                pass_args = [
                    tok.strip("[]").strip() for tok in after_serve[after_serve.index("--") + 1 :]
                ]
                pass_args = [tok for tok in pass_args if tok]
                run_value: str | None = None
                port_value: str | None = None
                index = 0
                parse_bad = False
                while index < len(pass_args):
                    arg = pass_args[index]
                    if arg == "--run":
                        if index + 1 >= len(pass_args) or pass_args[index + 1].startswith("-"):
                            parse_bad = True
                            break
                        run_value = pass_args[index + 1]
                        index += 2
                        continue
                    if arg.startswith("--run="):
                        run_value = arg.split("=", 1)[1]
                        index += 1
                        continue
                    if arg == "--port":
                        if index + 1 >= len(pass_args):
                            parse_bad = True
                            break
                        port_value = pass_args[index + 1]
                        index += 2
                        continue
                    if arg.startswith("--port="):
                        port_value = arg.split("=", 1)[1]
                        index += 1
                        continue
                    parse_bad = True
                    break
                if parse_bad:
                    serve_attempts.append(f"serve 参数不可解析: {stripped[:120]}")
                    continue
                if not run_value:
                    serve_attempts.append(f"serve 缺少 --run <run-id>: {stripped[:120]}")
                    continue
                if port_value is not None and not re.fullmatch(r"\d+", port_value):
                    serve_attempts.append(f"serve --port 非数字: {stripped[:120]}")
                    continue
                serve_ok = True
        if not serve_ok:
            detail = "; ".join(serve_attempts[:3]) if serve_attempts else "未找到命令"
            serve_problems.append(
                "未找到合法的 UI serve 命令（需 npm --prefix src/ui run serve -- --run <run-id>）: "
                + detail
            )
        if not re.search(r"--port\b", combined):
            serve_problems.append("文档未说明 UI serve 的 --port 参数")
        if not re.search(r"\b4173\b", combined):
            serve_problems.append("文档未说明 UI serve 默认端口 4173")
    record(
        "ui-serve-command",
        serve_problems,
        "UI serve 命令合法且写明 --run / --port 4173",
    )

    # 5. CLI help + four commands documented.
    help_output, cli_names_list, help_error = get_cli_help()
    cli_names = set(cli_names_list) if cli_names_list else set(BASELINE_CLI)
    cli_help_problems: list[str] = []
    if not help_output:
        cli_help_problems.append(f"无法获取 se --help 输出: {help_error or '未知错误'}")
    else:
        for required in BASELINE_CLI:
            if required not in cli_names:
                cli_help_problems.append(f"se --help 输出缺少子命令 {required}")
    record(
        "cli-help",
        cli_help_problems,
        f"se --help 可用，子命令: {', '.join(sorted(cli_names))}",
    )

    cli_doc_problems: list[str] = []
    if docs_missing:
        cli_doc_problems.append("README.md 与/或 docs/QUICKSTART.md 缺失，无法检查 CLI 文档")
    else:
        for name in sorted(cli_names):
            if not re.search(rf"\bse\s+{re.escape(name)}\b", combined):
                cli_doc_problems.append(f"文档未记录实际 CLI 子命令 se {name}")
        if not re.search(
            r"\bse\s+seal\s+(?:<[^>\n]+>|[A-Za-z_][\w-]*|[\"'][^\"'\n]+[\"'])", combined
        ):
            cli_doc_problems.append("文档未记录 se seal <run-id>")
        if not re.search(
            r"\bse\s+check\s+(?:<[^>\n]+>|[A-Za-z_][\w-]*|[\"'][^\"'\n]+[\"'])", combined
        ):
            cli_doc_problems.append("文档未记录 se check <run-id>")
        if not re.search(r"\bse\s+gc\b", combined):
            cli_doc_problems.append("文档未记录 se gc")
    record(
        "cli-commands-documented",
        cli_doc_problems,
        "四条 CLI 命令（run/seal/check/gc）均在文档中记录",
    )

    # 6. SE_PROVIDER semantics.
    provider_default_problems, provider_switch_problems = check_provider(docs, combined)
    record(
        "provider-default-offline",
        provider_default_problems,
        "默认离线/确定性、不联网、不需要 key；未宣称默认联网/付费",
    )
    record(
        "provider-explicit-switch",
        provider_switch_problems,
        "SE_PROVIDER=1 显式启用真实模型并要求环境变量提供 key",
    )
    provider_repo_problems = check_provider_repo_semantics(docs, combined)
    record(
        "provider-repo-alignment",
        provider_repo_problems,
        "真实 provider 示例与 se.toml [model] 的 openai / DEEPSEEK_API_KEY 语义一致，并说明 SE_MODEL_PROVIDER 不足",
    )
    provider_anthropic_problems = check_active_anthropic_example(docs, combined)
    record(
        "provider-anthropic-example",
        provider_anthropic_problems,
        "未出现未说明修改 [model] 的 ANTHROPIC_API_KEY 现行示例",
    )

    # Offline se run command presence (valid command form).
    offline_cmd_problems: list[str] = []
    if not re.search(r"(?:^|\s)(?:uv\s+run\s+)?se\s+run\s+--idea(?:=|\s+)\S+", presence_flat):
        offline_cmd_problems.append("文档缺少 se run --idea <idea> 命令示例（可带 uv run）")
    record(
        "offline-se-run-command",
        offline_cmd_problems,
        "文档包含离线 se run --idea 命令示例",
    )
    harness_caveat_problems = check_offline_harness_caveat(docs)
    record(
        "offline-harness-caveat",
        harness_caveat_problems,
        "离线 se run --idea 示例附近说明 [harness]/本地假 CLI 约束（未宣称裸跑即完整离线）",
    )
    gc_destructive_problems = check_gc_destructive(docs)
    record(
        "gc-destructive-warning",
        gc_destructive_problems,
        "破坏性 se gc --all-sealed --yes 位于清理警告上下文，且未在 UI 前无警告宣传",
    )

    # 7. Secrets.
    secret_targets: list[Path] = [README, QUICKSTART, PYVERSION, SE_TOML, PYPROJECT]
    workflows = REPO / ".github" / "workflows"
    if workflows.is_dir():
        secret_targets.extend(sorted(workflows.glob("*.yml")))
        secret_targets.extend(sorted(workflows.glob("*.yaml")))
    secret_findings: list[str] = []
    scanned: list[str] = []
    for path in secret_targets:
        if not path.is_file():
            continue
        text = read_utf8(path)
        if text is None:
            continue
        scanned.append(
            path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else path.name
        )
        secret_findings.extend(secret_problems(path, text))
    record(
        "no-secrets",
        secret_findings,
        "扫描 " + ", ".join(scanned) + "：无真实 key/secret；DEEPSEEK_API_KEY 仅作变量名",
    )

    # 8. Package scripts reality + doc command validity.
    package_scripts, package_error = load_ui_scripts()
    ui_script_problems: list[str] = []
    if package_error:
        ui_script_problems.append(package_error)
    else:
        for script in ("build", "serve", "test"):
            if script not in package_scripts:
                ui_script_problems.append(f"src/ui/package.json 缺少脚本 {script!r}")
    record(
        "ui-scripts-reality",
        ui_script_problems,
        f"src/ui/package.json scripts: {', '.join(sorted(package_scripts))}",
    )

    pyproject_scripts = load_pyproject_scripts()
    command_validity_problems: list[str] = []
    if docs_missing:
        command_validity_problems.append("README.md 与/或 docs/QUICKSTART.md 缺失，无法校验命令")
    else:
        command_validity_problems.extend(
            validate_commands(docs, package_scripts, cli_names, pyproject_scripts)
        )
        command_validity_problems.extend(scan_missing_script_mentions(docs))
        deduped_validity: list[str] = []
        seen: set[str] = set()
        for item in command_validity_problems:
            if item not in seen:
                seen.add(item)
                deduped_validity.append(item)
        command_validity_problems = deduped_validity
    record(
        "documented-commands-valid",
        command_validity_problems,
        "文档中所有仓库入口/脚本命令均真实有效；未实现的 lint/typecheck/gen:check 未冒充现行命令",
    )

    # 9. No instruction to commit secrets; optional runs/.se disposition info.
    commit_problems: list[str] = []
    if not docs_missing:
        neg = re.compile(r"(?i)\b(?:do\s+not|don't|never|not|avoid)\b|不要|勿|禁止|别|不得|切勿")
        patterns = [
            re.compile(
                r"(?i)\bgit\s+(?:add|commit)\b[^\n]{0,100}"
                r"(?:\.env|api[_-]?key|secret|密钥|token|credential)"
            ),
            re.compile(
                r"(?i)(?:\.env|api[_-]?key|secret|密钥|token|credential)"
                r"[^\n]{0,60}\bgit\s+(?:add|commit)\b"
            ),
            re.compile(
                r"(?i)(?:put|paste|write|save|store|填|写入|写进|保存|放入)"
                r"[^\n。.]{0,60}(?:api[_-]?key|real\s+key|真实\s*key|密钥)"
                r"[^\n。.]{0,60}se\.toml"
            ),
        ]
        for doc in docs:
            for line_no, line in enumerate(doc.text.splitlines(), 1):
                for pat in patterns:
                    if pat.search(line) and not neg.search(line):
                        commit_problems.append(
                            f"{doc.name}:{line_no}: 疑似指示提交/写入密钥到仓库: {line.strip()[:120]}"
                        )
    record(
        "no-secret-commit-instructions",
        commit_problems,
        "文档未指示把 key/secret 提交或写入仓库配置",
    )

    # Optional info: disposition of runs/ and .se/.
    if combined:
        mentions_runs = bool(
            re.search(r"(?<![A-Za-z0-9_])runs/", combined)
            or re.search(r"(?<![A-Za-z0-9_])\.se/", combined)
        )
        disposition = bool(
            re.search(
                r"(?i)\.gitignore|ignored?|忽略|generated|产物|clean|gc|清理",
                combined,
            )
        )
        if not mentions_runs:
            print("INFO runs-disposition: 文档未提及 runs/ 或 .se/（可选）")
        elif disposition:
            print("INFO runs-disposition: 文档提及 runs//.se/ 的忽略/产物去向（可选项）")
        else:
            print("WARN runs-disposition: 文档提及 runs//.se/ 但未见忽略/产物去向说明（可选项）")

    # Report.
    failed = 0
    for check_id, ok, detail in RESULTS:
        if ok:
            print(f"PASS {check_id}: {detail}")
        else:
            failed += 1
            print(f"FAIL {check_id}: {detail}")
    print(f"SUMMARY: {len(RESULTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
