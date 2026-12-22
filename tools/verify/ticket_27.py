#!/usr/bin/env python3
"""#27 验收：``Role.model.cli`` 接线到 ``--model``，并剥离宿主模型环境变量。

本脚本由建票方编写（D-098），实现方只读。全程离线：本地假 OpenAI 兼容
服务提供七份规划文档，注册为 ``claude`` 的脚本化假 harness 接收 stdin 后
写回信封并退出 0；不调用任何真实 API。

断言（与 BACKLOG #27 acceptance 一一对应）：

- (a) 假 claude 收到的 argv 含 ``--model <期望值>``（期望值在运行时从
  ``roles/coder/role.yaml`` 的 ``model.cli`` 读取，且必须是非空字符串）；
- (b) 父进程显式注入 ``ANTHROPIC_DEFAULT_HAIKU_MODEL`` /
  ``ANTHROPIC_DEFAULT_OPUS_MODEL`` / ``ANTHROPIC_DEFAULT_SONNET_MODEL``
  三个污染变量后，子进程 ``os.environ`` 里都不存在；
- 环境捕获本身有效：父进程注入的 ``SE_VERIFY_ENV_MARKER`` 必须出现在
  假 claude 记录的环境里，避免“没记录到环境”造成假通过。

未修改的 ``main`` 不读 ``Role.model``，也不剥环境，因此本脚本必须以
``AssertionError`` 失败。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （同一批复用其假 provider；不触发网络）

REPO = Path(__file__).resolve().parents[2]
POLLUTED = (
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
)
ENV_MARKER = "SE_VERIFY_ENV_MARKER"
ENV_MARKER_VALUE = "ticket_27"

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
    "self_report": "scripted fake claude (ticket_27)",
}
if result_path:
    Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
sys.stdout.buffer.write(
    json.dumps(
        {"argv": sys.argv[1:], "env": dict(os.environ), "permission_denials": [], "envelope": envelope},
        ensure_ascii=False,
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
    # 模拟宿主 Claude Code 的污染：子进程必须看不到这三个变量。
    for name in POLLUTED:
        env[name] = "deepseek-v4.1-flash"
    env[ENV_MARKER] = ENV_MARKER_VALUE
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "27：角色模型接线"],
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


def _role_model() -> Any:
    data = yaml.safe_load((REPO / "roles" / "coder" / "role.yaml").read_text(encoding="utf-8-sig"))
    model = data.get("model") if isinstance(data, dict) else None
    return model.get("cli") if isinstance(model, dict) else None


def _model_value(argv: list[str]) -> str | None:
    for index, token in enumerate(argv):
        if token == "--model":
            return argv[index + 1] if index + 1 < len(argv) else None
        if token.startswith("--model="):
            return token.split("=", 1)[1]
    return None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    expected_model = _role_model()
    _assert(
        isinstance(expected_model, str) and bool(expected_model.strip()),
        f"roles/coder/role.yaml 的 model.cli 必须是非空字符串，实际 {expected_model!r}",
    )

    ticket_15e.REQUESTS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_15e.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-27-") as raw_tmp:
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
                "#27 未实现/未触发：假 claude 一次都没有被调用；"
                f"run_id={run_id}，退出码 {proc.returncode}，"
                f"stderr 末尾：{proc.stderr.strip()[-400:]}",
            )

            for number, record in enumerate(records, start=1):
                argv = record.get("argv") or []
                value = _model_value(argv)
                _assert(
                    value == expected_model,
                    f"#27 未实现：第 {number} 次假 claude argv 的 --model 是 {value!r}，"
                    f"期望 {expected_model!r}；完整 argv：{argv}",
                )
                child_env = record.get("env") or {}
                _assert(
                    child_env.get(ENV_MARKER) == ENV_MARKER_VALUE,
                    f"环境捕获失效：子进程 env 里没有 {ENV_MARKER}={ENV_MARKER_VALUE!r}",
                )
                leaked = [name for name in POLLUTED if name in child_env]
                leaked_detail = f"；{leaked[0]}={child_env.get(leaked[0])!r}" if leaked else ""
                _assert(
                    not leaked,
                    f"#27 未实现：子进程 env 仍含宿主模型变量 {leaked}{leaked_detail}",
                )

            print(
                f"OK #27 calls={len(records)} model={expected_model} "
                f"env_clean={','.join(POLLUTED)} run_id={run_id}"
            )
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
