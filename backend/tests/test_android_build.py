"""P2-2：``build_android`` 节点的跳过 / 构建 / 产物校验语义。

本机很可能没有 Android SDK / gradle / node，所以「环境缺失」必须是 ``skipped=True``
并点名缺哪个组件（既不抛错，也不假装构建成功）；工具链齐全时，构建失败与产物缺失
必须硬失败。所有外部命令都用临时目录里的桩（``.bat`` + 本地 python 脚本），
绝不联网、不真的调用 ``npx`` / ``gradlew``。

建库方式与 ``tests/test_verify_gates.py`` 一致：``init_db() + seed_defaults()``
走 conftest 指向的临时 sqlite，产物落在临时 runs 目录。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from app.artifacts.store import (
    latest_artifact,
    parse_front_matter,
    read_record,
    workspace_dir,
)
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine.android import APK_REL, detect_toolchain, platform_gate, run_build
from app.engine.runners import NodeContext, NodeFailureError
from app.engine.templates import seed_defaults

# ---------------------------------------------------------------------------
# 桩脚本：被 .bat 用绝对路径的当前解释器调起，cwd 由 run_build 决定
# ---------------------------------------------------------------------------

_GRADLE_OK = """\
from pathlib import Path
import sys

Path("gradle_ran.txt").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
apk = Path("app/build/outputs/apk/debug/app-debug.apk")
apk.parent.mkdir(parents=True, exist_ok=True)
apk.write_bytes(bytes(2 * 1024 * 1024))
"""

_GRADLE_NO_APK = """\
from pathlib import Path
import sys

Path("gradle_ran.txt").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
"""

_GRADLE_EMPTY_APK = """\
from pathlib import Path
import sys

Path("gradle_ran.txt").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
apk = Path("app/build/outputs/apk/debug/app-debug.apk")
apk.parent.mkdir(parents=True, exist_ok=True)
apk.touch()
"""

_GRADLE_FAIL = """\
import sys

print("> Task :app:compileDebugKotlin FAILED")
print("BUILD FAILED in 3s")
sys.exit(7)
"""

_NPX_OK = """\
from pathlib import Path
import sys

Path("npx_ran.txt").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
"""

#: 假 aapt：输出与 `aapt dump badging` 相同的关键行。
_AAPT_STUB = (
    "@echo off\r\n"
    "echo package: name='com.example.demo' versionCode='1' versionName='0.1.0'\r\n"
    "echo sdkVersion:'21'\r\n"
    "echo targetSdkVersion:'33'\r\n"
)


@pytest.fixture()
def run_ctx() -> tuple[str, int]:
    """造一条真实 run + Android 构建节点：工件表对 runs 有外键。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text="Android 构建")
        s.add(run)
        s.flush()
        node = Node(
            run_id=run.id,
            node_key="build_android",
            type="VERIFY",
            name="Android 构建",
            phase="execution",
            status="running",
        )
        s.add(node)
        s.flush()
        return run.id, node.id


def _ctx(run_id: str, node_id: int, **config) -> NodeContext:
    return NodeContext(
        run_id=run_id,
        node_id=node_id,
        node_key="build_android",
        type="VERIFY",
        name="Android 构建",
        phase="execution",
        config={"type_key": "verify.command", "mode": "build_android",
                "platform": "android", **config},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )


@pytest.fixture()
def no_toolchain_env(monkeypatch, tmp_path) -> Path:
    """清掉宿主机的 JDK/SDK 变量与 PATH，避免「本机装没装 SDK」影响用例结果。"""
    for name in ("JAVA_HOME", "ANDROID_SDK_ROOT", "ANDROID_HOME"):
        monkeypatch.delenv(name, raising=False)
    empty = tmp_path / "empty-bin"
    empty.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))
    return empty


def _android_env(tmp_path: Path, monkeypatch) -> Path:
    """声明 JDK/SDK 并把 PATH 指向桩目录；返回桩目录。"""
    jdk = tmp_path / "jdk"
    sdk = tmp_path / "sdk"
    bin_dir = tmp_path / "stub-bin"
    for path in (jdk, sdk, bin_dir):
        path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JAVA_HOME", str(jdk))
    monkeypatch.setenv("ANDROID_SDK_ROOT", str(sdk))
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


def _bat(path: Path, script: Path) -> None:
    path.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")


