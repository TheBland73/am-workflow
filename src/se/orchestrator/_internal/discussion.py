"""DiscussionRunner: per-speech multi-round discussion (D-035 / D-050).

Internal only: drives one ``P-DISCUSSION`` task attempt by dispatching real
``discussion`` tickets, applies the deterministic termination rules, and
maintains the append-only ``artifacts/discussion.md`` artifact.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...runtime import (
    DISCUSSION_OUTPUT_SCHEMA,
    DISCUSSION_ROLES,
    discussion_system_prompt,
    validate_role_payload,
)
from .doc_contracts import _atomic_write

TRANSCRIPT_PLACEHOLDER = "第 1 轮讨论开始：无上一轮记录。"
_UTTERANCE = re.compile(r"^###\s+([a-z]+-R\d+)\s*$")
_ROUND = re.compile(r"^##\s+R(\d+)\s*$")
DispatchFn = Callable[[dict[str, Any], set[str]], Mapping[str, Any]]
GateFn = Callable[[], bool]
RoundSpeech = tuple[str, Mapping[str, Any]]


def _path(run_dir: Path) -> Path:
    return Path(run_dir) / "artifacts" / "discussion.md"


def _draft_header() -> str:
    stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return (
        "---\ndoc_id: discussion\ntype: discussion\ndoc_status: draft\n"
        "version: 00000000\ndepends_on: []\nauthor_role: orchestrator\n"
        f"created_at: {stamp}\n---\n\n"
    )


def current_transcript(run_dir: Path) -> str:
    try:
        text = _path(run_dir).read_text(encoding="utf-8")
    except OSError:
        return TRANSCRIPT_PLACEHOLDER
    return text.rstrip() if "### " in text else TRANSCRIPT_PLACEHOLDER


def build_prompt(
    idea: str, task_id: str, attempt_no: int, role: str, round_no: int, uid: str, transcript: str
) -> str:
    return (
        f"一句话想法：{idea.strip() or '（未提供）'}\n\n"
        f"票元数据：\n- task_id: {task_id}\n- attempt_no: {attempt_no}\n"
        f"- role: {role}\n- round: {round_no}\n- utterance_id: {uid}\n\n"
        f"discussion_transcript（当前讨论记录切片）：\n{transcript}\n\n"
        f"请以 {role} 身份提交第 {round_no} 轮发言（{uid}），只返回 payload JSON 对象。"
    )


def append_utterance(run_dir: Path, role: str, round_no: int, payload: Mapping[str, Any]) -> None:
    """Append one speech atomically; all earlier bytes stay unchanged."""
    path = _path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = _draft_header()
    has_round = any(
        (match := _ROUND.match(line)) is not None and match.group(1) == str(round_no)
        for line in text.splitlines()
    )
    lines = [f"### {role}-R{round_no}", "", f"claim: {payload['claim']}", "evidence:"]
    for item in payload["evidence"]:
        lines += [f"- ref: {item['ref']}", f"  quote: {item['quote']}"]
    response = payload["response_to"]
    lines += [
        f"risk: {payload['risk']}",
        f"response_to: {'null' if response is None else response}",
        f"stop: {'true' if payload['stop'] else 'false'}",
    ]
    head = "" if has_round else f"## R{round_no}\n\n"
    _atomic_write(path, text + head + "\n".join(lines) + "\n\n")


def parse_speeches(text: str) -> dict[str, dict[str, Any]]:
    speeches: dict[str, dict[str, Any]] = {}
    for chunk in re.split(r"(?m)^###\s+", text.replace("\r\n", "\n").replace("\r", "\n"))[1:]:
        uid, _, body = chunk.partition("\n")
        uid = uid.strip()
        if _UTTERANCE.match(f"### {uid}") is None:
            continue
        payload: dict[str, Any] = {"evidence": [], "response_to": None, "stop": False}
        for raw in body.splitlines():
            line = raw.rstrip()
            if line.startswith("claim:"):
                payload["claim"] = line.partition(":")[2].strip()
            elif line.startswith("- ref:"):
                payload["evidence"].append({"ref": line.partition(":")[2].strip()})
            elif line.strip().startswith("quote:") and payload["evidence"]:
                payload["evidence"][-1]["quote"] = line.partition(":")[2].strip()
            elif line.startswith("risk:"):
                payload["risk"] = line.partition(":")[2].strip()
            elif line.startswith("response_to:"):
                value = line.partition(":")[2].strip()
                payload["response_to"] = None if value == "null" else value
            elif line.startswith("stop:"):
                payload["stop"] = line.partition(":")[2].strip() == "true"
        if "claim" in payload and "risk" in payload:
            speeches[uid] = payload
    return speeches


def termination_reason(
    round_payloads: Sequence[Mapping[str, Any]], round_no: int, max_rounds: int
) -> str | None:
    if any(bool(payload.get("stop")) for payload in round_payloads):
        return "stop"
    if all(not str(payload.get("risk", "")).strip() for payload in round_payloads):
        return "no_risk"
    return "max_rounds" if round_no >= max_rounds else None


def open_questions_text(final_round: Sequence[RoundSpeech]) -> str:
    """Deterministically derive five-field open questions from final-round risks."""
    risks = [(role, payload) for role, payload in final_round if str(payload["risk"]).strip()]
    if not risks:
        return "无"
    positions = "；".join(
        f"{role}：{str(payload['claim']).strip()}" for role, payload in final_round
    )
    blocks: list[str] = []
    for role, payload in risks:
        risk = str(payload["risk"]).strip()
        claim = str(payload["claim"]).strip()
        blocks.append(
            "\n".join(
                [
                    f"- question: {risk}",
                    f"  positions: {positions}",
                    f"  default_choice: 先按 {role} 的主张推进（{claim}），保留该风险待复查",
                    "  recheck_trigger: 进入 P-REQUIREMENT 前",
                    "  rechecker: human",
                ]
            )
        )
    return "\n".join(blocks)


def _finalize(run_dir: Path, final_round: Sequence[RoundSpeech]) -> None:
    path = _path(run_dir)
    text = path.read_text(encoding="utf-8") if path.is_file() else _draft_header()
    text += f"## open_questions\n\n{open_questions_text(final_round)}\n"
    digest = hashlib.sha256(
        "\n".join(
            line.rstrip() for line in text.splitlines() if not line.startswith("version:")
        ).encode("utf-8")
    ).hexdigest()[:8]
    lines = [
        f"version: {digest}" if line.startswith("version:") else line for line in text.splitlines()
    ]
    _atomic_write(path, "\n".join(lines) + "\n")


class DiscussionRunner:
    """Drive one ``P-DISCUSSION`` task attempt over real speech tickets."""

    def __init__(
        self,
        *,
        run_dir: Path,
        idea: str,
        task_id: str,
        attempt_no: int,
        max_rounds: int,
        resume: bool,
        gate: GateFn,
        dispatch: DispatchFn,
    ) -> None:
        self._run_dir, self._idea, self._task_id = Path(run_dir), idea, task_id
        self._attempt_no, self._max_rounds = attempt_no, max(1, int(max_rounds))
        self._gate, self._dispatch = gate, dispatch
        path = _path(self._run_dir)
        if not resume or not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(path, _draft_header())
        self._speeches = parse_speeches(path.read_text(encoding="utf-8"))

    def _ticket(self, role: str, round_no: int, transcript: str) -> dict[str, Any]:
        uid = f"{role}-R{round_no}"
        return {
            "id": f"{self._task_id}-a{self._attempt_no}-{role}-R{round_no}",
            "task_id": self._task_id,
            "attempt_no": self._attempt_no,
            "node_id": "N_discussion",
            "kind": "discussion",
            "role": role,
            "executor": "direct",
            "status": "QUEUED",
            "input_hash": "",
            "evidence": {},
            "round": round_no,
            "utterance_id": uid,
            "idea": self._idea,
            "discussion_transcript": transcript,
            "system": discussion_system_prompt(role),
            "schema": DISCUSSION_OUTPUT_SCHEMA,
            "prompt": build_prompt(
                self._idea, self._task_id, self._attempt_no, role, round_no, uid, transcript
            ),
        }

    def run_attempt(self) -> str:
        for round_no in range(1, self._max_rounds + 1):
            completed: list[RoundSpeech] = []
            for role in DISCUSSION_ROLES:
                uid = f"{role}-R{round_no}"
                if (existing := self._speeches.get(uid)) is not None:
                    completed.append((role, existing))
                    continue
                if not self._gate():
                    return "PAUSED"
                ticket = self._ticket(role, round_no, current_transcript(self._run_dir))
                result = self._dispatch(ticket, set(self._speeches))
                raw_payload = result.get("payload")
                if not result.get("ok"):
                    return "FAIL_CONTRACT"
                try:
                    validate_role_payload(role, "discussion", raw_payload)
                except ValueError:
                    return "FAIL_CONTRACT"
                assert isinstance(raw_payload, Mapping)
                payload = dict(raw_payload)
                append_utterance(self._run_dir, role, round_no, payload)
                self._speeches[uid] = payload
                completed.append((role, payload))
            if termination_reason(
                [payload for _, payload in completed], round_no, self._max_rounds
            ):
                _finalize(self._run_dir, completed)
                return "PASS"
        return "FAIL_CONTRACT"
