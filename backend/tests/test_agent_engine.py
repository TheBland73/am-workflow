"""agent 执行引擎的两种选路（P1-5 第 4 步）。

钉住四件事，避免「换人」变成「偷偷两条路都在跑」：

1. 缺省仍是 ``local``（翻默认与迁测试必须同一个提交）；
2. 引擎名非法就报错，不回落；
3. ``external`` 真的走外部 provider：``HarnessResult`` 被投影成 ``content/steps/stopped_by``；
4. ``runners.run_agent`` 绑的是本模块——用例补丁打在这个包属性上，换绑不能让它失效。
"""

from __future__ import annotations

import asyncio

import pytest

from app.engine import agent_engine, nodes as runners
from app.toolkit.registry import Toolbox


def _call(toolbox: Toolbox, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "run_id": "run-1",
        "node_id": 1,
        "attempt_id": 1,
        "model": object(),
        "system_prompt": "你是开发 agent",
        "user_prompt": "在 workspace 里写 mock-output.md",
        "toolbox": toolbox,
    }
    base.update(overrides)
    return base


def test_default_engine_is_external(monkeypatch: pytest.MonkeyPatch) -> None:
    """4b 之后的缺省：agent 节点交给外部 CLI，不再默认跑本仓的工具循环。"""
    monkeypatch.delenv(agent_engine.AGENT_ENGINE_ENV, raising=False)
    assert agent_engine.engine_name() == "external"


def test_unknown_engine_raises_instead_of_falling_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(agent_engine.AGENT_ENGINE_ENV, "bogus")
    with pytest.raises(agent_engine.AgentEngineError):
        agent_engine.engine_name()


def test_external_engine_projects_harness_result(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """external 下走真 provider（mock），返回对象与本地循环同形状。"""
    monkeypatch.setenv(agent_engine.AGENT_ENGINE_ENV, "external")
    monkeypatch.setenv("HARNESS_PROVIDER", "mock")
    monkeypatch.setenv("MOCK_BEHAVIOR", "write")
    monkeypatch.setattr(agent_engine, "_DEFAULT_TIMEOUT_S", 30.0)
    toolbox = Toolbox(tmp_path, allow_shell=False)
    # mock provider 的行为从 TaskSpec.env 读，这里用 monkeypatch 改不到，改为直接给 spec 注入：
    monkeypatch.setattr(
        agent_engine,
        "_task_spec",
        _with_behavior(tmp_path, "write"),
    )
    result = asyncio.run(agent_engine.run_agent(**_call(toolbox)))

    assert isinstance(result, agent_engine.ExternalAgentResult)
    assert result.stopped_by == "finish"
    assert result.steps == 0
    assert "mock" in result.content
    assert (tmp_path / "mock-output.md").exists()


def test_external_failure_keeps_reason(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """外部 CLI 失败时把 reason 透出，dev 节点那句「未声明完成即失败」照旧生效。"""
    monkeypatch.setenv(agent_engine.AGENT_ENGINE_ENV, "external")
    monkeypatch.setenv("HARNESS_PROVIDER", "mock")
    monkeypatch.setattr(agent_engine, "_task_spec", _with_behavior(tmp_path, "fail"))
    result = asyncio.run(agent_engine.run_agent(**_call(Toolbox(tmp_path))))

    assert isinstance(result, agent_engine.ExternalAgentResult)
    assert result.stopped_by == "failed"


def test_local_engine_still_calls_local_loop(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """显式 `AGENT_ENGINE=local` 仍走本仓循环——回滚开关必须真的可用。"""
    monkeypatch.setenv(agent_engine.AGENT_ENGINE_ENV, "local")
    seen: dict[str, object] = {}

    async def fake_local(**kwargs: object) -> str:
        seen.update(kwargs)
        return "local-result"

    monkeypatch.setattr(agent_engine, "_run_local", fake_local)
    result = asyncio.run(agent_engine.run_agent(**_call(Toolbox(tmp_path))))

    assert result == "local-result"
    assert seen["run_id"] == "run-1"


def test_runners_binding_points_at_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """换绑保持可打桩：``runners.run_agent`` 是本模块函数，且补丁后 runtime 能看见。"""
    assert runners.run_agent is agent_engine.run_agent

    async def fake(**kwargs: object) -> str:
        return "patched"

    monkeypatch.setattr(runners, "run_agent", fake)
    assert asyncio.run(runners.runtime.run_agent(run_id="x")) == "patched"


def test_shadow_dir_env_is_passed_to_provider(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pi 的状态目录可指向可写影子目录（多实例并存时避免抢锁 EPERM）。"""
    monkeypatch.setenv(agent_engine.SHADOW_DIR_ENV, str(tmp_path / "pi-agent"))

    spec = agent_engine._task_spec(
        system_prompt="s", user_prompt="u", toolbox=Toolbox(tmp_path), timeout_s=5.0
    )

    assert spec.env == {"PI_CODING_AGENT_DIR": str(tmp_path / "pi-agent")}
    monkeypatch.delenv(agent_engine.SHADOW_DIR_ENV)
    plain = agent_engine._task_spec(
        system_prompt="s", user_prompt="u", toolbox=Toolbox(tmp_path), timeout_s=5.0
    )
    assert plain.env == {}


def _with_behavior(tmp_path, behavior: str):
    """构造 TaskSpec 时塞入 mock 行为（provider 只认 ``spec.env``）。"""
    original = agent_engine._task_spec

    def build(**kwargs: object):
        spec = original(**kwargs)
        return type(spec)(
            prompt=spec.prompt,
            cwd=str(tmp_path),
            allowed_tools=spec.allowed_tools,
            timeout_s=spec.timeout_s,
            env={"MOCK_BEHAVIOR": behavior},
            expect=spec.expect,
        )

    return build
