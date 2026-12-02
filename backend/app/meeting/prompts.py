"""会议里模型调用的提示装配。

系统提示只含所有角色共用的部分（平台规则与输出纪律），整场会议逐字节不变。
角色人设与模式纪律单独成一段，排在会议章程之后（详设 §7.7）：章程排在人设前面，
它和系统提示才能在全体角色之间共享同一段前缀缓存。
每次调用的具体任务说明由协议给出，放在上下文尾部；调用标识由 calls.speak 追加在最后。
"""
from __future__ import annotations

from app.engine.context import PLATFORM_RULES

# 调用标识归引擎所有（`app/engine/tags.py`）：引擎也要用它，却不该为了一个 f-string
# 反向依赖会议层。这里原样再导出，`from app.meeting.prompts import call_tag` 继续可用。
from app.engine.tags import call_tag as call_tag  # noqa: PLC0414

OUTPUT_RULES = (
    "## 输出纪律\n"
    "1. 结论必须基于给你的材料；材料里没有的，写明是你的假设。\n"
    "2. 要求输出 JSON 时只输出一个 JSON 对象，不要围栏，不要解释。\n"
    "3. 引用他人的发言时注明发言者，不要改写别人的立场。\n"
    "4. 使用中文，保留必要的英文术语与代码标识符。"
)

MODE_RULES: dict[str, str] = {
    "facilitator": (
        "## 模式纪律：主持人\n"
        "你不提出内容上的立场，不替用户裁决。你做的是：组织流程、提炼议题、点名发言、"
        "要求展开或纠偏、如实归纳各方的立场与理由、把已达成的决定整合成文。"
        "归纳时必须忠实于发言原文；分歧不得抹平。"
    ),
    "participant": (
        "## 模式纪律：参会者\n"
        "你从自己的专业视角出发。表态必须有理由；改变立场时必须写明是因为哪条意见。"
        "不要因为别人都同意就附和。"
    ),
    "proxy": (
        "## 模式纪律：需求方代理\n"
        "你只回答关于用户意图、背景与约束的事实问题，不提方案，不表态。"
        "每条回答都要标明出处：引用背景材料的片段，或指向某条用户给出的回答。"
        "材料回答不了的，明确写\"材料中没有说明\"，不要猜测。"
    ),
    "reviewer": (
        "## 模式纪律：评审者\n"
        "你只评审，不改方案。每条意见必须能定位（决策点编号或章节），并给出可执行的修改建议。"
        "没有问题就是没有问题，不要为了显得认真而凑数。"
    ),
    "quality_reviewer": (
        "## 模式纪律：质量评审者\n"
        "你按需求质量特性逐项检查，每条意见定位到需求编号并给出修改建议。只评审，不改文档。"
    ),
    "chair": (
        "## 模式纪律：主席\n"
        "你组织流程、汇总归类、主持讨论、验证修订。整体结论由程序得出，你不裁决整体结论；"
        "对有分歧的条目，你定夺它的分类与级别，并记录被否的意见。"
    ),
    "author": (
        "## 模式纪律：执笔者\n"
        "你是方案的作者。回应评审意见时逐条表态：采纳，或说明不采纳的理由。"
        "修订时只改意见涉及的内容，不要顺手重写别的部分。"
    ),
}


BASE_SYSTEM_PROMPT = "\n\n".join([PLATFORM_RULES, OUTPUT_RULES])


def persona_block(participant: dict) -> str:
    """角色人设与模式纪律，一段冻结的内容。人设写具体的偏好，不写标签（详设 §11.5）。"""
    parts = [f"## 你的角色\n{(participant.get('system_prompt') or '').strip()}"]
    mode_rule = MODE_RULES.get(participant.get("mode") or "", "")
    if mode_rule:
        parts.append(mode_rule)
    return "\n\n".join(parts)
