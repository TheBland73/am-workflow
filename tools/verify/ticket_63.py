#!/usr/bin/env python3
"""#63 ci-matrix 独立黑盒验证（仅公开文件 + PyYAML）。

验收 ``docs/spec-infra.md`` §3.4 / §4、``CLAUDE.md`` 与 BACKLOG #63：

1. ``.github/workflows/`` 下恰有一个 workflow 文件 ``ci.yml``，YAML 可解析；
   push（含 main）+ pull_request 触发，存在 concurrency；若声明 permissions
   则 contents 只读。
2. Python 矩阵 job：``strategy.matrix.os`` 含 ``ubuntu-latest`` 与
   ``windows-latest`` 且 ``runs-on`` 使用 ``matrix.os``；步骤按序完成 checkout、
   setup-uv（Python 3.13）、``uv sync --locked``、``ruff check .``、
   ``ruff format --check .``、``mypy src/se``、Node 22 + UI 构建，最后运行全量
   ``pytest -q``（不得带 marker 过滤）。
3. UI ubuntu job：checkout、setup-node 22 + npm cache lockfile、``npm ci``
   （cwd 或 --prefix 指向 src/ui）、真实 build、``npm test``/``npm run test``；
   不得出现未实现的 lint/typecheck/gen:check 假步骤。
4. 离线 e2e ubuntu job：checkout、setup-uv 3.13、``uv sync --locked``、
   setup-node 22、``uv run pytest -m e2e``，并在 pytest 前准备 UI dist
   （直接构建或通过 artifact 下载）；不注入模型 API key / secrets。
5. 无占位 echo/空步骤、无 ``||`` 吞错、无 ``continue-on-error: true``；CI 引用
   的脚本/文件必须真实存在，npm 脚本必须真实定义且非占位；缺失的规格命令
   （lint/typecheck/分层测试/schema 生成）已登记为 BACKLOG #67 / #68 TODO，
   而不是伪造进 CI。
6. 本地门禁等价：uv.lock、pyproject 工具配置、UI lockfile/package.json
   build/test 脚本存在；快速执行 ``ruff check .`` 与 ``ruff format --check .``。

当前 #63 未实现（旧单 Windows job，无 Ubuntu 矩阵/format/独立 UI/e2e）时
本脚本失败退出 1。所有检查只读仓库文件，不联网、不使用任何 key。
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover - 依赖由 uv sync 提供
    print(f"FAIL workflow-yaml-library: PyYAML 不可用: {exc}")
    raise SystemExit(1) from exc

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO / ".github" / "workflows"
UI_DIR = REPO / "src" / "ui"
GAP_UI_SCRIPTS = {"lint", "typecheck", "gen:check", "test:unit", "test:contract", "test:e2e"}
BIN_PACKAGES = {
    "vite": "vite",
    "vitest": "vitest",
    "tsc": "typescript",
    "eslint": "eslint",
    "prettier": "prettier",
}
UV_RUN_VALUE_OPTS = {
    "--python",
    "--with",
    "--with-editable",
    "--with-requirements",
    "--directory",
    "--project",
    "--env-file",
    "--index",
    "--extra-index-url",
    "--find-links",
    "--config-file",
    "-p",
    "--package",
    "--group",
    "--refresh-package",
    "--constraint",
    "--overrides",
    "--exclude-newer",
    "--fork-strategy",
    "--no-binary",
    "--only-binary",
    "--index-strategy",
    "--keyring-provider",
    "--link-mode",
    "--cache-dir",
    "--python-preference",
    "--python-fetch",
    "--resolution",
    "--prerelease",
    "--script",
    "--gui-script",
    "--env",
    "--refresh",
}
PYTEST_VALUE_OPTS = {
    "-m",
    "-k",
    "-c",
    "-o",
    "-p",
    "-W",
    "-n",
    "--junitxml",
    "--junit-xml",
    "--rootdir",
    "--config-file",
    "--override-ini",
    "--basetemp",
    "--color",
    "--tb",
    "--capture",
    "--durations",
    "--durations-min",
    "--maxfail",
    "--confcutdir",
    "--ignore",
    "--ignore-glob",
    "--deselect",
    "--log-level",
    "--log-file",
    "--log-format",
    "--timeout",
    "--timeout-method",
    "--dist",
    "--numprocesses",
    "--plugin",
    "--import-mode",
}
RUFF_CHECK_WEAKEN = {
    "--fix",
    "--fix-only",
    "--add-noqa",
    "--ignore",
    "--extend-ignore",
    "--exclude",
    "--extend-exclude",
    "--select",
    "--extend-select",
    "--per-file-ignores",
}
RUFF_FORMAT_WEAKEN = {"--exclude", "--extend-exclude"}
MYPY_WEAKEN = {
    "--ignore-errors",
    "--ignore-missing-imports",
    "--exclude",
    "--disable-error-code",
    "--no-check-untyped-defs",
}
API_KEY_RE = re.compile(
    r"(?i)(anthropic_api_key|openai_api_key|anthropic_base_url|\bse_provider\b|"
    r"secrets\.|\b[A-Z0-9_]*API_KEY\b)"
)


@dataclass
class Command:
    text: str
    tokens: list[str]
    cwd: str
    step_index: int
    cmd_index: int

    @property
    def order(self) -> tuple[int, int]:
        return (self.step_index, self.cmd_index)


@dataclass
class Step:
    index: int
    uses: str
    with_: dict[str, Any]
    run: Any
    commands: list[Command]
    env: dict[str, Any]
    working_directory: str


@dataclass
class Job:
    id: str
    raw: dict[str, Any]
    steps: list[Step]
    env: dict[str, Any]
    working_directory: str
    runs_on: Any


@dataclass
class WorkflowData:
    doc: dict[str, Any]
    jobs: list[Job]
    env: dict[str, Any]
    hygiene: list[str]


@dataclass
class NpmCall:
    command: Command
    sub: str
    script: str | None
    project_dir: str


@dataclass
class NodeCandidate:
    step: Step
    version: Any
    version_ok: bool
    cache: Any
    cache_ok: bool
    dep_raw: Any
    lock_ok: bool


RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, problems: list[str]) -> None:
    RESULTS.append((name, not problems, "; ".join(problems)))


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _norm_rel(raw: str) -> str:
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _join_rel(base: str, tail: str) -> str:
    if not base:
        return _norm_rel(tail)
    if not tail:
        return _norm_rel(base)
    return _norm_rel(f"{base}/{tail}")


def _action_is(uses: str, action: str) -> bool:
    if not uses:
        return False
    head = uses.strip().lower().split("@", 1)[0]
    return head == action.lower()


def _step_uses(job: Job, action: str) -> list[Step]:
    return [step for step in job.steps if _action_is(step.uses, action)]


def _is_truthy_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", text)
        if match:
            text = match.group(1).strip()
        return text in {"true", "yes", "on", "1"}
    return False


def _strip_env_assignments(tokens: list[str]) -> list[str]:
    index = 0
    while index < len(tokens) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[index]):
        index += 1
    return tokens[index:]


def _tokenize(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return command.split()


def _split_shell_commands(script: str) -> tuple[list[str], int]:
    text = script.replace("\r\n", "\n").replace("\r", "\n").replace("\\\n", " ")
    commands: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    or_count = 0
    index = 0
    length = len(text)

    def flush() -> None:
        joined = "".join(buf).strip()
        buf.clear()
        if joined:
            commands.append(joined)

    while index < length:
        char = text[index]
        if quote:
            buf.append(char)
            if char == "\\" and quote == '"' and index + 1 < length:
                buf.append(text[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if text.startswith("${{", index):
            end = text.find("}}", index + 3)
            if end == -1:
                buf.append(text[index:])
                break
            buf.append(text[index : end + 2])
            index = end + 2
            continue
        if char in ("'", '"'):
            quote = char
            buf.append(char)
            index += 1
            continue
        if char == "#" and (not buf or "".join(buf)[-1].isspace()):
            flush()
            newline = text.find("\n", index)
            index = length if newline == -1 else newline + 1
            continue
        if text.startswith("&&", index):
            flush()
            index += 2
            continue
        if text.startswith("||", index):
            or_count += 1
            flush()
            index += 2
            continue
        if char in (";", "\n"):
            flush()
            index += 1
            continue
        buf.append(char)
        index += 1
    flush()
    return commands, or_count


def _job_working_directory(raw: dict[str, Any]) -> str:
    defaults = _mapping(raw.get("defaults"))
    run = _mapping(defaults.get("run"))
    value = run.get("working-directory")
    if isinstance(value, str) and value.strip():
        return _norm_rel(value)
    return ""


def _build_workflow_data(doc: dict[str, Any]) -> WorkflowData:
    hygiene: list[str] = []
    wf_env = _mapping(doc.get("env"))
    raw_jobs = doc.get("jobs")
    jobs: list[Job] = []
    if not isinstance(raw_jobs, dict) or not raw_jobs:
        hygiene.append("jobs 缺失或不是非空 mapping")
        raw_jobs = {}
    for job_id_raw, job_raw in raw_jobs.items():
        job_id = str(job_id_raw)
        if not isinstance(job_raw, dict):
            hygiene.append(f"job {job_id} 不是 mapping")
            continue
        job_env = _mapping(job_raw.get("env"))
        job_wd = _job_working_directory(job_raw)
        if _is_truthy_bool(job_raw.get("continue-on-error")):
            hygiene.append(f"job {job_id} 设置了 continue-on-error=true")
        steps_raw = job_raw.get("steps")
        if not isinstance(steps_raw, list) or not steps_raw:
            hygiene.append(f"job {job_id} 缺少非空 steps")
            steps_raw = []
        steps: list[Step] = []
        for step_index, step_raw in enumerate(steps_raw):
            if not isinstance(step_raw, dict):
                hygiene.append(f"job {job_id} step#{step_index} 不是 mapping")
                steps.append(Step(step_index, "", {}, None, [], {}, job_wd))
                continue
            uses_val = step_raw.get("uses")
            uses = uses_val.strip() if isinstance(uses_val, str) else ""
            if uses_val is not None and not uses:
                hygiene.append(f"job {job_id} step#{step_index} uses 为空/非字符串")
            with_raw = step_raw.get("with")
            with_map = _mapping(with_raw)
            if with_raw is not None and not isinstance(with_raw, dict):
                hygiene.append(f"job {job_id} step#{step_index} with 不是 mapping")
            env_raw = step_raw.get("env")
            step_env = _mapping(env_raw)
            if env_raw is not None and not isinstance(env_raw, dict):
                hygiene.append(f"job {job_id} step#{step_index} env 不是 mapping")
            step_wd_val = step_raw.get("working-directory")
            step_wd = job_wd
            if step_wd_val is not None:
                if isinstance(step_wd_val, str) and step_wd_val.strip():
                    step_wd = _norm_rel(step_wd_val)
                else:
                    hygiene.append(f"job {job_id} step#{step_index} working-directory 非法")
            if _is_truthy_bool(step_raw.get("continue-on-error")):
                hygiene.append(f"job {job_id} step#{step_index} 设置了 continue-on-error=true")
            run_present = "run" in step_raw
            run_val = step_raw.get("run")
            has_uses = bool(uses)
            if not has_uses and not run_present:
                hygiene.append(f"job {job_id} step#{step_index} 既无 uses 也无 run")
            if has_uses and run_present:
                hygiene.append(f"job {job_id} step#{step_index} 同时含 uses 与 run")
            commands: list[Command] = []
            if run_present:
                if not isinstance(run_val, str):
                    hygiene.append(f"job {job_id} step#{step_index} run 不是字符串")
                else:
                    chunks, or_count = _split_shell_commands(run_val)
                    if or_count:
                        hygiene.append(f"job {job_id} step#{step_index} run 使用 || 吞错/兜底")
                    if not run_val.strip() or not chunks:
                        hygiene.append(f"job {job_id} step#{step_index} run 为空")
                    for cmd_index, chunk in enumerate(chunks):
                        commands.append(
                            Command(
                                " ".join(chunk.split()),
                                _tokenize(chunk),
                                step_wd,
                                step_index,
                                cmd_index,
                            )
                        )
                    real = 0
                    step_problem = False
                    for cmd in commands:
                        tokens = _strip_env_assignments(cmd.tokens)
                        if not tokens:
                            hygiene.append(
                                f"job {job_id} step#{step_index} 空命令: {cmd.text[:80]!r}"
                            )
                            step_problem = True
                            continue
                        exe = Path(tokens[0].replace("\\", "/")).name.lower()
                        if exe == "echo":
                            continue
                        if exe in ("true", ":"):
                            hygiene.append(
                                f"job {job_id} step#{step_index} 占位/吞错命令: {cmd.text[:80]!r}"
                            )
                            step_problem = True
                            continue
                        if exe == "exit" and (
                            len(tokens) == 1 or all(token in ("0",) for token in tokens[1:])
                        ):
                            hygiene.append(
                                f"job {job_id} step#{step_index} 占位/吞错命令: {cmd.text[:80]!r}"
                            )
                            step_problem = True
                            continue
                        if exe == "set" and ("+e" in tokens[1:] or "+o" in tokens[1:]):
                            hygiene.append(
                                f"job {job_id} step#{step_index} 关闭错误传播: {cmd.text[:80]!r}"
                            )
                            step_problem = True
                            continue
                        real += 1
                    if commands and real == 0 and not step_problem:
                        hygiene.append(
                            f"job {job_id} step#{step_index} 仅含 echo 占位: "
                            f"{run_val.strip()[:80]!r}"
                        )
            steps.append(Step(step_index, uses, with_map, run_val, commands, step_env, step_wd))
        runs_on = job_raw.get("runs-on")
        jobs.append(Job(job_id, job_raw, steps, job_env, job_wd, runs_on))
    return WorkflowData(doc, jobs, wf_env, hygiene)


def _resolve_env_value(value: Any, env: dict[str, Any]) -> Any:
    seen = 0
    current = value
    while isinstance(current, str):
        match = re.fullmatch(r"\$\{\{\s*env\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", current.strip())
        if not match or seen > 5:
            break
        key = match.group(1)
        if key not in env:
            return None
        current = env[key]
        seen += 1
    return current


def _env_for(job: Job, step: Step | None, wf: WorkflowData) -> dict[str, Any]:
    merged = dict(wf.env)
    merged.update(job.env)
    if step is not None:
        merged.update(step.env)
    return merged


def _version_matches(value: Any, base: str) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, float):
        text = f"{value:g}"
    else:
        text = str(value).strip()
    if text.lower().startswith("v"):
        text = text[1:]
    if not re.fullmatch(r"\d+(?:\.\d+)*(?:\.(?:x|\*))?", text):
        return False
    got = text.split(".")
    expected = base.split(".")
    if len(got) < len(expected):
        return False
    return all(got[index] == expected[index] for index in range(len(expected)))


def _matrix_os_list(job: Job) -> list[str]:
    strategy = _mapping(job.raw.get("strategy"))
    matrix = _mapping(strategy.get("matrix"))
    os_val = matrix.get("os")
    if isinstance(os_val, str):
        return [os_val.strip()]
    if isinstance(os_val, list):
        return [str(item).strip() for item in os_val if isinstance(item, str)]
    return []


def _runs_on_matrix_os(job: Job) -> bool:
    runs_on = job.runs_on
    return isinstance(runs_on, str) and bool(
        re.fullmatch(r"\$\{\{\s*matrix\.os\s*\}\}", runs_on.strip())
    )


def _runs_on_ubuntu_latest(job: Job) -> bool:
    runs_on = job.runs_on
    if not isinstance(runs_on, str):
        return False
    text = runs_on.strip()
    if text.lower() == "ubuntu-latest":
        return True
    return bool(re.fullmatch(r"\$\{\{\s*matrix\.os\s*\}\}", text)) and set(
        _matrix_os_list(job)
    ) == {"ubuntu-latest"}


def _uv_sync_commands(job: Job) -> list[tuple[Command, list[str]]]:
    found: list[tuple[Command, list[str]]] = []
    for step in job.steps:
        for cmd in step.commands:
            tokens = _strip_env_assignments(cmd.tokens)
            if len(tokens) >= 2 and Path(tokens[0]).name.lower() == "uv" and tokens[1] == "sync":
                found.append((cmd, tokens[2:]))
    return found


def _unwrap_uv_run(tokens: list[str]) -> list[str] | None:
    toks = _strip_env_assignments(tokens)
    if len(toks) < 3 or Path(toks[0].replace("\\", "/")).name.lower() != "uv":
        return None
    if toks[1] != "run":
        return None
    index = 2
    while index < len(toks) and toks[index].startswith("-"):
        opt = toks[index]
        if opt == "--":
            index += 1
            break
        if "=" in opt or opt not in UV_RUN_VALUE_OPTS:
            index += 1
        else:
            index += 2
    return toks[index:] if index < len(toks) else None


def _extract_tool(tokens: list[str]) -> tuple[str, list[str]]:
    toks = _strip_env_assignments(tokens)
    if not toks:
        return "", []
    raw_exe = Path(toks[0].replace("\\", "/")).name.lower()
    if raw_exe.startswith("python") and len(toks) >= 3 and toks[1] == "-m":
        raw_exe = Path(toks[2].replace("\\", "/")).name.lower()
        rest = toks[3:]
    else:
        rest = toks[1:]
    if raw_exe.endswith(".exe"):
        raw_exe = raw_exe[: -len(".exe")]
    return raw_exe, rest


def _uv_tool_calls(job: Job, tool_names: set[str]) -> list[tuple[Command, str, list[str]]]:
    calls: list[tuple[Command, str, list[str]]] = []
    for step in job.steps:
        for cmd in step.commands:
            inner = _unwrap_uv_run(cmd.tokens)
            if inner is None:
                continue
            tool, args = _extract_tool(inner)
            if tool in tool_names:
                calls.append((cmd, tool, args))
    return calls


def _flag_base(token: str) -> str:
    return token.split("=", 1)[0]


def _ruff_check_problems(args: list[str]) -> list[str]:
    problems: list[str] = []
    if not args or args[0] != "check":
        return [f"ruff 命令不是 check 子命令: {args!r}"]
    rest = args[1:]
    if "." not in rest:
        problems.append(f"ruff check 缺少目标 '.'（实际 {args!r}）")
    for token in rest:
        if _flag_base(token) in RUFF_CHECK_WEAKEN:
            problems.append(f"ruff check 使用削弱/自动修复标志 {token!r}")
    return problems


def _ruff_format_problems(args: list[str]) -> list[str]:
    problems: list[str] = []
    if not args or args[0] != "format":
        return [f"ruff 命令不是 format 子命令: {args!r}"]
    rest = args[1:]
    if "--check" not in rest:
        problems.append(f"ruff format 缺少 --check（实际 {args!r}）")
    if "." not in rest:
        problems.append(f"ruff format 缺少目标 '.'（实际 {args!r}）")
    for token in rest:
        if _flag_base(token) in RUFF_FORMAT_WEAKEN:
            problems.append(f"ruff format 使用削弱标志 {token!r}")
    return problems


def _mypy_problems(args: list[str]) -> list[str]:
    problems: list[str] = []
    targets = [token.rstrip("/") for token in args if not token.startswith("-")]
    if "src/se" not in targets:
        problems.append(f"mypy 缺少目标 src/se（实际 {args!r}）")
    for token in args:
        if _flag_base(token) in MYPY_WEAKEN:
            problems.append(f"mypy 使用削弱标志 {token!r}")
    return problems


def _pytest_common_problems(args: list[str], marker: str | None) -> list[str]:
    problems: list[str] = []
    markers: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "-m":
            value = args[index + 1] if index + 1 < len(args) else ""
            markers.append(" ".join(value.split()))
            index += 2
            continue
        if token.startswith("-m") and len(token) > 2 and not token.startswith("--"):
            markers.append(" ".join(token[2:].lstrip("=").split()))
            index += 1
            continue
        if token == "-k" or (
            token.startswith("-k") and len(token) > 2 and not token.startswith("--")
        ):
            problems.append(f"pytest 不得用 -k 过滤: {token!r}")
            index += 2 if token == "-k" else 1
            continue
        base = _flag_base(token)
        if token in ("-x", "--exitfirst"):
            problems.append(f"pytest 不得遇错即停: {token!r}")
        if base == "--maxfail":
            problems.append(f"pytest 不得限制失败数: {token!r}")
        if base in ("--lf", "--last-failed", "--ff", "--failed-first"):
            problems.append(f"pytest 不得只跑历史失败: {token!r}")
        if base in ("--ignore", "--ignore-glob", "--deselect"):
            problems.append(f"pytest 不得排除测试: {token!r}")
        index += 1
    if marker is None:
        for item in markers:
            problems.append(f"全量 pytest 不得带 -m 过滤: {item!r}")
    else:
        if len(markers) != 1:
            problems.append(f"pytest 必须恰带一个 -m {marker}（实际 {markers!r}）")
        elif markers[0] != marker:
            problems.append(f"pytest marker 必须为 {marker!r}（实际 {markers!r}）")
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            problems.append("pytest 不得用 -- 限定测试路径")
            break
        if token.startswith("-"):
            base = _flag_base(token)
            if token in ("-m", "-k") or (base in PYTEST_VALUE_OPTS and "=" not in token):
                index += 2
            else:
                index += 1
            continue
        problems.append(f"pytest 不得限定测试路径: {token!r}")
        index += 1
    return problems


def _is_quiet(args: list[str]) -> bool:
    return any(token in ("-q", "--quiet") or re.fullmatch(r"-q{2,}", token) for token in args)


def _arg_marker_values(args: list[str]) -> list[str]:
    values: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "-m" and index + 1 < len(args):
            values.append(" ".join(args[index + 1].split()))
            index += 2
            continue
        if token.startswith("-m") and len(token) > 2 and not token.startswith("--"):
            values.append(" ".join(token[2:].lstrip("=").split()))
        index += 1
    return values


def _pytest_e2e_calls(job: Job) -> list[tuple[Command, list[str]]]:
    found: list[tuple[Command, list[str]]] = []
    for cmd, _tool, args in _uv_tool_calls(job, {"pytest"}):
        if _arg_marker_values(args) == ["e2e"]:
            found.append((cmd, args))
    return found


def _full_pytest_calls(job: Job) -> list[tuple[Command, list[str]]]:
    found: list[tuple[Command, list[str]]] = []
    for cmd, _tool, args in _uv_tool_calls(job, {"pytest"}):
        if _pytest_common_problems(args, None):
            continue
        if _is_quiet(args):
            found.append((cmd, args))
    return found


def _parse_npm(cmd: Command) -> NpmCall | None:
    toks = _strip_env_assignments(cmd.tokens)
    if not toks:
        return None
    exe = Path(toks[0].replace("\\", "/")).name.lower()
    if exe.endswith(".exe"):
        exe = exe[: -len(".exe")]
    if exe != "npm":
        return None
    rest = toks[1:]
    prefix: str | None = None
    positional: list[str] = []
    value_opts = {"--loglevel", "--workspace", "-w", "--cache", "--omit", "--include", "--tag"}
    index = 0
    while index < len(rest):
        token = rest[index]
        if token == "--prefix":
            if index + 1 < len(rest):
                prefix = rest[index + 1]
                index += 2
            else:
                index += 1
            continue
        if token.startswith("--prefix="):
            prefix = token.split("=", 1)[1]
            index += 1
            continue
        if token in value_opts:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        positional.append(token)
        index += 1
    if not positional:
        return None
    sub = positional[0]
    script: str | None = None
    if sub == "ci":
        pass
    elif sub in ("test", "t"):
        script = "test"
    elif sub == "run":
        script = positional[1] if len(positional) >= 2 else None
    elif sub == "start":
        script = "start"
    elif sub == "build":
        script = "build"
    else:
        script = sub
    project = _join_rel(cmd.cwd, prefix) if prefix else _norm_rel(cmd.cwd)
    return NpmCall(cmd, sub, script, project)


def _npm_calls(job: Job) -> list[NpmCall]:
    calls: list[NpmCall] = []
    for step in job.steps:
        for cmd in step.commands:
            parsed = _parse_npm(cmd)
            if parsed is not None:
                calls.append(parsed)
    return calls


def _is_ci(call: NpmCall) -> bool:
    return call.sub == "ci" and call.project_dir == "src/ui"


def _is_build(call: NpmCall) -> bool:
    return call.project_dir == "src/ui" and (
        call.sub == "build" or (call.sub == "run" and call.script == "build")
    )


def _is_test(call: NpmCall) -> bool:
    return call.project_dir == "src/ui" and (
        call.sub in ("test", "t") or (call.sub == "run" and call.script == "test")
    )


def _node_candidates(job: Job, wf: WorkflowData) -> list[NodeCandidate]:
    candidates: list[NodeCandidate] = []
    for step in _step_uses(job, "actions/setup-node"):
        env = _env_for(job, step, wf)
        version = _resolve_env_value(step.with_.get("node-version"), env)
        cache = _resolve_env_value(step.with_.get("cache"), env)
        dep_raw = _resolve_env_value(step.with_.get("cache-dependency-path"), env)
        version_ok = _version_matches(version, "22")
        cache_ok = isinstance(cache, str) and cache.strip().lower() == "npm"
        items: list[str] = []
        if isinstance(dep_raw, list):
            items = [str(item) for item in dep_raw]
        elif isinstance(dep_raw, str):
            items = re.split(r"[\n,]", dep_raw)
        lock_ok = False
        for item in items:
            text = item.strip().strip("'\"").replace("\\", "/")
            if not text:
                continue
            text = re.sub(r"^\$\{\{\s*github\.workspace\s*\}\}/?", "", text)
            normalized = _norm_rel(text)
            if normalized == "src/ui/package-lock.json":
                lock_ok = True
            elif job.working_directory == "src/ui" and normalized == "package-lock.json":
                lock_ok = True
            elif step.working_directory == "src/ui" and normalized == "package-lock.json":
                lock_ok = True
        candidates.append(
            NodeCandidate(step, version, version_ok, cache, cache_ok, dep_raw, lock_ok)
        )
    return candidates


def _node_candidate_detail(candidates: list[NodeCandidate]) -> str:
    if not candidates:
        return "未找到 actions/setup-node 步骤"
    parts = []
    for item in candidates:
        parts.append(
            f"step#{item.step.index}(node-version={item.version!r}, cache={item.cache!r}, "
            f"cache-dependency-path={item.dep_raw!r}, version_ok={item.version_ok}, "
            f"cache_ok={item.cache_ok}, lock_ok={item.lock_ok})"
        )
    return "; ".join(parts)


def _uv_setup_detail(job: Job, wf: WorkflowData) -> tuple[bool, str]:
    steps = _step_uses(job, "astral-sh/setup-uv")
    if not steps:
        return False, "未找到 astral-sh/setup-uv 步骤"
    details = []
    for step in steps:
        env = _env_for(job, step, wf)
        version = _resolve_env_value(step.with_.get("python-version"), env)
        if _version_matches(version, "3.13"):
            return True, f"step#{step.index} python-version={version!r}"
        details.append(f"step#{step.index} python-version={version!r}")
    return False, "setup-uv 必须显式安装 Python 3.13；实际 " + ", ".join(details)


def _checkout_step(job: Job) -> Step | None:
    steps = _step_uses(job, "actions/checkout")
    return steps[0] if steps else None


def _find_python_jobs(wf: WorkflowData) -> list[Job]:
    return [
        job for job in wf.jobs if {"ubuntu-latest", "windows-latest"} <= set(_matrix_os_list(job))
    ]


def _find_e2e_jobs(wf: WorkflowData) -> list[Job]:
    return [job for job in wf.jobs if _pytest_e2e_calls(job)]


def _find_ui_jobs(wf: WorkflowData) -> list[Job]:
    found: list[Job] = []
    for job in wf.jobs:
        if {"ubuntu-latest", "windows-latest"} <= set(_matrix_os_list(job)):
            continue
        if _pytest_e2e_calls(job):
            continue
        calls = _npm_calls(job)
        if (
            any(_is_ci(call) for call in calls)
            and any(_is_build(call) for call in calls)
            and any(_is_test(call) for call in calls)
        ):
            found.append(job)
    return found


def _dist_path_ok(path_value: Any) -> bool:
    if not isinstance(path_value, str):
        return False
    for item in re.split(r"[\n,]", path_value):
        text = item.strip().strip("'\"").replace("\\", "/")
        if not text:
            continue
        text = re.sub(r"^\$\{\{\s*github\.workspace\s*\}\}/?", "", text)
        for suffix in ("/**/*", "/**", "/*", "/"):
            if text.endswith(suffix):
                text = text[: -len(suffix)]
                break
        while text.startswith("./"):
            text = text[2:]
        if _norm_rel(text) == "src/ui/dist":
            return True
    return False


def _upload_artifact_name(step: Step, job: Job, wf: WorkflowData) -> str | None:
    env = _env_for(job, step, wf)
    name = _resolve_env_value(step.with_.get("name"), env)
    return name.strip() if isinstance(name, str) and name.strip() else None


def _producer_artifact_names(wf: WorkflowData) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for producer in wf.jobs:
        calls = _npm_calls(producer)
        ci_calls = [call for call in calls if _is_ci(call)]
        build_calls = [call for call in calls if _is_build(call)]
        for step in _step_uses(producer, "actions/upload-artifact"):
            env = _env_for(producer, step, wf)
            name = _upload_artifact_name(step, producer, wf)
            path = _resolve_env_value(step.with_.get("path"), env)
            if not name or not _dist_path_ok(path):
                continue
            built = any(
                ci.command.step_index < step.index
                and build.command.step_index < step.index
                and ci.command.order < build.command.order
                for ci in ci_calls
                for build in build_calls
            )
            if built:
                result.setdefault(name, set()).add(producer.id)
    return result


def _artifact_dist_before(job: Job, before_order: tuple[int, int], wf: WorkflowData) -> bool:
    producers = _producer_artifact_names(wf)
    if not producers:
        return False
    requires = job.raw.get("needs")
    needs: set[str] = set()
    if isinstance(requires, str):
        needs.add(requires)
    elif isinstance(requires, list):
        needs.update(str(item) for item in requires)
    for step in _step_uses(job, "actions/download-artifact"):
        if step.index >= before_order[0]:
            continue
        env = _env_for(job, step, wf)
        name = _resolve_env_value(step.with_.get("name"), env)
        if not isinstance(name, str):
            continue
        for producer_id in producers.get(name.strip(), set()):
            if producer_id == job.id or producer_id in needs:
                return True
    return False


def _dist_ready_before(
    job: Job, before_order: tuple[int, int], wf: WorkflowData
) -> tuple[bool, str]:
    calls = _npm_calls(job)
    ci_calls = [call for call in calls if _is_ci(call)]
    build_calls = [call for call in calls if _is_build(call)]
    direct = any(
        ci.command.order < build.command.order < before_order
        for ci in ci_calls
        for build in build_calls
    )
    if direct:
        return True, "本地 npm ci + build src/ui"
    if _artifact_dist_before(job, before_order, wf):
        return True, "下载上游 job 的 src/ui/dist artifact"
    return (
        False,
        "pytest 前缺少 UI dist 准备：需本地 npm ci + build src/ui，或带 needs 下载上游 "
        "src/ui/dist artifact",
    )


def _no_api_keys(doc: dict[str, Any]) -> list[str]:
    problems: list[str] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                key_text = str(key)
                if API_KEY_RE.search(key_text):
                    problems.append(f"禁止在 CI 注入模型 key/secret: {path}.{key_text}")
                walk(item, f"{path}.{key_text}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        elif isinstance(value, str):
            if API_KEY_RE.search(value):
                problems.append(f"禁止在 CI 引用模型 key/secret: {path}={value[:60]!r}")

    walk(doc, "workflow")
    return problems


def _workflow_file_problems(wf: WorkflowData) -> list[str]:
    problems: list[str] = []
    for job in wf.jobs:
        if job.working_directory and "${{" not in job.working_directory:
            if not (REPO / job.working_directory).is_dir():
                problems.append(f"job {job.id} working-directory 不存在: {job.working_directory!r}")
        for step in job.steps:
            if step.working_directory and step.working_directory != job.working_directory:
                if (
                    "${{" not in step.working_directory
                    and not (REPO / step.working_directory).is_dir()
                ):
                    problems.append(
                        f"job {job.id} step#{step.index} working-directory 不存在: "
                        f"{step.working_directory!r}"
                    )
    return problems


def _file_refs_from_tokens(tokens: list[str], base: Path) -> list[tuple[str, Path]]:
    toks = _strip_env_assignments(tokens)
    inner = _unwrap_uv_run(toks)
    if inner is not None:
        toks = inner
    if not toks:
        return []
    raw_exe = Path(toks[0].replace("\\", "/")).name.lower()
    refs: list[tuple[str, Path]] = []
    if raw_exe.startswith("python") or re.fullmatch(r"py(?:thon)?\d*(?:\.\d+)?\.exe", raw_exe):
        index = 1
        while index < len(toks) and toks[index].startswith("-"):
            if toks[index] == "-m":
                return []
            if toks[index] in ("-W", "-X"):
                index += 2
            else:
                index += 1
        if index < len(toks) and toks[index].endswith(".py"):
            arg = toks[index]
            refs.append((arg, (base / arg).resolve()))
        return refs
    if raw_exe == "node":
        index = 1
        while index < len(toks) and toks[index].startswith("-"):
            token = toks[index]
            if token in ("-e", "--eval", "-p", "--print"):
                return []
            if token in ("-r", "--require", "--import", "--loader"):
                index += 2
            else:
                index += 1
        if index < len(toks) and not toks[index].startswith("-"):
            arg = toks[index]
            if "/" in arg or "\\" in arg or arg.endswith((".js", ".mjs", ".cjs", ".ts", ".tsx")):
                refs.append((arg, (base / arg).resolve()))
        return refs
    return refs


def _script_placeholder(value: str) -> bool:
    chunks, or_count = _split_shell_commands(value)
    if or_count:
        return True
    if not chunks:
        return True
    real = 0
    for chunk in chunks:
        tokens = _strip_env_assignments(_tokenize(chunk))
        if not tokens:
            continue
        exe = Path(tokens[0].replace("\\", "/")).name.lower()
        if exe == "echo":
            continue
        if exe in ("true", ":"):
            return True
        if exe == "exit" and all(token in ("0",) for token in tokens[1:]):
            return True
        real += 1
    return real == 0


def _script_problems(
    script_name: str, value: Any, package: dict[str, Any], project_dir: Path
) -> list[str]:
    problems: list[str] = []
    if not isinstance(value, str) or not value.strip():
        return [f"package.json 脚本 {script_name!r} 为空"]
    if _script_placeholder(value):
        return [f"package.json 脚本 {script_name!r} 是占位/吞错命令: {value!r}"]
    chunks, or_count = _split_shell_commands(value)
    if or_count:
        problems.append(f"package.json 脚本 {script_name!r} 使用 || 兜底: {value!r}")
    deps = _mapping(package.get("dependencies"))
    dev_deps = _mapping(package.get("devDependencies"))
    available = set(deps) | set(dev_deps)
    for chunk in chunks:
        tokens = _strip_env_assignments(_tokenize(chunk))
        if not tokens:
            continue
        first = Path(tokens[0].replace("\\", "/")).name.lower()
        for ref_text, ref_path in _file_refs_from_tokens(tokens, project_dir):
            if not ref_path.is_file():
                problems.append(f"package.json 脚本 {script_name!r} 引用不存在的文件 {ref_text!r}")
        if first in ("node", "npm", "npx", "uv", "python", "python3"):
            continue
        package_name = BIN_PACKAGES.get(first, first)
        if package_name not in available:
            problems.append(f"package.json 脚本 {script_name!r} 使用未声明的工具 {first!r}")
    return problems


def _workflow_command_reference_problems(wf: WorkflowData) -> list[str]:
    problems: list[str] = []
    package_path = UI_DIR / "package.json"
    for job in wf.jobs:
        for step in job.steps:
            for cmd in step.commands:
                tokens = _strip_env_assignments(cmd.tokens)
                inner = _unwrap_uv_run(tokens)
                if inner is not None:
                    tokens = inner
                if tokens:
                    exe = Path(tokens[0].replace("\\", "/")).name.lower()
                    if exe == "npx":
                        problems.append(
                            f"job {job.id} step#{step.index} 不得用 npx 伪工具链步骤: "
                            f"{cmd.text!r}（规格缺口见 BACKLOG #67）"
                        )
                    if exe in ("tsc", "eslint", "prettier"):
                        problems.append(
                            f"job {job.id} step#{step.index} 不得直接调用未接入 npm script 的 UI "
                            f"工具 {exe!r}: {cmd.text!r}（规格缺口见 BACKLOG #67）"
                        )
                base_dir = REPO / cmd.cwd if cmd.cwd else REPO
                for ref_text, ref_path in _file_refs_from_tokens(tokens, base_dir):
                    if not ref_path.is_file():
                        hint = ""
                        if "gen_schemas" in ref_text or "gen-types" in ref_text:
                            hint = "（规格生成流水线缺失，见 BACKLOG #68）"
                        problems.append(
                            f"job {job.id} step#{step.index} 引用不存在的文件 {ref_text!r}{hint}"
                        )
                parsed = _parse_npm(cmd)
                if parsed is None:
                    continue
                project = REPO / parsed.project_dir if parsed.project_dir else REPO
                package_file = project / "package.json"
                if not package_file.is_file():
                    problems.append(
                        f"job {job.id} step#{step.index} 的 npm 命令指向无 package.json 的目录 "
                        f"{parsed.project_dir!r}: {cmd.text!r}"
                    )
                    continue
                package = _mapping(json.loads(package_file.read_text(encoding="utf-8")))
                scripts = _mapping(package.get("scripts"))
                if parsed.sub == "ci":
                    if not (project / "package-lock.json").is_file():
                        problems.append(
                            f"npm ci 缺少 lockfile: {(project / 'package-lock.json').as_posix()}"
                        )
                    continue
                if parsed.sub in ("install", "i"):
                    problems.append(
                        f"job {job.id} step#{step.index} 使用 npm install 而非 npm ci: {cmd.text!r}"
                    )
                    continue
                script_name = parsed.script
                if not script_name:
                    problems.append(
                        f"job {job.id} step#{step.index} npm 命令缺少脚本名: {cmd.text!r}"
                    )
                    continue
                if script_name not in scripts:
                    hint = ""
                    if script_name in GAP_UI_SCRIPTS:
                        hint = "（规格差异遗留，应登记在 BACKLOG #67，不得伪造进 CI）"
                    problems.append(
                        f"job {job.id} step#{step.index} 引用不存在的 package.json 脚本 "
                        f"{script_name!r}{hint}: {cmd.text!r}"
                    )
                    continue
                if package_file == package_path:
                    for item in _script_problems(
                        script_name, scripts[script_name], package, project
                    ):
                        problems.append(f"job {job.id} step#{step.index} {item}")
                elif _script_placeholder(str(scripts[script_name])):
                    problems.append(
                        f"job {job.id} step#{step.index} 脚本 {script_name!r} 为占位: "
                        f"{scripts[script_name]!r}"
                    )
    return problems


def _backlog_problems() -> list[str]:
    problems: list[str] = []
    path = REPO / "BACKLOG.json"
    if not path.is_file():
        return ["BACKLOG.json 不存在"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"BACKLOG.json 无法解析: {exc}"]
    if not isinstance(data, list):
        return ["BACKLOG.json 不是列表"]
    by_no: dict[str, dict[str, Any]] = {}
    for item in data:
        if isinstance(item, dict) and "no" in item:
            by_no[str(item.get("no"))] = item
    expectations = {"67": ["lint", "typecheck"], "68": ["schema"]}
    for no, keywords in expectations.items():
        item = by_no.get(no)
        if item is None:
            problems.append(f"BACKLOG.json 缺少规格差异遗留票 #{no}")
            continue
        status = str(item.get("status", "")).strip().lower()
        if status != "todo":
            problems.append(f"BACKLOG #{no} 状态应为 todo，实际 {item.get('status')!r}")
        acceptance = item.get("acceptance")
        acceptance_text = (
            " ".join(str(entry) for entry in acceptance)
            if isinstance(acceptance, list)
            else str(acceptance or "")
        )
        text = " ".join(
            [
                str(item.get("slug", "")),
                str(item.get("title", "")),
                str(item.get("note", "")),
                acceptance_text,
            ]
        ).lower()
        for keyword in keywords:
            if keyword not in text:
                problems.append(f"BACKLOG #{no} 未记录缺口关键词 {keyword!r}")
        if no == "67" and not any(
            word in text for word in ("缺失", "缺口", "遗留", "规格", "spec", "gap", "missing")
        ):
            problems.append("BACKLOG #67 未说明 UI 工具链缺口/规格差异")
        if no == "68" and not any(
            word in text for word in ("gen_schemas", "gen-types", "gen:check", "生成")
        ):
            problems.append("BACKLOG #68 未说明 schema/类型生成流水线缺口")
    return problems


def _repo_gate_problems() -> list[str]:
    problems: list[str] = []
    if not (REPO / "uv.lock").is_file():
        problems.append("缺少 uv.lock")
    pyproject_path = REPO / "pyproject.toml"
    if not pyproject_path.is_file():
        problems.append("缺少 pyproject.toml")
    else:
        try:
            config = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            problems.append(f"pyproject.toml 无法解析: {exc}")
            config = {}
        tool = _mapping(config.get("tool"))
        for section in ("ruff", "mypy", "pytest"):
            if section not in tool:
                problems.append(f"pyproject.toml 缺少 [tool.{section}]")
        pytest_cfg = _mapping(_mapping(tool.get("pytest")).get("ini_options"))
        markers = pytest_cfg.get("markers")
        marker_text = " ".join(str(item) for item in markers) if isinstance(markers, list) else ""
        for marker in ("unit:", "contract:", "e2e:", "live:"):
            if marker not in marker_text:
                problems.append(f"pyproject.toml pytest markers 缺少 {marker}")
        deps: list[str] = []
        project = _mapping(config.get("project"))
        if isinstance(project.get("dependencies"), list):
            deps.extend(str(item) for item in project["dependencies"])
        groups = _mapping(config.get("dependency-groups"))
        if isinstance(groups.get("dev"), list):
            deps.extend(str(item) for item in groups["dev"])
        for required in ("ruff", "mypy", "pytest"):
            if not any(re.match(rf"^{required}(?:[<>=!~\[]|$)", item) for item in deps):
                problems.append(f"pyproject.toml 依赖组缺少 {required}")
    lockfile = UI_DIR / "package-lock.json"
    package_path = UI_DIR / "package.json"
    if not lockfile.is_file():
        problems.append("缺少 src/ui/package-lock.json")
    if not package_path.is_file():
        problems.append("缺少 src/ui/package.json")
    else:
        try:
            package = _mapping(json.loads(package_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"src/ui/package.json 无法解析: {exc}")
            package = {}
        scripts = _mapping(package.get("scripts"))
        for name in ("build", "test"):
            if name not in scripts:
                problems.append(f"src/ui/package.json 缺少脚本 {name!r}")
            else:
                problems.extend(_script_problems(name, scripts[name], package, UI_DIR))
    return problems


def _run_ruff(args: list[str]) -> tuple[list[str], str]:
    try:
        completed = subprocess.run(
            ["uv", "run", "--no-sync", "ruff", *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"无法执行 ruff {args}: {exc}"], ""
    output = (completed.stdout + completed.stderr).strip()
    if completed.returncode != 0:
        tail = " | ".join(output.splitlines()[-8:])
        return [f"ruff {' '.join(args)} 退出 {completed.returncode}: {tail}"], output
    return [], output


def _evaluate_job_matrix(wf: WorkflowData) -> None:
    # ---- Python matrix job ----
    python_jobs = _find_python_jobs(wf)
    python_job = python_jobs[0] if len(python_jobs) == 1 else None
    if python_job is None:
        detail = (
            "应恰有 1 个 Python 矩阵 job（matrix.os 同时含 ubuntu-latest 与 windows-latest），"
            f"实际 {[(job.id, _matrix_os_list(job)) for job in python_jobs]}；"
            f"全部 jobs={[(job.id, job.runs_on) for job in wf.jobs]}"
        )
        check("python-job-matrix-ubuntu-windows", [detail])
    else:
        matrix_problems: list[str] = []
        oses = _matrix_os_list(python_job)
        for expected in ("ubuntu-latest", "windows-latest"):
            if expected not in oses:
                matrix_problems.append(f"matrix.os 缺少 {expected}: {oses!r}")
        if not _runs_on_matrix_os(python_job):
            matrix_problems.append(
                f"python job {python_job.id} runs-on 必须为 ${{{{ matrix.os }}}}，"
                f"实际 {python_job.runs_on!r}"
            )
        check("python-job-matrix-ubuntu-windows", matrix_problems)

        checkout = _checkout_step(python_job)
        check(
            "python-job-checkout",
            [] if checkout else [f"python job {python_job.id} 缺少 actions/checkout"],
        )
        uv_ok, uv_detail = _uv_setup_detail(python_job, wf)
        check("python-job-setup-uv-python313", [] if uv_ok else [uv_detail])

        sync_cmds = _uv_sync_commands(python_job)
        sync_locked = [cmd for cmd, opts in sync_cmds if "--locked" in opts]
        sync_problems: list[str] = []
        if not sync_locked:
            sync_problems.append(
                f"python job 缺少 uv sync --locked；实际 {[cmd.text for cmd, _opts in sync_cmds]!r}"
            )
        for _cmd, opts in sync_cmds:
            if "--no-dev" in opts:
                sync_problems.append("uv sync 不得带 --no-dev 削弱依赖安装")
                break
        check("python-job-uv-sync-locked", sync_problems)

        ruff_calls = _uv_tool_calls(python_job, {"ruff"})
        check_problems: list[str] = []
        format_problems: list[str] = []
        has_ruff_check = False
        has_ruff_format = False
        for _cmd, _tool, args in ruff_calls:
            if args and args[0] == "check":
                has_ruff_check = True
                check_problems.extend(_ruff_check_problems(args))
            elif args and args[0] == "format":
                has_ruff_format = True
                format_problems.extend(_ruff_format_problems(args))
        if not has_ruff_check:
            check_problems.append(
                "python job 缺少 uv run ruff check .；实际 ruff 调用 "
                f"{[args for _cmd, _tool, args in ruff_calls]!r}"
            )
        if not has_ruff_format:
            format_problems.append(
                "python job 缺少 uv run ruff format --check .；实际 ruff 调用 "
                f"{[args for _cmd, _tool, args in ruff_calls]!r}"
            )
        check("python-job-ruff-check", check_problems)
        check("python-job-ruff-format-check", format_problems)

        mypy_calls = _uv_tool_calls(python_job, {"mypy"})
        mypy_problems: list[str] = []
        if not mypy_calls:
            mypy_problems.append("python job 缺少 uv run mypy src/se")
        for _cmd, _tool, args in mypy_calls:
            mypy_problems.extend(_mypy_problems(args))
        check("python-job-mypy-src-se", mypy_problems)

        pytest_calls = _uv_tool_calls(python_job, {"pytest"})
        full_calls = _full_pytest_calls(python_job)
        full_problems: list[str] = []
        if not full_calls:
            full_problems.append(
                "python job 缺少全量 uv run pytest -q（不得带 -m/-k/路径过滤）；实际 pytest 调用 "
                f"{[args for _cmd, _tool, args in pytest_calls]!r}"
            )
        for _cmd, args in full_calls:
            full_problems.extend(_pytest_common_problems(args, None))
        check("python-job-full-pytest-q", full_problems)

        node_candidates = _node_candidates(python_job, wf)
        node_ok = [item for item in node_candidates if item.version_ok]
        check(
            "python-job-setup-node22",
            []
            if node_ok
            else [f"python job 缺少 Node 22 setup；{_node_candidate_detail(node_candidates)}"],
        )

        if full_calls:
            first_full = min(cmd.order for cmd, _args in full_calls)
            dist_ok, dist_detail = _dist_ready_before(python_job, first_full, wf)
            check("python-job-ui-build-prereq-before-pytest", [] if dist_ok else [dist_detail])
        else:
            check(
                "python-job-ui-build-prereq-before-pytest",
                ["缺少全量 pytest -q，无法确认 UI dist 构建前置"],
            )

        order_problems: list[str] = []
        uv_steps = _step_uses(python_job, "astral-sh/setup-uv")
        job_commands = [cmd for step in python_job.steps for cmd in step.commands]
        if checkout and uv_steps and not (checkout.index < min(s.index for s in uv_steps)):
            order_problems.append("checkout 必须在 setup-uv 之前")
        if checkout and node_ok and not (checkout.index < min(item.step.index for item in node_ok)):
            order_problems.append("checkout 必须在 setup-node 之前")
        if (
            checkout
            and job_commands
            and not (checkout.index < min(cmd.step_index for cmd in job_commands))
        ):
            order_problems.append("checkout 必须在所有 run 命令之前")
        if (
            uv_steps
            and sync_locked
            and not (min(s.index for s in uv_steps) < min(cmd.step_index for cmd in sync_locked))
        ):
            order_problems.append("setup-uv 必须在 uv sync --locked 之前")
        if sync_locked:
            earliest_sync = min(cmd.order for cmd in sync_locked)
            tool_calls = _uv_tool_calls(python_job, {"ruff", "mypy", "pytest"})
            for cmd, _tool, _args in tool_calls:
                if cmd.order < earliest_sync:
                    order_problems.append(f"uv sync --locked 必须在 {cmd.text!r} 之前")
                    break
        calls = _npm_calls(python_job)
        ci_calls = [call for call in calls if _is_ci(call)]
        build_calls = [call for call in calls if _is_build(call)]
        if (
            node_ok
            and ci_calls
            and not (
                min(item.step.index for item in node_ok)
                < min(call.command.step_index for call in ci_calls)
            )
        ):
            order_problems.append("setup-node 必须在 npm ci 之前")
        if (
            ci_calls
            and build_calls
            and not any(
                ci.command.order < build.command.order for ci in ci_calls for build in build_calls
            )
        ):
            order_problems.append("npm ci 必须在 UI build 之前")
        if full_calls and build_calls:
            first_full = min(cmd.order for cmd, _args in full_calls)
            if not any(build.command.order < first_full for build in build_calls):
                order_problems.append("UI build 必须在全量 pytest -q 之前")
        check("python-job-step-order", order_problems)

    # ---- UI job ----
    ui_jobs = _find_ui_jobs(wf)
    ui_job = ui_jobs[0] if len(ui_jobs) == 1 else None
    if ui_job is None:
        check(
            "ui-job-identified-ubuntu-npm-ci-build-test",
            [
                "应恰有 1 个 UI job（npm ci + build + test 指向 src/ui），实际候选 "
                f"{[job.id for job in ui_jobs]}；全部 jobs={[job.id for job in wf.jobs]}"
            ],
        )
    else:
        ui_id_problems: list[str] = []
        if not _runs_on_ubuntu_latest(ui_job):
            ui_id_problems.append(
                f"UI job {ui_job.id} runs-on 必须为 ubuntu-latest，实际 {ui_job.runs_on!r}"
            )
        check("ui-job-identified-ubuntu-npm-ci-build-test", ui_id_problems)

        checkout = _checkout_step(ui_job)
        check(
            "ui-job-checkout",
            [] if checkout else [f"UI job {ui_job.id} 缺少 actions/checkout"],
        )
        node_candidates = _node_candidates(ui_job, wf)
        node_ok = [
            item for item in node_candidates if item.version_ok and item.cache_ok and item.lock_ok
        ]
        check(
            "ui-job-setup-node22-npm-cache-lockfile",
            []
            if node_ok
            else [
                "UI job 需要 setup-node Node 22 + cache npm + src/ui/package-lock.json；实际 "
                + _node_candidate_detail(node_candidates)
            ],
        )
        calls = _npm_calls(ui_job)
        ci_calls = [call for call in calls if _is_ci(call)]
        build_calls = [call for call in calls if _is_build(call)]
        test_calls = [call for call in calls if _is_test(call)]
        check(
            "ui-job-npm-ci",
            []
            if ci_calls
            else [
                f"UI job 缺少指向 src/ui 的 npm ci；npm 调用: {[c.command.text for c in calls]!r}"
            ],
        )
        check(
            "ui-job-build",
            []
            if build_calls
            else [f"UI job 缺少 src/ui build；npm 调用: {[c.command.text for c in calls]!r}"],
        )
        check(
            "ui-job-test",
            []
            if test_calls
            else [f"UI job 缺少 npm test；npm 调用: {[c.command.text for c in calls]!r}"],
        )
        order_problems = []
        if checkout and node_ok and not (checkout.index < min(item.step.index for item in node_ok)):
            order_problems.append("checkout 必须在 setup-node 之前")
        if (
            checkout
            and calls
            and not (checkout.index < min(call.command.step_index for call in calls))
        ):
            order_problems.append("checkout 必须在所有 npm 命令之前")
        if (
            node_ok
            and ci_calls
            and not (
                min(item.step.index for item in node_ok)
                < min(call.command.step_index for call in ci_calls)
            )
        ):
            order_problems.append("setup-node 必须在 npm ci 之前")
        if (
            ci_calls
            and build_calls
            and not any(
                ci.command.order < build.command.order for ci in ci_calls for build in build_calls
            )
        ):
            order_problems.append("npm ci 必须在 build 之前")
        if (
            ci_calls
            and test_calls
            and not any(
                ci.command.order < test.command.order for ci in ci_calls for test in test_calls
            )
        ):
            order_problems.append("npm ci 必须在 npm test 之前")
        check("ui-job-step-order", order_problems)

    # ---- e2e job ----
    e2e_jobs = _find_e2e_jobs(wf)
    e2e_job = e2e_jobs[0] if len(e2e_jobs) == 1 else None
    if e2e_job is None:
        check(
            "e2e-job-identified-ubuntu-offline",
            [
                "应恰有 1 个离线 e2e job（运行 pytest -m e2e），实际候选 "
                f"{[job.id for job in e2e_jobs]}；全部 jobs={[job.id for job in wf.jobs]}"
            ],
        )
    else:
        e2e_id_problems: list[str] = []
        if not _runs_on_ubuntu_latest(e2e_job):
            e2e_id_problems.append(
                f"e2e job {e2e_job.id} runs-on 必须为 ubuntu-latest，实际 {e2e_job.runs_on!r}"
            )
        if ui_job is not None and ui_job.id == e2e_job.id:
            e2e_id_problems.append("UI job 与 e2e job 必须是两个独立 job")
        check("e2e-job-identified-ubuntu-offline", e2e_id_problems)

        checkout = _checkout_step(e2e_job)
        check(
            "e2e-job-checkout",
            [] if checkout else [f"e2e job {e2e_job.id} 缺少 actions/checkout"],
        )
        uv_ok, uv_detail = _uv_setup_detail(e2e_job, wf)
        check("e2e-job-setup-uv-python313", [] if uv_ok else [uv_detail])
        e2e_sync = _uv_sync_commands(e2e_job)
        e2e_sync_locked = [cmd for cmd, opts in e2e_sync if "--locked" in opts]
        check(
            "e2e-job-uv-sync-locked",
            []
            if e2e_sync_locked
            else [f"e2e job 缺少 uv sync --locked；实际 {[cmd.text for cmd, _opts in e2e_sync]!r}"],
        )
        node_candidates = _node_candidates(e2e_job, wf)
        node_ok = [item for item in node_candidates if item.version_ok]
        check(
            "e2e-job-setup-node22",
            []
            if node_ok
            else [f"e2e job 缺少 Node 22 setup；{_node_candidate_detail(node_candidates)}"],
        )
        e2e_calls = _uv_tool_calls(e2e_job, {"pytest"})
        e2e_found = [
            (cmd, args) for cmd, _tool, args in e2e_calls if _arg_marker_values(args) == ["e2e"]
        ]
        e2e_problems: list[str] = []
        for _cmd, args in e2e_found:
            e2e_problems.extend(_pytest_common_problems(args, "e2e"))
        if not e2e_found:
            e2e_problems.append(
                "e2e job 缺少 uv run [--no-sync] pytest -m e2e（不得带路径/-k/其他 marker）；"
                f"实际 pytest 调用 {[args for _cmd, _tool, args in e2e_calls]!r}"
            )
        check("e2e-job-pytest-m-e2e", e2e_problems)

        if e2e_found:
            first_e2e = min(cmd.order for cmd, _args in e2e_found)
            dist_ok, dist_detail = _dist_ready_before(e2e_job, first_e2e, wf)
            check("e2e-job-ui-build-prereq-before-pytest", [] if dist_ok else [dist_detail])
        else:
            check(
                "e2e-job-ui-build-prereq-before-pytest",
                ["缺少 pytest -m e2e，无法确认 UI dist 构建前置"],
            )

        order_problems = []
        uv_steps = _step_uses(e2e_job, "astral-sh/setup-uv")
        job_commands = [cmd for step in e2e_job.steps for cmd in step.commands]
        if checkout and uv_steps and not (checkout.index < min(s.index for s in uv_steps)):
            order_problems.append("checkout 必须在 setup-uv 之前")
        if checkout and node_ok and not (checkout.index < min(item.step.index for item in node_ok)):
            order_problems.append("checkout 必须在 setup-node 之前")
        if (
            checkout
            and job_commands
            and not (checkout.index < min(cmd.step_index for cmd in job_commands))
        ):
            order_problems.append("checkout 必须在所有 run 命令之前")
        if (
            uv_steps
            and e2e_sync_locked
            and not (
                min(s.index for s in uv_steps) < min(cmd.step_index for cmd in e2e_sync_locked)
            )
        ):
            order_problems.append("setup-uv 必须在 uv sync --locked 之前")
        if (
            e2e_sync_locked
            and e2e_calls
            and not (
                min(cmd.order for cmd in e2e_sync_locked)
                < min(cmd.order for cmd, _tool, _args in e2e_calls)
            )
        ):
            order_problems.append("uv sync --locked 必须在 pytest -m e2e 之前")
        calls = _npm_calls(e2e_job)
        ci_calls = [call for call in calls if _is_ci(call)]
        build_calls = [call for call in calls if _is_build(call)]
        if (
            node_ok
            and ci_calls
            and not (
                min(item.step.index for item in node_ok)
                < min(call.command.step_index for call in ci_calls)
            )
        ):
            order_problems.append("setup-node 必须在 npm ci 之前")
        if (
            ci_calls
            and build_calls
            and not any(
                ci.command.order < build.command.order for ci in ci_calls for build in build_calls
            )
        ):
            order_problems.append("npm ci 必须在 UI build 之前")
        if e2e_found and build_calls:
            first_e2e = min(cmd.order for cmd, _args in e2e_found)
            if not any(build.command.order < first_e2e for build in build_calls):
                order_problems.append("UI build 必须在 pytest -m e2e 之前")
        check("e2e-job-step-order", order_problems)


def _global_gate_problems(wf: WorkflowData) -> list[str]:
    problems: list[str] = []
    ruff_calls = [args for job in wf.jobs for _cmd, _tool, args in _uv_tool_calls(job, {"ruff"})]
    mypy_calls = [args for job in wf.jobs for _cmd, _tool, args in _uv_tool_calls(job, {"mypy"})]
    full_pytest = [args for job in wf.jobs for _cmd, args in _full_pytest_calls(job)]
    e2e_pytest = [args for job in wf.jobs for _cmd, args in _pytest_e2e_calls(job)]
    sync_locked = [
        cmd for job in wf.jobs for cmd, opts in _uv_sync_commands(job) if "--locked" in opts
    ]
    npm_ci = [call for job in wf.jobs for call in _npm_calls(job) if _is_ci(call)]
    npm_build = [call for job in wf.jobs for call in _npm_calls(job) if _is_build(call)]
    npm_test = [call for job in wf.jobs for call in _npm_calls(job) if _is_test(call)]
    checks = [
        ("uv sync --locked", bool(sync_locked)),
        (
            "uv run ruff check .",
            any(
                args and args[0] == "check" and not _ruff_check_problems(args)
                for args in ruff_calls
            ),
        ),
        (
            "uv run ruff format --check .",
            any(
                args and args[0] == "format" and not _ruff_format_problems(args)
                for args in ruff_calls
            ),
        ),
        (
            "uv run mypy src/se",
            any(not _mypy_problems(args) for args in mypy_calls),
        ),
        (
            "全量 uv run pytest -q",
            any(
                _is_quiet(args) and not _pytest_common_problems(args, None) for args in full_pytest
            ),
        ),
        (
            "uv run pytest -m e2e",
            any(
                _arg_marker_values(args) == ["e2e"] and not _pytest_common_problems(args, "e2e")
                for args in e2e_pytest
            ),
        ),
        ("src/ui npm ci", bool(npm_ci)),
        ("src/ui npm build", bool(npm_build)),
        ("src/ui npm test", bool(npm_test)),
    ]
    for label, present in checks:
        if not present:
            problems.append(f"workflow 全局缺少必要门禁命令: {label}")
    return problems


def evaluate() -> None:
    if WORKFLOW_DIR.is_dir():
        workflow_files = sorted(
            item
            for item in WORKFLOW_DIR.iterdir()
            if item.is_file() and item.suffix in (".yml", ".yaml")
        )
    else:
        workflow_files = []
    file_problems: list[str] = []
    if len(workflow_files) != 1:
        file_problems.append(
            f".github/workflows 下应恰有 1 个 yml/yaml workflow，实际 {len(workflow_files)}: "
            f"{[path.name for path in workflow_files]}"
        )
    elif workflow_files[0].name != "ci.yml":
        file_problems.append(f"唯一 workflow 必须名为 ci.yml，实际 {workflow_files[0].name!r}")
    check("workflow-single-ci-file", file_problems)

    workflow_path = WORKFLOW_DIR / "ci.yml"
    doc: dict[str, Any] = {}
    parse_problems: list[str] = []
    if not workflow_path.is_file():
        parse_problems.append("缺少 .github/workflows/ci.yml")
    else:
        try:
            loaded = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            parse_problems.append(f"ci.yml YAML 解析失败: {exc}")
            loaded = None
        if loaded is not None and not isinstance(loaded, dict):
            parse_problems.append(f"ci.yml 顶层必须是 mapping，实际 {type(loaded).__name__}")
        elif isinstance(loaded, dict):
            doc = loaded
    check("workflow-yaml-parses", parse_problems)

    if not doc:
        wf = WorkflowData({}, [], {}, ["workflow 无法解析"])
        check("workflow-triggers", ["workflow 无法解析，无法检查触发条件"])
        check("workflow-concurrency", ["workflow 无法解析，无法检查 concurrency"])
        check("workflow-permissions-read", ["workflow 无法解析，无法检查 permissions"])
    else:
        wf = _build_workflow_data(doc)
        triggers: Any = None
        if "on" in doc:
            triggers = doc["on"]
        elif True in doc:
            triggers = doc[True]
        trigger_problems: list[str] = []
        if not isinstance(triggers, dict):
            trigger_problems.append(f"on 必须是 mapping，实际 {triggers!r}")
        else:
            push_ok = False
            if "push" in triggers:
                push = triggers.get("push")
                if push is None:
                    push_ok = True
                elif isinstance(push, dict):
                    if "branches" not in push:
                        push_ok = True
                    else:
                        branches = push.get("branches")
                        if isinstance(branches, str):
                            push_ok = branches.strip() == "main"
                        elif isinstance(branches, list):
                            push_ok = "main" in [str(item).strip() for item in branches]
                elif isinstance(push, list):
                    push_ok = "main" in [str(item).strip() for item in push]
            if not push_ok:
                trigger_problems.append("缺少 push 触发 main 分支（branches 须含 main）")
            if "pull_request" not in triggers:
                trigger_problems.append("缺少 pull_request 触发")
        check("workflow-triggers", trigger_problems)

        concurrency = doc.get("concurrency")
        concurrency_problems: list[str] = []
        if not concurrency:
            concurrency_problems.append("缺少 concurrency")
        elif isinstance(concurrency, dict):
            group = concurrency.get("group")
            if not isinstance(group, str) or not group.strip():
                concurrency_problems.append("concurrency.group 为空")
        elif isinstance(concurrency, str):
            if not concurrency.strip():
                concurrency_problems.append("concurrency 为空")
        else:
            concurrency_problems.append("concurrency 类型非法")
        check("workflow-concurrency", concurrency_problems)

        permissions_problems: list[str] = []
        if "permissions" in doc:
            permissions = doc.get("permissions")
            if isinstance(permissions, dict):
                if permissions.get("contents") != "read":
                    permissions_problems.append(
                        f"permissions.contents 必须为 read，实际 {permissions.get('contents')!r}"
                    )
                for key, value in permissions.items():
                    if isinstance(value, str) and value.strip().lower() in (
                        "write",
                        "write-all",
                    ):
                        permissions_problems.append(f"permissions.{key} 不得为写权限: {value!r}")
            elif isinstance(permissions, str):
                if permissions.strip().lower() not in ("read-all", "read"):
                    permissions_problems.append(f"permissions 必须只读，实际 {permissions!r}")
            else:
                permissions_problems.append("permissions 类型非法")
        check("workflow-permissions-read", permissions_problems)

    check("workflow-hygiene-no-placeholder-or-mask", wf.hygiene)
    check(
        "workflow-offline-no-api-keys",
        _no_api_keys(doc) if doc else ["workflow 无法解析"],
    )
    check("workflow-working-directories-exist", _workflow_file_problems(wf))
    _evaluate_job_matrix(wf)
    check("workflow-required-gates-present", _global_gate_problems(wf))
    check("workflow-script-and-file-references-exist", _workflow_command_reference_problems(wf))
    check("backlog-gap-tickets-67-68-todo", _backlog_problems())
    check("repo-lockfiles-config-ui-scripts", _repo_gate_problems())
    ruff_problems, _ = _run_ruff(["check", "."])
    check("local-gate-ruff-check", ruff_problems)
    fmt_problems, _ = _run_ruff(["format", "--check", "."])
    check("local-gate-ruff-format-check", fmt_problems)


def main() -> int:
    try:
        evaluate()
    except Exception as exc:  # noqa: BLE001 - verify 必须报告内部错误位置
        RESULTS.append(("verify-internal-error", False, f"{type(exc).__name__}: {exc}"))
    for name, ok, detail in RESULTS:
        label = "PASS" if ok else "FAIL"
        suffix = "" if ok else f": {detail}"
        print(f"{label} {name}{suffix}")
    passed = sum(1 for _name, ok, _detail in RESULTS if ok)
    print(f"summary: {passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
