"""讨论协议的提示词与词表常量。

一屏内能改完的措辞都在这里；校验与流程不在此文件。
"""
from __future__ import annotations

from collections.abc import Callable

from app.meeting import proposal

Validator = Callable[[dict], list[str]]

CLOSURE_TEXT = {
    "unanimous": "全体一致：一个决策点要等所有参会者都表态“支持”或“有保留支持”才算了结。",
    "no_objection": "无反对即可：没有人反对、也没有人需要更多信息就算了结；弃权不阻塞。",
    "facilitator_rules": ("主持人裁决：交锋达到规定次数后仍未一致的决策点，由主持人裁决并写明理由，"
                          "反对意见记入异议。"),
}

CONSENSUS_OPTIONS = [
    {"key": "integrate", "label": "带着分歧整合", "action": "approve",
     "description": "未了结的决策点记为“待确认问题”，写进方案，由你在方案确认时决定。"},
    {"key": "continue", "label": "给指导语继续讨论", "action": "reject",
     "description": "驳回并写下你的意见，会议带着它再讨论一轮。"},
    {"key": "delegate", "label": "授权主持人裁决", "action": "approve",
     "description": "主持人为未了结的决策点做裁决并写明理由，反对意见记入异议。"},
]

REASON_TEXT = {
    "all_closed": "按闭合规则，本轮的决策点已经全部了结。",
    "round_end": "这一轮结束了，还有决策点没有达成一致。",
    "stall": "连续几轮没有人改变立场，讨论陷入停滞。",
    "rounds_max": "讨论轮次已到上限，仍有决策点没有达成一致。",
}

CONSENSUS_TITLES = {
    "all_closed": "本轮的决策点已全部了结",
    "round_end": "一轮讨论结束，请确认共识",
    "stall": "讨论陷入停滞，请决定怎么处理",
    "rounds_max": "讨论轮次已到上限，请决定怎么处理",
}

MODE_NAMES = {"facilitator": "主持人", "participant": "参会者", "proxy": "需求方代理，只回答事实问题"}

SOURCE_NAMES = {"user": "用户回答", "proxy": "需求方代理，依据背景材料或用户回答", "assumption": "假设"}

_EXCHANGE_KINDS = ["claim", "challenge", "respond", "question", "answer"]

_FEEDBACK_KINDS = ["user_feedback", "user_guidance", "user_intervention"]

_ROUND_KINDS = [*_EXCHANGE_KINDS, "exchange_summary"]

BRIEF_INSTRUCTION = (
    "\n\n做会前准备。依据上面的想法原文与背景材料，写一份简报，并列出需要向需求方澄清的问题。"
    "想法过于笼统时，把说不清的地方列成问题；材料里已经写明的不要再问。只输出一个 JSON 对象：\n"
    '{"brief": "目标、用户、约束、假设", "questions": ["需要澄清的问题"]}\n'
    "没有要澄清的问题时，questions 给空数组。")

ANSWER_INSTRUCTION = (
    "需求方提出了下面这些澄清问题。你只依据背景材料里写明的内容回答。只输出一个 JSON 对象：\n"
    '{"answers": [{"text": "回答", "source": "出处：引用背景材料的片段"}]}\n'
    "answers 与问题逐条对应、数量相同。材料回答不了的，text 写明“材料中没有说明”，source 给空字符串。")

ROSTER_INSTRUCTION = (
    "请为这场讨论提议参会名单：从角色库里挑选视角互补的角色，覆盖这个想法涉及的主要风险。"
    "库里没有合适的视角时，可以提临时角色：role_key 留空，并写出 display_name 与 persona"
    "（人设写具体的偏好，不写标签）。只输出一个 JSON 对象：\n"
    '{"participants": [{"role_key": "architect", "display_name": "可省略", '
    '"persona": "临时角色的人设", "reason": "为什么请它"}]}')

POSITION_INSTRUCTION = (
    "请写下你的立场简报。从你的专业视角出发，写具体的偏好和理由；这一步你看不到别人的立场。"
    "只输出一个 JSON 对象：\n"
    '{"must": ["必须保证的事项"], "risks": ["主要风险"], "route": "你建议的路线", "questions": ["疑问"]}')

AGENDA_INSTRUCTION = (
    "请把各方的立场合并成一份决策点清单：只保留影响实现、必须由会议了结的 3–6 个问题。"
    "每个决策点有一个明确的问题和几个候选项，并注明是谁提出来的。立场一致、无需选择的不要列；"
    "实现细节不要列为决策点。只输出一个 JSON 对象：\n"
    '{"points": [{"title": "短标题", "question": "要决定什么", "options": ["候选一", "候选二"], '
    '"raised_by": "提出者"}]}')

