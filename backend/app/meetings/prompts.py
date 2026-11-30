"""组会提示词：角色模板 + 组会纪律 + 当前状态 + 最近发言。

提示词是「证据包」的一部分：服务端把最终 system / user 原文存进
meeting_messages.prompt_json，前台可以逐字核对模型到底看到了什么。
"""
from __future__ import annotations

from app.models.budget import estimate_tokens

PATCH_CONTRACT = """只输出一个 JSON 对象（不要代码块、不要解释文字），字段如下：
{
  "say": "你这一轮在会上说的话，Markdown，200-700 字",
  "addresses": ["D1", "Q2", "C1"],
  "decisions": [
    {"op": "add", "text": "决策正文", "rationale": "为什么"},
    {"op": "revise", "id": "D2", "text": "修订后的正文", "rationale": "改了什么"},
    {"op": "withdraw", "id": "D3", "rationale": "为什么不成立"}
  ],
  "questions": [
    {"op": "open", "text": "还没定的问题"},
    {"op": "close", "id": "Q1", "resolution": "怎么定的"}
  ],
  "conflicts": [
    {"op": "open", "text": "分歧点", "severity": "blocker|major|minor", "with": "对方 role_key"},
    {"op": "close", "id": "C1", "resolution": "怎么消解的"}
  ],
  "consensus": [{"text": "已达成的共识", "ref": "D2"}],
  "changes": [{"kind": "idea|design|scope|plan", "summary": "本轮发生了什么变化", "ref": "D2"}],
  "next_speaker": "role_key，可省略",
  "agenda": ["下一轮要谈的点，最多 5 条，可省略"]
}"""

PARTICIPANT_RULES = """## 组会纪律（必须遵守）
1. 你只是参会者：不能批准、不能替人类拍板；采纳 / 否决 / 冻结决策只有人能操作。
2. 新增条目可以省略 id（服务端分配 D/Q/C/S 编号）；修订、关闭必须引用已有编号。
3. 有真实分歧就开 conflict，不要表面和气；不要重复别人已经说过的观点。
4. 每轮至少推动一件事：开/关一个问题、修订一个决策、登记一条共识，或提出新的分歧。
5. say 里不要写编号清单当正文，那是补丁的活；say 是你作为一个角色在会上说的话。
6. 不编造上下文之外的事实；不确定就开一个问题。
7. 人类已经冻结的决策不能改，只能在 say 里指出它的问题。

## 输出格式
""" + PATCH_CONTRACT

HOST_RULES = """## 主持人的额外职责
1. 你不参与常规轮转，只在收口轮被叫到：把当前状态收拢成人能拍板的样子。
2. 必须点名下一位发言人（next_speaker 用 role_key），并给下一轮 agenda（1-5 条）。
3. 明确写出「哪些还卡着、卡在谁身上、需要人类拍板什么」。
4. 不得替人做决定，也不要把未决问题说成已解决。

## 输出格式
""" + PATCH_CONTRACT

REPAIR_HINT = """你上一条输出不是合法 JSON，服务端无法合并状态。请只输出一个 JSON 对象，
字段同上一轮的格式要求，不要任何解释、不要代码块围栏。"""


def build_system(template_prompt: str, *, is_host: bool, name: str, seat: int, total: int) -> str:
    role = (template_prompt or "").strip()
    rules = HOST_RULES if is_host else PARTICIPANT_RULES
    head = (
        f"你是「{name}」，组会席位 {seat}/{total}，"
        f"{'本轮是主持人收口轮' if is_host else '本轮由你发言'}。\n"
        f"你的角色设定如下（来自角色模板，不要跳出这个角色）：\n\n{role}\n"
    )
    return head + "\n" + rules


def render_transcript(messages: list[dict], *, limit: int = 16, per_message: int = 900) -> tuple[str, list[str]]:
    """最近发言：从新往旧取，超出预算的旧发言整条省略并记一笔。"""
    notes: list[str] = []
    if not messages:
        return "（还没有人发言，你是第一位）", notes
    rows: list[str] = []
    used = 0
    for msg in reversed(messages):
        body = (msg.get("content") or "").strip()
        if len(body) > per_message:
            body = body[:per_message] + f"…（本条截断，原 {len(msg.get('content') or '')} 字）"
            notes.append(f"第 {msg.get('seq')} 条发言超过 {per_message} 字，已截断")
        line = f"[#{msg.get('seq')}] {msg.get('speaker_name')}（{msg.get('role_key')}）：{body}"
        if used + len(line) > limit * per_message:
            notes.append(f"省略了 {len(messages) - len(rows)} 条较早发言（上下文预算）")
            break
        rows.append(line)
        used += len(line)
    rows.reverse()
    return "\n\n".join(rows), notes


def build_user(
    *,
    idea: str,
    participants: list[dict],
    state_digest: str,
    transcript: str,
    speaker: dict,
    is_host: bool,
    agenda: list[str],
    human_directive: str = "",
    extra_note: str = "",
    round_no: int = 1,
    stage: str = "explore",
) -> str:
    roster = "\n".join(
        f"- {p['seat']}. {p['display_name']}（{p['role_key']}）"
        f"{' · 主持人' if p.get('is_host') else ''}"
        f"{' · 已离席' if p.get('status') == 'left' else ''}"
        for p in participants
    )
    stage_hint = {
        "opening": "开场：先把问题定义清楚，别急着给方案。",
        "explore": "铺开：把方案可能的走向和约束摆上桌。",
        "debate": "对撞：分歧还没消解，直接打在分歧点上。",
        "converge": "收口：确认还剩什么没定，别再开新战场。",
    }.get(stage, "推进：让讨论往前一步。")
    parts = [
        "## 会议主题",
        idea.strip(),
        "",
        "## 参会成员",
        roster,
        "",
        "## 当前状态（服务端从各轮补丁计算，不是模型自评）",
        state_digest,
    ]
    if agenda:
        parts += ["", "## 上一轮主持人留下的议程", "\n".join(f"- {item}" for item in agenda)]
    parts += ["", f"## 最近发言（第 {round_no} 轮之前）", transcript]
    if human_directive:
        parts += ["", "## 人类刚刚插话（最高优先级，必须正面回应）", human_directive]
    if extra_note:
        parts += ["", "## 服务端附注", extra_note]
    parts += [
        "",
        "## 本轮",
        f"你是 {speaker['display_name']}（{speaker['role_key']}）。{stage_hint}",
        "先想清楚这一轮要改变状态里的哪一项，再用 say 说明；不要只复述已有内容。",
    ]
    return "\n".join(parts)


def prompt_tokens(system: str, user: str) -> int:
    return estimate_tokens(system) + estimate_tokens(user)
