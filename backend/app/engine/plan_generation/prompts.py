"""PM 提示词与生成期常量：从 plan_generation 拆出的叶子模块。"""
from __future__ import annotations

import logging

log = logging.getLogger("am-workflow.plan")


SYSTEM_PROMPT = """你是软件开发计划分解器（PM Agent）。输入是一份设计规格，输出一份可被程序校验的任务候选清单。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown 围栏，不要解释文字。
2. 结构：{"product": string, "summary": string, "tasks": [任务]}
3. 每个任务字段：
   - uid: "T" + 数字，唯一，如 T1；
   - title: 6–40 字，动词开头；
   - description: 20–200 字，写清输入、动作、输出；
   - deps: 依赖的 uid 数组，必须指向本清单内已存在的任务，不能自依赖；
   - design_section: 必须逐字引用设计规格里真实存在的章节标题；
   - acceptance: 1–5 条可测试的验收标准；
   - role: dev/test/design/pm/review/ops 之一；
   - node_key: 该任务归属的通用行为节点，取 dev/review/test/design/ops/pm 之一；
     缺失时按 role 兜底。同一行为节点下的任务组成一个任务集；
   - effort: S/M/L/XL 之一；
   - priority: P0/P1/P2 之一。
4. 任务数量按用户消息里给出的区间执行，覆盖设计规格的主要模块与测试、验收；依赖必须构成有向无环图。
5. 不得把具体产品名写进通用规则；只依据本次设计规格。
"""

REPAIR_PROMPT = """你上一次的输出不是可解析的 JSON 或不符合 schema。
错误：{error}
请只重新输出一个合法 JSON 对象（无围栏、无解释），保持同样的任务内容与字段约束。"""

CONTINUE_PROMPT = """你的输出在长度上限处被截断了。请从截断处继续写，不要重复已经写过的内容，
不要重新开头、不要补 ``` 围栏、不要解释。只输出剩余的 JSON 文本（继续补完未闭合的对象、
后续任务、直到闭合 tasks 数组与最外层对象）。"""

# 输出预算：思考型模型把推理 token 也算进 max_tokens，一个跟正文无关的常量上限会让它
# 「思考到没预算写正文」。所以预算按上下文窗口算，只在窗口不够时才收缩。
_MIN_OUTPUT_TOKENS = 1024
_GENEROUS_OUTPUT_TOKENS = 16384
_INPUT_TOKEN_ESTIMATE = 512

# 输入侧：一次调用能喂多少字规格，同样不能写死。固定 16000 字在 context_window 只有
# 8192 的模型上会直接 400（16000 字约 1.9 万 token），连输入都放不下。所以按窗口的
# 一部分算，超出就按章节分块。
_INPUT_CONTEXT_RATIO = 0.45
_CHARS_PER_TOKEN = 1.2
_MIN_FEED_CHARS = 2000
_MAX_FEED_CHARS = 24000

# 截断后最多续写几次。思考 token 与正文共用一次调用的额度，长任务清单常常一次写不完。
_CONTINUATION_ROUNDS = 2
_CONTINUATION_INPUT = 8000

# 分批生成时每批的任务区间：只按该批覆盖的章节数估，避免某一批把全局额度吃光。
SYSTEM_MIN_PER_BATCH = 3
MAX_TASKS_PER_BATCH = 40
TASKS_PER_SECTION_BATCH = 2
