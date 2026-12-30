"""Unit: author revision prompts bind exact deterministic response fields (#73)."""

from __future__ import annotations

import json

import pytest

from se.evaluation import author_revision_request

pytestmark = pytest.mark.unit


def _request(round_no: int, evaluation_id: str) -> dict[str, object]:
    return {
        "evaluation_id": evaluation_id,
        "cycle_id": "ecycle-0001",
        "round_no": round_no,
    }


def test_automatic_second_revision_binds_round_two_and_null_human_decision() -> None:
    revision_request = {"items": [{"finding_id": "eval-0002/requirement/F01"}]}
    result = author_revision_request(
        idea="测试",
        request=_request(2, "eval-0002"),
        revision_request=revision_request,
        prior_proposal_text="原方案",
        new_revision_id="proposal-0001-r3",
    )
    prompt = result["prompt"]
    assert "【输出绑定" in prompt
    assert '"evaluation_id": "eval-0002"' in prompt
    assert '"cycle_id": "ecycle-0001"' in prompt
    assert '"round_no": 2' in prompt
    assert '"proposal_revision_id": "proposal-0001-r3"' in prompt
    assert '"human_decision_id": null' in prompt
    assert '"eval-0002/requirement/F01"' in prompt
    assert "不得照抄占位符或沿用旧轮次/旧评价编号" in prompt


def test_human_requested_revision_binds_human_decision_id() -> None:
    human_decision = {
        "human_decision_id": "hd-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "decision": "request_revision",
        "required_changes": ["修复"],
    }
    result = author_revision_request(
        idea="测试",
        request=_request(1, "eval-0001"),
        revision_request={"items": [{"finding_id": "eval-0001/requirement/F01"}]},
        human_decision=human_decision,
        prior_proposal_text="原方案",
        new_revision_id="proposal-0001-r2",
    )
    prompt = result["prompt"]
    bound = {
        "schema_version": "se.evaluation.author_response.v1",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "proposal_revision_id": "proposal-0001-r2",
        "human_decision_id": "hd-0001",
    }
    assert json.dumps(bound, ensure_ascii=False, sort_keys=True) in prompt
    assert '"eval-0001/requirement/F01"' in prompt


def test_human_only_revision_without_revision_request_does_not_require_empty_items() -> None:
    human_decision = {
        "human_decision_id": "hd-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "decision": "request_revision",
        "required_changes": ["修复"],
    }
    prompt = author_revision_request(
        idea="测试",
        request=_request(1, "eval-0001"),
        human_decision=human_decision,
        prior_proposal_text="原方案",
        new_revision_id="proposal-0001-r2",
    )["prompt"]
    assert "items 至少 1 项" in prompt
    assert "覆盖：[]" not in prompt
    assert '"human_decision_id": "hd-0001"' in prompt
    assert "不得添加未声明字段" in prompt
