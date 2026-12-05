"""VERIFY 节点的验证命令探测与产物校验（P0-2 / P2-1 行为层）。

三组关键行为：

1. 没有显式 ``command`` 时按工作区探测；有显式 ``command`` 时行为与改造前完全一致
   （不探测、不带 detect、summary 文案不变）；
2. 探测命中第一条即止，不搞「先跑失败再换下一个」；
3. 验证通过后再查 delivery_manifest：没声明要显式 skipped，声明没落地要硬失败。

为了让用例不依赖真实子进程与真实 run 的外键，这里 patch 掉工作区、事件与 Toolbox：
被测的仍是 ``_run_verify`` 的真实分支，只是把「命令执行」和「工作区位置」换成了可断言的。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

import pytest

from app.engine import runners as runners_mod
from app.engine.runners import base as base_mod
from app.engine.runners import verify as verify_mod
from app.engine.runners.verify import _run_verify
from app.toolkit.registry import ToolOutcome

pytestmark = pytest.mark.asyncio

#: 退出码 0 的假命令输出：形状与 ``run_command`` 一致，便于断言「原样透传」。
_PASS_OUTPUT = "[exit code: 0]\n4 passed in 0.12s"


class _FakeToolbox:
    """记录 ``run_command`` 调用并按需返回四段输出；不启子进程。"""

    instances: ClassVar[list[_FakeToolbox]] = []
    outcome: ToolOutcome = ToolOutcome(_PASS_OUTPUT)

    def __init__(self, workspace: Path, allow_shell: bool = False) -> None:
        self.workspace = Path(workspace)
        self.allow_shell = allow_shell
        self.calls: list[tuple[str, dict]] = []
        _FakeToolbox.instances.append(self)

    async def execute(self, name: str, args: dict | None = None) -> ToolOutcome:
        self.calls.append((name, dict(args or {})))
        return _FakeToolbox.outcome


def _write(workspace: Path, name: str, text: str = "") -> Path:
    path = workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离工作区 + 事件 + 产物查询，只保留被测分支。

    用例会用 ``verify_mod.latest_artifact = ...`` 直接换掉工件查询（比每处都 monkeypatch 短），
    所以这里显式还原一次：模块级属性一旦泄漏，会污染同会话里跑真实 DB 的用例。
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    _FakeToolbox.instances.clear()
    _FakeToolbox.outcome = ToolOutcome(_PASS_OUTPUT)

    original_latest = verify_mod.latest_artifact
    monkeypatch.setattr(verify_mod, "workspace_dir", lambda run_id: ws)
    monkeypatch.setattr(verify_mod, "latest_artifact", lambda run_id, kind: None)
    monkeypatch.setattr(verify_mod, "Toolbox", _FakeToolbox)

    async def _emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(verify_mod, "emit", _emit)
    yield ws
    verify_mod.latest_artifact = original_latest


def _ctx(**config: Any) -> base_mod.NodeContext:
    """最小 NodeContext：探测只看 config 与工作区，run/node 只需可区分的占位值。"""
    return base_mod.NodeContext(
        run_id="run-detect",
        node_id=404,
        node_key="verify",
        type="VERIFY",
        name="验证测试",
        phase="execution",
        config={"type_key": "verify.command", **config},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )


def _manifest(workspace: Path, body: str) -> dict:
    """写一份 delivery_manifest 工件正文并返回假的工件记录（path 为绝对路径）。"""
    path = _write(workspace, "delivery_manifest.md", body)
    return {"kind": "delivery_manifest", "path": str(path), "version": 1}


# ---------------- 探测 ----------------

async def test_python_workspace_is_detected(workspace: Path):
    """有 pyproject.toml 就按 pytest 跑，并在 summary 写明探测依据。"""
    _write(workspace, "pyproject.toml", "[project]\nname = 'demo'\n")

    result = await _run_verify(_ctx())

    assert result["command"] == "python -m pytest -q"
    assert result["detect"] == {"kind": "python", "reason": "pyproject.toml"}
    assert result["skipped"] is False
    assert "验证命令：python -m pytest -q（探测：pyproject.toml）" in result["summary"]
    assert result["output"].endswith("4 passed in 0.12s")
    assert _FakeToolbox.instances[-1].calls == [
        ("run_command", {"command": "python -m pytest -q", "timeout_s": 180})
    ]


async def test_explicit_command_skips_detection(workspace: Path):
    """显式 command 优先：不探测、detect 为 None、summary 保持改造前文案。"""
    _write(workspace, "package.json", '{"scripts": {"test": "jest"}}')
    _write(workspace, "pyproject.toml")

    result = await _run_verify(_ctx(command='python -c "print(1)"'))

    assert result["command"] == 'python -c "print(1)"'
    assert result["detect"] is None
    assert result["summary"].startswith('验证通过：python -c "print(1)"')


async def test_node_project_beats_python_project(workspace: Path):
    """优先级：node 在 python 之前，命中即止。"""
    _write(workspace, "package.json", '{"scripts": {"test": "jest --ci"}}')
    _write(workspace, "pyproject.toml")

    result = await _run_verify(_ctx())

    assert result["command"] == "npm test --silent"
    assert result["detect"]["kind"] == "node"


async def test_node_without_test_script_uses_run_test(workspace: Path):
    _write(workspace, "package.json", '{"scripts": {"build": "tsc"}}')

    result = await _run_verify(_ctx())

    assert result["command"] == "npm run test"
    assert "未声明 scripts.test" in result["summary"]


async def test_unknown_project_falls_back_to_unittest(workspace: Path):
    """兜底文案与改造前一致，且写明「未发现已知项目标记」。"""
    result = await _run_verify(_ctx())

    assert result["command"] == 'python -m unittest discover -s . -p "test_*.py"'
    assert result["detect"] == {"kind": "fallback", "reason": "未发现已知项目标记"}


async def test_dynamic_skip_still_returns_detect(workspace: Path):
    """动态跳过分支也要带上探测依据：审计时要能看出这条命令是怎么来的。"""
    _write(workspace, "go.mod")
    # dynamic 跳过只容忍「命令在本机跑不起来」这一类（见 dev.py 的 _COMMAND_MISSING_MARKERS）；
    # 零测试 / 业务性 SKIP 都是失败，这里用最典型的 Windows 命令缺失文案。
    _FakeToolbox.outcome = ToolOutcome(
        "[exit code: 1]\n'go' 不是内部或外部命令，也不是可运行的程序", True
    )

    result = await _run_verify(_ctx(dynamic=True))

    assert result["skipped"] is True
    assert result["detect"] == {"kind": "go", "reason": "go.mod"}
    assert result["command"] == "go test ./..."


# ---------------- 产物校验 ----------------

async def test_artifact_check_skipped_without_manifest(workspace: Path):
    """没有 delivery_manifest 工件：显式 skipped + 原因，且不算失败。"""
    result = await _run_verify(_ctx(command='python -c "print(1)"'))

    assert result["artifact_check"]["skipped"] is True
    assert result["artifact_check"]["skip_reason"] == "未声明 delivery_manifest，artifact_check 跳过"
    assert "未声明 delivery_manifest，artifact_check 跳过" in result["summary"]


async def test_artifact_check_passes_with_json_fence(workspace: Path):
    """声明写在 ```json 围栏里，相对路径按工作区解析。"""
    _write(workspace, "dist/app.zip").write_bytes(b"PK\x03\x04payload")
    manifest = _manifest(
        workspace,
        "```json\n"
        + json.dumps([{"path": "dist/app.zip", "type": "zip"}])
        + "\n```\n",
    )
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    result = await _run_verify(_ctx(command='python -c "print(1)"'))

    assert result["artifact_check"]["ok"] is True
    assert result["artifact_check"]["missing"] == []
    assert "产物校验通过" in result["summary"]


