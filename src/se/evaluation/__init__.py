"""Evaluation domain package (spec-evaluation §10.1): public API only."""

from ._internal.models import CHECKLIST_VERSION, EVALUATION_SEATS, HUMAN_DECISION_TYPES
from ._internal.models import MAX_REVISIONS, POLICY_VERSION, REASON_CODES, REPORT_TEMPLATE_VERSION
from ._internal.models import EvaluationContractError, ImmutabilityError
from ._internal.models import SCHEMA_VERSIONS, SEAT_LABELS
from ._internal.models import canonical_hash, content_hash
from ._internal.models import default_evaluation_plan, validate_record, version_of
from ._internal.prompts import GOAL_OUTPUT_SCHEMA, REVIEW_OUTPUT_SCHEMA
from ._internal.prompts import REVISION_AUTHOR_OUTPUT_SCHEMA
from ._internal.prompts import author_revision_request, evaluator_system_prompt, goal_request
from ._internal.report import EvaluationReportError, render_evaluation_report
from ._internal.rules import build_revision_request, decide_round
from ._internal.rules import validate_review_against_request
from ._internal.runner import EvaluationRunner, freeze_goal_snapshot
from ._internal.runner import freeze_proposal_snapshot, load_goal_snapshot
from ._internal.runner import resolve_accepted_proposal

__all__ = [
    "CHECKLIST_VERSION",
    "EVALUATION_SEATS",
    "GOAL_OUTPUT_SCHEMA",
    "HUMAN_DECISION_TYPES",
    "MAX_REVISIONS",
    "POLICY_VERSION",
    "REASON_CODES",
    "REPORT_TEMPLATE_VERSION",
    "REVIEW_OUTPUT_SCHEMA",
    "REVISION_AUTHOR_OUTPUT_SCHEMA",
    "SCHEMA_VERSIONS",
    "SEAT_LABELS",
    "EvaluationContractError",
    "EvaluationReportError",
    "EvaluationRunner",
    "ImmutabilityError",
    "author_revision_request",
    "build_revision_request",
    "canonical_hash",
    "content_hash",
    "decide_round",
    "default_evaluation_plan",
    "freeze_goal_snapshot",
    "freeze_proposal_snapshot",
    "load_goal_snapshot",
    "render_evaluation_report",
    "resolve_accepted_proposal",
    "evaluator_system_prompt",
    "goal_request",
    "validate_record",
    "validate_review_against_request",
    "version_of",
]
