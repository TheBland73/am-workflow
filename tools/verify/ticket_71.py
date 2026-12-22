#!/usr/bin/env python3
"""#71 验收：直调模型输出 token 上限可配置且默认提升（修复作者修订被截断）。

本脚本由不实现该票的一方编写（D-098）。全程离线，不读取或打印任何真实 key，
并对宿主 ``SE_PROVIDER`` / ``SE_MODEL_PROVIDER`` / ``SE_FAKE_KEY`` / ``SE_LIVE``
与 ``ANTHROPIC_*`` / ``OPENAI_*`` / ``DEEPSEEK_*`` 环境变量做隔离：

1. 配置：经公开入口 ``se.config.load_config`` 断言缺省 ``model.max_tokens`` 为
   8192，临时 ``se.toml`` 的 ``[model] max_tokens = 16384`` 覆盖生效；``0`` /
   ``-1`` 抛 ``ValueError``、``"8192"`` / ``true`` 抛 ``TypeError``，且错误信息
   都含 ``model.max_tokens``；``docs/spec-infra.md`` 登记 ``model.max_tokens``
   默认值 8192。
2. 适配器：经公开入口 ``se.runtime`` 构造 ``OpenAICompatibleExecutor`` 与
   ``DirectModelExecutor``（注入假 SDK client，不联网）：默认构造 ``.max_tokens``
   与请求 body 的 ``max_tokens`` 均为 8192，自定义 ``max_tokens=16384`` 时属性与
   请求 body 同步为 16384，属性只读。
3. 端到端：启动本机假 OpenAI 兼容 server（复用 ``ticket_15e`` 规划/评价响应与
   ``ticket_30.FakeProvider`` 的 reviewer 响应框架）与脚本化假 claude harness，
   分别以默认配置（无 ``max_tokens`` 键）和覆盖配置（``max_tokens = 16384``）
   经公开 CLI 入口 ``uv run --project <repo> se run --idea ...`` 跑完完整离线
   run；采集 provider 收到的每个请求 body 的 ``max_tokens`` 并断言全部等于期望
   值，reviewer 请求同样断言；假 provider 在 ``max_tokens < 8192`` 时返回截断的
   非法 JSON 以复现阶段 6 根因；两次 run 均须 completed 且 manifest 已封存、
   reviewer 票 PASSED。离线 ``se run`` 子进程设 75s 上限并轮询 run 状态：
   超时或出现 needs_human/paused/failed 即杀掉整个进程树（含 Windows 子进程）
   并以带 ``#71`` 的 AssertionError 打红，不无限等待。
4. 回归：静态读取四个受影响单测文件，断言旧 ``4096`` 正向断言已清除/更新且无
   ``# type: ignore``；再在隔离环境（等价 ``env -u SE_PROVIDER``）运行
   ``uv run pytest -q tests/unit/test_config.py tests/unit/test_openai_model.py
   tests/unit/test_direct_model.py tests/unit/test_se_run_wiring.py`` 断言退出 0。

全部通过打印一行 ``OK #71 ...`` 并退出 0；失败抛带 ``#71`` 前缀的
AssertionError（退出码 1）。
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
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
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
OVERRIDE_MAX_TOKENS = 16384
TRUNCATION_THRESHOLD = 8192
E2E_TIMEOUT_S = 75
E2E_POLL_S = 0.25
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
REGRESSION_TESTS = (
    "tests/unit/test_config.py",
    "tests/unit/test_openai_model.py",
    "tests/unit/test_direct_model.py",
    "tests/unit/test_se_run_wiring.py",
)
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _assert(condition: bool, message: str) -> None:
    if not condition:
        prefix = "#71 " if not message.startswith("#71") else ""
        raise AssertionError(f"{prefix}{message}")


def _isolated_env() -> dict[str, str]:
    """Copy host env without provider switches or API key variables (names only)."""
    return {
        name: value
        for name, value in os.environ.items()
        if not name.upper().startswith(_SENSITIVE_PREFIXES)
        and name.upper() not in _PROVIDER_SWITCHES
    }


def _check_config_and_docs() -> None:
    from se.config import load_config

    with tempfile.TemporaryDirectory(prefix="se-verify-71-config-") as raw_tmp:
        tmp = Path(raw_tmp)
        default_cfg = load_config(tmp / "absent-se.toml")
        _assert(
            default_cfg.model.max_tokens == DEFAULT_MAX_TOKENS,
            f"缺省配置 model.max_tokens={default_cfg.model.max_tokens!r}，"
            f"期望 {DEFAULT_MAX_TOKENS}",
        )

        override_path = tmp / "se.toml"
        override_path.write_text(f"[model]\nmax_tokens = {OVERRIDE_MAX_TOKENS}\n", encoding="utf-8")
        override_cfg = load_config(override_path)
        _assert(
            override_cfg.model.max_tokens == OVERRIDE_MAX_TOKENS,
            f"se.toml 覆盖 max_tokens={override_cfg.model.max_tokens!r}，"
            f"期望 {OVERRIDE_MAX_TOKENS}",
        )

        for literal in ("0", "-1"):
            bad_path = tmp / f"bad-{literal.strip('-')}.toml"
            bad_path.write_text(f"[model]\nmax_tokens = {literal}\n", encoding="utf-8")
            try:
                load_config(bad_path)
            except ValueError as exc:
                _assert(
                    "model.max_tokens" in str(exc),
                    f"非法 max_tokens={literal} 的 ValueError 未含 model.max_tokens：{exc}",
                )
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"#71 非法 max_tokens={literal} 应抛 ValueError，"
                    f"实际 {type(exc).__name__}: {exc}"
                ) from exc
            else:
                raise AssertionError(f"#71 非法 max_tokens={literal} 未被拒绝")

        for literal in ('"8192"', "true"):
            bad_path = tmp / f"bad-nonint-{literal.strip(chr(34))}.toml"
            bad_path.write_text(f"[model]\nmax_tokens = {literal}\n", encoding="utf-8")
            try:
                load_config(bad_path)
            except TypeError as exc:
                _assert(
                    "model.max_tokens" in str(exc),
                    f"非法 max_tokens={literal} 的 TypeError 未含 model.max_tokens：{exc}",
                )
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"#71 非法 max_tokens={literal} 应抛 TypeError，"
                    f"实际 {type(exc).__name__}: {exc}"
                ) from exc
            else:
                raise AssertionError(f"#71 非法 max_tokens={literal} 未被拒绝")

    spec_path = REPO / "docs" / "spec-infra.md"
    _assert(spec_path.is_file(), f"缺少规格文档：{spec_path}")
    spec_text = spec_path.read_text(encoding="utf-8-sig")
    _assert(
        re.search(r"\|\s*`model\.max_tokens`\s*\|\s*`?8192`?\s*\|", spec_text) is not None,
        "docs/spec-infra.md 未登记 `model.max_tokens` 默认 8192 的配置表行",
    )


class _FakeOpenAICompletions:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        message = SimpleNamespace(content='{"ok": true}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _FakeOpenAIClient:
    def __init__(self) -> None:
        self._completions = _FakeOpenAICompletions()
        self.chat = SimpleNamespace(completions=self._completions)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self._completions.calls


class _FakeAnthropicMessages:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        block = SimpleNamespace(type="text", text='{"ok": true}')
        return SimpleNamespace(content=[block])


class _FakeAnthropicClient:
    def __init__(self) -> None:
        self._messages = _FakeAnthropicMessages()
        self.messages = self._messages

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self._messages.calls


def _assert_readonly_max_tokens(executor: Any, label: str) -> None:
    try:
        setattr(executor, "max_tokens", 1234)
    except AttributeError:
        return
    raise AssertionError(f"#71 {label}.max_tokens 不是只读属性（赋值未抛 AttributeError）")


def _check_adapters() -> dict[str, Any]:
    from se.runtime import DirectModelExecutor, OpenAICompatibleExecutor

    openai_default_client = _FakeOpenAIClient()
    openai_default = OpenAICompatibleExecutor(
        api_key="offline-test-key",
        backoff_s=0.0,
        client=openai_default_client,
    )
    _assert(
        openai_default.max_tokens == DEFAULT_MAX_TOKENS,
        f"OpenAICompatibleExecutor 默认 max_tokens={openai_default.max_tokens!r}，"
        f"期望 {DEFAULT_MAX_TOKENS}",
    )
    _assert_readonly_max_tokens(openai_default, "OpenAICompatibleExecutor")
    payload = openai_default.complete(system="s", prompt="p", schema=SCHEMA)
    _assert(payload == {"ok": True}, f"OpenAICompatibleExecutor 解析结果异常：{payload!r}")
    _assert(
        bool(openai_default_client.calls)
        and openai_default_client.calls[-1].get("max_tokens") == DEFAULT_MAX_TOKENS,
        "OpenAICompatibleExecutor 默认请求 body max_tokens="
        f"{openai_default_client.calls[-1].get('max_tokens') if openai_default_client.calls else None!r}，"
        f"期望 {DEFAULT_MAX_TOKENS}",
    )

    openai_custom_client = _FakeOpenAIClient()
    openai_custom = OpenAICompatibleExecutor(
        api_key="offline-test-key",
        max_tokens=OVERRIDE_MAX_TOKENS,
        backoff_s=0.0,
        client=openai_custom_client,
    )
    _assert(
        openai_custom.max_tokens == OVERRIDE_MAX_TOKENS,
        f"OpenAICompatibleExecutor 自定义 max_tokens={openai_custom.max_tokens!r}，"
        f"期望 {OVERRIDE_MAX_TOKENS}",
    )
    openai_custom.complete(system="s", prompt="p", schema=SCHEMA)
    _assert(
        bool(openai_custom_client.calls)
        and openai_custom_client.calls[-1].get("max_tokens") == OVERRIDE_MAX_TOKENS,
        "OpenAICompatibleExecutor 自定义请求 body max_tokens="
        f"{openai_custom_client.calls[-1].get('max_tokens') if openai_custom_client.calls else None!r}，"
        f"期望 {OVERRIDE_MAX_TOKENS}",
    )

    direct_default_client = _FakeAnthropicClient()
    direct_default = DirectModelExecutor(
        api_key="offline-test-key",
        backoff_s=0.0,
        client=direct_default_client,
    )
    _assert(
        direct_default.max_tokens == DEFAULT_MAX_TOKENS,
        f"DirectModelExecutor 默认 max_tokens={direct_default.max_tokens!r}，"
        f"期望 {DEFAULT_MAX_TOKENS}",
    )
    _assert_readonly_max_tokens(direct_default, "DirectModelExecutor")
    payload = direct_default.complete(system="s", prompt="p", schema=SCHEMA)
    _assert(payload == {"ok": True}, f"DirectModelExecutor 解析结果异常：{payload!r}")
    _assert(
        bool(direct_default_client.calls)
        and direct_default_client.calls[-1].get("max_tokens") == DEFAULT_MAX_TOKENS,
        "DirectModelExecutor 默认请求 body max_tokens="
        f"{direct_default_client.calls[-1].get('max_tokens') if direct_default_client.calls else None!r}，"
        f"期望 {DEFAULT_MAX_TOKENS}",
    )

    direct_custom_client = _FakeAnthropicClient()
    direct_custom = DirectModelExecutor(
        api_key="offline-test-key",
        max_tokens=OVERRIDE_MAX_TOKENS,
        backoff_s=0.0,
        client=direct_custom_client,
    )
    _assert(
        direct_custom.max_tokens == OVERRIDE_MAX_TOKENS,
        f"DirectModelExecutor 自定义 max_tokens={direct_custom.max_tokens!r}，"
        f"期望 {OVERRIDE_MAX_TOKENS}",
    )
    direct_custom.complete(system="s", prompt="p", schema=SCHEMA)
    _assert(
        bool(direct_custom_client.calls)
        and direct_custom_client.calls[-1].get("max_tokens") == OVERRIDE_MAX_TOKENS,
        "DirectModelExecutor 自定义请求 body max_tokens="
        f"{direct_custom_client.calls[-1].get('max_tokens') if direct_custom_client.calls else None!r}，"
        f"期望 {OVERRIDE_MAX_TOKENS}",
    )
    return {
        "openai_default": openai_default.max_tokens,
        "openai_custom": openai_custom.max_tokens,
        "direct_default": direct_default.max_tokens,
        "direct_custom": direct_custom.max_tokens,
    }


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
        if isinstance(max_tokens, int) and max_tokens < TRUNCATION_THRESHOLD:
            # Reproduce stage-6 root cause: output truncated by the token cap
            # becomes invalid JSON instead of a valid structured reply.
            return '{"verdict": "PASSED", "rubric": ['
        content = super().respond(body)
        with self._record_lock:
            if len(self.review_requests) > before_reviews:
                self.review_request_max_tokens.append(max_tokens)
        return content


def _write_config(
    work: Path,
    *,
    base_url: str,
    script: Path,
    max_tokens: int | None,
) -> None:
    lines = [
        "[model]",
        'provider = "openai"',
        f"base_url = {json.dumps(base_url)}",
        'name = "offline-doc-model"',
        'api_key_env = "SE_FAKE_KEY"',
    ]
    if max_tokens is not None:
        lines.append(f"max_tokens = {max_tokens}")
    lines += [
        "",
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(script))}]",
        "",
    ]
    (work / "se.toml").write_text("\n".join(lines), encoding="utf-8")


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
            if isinstance(task, dict) and task.get("status") == "NEEDS_HUMAN"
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
    work: Path, idea: str, *, timeout_s: float = E2E_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    _assert(shutil.which("uv") is not None, "找不到 uv，无法启动离线 se run")
    env = _isolated_env()
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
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
                failure = f"进入需人工/失败状态（{blocked}）"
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
            f"#71 离线 se run {failure}；已终止进程树\n"
            f"STDOUT:\n{stdout[-2000:]}\nSTDERR:\n{stderr[-2000:]}"
        )
    _assert(returncode is not None, f"离线 se run 未产生退出码；STDOUT={stdout[-500:]!r}")
    return subprocess.CompletedProcess(cmd, int(returncode), stdout, stderr)


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"{label} 顶层不是对象：{type(data).__name__}")
    return data


def _run_scenario(*, label: str, max_tokens: int | None) -> dict[str, Any]:
    expected = DEFAULT_MAX_TOKENS if max_tokens is None else max_tokens
    ticket_15e.PROPOSAL_HASHES.clear()
    provider = RecordingProvider(
        [ticket_30._review_content("PASSED")],
        ticket_30._reviewer_prompt_text(),
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_30._make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-71-{label}-") as raw_tmp:
            work = Path(raw_tmp)
            script = ticket_30._write_fake_claude(work)
            _write_config(work, base_url=base_url, script=script, max_tokens=max_tokens)
            proc = _run_se(work, f"71：max_tokens 离线验收 {label}")

            observed = list(provider.request_max_tokens)
            bad = [value for value in observed if value != expected]
            _assert(
                not bad,
                f"{label} 场景 provider 请求 max_tokens 出现非 {expected} 值："
                f"observed={observed!r}",
            )
            _assert(
                bool(observed),
                f"{label} 场景离线 provider 未收到任何模型请求；se run 退出码 "
                f"{proc.returncode}\nSTDOUT:\n{proc.stdout[-1500:]}\n"
                f"STDERR:\n{proc.stderr[-1500:]}",
            )
            _assert(
                proc.returncode == 0,
                f"{label} 场景离线 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
            )
            run_id = ticket_30._run_id(proc)
            _assert(
                run_id is not None, f"{label} 场景 se run 未打印 run-id；STDOUT={proc.stdout!r}"
            )
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"{label} 场景 run 目录不存在：{run_dir}")
            state = _read_json(run_dir / "state.json", "state.json")
            manifest = _read_json(run_dir / "manifest.json", "manifest.json")
            events = ticket_30._read_events(run_dir)

            _assert(
                state.get("status") == "completed",
                f"{label} 场景 run {run_id} state.status={state.get('status')!r}，期望 'completed'",
            )
            _assert(
                bool(manifest.get("sealed_at")),
                f"{label} 场景 run {run_id} manifest.sealed_at 为空",
            )
            event_names = ticket_30._event_names(events)
            _assert(
                "run_completed" in event_names,
                f"{label} 场景 run {run_id} events 缺少 run_completed；"
                f"末尾事件={event_names[-10:]!r}",
            )
            unfinished = [
                task.get("id")
                for task in state.get("tasks") or []
                if isinstance(task, dict) and task.get("status") in {"NEEDS_HUMAN", "PAUSED"}
            ]
            _assert(
                not unfinished,
                f"{label} 场景 run {run_id} 存在未处理任务 {unfinished!r}",
            )

            _assert(
                bool(provider.review_requests),
                f"{label} 场景 run {run_id} 未捕获 reviewer 模型请求",
            )
            review_bad = [
                value for value in provider.review_request_max_tokens if value != expected
            ]
            _assert(
                not review_bad,
                f"{label} 场景 reviewer 请求 max_tokens 非 {expected}："
                f"observed={provider.review_request_max_tokens!r}",
            )
            _assert(
                len(provider.review_request_max_tokens) == len(provider.review_requests),
                f"{label} 场景 reviewer 请求计数不一致：max_tokens 记录 "
                f"{len(provider.review_request_max_tokens)} 条，请求 {len(provider.review_requests)} 条",
            )

            reviewer_tickets = [
                ticket
                for ticket in state.get("tickets") or []
                if isinstance(ticket, dict) and ticket.get("role") == "reviewer"
            ]
            _assert(
                bool(reviewer_tickets),
                f"{label} 场景 run {run_id} state.tickets 缺少 reviewer 票",
            )
            passed = [
                ticket
                for ticket in reviewer_tickets
                if ticket.get("status") == "DONE" and ticket_30._ticket_verdict(ticket) == "PASSED"
            ]
            _assert(
                bool(passed),
                f"{label} 场景 run {run_id} 缺少 DONE+PASSED 的 reviewer 票："
                f"{[(t.get('id'), t.get('status'), ticket_30._ticket_verdict(t)) for t in reviewer_tickets]!r}",
            )

            return {
                "expected": expected,
                "run_id": run_id,
                "requests": len(observed),
                "reviewer_requests": len(provider.review_requests),
            }
    finally:
        server.shutdown()
        server.server_close()


def _check_regression_files() -> None:
    expectations = {
        "tests/unit/test_config.py": "max_tokens == 8192",
        "tests/unit/test_openai_model.py": '["max_tokens"] == 8192',
        "tests/unit/test_direct_model.py": '["max_tokens"] == 8192',
        "tests/unit/test_se_run_wiring.py": "executor.max_tokens == config.model.max_tokens",
    }
    for rel in REGRESSION_TESTS:
        path = REPO / rel
        _assert(path.is_file(), f"缺少测试文件：{path}")
        text = path.read_text(encoding="utf-8-sig")
        _assert(
            re.search(r"#\s*type:\s*ignore", text) is None,
            f"{rel} 出现 # type: ignore",
        )
        _assert(
            re.search(r"\b4096\b", text) is None,
            f"{rel} 仍含旧 4096 断言值",
        )
        _assert(
            expectations[rel] in text,
            f"{rel} 缺少更新后的正向断言 {expectations[rel]!r}",
        )


def _run_regression_tests() -> str:
    env = _isolated_env()
    proc = subprocess.run(
        ["uv", "run", "pytest", "-q", *REGRESSION_TESTS],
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
        f"回归 pytest 退出码 {proc.returncode}，期望 0\n"
        f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}",
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def main() -> int:
    _check_config_and_docs()
    adapter_summary = _check_adapters()
    default_result = _run_scenario(label="default", max_tokens=None)
    override_result = _run_scenario(label="override", max_tokens=OVERRIDE_MAX_TOKENS)
    _check_regression_files()
    pytest_summary = _run_regression_tests()
    print(
        f"OK #71 default_max_tokens={DEFAULT_MAX_TOKENS} override_max_tokens={OVERRIDE_MAX_TOKENS} "
        f"adapters=openai:{adapter_summary['openai_default']}/{adapter_summary['openai_custom']},"
        f"direct:{adapter_summary['direct_default']}/{adapter_summary['direct_custom']} "
        f"default_run={default_result['run_id']} requests={default_result['requests']} "
        f"reviewer={default_result['reviewer_requests']} status=completed sealed=true "
        f"override_run={override_result['run_id']} requests={override_result['requests']} "
        f"reviewer={override_result['reviewer_requests']} status=completed sealed=true "
        f"pytest={pytest_summary!r}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
