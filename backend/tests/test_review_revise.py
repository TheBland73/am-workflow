"""方案修订的分段输出（P0-4-B）：缺哪节只写哪节，最多两轮，仍缺就点名报错。

首稿仍是一次整篇重写（既有用例把这个形状钉死了），分段落在补齐路径上：
补丁按 ``PROPOSAL_SECTIONS`` 逐节下指令，每轮只列这一轮还缺的节；
补丁自己被输出上限截断时再补一轮，内容性缺失则交给上层重试。
"""
from __future__ import annotations

import asyncio
from collections import Counter

import pytest

from app.artifacts.store import parse_front_matter, read_artifact, write_artifact
from app.db.base import init_db, session_scope
from app.db.models import Node, NodeAttempt, Run, Workflow
from app.engine.runners import NodeContext, NodeFailureError
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.meeting import store
from app.meeting.proposal import PROPOSAL_SECTIONS
from app.meeting.protocols import review as review_module
from app.meeting.protocols.review.constants import REVISE_SECTION_INSTRUCTION
from app.meeting.session import MeetingSession
from tests.meeting_fakes import install

IDEA = "给小团队做一个反馈收集工具"
_counter = iter(range(1, 1000))

ISSUE = {"id": "I1", "standing": True, "accepted": True, "category": "wording",
         "severity": "major", "problem": "范围写得不够清楚", "suggestion": "分别列出必做与不做",
         "disposition": "", "raised_by": ["架构师"], "disputed": False, "response": ""}

#: 上一版方案：六节齐全，没有「## 修改说明」
PROPOSAL = (
    "# 建设方案\n\n## 目标与成功标准\n\n两周内让小团队用上反馈收集：能收集、能整理、能导出。\n\n"
    "## 范围\n\n必做：收集、整理、导出周报。不做：实时协作、细粒度权限。\n\n"
    "## 总体方案\n\nD1：首版做网页版，部署最简单。D2：首版需要登录，多人共用时区分提交人。\n\n"
    "## 关键流程\n\n提交反馈 → 整理 → 导出。\n\n## 里程碑与验收\n\n第一周：收集与导出可用。\n\n"
    "## 风险与缓解\n\n范围蔓延：首版功能冻结。\n")

#: 首稿：缺「## 总体方案」「## 关键流程」「## 里程碑与验收」与「## 修改说明」，正文够长
DRAFT_PARTIAL = (
    "# 建设方案（修订稿）\n\n"
    "## 目标与成功标准\n\n两周内让小团队用上反馈收集：能提交、能整理、能导出周报。"
    "成功标准是十人团队连续两周真实使用，每周至少导出一次周报，导出结果能直接贴进周会纪要。\n\n"
    "## 范围\n\n必做：反馈提交、归类整理、周报导出。不做：实时协作、细粒度权限、消息通知。"
    "DRAFT-ONLY-MARKER 这一段只出现在修订稿里，用来核实补齐调用没有再收到整篇稿。\n\n"
    "## 风险与缓解\n\n范围蔓延：首版功能冻结，新需求一律排到第二版；导出格式改动的风险："
    "首版只做 CSV，格式变动的成本压在导出适配层里。\n")

PATCH_FULL = (
    "## 修改说明\n\n- 按意见补齐了总体方案、关键流程与验收标准。\n\n"
    "## 总体方案\n\n前端 Vue + 后端 FastAPI，单机 SQLite 落库；登录用一次性口令，够十人团队用。\n\n"
    "## 关键流程\n\n提交反馈 → 归类整理 → 生成周报 → 导出 CSV，全流程留操作日志。\n\n"
    "## 里程碑与验收\n\n第一周打通提交与导出；第二周试点验收：三条真实反馈走完整流程。\n")

#: 第一轮只补了修改说明与总体方案
PATCH_HALF = (
    "## 修改说明\n\n- 先补齐了总体方案，其余的下次再说。\n\n"
    "## 总体方案\n\n前端 Vue + 后端 FastAPI，单机 SQLite 落库。\n")