STANCE_INSTRUCTION = (
    "请阅读全部立场和完整的决策点清单，对每个决策点表态。不要因为别人都同意就附和。"
    "只输出一个 JSON 对象：\n"
    '{"stances": [{"index": "D1", "level": 1, "reason": "理由", "choice": "你支持的候选项"}], '
    '"new_points": [{"title": "清单遗漏的决策点", "question": "", "options": [], "level": 5, "reason": ""}]}\n'
    "level：1 支持，2 有保留支持（写明顾虑），3 弃权（写明原因），4 需更多信息（写明缺什么），"
    "5 反对（写理由和替代建议）。new_points 可省略。")

RESTANCE_INSTRUCTION = (
    "本轮交锋结束了，请对账本里每个未了结的决策点重新表态。"
    "如果你改变了立场，reason 必须写明是因为哪条意见；没有改变就沿用原来的理由。"
    "只输出一个 JSON 对象：\n"
    '{"stances": [{"index": "D1", "level": 1, "reason": "理由", "choice": "你支持的候选项"}], '
    '"new_points": []}\n'
    "level：1 支持，2 有保留支持（写明顾虑），3 弃权（写明原因），4 需更多信息（写明缺什么），"
    "5 反对（写理由和替代建议）。new_points 没有新问题时给空数组。"
    # 每次 speak 都是独立调用，上一次的示例不在上下文里：这里必须把 schema 写全，
    # 不能写「格式同上」。真机上 restance 的走形绝大多数来自这一句。
    )

SUMMARY_INSTRUCTION = (
    "请为每个未了结的决策点写一段交锋摘要：各方的主张、各自的理由、有没有人改变立场、还差什么。"
    "忠实于发言原文，分歧不得抹平。只输出一个 JSON 对象：\n"
    '{"summaries": [{"index": "D1", "summary": "交锋摘要"}]}')

RULING_INSTRUCTION = (
    "请为这些决策点做出裁决并写明理由。裁决要回应当前各方的理由，不偏向任何一方；"
    "没有被采纳的意见记入 dissent，不要抹掉。只输出一个 JSON 对象：\n"
    '{"rulings": [{"index": "D1", "conclusion": "结论", "rationale": "裁决理由", "dissent": "保留的异议"}]}')

PROPOSAL_INSTRUCTION = (
    "请按决策点账本写一份《建设方案》，只输出 Markdown 正文，不要围栏。依次包含：\n"
    "## 目标与成功标准\n## 范围（必做 / 不做）\n"
    "## 总体方案（逐个决策点写结论和依据，标注决策点编号，如 D1）\n"
    "## 关键流程\n## 里程碑与验收\n## 风险与缓解\n"
    "已了结的决策点按账本的结论写；待定的决策点按各方的理由如实写出分歧，不要替用户决定。"
    "不要写“待确认问题”和“决策点索引”两节，它们由程序附在后面。")

REVISION_INSTRUCTION = (
    "这份方案需要修订。在上一版的基础上处理账本里改动的决策点：开头先写一节“## 修改说明”，"
    "逐条写明改了哪个决策点、改成了什么、依据是什么；没有改动的部分原样保留。"
    "输出完整的新版方案，依次包含：\n"
    "## 目标与成功标准\n## 范围（必做 / 不做）\n## 总体方案\n## 关键流程\n"
    "## 里程碑与验收\n## 风险与缓解\n"
    "不要写“待确认问题”和“决策点索引”两节。")

CHECK_INSTRUCTION = (
    "请阅读这份建设方案初稿，逐个确认已了结的决策点是否被如实反映：结论对不对、依据有没有被改写、"
    "你此前标记的顾虑有没有交代。只输出一个 JSON 对象：\n"
    '{"ok": true, "issues": []}\n'
    '发现问题时写 {"ok": false, "issues": [{"index": "D1", "problem": "哪里没有如实反映"}]}。'
    "只看事实，不借机重开已经了结的讨论。")

REVISE_INSTRUCTION = (
    "参会者对方案初稿提出了复核意见。请只修改被标记的决策点涉及的内容，其他部分原样保留；"
    "开头写一节“## 修改说明”逐条回应。输出完整的新版方案，依次包含：\n"
    "## 目标与成功标准\n## 范围（必做 / 不做）\n## 总体方案\n## 关键流程\n"
    "## 里程碑与验收\n## 风险与缓解\n"
    "不要写“待确认问题”和“决策点索引”两节。")

REOPEN_INSTRUCTION = (
    "会议带着一份反馈续开。请判断这份反馈要求重开哪些决策点：已有的给出 index；"
    "反馈涉及账本里没有的问题时新建，给出 title、question、options。至少处理出一个决策点。"
    "只输出一个 JSON 对象：\n"
    '{"points": [{"index": "D2", "title": "", "question": "", "options": []}], "note": "你对反馈的理解"}')

PROPOSAL_SECTIONS = proposal.PROPOSAL_SECTIONS
