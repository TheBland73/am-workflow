"""Runtime domain package (G-72): ports plus implementations (G-33)."""

from ._fakes import ExecutorAdapter, FakeCliHarness, FakeProvider, ModelProvider
from ._internal.capabilities import capabilities_to_claude_args, capabilities_to_harness_args
from ._internal.cli_agent import CliAgentExecutor
from ._internal.direct_model import DirectModelExecutor, ProviderError
from ._internal.discussion_contract import (
    DISCUSSION_OUTPUT_SCHEMA,
    DISCUSSION_ROLES,
    discussion_system_prompt,
    validate_role_payload,
)
from ._internal.harness_registry import HarnessError, harness_names
from ._internal.openai_model import OpenAICompatibleExecutor
from ._internal.planning import PlanningExecutor
from ._internal.planning_prompts import PLANNING_OUTPUT_SCHEMA, planning_request

__all__ = [
    "CliAgentExecutor",
    "DISCUSSION_OUTPUT_SCHEMA",
    "DISCUSSION_ROLES",
    "DirectModelExecutor",
    "HarnessError",
    "capabilities_to_claude_args",
    "capabilities_to_harness_args",
    "discussion_system_prompt",
    "ExecutorAdapter",
    "FakeCliHarness",
    "FakeProvider",
    "harness_names",
    "ModelProvider",
    "OpenAICompatibleExecutor",
    "PLANNING_OUTPUT_SCHEMA",
    "PlanningExecutor",
    "ProviderError",
    "planning_request",
    "validate_role_payload",
]
