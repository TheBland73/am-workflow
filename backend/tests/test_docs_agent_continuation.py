"""文档工件的整篇产出也会被长度上限截断：确认它同样会续写、并留下可见告警。

同族缺陷（run df1209a8dff3）：会议里「整篇重写方案」撞上 8192 上限，半篇正文被送去
校验，校验必然失败，重试落同一个坑，最后同因熔断。文档 Agent 是同一种写法——一次调用
写完整份设计/任务文档，只要 stop_reason=length 就等于半篇，这里把它钉住。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow
from app.engine.runners import NodeContext, docs_agent
from app.engine.templates import seed_defaults
from app.llm.types import Usage
from tests.meeting_fakes import MODEL

_CONTINUE = docs_agent.continuation_messages("x")[-1][1]
_counter = iter(range(1, 1000))


def _ctx() -> NodeContext:
    """铺一条真实的 run/node 行：事件写入带外键，凭空编的 id 落不了库。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        run_id = f"docs-trunc-run-{next(_counter)}"
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running"))
        s.flush()
        node = Node(node_key="design", type="AGENT", name="写设计文档", run_id=run_id,
                    status="running", config_json={"artifact": "design"})
        s.add(node)
        s.flush()
        node_id = node.id
    return NodeContext(run_id=run_id, node_id=node_id, node_key="design", type="AGENT",
                       name="写设计文档", phase="design",
                       config={"artifact": "design"}, assignee={"role": "architect"},
                       attempt_id=0, attempt_no=1)


def _wire(monkeypatch, replies: list[tuple[str, str, int]]) -> list[dict]:
    """把一次文档产出的外部依赖全部替换成内存实现，并记录每次模型请求。"""
    seen: list[dict] = []
    pending = list(replies)

    async def fake_run_agent(**kwargs):
        messages = list(kwargs.get("extra_messages") or [])
        continuation = bool(messages) and messages[-1].role == "user" \
            and messages[-1].content == _CONTINUE
        seen.append({"continuation": continuation, "messages": messages})
        if not pending:
            raise AssertionError("模型被多问了一次：续写次数超过上限或不该续写却续写了")
        content, stop_reason, output_tokens = pending.pop(0)
        return SimpleNamespace(content=content, usage=Usage(100, output_tokens, 0),
                               steps=1, stopped_by="final", stop_reason=stop_reason)

    written: dict = {}

    def fake_write(run_id, kind, body, **kwargs):
        written["body"] = body
        return {"kind": kind, "version": 1}

    monkeypatch.setattr(docs_agent, "run_agent", fake_run_agent)
    monkeypatch.setattr(docs_agent, "write_artifact", fake_write)
    monkeypatch.setattr(docs_agent, "validate_artifact", lambda kind, body, design=None: [])
    monkeypatch.setattr(docs_agent, "_agent_template",
                        lambda role: {"system_prompt": "你是架构师", "max_steps": 1})
    monkeypatch.setattr(docs_agent, "_input_artifacts", lambda run_id, inputs: [])
    monkeypatch.setattr(docs_agent, "build_user", lambda **kwargs: "请写一份设计文档")
    monkeypatch.setattr(docs_agent.pool, "pick_node_model", lambda config, role: MODEL)
    return seen


def _run(ctx: NodeContext) -> dict:
    return asyncio.run(docs_agent._run_doc_agent(ctx))


def test_truncated_document_is_continued_and_joined(monkeypatch) -> None:
    """第一次停在 length：续写一次补齐，落盘的正文是两段之和。"""
    seen = _wire(monkeypatch, [("# 设计\n\n前半部分。", "length", 50), ("后半部分。", "stop", 40)])
    ctx = _ctx()

    result = _run(ctx)

    assert [item["continuation"] for item in seen] == [False, True]
    # 续写请求带上了原始指令与断点前的正文，而不是从零重开一次对话
    second = seen[1]["messages"]
    assert second[0].role == "user" and second[0].content == "请写一份设计文档"
    assert second[1].role == "assistant" and second[1].content == "# 设计\n\n前半部分。"
    assert "v1 已生成" in result["summary"]


def test_document_stops_after_the_continuation_budget(monkeypatch) -> None:
    """连着三次都停在 length：最多续写两次就停手，正文照样交给校验，且留一条告警。"""
    replies = [("第一段。", "length", 50), ("第二段。", "length", 50), ("第三段。", "length", 50)]
    seen = _wire(monkeypatch, replies)
    captured: dict = {}

    def record(kind, body, design=None):
        captured["body"] = body
        return []

    monkeypatch.setattr(docs_agent, "validate_artifact", record)
    ctx = _ctx()

    _run(ctx)

    assert len(seen) == docs_agent.MAX_CONTINUATIONS + 1
    assert captured["body"] == "第一段。第二段。第三段。"


def test_document_completes_without_continuation(monkeypatch) -> None:
    """stop_reason=stop 就是写完了：一问一答，不再多要一次。"""
    seen = _wire(monkeypatch, [("# 设计\n\n全文。", "stop", 40)])
    ctx = _ctx()

    _run(ctx)

    assert [item["continuation"] for item in seen] == [False]


def test_continuation_failure_keeps_the_partial_document(monkeypatch) -> None:
    """续写这段直接报错：不把整份文档判死，已有正文照常送校验与落盘。"""
    _wire(monkeypatch, [])                     # 只装好校验/落盘/模型的其它依赖
    captured: dict = {}

    def record(kind, body, design=None):
        captured["body"] = body
        return []

    monkeypatch.setattr(docs_agent, "validate_artifact", record)
    calls = {"n": 0}

    async def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return SimpleNamespace(content="# 设计\n\n前半部分。", usage=Usage(100, 50, 0),
                                   steps=1, stopped_by="final", stop_reason="length")
        raise docs_agent.ProviderError("网关 502")

    monkeypatch.setattr(docs_agent, "run_agent", flaky)
    ctx = _ctx()

    _run(ctx)

    assert calls["n"] == 2                      # 只续写一次就放弃了
    assert captured["body"] == "# 设计\n\n前半部分。"


@pytest.mark.parametrize(("reason", "tokens", "cap", "expected"), [
    ("length", 10, 8192, True),            # 供应商明说截断：哪怕没顶满（思考占了额度）
    ("max_tokens", 8192, 8192, True),
    ("stop", 8192, 8192, False),           # 供应商说写完了：不按用量猜
    ("", 8192, 8192, True),                # 网关不回 stop_reason：退回用量启发式
    ("", 100, 8192, False),
])
def test_truncation_detection_prefers_stop_reason(reason, tokens, cap, expected) -> None:
    assert docs_agent.looks_truncated(reason, tokens, cap) is expected