#: 第二轮只补剩下两节（与 PATCH_HALF 合起来才齐）
PATCH_REST = ("## 关键流程\n\n提交反馈 → 归类整理 → 周报 → 导出 CSV。\n\n"
              "## 里程碑与验收\n\n第一周打通提交与导出；第二周三条真实反馈走完整流程。\n")

COMPLETE_DRAFT = PROPOSAL + "\n## 修改说明\n\n- 按意见把范围分成必做与不做两栏。\n"


def _revise_session(*, with_attempt: bool = False) -> tuple[str, MeetingSession]:
    """建一个够跑 _revise 的现场；with_attempt 时补一条 attempt 记录用来核对用量写回。"""
    init_db()
    seed_defaults()
    run_id = f"revise-seg-{next(_counter)}"
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        s.add(Run(id=run_id, workflow_id=workflow_id, status="running", idea_text=IDEA,
                  config_json={}))
        s.flush()
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    write_artifact(run_id, "idea", "# 想法\n\n" + IDEA, created_by="user", inputs=[],
                   status="approved")
    write_artifact(run_id, "proposal", PROPOSAL, created_by="facilitator",
                   inputs=["idea", "discussion"], status="draft")
    attempt_id = 0
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "review").one()
        node_id = node.id
        if with_attempt:
            attempt = NodeAttempt(node_id=node_id, attempt_no=1, status="running")
            s.add(attempt)
            s.flush()
            attempt_id = attempt.id
        ctx = NodeContext(run_id=run_id, node_id=node_id, node_key="review", type="MEETING",
                          name="评审会议", phase="revise", config=dict(node.config_json or {}),
                          assignee={}, attempt_id=attempt_id, attempt_no=1)
    meeting_id = store.create_meeting(run_id=run_id, node_id=node_id, node_key="review",
                                      protocol="review", charter={}, config={})
    store.update_meeting(meeting_id, phase="revise", round=1)
    store.set_state(meeting_id, {"issues": [dict(ISSUE)]})
    store.add_participant(meeting_id, role_key="author", display_name="执笔者",
                          mode="author", system_prompt="你是执笔者")
    store.add_participant(meeting_id, role_key="review_chair", display_name="评审主席",
                          mode="chair", system_prompt="你是评审主席")
    return run_id, MeetingSession(meeting_id=meeting_id, ctx=ctx)


def _prompt_of(kwargs: dict) -> str:
    """把一次发言的指令与各段正文拼成完整提示，用来核对"哪些节被点名了"。"""
    parts = [str(kwargs.get("instruction") or "")]
    parts += [segment.text for segment in kwargs.get("segments") or []]
    return "\n".join(parts)


def _scripted(replies: list[dict], prompts: list[str]):
    """按调用顺序回放答复，并记下每次的提示文本（用于断言只点名了缺的节）。"""
    queue = list(replies)

    async def fake_reuse_or_speak(mtg, key, **kwargs):
        prompts.append(_prompt_of(kwargs))
        return queue.pop(0) if queue else {"content": "", "truncated": False}

    return fake_reuse_or_speak


def test_the_fill_only_asks_for_the_missing_sections(monkeypatch) -> None:
    """补齐调用按节下指令：只列这一轮缺的四节，已有的章节一条都不提。"""
    seen: list[dict] = []
    install(monkeypatch, {"author_revise":
                          lambda text: PATCH_FULL if "## 需要补写的章节" in text
                          else DRAFT_PARTIAL}, seen)
    run_id, mtg = _revise_session()

    asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    assert Counter(call["kind"] for call in seen)["author_revise"] == 2   # 首稿 + 一次分节补写
    fill_prompt = seen[1]["text"]
    assert "## 需要补写的章节" in fill_prompt             # 标题清单仍由 repair 产出，合并靠它落位
    assert "## 分节改写要求" in fill_prompt
    missing = ["## 总体方案", "## 关键流程", "## 里程碑与验收", "## 修改说明"]
    for title in missing:
        assert REVISE_SECTION_INSTRUCTION.format(section=title) in fill_prompt
    for present in ("## 目标与成功标准", "## 范围", "## 风险与缓解"):
        assert REVISE_SECTION_INSTRUCTION.format(section=present) not in fill_prompt
    # 合并后六节齐全、多写的节被丢弃、原有内容不被覆盖
    header, body = parse_front_matter(read_artifact(run_id, "proposal"))
    assert header["version"] == 2
    for section in PROPOSAL_SECTIONS:
        assert section in body
    assert "## 修改说明" in body
    assert "DRAFT-ONLY-MARKER" in body
    assert (body.index("## 总体方案") < body.index("## 关键流程")
            < body.index("## 里程碑与验收"))


