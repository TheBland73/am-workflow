"""发言被长度上限截断：接着要、拼接、承认写不完。

诊断背景（真实现场）：会议里要求整篇重写方案时，模型的输出精确停在上限（tokens_out
恰等于 max_tokens），后半章节整段缺失，校验抛 NodeFailureError，重试同样落同一个坑，
最后同因熔断把节点判死。供应商不会把「被截断」当错误报回来，所以只能靠 stop_reason
（或顶满额度这个旧启发式）自己发现，再把剩下的部分续出来。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.conversation.builder import Segment
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow
from app.engine.events import load_events
from app.engine.runners import NodeContext
from app.engine.templates import seed_defaults
from app.llm.types import Usage
from app.meeting import calls, store
from app.meeting.calls import CONTINUE_INSTRUCTION, MAX_CONTINUATIONS, _merge_continuation, speak
from app.meeting.session import MeetingSession
from tests.meeting_fakes import MODEL

_counter = iter(range(1, 1000))


def _new_meeting() -> tuple[MeetingSession, int]:
    """建一场还没有参会者的会议；需要哪些角色由用例自己加。"""
    init_db()
    seed_defaults()
    index = next(_counter)
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        run_id = f"trunc-run-{index}"
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running"))
        s.flush()
        node = Node(node_key="discuss", type="MEETING", name="讨论会议", run_id=run_id,
                    status="running", config_json={"protocol": "discussion"})
        s.add(node)
        s.flush()
        ctx = NodeContext(run_id=run_id, node_id=node.id, node_key="discuss", type="MEETING",
                          name="讨论会议", phase="", config={"protocol": "discussion"},
                          assignee={}, attempt_id=0, attempt_no=1)
    meeting_id = store.create_meeting(run_id=run_id, node_id=node.id, node_key="discuss",
                                      protocol="discussion", charter={}, config={})
    store.update_meeting(meeting_id, phase="positions")
    return MeetingSession(meeting_id=meeting_id, ctx=ctx), meeting_id


def _meeting() -> tuple[MeetingSession, list[dict]]:
    mtg, meeting_id = _new_meeting()
    store.add_participant(meeting_id, role_key="facilitator", display_name="主持人",
                          mode="facilitator", system_prompt="你是主持人")
    store.add_participant(meeting_id, role_key="architect", display_name="架构",
                          mode="participant", system_prompt="你是架构师")
    return mtg, store.list_participants(meeting_id)


def _speak(mtg, speaker, **kwargs) -> dict:
    return asyncio.run(speak(mtg, speaker, kind="position", turn_kind="position", **kwargs))


def _replies(monkeypatch, replies: list[tuple[str, str, int]],
             seen: list[dict] | None = None) -> None:
    """按顺序发回复：每条是 (正文, stop_reason, output_tokens)。

    续写请求靠「最后一条 user 消息是不是续写指令」识别，而不是调用序号——
    这样也顺带把续写请求拼的消息列表本身记进 seen，供断言检查。
    """
    pending = list(replies)

    async def fake_run_agent(**kwargs):
        messages = list(kwargs.get("extra_messages") or [])
        continuation = bool(messages) and messages[-1].role == "user" \
            and messages[-1].content == CONTINUE_INSTRUCTION
        if seen is not None:
            seen.append({"continuation": continuation, "messages": messages,
                         "token_extra": kwargs.get("token_extra") or {}})
        if not pending:
            raise AssertionError("模型被多问了一次：续写次数超过上限或不该续写却续写了")
        content, stop_reason, output_tokens = pending.pop(0)
        return SimpleNamespace(content=content, usage=Usage(100, output_tokens, 60),
                               steps=1, stopped_by="final", stop_reason=stop_reason)

    monkeypatch.setattr(calls, "run_agent", fake_run_agent)


def _cap_model() -> SimpleNamespace:
    """单次输出上限被压到 256 的小窗口模型：cap = min(256, 1600*0.15) = 256。"""
    return SimpleNamespace(id=2, model_name="mock-cap", display_name="Mock Cap",
                           context_window=1600, max_output_tokens=256, cap_tools=True)


def _warns(mtg) -> list[str]:
    return [event["payload"]["message"] for event in load_events(mtg.run_id)
            if event["type"] == "node_log" and event["payload"].get("level") == "warn"]


def test_truncated_reply_is_continued_and_joined(monkeypatch) -> None:
    """第一次停在 length：续写一次就补齐，落盘的是两段之和，token 记两次之和。"""
    head = "前半段：需求、约束与验收标准。"
    rest = "后半段：方案、排期与风险。"
    seen: list[dict] = []
    _replies(monkeypatch, [(head, "length", 50), (rest, "stop", 40)], seen)
    monkeypatch.setattr(calls, "_model_for", lambda participant: MODEL)
    mtg, (_, speaker) = _meeting()

    result = _speak(mtg, speaker, segments=[Segment("frozen", "章程", name="章程")],
                    instruction="请整篇重写方案")

    assert result["continuations"] == 1
    assert result["truncated"] is False
    assert result["content"] == head + rest
    assert [item["continuation"] for item in seen] == [False, True]
    # 续写请求复用了首次调用装配好的上下文，只在末尾接上「断点前的尾巴 + 续写指令」
    first, second = seen[0]["messages"], seen[1]["messages"]
    assert len(second) == len(first) + 2
    assert [m.content for m in second[:len(first)]] == [m.content for m in first]
    assert second[-2].role == "assistant" and second[-2].content == head
    assert second[-1].content == CONTINUE_INSTRUCTION
    assert seen[1]["token_extra"]["continuation"] == 1
    # 两段的输出 token 累计落盘，否则用量统计会少算一半
    turns = store.list_turns(mtg.meeting_id)
    assert turns[0]["content"] == head + rest
    assert turns[0]["tokens_out"] == 90
    assert turns[0]["cached_tokens"] == 120
    assert "输出被截断" not in " ".join(_warns(mtg))


def test_two_length_stops_give_up_with_a_warning(monkeypatch) -> None:
    """连着三次都停在 length：最多续写两次就停手，落盘残缺正文并留一条可见告警。"""
    replies = [("第一段。", "length", 50), ("第二段。", "length", 50), ("第三段。", "length", 50)]
    seen: list[dict] = []
    _replies(monkeypatch, replies, seen)
    monkeypatch.setattr(calls, "_model_for", lambda participant: MODEL)
    mtg, (_, speaker) = _meeting()

    result = _speak(mtg, speaker, segments=[], instruction="请整篇重写方案")

    assert MAX_CONTINUATIONS == 2
    assert result["continuations"] == 2
    assert result["truncated"] is True
    assert len(seen) == MAX_CONTINUATIONS + 1          # 首轮 + 两次续写，没有第三次续写
    assert result["content"] == "第一段。第二段。第三段。"
    warnings = [message for message in _warns(mtg) if "输出被截断" in message]
    assert len(warnings) == 1
    assert "finish_reason=length" in warnings[0]
    assert "150 token" in warnings[0]                   # 三轮输出累计
    assert "续写 2 次" in warnings[0]
    turns = store.list_turns(mtg.meeting_id)
    assert turns[0]["tokens_out"] == 150
    assert turns[0]["content"] == "第一段。第二段。第三段。"


def test_missing_stop_reason_falls_back_to_the_token_heuristic(monkeypatch) -> None:
    """网关不回 stop_reason：输出顶满单次上限仍要续写，否则后半篇静默丢失。"""
    seen: list[dict] = []
    _replies(monkeypatch, [("前半段。", "", 256), ("后半段。", "", 30)], seen)
    monkeypatch.setattr(calls, "_model_for", lambda participant: _cap_model())
    mtg, (_, speaker) = _meeting()

    result = _speak(mtg, speaker, segments=[], instruction="请整篇重写方案")

    assert [item["continuation"] for item in seen] == [False, True]
    assert result["continuations"] == 1
    assert result["truncated"] is False               # 第二轮没顶满，正文算写完
    assert result["content"] == "前半段。后半段。"
    assert result["output_tokens"] == 286


def test_continuation_repeating_the_tail_is_not_duplicated() -> None:
    """模型常把断点前的几句又写一遍：拼接要剥掉这段重叠，接缝处不能重复成段。"""
    assert _merge_continuation("甲。乙。", "乙。丙。") == "甲。乙。丙。"
    assert _merge_continuation("整段。", "整段。") == "整段。"
    assert _merge_continuation("甲。", "乙。") == "甲。乙。"
