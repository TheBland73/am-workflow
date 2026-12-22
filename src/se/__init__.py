"""se：本系统运行层的 Python 包（G-72 领域包，包根即公开 API）。"""

from __future__ import annotations

import os
import shutil
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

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
    capabilities_to_harness_args,
    harness_names,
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


def _binary_exists(token: str) -> bool:
    """Whether *token* resolves through PATH/PATHEXT or is an existing file."""
    return shutil.which(token) is not None or Path(token).is_file()


def _harness_executor(config: Config) -> CliAgentExecutor:
    """Build the CLI carrier from ``[harness]``.

    ``harness.default`` selects the ``<name>_bin`` / ``<name>_args`` config slot.
    Whether that executable is a *registered* harness is decided by the runtime
    registry (G-75: ``claude`` / ``pi`` / ``dsh``), never by a second name list
    here: a registered executable keeps its headless flags and the stdin-prompt
    contract, with ``_args`` appended. Any other executable is the operator's
    explicit argv, whose input path is appended last.

    The carrier is always injected, even when ``_args`` is empty: the coding
    phase is guarded on ``self._executor is not None`` (orchestrator §4.5), so
    returning ``None`` here would silently skip every coding ticket (15c).
    """
    harness = config.harness
    binary = getattr(harness, f"{harness.default}_bin", None)
    args = getattr(harness, f"{harness.default}_args", None)
    if binary is None or args is None:
        raise ValueError(
            f"未注册 harness：{harness.default!r}（已注册：{'、'.join(harness_names())}）"
        )
    timeout_s = float(config.timeouts.coding_s)
    coder = load_roles()["coder"]
    capabilities = coder.capabilities
    # Validate the role vocabulary before classifying the harness error: an
    # invalid coder capability must raise here instead of being mistaken for the
    # explicit-argv branch below.
    capabilities_to_harness_args(harness.default, capabilities)
    # #153 / D-115: ``role.model.cli`` is namespaced by the harness the role
    # declares (``coder.harness``). When ``[harness] default`` switches the CLI
    # carrier to another harness (e.g. pi while the roles still declare claude),
    # the other harness' model name must not be injected: the target harness
    # uses its own default model and the operator may override it via
    # ``<name>_args`` (e.g. ``pi_args = ["--model", "deepseek-flash"]``).
    model = coder.model if coder.harness == harness.default else None
    try:
        # A registered harness must keep its registry flags and the stdin prompt;
        # ``_args`` only extends the argv. The coder role's capabilities map to
        # the harness-native flags (#26 / D-025 / #153) and its ``model.cli``
        # becomes ``--model`` when the harness has a model flag (#27).
        return CliAgentExecutor(
            binary,
            harness_args=args,
            timeout_s=timeout_s,
            capabilities=capabilities,
            model=model,
        )
    except ValueError:
        # ``harness.<name>_bin = <python>`` style fake harness: explicit argv.
        # Capabilities and model are harness-native flags, so this branch keeps
        # the plain operator argv unchanged.
        if not _binary_exists(binary):
            # #153: a non-registered, missing executable is a missing harness,
            # not an explicit argv; report it with the registered name and the
            # ``harness.<name>_bin`` hint before any run directory exists.
            from .runtime._internal.harness_registry import probe_harness

            probe_harness(harness.default, binary)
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
        return PlanningExecutor()
    timeout_s = float(config.model.request_timeout_s)
    model = config.model
    max_tokens = int(model.max_tokens)
    if _selected_provider(config) == "openai":
        key_env = model.api_key_env
        return OpenAICompatibleExecutor(
            api_key=os.environ.get(key_env) if key_env is not None else None,
            base_url=model.base_url,
            model=model.name or "gpt-4o-mini",
            timeout_s=timeout_s,
            max_tokens=max_tokens,
        )
    key_env = model.api_key_env
    return DirectModelExecutor(
        api_key=os.environ.get(key_env) if key_env is not None else None,
        base_url=model.base_url,
        model=model.name or "claude-opus-5-5",
        timeout_s=timeout_s,
        max_tokens=max_tokens,
    )


def run(
    idea: str,
    *,
    config: Config | None = None,
    runs_dir: str | Path | None = None,
    wait_for_control: bool = False,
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
    ``config.paths.runs_dir``. ``wait_for_control=True`` enters the resident
    control-polling mode (#33); the default keeps the immediate-return behavior.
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
    if wait_for_control:
        return orchestrator.run_to_completion(idea, wait_for_control=True)
    return orchestrator.run_to_completion(idea)


__all__ = ["__version__", "run"]
