"""Contracts domain package (G-72, D-105 / D-106): public API for rule contracts."""

from ._rules import (
    RULE_FILE_KEYS,
    RULE_SPECS,
    RuleCheckResult,
    RuleIssue,
    RuleSpec,
    check_rules,
    validate_rule_file,
)

__all__ = [
    "RULE_FILE_KEYS",
    "RULE_SPECS",
    "RuleCheckResult",
    "RuleIssue",
    "RuleSpec",
    "check_rules",
    "validate_rule_file",
]
