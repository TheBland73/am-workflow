"""可复用的任务槽：角色声明槽的形状，计划层再把任务塞进去。"""

from __future__ import annotations

from ..spec import TaskSlot

# ---------------- 可复用的任务槽 ----------------
SLOT_IMPL = TaskSlot(
    "impl", "实现任务", "要写的代码或要改的文件；一个任务就是一个可独立评审的提交单元。",
    required=False, multiple=True, role_keys=("dev", "specialist", "frontend", "backend"),
)
SLOT_VERIFY = TaskSlot(
    "verify", "验证任务", "一条能给出退出码的命令，或一组断言。没有验证任务的门禁什么也没验。",
    required=True, multiple=True, role_keys=("verify", "test", "qa"),
)
SLOT_REVIEW = TaskSlot(
    "review", "评审任务", "评审视角（结构 / 边界 / 安全 / 可维护性）；评审者不能同时是实施者。",
    required=False, multiple=True, role_keys=("review", "critic", "senior_qa", "sqa"),
)
SLOT_AC = TaskSlot(
    "ac", "验收条目", "由需求条目拆出的 Given/When/Then 判据，逐条勾选。",
    required=True, multiple=True, role_keys=("ac", "requirement", "verify"),
)
SLOT_TRACE = TaskSlot(
    "trace", "追溯链接", "需求编号、设计分节、任务与测试用例之间的对照关系。",
    required=True, multiple=True, role_keys=("trace", "requirement", "design", "task"),
)
SLOT_FIX = TaskSlot(
    "fix", "修复任务", "针对阻断项的对症修复；必须写明文件与位置。",
    required=False, multiple=True, role_keys=("dev", "specialist"),
)
SLOT_EVAL = TaskSlot(
    "eval", "评测用例", "离线评测集里的一条：输入、期望、阈值。",
    required=False, multiple=True, role_keys=("eval", "test"),
)

