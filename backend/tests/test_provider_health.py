"""选模型时的健康排序：连不上的供应商与本机 Mock 不该抢到第一位。

这条规矩针对的现场事故：新加了真实供应商的 key，组会却一直报「无法连接供应商」——
因为开发期留下的 Mock 供应商（127.0.0.1:8100）模型 id 更小，永远排在候选第一位，
而它根本没有进程在跑。排序把（失联 → 显式绑定 → 本机地址 → id）串起来，两件事都不再发生。
"""
from __future__ import annotations

import time

import pytest

from app.db.base import init_db, session_scope
from app.db.models import AgentTemplate, ModelEntry, ProviderConfig
from app.engine.templates import seed_defaults
from app.llm import health
from app.llm.pool import is_loopback_base_url, pool

REMOTE_URL = "https://api.example.com/v1"
LOCAL_URL = "http://127.0.0.1:8100/v1"


@pytest.fixture(autouse=True)
def _clean_health():
    health.reset()
    yield
    health.reset()


def _provider(name: str, base_url: str, *, enabled: bool = True) -> int:
    with session_scope() as s:
        row = ProviderConfig(name=name, protocol="openai_chat", base_url=base_url,
                             api_key_enc=None, extra_headers={}, timeout_s=60,
                             max_concurrency=4, enabled=enabled)
        s.add(row)
        s.flush()
        return row.id


def _model(provider_id: int, model_name: str, *, enabled: bool = True) -> int:
    with session_scope() as s:
        row = ModelEntry(provider_id=provider_id, model_name=model_name,
                         display_name=model_name, context_window=32768,
                         max_output_tokens=4096, enabled=enabled)
        s.add(row)
        s.flush()
        return row.id


def _drop(provider_ids: list[int]) -> None:
    with session_scope() as s:
        for provider_id in provider_ids:
            row = s.get(ProviderConfig, provider_id)
            if row is not None:
                s.delete(row)


def test_health_cooldown_expires_and_ok_clears() -> None:
    assert health.is_down(LOCAL_URL) is False
    health.mark_down(LOCAL_URL, seconds=0.05)
    assert health.is_down(LOCAL_URL) is True
    # 大小写、结尾斜杠不影响同一台供应商
    assert health.is_down("HTTP://127.0.0.1:8100/v1/") is True
    time.sleep(0.06)
    assert health.is_down(LOCAL_URL) is False
    health.mark_down(LOCAL_URL)
    assert health.is_down(LOCAL_URL) is True
    health.mark_ok(LOCAL_URL)
    assert health.is_down(LOCAL_URL) is False
    # 空地址不记：没配置就没有可怪的对象
    health.mark_down(None)
    health.mark_down("")
    assert health.is_down(None) is False


def test_loopback_detection() -> None:
    for url in ("http://127.0.0.1:8100/v1", "http://localhost:8000/v1",
                "https://127.0.0.1/v1", "http://[::1]:9000/v1"):
        assert is_loopback_base_url(url) is True
    for url in (REMOTE_URL, "https://api.deepseek.com/v1", "", None, "not a url"):
        assert is_loopback_base_url(url) is False


def test_pick_prefers_remote_over_loopback_even_with_larger_id() -> None:
    init_db()
    local_provider = _provider("Sort Local Mock", LOCAL_URL)
    remote_provider = _provider("Sort Remote", REMOTE_URL)
    local_model = _model(local_provider, "local-fast")
    remote_model = _model(remote_provider, "remote-chat")
    try:
        candidates = pool.role_model_candidates("facilitator")
        ids = [model.id for model in candidates]
        # 本机模型 id 更小，但远端供应商的模型要排在前面
        assert local_model < remote_model
        assert ids.index(remote_model) < ids.index(local_model)
        # 库里可能还有别的供应商（预置的、跑别的用例留下的），这里只要求首位不是本机那个
        assert candidates[0].id == pool.pick_role_model("facilitator").id
        assert candidates[0].id != local_model
    finally:
        _drop([local_provider, remote_provider])


def test_failed_provider_moves_to_the_back_and_recovers() -> None:
    init_db()
    local_provider = _provider("Sort Local Mock 2", LOCAL_URL)
    remote_provider = _provider("Sort Remote 2", "https://api.example.org/v1")
    local_model = _model(local_provider, "local-fast-2")
    remote_model = _model(remote_provider, "remote-chat-2")
    try:
        def ids() -> list[int]:
            return [model.id for model in pool.role_model_candidates("facilitator")]

        assert ids().index(remote_model) < ids().index(local_model)
        # 远端刚刚连不上：它让位到本机模型后面（总比一条发言都发不出来强）
        health.mark_down("https://api.example.org/v1")
        assert ids().index(local_model) < ids().index(remote_model)
        # 冷却期一过，或者对面成功过一次，优先级立刻回来
        health.mark_ok("https://api.example.org/v1")
        assert ids().index(remote_model) < ids().index(local_model)
        health.mark_down("https://api.example.org/v1", seconds=0)
        assert ids().index(remote_model) < ids().index(local_model)
    finally:
        _drop([local_provider, remote_provider])


def test_explicit_binding_still_wins_when_healthy() -> None:
    init_db()
    seed_defaults()
    local_provider = _provider("Sort Local Mock 3", LOCAL_URL)
    remote_provider = _provider("Sort Remote 3", "https://api.example.net/v1")
    local_model = _model(local_provider, "local-fast-3")
    remote_model = _model(remote_provider, "remote-chat-3")
    _model(remote_provider, "remote-big-3")
    try:
        # 用户明确把主持人绑到本机模型上：只要它能连上，就照用户的意思说话
        with session_scope() as s:
            template = s.query(AgentTemplate).filter(
                AgentTemplate.role_key == "facilitator").first()
            if template is None:
                template = AgentTemplate(role_key="facilitator", name="主持人",
                                         system_prompt="", default_model_id=local_model)
                s.add(template)
            else:
                template.default_model_id = local_model
        assert pool.role_model_candidates("facilitator")[0].id == local_model
        # 但它连不上时仍然让位：绑定不等于把整场会议钉死在一个死地址上
        health.mark_down(LOCAL_URL)
        candidates = pool.role_model_candidates("facilitator")
        assert candidates[0].id != local_model
    finally:
        with session_scope() as s:
            for template in s.query(AgentTemplate).filter(
                    AgentTemplate.role_key == "facilitator").all():
                if template.default_model_id in (local_model, remote_model):
                    template.default_model_id = None
        _drop([local_provider, remote_provider])
