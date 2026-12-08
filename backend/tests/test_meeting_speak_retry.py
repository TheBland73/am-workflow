"""发言重试：瞬时失败原地重试，fatal 立刻抛，空正文也算可重试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.engine.runners.base import NodeFailureError
from app.meeting import calls


def _mtg() -> SimpleNamespace:
    return SimpleNamespace(run_id="r1", node_id=3, meeting_id=9,
                           ctx=SimpleNamespace(attempt_id=5))


def _result(content: str = '{"ok": true}') -> SimpleNamespace:
    return SimpleNamespace(content=content,
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1, cached_tokens=0))


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calls, "SPEAK_BACKOFF_S", 0.0)
    monkeypatch.setattr(calls, "SPEAK_RETRIES", 2)


async def _silent_emit(*args, **kwargs):
    return None


def test_retries_transient_failure_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[int] = []
    events: list[dict] = []

    async def fake_once(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("网关超时")
        return _result()

    async def fake_emit(run_id, event_type, node_id, payload):
        events.append({"type": event_type, "payload": payload})

    monkeypatch.setattr(calls, "_speak_once", fake_once)
    monkeypatch.setattr(calls, "emit", fake_emit)

    out = asyncio.run(calls._speak_with_retry(
        _mtg(), {"display_name": "架构师"}, model=object(), temperature=0.4,
        extra_messages=[], kind="speak", turn_kind="exchange"))

    assert out.content == '{"ok": true}'
    assert len(attempts) == 2
    assert events and events[0]["type"] == "node_log"
    assert "正在重试" in events[0]["payload"]["message"]
    assert events[0]["payload"]["level"] == "warn"


def test_gives_up_after_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    async def fake_once(*args, **kwargs):
        seen.append(1)
        raise ConnectionError("连接被重置")

    monkeypatch.setattr(calls, "_speak_once", fake_once)
    monkeypatch.setattr(calls, "emit", _silent_emit)

    with pytest.raises(ConnectionError):
        asyncio.run(calls._speak_with_retry(
            _mtg(), {"display_name": "评审"}, model=object(), temperature=0.2,
            extra_messages=[], kind="speak", turn_kind="review"))
    assert len(seen) == 3  # 首次 + 2 次重试


def test_fatal_node_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    async def fake_once(*args, **kwargs):
        seen.append(1)
        raise NodeFailureError("没有可用模型", fatal=True)

    monkeypatch.setattr(calls, "_speak_once", fake_once)
    monkeypatch.setattr(calls, "emit", _silent_emit)

    with pytest.raises(NodeFailureError):
        asyncio.run(calls._speak_with_retry(
            _mtg(), {"display_name": "主持人"}, model=object(), temperature=0.4,
            extra_messages=[], kind="speak", turn_kind="facilitator"))
    assert len(seen) == 1


def test_empty_content_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    seq = iter([calls.EmptyTurnError("模型返回了空正文"), _result("正文")])

    async def fake_once(*args, **kwargs):
        item = next(seq)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(calls, "_speak_once", fake_once)
    monkeypatch.setattr(calls, "emit", _silent_emit)

    out = asyncio.run(calls._speak_with_retry(
        _mtg(), {"display_name": "产品"}, model=object(), temperature=0.4,
        extra_messages=[], kind="speak", turn_kind="exchange"))
    assert out.content == "正文"
