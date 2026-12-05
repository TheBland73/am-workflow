"""每节点成本（P1-4）：完全从既有记录派生，只读不写、不新增统计表。

数据口径（与 `usage.used` 同源，保证求和精确相等）：
- tokens_in / tokens_out：`node_attempts` 的累加值。agent 循环每步 `add_attempt_usage`
  写的就是这两列，`GET /runs/{id}` 的 usage 也是同一批行求和，所以按节点归集后
  逐项相加必然等于 usage.used（差额只允许 0）。
- wall_ms：attempt 的 started_at → finished_at 毫秒差；未结束的 attempt 按当前时刻封顶。
  只含执行时间，不含排队等锁与人工等待。
- gates：该节点挂过的确认点行数（每次挂起算一次等待）。取不到确认点的节点写 0。
- interventions：该节点会议里的人工干预行数（`meeting_interventions`）。没有会议的节点写 0。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func

from app.db.base import session_scope
from app.db.models import Gate, Meeting, MeetingIntervention, Node, NodeAttempt, utcnow
from app.engine.usage import run_usage

#: 归集不到节点的 token 用的名字：单列一条，参与加总，不做四舍五入
UNATTRIBUTED = "未归属"

#: 成本摘要在节点输入里的标签（不落工件，按需现算）
COST_SUMMARY_KIND = "cost_summary"


def _elapsed_ms(start: datetime | None, end: datetime | None) -> int:
    """两个时间点之间的毫秒数；时区不一致时按 start 的口径对齐，负值归零。"""
    if start is None:
        return 0
    finish = end or utcnow()
    if (start.tzinfo is None) != (finish.tzinfo is None):
        finish = finish.replace(tzinfo=start.tzinfo)
    return max(0, int((finish - start).total_seconds() * 1000))


def per_node_usage(run_id: str) -> list[dict]:
    """按节点归集一次运行的 token、墙钟、确认点与人工干预。

    返回按节点顺序排列的列表，每项：
    {"node": 节点键, "tokens_in": int, "tokens_out": int, "wall_ms": int,
     "gates": int, "interventions": int}

    归集完与 `run_usage(run_id)["used"]` 对账：差额单列一条 `node="未归属"` 放在末尾，
    保证 `sum(tokens_in + tokens_out) == usage.used` 精确成立（差额只允许 0）。
    取不到的项（非会议节点的干预数、没有确认点的节点）写 0。
    """
    with session_scope() as s:
        nodes = (s.query(Node)
                 .filter(Node.run_id == run_id)
                 .order_by(Node.order_index, Node.id)
                 .all())
        order = {node.id: index for index, node in enumerate(nodes)}
        keys = {node.id: node.node_key for node in nodes}
        tokens: dict[int, list[int]] = {node.id: [0, 0] for node in nodes}
        wall: dict[int, int] = {node.id: 0 for node in nodes}
        for attempt in (s.query(NodeAttempt).join(Node, Node.id == NodeAttempt.node_id)
                        .filter(Node.run_id == run_id).all()):
            if attempt.node_id in tokens:
                tokens[attempt.node_id][0] += int(attempt.tokens_in or 0)
                tokens[attempt.node_id][1] += int(attempt.tokens_out or 0)
                wall[attempt.node_id] += _elapsed_ms(attempt.started_at, attempt.finished_at)
        gates = dict(s.query(Gate.node_id, func.count(Gate.id))
                     .filter(Gate.run_id == run_id).group_by(Gate.node_id).all())
        interventions = dict(
            s.query(Meeting.node_id, func.count(MeetingIntervention.id))
            .join(MeetingIntervention, MeetingIntervention.meeting_id == Meeting.id)
            .filter(Meeting.run_id == run_id).group_by(Meeting.node_id).all())
    rows = [{"node": keys[node_id],
             "tokens_in": tokens[node_id][0],
             "tokens_out": tokens[node_id][1],
             "wall_ms": wall[node_id],
             "gates": int(gates.get(node_id) or 0),
             "interventions": int(interventions.get(node_id) or 0)}
            for node_id in sorted(order, key=lambda key: order[key])]
    # 与运行用量对账：差额（只可能是统计口径分叉出来的调用）单列一条，保证逐项相加等于
    # usage.used。正常情况下差额恒为 0，因此这里既是对齐也在兜住未来的口径漂移。
    counted = sum(row["tokens_in"] + row["tokens_out"] for row in rows)
    used = int(run_usage(run_id)["used"])
    if used != counted:
        rows.append({"node": UNATTRIBUTED, "tokens_in": max(0, used - counted),
                     "tokens_out": 0, "wall_ms": 0, "gates": 0, "interventions": 0})
    return rows


def _seconds(ms: int) -> str:
    """毫秒转成人能读的秒（一位小数）。"""
    return f"{ms / 1000:.1f} 秒"


def cost_summary(run_id: str) -> str:
    """把每节点成本压成一段中文摘要（标签 cost_summary，交给节点当文本输入）。

    没有 token、没有确认点、也没有干预时返回空串：调用方据此跳过这段输入。
    """
    rows = per_node_usage(run_id)
    if not rows:
        return ""
    tokens_in = sum(row["tokens_in"] for row in rows)
    tokens_out = sum(row["tokens_out"] for row in rows)
    wall_ms = sum(row["wall_ms"] for row in rows)
    gates = sum(row["gates"] for row in rows)
    interventions = sum(row["interventions"] for row in rows)
    if not (tokens_in or tokens_out or gates or interventions):
        return ""
    lines = ["## 成本摘要",
             f"- 合计：输入 {tokens_in} / 输出 {tokens_out} token，墙钟 {_seconds(wall_ms)}，"
             f"确认点 {gates} 次，人工干预 {interventions} 次"]
    for row in rows:
        lines.append(
            f"- {row['node']}：输入 {row['tokens_in']} / 输出 {row['tokens_out']} token，"
            f"墙钟 {_seconds(row['wall_ms'])}，确认点 {row['gates']} 次，"
            f"人工干预 {row['interventions']} 次")
    if any(row["node"] == UNATTRIBUTED for row in rows):
        lines.append("- 未归属：上面那条是找不到节点的历史调用，已计入合计")
    lines.append("口径：token 取 node_attempts 累加（与运行用量同源）；墙钟只含执行时间；"
                 "确认点按挂起次数计；人工干预按会议内的干预条数计")
    return "\n".join(lines)
