"""``AM_SINGLE_INSTANCE`` 端到端：真实 ``tools/am.mjs`` 启动器进程撞活锁 / 关掉开关。

``test_instance_lock.py``（转调 node 套件）只验锁文件原语；灰度矩阵 S19 一直把
启动器开关标成「不覆盖（启动器进程语义）」。这里补上这一层：把真实启动器与
``instance_lock.mjs`` 拷进临时项目根，用 ``node tools/am.mjs start --dev`` 起子进程，
``AM_RUNS_DIR`` 把单实例锁指到临时目录。

- 默认 ``AM_SINGLE_INSTANCE=1``：``instance.lock`` 里的 pid 还活着时，第二次
  ``am start`` 打印已有 pid/端口并退出 ``1``，不会写 run.json、也不会去拉服务。
- ``AM_SINGLE_INSTANCE=0``：同一把锁被忽略，``logs/run.json`` 记的就绪实例直接复用，
  退出 ``0``（旧的「重复 start 幂等」行为）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node 不在 PATH")


class _ReadyHandler(BaseHTTPRequestHandler):
    """最小就绪面：``/api/health`` 200，首页带 ``<div id="root">``。"""

    def do_GET(self) -> None:
        body = (
            b'{"status":"ok"}'
            if self.path == "/api/health"
            else b'<!doctype html><html><body><div id="root"></div></body></html>'
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args, **kwargs) -> None:
        """测试里不需要访问日志。"""


@contextmanager
def _ready_server() -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ReadyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def launcher_project(tmp_path: Path) -> Path:
    """临时项目根：只有真实的 am.mjs / instance_lock.mjs，ROOT 随之指向临时目录。"""
    project = tmp_path / "project"
    tools = project / "tools"
    tools.mkdir(parents=True)
    for name in ("am.mjs", "instance_lock.mjs"):
        shutil.copy2(ROOT / "tools" / name, tools / name)
    (project / "logs").mkdir()
    return project


def _write_lock(project: Path, port: int) -> None:
    runs = project / "runs"
    runs.mkdir(exist_ok=True)
    (runs / "instance.lock").write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "port": port,
                "started_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )


def _write_ready_run(project: Path, port: int) -> None:
    (project / "logs" / "run.json").write_text(
        json.dumps(
            {
                "mode": "dev",
                "ports": {"public": port, "api": port, "web": port},
                "pids": {"gateway": 0, "api": 0, "web": 0, "supervisor": 0},
                "url": f"http://127.0.0.1:{port}",
                "ready": True,
                "phase": "ready",
                "startedAt": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )


def _run_start(project: Path, single_instance: str | None) -> subprocess.CompletedProcess[str]:
    """真实启动器进程：``node tools/am.mjs start --dev --no-browser``。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith("AM_")}
    env["AM_RUNS_DIR"] = str(project / "runs")
    env["PYTHONIOENCODING"] = "utf-8"
    if single_instance is not None:
        env["AM_SINGLE_INSTANCE"] = single_instance
    return subprocess.run(
        [NODE, str(project / "tools" / "am.mjs"), "start", "--dev", "--no-browser"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )


def test_default_blocks_second_start_and_prints_holder(launcher_project: Path) -> None:
    """``AM_SINGLE_INSTANCE=1``（默认）：活锁挡住第二次 start，退出 1。"""
    holder_port = 18099
    _write_lock(launcher_project, holder_port)

    done = _run_start(launcher_project, None)

    output = (done.stdout or "") + (done.stderr or "")
    assert done.returncode == 1, output
    assert "已有实例在运行" in output
    assert f"pid {os.getpid()}" in output
    assert f"127.0.0.1:{holder_port}" in output
    # 被锁挡住时不能继续拉起服务或写就绪契约。
    assert not (launcher_project / "logs" / "run.json").exists()


def test_switch_off_reuses_ready_instance(launcher_project: Path) -> None:
    """``AM_SINGLE_INSTANCE=0``：忽略活锁，复用 run.json 里已就绪的实例，退出 0。"""
    with _ready_server() as port:
        _write_lock(launcher_project, port)
        _write_ready_run(launcher_project, port)

        done = _run_start(launcher_project, "0")

    output = (done.stdout or "") + (done.stderr or "")
    assert done.returncode == 0, output
    assert "已经在运行" in output
    assert "已有实例在运行" not in output
