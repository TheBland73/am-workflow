"""Unit: #38 discussion contracts and three-role discussion prompts."""

from __future__ import annotations

import pytest

from se.roles import load_roles
from se.runtime import (
    DISCUSSION_OUTPUT_SCHEMA,
    DISCUSSION_ROLES,
    discussion_system_prompt,
    planning_request,
    validate_role_payload,
)

pytestmark = pytest.mark.unit

PERSPECTIVES = {
    "pm": ("提案", "用户价值", "范围取舍"),
    "architect": ("可行性", "架构", "边界风险"),
    "planner": ("可执行性", "依赖顺序", "拆票代价"),
}


def _speech(role: str) -> dict[str, object]:
    return {
        "claim": f"{role} 的主张",
        "evidence": [{"ref": "docs/spec-execution.md#4.6", "quote": "一次发言 = 一次票派发"}],
        "risk": "",
        "response_to": None,
        "stop": role == "planner",
    }


def test_three_roles_declare_discussion_transcript_only_for_discussion() -> None:
    roles = load_roles()
    for code in DISCUSSION_ROLES:
        slices = {item.name: item for item in roles[code].inputs}
        assert "discussion_transcript" in slices, code
        assert slices["discussion_transcript"].only_for == "discussion", code
        assert {"ticket", "upstream"} <= set(slices), code


def test_discussion_prompts_are_isolated_and_carry_fixed_perspectives() -> None:
    roles = load_roles()
    prompts = set()
    for code in DISCUSSION_ROLES:
        text = discussion_system_prompt(code)
        assert text in roles[code].prompt
        prompts.add(text)
        for token in PERSPECTIVES[code]:
            assert token in text, (code, token)
        for token in (
            "claim",
            "evidence",
            "risk",
            "response_to",
            "stop",
            "files_modified: []",
            "evidence: []",
        ):
            assert token in text, (code, token)
        assert '"artifact": "discussion.md"' not in text
    assert len(prompts) == 3
    with pytest.raises(ValueError):
        discussion_system_prompt("coder")


def test_discussion_schema_is_strict() -> None:
    assert DISCUSSION_OUTPUT_SCHEMA["type"] == "object"
    assert DISCUSSION_OUTPUT_SCHEMA["additionalProperties"] is False
    assert set(DISCUSSION_OUTPUT_SCHEMA["required"]) == {
        "claim",
        "evidence",
        "risk",
        "response_to",
        "stop",
    }
    evidence = DISCUSSION_OUTPUT_SCHEMA["properties"]["evidence"]
    assert evidence["minItems"] == 1
    assert evidence["items"]["required"] == ["ref", "quote"]
    assert evidence["items"]["additionalProperties"] is False


@pytest.mark.parametrize("role", DISCUSSION_ROLES)
def test_validate_role_payload_accepts_valid_and_rejects_invalid(role: str) -> None:
    validate_role_payload(role, "discussion", _speech(role))
    validate_role_payload(role, "doc", {"artifact": "proposal.md", "content": "正文"})
    validate_role_payload(role, "doc", {"document": "正文"})

    invalid = _speech(role)
    invalid["claim"] = "   "
    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", invalid)

    invalid = _speech(role)
    invalid["evidence"] = []
    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", invalid)

    invalid = _speech(role)
    invalid["evidence"] = [{"ref": "r"}]
    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", invalid)

    invalid = _speech(role)
    invalid["stop"] = 1
    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", invalid)

    invalid = _speech(role)
    invalid["extra"] = True
    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", invalid)

    with pytest.raises(ValueError):
        validate_role_payload(role, "discussion", {"artifact": "proposal.md", "content": "x"})

    with pytest.raises(ValueError):
        validate_role_payload(role, "doc", {"artifact": "proposal.md", "content": "x", "extra": 1})


def test_existing_document_prompts_still_work() -> None:
    for task_id in (
        "P-PROPOSAL",
        "P-REQUIREMENT",
        "P-SPEC",
        "P-DESIGN",
        "P-TEST",
        "P-TASK",
    ):
        request = planning_request(task_id, idea="contract regression")
        assert request["system"].strip()
        assert request["prompt"].strip()
        assert request["schema"]["required"] == ["artifact", "content"]
