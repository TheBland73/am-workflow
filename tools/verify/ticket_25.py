#!/usr/bin/env python3
"""#25 验收：``runs/<run-id>/project/`` 的初始提交必须非空。

本脚本由建票方编写（D-098），实现方只读。全程离线：本地假 OpenAI 兼容
服务提供七份规划文档，脚本化假 ``claude`` 接收 stdin 后写回信封并退出 0；
不调用任何真实 API。

断言（与 BACKLOG #25 acceptance 一一对应）：

- ``runs/<run-id>/project/`` 是一个 git 仓库；
- ``git -C <project> rev-parse HEAD^{tree}`` **不等于**空树
  ``4b825dc642cb6eb9a060e54bf8d69288fbee4904``；
- 该提交至少包含一个文件（README.md 即可）。

未修改的 ``main`` 上，``CliGit.ensure_repo()`` 用 ``git commit --allow-empty``
建初始提交，因此 HEAD tree 正是空树，本脚本必须以 ``AssertionError`` 失败。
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （同一批复用其假 provider；不触发网络）

REPO = Path(__file__).resolve().parents[2]
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

#: 脚本化假 claude：记录 argv / env，写回统一信封，并在 cwd 里创建
#: ``src/app.py`` 供 probe 命令检查。stdin 是注册 harness 的 prompt，
#: 首行之后是 input package JSON；显式 argv 时退回读 ``sys.argv[-1]``。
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
    "self_report": "scripted fake claude (ticket_25)",
}
if result_path:
    Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
sys.stdout.buffer.write(
    json.dumps(
        {"argv": sys.argv[1:], "permission_denials": [], "envelope": envelope},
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
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "25：被试项目脚手架"],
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


def _git(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    ticket_15e.REQUESTS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ticket_15e.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-25-") as raw_tmp:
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
            project = work / "runs" / str(run_id) / "project"
            _assert(project.is_dir(), f"run 的 project 目录不存在：{project}")

            head = _git(project, "rev-parse", "HEAD")
            _assert(
                head.returncode == 0,
                "#25 未实现：project 仓库没有初始提交（git rev-parse HEAD 失败）："
                f"{head.stderr.strip()[-300:]}",
            )
            tree = _git(project, "rev-parse", "HEAD^{tree}")
            _assert(
                tree.returncode == 0,
                f"git rev-parse HEAD^{{tree}} 失败：{tree.stderr.strip()[-300:]}",
            )
            actual_tree = tree.stdout.strip()
            _assert(
                actual_tree != EMPTY_TREE,
                "#25 未实现：project 的初始提交仍是空树 "
                f"{EMPTY_TREE}（HEAD={head.stdout.strip()}）。"
                "需要一个包含 README.md 等文件的初始提交。",
            )

            files = _git(project, "ls-tree", "-r", "--name-only", "HEAD")
            _assert(
                files.returncode == 0,
                f"git ls-tree 失败：{files.stderr.strip()[-300:]}",
            )
            names = [line for line in files.stdout.splitlines() if line.strip()]
            _assert(
                bool(names),
                f"#25 未实现：初始提交 {head.stdout.strip()} 没有任何文件（tree={actual_tree}）",
            )
            print(f"OK #25 project_tree={actual_tree} files={','.join(names)} run_id={run_id}")
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