def _install_gradlew(workspace: Path, stub_dir: Path, source: str) -> Path:
    """在工作区 ``android/`` 下装一个 gradlew.bat 桩，脚本本体放 stub_dir。"""
    android_dir = workspace / "android"
    android_dir.mkdir(parents=True, exist_ok=True)
    stub_dir.mkdir(parents=True, exist_ok=True)
    script = stub_dir / "gradle_stub.py"
    script.write_text(source, encoding="utf-8")
    gradlew = android_dir / "gradlew.bat"
    _bat(gradlew, script)
    return gradlew


def _install_npx(bin_dir: Path) -> None:
    script = bin_dir / "npx_stub.py"
    script.write_text(_NPX_OK, encoding="utf-8")
    _bat(bin_dir / "npx.bat", script)


def _install_aapt(bin_dir: Path) -> None:
    (bin_dir / "aapt.bat").write_text(_AAPT_STUB, encoding="utf-8")


def _manifest_payload(record: dict | None) -> tuple[dict, dict]:
    text = read_record(record)
    assert text is not None
    meta, body = parse_front_matter(text)
    return meta, json.loads(body)


# ---------------------------------------------------------------------------
# 平台门禁
# ---------------------------------------------------------------------------


def test_platform_gate_only_accepts_android():
    """只有显式声明 android 才放行；大小写不敏感，其余一律给跳过原因。"""
    assert platform_gate({"platform": "android"}) is None
    assert platform_gate({"platform": "Android"}) is None
    assert platform_gate({"platform": "ios"}) == "platform 未声明 android"
    assert platform_gate({}) == "platform 未声明 android"
    assert platform_gate(None) == "platform 未声明 android"


@pytest.mark.asyncio
async def test_non_android_platform_is_skipped(run_ctx, no_toolchain_env):
    """platform 不是 android：直接跳过，不探测工具链、不写工件。"""
    run_id, node_id = run_ctx

    result = await run_build(_ctx(run_id, node_id, platform="ios"))

    assert result["skipped"] is True
    assert result["skip_reason"] == "platform 未声明 android"
    assert result["summary"] == "build_android 跳过：platform 未声明 android"
    assert latest_artifact(run_id, "apk_manifest") is None


# ---------------------------------------------------------------------------
# 工具链缺失：显式跳过
# ---------------------------------------------------------------------------


def test_detect_toolchain_lists_missing_components(tmp_path, no_toolchain_env):
    """没有 JDK/SDK/android 目录时，把缺项逐个列出来（不是笼统一个 False）。"""
    info = detect_toolchain(tmp_path)

    assert info["ok"] is False
    assert info["missing"] == ["JAVA_HOME", "ANDROID_SDK_ROOT", "android/"]


@pytest.mark.asyncio
async def test_missing_toolchain_skips_and_names_components(run_ctx, no_toolchain_env):
    """缺 SDK/JDK：skipped=True，summary 点名缺什么，且不误报已存在的 gradlew。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _install_gradlew(workspace, workspace / "stub", "@echo off\r\n")

    result = await run_build(_ctx(run_id, node_id))

    assert result["skipped"] is True
    reason = result["skip_reason"]
    assert reason.startswith("缺少 ")
    assert "JAVA_HOME" in reason
    assert "ANDROID_SDK_ROOT" in reason
    assert "gradlew" not in reason
    assert result["summary"] == f"build_android 跳过：{reason}"
    assert latest_artifact(run_id, "apk_manifest") is None


@pytest.mark.asyncio
async def test_missing_npx_with_capacitor_is_skip(run_ctx, no_toolchain_env, tmp_path, monkeypatch):
    """有 capacitor 配置却没有 npx：cap sync 跑不了，必须跳过并点名 npx。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _install_gradlew(workspace, workspace / "stub", "@echo off\r\n")
    (workspace / "capacitor.config.ts").write_text("export default {};\n", encoding="utf-8")
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "jdk"))
    monkeypatch.setenv("ANDROID_SDK_ROOT", str(tmp_path / "sdk"))

    result = await run_build(_ctx(run_id, node_id))

    assert result["skipped"] is True
    assert "npx" in result["skip_reason"]


def test_npx_is_not_required_without_capacitor(tmp_path, no_toolchain_env, monkeypatch):
    """没有 capacitor 配置时 npx 不算缺项：本来就不会跑 cap sync。"""
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "jdk"))
    monkeypatch.setenv("ANDROID_SDK_ROOT", str(tmp_path / "sdk"))
    (tmp_path / "android").mkdir()
    (tmp_path / "android" / "gradlew.bat").write_text("@echo off\r\n", encoding="utf-8")

    info = detect_toolchain(tmp_path)

    assert info["ok"] is True
    assert info["missing"] == []
    assert info["has_capacitor"] is False


