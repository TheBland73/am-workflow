"""``AM_PORT_RANDOM`` 端到端：真实 ``tools/am.mjs`` 启动器进程选端口。

灰度矩阵 S19 一直把这个开关标成「不覆盖（启动器进程语义）」：``pickPort`` 只存在于
启动器脚本里，后端用例拿不到，``instance_lock.test.mjs`` 也只验锁文件。这里补上这一层：
把真实启动器与 ``instance_lock.mjs`` 拷进临时项目根，用 ``node tools/am.mjs start --prod``
起子进程。临时项目没有前端产物，启动器会在选定端口、写下发 run.json 之后停在
「缺前端依赖」——端口决策已经发生，正是要断言的语义。

- ``AM_PORT_RANDOM=1``：对外端口与内部 API 端口都在 49152–65535 私有段随机，互不相同；
- ``AM_PORT_RANDOM=0``：仍首选 ``AM_PORT``（内部 API 为它 +10000）；
- 两种情况下 banner 里的地址 host 都是 ``127.0.0.1``（随机化只改端口号）。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

PRIVATE_PORT_MIN = 49152
PRIVATE_PORT_MAX = 65535

pytestmark = pytest.mark.skipif(NODE is None, reason="node 不在 PATH")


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


def _free_preferred_pair() -> int:
    """找一个 p：``p`` 与内部 API 用的 ``p + 10000`` 都能在 127.0.0.1 绑定。"""
    for base in range(20000, 50001):
        with socket.socket() as public, socket.socket() as api:
            try:
                public.bind(("127.0.0.1", base))
                api.bind(("127.0.0.1", base + 10000))
            except OSError:
                continue
            return base
    pytest.skip("找不到可用的首选端口对")


def _run_start(project: Path, extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """真实启动器进程：``node tools/am.mjs start --prod --no-browser``。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith("AM_")}
    env["AM_RUNS_DIR"] = str(project / "runs")
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra_env)
    return subprocess.run(
        [NODE, str(project / "tools" / "am.mjs"), "start", "--prod", "--no-browser"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )


def _run_doc(project: Path) -> dict:
    return json.loads((project / "logs" / "run.json").read_text(encoding="utf-8"))


def test_port_random_on_picks_private_range(launcher_project: Path) -> None:
    """``AM_PORT_RANDOM=1``：对外/内部端口都落在 49152–65535，host 仍是 127.0.0.1。"""
    done = _run_start(launcher_project, {"AM_PORT_RANDOM": "1"})

    output = (done.stdout or "") + (done.stderr or "")
    # 临时项目没有前端依赖，启动必然停在构建检查；端口决策在这之前已经落盘。
    assert done.returncode == 1, output
    ports = _run_doc(launcher_project)["ports"]
    assert PRIVATE_PORT_MIN <= ports["public"] <= PRIVATE_PORT_MAX, output
    assert PRIVATE_PORT_MIN <= ports["api"] <= PRIVATE_PORT_MAX, output
    assert ports["public"] != ports["api"], output
    assert f"127.0.0.1:{ports['public']}" in output


def test_port_random_off_keeps_preferred_port(launcher_project: Path) -> None:
    """``AM_PORT_RANDOM=0``：仍首选 ``AM_PORT``，内部 API 是它 +10000。"""
    preferred = _free_preferred_pair()

    done = _run_start(
        launcher_project, {"AM_PORT": str(preferred), "AM_PORT_RANDOM": "0"},
    )

    output = (done.stdout or "") + (done.stderr or "")
    assert done.returncode == 1, output
    ports = _run_doc(launcher_project)["ports"]
    assert ports["public"] == preferred, output
    assert ports["api"] == preferred + 10000, output
    assert f"127.0.0.1:{preferred}" in output
