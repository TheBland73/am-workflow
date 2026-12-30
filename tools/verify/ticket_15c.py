#!/usr/bin/env python3
"""#15c 验收（#28 修复版）：``se.run`` 注入 CLI executor，让编码阶段真的跑。

#15c 原先的假 provider 按 Anthropic ``messages`` 协议应答；#23 之后规划入口改为
OpenAI 兼容协议，旧脚本在 main 上会因请求格式变化提前失败。本脚本复用
``ticket_15e.Handler`` 的离线 OpenAI 兼容假服务，经公开入口
``uv run --project <repo> se run`` 跑一次完整 run：

- 本机假 provider 应答规划文档（不联网、不调真实 API）；
- 临时 ``se.toml`` 的 ``[model]`` 指向假 provider，``[harness]`` 把
  ``claude_bin`` 指向临时目录里的假 CLI、``claude_args = []``（覆盖空参数路径）；
- 假 CLI 读 ``input.json``、写 ``result.json``、写出 ``src/app.py``。

断言保持 #15c 原验收四项：
(a) ``state.json.tasks`` 含 T1.1 且 attempts 非空；
(b) ``logs/T1.1-a1-*/`` 下有 input.json 与 stdout.log；
(c) ``len(graph.json.tasks) == len(state.json.tasks)``；
(d) ``artifacts/changelog.ndjson`` 至少一行。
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

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

FAKE_CLI = r"""
import json
import os
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
exit_code = int(os.environ.get("FAKE_CLI_EXIT", "0"))
print(f"fake-cli ticket={request['ticket_data']['id']} cwd={Path.cwd()}", flush=True)
if exit_code != 0:
    raise SystemExit(exit_code)
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "15c fake CLI",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""


def _write_fake_cli(work: Path) -> Path:
    script = work / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    python = Path(sys.executable)
    if sys.platform == "win32":
        wrapper = work / "fake-claude.cmd"
        wrapper.write_text(
            f'@echo off\n"{python}" "{script}" %*\nexit /b %ERRORLEVEL%\n',
            encoding="utf-8",
        )
    else:
        wrapper = work / "fake-claude.sh"
        wrapper.write_text(f'#!/bin/sh\nexec "{python}" "{script}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
    return wrapper


def _write_config(work: Path, *, base_url: str, wrapper: Path) -> Path:
    config = work / "se.toml"
    config.write_text(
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
                f"claude_bin = {json.dumps(str(wrapper))}",
                "claude_args = []",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    assert UV is not None, "找不到 uv，无法启动 se run"
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_15e.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-15c-") as tmp:
            work = Path(tmp)
            wrapper = _write_fake_cli(work)
            _write_config(work, base_url=base, wrapper=wrapper)
            env = os.environ.copy()
            env["SE_PROVIDER"] = "1"
            env["SE_MODEL_PROVIDER"] = "openai"
            env["SE_FAKE_KEY"] = "offline-test-key"
            env["FAKE_CLI_EXIT"] = "0"
            for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(stale, None)
            proc = subprocess.run(
                [
                    UV,
                    "run",
                    "--project",
                    str(REPO),
                    "se",
                    "run",
                    "--idea",
                    "15c：编码阶段真的跑",
                ],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
            if proc.returncode != 0:
                print(f"se run 退出码 {proc.returncode}", file=sys.stderr)
                print(f"STDOUT:\n{proc.stdout}", file=sys.stderr)
                print(f"STDERR:\n{proc.stderr}", file=sys.stderr)
                raise AssertionError(f"se run 退出码 {proc.returncode}")

            lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            assert lines, f"se run 没有输出 run-id：{proc.stdout!r}"
            run_id = lines[-1]
            run_dir = work / "runs" / run_id
            assert run_dir.is_dir(), f"run 目录不存在：{run_dir}"

            state = _json(run_dir / "state.json")
            graph = _json(run_dir / "graph.json")

            # 依据 acceptance (c)：graph.json 与 state.json 的任务数量必须相等。
            assert len(graph["tasks"]) == len(state["tasks"]), (
                f"(c) graph {len(graph['tasks'])} != state {len(state['tasks'])}"
            )

            # 依据 acceptance (a)：state.tasks 含 T1.1 且 attempts 非空。
            task = next((item for item in state["tasks"] if item["id"] == "T1.1"), None)
            assert task is not None, "(a) state.json.tasks 缺少 T1.1"
            assert task["attempts"], "(a) T1.1.attempts 为空"

            # 依据 acceptance (b)：logs/T1.1-a1-*/ 下有 input.json 与 stdout.log。
            log_dirs = sorted((run_dir / "logs").glob("T1.1-a1-*"))
            assert log_dirs, "(b) logs/T1.1-a1-*/ 不存在"
            log_dir = log_dirs[0]
            assert (log_dir / "input.json").is_file(), f"(b) 缺少 {log_dir / 'input.json'}"
            assert (log_dir / "stdout.log").is_file(), f"(b) 缺少 {log_dir / 'stdout.log'}"

            # 依据 acceptance (d)：artifacts/changelog.ndjson 至少一行。
            changelog = run_dir / "artifacts" / "changelog.ndjson"
            changelog_lines = (
                [
                    line
                    for line in changelog.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if changelog.is_file()
                else []
            )
            assert changelog_lines, "(d) artifacts/changelog.ndjson 没有一行"

            print(
                "OK",
                run_id,
                f"state_tasks={len(state['tasks'])}",
                f"graph_tasks={len(graph['tasks'])}",
                f"log_dir={log_dir.name}",
                f"changelog_lines={len(changelog_lines)}",
                f"provider_doc_requests={len(ticket_15e.REQUESTS)}",
                f"provider_discussion_requests={len(ticket_15e.DISCUSSION_REQUESTS)}",
            )
            return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
