#!/usr/bin/env python3
"""#26 验收：se.run 真实入口下 claude argv 同时含 ``--allowedTools`` 与权限模式参数。

本脚本由建票方编写（D-098），实现方只读。全程离线：复用 ticket_15e 的本地假
OpenAI 兼容 provider 提供七份规划文档，经真实 ``uv run --project <repo> se run``
入口驱动脚本化假 claude（注册 harness 名为 claude），不调用任何真实 API。

断言（与 BACKLOG #26 acceptance 一一对应）：

- (a) 先 ``claude --help`` 现场核实真实参数；
- (b) se.run 真实入口把 coder 角色 capabilities 传下去并映射到
  ``--allowedTools``，其值同时含 Write 与 Edit；
- (c) 假 claude argv 同时带权限模式：``--permission-mode`` 的值属于真实
  claude choices（acceptEdits/auto/bypassPermissions/manual/dontAsk/plan），
  或带 skip 权限旗标（--dangerously-skip-permissions /
  --allow-dangerously-skip-permissions）；
- (d) 假 claude 回执里的 permission_denials 为空。

未修改的 main 上 ``_harness_executor`` 不向 CliAgentExecutor 传 capabilities，
se.run 下假 claude 的 argv 既没有 ``--allowedTools`` 也没有权限模式参数，因此
本脚本必须以 ``AssertionError`` 失败。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （同一批复用其假 provider；不触发网络）

REPO = Path(__file__).resolve().parents[2]
MODE_FLAG = "--permission-mode"
SKIP_FLAGS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")
PERMISSION_MODES = frozenset(
    {"acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"}
)
TOOL_FLAGS = ("--allowedTools", "--allowed-tools")

FAKE_CLAUDE = r"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _package():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    if raw.strip():
        _, _, body = raw.partition("\n")
        return json.loads(body)
    return json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))


package = _package()
result_path = package.get("result_path")
record = {"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd()}
with (HERE / "record.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(record, ensure_ascii=False) + "\n")

Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "scripted fake claude (ticket_26)",
}
if result_path:
    Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
sys.stdout.buffer.write(
    (
        json.dumps(
            {
                "argv": sys.argv[1:],
                "permission_denials": [],
                "envelope": envelope,
            },
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")
)
raise SystemExit(0)
"""


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _write_fake_claude(tmp: Path) -> Path:
    script = tmp / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    if os.name == "nt":
        fake = tmp / "claude.cmd"
        fake.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8",
        )
    else:
        fake = tmp / "claude"
        fake.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
            encoding="utf-8",
        )
        fake.chmod(0o755)
    return fake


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


