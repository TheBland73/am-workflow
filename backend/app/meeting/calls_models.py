"""参会者的模型解析与整场会议的输入预算。

从 `calls.py` 拆出（行为零变化）：模型选择顺序与预算口径是全场共用的，单独成模块
便于压测与测试替身直接替换，不必牵进 `speak` 的一整套上下文装配。
"""
from __future__ import annotations

from app.engine.runners import NodeFailureError
from app.llm.budget import ContextBudget
from app.llm.pool import ProviderError, pool
from app.meeting.calls_output import _facade
from app.meeting.session import MeetingSession


def _model_for(participant: dict):
    """先取参会者绑定的模型，再取角色默认模型，再退到主持人的模型。"""
    model = None
    if participant.get("model_id"):
        try:
            model = pool.load_model(int(participant["model_id"]))
        except ProviderError:
            model = None
    if model is None and participant.get("role_key"):
        model = pool.pick_role_model(participant["role_key"])
    if model is None:
        model = pool.pick_role_model("facilitator")
    if model is None:
        raise NodeFailureError(
            "尚未配置可用模型：请先在「设置 → 供应商」添加供应商与模型并测试连接", fatal=True)
    return model


def meeting_input_budget(mtg: MeetingSession, default: int = 32_000) -> int:
    """这场会议里最小的可用输入预算：章程按它截，保证每个参会者都装得下同一份章程。"""
    budgets: list[int] = []
    for participant in mtg.participants():
        try:
            model = _facade()._model_for(participant)
        except NodeFailureError:
            continue
        budgets.append(ContextBudget(model.context_window, model.max_output_tokens).input_budget)
    return min(budgets) if budgets else default
