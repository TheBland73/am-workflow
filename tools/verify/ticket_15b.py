#!/usr/bin/env python3
"""#15b 验收：返工 loop 接进 ``se.run``（公开入口端到端）。

本脚本由建票方编写（D-098），实现方只读。全程离线：

- 本机假 OpenAI 兼容服务（复用 ``ticket_15e.Handler``）应答七份规划文档，
  不联网、不调真实 API；
- 临时 ``se.toml`` 把 ``[model]`` 指向假服务，``[harness]`` 把 ``claude``
  指向临时目录里的脚本化假 claude（注册 harness 的 stdin 契约）；
- 假 claude 每轮在当前 worktree 写 ``leak.txt``（内容取自请求的
  ``ticket`` / ``ticket_data`` 的 ``attempt_no``）并退出 1，不写合法结果；
  若发现意外调用（``leak.txt`` 已存在、kind/role 不符、attempt 不在 1..3）
  则退出 99。

断言（与 BACKLOG #15b acceptance 一一对应）::

    1. ``se run`` 退出 0 并打印 run-id；run 目录为 ``work/runs/<run-id>``。
    2. ``state.json``：T1.1 ``attempt == 3``、``len(attempts) == 3``、
       ``status == "NEEDS_HUMAN"``，run ``status == "needs_human"``。
    3. ``manifest.json.sealed_at is None``。
    4. ``quarantine/T1.1/leak.txt`` 存在，内容去空白后为 ``3``，且无写位。
    5. ``events.jsonl``：``retry_scheduled`` 恰好 2 次、``quarantine_created``
       恰好 1 次；T1.1 的所有 ``ticket_finished.exit_code`` 均为 1。
    6. 失败尝试的 worktree 已清理：``work/.se/worktrees/<run-id>/`` 为空或
       不存在，隔离区是唯一保留的树。
    7. 成功时最后一行打印 ``OK <run-id>`` 并退出 0。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

FAKE_CLAUDE = r"""
import json
import sys
from pathlib import Path


def unexpected(reason):
    print(f"unexpected call: {reason}", flush=True)
    raise SystemExit(99)


def package():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    if raw.strip():
        _, _, body = raw.partition("\n")
        try:
            return json.loads(body)
        except ValueError:
            marker = raw.find("{")
            if marker != -1:
                try:
                    return json.loads(raw[marker:])
                except ValueError:
                    pass
    for arg in reversed(sys.argv[1:]):
        path = Path(arg)
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
    unexpected("missing input package")


request = package()
ticket = request.get("ticket")
if not isinstance(ticket, dict):
    ticket = request.get("ticket_data")
if not isinstance(ticket, dict):
    unexpected("request missing ticket / ticket_data")

attempt = ticket.get("attempt_no")
kind = ticket.get("kind")
role = ticket.get("role")
if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt not in (1, 2, 3):
    unexpected(f"attempt_no={attempt!r}")
if kind != "coding":
    unexpected(f"kind={kind!r}")
expected_role = "coder" if attempt == 1 else "fixer"
if role != expected_role:
    unexpected(f"attempt {attempt} role={role!r}, expected {expected_role!r}")

leak = Path("leak.txt")
if leak.exists():
    unexpected("leak.txt already present in worktree cwd")