def test_a_still_incomplete_draft_names_every_missing_section(monkeypatch) -> None:
    """补丁只补一半：报错文案点名仍缺的每一节，且不写出残缺版。"""
    seen: list[dict] = []
    install(monkeypatch, {"author_revise":
                          lambda text: PATCH_HALF if "## 需要补写的章节" in text
                          else DRAFT_PARTIAL}, seen)
    run_id, mtg = _revise_session()

    with pytest.raises(NodeFailureError) as excinfo:
        asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    message = str(excinfo.value)
    assert message.startswith("修订后的方案校验未通过")
    assert "方案修订后仍缺章节：## 关键流程、## 里程碑与验收" in message
    assert excinfo.value.fatal is False
    assert Counter(call["kind"] for call in seen)["author_revise"] == 2
    header, _body = parse_front_matter(read_artifact(run_id, "proposal"))
    assert header["version"] == 1                       # 残缺稿不落盘
    assert review_module._step_key(
        "revise", mtg, [ISSUE["id"]],
        extra=review_module._issue_states([dict(ISSUE)])) not in (
        store.get_state(mtg.meeting_id).get("step_turns") or {})


def test_a_truncated_patch_gets_a_second_round_for_the_rest(monkeypatch) -> None:
    """补丁自己被输出上限截断：再补一轮，第二轮只点名第一轮之后仍缺的两节。"""
    prompts: list[str] = []
    monkeypatch.setattr(review_module, "_reuse_or_speak", _scripted([
        {"content": DRAFT_PARTIAL, "truncated": True, "stop_reason": "length",
         "output_tokens": 4096},
        {"content": PATCH_HALF, "truncated": True, "stop_reason": "length",
         "output_tokens": 4096},
        {"content": PATCH_REST, "truncated": False, "stop_reason": "stop",
         "output_tokens": 512},
    ], prompts))
    run_id, mtg = _revise_session()

    asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    assert len(prompts) == 3                             # 首稿 + 两轮补写，不再多
    second_round = prompts[2]
    assert "第 2 轮分节改写" in second_round
    assert REVISE_SECTION_INSTRUCTION.format(section="## 关键流程") in second_round
    assert REVISE_SECTION_INSTRUCTION.format(section="## 里程碑与验收") in second_round
    assert REVISE_SECTION_INSTRUCTION.format(section="## 总体方案") not in second_round
    _header, body = parse_front_matter(read_artifact(run_id, "proposal"))
    for section in PROPOSAL_SECTIONS:
        assert section in body
    assert "## 修改说明" in body


def test_the_attempt_keeps_output_tokens_and_finish_reason(monkeypatch) -> None:
    """修订结束后 attempt 上留下本轮输出量与停止原因：成本归集与截断排查都要看。"""
    monkeypatch.setattr(review_module, "_reuse_or_speak", _scripted([
        {"content": COMPLETE_DRAFT, "truncated": False, "stop_reason": "stop",
         "output_tokens": 1234},
    ], []))
    run_id, mtg = _revise_session(with_attempt=True)

    asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    with session_scope() as s:
        attempt = (s.query(NodeAttempt)
                   .filter(NodeAttempt.node_id == mtg.ctx.node_id)
                   .order_by(NodeAttempt.id.desc()).first())
        assert int(attempt.tokens_out or 0) == 1234
        assert attempt.finish_reason == "stop"
    header, _body = parse_front_matter(read_artifact(run_id, "proposal"))
    assert header["version"] == 2