def _run_se(work: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(stale, None)
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "26：claude 权限模式"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def _run_id(proc: subprocess.CompletedProcess[str]) -> str | None:
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _help_text() -> str:
    binary = shutil.which("claude")
    _assert(binary is not None, "PATH 上找不到真实 claude，无法核实 --help 参数")
    argv = ["cmd", "/c", str(binary), "--help"] if os.name == "nt" else [str(binary), "--help"]
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    text = f"{proc.stdout}\n{proc.stderr}"
    _assert(proc.returncode == 0, f"claude --help 失败（退出码 {proc.returncode}）：{text[-300:]}")
    return text


def _tool_values(argv: list[str]) -> list[str]:
    values: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in TOOL_FLAGS:
            if index + 1 < len(argv):
                values.append(argv[index + 1])
                index += 1
        else:
            for flag in TOOL_FLAGS:
                if token.startswith(flag + "="):
                    values.append(token.split("=", 1)[1])
                    break
        index += 1
    return values


def _tool_flag(argv: list[str]) -> str | None:
    for token in argv:
        if token in TOOL_FLAGS:
            return token
        for flag in TOOL_FLAGS:
            if token.startswith(flag + "="):
                return flag
    return None


def _permission_flag(argv: list[str]) -> tuple[str, str | None] | None:
    for token in argv:
        if token in SKIP_FLAGS:
            return token, None
    for index, token in enumerate(argv):
        if token == MODE_FLAG:
            _assert(index + 1 < len(argv), f"{MODE_FLAG} 后面缺少 mode：{argv}")
            return MODE_FLAG, argv[index + 1]
        if token.startswith(MODE_FLAG + "="):
            return MODE_FLAG, token.split("=", 1)[1]
    return None


def _receipts(run_dir: Path) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    logs = sorted((run_dir / "logs").glob("*/stdout.log"))
    for path in logs:
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("{"):
                continue
            try:
                parsed: Any = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and "permission_denials" in parsed:
                replies.append(parsed)
    return replies


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    help_text = _help_text()
    _assert(
        any(flag in help_text for flag in TOOL_FLAGS),
        f"真实 claude --help 里没有工具允许参数 {TOOL_FLAGS}",
    )
    _assert(
        MODE_FLAG in help_text or any(flag in help_text for flag in SKIP_FLAGS),
        f"真实 claude --help 里没有权限模式参数（{MODE_FLAG} 或 {SKIP_FLAGS}）",
    )

    ticket_15e.REQUESTS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_15e.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-26-") as raw_tmp:
            work = Path(raw_tmp)
            fake = _write_fake_claude(work)
            _write_config(work, base_url=base_url, claude_bin=fake)
            proc = _run_se(work)
            run_id = _run_id(proc)
            _assert(
                run_id is not None,
                f"se run 没有打印 run-id；退出码 {proc.returncode}；"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}",
            )

            record_path = work / "record.ndjson"
            records = (
                [
                    json.loads(line)
                    for line in record_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if record_path.is_file()
                else []
            )
            _assert(
                bool(records),
                "#26 未实现/未触发：se.run 下假 claude 一次都没有被调用；"
                f"run_id={run_id}，退出码 {proc.returncode}，"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}",
            )

            last_tool_flag: str | None = None
            last_permission: tuple[str, str | None] | None = None
            for number, record in enumerate(records, start=1):
                argv = record.get("argv") or []
                tool_flag = _tool_flag(argv)
                tool_values = _tool_values(argv)
                tools: set[str] = set()
                for value in tool_values:
                    tools.update(part for part in value.replace(",", " ").split() if part)
                _assert(
                    tool_flag is not None and {"Write", "Edit"} <= tools,
                    "#26 未实现：se.run 真实入口下第 "
                    f"{number} 次假 claude argv 未把 coder 角色 capabilities 映射到 "
                    f"--allowedTools（值需含 Write,Edit）；工具参数值：{tool_values!r}；"
                    f"完整 argv：{argv}",
                )
                permission = _permission_flag(argv)
                _assert(
                    permission is not None,
                    "#26 未实现：se.run 真实入口下第 "
                    f"{number} 次假 claude argv 只有 --allowedTools，没有权限模式参数"
                    f"（{MODE_FLAG} 或 {SKIP_FLAGS}）：{argv}",
                )
                flag, value = permission
                if value is not None:
                    _assert(
                        value in PERMISSION_MODES,
                        f"{MODE_FLAG} 的值 {value!r} 不在真实 claude 的 choices 里："
                        f"{sorted(PERMISSION_MODES)}",
                    )
                _assert(flag in help_text, f"argv 使用的权限参数 {flag!r} 不在 claude --help 中")
                last_tool_flag = tool_flag
                last_permission = permission

            run_dir = work / "runs" / str(run_id)
            receipts = _receipts(run_dir)
            _assert(
                bool(receipts),
                f"假 claude 的 stdout 日志里没有含 permission_denials 的回执 JSON：{run_dir}",
            )
            for receipt in receipts:
                _assert(
                    not receipt.get("permission_denials"),
                    "假 claude 回执出现非空 permission_denials："
                    f"{receipt.get('permission_denials')!r}",
                )

            flag, value = last_permission or (MODE_FLAG, None)
            print(
                f"OK #26 calls={len(records)} tool_flag={last_tool_flag} "
                f"permission={flag}{' ' + value if value else ''} "
                f"denials=0 run_id={run_id}"
            )
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
