"""测试环境：把数据目录/数据库指向临时目录，必须在导入 app 之前完成。"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]

# 注意：本机沙箱下 tempfile.gettempdir() 会退化为 cwd，因此显式把测试临时目录
# 放到仓库内的 .pytest-tmp/（已 gitignore），并在进程退出时清理，避免污染 backend/。
_TMP_ROOT = BACKEND_DIR / ".pytest-tmp"
_TMP_ROOT.mkdir(parents=True, exist_ok=True)
# 只清理「陈旧」目录：同机会有并发跑 pytest 的进程（子代理、IDE、命令行），
# 无条件 rmtree 会把别人正在用的库删掉，表现为偶发 "no such table"。
_STALE_AFTER_S = 2 * 3600
_now = time.time()
for stale in _TMP_ROOT.glob("am-workflow-test-*"):
    try:
        if _now - stale.stat().st_mtime > _STALE_AFTER_S:
            shutil.rmtree(stale, ignore_errors=True)
    except OSError:
        pass
_TMP = Path(tempfile.mkdtemp(prefix=f"am-workflow-test-{os.getpid()}-", dir=_TMP_ROOT))
# 受限宿主（AppContainer/沙箱）下 mkdtemp 建出的目录会带上只允许创建者的 ACL，
# 之后的子目录创建会 WinError 5。给一个显式目录入口，由调用方预先建好可写目录。
_OVERRIDE = os.environ.get("AM_TEST_TMP")
if _OVERRIDE:
    _TMP = Path(_OVERRIDE)
    _TMP.mkdir(parents=True, exist_ok=True)
atexit.register(lambda: shutil.rmtree(_TMP, ignore_errors=True))


def pytest_sessionfinish(session, exitstatus):
    """测试结束先释放 SQLite 连接，再删临时目录（Windows 上文件被占用会删不掉）。"""
    try:
        from app.db.base import engine

        engine.dispose()
    except Exception:
        pass
    shutil.rmtree(_TMP, ignore_errors=True)

(_TMP / "data").mkdir(parents=True, exist_ok=True)
(_TMP / "runs").mkdir(parents=True, exist_ok=True)
os.environ.setdefault("AM_DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("AM_RUNS_DIR", str(_TMP / "runs"))
os.environ.setdefault("AM_DATABASE_URL", f"sqlite:///{(_TMP / 'data' / 'test.db').as_posix()}")
os.environ.setdefault("AM_SECRET_KEY", "test-secret-key-0123456789abcdef0123456789ab")

sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(autouse=True)
def _no_orchestrator_recovery(monkeypatch) -> None:
    """测试共用一个临时库：前面用例留下的运行，不该被后面用例启动应用时的恢复流程拉起来。"""
    from app.engine.orchestrator import orchestrator

    async def no_recover() -> None:
        return None

    monkeypatch.setattr(orchestrator, "recover", no_recover)


@pytest.fixture(autouse=True)
def _offline_harness_provider(monkeypatch) -> None:
    """门 A 必须离线可跑：外部 agent 的执行者缺省是 Pi，测试里换成确定性替身。

    P1-5 第 4b 起 ``AGENT_ENGINE`` 缺省是 ``external``，agent 节点会真的去起子进程。
    测试环境没有登录过的 Pi，也不能依赖本机装了什么，所以统一钉 ``mock``；
    想验证 Pi 自己的行为，用 ``packages/py/harness`` 下的 provider 用例或显式覆盖这个环境变量。
    """
    monkeypatch.setenv("HARNESS_PROVIDER", "mock")
    # 外部 provider 的原始日志默认落在临时目录；测试里再收窄到本进程的临时根，
    # 否则会用 cwd 兜底、在 backend/ 下攒出一堆 am-harness/*.ndjson。
    logs = _TMP / "harness-logs"
    logs.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AM_HARNESS_LOG_DIR", str(logs))
