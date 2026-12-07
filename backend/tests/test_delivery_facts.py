"""交付节点的事实采集（``app.engine.nodes.delivery``）。

守的是三件事：

1. 交付证据来自工作区本身（分支/HEAD/提交），不是模型写的；
2. 构建失败、声明的产物不存在都算硬失败，不许降级成「未提供」；
3. 声明的产物核对通过后，清单里要带上体积。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.engine.nodes import delivery
from app.engine.nodes.base import NodeFailureError


def _ctx(tmp_path: Path, **config) -> SimpleNamespace:
    return SimpleNamespace(run_id="run_delivery", config=dict(config))


def _repo(tmp_path: Path, *, subject: str = "node:dev_T1 attempt:1") -> Path:
    """造一个有首提交 + 一条节点提交的工作区（不依赖项目的 workspace 目录）。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    env = {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_TERMINAL_PROMPT": "0",
    }
    ident = ["-c", "user.name=am-workflow", "-c", "user.email=am@local"]

    def run(*args: str) -> None:
        subprocess.run(
            ["git", *ident, *args], cwd=str(workspace), env=env, check=True,
            capture_output=True, text=True, encoding="utf-8",
        )

    run("init", "-b", "main")
    (workspace / "README.md").write_text("hello\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-m", "chore: 初始化工作区")
    (workspace / "app.py").write_text("print('hi')\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-m", subject)
    return workspace


@pytest.mark.asyncio
async def test_collect_reports_git_facts_from_the_workspace(tmp_path: Path, monkeypatch) -> None:
    workspace = _repo(tmp_path)
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    section, facts = await delivery.collect(_ctx(tmp_path))

    assert facts["git"]["initialized"] is True
    assert facts["git"]["branch"] == "main"
    assert len(facts["git"]["head"]) == 40
    assert [item["subject"] for item in facts["git"]["commits"]][0] == "node:dev_T1 attempt:1"
    assert section.startswith("## 交付证据（系统采集）")
    assert "`main`" in section
    assert facts["git"]["head"][:7] in section
    assert "node:dev_T1 attempt:1" in section


@pytest.mark.asyncio
async def test_workspace_without_git_is_reported_not_failed(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "plain"
    workspace.mkdir()
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    section, facts = await delivery.collect(_ctx(tmp_path))

    assert facts["git"]["initialized"] is False
    assert "工作区未 git 化" in section


@pytest.mark.asyncio
async def test_declared_artifacts_are_checked_and_listed(tmp_path: Path, monkeypatch) -> None:
    workspace = _repo(tmp_path)
    apk = workspace / "dist" / "app-debug.apk"
    apk.parent.mkdir()
    apk.write_bytes(b"x" * 2048)
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    section, facts = await delivery.collect(_ctx(tmp_path, artifact_paths=["dist/app-debug.apk"]))

    assert facts["artifacts"] == [{"path": "dist/app-debug.apk", "type": "file", "size": 2048}]
    assert "`dist/app-debug.apk`" in section
    assert "2.0 KB" in section
    assert delivery.manifest_body(facts) == '{\n  "artifacts": [\n    {\n      "type": "file",\n      "path": "dist/app-debug.apk"\n    }\n  ]\n}'


@pytest.mark.asyncio
async def test_missing_declared_artifact_is_fatal(tmp_path: Path, monkeypatch) -> None:
    workspace = _repo(tmp_path)
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    with pytest.raises(NodeFailureError) as excinfo:
        await delivery.collect(_ctx(tmp_path, artifact_paths=["dist/app-debug.apk"]))

    assert "交付产物未落地" in str(excinfo.value)
    assert "dist/app-debug.apk（不存在）" in str(excinfo.value)


@pytest.mark.asyncio
async def test_build_command_failure_is_fatal(tmp_path: Path, monkeypatch) -> None:
    workspace = _repo(tmp_path)
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    async def fake_run_command(run_id, command, *, timeout_s=180, cwd=""):
        return {"ok": False, "exit_code": 2, "output": "line1\nline2\nerror: 缺少 SDK", "command": command}

    monkeypatch.setattr("app.engine.roles.support.run_command", fake_run_command)

    with pytest.raises(NodeFailureError) as excinfo:
        await delivery.collect(_ctx(tmp_path, build_command="flutter build apk"))

    message = str(excinfo.value)
    assert "交付构建失败（退出码 2）" in message
    assert "error: 缺少 SDK" in message


@pytest.mark.asyncio
async def test_successful_build_is_recorded_in_the_section(tmp_path: Path, monkeypatch) -> None:
    workspace = _repo(tmp_path)
    monkeypatch.setattr(delivery, "workspace_dir", lambda _run_id: workspace)

    async def fake_run_command(run_id, command, *, timeout_s=180, cwd=""):
        return {"ok": True, "exit_code": 0, "output": "Built target\napk ready", "command": command}

    monkeypatch.setattr("app.engine.roles.support.run_command", fake_run_command)

    section, facts = await delivery.collect(_ctx(tmp_path, build_command="flutter build apk"))

    assert facts["build"]["ok"] is True
    assert "`flutter build apk` → 成功（退出码 0）" in section
    assert "apk ready" in section
