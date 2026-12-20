#!/usr/bin/env python3
"""#70 验收：direct 角色模型对齐 DeepSeek provider（reviewer 模型不匹配修复）。

本脚本由不实现该票的一方编写（D-098）。全程离线，不读取或打印任何真实 key：

1. 读取仓库 ``se.toml`` 与八个 ``roles/<role>/role.yaml``，并经公开入口
   ``se.config.load_config()`` / ``se.roles.load_roles()`` 断言：provider=openai、
   name=deepseek-chat；六个 direct 角色（pm/architect/planner/tester/reviewer/
   evaluator）executor=direct、harness=None、model=deepseek-chat、capabilities=()；
   coder/fixer 保持 executor=cli、harness=claude、model=deepseek-v4.1-flash；
   除 ``model`` 外的其余配置逐字段保持不变。
2. 启动本机假 OpenAI 兼容 server（复用 ``ticket_15e`` 规划/评价响应与
   ``ticket_30.FakeProvider`` 的 reviewer 响应框架）与脚本化假 claude harness，
   以临时 ``se.toml``（``name = "deepseek-chat"``）经公开 CLI 入口
   ``uv run --project <repo> se run --idea ...`` 跑完一次完整离线 run，断言：
   provider 收到的 reviewer 请求 ``model`` 字段为 ``deepseek-chat``；run 达到
   completed 且 manifest 已封存；state 中 reviewer 票 ``model == "deepseek-chat"``
   且 verdict 为 PASSED；``project/main`` 存在对应双亲合并提交并与 changelog 一致。
3. 静态检查 ``tools/verify/ticket_38.py``：direct 模型正向断言已更新为
   ``deepseek-chat`` 并带 #70 注释，旧 ``claude-sonnet-5-5`` 正向断言不复存在；
   并在隔离环境（无 provider 开关、无真实 key）下实际运行该脚本，断言退出 0。

全部通过后打印一行 ``OK #70 ...``，退出码 0；失败抛 AssertionError（#70 前缀）。
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tokenize
import tomllib
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
VERIFY_DIR = Path(__file__).resolve().parent
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(VERIFY_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFY_DIR))

import ticket_15e  # noqa: E402  （复用离线规划/评价响应辅助）
import ticket_30  # noqa: E402  （复用 FakeProvider 与 reviewer 响应框架）

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TARGET_MODEL = "deepseek-chat"
CLI_MODEL = "deepseek-v4.1-flash"
DIRECT_ROLES = ("pm", "architect", "planner", "tester", "reviewer", "evaluator")
CLI_ROLES = ("coder", "fixer")
CLI_CAPABILITIES = ("fs:read", "fs:write", "shell")

ROLE_SPECS: dict[str, dict[str, Any]] = {
    "pm": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [
            {"name": "ticket"},
            {"name": "upstream"},
            {"name": "discussion_transcript", "only_for": "discussion"},
        ],
        "outputs": ["goal", "proposal", "requirement", "spec"],
        "skills": [],
    },
    "architect": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [
            {"name": "ticket"},
            {"name": "upstream"},
            {"name": "discussion_transcript", "only_for": "discussion"},
        ],
        "outputs": ["design"],
        "skills": [],
    },
    "planner": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [
            {"name": "ticket"},
            {"name": "upstream"},
            {"name": "discussion_transcript", "only_for": "discussion"},
        ],
        "outputs": ["task"],
        "skills": [],
    },
    "tester": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [{"name": "ticket"}, {"name": "upstream"}],
        "outputs": ["test"],
        "skills": [],
    },
    "reviewer": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [
            {"name": "ticket"},
            {"name": "design_section"},
            {"name": "diff"},
            {"name": "prior_diff", "optional": True, "mode": "rework"},
            {"name": "prior_evidence", "optional": True, "mode": "rework"},
        ],
        "outputs": ["review"],
        "skills": [],
    },
    "evaluator": {
        "executor": "direct",
        "model": {"direct": TARGET_MODEL},
        "capabilities": [],
        "inputs": [{"name": "ticket"}, {"name": "upstream"}],
        "outputs": ["evaluation_review"],
        "skills": [],
    },
    "coder": {
        "executor": "cli",
        "harness": "claude",
        "model": {"cli": CLI_MODEL},
        "capabilities": ["fs:read", "fs:write", "shell"],
        "inputs": [
            {"name": "ticket"},
            {"name": "design_section"},
            {"name": "test_cases"},
            {"name": "prior_diff", "optional": True, "mode": "rework"},
            {"name": "prior_evidence", "optional": True, "mode": "rework"},
        ],
        "outputs": [],
        "skills": [],
    },
    "fixer": {
        "executor": "cli",
        "harness": "claude",
        "model": {"cli": CLI_MODEL},
        "capabilities": ["fs:read", "fs:write", "shell"],
        "inputs": [
            {"name": "ticket"},
            {"name": "design_section"},
            {"name": "test_cases"},
            {"name": "prior_diff", "mode": "rework"},
            {"name": "prior_evidence", "mode": "rework"},
        ],
        "outputs": [],
        "skills": [],
    },
}

_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY"})


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _isolated_env() -> dict[str, str]:
    """Copy host env by key name only, never reading key values."""
    return {
        name: os.environ[name]
        for name in os.environ
        if not name.upper().startswith(_SENSITIVE_PREFIXES)
        and name.upper() not in _PROVIDER_SWITCHES
    }


def _expected_slices(
    inputs: list[dict[str, Any]],
) -> tuple[tuple[str, bool, str | None, str | None], ...]:
    return tuple(
        (
            str(item["name"]),
            bool(item.get("optional", False)),
            item.get("only_for"),
            item.get("mode"),
        )
        for item in inputs
    )


def _check_config_and_roles() -> None:
    from se.config import load_config
    from se.roles import load_roles

    os.chdir(REPO)
    config = load_config()
    raw_config = tomllib.loads((REPO / "se.toml").read_text(encoding="utf-8-sig"))
    raw_model = raw_config.get("model") if isinstance(raw_config.get("model"), dict) else {}
    _assert(
        raw_model.get("provider") == "openai",
        f"#70 se.toml [model].provider={raw_model.get('provider')!r}，期望 'openai'",
    )
    _assert(
        raw_model.get("name") == TARGET_MODEL,
        f"#70 se.toml [model].name={raw_model.get('name')!r}，期望 {TARGET_MODEL!r}",
    )
    _assert(
        config.model.provider == "openai",
        f"#70 load_config().model.provider={config.model.provider!r}，期望 'openai'",
    )
    _assert(
        config.model.name == TARGET_MODEL,
        f"#70 load_config().model.name={config.model.name!r}，期望 {TARGET_MODEL!r}",
    )

    roles = load_roles()
    _assert(
        set(roles) == set(ROLE_SPECS),
        f"#70 load_roles() 角色集合={sorted(roles)}，期望={sorted(ROLE_SPECS)}",
    )
    for code, spec in ROLE_SPECS.items():
        raw_path = REPO / "roles" / code / "role.yaml"
        _assert(raw_path.is_file(), f"#70 缺少角色配置 {raw_path}")
        raw = yaml.safe_load(raw_path.read_text(encoding="utf-8-sig"))
        _assert(
            raw == spec,
            f"#70 roles/{code}/role.yaml 除 model 对齐外的配置发生变化："
            f"实际={raw!r}，期望={spec!r}",
        )
        role = roles[code]
        _assert(
            role.executor == spec["executor"],
            f"#70 {code} executor={role.executor!r}，期望 {spec['executor']!r}",
        )
        _assert(
            role.harness == spec.get("harness"),
            f"#70 {code} harness={role.harness!r}，期望 {spec.get('harness')!r}",
        )
        expected_model = spec["model"]["direct" if spec["executor"] == "direct" else "cli"]
        _assert(
            role.model == expected_model,
            f"#70 {code} load_roles().model={role.model!r}，期望 {expected_model!r}",
        )
        _assert(
            role.capabilities == tuple(spec["capabilities"]),
            f"#70 {code} capabilities={role.capabilities!r}，期望 {tuple(spec['capabilities'])!r}",
        )
        _assert(
            role.outputs == tuple(spec["outputs"]),
            f"#70 {code} outputs={role.outputs!r}，期望 {tuple(spec['outputs'])!r}",
        )
        _assert(
            tuple((s.name, s.optional, s.only_for, s.mode) for s in role.inputs)
            == _expected_slices(spec["inputs"]),
            f"#70 {code} inputs 与 role.yaml 期望不一致：{role.inputs!r}",
        )
        _assert(role.skills == (), f"#70 {code} skills={role.skills!r}，期望 ()")

    for code in DIRECT_ROLES:
        role = roles[code]
        _assert(
            role.executor == "direct" and role.harness is None,
            f"#70 direct 角色 {code} executor/harness={role.executor!r}/{role.harness!r}",
        )
        _assert(
            role.model == config.model.name == TARGET_MODEL,
            f"#70 direct 角色 {code} model={role.model!r}，与 config.model.name="
            f"{config.model.name!r} 或 {TARGET_MODEL!r} 不一致",
        )
        _assert(
            role.capabilities == (), f"#70 direct 角色 {code} capabilities={role.capabilities!r}"
        )
    for code in CLI_ROLES:
        role = roles[code]
        _assert(
            role.executor == "cli" and role.harness == "claude",
            f"#70 cli 角色 {code} executor/harness={role.executor!r}/{role.harness!r}",
        )
        _assert(
            role.model == CLI_MODEL,
            f"#70 cli 角色 {code} model={role.model!r}，期望保持 {CLI_MODEL!r}",
        )
        _assert(
            role.capabilities == CLI_CAPABILITIES,
            f"#70 cli 角色 {code} capabilities={role.capabilities!r}",
        )


def _write_config(work: Path, *, base_url: str, script: Path) -> None:
    (work / "se.toml").write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                f"name = {json.dumps(TARGET_MODEL)}",
                'api_key_env = "SE_FAKE_KEY"',
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _run_se(work: Path) -> subprocess.CompletedProcess[str]:
    _assert(shutil.which("uv") is not None, "#70 找不到 uv，无法启动离线 se run")
    env = _isolated_env()
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    return subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(REPO),
            "se",
            "run",
            "--idea",
            "70：direct 角色模型对齐",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"#70 缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"#70 {label} 顶层不是对象：{type(data).__name__}")
    return data


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"#70 缺少 events.jsonl：{path}")
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _git(project: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git") or "git"
    return subprocess.run(
        [git, "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _git_out(project: Path, args: list[str]) -> str:
    proc = _git(project, args)
    _assert(
        proc.returncode == 0,
        f"#70 git {' '.join(args)} 失败 rc={proc.returncode}：{proc.stderr.strip()}",
    )
    return proc.stdout.strip()


class RecordingProvider(ticket_30.FakeProvider):
    """FakeProvider that records the ``model`` field of every provider request."""

    def __init__(self, review_responses: list[str], reviewer_prompt: str) -> None:
        super().__init__(review_responses, reviewer_prompt)
        self.request_models: list[Any] = []
        self._models_lock = threading.Lock()

    def respond(self, body: dict[str, Any]) -> str:
        with self._models_lock:
            self.request_models.append(body.get("model"))
        return super().respond(body)


def _check_reviewer_and_merge(
    run_dir: Path,
    run_id: str,
    provider: RecordingProvider,
    state: dict[str, Any],
    manifest: dict[str, Any],
    events: list[dict[str, Any]],
) -> str:
    _assert(
        state.get("status") == "completed",
        f"#70 run {run_id} state.status={state.get('status')!r}，期望 'completed'",
    )
    _assert(
        bool(manifest.get("sealed_at")),
        f"#70 run {run_id} manifest.sealed_at 为空：{manifest!r}",
    )
    names = [str(event.get("event") or "") for event in events]
    _assert(
        "run_completed" in names,
        f"#70 run {run_id} events 缺少 run_completed；末尾事件={names[-10:]!r}",
    )
    unfinished = [
        task.get("id")
        for task in state.get("tasks") or []
        if isinstance(task, dict) and task.get("status") in {"NEEDS_HUMAN", "PAUSED"}
    ]
    _assert(not unfinished, f"#70 run {run_id} 存在未处理任务 {unfinished!r}")

    _assert(provider.request_models, "#70 离线 provider 未收到任何直接模型请求")
    bad_models = [model for model in provider.request_models if model != TARGET_MODEL]
    _assert(
        not bad_models,
        f"#70 provider 收到的请求 model 出现非 {TARGET_MODEL!r} 值：{provider.request_models!r}",
    )

    reviewer_requests = provider.review_requests
    _assert(bool(reviewer_requests), "#70 未捕获到任何 reviewer 模型请求")
    reviewer_prompt = ticket_30._normalize(ticket_30._reviewer_prompt_text())
    for index, request in enumerate(reviewer_requests, start=1):
        _assert(
            request.get("model") == TARGET_MODEL,
            f"#70 reviewer 第 {index} 次 provider 请求 model={request.get('model')!r}，"
            f"期望 {TARGET_MODEL!r}",
        )
        system = ticket_30._normalize(str(request.get("system") or ""))
        _assert(
            reviewer_prompt in system,
            f"#70 reviewer 第 {index} 次请求 system 未包含 roles/reviewer/prompt.md",
        )
        user = str(request.get("user") or "")
        _assert(
            ticket_30._contains(user, "T1.1"),
            f"#70 reviewer 第 {index} 次请求 user 未包含任务上下文 T1.1",
        )
        _assert(
            ticket_30._contains(user, ticket_30.DIFF_MARKER),
            f"#70 reviewer 第 {index} 次请求 user 未包含 diff 内容标记 {ticket_30.DIFF_MARKER!r}",
        )

    tickets = [
        ticket
        for ticket in state.get("tickets") or []
        if isinstance(ticket, dict) and ticket.get("role") == "reviewer"
    ]
    _assert(
        bool(tickets),
        f"#70 run {run_id} state.tickets 缺少 reviewer 票；roles="
        f"{sorted({str(t.get('role')) for t in state.get('tickets') or [] if isinstance(t, dict)})}",
    )
    for ticket in tickets:
        _assert(
            ticket.get("executor") == "direct",
            f"#70 reviewer 票 {ticket.get('id')!r} executor={ticket.get('executor')!r}",
        )
        _assert(
            ticket.get("model") == TARGET_MODEL,
            f"#70 state 中 reviewer 票 {ticket.get('id')!r} model={ticket.get('model')!r}，"
            f"期望 {TARGET_MODEL!r}",
        )
    passed = [
        ticket
        for ticket in tickets
        if ticket.get("status") == "DONE" and ticket_30._ticket_verdict(ticket) == "PASSED"
    ]
    _assert(
        bool(passed),
        f"#70 缺少 verdict=PASSED 的 reviewer 票："
        f"{[(t.get('id'), t.get('status'), ticket_30._ticket_verdict(t)) for t in tickets]!r}",
    )

    merge_events = [
        event
        for event in events
        if event.get("event") == "merge_completed" and isinstance(event.get("commit"), str)
    ]
    _assert(
        bool(merge_events),
        f"#70 run {run_id} events 缺少带 commit 的 merge_completed；末尾事件={names[-10:]!r}",
    )
    project = run_dir / "project"
    _assert(
        (project / ".git").exists(),
        f"#70 缺少生成项目的 git 仓库：{project}",
    )
    main_head = _git_out(project, ["rev-parse", "main"])
    _assert(bool(main_head), "#70 project/main 无法解析 HEAD")
    merge_commit = ""
    for event in merge_events:
        commit = str(event["commit"])
        _assert(
            _git(project, ["cat-file", "-e", f"{commit}^{{commit}}"]).returncode == 0,
            f"#70 merge_completed commit {commit!r} 不存在于 project 仓库",
        )
        parents = _git_out(project, ["rev-list", "--parents", "-n", "1", commit]).split()
        _assert(
            len(parents) >= 3,
            f"#70 合并提交 {commit!r} 不是双亲提交：parents={parents!r}",
        )
        _assert(
            _git(project, ["merge-base", "--is-ancestor", commit, "main"]).returncode == 0,
            f"#70 合并提交 {commit!r} 不是 project/main ({main_head}) 的祖先",
        )
        merge_commit = commit
    _assert(bool(merge_commit), "#70 project/main 没有可验证的合并提交")

    changelog = run_dir / "artifacts" / "changelog.ndjson"
    _assert(changelog.is_file(), f"#70 缺少 changelog：{changelog}")
    entries = [
        json.loads(line)
        for line in changelog.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    logged_commits = {entry.get("commit") for entry in entries if isinstance(entry, dict)}
    _assert(
        merge_commit in logged_commits,
        f"#70 merge commit {merge_commit!r} 未出现在 changelog.ndjson：{sorted(logged_commits)!r}",
    )
    return merge_commit


def _run_offline_end_to_end() -> dict[str, Any]:
    ticket_15e.PROPOSAL_HASHES.clear()
    provider = RecordingProvider(
        [ticket_30._review_content("PASSED")],
        ticket_30._reviewer_prompt_text(),
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_30._make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-70-") as raw_tmp:
            work = Path(raw_tmp)
            script = ticket_30._write_fake_claude(work)
            _write_config(work, base_url=base_url, script=script)
            proc = _run_se(work)
            _assert(
                proc.returncode == 0,
                f"#70 离线 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            run_id = ticket_30._run_id(proc)
            _assert(run_id is not None, f"#70 se run 没有打印 run-id；STDOUT={proc.stdout!r}")
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#70 run 目录不存在：{run_dir}")
            state = _read_json(run_dir / "state.json", "state.json")
            manifest = _read_json(run_dir / "manifest.json", "manifest.json")
            events = _read_events(run_dir)
            merge_commit = _check_reviewer_and_merge(
                run_dir, run_id, provider, state, manifest, events
            )
            return {
                "run_id": run_id,
                "reviewer_requests": len(provider.review_requests),
                "provider_requests": len(provider.request_models),
                "merge_commit": merge_commit,
            }
    finally:
        server.shutdown()
        server.server_close()


def _check_ticket_38_file() -> None:
    path = REPO / "tools" / "verify" / "ticket_38.py"
    _assert(path.is_file(), f"#70 缺少 {path}")
    text = path.read_text(encoding="utf-8-sig")
    _assert(
        re.search(r"#\s*70\b", text) is not None,
        "#70 tools/verify/ticket_38.py 缺少说明历史 direct 模型断言由 #70 取代的注释",
    )
    strings = [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.STRING
    ]
    stale = [item for item in strings if "claude-sonnet-5-5" in item]
    _assert(
        not stale,
        f"#70 tools/verify/ticket_38.py 仍含旧 claude-sonnet-5-5 字符串/正向断言：{stale!r}",
    )
    tree = ast.parse(text)
    check_roles = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_check_roles"
        ),
        None,
    )
    _assert(check_roles is not None, "#70 tools/verify/ticket_38.py 缺少 _check_roles")
    model_ok = False
    capabilities_ok = False
    for node in ast.walk(check_roles):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1:
            continue
        if not isinstance(node.ops[0], ast.Eq):
            continue
        left, right = node.left, node.comparators[0]
        if not (
            isinstance(left, ast.Attribute)
            and isinstance(left.value, ast.Name)
            and left.value.id == "role"
        ):
            continue
        if left.attr == "model" and isinstance(right, ast.Constant) and right.value == TARGET_MODEL:
            model_ok = True
        if left.attr == "capabilities" and isinstance(right, ast.Tuple) and not right.elts:
            capabilities_ok = True
    _assert(
        model_ok,
        f"#70 tools/verify/ticket_38.py _check_roles 未把 role.model 正向断言更新为 "
        f"{TARGET_MODEL!r}",
    )
    _assert(
        capabilities_ok,
        "#70 tools/verify/ticket_38.py _check_roles 丢失 role.capabilities == () 断言（被弱化）",
    )


def _run_ticket_38() -> str:
    proc = subprocess.run(
        [sys.executable, str(REPO / "tools" / "verify" / "ticket_38.py")],
        cwd=REPO,
        env=_isolated_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    _assert(
        proc.returncode == 0,
        f"#70 tools/verify/ticket_38.py 退出码 {proc.returncode}，期望 0\n"
        f"STDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}",
    )
    ok_lines = [
        line.strip() for line in proc.stdout.splitlines() if line.strip().startswith("OK #38")
    ]
    _assert(
        bool(ok_lines),
        f"#70 tools/verify/ticket_38.py 未打印 OK #38 汇总；STDOUT={proc.stdout[-500:]!r}",
    )
    return ok_lines[-1]


def main() -> int:
    _check_config_and_roles()
    _check_ticket_38_file()
    result = _run_offline_end_to_end()
    ticket_38_line = _run_ticket_38()
    print(
        f"OK #70 direct_roles=6 model={TARGET_MODEL} cli_model={CLI_MODEL} "
        f"reviewer_requests={result['reviewer_requests']} "
        f"provider_requests={result['provider_requests']} "
        f"merge={result['merge_commit'][:12]} run_id={result['run_id']} "
        f"status=completed sealed=true ticket_38=ok ({ticket_38_line})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
