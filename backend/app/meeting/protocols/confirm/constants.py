"""确认协议 / 常量与提示词。"""
from __future__ import annotations

from collections.abc import Callable

Validator = Callable[[dict], list[str]]


MODE_NAMES = {"chair": "评审主席", "checker": "语义核对者", "quality_reviewer": "质量评审者"}


KIND_NAMES = {"mechanical": "机械核对", "distorted": "走样", "missing": "遗漏",
              "added": "凭空新增", "quality": "质量评审"}


RESULT_NAMES = {"faithful": "忠实", "distorted": "走样", "missing": "遗漏"}


_FAIL_KINDS = ("mechanical", "distorted", "missing", "added")


_QUALITY_CRITERIA = ("正确", "无歧义", "完整", "一致", "有优先级", "可验证", "可修改", "可追踪")


_RANK = {"blocker": 0, "major": 1, "minor": 2}


EXPECT_INSTRUCTION = (
    "只依据决策点账本，逐个已了结的决策点写下：需求里必须出现什么内容，才算忠实于这个决策。"
    "不要评价现状，也不要引用别的内容。只输出一个 JSON 对象：\n"
    '{"expected": [{"index": "D1", "content": "需求里必须出现什么"}]}')


FIDELITY_INSTRUCTION = (
    "对照章程里的需求规格，逐个决策点判断需求是否忠实体现了账本里的结论："
    "faithful（忠实）、distorted（走样）、missing（遗漏）。走样和遗漏必须写 reason。"
    "如果某条需求的内容在账本里找不到依据，放进 added。只输出一个 JSON 对象：\n"
    '{"checks": [{"index": "D1", "result": "faithful", "reason": ""}], '
    '"added": [{"requirement": "R7", "reason": "为什么没有依据"}]}')


QUALITY_INSTRUCTION = (
    "按需求质量特性逐项检查需求规格：" + "、".join(_QUALITY_CRITERIA)
    + "；另外检查是否越界写了实现细节。每条意见定位到需求编号。只输出一个 JSON 对象：\n"
    '{"issues": [{"requirement": "R1", "criterion": "正确", "severity": "major", '
    '"problem": "……", "suggestion": "……"}]}\n'
    "没有问题的时候 issues 给空数组。")


MERGE_INSTRUCTION = (
    "下面是各方核对发现的条目清单（行首是序号）。请归类去重：不同人发现的同一问题只保留一条，"
    "被去掉的重复条目把它的序号放进 duplicates；保留的条目输出到 items，"
    "走样与遗漏的要补上它应当落在哪条需求上。只输出一个 JSON 对象：\n"
    '{"items": [{"kind": "distorted", "index": "D2", "requirement": "R3", '
    '"problem": "……", "suggestion": "……"}], "duplicates": ["3"]}')


INTAKE_INSTRUCTION = (
    "用户对需求确认结论提出了意见。请把它整理成核对清单里的条目：kind 取 quality，"
    "写明对应的需求编号、问题与修改建议。只输出一个 JSON 对象：\n"
    '{"items": [{"kind": "quality", "requirement": "R1", "problem": "……", '
    '"suggestion": "……"}]}')
