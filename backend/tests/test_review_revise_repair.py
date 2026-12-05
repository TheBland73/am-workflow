"""评审修订的定向补齐：缺章节先补缺的部分，补不全才失败，文案按病因分开。

现场故障（run df1209a8dff3）：修订让作者整篇重写，长方案撞上输出上限，后半章节缺失，
校验以「方案缺少这些章节」失败，重试 6 次同因后被同因熔断连带判死整个 run。
"""
from __future__ import annotations

import asyncio
from collections import Counter

import pytest

from app.artifacts.store import parse_front_matter, read_artifact, write_artifact
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow
from app.engine.runners import NodeContext, NodeFailureError
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.meeting import store
from app.meeting.proposal import PROPOSAL_SECTIONS
from app.meeting.protocols import review as review_module
from app.meeting.protocols.review import _merge_missing_sections, _revise_failure_message
from app.meeting.session import MeetingSession
from tests.meeting_fakes import install

IDEA = "给小团队做一个反馈收集工具"
_counter = iter(range(1, 1000))

ISSUE = {"id": "I1", "standing": True, "accepted": True, "category": "wording",
         "severity": "major", "problem": "范围写得不够清楚", "suggestion": "分别列出必做与不做",
         "disposition": "", "raised_by": ["架构师"], "disputed": False, "response": ""}

# 上一版方案（工件里已有）：六节齐全，没有「## 修改说明」
PROPOSAL = (
    "# 建设方案\n\n## 目标与成功标准\n\n两周内让小团队用上反馈收集：能收集、能整理、能导出。\n\n"
    "## 范围\n\n必做：收集、整理、导出周报。不做：实时协作、细粒度权限。\n\n"
    "## 总体方案\n\nD1：首版做网页版，部署最简单。D2：首版需要登录，多人共用时区分提交人。\n\n"
    "## 关键流程\n\n提交反馈 → 整理 → 导出。\n\n## 里程碑与验收\n\n第一周：收集与导出可用。\n\n"
    "## 风险与缓解\n\n范围蔓延：首版功能冻结。\n")

# 首稿：缺「## 总体方案」「## 关键流程」「## 里程碑与验收」与「## 修改说明」，
# 长度超过 200 字，好让「只有章节类问题」这个前提成立（正文过短不走补齐）。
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
    "## 里程碑与验收\n\n第一周打通提交与导出；第二周试点验收：三条真实反馈走完整流程。\n\n"
    "## 附录\n\n这段是模型多写的，不该被并进方案。\n")

PATCH_HALF = (
    "## 修改说明\n\n- 先补齐了总体方案，其余的下次再说。\n\n"
    "## 总体方案\n\n前端 Vue + 后端 FastAPI，单机 SQLite 落库。\n")


def _author_reply(*, primary: str, patch: str):
    """同一个调用标识下，按提示里有没有「需要补写的章节」区分首稿与补丁。"""
    def reply(text: str) -> str:
        return patch if "## 需要补写的章节" in text else primary

    return reply


def _revise_session() -> tuple[str, MeetingSession]:
    """建一个够跑 _revise 的现场：run、节点、上一版方案工件与一场评审会议。"""
    init_db()
    seed_defaults()
    run_id = f"revise-repair-{next(_counter)}"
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
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "review").one()
        node_id = node.id
        ctx = NodeContext(run_id=run_id, node_id=node_id, node_key="review", type="MEETING",
                          name="评审会议", phase="revise", config=dict(node.config_json or {}),
                          assignee={}, attempt_id=0, attempt_no=1)
    meeting_id = store.create_meeting(run_id=run_id, node_id=node_id, node_key="review",
                                      protocol="review", charter={}, config={})
    store.update_meeting(meeting_id, phase="revise", round=1)
    store.set_state(meeting_id, {"issues": [dict(ISSUE)]})
    store.add_participant(meeting_id, role_key="author", display_name="执笔者",
                          mode="author", system_prompt="你是执笔者")
    store.add_participant(meeting_id, role_key="review_chair", display_name="评审主席",
                          mode="chair", system_prompt="你是评审主席")
    return run_id, MeetingSession(meeting_id=meeting_id, ctx=ctx)


def _step_key(mtg: MeetingSession) -> str:
    return review_module._step_key("revise", mtg, [ISSUE["id"]],
                                   extra=review_module._issue_states([dict(ISSUE)]))


def test_a_draft_missing_sections_is_repaired_without_a_rewrite(monkeypatch) -> None:
    """首稿缺三节：定向补齐只写缺的部分，合并后六节齐全并写出新版方案。"""
    seen: list[dict] = []
    install(monkeypatch, {"author_revise": _author_reply(primary=DRAFT_PARTIAL,
                                                        patch=PATCH_FULL)}, seen)
    run_id, mtg = _revise_session()

    asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    assert Counter(call["kind"] for call in seen)["author_revise"] == 2   # 首稿 + 一次补齐
    header, body = parse_front_matter(read_artifact(run_id, "proposal"))
    assert header["version"] == 2
    for section in PROPOSAL_SECTIONS:
        assert section in body
    assert "## 修改说明" in body
    assert "这段是模型多写的" not in body          # 补丁里多写的章节被丢弃
    assert "DRAFT-ONLY-MARKER" in body             # 原有内容不被覆盖
    assert (body.index("## 总体方案") < body.index("## 关键流程")
            < body.index("## 里程碑与验收"))        # 按规范顺序落位
    # 补齐调用只带清单与已有标题，不再把整篇稿推给模型
    fill_prompt = seen[1]["text"]
    assert "## 需要补写的章节" in fill_prompt and "DRAFT-ONLY-MARKER" not in fill_prompt
    assert store.get_state(mtg.meeting_id)["issues"][0]["disposition"] == "已修订，待验证"


