"""se：本系统运行层的 Python 包（G-72 领域包，包根即公开 API）。"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable, Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .config import Config, load_config
from .orchestrator import Orchestrator
from .probe import ProbeRunner
from .roles import load_roles
from .runtime import (
    CliAgentExecutor,
    DirectModelExecutor,
    ExecutorAdapter,
    OpenAICompatibleExecutor,
    PlanningExecutor,
    capabilities_to_claude_args,
)


def _version_from_pyproject() -> str | None:
    """源码树 / 可编辑安装直接读 ``pyproject.toml``，与构建元数据同源。"""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if not pyproject.is_file():
        return None
    with pyproject.open("rb") as stream:
        return str(tomllib.load(stream)["project"]["version"])


def _read_version() -> str:
    pyproject_version = _version_from_pyproject()
    if pyproject_version is not None:
        return pyproject_version
    try:
        return version("se")
    except PackageNotFoundError as exc:
        raise RuntimeError("无法确定 se 版本：缺少 pyproject.toml 与安装元数据") from exc


__version__ = _read_version()


def _harness_executor(config: Config) -> CliAgentExecutor:
    """Build the CLI carrier from ``[harness]``.

    ``harness.default`` selects the ``<name>_bin`` / ``<name>_args`` config slot.
    Whether that executable is a *registered* harness is decided by the runtime
    registry (G-75), never by a second name list here: a registered executable
    keeps its headless flags and the stdin-prompt contract, with ``_args``
    appended. Any other executable is the operator's explicit argv, whose input
    path is appended last.

    The carrier is always injected, even when ``_args`` is empty: the coding
    phase is guarded on ``self._executor is not None`` (orchestrator §4.5), so
    returning ``None`` here would silently skip every coding ticket (15c).
    """
    harness = config.harness
    rc = config.roles
    roles = load_roles(
        root=config.paths.roles_dir if config.paths.roles_dir != "roles" else None,
        default_harness=harness.default,
        variants_root=rc.variants_dir,
        enabled_variants=rc.enabled,
    )
    coder_name = rc.coding_role or "coder"
    coder = roles.get(coder_name)
    if coder is None:
        raise ValueError(f"未定义编码角色：{coder_name!r}")
    if coder.executor != "cli":
        raise ValueError(
            f"编码角色 {coder_name!r} 的 executor 必须是 'cli'，当前为 {coder.executor!r}"
        )
    harness_name = harness.default
    if rc.coding_role is not None and coder.harness and coder.harness != roles["coder"].harness:
        harness_name = coder.harness
    binary = getattr(harness, f"{harness_name}_bin", None)
    args = getattr(harness, f"{harness_name}_args", None)
    if binary is None or args is None:
        raise ValueError(f"未注册 harness：{harness_name!r}")
    timeout_s = float(config.timeouts.coding_s)
    capabilities = coder.capabilities
    # Validate the role vocabulary before classifying the harness error: an
    # invalid coder capability must raise here instead of being mistaken for the
    # explicit-argv branch below.
    capabilities_to_claude_args(capabilities)
    try:
        # A registered harness (``claude``) must keep its registry flags and the
        # stdin prompt; ``_args`` only extends the argv. The coder role's
        # capabilities map to ``--allowedTools`` (#26 / D-025) and its
        # ``model.cli`` becomes ``--model`` (#27).
        return CliAgentExecutor(
            binary,
            harness_args=args,
            timeout_s=timeout_s,
            capabilities=capabilities,
            model=coder.model,
        )
    except ValueError:
        # ``harness.claude_bin = <python>`` style fake harness: explicit argv.
        # Capabilities and model are claude-native flags, so this branch keeps
        # the plain operator argv unchanged.
        return CliAgentExecutor((binary, *args), timeout_s=timeout_s)


_MODEL_PROVIDERS = frozenset({"anthropic", "openai"})


def _selected_provider(config: Config) -> str:
    """Pick the protocol adapter: env override wins, then ``model.provider``.

    ``SE_MODEL_PROVIDER`` exists so an operator can switch protocols without
    editing ``se.toml``; the two switches coexist (D-100).
    """
    override = os.environ.get("SE_MODEL_PROVIDER", "").strip().lower()
    provider = override or config.model.provider
    if provider not in _MODEL_PROVIDERS:
        raise ValueError(
            f"未知 provider：{provider!r}（model.provider / SE_MODEL_PROVIDER "
            "只能是 anthropic 或 openai）"
        )
    return provider


class _OfflineDirect(PlanningExecutor):
    """Allow offline ``PlanningExecutor`` to answer review role variants deterministically."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("node_id") == "N_review":
            ticket = {**ticket, "role": "reviewer"}
        return super().run(ticket, run_dir, on_start=on_start)


def _direct_executor(config: Config) -> ExecutorAdapter:
    """Use the real model provider when the operator opts in (D-092 / D-100).

    ``SE_PROVIDER=1`` is the explicit switch: a bare ``ANTHROPIC_BASE_URL`` is
    already present in some host environments (e.g. Claude Code), so it cannot
    distinguish production from a test that wants the deterministic skeleton.
    With the switch on, ``model.provider`` / ``SE_MODEL_PROVIDER`` selects the
    protocol adapter: ``anthropic`` keeps ``DirectModelExecutor`` (its defaults
    still read ``ANTHROPIC_BASE_URL`` / ``ANTHROPIC_API_KEY``), ``openai`` uses
    ``OpenAICompatibleExecutor``. Without the switch the run keeps
    ``PlanningExecutor``.
    """
    enabled = os.environ.get("SE_PROVIDER", "").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return _OfflineDirect()
    timeout_s = float(config.model.request_timeout_s)
    model = config.model
    if _selected_provider(config) == "openai":
        key_env = model.api_key_env
        return OpenAICompatibleExecutor(
            api_key=os.environ.get(key_env) if key_env is not None else None,
            base_url=model.base_url,
            model=model.name or "gpt-4o-mini",
            timeout_s=timeout_s,
        )
    key_env = model.api_key_env
    return DirectModelExecutor(
        api_key=os.environ.get(key_env) if key_env is not None else None,
        base_url=model.base_url,
        model=model.name or "claude-opus-5-5",
        timeout_s=timeout_s,
    )


def run(
    idea: str,
    *,
    config: Config | None = None,
    runs_dir: str | Path | None = None,
) -> Path:
    """Create one run instance (G-29), freeze its graph (D-043), and finish it.

    Tickets for the frozen planning task items are dispatched in order; once every
    task is ``DONE`` via a ``PASS`` attempt the changelog pair is generated, the
    run is marked ``completed``, and ``manifest.sealed_at`` is written last
    (D-046 / D-057, spec-infra §1.4).

    The sealed coding task items are then executed by the configured CLI carrier
    (``CliAgentExecutor``) in an isolated cwd, with the gate run by
    ``ProbeRunner`` in that same cwd. The carrier is always injected from
    ``[harness]`` (15c); the default is the registered ``claude`` harness.

    ``config`` defaults to ``load_config()``; ``runs_dir`` overrides
    ``config.paths.runs_dir``.
    """
    config = config if config is not None else load_config()
    orchestrator = Orchestrator(
        runs_dir,
        config=config,
        versions={"se": __version__},
        executor=_harness_executor(config),
        direct_executor=_direct_executor(config),
        probe=ProbeRunner(timeout_s=float(config.timeouts.probe_s)),
        doc_verify=PlanningExecutor.verify,
    )
    return orchestrator.run_to_completion(idea)


__all__ = ["__version__", "run"]