async def test_artifact_declaration_missing_file_fails(workspace: Path):
    """声明了却没落地：硬失败，消息逐条列出缺失项。"""
    manifest = _manifest(
        workspace,
        json.dumps([{"path": "dist/app.zip", "type": "zip"}]),
    )
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(command='python -c "print(1)"'))

    message = str(exc.value)
    assert message.startswith("产物声明未落地：")
    # 声明路径会被补全成工作区绝对路径，断言只认尾部（不含分隔符差异）
    assert Path(workspace / "dist/app.zip").as_posix() in Path(message.split("：", 1)[1]).as_posix()
    assert exc.value.fatal is True


async def test_artifact_dir_requires_entry(workspace: Path):
    """dir 产物的 entry 相对目录本身：缺了就是缺入口。"""
    _write(workspace, "dist/web/index.html", "<html></html>")
    manifest = _manifest(
        workspace,
        json.dumps([{"path": "dist/web", "type": "dir", "entry": "main.py"}]),
    )
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(command='python -c "print(1)"'))

    assert "缺少入口" in str(exc.value)


async def test_artifact_file_entry_is_resolved_from_workspace(workspace: Path):
    """文件产物的 entry 与 config.entry 同语义：相对工作区。"""
    _write(workspace, "dist/app.zip").write_bytes(b"payload")
    _write(workspace, "app/__main__.py", "print(1)\n")
    manifest = _manifest(
        workspace,
        json.dumps([{"path": "dist/app.zip", "type": "zip", "entry": "app/__main__.py"}]),
    )
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    result = await _run_verify(_ctx(command='python -c "print(1)"'))

    assert result["artifact_check"]["ok"] is True
    resolved = Path(result["artifact_check"]["checked"][0]["entry"])
    assert resolved == (workspace / "app/__main__.py").resolve() or resolved == workspace / "app/__main__.py"