def test_a_half_filled_patch_still_fails_loudly(monkeypatch) -> None:
    """补齐也只回一半：合并后仍缺章节，抛错并列出每个缺失标题，且不写出残缺版。"""
    install(monkeypatch, {"author_revise": _author_reply(primary=DRAFT_PARTIAL,
                                                        patch=PATCH_HALF)}, None)
    run_id, mtg = _revise_session()
    key = _step_key(mtg)

    with pytest.raises(NodeFailureError) as excinfo:
        asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    message = str(excinfo.value)
    assert message.startswith("修订后的方案校验未通过")
    assert "## 关键流程" in message and "## 里程碑与验收" in message
    assert "已定向补齐一次仍缺少" in message
    assert excinfo.value.fatal is False
    assert parse_front_matter(read_artifact(run_id, "proposal"))[0]["version"] == 1
    turns = store.get_state(mtg.meeting_id).get("step_turns") or {}
    assert key not in turns and f"{key}:fill" not in turns   # 坏稿与补丁都不再复用


def test_merge_only_takes_the_missing_blocks_in_canonical_order() -> None:
    """合并是纯文本替换：只认缺失清单里的标题，已有内容与多写章节都不进合并结果。"""
    merged = _merge_missing_sections(
        DRAFT_PARTIAL, PATCH_FULL,
        ["## 总体方案", "## 关键流程", "## 里程碑与验收", "## 修改说明"])

    assert merged.startswith("# 建设方案（修订稿）\n\n## 修改说明")
    assert "附录" not in merged and "多写的" not in merged
    assert "DRAFT-ONLY-MARKER" in merged
    # 回复里重写了没缺的章节：不采纳，原稿照旧
    rewritten = _merge_missing_sections(
        DRAFT_PARTIAL, "## 范围\n\n一份更短的范围。\n\n## 关键流程\n\n新写的关键流程。\n",
        ["## 关键流程"])
    assert "一份更短的范围" not in rewritten and "新写的关键流程" in rewritten
    # 一个命中的块都没有：原稿原样返回，交给失败文案去说还缺什么
    assert _merge_missing_sections(DRAFT_PARTIAL, "## 其它\n\n无关内容。\n",
                                   ["## 总体方案"]) == DRAFT_PARTIAL


def test_truncation_and_missing_sections_get_different_messages() -> None:
    """截断与缺章节是两种病因：截断的文案里不能再出现「方案缺少这些章节」。"""
    truncated = _revise_failure_message(
        {"truncated": True, "stop_reason": "length", "output_tokens": 4096,
         "continuations": 2}, DRAFT_PARTIAL, repaired=False)

    assert truncated.startswith("修订输出被截断")
    assert "stop_reason=length" in truncated and "output_tokens=4096" in truncated
    assert "已自动续写 2 次仍不完整" in truncated
    assert "## 关键流程" in truncated             # 还缺什么照旧说清楚
    assert "方案缺少这些章节" not in truncated

    refused = _revise_failure_message({"content": "x"}, DRAFT_PARTIAL, repaired=False)
    assert refused.startswith("修订后的方案校验未通过")
    assert "方案缺少这些章节" in refused
    assert "## 总体方案" in refused and "## 修改说明" in refused


def test_a_truncated_revision_is_reported_as_truncation(monkeypatch) -> None:
    """首发被截断且补齐也没补全：文案按截断报，带上停止原因与续写次数。"""
    replies = {
        "revise": {"content": DRAFT_PARTIAL, "truncated": True, "stop_reason": "length",
                   "output_tokens": 4096, "continuations": 2},
        "fill": {"content": "## 修改说明\n\n只来得及写说明。\n", "truncated": False},
    }

    async def fake_reuse_or_speak(mtg, key, **_kwargs):
        return replies["fill"] if key.endswith(":fill") else replies["revise"]

    monkeypatch.setattr(review_module, "_reuse_or_speak", fake_reuse_or_speak)
    _run_id, mtg = _revise_session()

    with pytest.raises(NodeFailureError) as excinfo:
        asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    message = str(excinfo.value)
    assert message.startswith("修订输出被截断")
    assert "stop_reason=length" in message and "已自动续写 2 次仍不完整" in message
    assert "定向补齐后仍未通过校验" in message
    assert "方案缺少这些章节" not in message


def test_a_short_draft_is_rejected_without_asking_for_a_patch(monkeypatch) -> None:
    """正文过短不是章节问题：补章节救不回来，别白花一次同样限长的调用。"""
    seen: list[dict] = []
    install(monkeypatch, {"author_revise": "## 修改说明\n\n只改了一处。\n"}, seen)
    _run_id, mtg = _revise_session()

    with pytest.raises(NodeFailureError, match="正文过短"):
        asyncio.run(review_module.ReviewProtocol()._revise(mtg, [dict(ISSUE)]))

    assert len(seen) == 1                        # 只有首稿那一次，没有补齐调用
