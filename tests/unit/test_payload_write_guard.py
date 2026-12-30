"""Unit: #41 contract/validation failures must not write executor document payloads.

Only package-root public entries are imported (``se.orchestrator.Orchestrator`` /
``se.runtime.PlanningExecutor``); every assertion observes public run-directory
files, state.json and events.jsonl.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit

SENTINEL = "SENTINEL-41"
GHOST_OVERWRITE = "GHOST-OVERWRITE"
INVALID_A = "41-INVALID-SPEECH-A"
INVALID_B = "41-INVALID-SPEECH-B"
EXPLODE_MSG = "41 payload iteration exploded"


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _invalid_speech(marker: str) -> dict[str, Any]:
    return {
        "claim": marker,
        "evidence": [],
        "risk": "",
        "response_to": None,
        "stop": "not-a-boolean",
        "artifact": "ghost.md",
        "content": GHOST_OVERWRITE,
    }


def _run_discussion(tmp_path: Path, executor: PlanningExecutor) -> Path:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=executor,
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    return orchestrator.run_to_completion("discussion unit #41")


class _InvalidOnceGhostExecutor(PlanningExecutor):
    def __init__(self) -> None:
        self._injected = False
        self.calls = 0

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        self.calls += 1
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if self._injected:
            return outcome
        self._injected = True
        artifacts = Path(run_dir) / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "ghost.md").write_text(SENTINEL, encoding="utf-8")
        result = dict(outcome["result"])
        result["payload"] = _invalid_speech(INVALID_A)
        return dict(outcome, result=result)


class _AlwaysInvalidGhostExecutor(PlanningExecutor):
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        outcome = super().run(ticket, run_dir, on_start=on_start)
        result = dict(outcome["result"])
        result["payload"] = _invalid_speech(INVALID_B)
        return dict(outcome, result=result)


class _ExplodingPayload(dict[str, Any]):
    def __iter__(self) -> Any:
        raise RuntimeError(EXPLODE_MSG)


class _ValidatorRaisingExecutor(PlanningExecutor):
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("kind") != "discussion":
            return super().run(ticket, run_dir, on_start=on_start)
        outcome = super().run(ticket, run_dir, on_start=on_start)
        result = dict(outcome["result"])
        result["payload"] = _ExplodingPayload(
            {
                "claim": "41 valid-looking speech",
                "evidence": [{"ref": "docs/spec-execution.md#4.6", "quote": "quote"}],
                "risk": "",
                "response_to": None,
                "stop": False,
                "artifact": "ghost.md",
                "content": GHOST_OVERWRITE,
            }
        )
        return dict(outcome, result=result)


class _StaticPayloadExecutor:
    def __init__(self, payload: Mapping[str, Any]) -> None:
        self._payload = dict(payload)

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del ticket, run_dir, on_start
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": dict(self._payload),
                "self_report": "41 static payload",
            },
        }


def _run_seeded_doc(tmp_path: Path, payload: Mapping[str, Any]) -> tuple[Path, Mapping[str, Any]]:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        executor=_StaticPayloadExecutor(payload),
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.start(
        "41 doc payload",
        tickets=[
            {
                "id": "T41-a1-N_doc",
                "task_id": "T41",
                "attempt_no": 1,
                "node_id": "N_doc",
                "kind": "doc",
                "role": "pm",
                "executor": "direct",
            }
        ],
    )
    result = orchestrator.run_once()
    assert result is not None
    return run_dir, result


def test_invalid_discussion_payload_preserves_existing_ghost_sentinel(tmp_path: Path) -> None:
    executor = _InvalidOnceGhostExecutor()
    run_dir = _run_discussion(tmp_path, executor)

    ghost = run_dir / "artifacts" / "ghost.md"
    assert ghost.is_file(), "#41 artifacts/ghost.md 不存在"
    assert ghost.read_text(encoding="utf-8") == SENTINEL, "#41 既有 ghost.md 哨兵被无效发言覆盖"

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    task = next(item for item in state["tasks"] if item["id"] == "P-DISCUSSION")
    assert task["status"] == "DONE" and task["attempt"] == 2
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT", "PASS"]
    tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
    assert [item["attempt_no"] for item in tickets] == [1, 2, 2, 2]
    assert [item["status"] for item in tickets] == ["FAILED", "DONE", "DONE", "DONE"]
    events = _events(run_dir)
    retries = [
        event
        for event in events
        if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-DISCUSSION"
    ]
    assert len(retries) == 1 and retries[0]["attempt"] == 2
    assert state["status"] == "completed"
    assert any(event.get("event") == "run_completed" for event in events)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("sealed_at")
    text = (run_dir / "artifacts" / "discussion.md").read_text(encoding="utf-8")
    assert INVALID_A not in text
    assert executor.calls == 4


def test_invalid_discussion_payload_does_not_create_ghost_artifact(tmp_path: Path) -> None:
    run_dir = _run_discussion(tmp_path, _AlwaysInvalidGhostExecutor())

    assert not (run_dir / "artifacts" / "ghost.md").exists(), "#41 无效发言不应新增 ghost.md"
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "needs_human"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("sealed_at") is None
    task = next(item for item in state["tasks"] if item["id"] == "P-DISCUSSION")
    assert task["status"] == "NEEDS_HUMAN"
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT"] * 3
    tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
    assert [item["attempt_no"] for item in tickets] == [1, 2, 3]
    assert [item["status"] for item in tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"]
    events = _events(run_dir)
    retries = [
        event
        for event in events
        if event.get("event") == "retry_scheduled" and event.get("task_id") == "P-DISCUSSION"
    ]
    assert [event["attempt"] for event in retries] == [2, 3]
    assert not any(event.get("event") == "run_completed" for event in events)
    assert not (run_dir / "artifacts" / "discussion.md").exists()


def test_validator_exception_skips_payload_write(tmp_path: Path) -> None:
    run_dir = _run_discussion(tmp_path, _ValidatorRaisingExecutor())

    assert not (run_dir / "artifacts" / "ghost.md").exists(), "#41 validator 抛异常时不应落盘"
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "needs_human"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("sealed_at") is None
    task = next(item for item in state["tasks"] if item["id"] == "P-DISCUSSION")
    assert [attempt["outcome"] for attempt in task["attempts"]] == ["FAIL_CONTRACT"] * 3
    tickets = [item for item in state["tickets"] if item.get("kind") == "discussion"]
    assert all(EXPLODE_MSG in str(item.get("error")) for item in tickets)


def test_planning_executor_document_payload_still_writes_artifacts(tmp_path: Path) -> None:
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion("41 planning document shape")

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("sealed_at")
    proposal = (run_dir / "artifacts" / "proposal.md").read_text(encoding="utf-8")
    assert "## Context" in proposal and "doc_id: proposal" in proposal
    requirement = (run_dir / "artifacts" / "requirement.md").read_text(encoding="utf-8")
    assert "## 背景与目标" in requirement


def test_document_content_payload_writes_exact_content(tmp_path: Path) -> None:
    content = "# 41 content\nbody line\n"
    run_dir, result = _run_seeded_doc(tmp_path, {"artifact": "c-content.md", "content": content})

    assert result["status"] == "DONE" and result["outcome"] == "PASS"
    target = run_dir / "artifacts" / "c-content.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("artifact", ["../evil.md", "notes.txt"])
def test_invalid_artifact_name_rejected_without_write(tmp_path: Path, artifact: str) -> None:
    run_dir, result = _run_seeded_doc(tmp_path, {"artifact": artifact, "content": "EVIL-41"})

    assert result["status"] == "FAILED" and result["outcome"] == "FAIL_CONTRACT"
    assert result["error"] == "executor payload has an invalid artifact name"
    leaked = [
        path for path in run_dir.rglob("*") if path.is_file() and path.name == Path(artifact).name
    ]
    assert not leaked, f"#41 非法 artifact {artifact!r} 不应写文件：{leaked}"


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"artifact": "bad.md", "content": 123}, "executor payload content must be a string"),
        ({"artifact": "bad.md", "document": 123}, "executor payload document must be a string"),
    ],
)
def test_non_string_content_or_document_rejected_without_write(
    tmp_path: Path, payload: Mapping[str, Any], error: str
) -> None:
    run_dir, result = _run_seeded_doc(tmp_path, payload)

    assert result["status"] == "FAILED" and result["outcome"] == "FAIL_CONTRACT"
    assert result["error"] == error
    assert not (run_dir / "artifacts" / "bad.md").exists()
