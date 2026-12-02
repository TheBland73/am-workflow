"""Harness 适配层的 resume：把契约里的 GateDecision 翻给旧内核的门流程。

这组用例不碰数据库：把 `app.engine.gates.get_gate` 与 `app.engine.orchestrator.orchestrator`
换成探针，验证的是**翻译与守卫**这一层，而不是门本身的级联逻辑（那由 `backend/tests/test_gates.py`
与 `backend/tests/test_golden_path.py` 守）。

本仓的 pytest 没开 `asyncio_mode`，所以每个用例是同步函数 + `asyncio.run()` 壳。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
for _rel in ("packages/py/contracts/src", "packages/py/harness/src"):
    _path = str(_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from am_contracts import GateDecision, HarnessError  # noqa: E402
from am_harness.legacy import LegacyHarness  # noqa: E402


class _FakeOrchestrator:
    """只记下 decide_gate 收到了什么。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def decide_gate(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"run_id": "run-1", "gate_id": kwargs["gate_id"]}


@pytest.fixture()
def probe(monkeypatch: pytest.MonkeyPatch) -> tuple[LegacyHarness, _FakeOrchestrator]:
    from app.engine import gates as gates_mod
    from app.engine import orchestrator as orch_mod

    fake = _FakeOrchestrator()
    monkeypatch.setattr(orch_mod, "orchestrator", fake)
    monkeypatch.setattr(
        gates_mod,
        "get_gate",
        lambda gate_id: {"id": gate_id, "run_id": "run-1", "kind": "accept", "status": "open"},
    )
    return LegacyHarness(), fake


def test_resume_forwards_approve_to_the_old_gate_flow(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume("run-1", GateDecision(gate_id=7, action="approve"))

    asyncio.run(run())

    assert fake.calls == [
        {
            "gate_id": 7,
            "action": "approve",
            "feedback": None,
            "target_node": None,
            "decided_by": "harness",
            "artifact_body": None,
            "artifact_kind": None,
        }
    ]


def test_resume_keeps_the_reject_payload(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume(
            "run-1",
            GateDecision(gate_id=9, action="reject", feedback="验收条没覆盖离线场景", target_node="T2"),
        )

    asyncio.run(run())

    assert fake.calls[0]["action"] == "reject"
    assert fake.calls[0]["feedback"] == "验收条没覆盖离线场景"
    assert fake.calls[0]["target_node"] == "T2"


def test_edit_and_approve_becomes_approve_with_the_new_body(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume(
            "run-1",
            GateDecision(
                gate_id=11,
                action="edit_and_approve",
                edited_body="改过的验收条",
                artifact_kind="acceptance",
            ),
        )

    asyncio.run(run())

    call = fake.calls[0]
    assert call["action"] == "approve"
    assert call["artifact_body"] == "改过的验收条"
    assert call["artifact_kind"] == "acceptance"


def test_edited_body_without_kind_is_refused(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume("run-1", GateDecision(gate_id=11, action="approve", edited_body="正文"))

    with pytest.raises(HarnessError, match="artifact_kind"):
        asyncio.run(run())

    assert fake.calls == []


def test_gate_from_another_run_is_refused(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume("run-2", GateDecision(gate_id=7, action="approve"))

    with pytest.raises(HarnessError, match="不一致"):
        asyncio.run(run())

    assert fake.calls == []


def test_missing_gate_is_refused(probe, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.engine import gates as gates_mod

    harness, fake = probe
    monkeypatch.setattr(gates_mod, "get_gate", lambda gate_id: None)

    async def run() -> None:
        await harness.resume("run-1", GateDecision(gate_id=404, action="approve"))

    with pytest.raises(HarnessError, match="不存在"):
        asyncio.run(run())

    assert fake.calls == []


def test_delegate_is_refused_with_a_pointer_to_the_route(probe) -> None:
    harness, fake = probe

    async def run() -> None:
        await harness.resume("run-1", GateDecision(gate_id=7, action="delegate"))

    with pytest.raises(HarnessError, match="delegate"):
        asyncio.run(run())

    assert fake.calls == []


def test_old_kernel_errors_become_harness_errors(probe, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.engine import orchestrator as orch_mod

    harness, _fake = probe

    class _Boom:
        async def decide_gate(self, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("门已处理")

    monkeypatch.setattr(orch_mod, "orchestrator", _Boom())

    async def run() -> None:
        await harness.resume("run-1", GateDecision(gate_id=7, action="approve"))

    with pytest.raises(HarnessError, match="门已处理"):
        asyncio.run(run())


def test_recover_does_not_double_run_startup_recovery(probe) -> None:
    harness, _fake = probe

    report = asyncio.run(harness.recover())

    assert report.runs_scanned == 0
    assert any("lifespan" in note for note in report.notes)