# ---------------------------------------------------------------------------
# 工具链齐全：真的跑桩命令、落 apk_manifest
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_android_build_records_apk_manifest(run_ctx, tmp_path, monkeypatch, no_toolchain_env):
    """完整路径：npx cap sync + gradlew assembleDebug + aapt 解析 + apk_manifest 工件。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    (workspace / "capacitor.config.ts").write_text("export default {};\n", encoding="utf-8")
    bin_dir = _android_env(tmp_path, monkeypatch)
    _install_gradlew(workspace, tmp_path / "gradle-stub", _GRADLE_OK)
    _install_npx(bin_dir)
    _install_aapt(bin_dir)

    result = await run_build(_ctx(run_id, node_id))

    apk = workspace / "android" / APK_REL
    assert result["skipped"] is False
    assert result["apk"] == str(apk)
    assert "aapt 校验通过" in result["summary"]
    assert "versionName 0.1.0" in result["summary"]
    assert "2.0 MB" in result["summary"]
    # 命令确实被执行过（桩把参数写进了标记文件）
    assert (workspace / "android" / "gradle_ran.txt").read_text(encoding="utf-8") == "assembleDebug"
    assert (workspace / "npx_ran.txt").read_text(encoding="utf-8") == "cap sync android"
    assert apk.stat().st_size == 2 * 1024 * 1024

    meta, payload = _manifest_payload(result["artifact"])
    assert meta["kind"] == "apk_manifest"
    assert payload["apk"] == str(apk)
    assert payload["size"] == 2 * 1024 * 1024
    assert payload["sha256"] == hashlib.sha256(apk.read_bytes()).hexdigest()
    assert payload["package"] == "com.example.demo"
    assert payload["version_name"] == "0.1.0"
    assert payload["min_sdk"] == "21"
    assert payload["verified"] is True
    assert payload["tool"] == "aapt"
    assert latest_artifact(run_id, "apk_manifest")["version"] == 1


@pytest.mark.asyncio
async def test_manifest_unverified_is_explicit(run_ctx, tmp_path, monkeypatch, no_toolchain_env):
    """没有 aapt/apkanalyzer：不静默，summary 明说未校验，工件记 verified=False。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _android_env(tmp_path, monkeypatch)
    _install_gradlew(workspace, tmp_path / "gradle-stub", _GRADLE_OK)

    result = await run_build(_ctx(run_id, node_id))

    assert result["skipped"] is False
    assert "未找到 aapt/apkanalyzer，未校验 manifest" in result["summary"]
    _, payload = _manifest_payload(result["artifact"])
    assert payload["verified"] is False
    assert payload["tool"] == ""
    assert payload["note"] == "未找到 aapt/apkanalyzer，未校验 manifest"


# ---------------------------------------------------------------------------
# 硬失败：命令失败 / 产物缺失
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gradle_failure_is_fatal_with_output_tail(run_ctx, tmp_path, monkeypatch, no_toolchain_env):
    """gradlew 非零退出：fatal=True，错误里带命令与输出尾部。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _android_env(tmp_path, monkeypatch)
    _install_gradlew(workspace, tmp_path / "gradle-stub", _GRADLE_FAIL)

    with pytest.raises(NodeFailureError) as exc:
        await run_build(_ctx(run_id, node_id))

    message = str(exc.value)
    assert exc.value.fatal is True
    assert "Android 构建失败" in message
    assert "gradlew assembleDebug" in message
    assert "Task :app:compileDebugKotlin FAILED" in message


@pytest.mark.asyncio
async def test_missing_apk_is_fatal(run_ctx, tmp_path, monkeypatch, no_toolchain_env):
    """命令退出码 0 但没产出 app-debug.apk：不算成功。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _android_env(tmp_path, monkeypatch)
    _install_gradlew(workspace, tmp_path / "gradle-stub", _GRADLE_NO_APK)

    with pytest.raises(NodeFailureError) as exc:
        await run_build(_ctx(run_id, node_id))

    assert exc.value.fatal is True
    assert "未找到 app-debug.apk" in str(exc.value)


@pytest.mark.asyncio
async def test_empty_apk_is_fatal(run_ctx, tmp_path, monkeypatch, no_toolchain_env):
    """0 字节的 apk 也是没产物：不能因为文件存在就放行。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    _android_env(tmp_path, monkeypatch)
    _install_gradlew(workspace, tmp_path / "gradle-stub", _GRADLE_EMPTY_APK)

    with pytest.raises(NodeFailureError) as exc:
        await run_build(_ctx(run_id, node_id))

    assert exc.value.fatal is True
    assert "app-debug.apk 是空文件" in str(exc.value)
