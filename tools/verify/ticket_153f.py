#!/usr/bin/env python3
"""#153f 验收：真实 harness live 验收与离线集成验证（verify-only）。

独立 Verify Author 编写（D-098），实现方只读。

默认（离线、稳定、不联网、不要求真实 harness）：三条真实 CLI ``se run --idea``
端到端，分别为假 claude（**不支持 --version** 的 legacy 包装，验证前检不误杀既有
路径、版本未知记 ``claude``）、假 pi（1.8.0，**最小配置 args=[]，不传 --model**；
B1：claude 命名空间的 role.model 不得注入 pi）、假 dsh（0.3.0-rc.3）；断言
manifest.versions.harness / run_started.harness / logs / argv / cwd / T1.1 DONE。
假 dsh 的 env 断言覆盖 6 个 DSH 会话/权限变量（含 DSH_PERMISSION_MODE）被清理。

``--live`` 或 ``SE_LIVE_HARNESS=1`` 追加真实 harness live 验收（需 DEEPSEEK_API_KEY，
从环境或 Windows 用户级环境变量读取）：

- 真实 DSH 0.3.0-rc.3 与真实 pi 1.8.0（同样最小配置、走 pi 自身默认模型）各尝试
  一次真实 ``se run --idea`` 跑到
  completed（manifest.versions.harness == "dsh 0.3.0-rc.3" / "pi 1.8.0"）；逐条记录
  ① 一条命令非交互退出 ② cwd 生效（写进票 worktree / 合回 project/src/app.py）
  ③ 退出码 0 + 最终结果信封 ④ 过程日志（DSH: stdout NDJSON/stderr/result.json；
  pi: stdout JSONL/pi-session/result.json）。
- 若真实模型随机性使全链路未完成，按 acceptance 允许：记录原因与重试，改用
  **适配器级真实编码票验收**（最小输入包 + 临时 run 目录/worktree，直接
  ``CliAgentExecutor(...).with_cwd(...).run(...)``，同样不传 --model、走默认模型）
  并断言返回码 0、result 信封可解析、文件已写、日志落盘。
- 环境变量：``SE_LIVE_DSH_BIN`` / ``SE_LIVE_PI_BIN`` 可覆盖可执行文件；``SE_LIVE_TIMEOUT_S``
  （默认 600）与 ``SE_LIVE_RETRIES``（默认 1 次额外重试）可调。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

import se  # noqa: E402
from se.roles import load_roles  # noqa: E402
from se.runtime import CliAgentExecutor  # noqa: E402

REPO = H.REPO
DSH_SESSION_VARS = (
    "DSH_SESSION_ID",
    "DSH_PROFILE",
    "DSH_PROFILE_DIR",
    "DSH_SHELL",
    "DSH_WEB_URL",
    "DSH_PERMISSION_MODE",
)
KNOWN_DSH_BIN = Path(
    r"C:\Users\程子恒\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
)
KNOWN_PI_BIN = Path(r"C:\Users\程子恒\.pi\agent\bin\pi.cmd")
LIVE_LABEL = {"dsh": "dsh 0.3.0-rc.3", "pi": "pi 1.8.0"}
LIVE_VERSION_TOKEN = {"dsh": "0.3.0-rc.3", "pi": "1.8.0"}


def _live_enabled() -> bool:
    if "--live" in sys.argv[1:]:
        return True
    return os.environ.get("SE_LIVE_HARNESS", "").strip().lower() in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------- #
# 1. offline: three fake harnesses through the real CLI
# --------------------------------------------------------------------------- #


def _offline_expected_argv(
    harness: str,
    logs: Path,
    coder_model: str,
) -> list[str]:
    if harness == "claude":
        return [
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            "acceptEdits",
            "--model",
            coder_model,
            "--allowedTools",
            "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash",
        ]
    if harness == "pi":
        # B1: minimal config (empty pi_args); the claude-namespace role.model is
        # not injected, so pi uses its own default model -> no --model here.
        return [
            "-p",
            "--mode",
            "json",
            "--no-mcp",
            "--tools",
            "read,write,edit,bash",
            "--session-dir",
            str(logs / "pi-session"),
        ]
    return [
        "--profile",
        "headless",
        "--json",
        "--approval-policy",
        "never",
        "--permission-mode",
        "workspace-write",
        "--add-dir",
        str(logs),
    ]


def _check_offline(tmp: Path) -> None:
    coder_model = load_roles()["coder"].model
    # The legacy claude wrapper is registered as ``claude`` but does not
    # implement ``--version`` (usage text, exit 2) -> version unknown, no block.
    specs: list[tuple[str, dict[str, Any], list[str]]] = [
        (
            "claude",
            {
                "version": None,
                "version_text": "usage: fake-claude [options]\n",
                "version_exit_code": 2,
            },
            [],
        ),
        # B1: minimal pi config (no --model): role.harness=claude != default=pi.
        ("pi", {"version": "1.8.0"}, []),
        ("dsh", {"version": "0.3.0-rc.3"}, []),
    ]
    summary: list[str] = []
    for harness, version_config, args in specs:
        work = tmp / f"offline_{harness}"
        work.mkdir()
        fake = H.write_fake_harness(
            work,
            harness,
            self_report=f"fake {harness} 153f",
            **version_config,
        )
        H.write_harness_config(work, harness, fake.wrapper, args)
        env_extra = {
            "SE_VERIFY_153_MARKER": f"153f-offline-{harness}",
            "DEEPSEEK_API_KEY": f"sk-153f-offline-{harness}",
            "DSH_HOME": "C:/dsh-home-153f",
            "DSH_SESSION_ID": "host-session-153f",
        }
        if harness == "dsh":
            env_extra.update(
                {
                    "DSH_PROFILE": "desktop-153f",
                    "DSH_PROFILE_DIR": "C:/dsh/profiles/desktop-153f",
                    "DSH_SHELL": "1",
                    "DSH_WEB_URL": "http://127.0.0.1:9/153f",
                    "DSH_PERMISSION_MODE": "bypassPermissions",
                }
            )

        proc = H.run_cli(
            work, f"153f offline {harness}: minimal app", env_extra=env_extra, timeout=300
        )
        run_id = H.run_id_of(proc)
        run_dir = work / "runs" / run_id
        state = H.state_of(run_dir)
        manifest = H.manifest_of(run_dir)
        events = H.events_of(run_dir)
        label = "claude" if harness == "claude" else LIVE_LABEL[harness]

        H._assert(
            state["status"] == "completed", f"{harness} 离线 e2e 未 completed：{state['status']!r}"
        )
        task = H.task_of(state, "T1.1")
        H._assert(
            task is not None and task.get("status") == "DONE",
            f"{harness} 离线 T1.1 未 DONE：{task!r}",
        )
        H._assert(
            task.get("attempt") == 1, f"{harness} 离线 T1.1 attempt 异常：{task.get('attempt')!r}"
        )
        H._assert(
            [item.get("outcome") for item in task.get("attempts") or []] == ["PASS"],
            f"{harness} 离线 T1.1 attempts 异常：{task.get('attempts')!r}",
        )
        ticket = next((item for item in state["tickets"] if item.get("id") == H.TICKET_ID), None)
        H._assert(
            ticket is not None and ticket.get("status") == "DONE",
            f"{harness} 离线缺 DONE 的 T1.1 票",
        )
        H._assert(
            set(state) == set(H.STATE_KEYS), f"{harness} 离线 state 顶层键集变化：{sorted(state)}"
        )
        H._assert(
            manifest["versions"].get("harness") == label,
            f"{harness} 离线 manifest.versions.harness={manifest['versions'].get('harness')!r}，期望 {label!r}",
        )
        H._assert(
            manifest["versions"].get("se") == se.__version__, f"{harness} 离线 versions.se 丢失"
        )
        H._assert(
            events[0].get("event") == "run_started", f"{harness} 离线 events[0] 不是 run_started"
        )
        H._assert(
            events[0].get("harness") == label,
            f"{harness} 离线 run_started.harness={events[0].get('harness')!r}，期望 {label!r}",
        )

        records = fake.records("run")
        H._assert(len(records) == 1, f"{harness} 离线编码票调用次数 {len(records)} != 1")
        record = records[0]
        logs = H.log_dir_of(run_dir)
        expected_argv = _offline_expected_argv(harness, logs, coder_model)
        H._assert(
            record["argv"] == expected_argv,
            f"{harness} 离线 argv 异常：\n  got={record['argv']!r}\n  want={expected_argv!r}",
        )
        if harness == "claude":
            H._assert(
                H.arg_value(record["argv"], "--model") == coder_model,
                f"claude 回归：default=claude 应注入 coder.model：{record['argv']!r}",
            )
        else:
            H._assert(
                "--model" not in record["argv"],
                f"B1：{harness} 最小配置（role.harness=claude != default={harness}）"
                f"不得注入 role.model：{record['argv']!r}",
            )
        worktree = H.worktree_path(work, run_id)
        H._assert(
            Path(record["cwd"]).resolve() == worktree.resolve(),
            f"{harness} 离线 cwd 不是票 worktree：{record['cwd']!r} != {worktree}",
        )
        H._assert(
            Path(ticket.get("worktree", "")).resolve() == worktree.resolve(),
            f"{harness} 离线 state 票 worktree 与记录 cwd 不一致",
        )
        H._assert(
            (run_dir / "project" / "src" / "app.py").is_file(),
            f"{harness} 离线 cwd 生效证据缺失：run project/src/app.py 不存在",
        )

        H.assert_logs(run_dir)
        result = H.read_json(logs / "result.json")
        envelope = result.get("envelope", result) if isinstance(result, dict) else result
        H._assert(
            isinstance(envelope, dict) and envelope.get("self_report") == f"fake {harness} 153f",
            f"{harness} 离线 result.json 信封异常：{result!r}",
        )
        stdout_events = H.stdout_events(logs / "stdout.log")
        H._assert(bool(stdout_events), f"{harness} 离线 stdout.log 不是 JSON 事件流")
        if harness == "claude":
            H._assert(
                any(event.get("type") == "result" for event in stdout_events),
                "claude 离线 stdout.log 缺 result 回执",
            )
        elif harness == "pi":
            H._assert(
                any(event.get("type") == "message_end" for event in stdout_events),
                "pi 离线 stdout.log 缺 message_end",
            )
            H._assert(
                (logs / "pi-session" / "session.jsonl").is_file(),
                "pi 离线缺 logs/<ticket>/pi-session/",
            )
        else:
            H._assert(
                any(event.get("type") == "final" for event in stdout_events),
                "dsh 离线 stdout.log 缺 final 事件",
            )
        env = record["env"]
        if harness == "dsh":
            for name in DSH_SESSION_VARS:
                H._assert(env.get(name) is None, f"dsh 离线未清理 {name}：{env.get(name)!r}")
            H._assert(env.get("DSH_HOME") == "C:/dsh-home-153f", "dsh 离线未保留 DSH_HOME")
            H._assert(
                env.get("DEEPSEEK_API_KEY") == env_extra["DEEPSEEK_API_KEY"], "dsh 离线未保留凭据"
            )
        else:
            H._assert(
                env.get("DSH_SESSION_ID") == "host-session-153f",
                f"{harness} 离线不应清理宿主 DSH 变量",
            )
            H._assert(
                env.get("DEEPSEEK_API_KEY") == env_extra["DEEPSEEK_API_KEY"],
                f"{harness} 离线未继承凭据",
            )
        H._assert(
            env.get("SE_VERIFY_153_MARKER") == f"153f-offline-{harness}",
            f"{harness} 离线未继承标记",
        )

        summary.append(f"{harness}={label!r}")
        model_note = (
            f"model={coder_model} (role)" if harness == "claude" else "no --model (harness default)"
        )
        print(
            f"  offline {harness}: completed run_id={run_id} manifest.harness={label!r} "
            f"T1.1=DONE {model_note}; argv={' '.join(record['argv'][:6])}... cwd=worktree logs OK"
        )
    print("  offline runs: " + ", ".join(summary))


# --------------------------------------------------------------------------- #
# 2. live helpers
# --------------------------------------------------------------------------- #


def _lookup_deepseek_key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
                value, _ = winreg.QueryValueEx(handle, "DEEPSEEK_API_KEY")
            text = str(value or "").strip()
            return text or None
        except OSError:
            return None
    return None


def _resolve_live_bin(env_name: str, known: Path, command: str) -> Path | None:
    override = os.environ.get(env_name, "").strip()
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    if known.is_file():
        return known
    found = shutil.which(command)
    return Path(found) if found else None


def _raw_version(binary: Path) -> str:
    completed = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    return f"{completed.stdout or ''}\n{completed.stderr or ''}".strip()


def _envelope_from_result_json(logs: Path) -> dict[str, Any] | None:
    path = logs / "result.json"
    if not path.is_file():
        return None
    try:
        body = H.read_json(path)
    except (OSError, ValueError):
        return None
    if isinstance(body, dict):
        inner = body.get("envelope")
        if isinstance(inner, dict):
            return inner
        return body
    return None


def _result_envelope_ok(envelope: Any) -> bool:
    return isinstance(envelope, dict) and bool(
        {"files_modified", "evidence", "payload", "self_report"} & set(envelope)
    )


def _stdout_shape_ok(harness: str, logs: Path) -> bool:
    events = H.stdout_events(logs / "stdout.log")
    if not events:
        return False
    if harness == "pi":
        return any(
            event.get("type") in {"message_end", "turn_end", "agent_end"} for event in events
        )
    return any(event.get("type") == "final" for event in events)


def _only_run_dir(work: Path) -> Path | None:
    runs = work / "runs"
    if not runs.is_dir():
        return None
    dirs = sorted((item for item in runs.iterdir() if item.is_dir()), key=lambda p: p.name)
    return dirs[0] if len(dirs) == 1 else None


def _state_status(work: Path) -> str | None:
    run_dir = _only_run_dir(work)
    if run_dir is None or not (run_dir / "state.json").is_file():
        return None
    try:
        return str(H.read_json(run_dir / "state.json").get("status"))
    except (OSError, ValueError):
        return None


def _wait_for_cli_run(
    work: Path, idea: str, env_extra: dict[str, str], deadline_s: float
) -> tuple[int | None, str, str, str | None]:
    """Run ``python -m se run --idea`` and stop watching once the run is terminal.

    The CLI runs in resident mode (``wait_for_control=True``), so a coding failure
    leaves it polling for control after the run is already ``needs_human``.  We
    watch ``state.json`` and terminate the resident CLI at that boundary so the
    live acceptance fallback does not hang for the whole timeout.
    """
    proc = subprocess.Popen(
        [sys.executable, "-m", "se", "run", "--idea", idea],
        cwd=str(work),
        env=H.cli_env(env_extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    terminal: str | None = None
    started = time.monotonic()
    try:
        while True:
            if proc.poll() is not None:
                break
            status = _state_status(work)
            if status in {"completed", "failed"}:
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            if status in {"needs_human", "paused"}:
                terminal = status
                time.sleep(2.0)  # let the CLI finish persisting its terminal state
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                break
            if time.monotonic() - started > deadline_s:
                terminal = "timeout"
                proc.kill()
                break
            time.sleep(1.0)
        stdout, stderr = proc.communicate(timeout=30)
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        raise
    return proc.returncode, stdout or "", stderr or "", terminal


def _live_full_attempt(
    root: Path,
    harness: str,
    binary: Path,
    key: str,
    attempt: int,
    timeout_s: int,
) -> dict[str, Any]:
    """One real ``se run --idea`` attempt; returns details + ``success`` flag."""
    work = root / f"full_{harness}_try{attempt}"
    work.mkdir(parents=True)
    # B1: minimal config for pi too -> pi's own default model (no --model).
    args: list[str] = []
    H.write_harness_config(
        work,
        harness,
        binary,
        args,
        # One attempt per full-chain try; our outer loop owns retries. A resident
        # CLI on needs_human is stopped by the state watcher below.
        extra=f"[run]\nattempt_limit = 1\n\n[timeouts]\ncoding_s = {timeout_s}\n",
    )
    env_extra = {
        "DEEPSEEK_API_KEY": key,
        "SE_VERIFY_153_MARKER": f"153f-live-{harness}",
    }
    returncode, stdout, stderr, terminal = _wait_for_cli_run(
        work,
        f"153f live {harness} attempt {attempt}: build a minimal app",
        env_extra,
        timeout_s + 180,
    )
    run_dir = _only_run_dir(work)
    run_id = run_dir.name if run_dir is not None else ""
    details = [f"exit={returncode}", f"run_id={run_id or '<none>'}"]
    if terminal:
        details.append(f"watch_terminal={terminal!r}")
    result: dict[str, Any] = {
        "success": False,
        "work": work,
        "run_id": run_id,
        "returncode": returncode,
        "details": details,
        "reason": "",
    }
    if run_dir is None or not (run_dir / "state.json").is_file():
        result["reason"] = (
            f"CLI exit={returncode}, run_id={run_id or '<none>'}; "
            f"stderr tail={stderr.strip()[-500:]!r}; stdout tail={stdout.strip()[-200:]!r}"
        )
        return result
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)
    task = H.task_of(state, "T1.1")
    task_status = task.get("status") if task else None
    expected_label = LIVE_LABEL[harness]
    logs = H.log_dir_of(run_dir)
    details += [
        f"state.status={state.get('status')!r}",
        f"T1.1={task_status!r}",
        f"manifest.versions.harness={manifest.get('versions', {}).get('harness')!r}",
        f"run_started.harness={events[0].get('harness') if events else None!r}",
        f"logs={logs}",
    ]
    problems: list[str] = []
    if returncode != 0:
        problems.append(f"CLI exit={returncode} != 0")
    if state.get("status") != "completed":
        problems.append(f"state.status={state.get('status')!r} != 'completed'")
    if task_status != "DONE":
        problems.append(f"T1.1={task_status!r} != 'DONE'")
    if manifest.get("versions", {}).get("harness") != expected_label:
        problems.append(
            f"manifest.versions.harness={manifest.get('versions', {}).get('harness')!r} != {expected_label!r}"
        )
    if not events or events[0].get("harness") != expected_label:
        problems.append("run_started.harness 不等于期望版本标签")
    if not logs.is_dir():
        problems.append(f"缺 logs 目录 {logs}")
    else:
        for name in ("input.json", "stdout.log", "stderr.log", "result.json"):
            if not (logs / name).is_file():
                problems.append(f"缺 logs/<ticket>/{name}")
        if (
            logs.is_dir()
            and (logs / "stdout.log").is_file()
            and not _stdout_shape_ok(harness, logs)
        ):
            problems.append(f"stdout.log 不是 {harness} 的 JSON 事件流")
        if harness == "pi" and not (logs / "pi-session").is_dir():
            problems.append("缺 logs/<ticket>/pi-session/")
        envelope = _envelope_from_result_json(logs)
        if not _result_envelope_ok(envelope):
            problems.append("result.json 信封不可解析")
        else:
            details.append(f"result.self_report={str(envelope.get('self_report'))[:120]!r}")
    ticket = next(
        (item for item in state.get("tickets", []) if item.get("id") == H.TICKET_ID), None
    )
    if ticket is None:
        problems.append("state.tickets 缺 T1.1 票")
    else:
        worktree = work / ".se" / "worktrees" / run_id / H.TICKET_ID
        details.append(f"ticket.worktree={ticket.get('worktree')!r}")
        if Path(str(ticket.get("worktree", ""))).resolve() != worktree.resolve():
            problems.append("票 worktree 不在 .se/worktrees/<run-id>/T1.1-a1-N_code")
        details.append(f"project/src/app.py={(run_dir / 'project' / 'src' / 'app.py').is_file()}")
        if not (run_dir / "project" / "src" / "app.py").is_file():
            problems.append("cwd 生效证据缺失：run project/src/app.py 不存在")
    details.append(f"stdout.tail={stdout.strip()[-200:]!r}")
    details.append(f"stderr.tail={stderr.strip()[-200:]!r}")
    if problems:
        result["reason"] = "; ".join(problems)
        return result
    result["success"] = True
    return result


def _live_fallback(
    root: Path,
    harness: str,
    binary: Path,
    key: str,
    timeout_s: int,
) -> dict[str, Any]:
    """Adapter-level real coding ticket (the acceptance fallback)."""
    base = root / f"fallback_{harness}"
    worktree = base / "worktree"
    worktree.mkdir(parents=True)
    run_dir = base / "run"

    t = H.ticket(
        id=H.TICKET_ID,
        worktree=str(worktree),
        allowed_files=["src/app.py"],
        anchors={"design_section": "1", "test_cases": ["TC-01"]},
        instruction=(
            "Create the file src/app.py in the current working directory (cwd) with exactly "
            "this content: print('ok') followed by a newline. Do not change any other file. "
            "Then write a unified output envelope JSON object to the result_path shown in the "
            "prompt above: it must carry the keys files_modified, evidence, payload and "
            "self_report (files_modified: [{'path': 'src/app.py', 'change': 'created'}], "
            "evidence: [{'type': 'artifact', 'ref': 'src/app.py', 'summary': 'created'}], "
            "payload: {}, self_report: 'created src/app.py')."
        ),
        acceptance_criteria=[
            "src/app.py exists in the ticket worktree",
            "result.json holds the envelope",
        ],
    )
    # B1 minimal path: no operator --model and no role model -> harness default.
    coder = load_roles()["coder"]
    executor = CliAgentExecutor(
        str(binary),
        timeout_s=timeout_s,
        capabilities=coder.capabilities,
    )

    try:
        outcome = executor.with_cwd(worktree).run(t, run_dir)
    except Exception as error:  # noqa: BLE001 - record live failure reason, caller asserts
        return {"success": False, "reason": f"executor.run raised {type(error).__name__}: {error}"}

    details = [
        f"exit={outcome.get('returncode')}",
        f"timed_out={outcome.get('timed_out', False)}",
        f"worktree={worktree}",
        f"run_dir={run_dir}",
    ]
    logs = H.log_dir_of(run_dir)
    problems: list[str] = []
    if outcome.get("returncode") != 0:
        problems.append(f"returncode={outcome.get('returncode')!r} != 0")
    if outcome.get("timed_out"):
        problems.append("executor timed out")
    envelope = outcome.get("result")
    if not _result_envelope_ok(envelope):
        envelope = _envelope_from_result_json(logs)
    if not _result_envelope_ok(envelope):
        problems.append("result 信封不可解析（outcome 与 result.json 均无）")
    else:
        details.append(f"result.self_report={str(envelope.get('self_report'))[:120]!r}")
    app = worktree / "src" / "app.py"
    details.append(f"worktree/src/app.py={app.is_file()}")
    if not app.is_file():
        problems.append("文件未写入指定 worktree：worktree/src/app.py 不存在")
    elif "ok" not in app.read_text(encoding="utf-8", errors="replace"):
        problems.append("worktree/src/app.py 内容不含 ok")
    for name in ("input.json", "stdout.log", "stderr.log"):
        if not (logs / name).is_file():
            problems.append(f"缺 logs/<ticket>/{name}")
    if (logs / "stdout.log").is_file() and not _stdout_shape_ok(harness, logs):
        problems.append(f"stdout.log 不是 {harness} 的 JSON 事件流")
    if harness == "pi" and not (logs / "pi-session").is_dir():
        problems.append("缺 logs/<ticket>/pi-session/")
    if not (logs / "result.json").is_file():
        problems.append("缺 logs/<ticket>/result.json")
    details.append(f"logs={logs}")
    stdout_path = logs / "stdout.log"
    stderr_path = logs / "stderr.log"
    details.append(f"stdout.bytes={stdout_path.stat().st_size if stdout_path.is_file() else 0}")
    stderr_tail = (
        stderr_path.read_text(encoding="utf-8", errors="replace")[-200:]
        if stderr_path.is_file()
        else ""
    )
    details.append(f"stderr.tail={stderr_tail!r}")
    if problems:
        return {"success": False, "reason": "; ".join(problems), "details": details}
    return {"success": True, "details": details, "worktree": worktree, "run_dir": run_dir}


# --------------------------------------------------------------------------- #
# 3. live acceptance
# --------------------------------------------------------------------------- #


def _check_live(root: Path) -> None:
    key = _lookup_deepseek_key()
    H._assert(
        key is not None,
        "live 验收需要 DEEPSEEK_API_KEY（环境变量或 Windows 用户级环境变量）；"
        "请先设置后重跑：uv run python tools/verify/ticket_153f.py --live",
    )
    dsh_bin = _resolve_live_bin("SE_LIVE_DSH_BIN", KNOWN_DSH_BIN, "dsh")
    pi_bin = _resolve_live_bin("SE_LIVE_PI_BIN", KNOWN_PI_BIN, "pi")
    H._assert(
        dsh_bin is not None,
        f"找不到真实 DSH：{KNOWN_DSH_BIN}（可用 SE_LIVE_DSH_BIN 指定）",
    )
    H._assert(pi_bin is not None, f"找不到真实 pi：{KNOWN_PI_BIN}（可用 SE_LIVE_PI_BIN 指定）")
    timeout_s = max(60, int(os.environ.get("SE_LIVE_TIMEOUT_S", "600")))
    retries = max(0, int(os.environ.get("SE_LIVE_RETRIES", "1")))
    print(f"  live root (kept for evidence): {root}")
    print(f"  live binaries: dsh={dsh_bin} pi={pi_bin}; timeout_s={timeout_s}; retries={retries}")

    for harness, binary in (("dsh", dsh_bin), ("pi", pi_bin)):
        version_text = _raw_version(binary)
        H._assert(
            LIVE_VERSION_TOKEN[harness] in version_text,
            f"真实 {harness} 版本不是基线 {LIVE_VERSION_TOKEN[harness]!r}：{version_text!r}",
        )
        print(f"  live {harness}: {binary} --version -> {version_text.splitlines()[0]!r}")

    for harness, binary in (("dsh", dsh_bin), ("pi", pi_bin)):
        outcome: dict[str, Any] | None = None
        full_ok = False
        for attempt in range(1, retries + 2):
            outcome = _live_full_attempt(root, harness, binary, key, attempt, timeout_s)
            print(
                f"  live {harness} full-chain attempt {attempt}: "
                + ", ".join(outcome.get("details", []))
            )
            if outcome["success"]:
                full_ok = True
                break
            print(f"  live {harness} full-chain attempt {attempt} FAILED: {outcome['reason']}")
        if full_ok:
            print(
                f"  live {harness}: ① 一条命令 exit=0 且 completed；② cwd/worktree+project/src/app.py 已生效；"
                f"③ 退出码 0 + result.json 信封；④ 日志落 logs/<ticket>/（含 pi-session 若 pi）"
            )
            continue
        print(
            f"  live {harness}: full-chain 在 {retries + 1} 次尝试后未 completed（真实模型随机性），"
            "按 153f acceptance 改用适配器级真实编码票验收"
        )
        fallback = _live_fallback(root, harness, binary, key, timeout_s)
        H._assert(
            fallback["success"],
            f"live {harness} 适配器级验收失败：{fallback.get('reason')}；details={fallback.get('details')}",
        )
        print(f"  live {harness} adapter-level: " + ", ".join(fallback.get("details", [])))
        print(
            f"  live {harness}: ① 非交互一条命令退出 0；② cwd 生效（worktree/src/app.py 已写）；"
            "③ 退出码 0 + 结果信封可解析；④ 日志落 logs/<ticket>/"
        )
    print(
        "OK 153f live real dsh=0.3.0-rc.3 + pi=1.8.0 acceptance evidence recorded above "
        "(full-chain or adapter-level fallback with reason)"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    live = _live_enabled()
    print(
        "#153f verify: offline three-adapter e2e"
        + (
            " + LIVE real DSH/pi acceptance (SE_LIVE_HARNESS)"
            if live
            else " (use --live for real harnesses)"
        )
    )
    with tempfile.TemporaryDirectory(prefix="se-verify-153f-offline-") as raw:
        _check_offline(Path(raw))
    if live:
        live_root = Path(tempfile.mkdtemp(prefix="se-verify-153f-live-"))
        _check_live(live_root)
    print(
        "OK 153f offline: fake claude (legacy no --version -> 'claude'; injects coder.model), "
        "fake pi minimal (no --model -> 'pi 1.8.0'), fake dsh (6 session/permission env vars "
        "scrubbed -> 'dsh 0.3.0-rc.3'); all completed T1.1 DONE with argv/cwd/logs/versions asserted"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
