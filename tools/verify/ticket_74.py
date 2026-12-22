#!/usr/bin/env python3
"""#74 验收：仓库 se.toml 配置 max_tokens=16384（修复多轮方案修订被 8192 截断）。

本脚本由不实现该票的一方编写（D-098）。全程离线，不读取或打印任何真实 key，
并对宿主 ``SE_PROVIDER`` / ``SE_MODEL_PROVIDER`` / ``SE_FAKE_KEY`` / ``SE_LIVE``
与 ``ANTHROPIC_*`` / ``OPENAI_*`` / ``DEEPSEEK_*`` 环境变量做隔离：

1. 配置：经公开入口 ``se.config.load_config(repo_root / "se.toml")`` 断言
   provider=openai、base_url=https://api.deepseek.com/v1、name=deepseek-chat、
   api_key_env=DEEPSEEK_API_KEY、max_tokens==16384 且 >8192；缺省配置仍为 8192
   （配置覆盖，不改默认）；``docs/spec-infra.md`` 仍登记 ``model.max_tokens``
   默认 8192；``tests/unit/test_config.py`` 含仓库 se.toml 的 max_tokens 断言。
2. 端到端：读取仓库 ``se.toml`` 的 ``[model]`` 值，构造临时 ``se.toml``（仅把
   ``base_url`` 改指本机假 OpenAI server，其余 [model] 值含 ``max_tokens=16384``
   原样保留，并追加假 harness 配置），经公开 CLI 入口
   ``uv run --project <repo> se run --idea ...`` 跑完整离线 run；假 provider 记录
   所有请求 body 的 ``max_tokens``，断言每次请求（含 reviewer）均为 16384，并在
   ``max_tokens < 16384`` 时返回截断的非法 JSON 以复现根因；断言 run
   status=completed、manifest.sealed_at 非空、events 含 run_completed、无
   NEEDS_HUMAN/PAUSED/waiting_human。离线 run 设 90s 上限并轮询状态，超时或进入
   阻塞/失败状态即终止整个进程树。
3. 回归：在隔离环境下运行 ``uv run pytest -q tests/unit/test_config.py`` 退出 0；
   运行既有 ``tools/verify/ticket_71.py`` 退出 0（确认默认 8192 不变）。

全部通过打印一行 ``OK #74 ...``（含 config max_tokens=16384、离线请求数、run id、
status、sealed、pytest 摘要）并退出 0；失败抛带 ``#74`` 前缀的 AssertionError，
退出码 1。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
VERIFY_DIR = Path(__file__).resolve().parent
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(VERIFY_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFY_DIR))

import ticket_15e  # noqa: E402  （复用离线规划/评价响应辅助）
import ticket_30  # noqa: E402  （复用 FakeProvider、假 claude 与事件读取）

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_MAX_TOKENS = 8192
CONFIGURED_MAX_TOKENS = 16384
REPO_BASE_URL = "https://api.deepseek.com/v1"
REPO_MODEL_NAME = "deepseek-chat"
REPO_API_KEY_ENV = "DEEPSEEK_API_KEY"
TRUNCATION_THRESHOLD = CONFIGURED_MAX_TOKENS
E2E_TIMEOUT_S = 90
E2E_POLL_S = 0.25
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _assert(condition: bool, message: str) -> None:
    if not condition:
        prefix = "#74 " if not message.startswith("#74") else ""
        raise AssertionError(f"{prefix}{message}")


def _isolated_env() -> dict[str, str]:
    """Copy host env without provider switches or API key variables (names only)."""
    return {
        name: value
        for name, value in os.environ.items()
        if not name.upper().startswith(_SENSITIVE_PREFIXES)
        and name.upper() not in _PROVIDER_SWITCHES
    }


def _check_config_docs_and_tests() -> None:
    from se.config import load_config

    model = load_config(REPO / "se.toml").model
    _assert(
        model.provider == "openai",
        f"仓库 se.toml model.provider={model.provider!r}，期望 'openai'",
    )
    _assert(
        model.base_url == REPO_BASE_URL,
        f"仓库 se.toml model.base_url={model.base_url!r}，期望 {REPO_BASE_URL!r}",
    )
    _assert(
        model.name == REPO_MODEL_NAME,
        f"仓库 se.toml model.name={model.name!r}，期望 {REPO_MODEL_NAME!r}",
    )
    _assert(
        model.api_key_env == REPO_API_KEY_ENV,
        f"仓库 se.toml model.api_key_env={model.api_key_env!r}，期望 {REPO_API_KEY_ENV!r}",
    )
    _assert(
        model.max_tokens == CONFIGURED_MAX_TOKENS,
        f"仓库 se.toml model.max_tokens={model.max_tokens!r}，期望 {CONFIGURED_MAX_TOKENS}",
    )
    _assert(
        model.max_tokens > DEFAULT_MAX_TOKENS,
        f"仓库 se.toml model.max_tokens={model.max_tokens!r} 未大于默认 {DEFAULT_MAX_TOKENS}",
    )

    with tempfile.TemporaryDirectory(prefix="se-verify-74-config-") as raw_tmp:
        default_cfg = load_config(Path(raw_tmp) / "absent-se.toml")
    _assert(
        default_cfg.model.max_tokens == DEFAULT_MAX_TOKENS,
        f"缺省配置 model.max_tokens={default_cfg.model.max_tokens!r}，"
        f"期望仍为 {DEFAULT_MAX_TOKENS}",
    )

    spec_path = REPO / "docs" / "spec-infra.md"
    _assert(spec_path.is_file(), f"缺少规格文档：{spec_path}")
    spec_text = spec_path.read_text(encoding="utf-8-sig")
    _assert(
        re.search(r"\|\s*`model\.max_tokens`\s*\|\s*`?8192`?\s*\|", spec_text) is not None,
        "docs/spec-infra.md 未登记 `model.max_tokens` 默认 8192（默认不应被覆盖）",
    )

    test_path = REPO / "tests" / "unit" / "test_config.py"
    _assert(test_path.is_file(), f"缺少单测文件：{test_path}")
    test_text = test_path.read_text(encoding="utf-8-sig")
    _assert(
        "se.toml" in test_text and "load_config" in test_text,
        "tests/unit/test_config.py 未通过公开 load_config 读取仓库 se.toml",
    )
    _assert(
        re.search(r"max_tokens\s*==\s*16384\b", test_text) is not None,
        "tests/unit/test_config.py 缺少 max_tokens == 16384 断言",
    )
    _assert(
        re.search(r"max_tokens\s*>\s*8192\b", test_text) is not None,
        "tests/unit/test_config.py 缺少 max_tokens > 8192 断言",
    )


def _read_repo_model() -> dict[str, Any]:
    path = REPO / "se.toml"
    _assert(path.is_file(), f"缺少仓库配置：{path}")
    raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    model = raw.get("model")
    _assert(isinstance(model, dict), f"se.toml [model] 必须是表：{type(model).__name__}")
    assert isinstance(model, dict)
    expected = {
        "provider": "openai",
        "base_url": REPO_BASE_URL,
        "name": REPO_MODEL_NAME,
        "api_key_env": REPO_API_KEY_ENV,
        "max_tokens": CONFIGURED_MAX_TOKENS,
    }
    for key, value in expected.items():
        _assert(
            model.get(key) == value,
            f"se.toml [model].{key}={model.get(key)!r}，期望 {value!r}",
        )
    return dict(model)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise AssertionError(f"#74 不支持的 se.toml [model] 值类型：{type(value).__name__}")


def _write_temp_config(
    work: Path,
    *,
    model: dict[str, Any],
    base_url: str,
    script: Path,
) -> None:
    """Preserve every repo [model] value (incl. max_tokens); only redirect base_url."""
    lines = ["[model]"]
    for key in ("provider", "base_url", "name", "api_key_env", "max_tokens"):
        _assert(key in model, f"仓库 se.toml [model] 缺少 {key}，无法构造临时配置")
        value = base_url if key == "base_url" else model[key]
        lines.append(f"{key} = {_toml_value(value)}")
    for key in sorted(set(model) - {"provider", "base_url", "name", "api_key_env", "max_tokens"}):
        lines.append(f"{key} = {_toml_value(model[key])}")
    lines += [
        "",
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(script))}]",
        "",
    ]
    (work / "se.toml").write_text("\n".join(lines), encoding="utf-8")


class RecordingProvider(ticket_30.FakeProvider):
    """FakeProvider recording ``max_tokens`` of every request and simulating truncation."""

    def __init__(self, review_responses: list[str], reviewer_prompt: str) -> None:
        super().__init__(review_responses, reviewer_prompt)
        self.request_max_tokens: list[Any] = []
        self.review_request_max_tokens: list[Any] = []
        self._record_lock = threading.Lock()

    def respond(self, body: dict[str, Any]) -> str:
        max_tokens = body.get("max_tokens")
        with self._record_lock:
            self.request_max_tokens.append(max_tokens)
            before_reviews = len(self.review_requests)
        if not isinstance(max_tokens, int) or max_tokens < TRUNCATION_THRESHOLD:
            # Reproduce the stage-6 root cause: the 8192 output cap truncates a long
            # multi-round proposal revision, yielding invalid (incomplete) JSON.
            return '{"verdict": "PASSED", "rubric": ['
        content = super().respond(body)
        with self._record_lock:
            if len(self.review_requests) > before_reviews:
                self.review_request_max_tokens.append(max_tokens)
        return content


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Terminate ``proc`` and its descendants (``taskkill /T`` on Windows)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _blocked_run_summary(work: Path) -> str | None:
    """Return a short description if a run under ``work`` is waiting/failed."""
    runs_dir = work / "runs"
    if not runs_dir.is_dir():
        return None
    for state_path in sorted(runs_dir.glob("*/state.json")):
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        status = data.get("status")
        blocked = [
            task.get("id")
            for task in data.get("tasks") or []
            if isinstance(task, dict) and task.get("status") in {"NEEDS_HUMAN", "PAUSED"}
        ]
        evaluation = data.get("evaluation")
        waiting = isinstance(evaluation, dict) and evaluation.get("status") == "waiting_human"
        if status in {"needs_human", "paused", "failed"} or blocked or waiting:
            return (
                f"run={state_path.parent.name} status={status!r} "
                f"needs_human_tasks={blocked!r} evaluation_waiting_human={waiting}"
            )
    return None


def _run_se(
    work: Path,
    idea: str,
    *,
    api_key_env: str,
    timeout_s: float = E2E_TIMEOUT_S,
) -> subprocess.CompletedProcess[str]:
    _assert(shutil.which("uv") is not None, "找不到 uv，无法启动离线 se run")
    env = _isolated_env()
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env[api_key_env] = "offline-test-key"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    cmd = ["uv", "run", "--project", str(REPO), "se", "run", "--idea", idea]
    stdout_path = work / "se-run.stdout.log"
    stderr_path = work / "se-run.stderr.log"
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    failure: str | None = None
    with (
        stdout_path.open("w", encoding="utf-8", errors="replace") as stdout_file,
        stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file,
    ):
        proc = subprocess.Popen(
            cmd,
            cwd=work,
            env=env,
            stdout=stdout_file,
            stderr=stderr_file,
            **popen_kwargs,
        )
        deadline = time.monotonic() + timeout_s
        while True:
            if proc.poll() is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_process_tree(proc)
                failure = f"超过 {timeout_s:g}s 未结束"
                break
            blocked = _blocked_run_summary(work)
            if blocked is not None:
                _kill_process_tree(proc)
                failure = f"进入需人工/暂停状态（{blocked}）"
                break
            try:
                proc.wait(timeout=min(E2E_POLL_S, remaining))
            except subprocess.TimeoutExpired:
                pass
        returncode = proc.poll()
    stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
    if failure is not None:
        raise AssertionError(
            f"#74 离线 se run {failure}；已终止进程树\n"
            f"STDOUT:\n{stdout[-2000:]}\nSTDERR:\n{stderr[-2000:]}"
        )
    _assert(returncode is not None, f"离线 se run 未产生退出码；STDOUT={stdout[-500:]!r}")
    return subprocess.CompletedProcess(cmd, int(returncode), stdout, stderr)


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"{label} 顶层不是对象：{type(data).__name__}")
    return data


def _run_offline_end_to_end() -> dict[str, Any]:
    model = _read_repo_model()
    ticket_15e.PROPOSAL_HASHES.clear()
    provider = RecordingProvider(
        [ticket_30._review_content("PASSED")],
        ticket_30._reviewer_prompt_text(),
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_30._make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-74-e2e-") as raw_tmp:
            work = Path(raw_tmp)
            script = ticket_30._write_fake_claude(work)
            _write_temp_config(work, model=model, base_url=base_url, script=script)
            proc = _run_se(
                work,
                "74：max_tokens=16384 离线验收",
                api_key_env=str(model["api_key_env"]),
            )

            observed = list(provider.request_max_tokens)
            bad = [value for value in observed if value != CONFIGURED_MAX_TOKENS]
            _assert(
                not bad,
                f"离线 provider 请求 max_tokens 出现非 {CONFIGURED_MAX_TOKENS} 值："
                f"observed={observed!r}",
            )
            _assert(
                bool(observed),
                "离线 provider 未收到任何模型请求；se run 退出码 "
                f"{proc.returncode}\nSTDOUT:\n{proc.stdout[-1500:]}\n"
                f"STDERR:\n{proc.stderr[-1500:]}",
            )
            _assert(
                proc.returncode == 0,
                f"离线 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            run_id = ticket_30._run_id(proc)
            _assert(run_id is not None, f"se run 未打印 run-id；STDOUT={proc.stdout!r}")
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"run 目录不存在：{run_dir}")
            state = _read_json(run_dir / "state.json", "state.json")
            manifest = _read_json(run_dir / "manifest.json", "manifest.json")
            events = ticket_30._read_events(run_dir)

            _assert(
                state.get("status") == "completed",
                f"run {run_id} state.status={state.get('status')!r}，期望 'completed'",
            )
            _assert(
                bool(manifest.get("sealed_at")),
                f"run {run_id} manifest.sealed_at 为空",
            )
            event_names = ticket_30._event_names(events)
            _assert(
                "run_completed" in event_names,
                f"run {run_id} events 缺少 run_completed；末尾事件={event_names[-10:]!r}",
            )
            unfinished = [
                task.get("id")
                for task in state.get("tasks") or []
                if isinstance(task, dict) and task.get("status") in {"NEEDS_HUMAN", "PAUSED"}
            ]
            _assert(not unfinished, f"run {run_id} 存在未处理任务 {unfinished!r}")
            evaluation = state.get("evaluation")
            _assert(
                not (isinstance(evaluation, dict) and evaluation.get("status") == "waiting_human"),
                f"run {run_id} evaluation 处于 waiting_human",
            )

            _assert(
                bool(provider.review_requests),
                f"run {run_id} 未捕获 reviewer 模型请求",
            )
            review_bad = [
                value
                for value in provider.review_request_max_tokens
                if value != CONFIGURED_MAX_TOKENS
            ]
            _assert(
                not review_bad,
                f"run {run_id} reviewer 请求 max_tokens 非 {CONFIGURED_MAX_TOKENS}："
                f"observed={provider.review_request_max_tokens!r}",
            )
            _assert(
                len(provider.review_request_max_tokens) == len(provider.review_requests),
                f"run {run_id} reviewer 请求计数不一致：max_tokens 记录 "
                f"{len(provider.review_request_max_tokens)} 条，"
                f"请求 {len(provider.review_requests)} 条",
            )

            reviewer_tickets = [
                ticket
                for ticket in state.get("tickets") or []
                if isinstance(ticket, dict) and ticket.get("role") == "reviewer"
            ]
            passed = [
                ticket
                for ticket in reviewer_tickets
                if ticket.get("status") == "DONE" and ticket_30._ticket_verdict(ticket) == "PASSED"
            ]
            _assert(
                bool(passed),
                f"run {run_id} 缺少 DONE+PASSED 的 reviewer 票："
                f"{[(t.get('id'), t.get('status'), ticket_30._ticket_verdict(t)) for t in reviewer_tickets]!r}",
            )

            return {
                "run_id": run_id,
                "requests": len(observed),
                "reviewer_requests": len(provider.review_requests),
            }
    finally:
        server.shutdown()
        server.server_close()


def _run_pytest_config() -> str:
    env = _isolated_env()
    proc = subprocess.run(
        ["uv", "run", "pytest", "-q", "tests/unit/test_config.py"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    _assert(
        proc.returncode == 0,
        f"test_config pytest 退出码 {proc.returncode}，期望 0\n"
        f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _run_ticket_71() -> str:
    script = REPO / "tools" / "verify" / "ticket_71.py"
    _assert(script.is_file(), f"缺少既有 verify 脚本：{script}")
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=REPO,
        env=_isolated_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    _assert(
        proc.returncode == 0,
        f"tools/verify/ticket_71.py 退出码 {proc.returncode}，期望 0\n"
        f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
    )
    ok_lines = [
        line.strip() for line in proc.stdout.splitlines() if line.strip().startswith("OK #71")
    ]
    _assert(
        bool(ok_lines),
        f"tools/verify/ticket_71.py 未打印 OK #71 汇总；STDOUT={proc.stdout[-500:]!r}",
    )
    return ok_lines[-1]


def _run() -> int:
    _check_config_docs_and_tests()
    result = _run_offline_end_to_end()
    pytest_summary = _run_pytest_config()
    ticket_71_line = _run_ticket_71()
    print(
        f"OK #74 config_max_tokens={CONFIGURED_MAX_TOKENS} "
        f"offline_requests={result['requests']} "
        f"reviewer_requests={result['reviewer_requests']} "
        f"run_id={result['run_id']} status=completed sealed=true "
        f"pytest={pytest_summary!r} ticket_71=ok ({ticket_71_line})"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if str(exc).startswith("#74"):
            raise
        raise AssertionError(f"#74 {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#74 未预期异常 {type(exc).__name__}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
