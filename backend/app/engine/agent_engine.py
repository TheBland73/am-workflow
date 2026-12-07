"""agent 执行引擎：本仓的工具循环，还是外部 CLI（P1-5 第 4 步）。

**定位**（`AGENTS.md` 红线 5、`docs/adr/0006-harness-换人.md`）：执行内核是 langgraph，agent
「怎么干活」不由本仓自研。这里只做一件事——把节点写好的 prompt 交给谁去跑：

- ``external``：打包成 ``am_contracts.TaskSpec`` 交给外部 CLI（``HARNESS_PROVIDER``，缺省 ``pi``），
  改动靠执行前后快照比对；本模块不看它的输出格式，只取 ``ok/changed_files/summary/reason``。
- ``local``：本仓 ``app.engine.agent_loop`` 的工具循环（P1-5 收口期内仍可用，**显式开关**才选得到）。

缺省是 ``external``（见 ``DEFAULT_ENGINE``）；``local`` 只剩显式 ``AGENT_ENGINE=local`` 的回滚开关，
P3-2 要把 ``agent_loop`` 的工具循环一起删掉。删它之前必须先把依赖本地循环假件的用例迁到 mock
provider（作业书 P1-5 第 4 步的 4b）：反过来做，等于让验收门替一个没跑过的路径盖章。

调用方不必知道当前是哪种引擎：``app.engine.nodes`` 把 ``run_agent`` 绑到本模块的 ``run_agent``，
返回对象保持 ``content / steps / stopped_by / usage`` 四个属性，两种引擎一致。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from am_contracts.harness import HarnessResult, TaskSpec
from am_harness.providers import get_provider, provider_name
from app.engine.agent_loop import AgentResult
from app.engine.agent_loop import run_agent as _run_local

__all__ = [
    "AGENT_ENGINE_ENV",
    "DEFAULT_ENGINE",
    "ENGINES",
    "AgentEngineError",
    "ExternalAgentResult",
    "engine_name",
    "run_agent",
    "run_chat",
]

AGENT_ENGINE_ENV = "AGENT_ENGINE"
DEFAULT_ENGINE = "external"
ENGINES = ("external", "local")

# 外部引擎一次节点尝试的默认超时；节点自己声明超时就以节点为准（P1-5 之后由 config 覆盖）。
_DEFAULT_TIMEOUT_S = 900.0
# 交给外部 CLI 的工具白名单：与本地工具栏同名，避免两种引擎的能力边界漂移。
_TOOLS_WITH_SHELL = ("write_file", "read_file", "list_files", "run_command")
_TOOLS_NO_SHELL = ("write_file", "read_file", "list_files")

# Pi 把状态写在自己的 data 目录（settings/auth/models-store 与一堆 *.lock）。多实例并存时抢锁会撞
# EPERM，所以允许指向一个可写影子目录：复制过去的那份凭证与配置由调用方维护，这里只负责透传。
SHADOW_DIR_ENV = "AM_HARNESS_PI_AGENT_DIR"
_SHADOW_DIR_TARGET_ENV = "PI_CODING_AGENT_DIR"


def _provider_env() -> dict[str, str]:
    """需要替外部 CLI 额外设置的环境变量（目前只有 Pi 的可写影子目录）。"""
    shadow = (os.environ.get(SHADOW_DIR_ENV) or "").strip()
    return {_SHADOW_DIR_TARGET_ENV: shadow} if shadow else {}


class AgentEngineError(RuntimeError):
    """engine 名字非法：照「内核是契约不是开关」的习惯，报错而不是回落到 local。"""


@dataclass
class ExternalAgentResult:
    """把 ``HarnessResult`` 投影成本地循环的返回形状，调用方无需分支。"""

    content: str
    steps: int = 0
    stopped_by: str = "finish"
    usage: dict[str, Any] = field(default_factory=dict)
    stop_reason: str = ""
    changed_files: tuple[str, ...] = ()
    raw_log_path: str = ""

    @classmethod
    def from_harness(cls, result: HarnessResult) -> ExternalAgentResult:
        return cls(
            content=result.summary,
            steps=0,
            # 约定：外部 CLI 正常退出即视为「自己声明完成」，失败则把 reason 原样透出，
            # 让 runners/dev.py 那句「未调用 finish 声明完成，视为未完成」继续生效。
            stopped_by="finish" if result.ok else (result.reason or "failed"),
            usage=dict(result.usage),
            changed_files=tuple(result.changed_files),
            raw_log_path=result.raw_log_path,
        )


def engine_name(config: dict[str, str] | None = None) -> str:
    """当前引擎名。``config`` 只为隔离测试环境变量。"""
    env = os.environ if config is None else config
    name = (env.get(AGENT_ENGINE_ENV) or DEFAULT_ENGINE).strip().lower()
    if name not in ENGINES:
        raise AgentEngineError(
            f"{AGENT_ENGINE_ENV}={name!r} 不是可用的 agent 引擎；可用：{list(ENGINES)}。"
            " 引擎是契约不是开关：选不到就报错，不回落。"
        )
    return name


def _task_spec(
    *,
    system_prompt: str,
    user_prompt: str,
    toolbox: Any,
    timeout_s: float,
) -> TaskSpec:
    workspace = getattr(toolbox, "workspace", None) or Path.cwd()
    allow_shell = bool(getattr(toolbox, "allow_shell", True))
    return TaskSpec(
        # 两段拼成一段：外部 CLI 只有一个 prompt 入口，把「系统约束」放在前面即可，
        # 顺序与本地循环一致（系统在前、用户在後），迁移时不产生行为差。
        prompt=f"{system_prompt}\n\n{user_prompt}".strip(),
        cwd=str(workspace),
        allowed_tools=_TOOLS_WITH_SHELL if allow_shell else _TOOLS_NO_SHELL,
        timeout_s=timeout_s,
        env=_provider_env(),
    )


async def _run_external(
    *,
    system_prompt: str,
    user_prompt: str,
    toolbox: Any,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> ExternalAgentResult:
    spec = _task_spec(
        system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox, timeout_s=timeout_s
    )
    provider = get_provider()
    result = await provider.run(spec)
    return ExternalAgentResult.from_harness(result)


async def run_agent(
    *,
    run_id: str,
    node_id: int,
    attempt_id: int,
    model: Any,
    system_prompt: str,
    user_prompt: str,
    toolbox: Any,
    max_steps: int = 12,
    temperature: float = 0.4,
    quiet: bool = False,
) -> AgentResult | ExternalAgentResult:
    """与 ``agent_loop.run_agent`` 同签名，按 ``AGENT_ENGINE`` 选引擎。

    签名固定成关键字参数：``runners`` 下的调用点与用例补丁都依赖这些名字，
    加参数要同时改三种引擎的实现，不该悄悄透传。
    """
    if engine_name() == "local":
        return await _run_local(
            run_id=run_id,
            node_id=node_id,
            attempt_id=attempt_id,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            toolbox=toolbox,
            max_steps=max_steps,
            temperature=temperature,
            quiet=quiet,
        )
    return await _run_external(
        system_prompt=system_prompt, user_prompt=user_prompt, toolbox=toolbox
    )


async def run_chat(**kwargs: Any) -> AgentResult:
    """单步对话：一次模型调用，不给工具箱，不循环。

    裁决（写核对要点、下判词）和会议的每一轮发言只需要「问一句、拿一段文本」，它们不该认识
    工具循环。把这条路径单列出来，调用方从此只依赖本模块；P3-2 收口时这里换成直接的模型客户端
    调用，调用方一行都不用改。

    单步对话固定走本仓的模型客户端，**不经过外部 CLI**：外部 CLI 是「把活干完」的执行者，
    让它回一句 JSON 要点既慢又不可控。所以这里不看 ``AGENT_ENGINE``。

    显式拒绝 ``toolbox`` 与 ``max_steps > 1``：单步对话给不了工具，也给不了第二步——传进来
    就是把「问答」和「干活」搞混了，宁可报错。
    """
    if kwargs.get("toolbox") is not None:
        raise AgentEngineError(
            "run_chat 是单步对话：不接受 toolbox。工具执行只属于节点执行路径（run_agent）。")
    kwargs.pop("toolbox", None)
    steps = int(kwargs.get("max_steps") or 1)
    if steps != 1:
        raise AgentEngineError(f"run_chat 只跑一步，收到 max_steps={steps}；要循环请用 run_agent。")
    kwargs["max_steps"] = 1
    # toolbox 必须显式传：单步对话没有工具，但本地循环的签名要求这个关键字在位
    return await _run_local(toolbox=None, **kwargs)


def current_provider() -> str:
    """给日志/事件用的外部 provider 名（local 引擎下也报，方便排查没装上）。"""
    return provider_name()
