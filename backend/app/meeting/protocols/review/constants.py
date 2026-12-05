"""constants：从 review.py 切出的常量与提示词。"""

from collections.abc import Callable

Validator = Callable[[dict], list[str]]

MODE_NAMES = {"chair": "评审主席", "reviewer": "评审者", "author": "执笔者",
              "proxy": "需求方代理，只回答事实问题"}

REVIEW_BRIEF_INSTRUCTION = (
    "请为这次评审做准备：确认方案与账本齐全，列出一份检查单——评审者应当逐项核对什么。"
    "只输出一个 JSON 对象：\n"
    '{"checklist": ["检查项"]}')
REVIEW_POINTS_INSTRUCTION = (
    "先不要读方案。依据想法、简报与决策点账本，写下你这次评审会重点查什么。"
    "只输出一个 JSON 对象：\n"
    '{"focus": ["我要重点查的点"]}')
REVIEW_INSTRUCTION = (
    "请对照方案与检查单做一次独立评审。先写你看到的优点，再逐条给出问题："
    "每条写明级别、分类、位置、问题与修改建议。"
    "级别取 blocker（阻塞）、major（重要）、minor（提示）；分类取 decision（决策级，"
    "要改动已了结的决策点）或 wording（文字级，只改表述与完整性）。"
    "只输出一个 JSON 对象：\n"
    '{"strengths": ["优点"], "issues": [{"severity": "major", "category": "wording", '
    '"location": "章节或决策点编号", "problem": "哪里有问题", "suggestion": "怎么改"}]}\n'
    "没有问题时 issues 给空数组。")
# 详设 §8.2：独立评审对照方案与自己写的要点（要点步开了才用这条指令）
REVIEW_WITH_POINTS_INSTRUCTION = REVIEW_INSTRUCTION.replace(
    "请对照方案与检查单做一次独立评审。",
    "请对照方案、检查单与你先前写下的评审要点做一次独立评审。")
REVIEW_DELTA_INSTRUCTION = (
    "这是增量复审：只核对上一轮每条决策级意见的处理结果，以及改动过的决策点与章节。"
    "另外报告你新看到的问题。只输出一个 JSON 对象：\n"
    '{"strengths": [], "issues": [], "resolved": [{"id": "I1", "handled": true, "note": "怎么处理的"}]}')
REVIEW_MERGE_INSTRUCTION = (
    "请把评审者提出的意见去重、归并，确认每条的级别与分类，标注提出者；"
    "评审者之间有分歧的标 disputed。没有位置或没有修改建议的降为提示级。"
    "只输出一个 JSON 对象：\n"
    '{"issues": [{"severity": "major", "category": "wording", "location": "……", '
    '"problem": "……", "suggestion": "……", "raised_by": ["评审者"], "disputed": false}]}')
AUTHOR_RESPONSE_INSTRUCTION = (
    "请逐条回应评审意见：采纳，或说明不采纳的理由。不采纳必须有理由。"
    "如果有需要向需求方确认的事实问题，放进 ask_requester。"
    "只输出一个 JSON 对象：\n"
    '{"responses": [{"id": "I1", "accepted": true, "reason": "", "ask_requester": []}]}\n'
    "responses 必须恰好覆盖给你的每条意见。")
ANSWER_INSTRUCTION = (
    "需求方提出了下面这些事实问题。你只依据背景材料与用户给出过的回答作答。只输出一个 JSON 对象：\n"
    '{"answers": [{"text": "回答", "source": "出处"}]}\n'
    "answers 与问题逐条对应、数量相同。材料回答不了的，text 写明“材料中没有说明”，source 给空字符串。")
REVIEW_DEFEND_INSTRUCTION = (
    "你提出了这条评审意见，执笔者不采纳或与其他评审者有分歧。请为它辩护一段话："
    "为什么它成立、不改会有什么后果。只写一段话。")
REVIEW_RULE_INSTRUCTION = (
    "请对有分歧和被执笔者反驳的意见逐条定夺：keep 为 true 表示意见成立；"
    "同时给出最终分类、级别与理由；没有被采纳的意见记入 dissent。"
    "只输出一个 JSON 对象：\n"
    '{"rulings": [{"id": "I1", "keep": true, "category": "wording", "severity": "major", '
    '"note": "定夺理由", "dissent": "保留的异议"}]}')
AUTHOR_REVISE_INSTRUCTION = (
    "请按下面的文字级意见修订方案，只改被标记的内容；开头写一节“## 修改说明”逐条说明改了什么。"
    "输出完整的新版方案（Markdown），不要写“待确认问题”和“决策点索引”两节。"
    # 长方案整篇重写很容易撞上输出上限：先保结构齐全，再谈每节写多细
    "篇幅较长时优先保证六个章节齐全，宁可每节写得短一些。")
REVISE_FILL_INSTRUCTION = (
    "按下面点名的章节逐节改写：一次只写缺的那几节，缺哪节写哪节，已经齐了的节不要重写。"
    "每节开头先写一行标题（逐字照抄“## ”前缀与措辞），再写这一节的正文；"
    "不要重复已有内容，不要输出其它章节，也不要写前言或说明。"
    "每节从简，但内容要足以通过章节校验。")
#: 分段修订的轮次上限：第一轮补全部缺失的节，第二轮只补第一轮之后仍缺的节
REVISE_FILL_ROUNDS = 2
#: 逐节指令模板：每节一条，只描述这一节该写什么，标题必须照抄
REVISE_SECTION_INSTRUCTION = (
    "「{section}」：先写一行逐字照抄的标题，再写 6-12 行正文——先给做法，再给关键约束；"
    "这一节只写本节要交代的事，不要牵进别的章节。")
#: 第二轮的开场白：告诉作者哪些节已经补齐，只补剩下的
REVISE_ROUND_INSTRUCTION = (
    "第 {round_no} 轮分节改写：上一轮补齐之后仍缺下面这些节，这一轮只写它们，"
    "以前补齐的章节保持原样，不要重写整篇方案。")
REVISION_VERIFY_INSTRUCTION = (
    "请逐条确认这些文字级意见是否已经改好：fixed 为 true 表示已改好。"
    "只输出一个 JSON 对象：\n"
    '{"verified": [{"id": "I1", "fixed": true, "note": "你怎么核对的"}]}\n'
    "verified 必须恰好覆盖给你的每条意见。")
REVIEW_INTAKE_INSTRUCTION = (
    "用户对评审结论提出了意见。请把它整理成评审意见：每条写明级别、分类、位置、问题与修改建议。"
    "只输出一个 JSON 对象：\n"
    '{"issues": [{"severity": "major", "category": "wording", "location": "……", '
    '"problem": "……", "suggestion": "……"}]}')