leak.write_text(str(attempt), encoding="utf-8")
print(f"fake claude attempt={attempt} role={role} cwd={Path.cwd()}", flush=True)
raise SystemExit(1)
"""


def _write_fake_claude(work: Path) -> Path:
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    if sys.platform == "win32":
        wrapper = work / "claude.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
        )
    else:
        wrapper = work / "claude"
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
    return wrapper


def _write_config(work: Path, *, base_url: str, claude_bin: Path) -> None:
    (work / "se.toml").write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                'name = "offline-doc-model"',
                'api_key_env = "SE_FAKE_KEY"',
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(str(claude_bin))}",
                "claude_args = []",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _clean_env() -> tuple[dict[str, str], list[str]]:
    """Return an offline env and any inherited real-key values to guard against."""
    env = os.environ.copy()
    real_keys = [
        value
        for name, value in env.items()
        if value
        and (
            name in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}
            or name.startswith("ANTHROPIC_")
            and (name.endswith("_API_KEY") or name.endswith("_AUTH_TOKEN"))
        )
    ]
    # 清掉宿主可能带进来的 Anthropic 变量与真实 provider key，避免被真实读取。
    for name in list(env):
        if name.startswith("ANTHROPIC_") or name in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}:
            env.pop(name, None)
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    return env, real_keys


def _read_json(path: Path, label: str) -> dict:
    assert path.is_file(), f"{label} 不存在：{path}"
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    assert UV is not None, "找不到 uv，无法启动 se run"
    ticket_15e.REQUESTS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_15e.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-15b-") as raw_tmp:
            work = Path(raw_tmp)
            wrapper = _write_fake_claude(work)
            _write_config(work, base_url=base_url, claude_bin=wrapper)
            env, real_keys = _clean_env()
            proc = subprocess.run(
                [
                    UV,
                    "run",
                    "--project",
                    str(REPO),
                    "se",
                    "run",
                    "--idea",
                    "15b：返工 loop 接进 se.run",
                ],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )

            # 断言 1：se run 退出 0，并打印 run-id；run 目录为 work/runs/<run-id>。
            assert proc.returncode == 0, (
                f"se run 退出码 {proc.returncode}，期望 0（入口尚未接线？）\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
            lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            run_id = lines[-1] if lines else None
            assert run_id is not None, f"se run 没有打印 run-id；STDOUT：{proc.stdout!r}"
            # 真实 key 不得出现在 se run 输出里。
            for key in real_keys:
                assert key not in proc.stdout and key not in proc.stderr, (
                    "宿主真实 API key 出现在 se run 输出中（应已从环境清除）"
                )
            run_dir = work / "runs" / run_id
            assert run_dir.is_dir(), f"run 目录不存在：{run_dir}"

            # 断言 2：T1.1 尝试三次后用尽预算，任务与 run 都进入 needs-human。
            state = _read_json(run_dir / "state.json", "state.json")
            task = next((item for item in state.get("tasks", []) if item.get("id") == "T1.1"), None)
            assert task is not None, f"state.json.tasks 缺少 T1.1：{state.get('tasks')}"
            assert task["attempt"] == 3, f"T1.1.attempt={task.get('attempt')!r}，期望 3"
            assert len(task["attempts"]) == 3, f"T1.1.attempts 长度 {len(task['attempts'])}，期望 3"
            assert task["status"] == "NEEDS_HUMAN", f"T1.1.status={task.get('status')!r}"
            assert state["status"] == "needs_human", f"run.status={state.get('status')!r}"

            # 断言 3：未完成的 run 不封存。
            manifest = _read_json(run_dir / "manifest.json", "manifest.json")
            assert manifest["sealed_at"] is None, (
                f"manifest.sealed_at={manifest.get('sealed_at')!r}，期望 None"
            )

            # 断言 4：最后一次失败的 worktree 被只读隔离，内容是第 3 次尝试的泄漏文件。
            leak = run_dir / "quarantine" / "T1.1" / "leak.txt"
            assert leak.is_file(), f"缺隔离区文件：{leak}"
            content = leak.read_text(encoding="utf-8")
            assert content.strip() == "3", f"quarantine/T1.1/leak.txt 内容为 {content!r}，期望 '3'"
            mode = stat.S_IMODE(leak.stat().st_mode)
            assert mode & 0o222 == 0, f"隔离区文件仍有写位：mode={oct(mode)}"

            # 断言 5：返工事件接线正确，三次尝试都以 exit_code=1 结束（没有 exit 99 的意外调用）。
            events_path = run_dir / "events.jsonl"
            assert events_path.is_file(), f"缺 events.jsonl：{events_path}"
            events = [
                json.loads(line)
                for line in events_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            names = [event.get("event") for event in events]
            retries = names.count("retry_scheduled")
            assert retries == 2, f"retry_scheduled={retries}，期望 2"
            quarantines = names.count("quarantine_created")
            assert quarantines == 1, f"quarantine_created={quarantines}，期望 1"
            codes = [
                event.get("exit_code")
                for event in events
                if event.get("event") == "ticket_finished" and event.get("task_id") == "T1.1"
            ]
            assert codes == [1, 1, 1], f"T1.1 ticket_finished exit_code={codes!r}，期望 [1, 1, 1]"

            # 断言 6：失败尝试的 worktree 已清理，隔离区是唯一保留的树。
            worktrees = work / ".se" / "worktrees" / run_id
            leftovers = list(worktrees.iterdir()) if worktrees.exists() else []
            assert not leftovers, f"失败尝试的 worktree 未清理：{[p.name for p in leftovers]}"
            quarantine_root = run_dir / "quarantine"
            assert quarantine_root.is_dir(), f"隔离区目录不存在：{quarantine_root}"
            preserved = sorted(path.name for path in quarantine_root.iterdir())
            assert preserved == ["T1.1"], f"隔离区应只有 T1.1：{preserved!r}"

            # 断言 7：全部通过后最后一行输出 OK <run-id>。
            print(f"OK {run_id}")
            return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
