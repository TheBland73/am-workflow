"""验收补洞：三处「看起来修好了、其实还能复发」的边角。

1. 续写把「整篇重写」当续写拼起来，会得到每节出现两次、却仍然"章节齐全"的稿子
   （独立验收实测：head 570 + cand 577 拼成 809 字，三节各出现两次，校验全过、照样落盘）；
2. 章节判定用子串/行首标题，围栏代码块里的 ``## 示例`` 会被当成"这一节已经有了"；
3. 熔断的「同因」只扫最近 5 扇门，会议节点每个确认点都会建一扇空 feedback 的门，
   真正的同因门被挤出窗口后熔断静默失效（对应用例在 test_escalation_retry_reset.py）。
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.base import session_scope
from app.db.models import Gate
from app.engine.continuation import merge_restart, restarts_document, stitch
from app.engine.orchestrator import Orchestrator
from app.meeting.protocols.review.repair import _missing_titles, _split_sections
from tests.test_escalation_retry_reset import (
    MESSAGE,
    _add_node,
    _finish,
    _new_run,
)

PREVIOUS = """# 番茄钟方案

## 目标与成功标准

原目标：专注 25 分钟。

## 范围

原范围：只做桌面端。

## 总体方案

原总体：单文件 tkinter。"""

RESTART = """## 修改说明

1. 收窄范围。

## 目标与成功标准

新目标：专注 25 分钟、休息 5 分钟。

## 范围

新范围：只做桌面端，单机运行。"""


# ---------------- 1. 整篇重写 ≠ 续写 ----------------
def test_restart_is_detected_when_the_first_heading_already_exists() -> None:
    assert restarts_document(PREVIOUS, RESTART) is True
    # 真正的续写从正文中间接着写，不以已有章节开头
    assert restarts_document(PREVIOUS, "只做桌面端，单机运行。\n\n## 总体方案\n\n单文件。") is False
    # 新章节（previous 里没有的标题）不算重启
    assert restarts_document(PREVIOUS, "## 风险与缓解\n\n- 无。") is False


def test_restart_is_merged_by_section_instead_of_appended() -> None:
    """每节只能出现一次：新版覆盖旧版，重写版没写到的章节补回来。"""
    merged = stitch(PREVIOUS, RESTART)

    assert merged.count("## 目标与成功标准") == 1
    assert merged.count("## 范围") == 1
    assert merged.count("## 总体方案") == 1
    # 覆盖：以重写版为准
    assert "新目标" in merged and "原目标" not in merged
    # 补回：重写版没写到的节仍然是有效内容
    assert "原总体" in merged
    # 旧稿的一级标题不会因为重写版从小节开头写而丢掉
    assert merged.startswith("# 番茄钟方案")


def test_restart_that_only_rewrites_the_same_sections_does_not_duplicate() -> None:
    assert merge_restart(RESTART, RESTART).count("## 修改说明") == 1


def test_true_continuation_still_stitches_at_the_seam() -> None:
    """真续写的行为不能被上面的分流改坏：接缝处仍按最长重叠剥掉回退。"""
    previous = "## 目标\n\n专注 25 分钟"
    candidate = "专注 25 分钟，休息 5 分钟。\n\n## 范围\n\n桌面端。"
    assert stitch(previous, candidate) == (
        "## 目标\n\n专注 25 分钟，休息 5 分钟。\n\n## 范围\n\n桌面端。")


# ---------------- 2. 围栏代码块里的标题不算章节 ----------------
def test_heading_inside_code_fence_does_not_count_as_a_section() -> None:
    draft = ("## 修改说明\n\n1. 见下例。\n\n```markdown\n"
             "## 总体方案\n\n## 关键流程\n```\n")
    _head, sections = _split_sections(draft)
    assert [title for title, _block in sections] == ["## 修改说明"]

    missing = _missing_titles(draft)
    assert "## 总体方案" in missing
    assert "## 关键流程" in missing
    assert "## 修改说明" not in missing


# ---------------- 3. 同因门不能被空 feedback 的门挤出窗口 ----------------
def test_same_reason_is_still_found_behind_gates_without_feedback() -> None:
    run_id = _new_run()
    node_id = _add_node(run_id, status="failed")
    earlier = datetime.now(UTC) - timedelta(days=1)
    with session_scope() as s:
        s.add(Gate(run_id=run_id, node_id=node_id, status="approved", feedback=MESSAGE,
                   decision_json={"action": "approve"}, decided_at=earlier))
        # 会议节点的确认点门：没有 feedback，却排在后面把窗口占满
        for index in range(6):
            s.add(Gate(run_id=run_id, node_id=node_id, status="approved", feedback=None,
                       kind="review", decision_json={"action": "approve"},
                       decided_at=earlier + timedelta(minutes=index + 1)))

    assert Orchestrator()._escalation_repeated(node_id, MESSAGE) is True
    _finish(run_id)