async def test_markdown_table_manifest_is_supported(workspace: Path):
    """交接期清单常写成表格：表头认 path/type/entry，不认识的列忽略。"""
    _write(workspace, "dist/app.apk").write_bytes(b"apk")
    manifest = _manifest(
        workspace,
        "# 交付清单\n\n| 产物 | path | type | 说明 |\n| --- | --- | --- | --- |\n"
        "| 安卓包 | `dist/app.apk` | apk | 真机可装 |\n",
    )
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    result = await _run_verify(_ctx(command='python -c "print(1)"'))

    assert result["artifact_check"]["ok"] is True
    assert Path(result["artifact_check"]["checked"][0]["path"]).as_posix().endswith("dist/app.apk")


async def test_unparsable_manifest_fails_loudly(workspace: Path):
    """工件在、正文却解析不出声明：不能退化成「没声明」放行。"""
    manifest = _manifest(workspace, "这里只有散文，没有清单。\n")
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(command='python -c "print(1)"'))

    assert "delivery_manifest 无法解析" in str(exc.value)
    assert exc.value.fatal is True


async def test_empty_declaration_list_fails(workspace: Path):
    """显式声明为空列表 = 没有可交付产物：校验不过，不是跳过。"""
    manifest = _manifest(workspace, json.dumps({"artifacts": []}))
    verify_mod.latest_artifact = lambda run_id, kind: manifest  # type: ignore[assignment]

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(command='python -c "print(1)"'))

    assert "声明为空" in str(exc.value)


async def test_manifest_read_failure_is_fatal(workspace: Path):
    """工件记录在、正文读不出（文件被删）：工件坏了要报错，不能当成没声明。"""
    verify_mod.latest_artifact = lambda run_id, kind: {  # type: ignore[assignment]
        "kind": "delivery_manifest",
        "path": str(workspace / "nope.md"),
    }

    with pytest.raises(base_mod.NodeFailureError) as exc:
        await _run_verify(_ctx(command='python -c "print(1)"'))

    assert "delivery_manifest 工件正文不存在" in str(exc.value)


async def test_runners_package_reexports_verify_entry():
    """分派层按 ``runners_mod._run_verify`` 取属性，导出链不能断。"""
    assert runners_mod._run_verify is _run_verify
