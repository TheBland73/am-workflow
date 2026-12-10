"""请求/响应模型（设计规格 §5.5）。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    protocol: str = "openai_chat"
    base_url: str = ""
    api_key: str | None = None
    extra_headers: dict = Field(default_factory=dict)
    timeout_s: int = 60
    max_concurrency: int = 4
    enabled: bool = True
    preset_key: str | None = None


class ModelImportIn(BaseModel):
    models: list[str] = Field(min_length=1, max_length=200)


class RoleChangeIn(BaseModel):
    """换角色不换类型：只改节点配置里的 role_key，端口与任务集保持不变。"""

    role_key: str = Field(min_length=1, max_length=64)


class ProviderPatch(BaseModel):
    name: str | None = None
    protocol: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict | None = None
    timeout_s: int | None = None
    max_concurrency: int | None = None
    enabled: bool | None = None


class ModelIn(BaseModel):
    provider_id: int
    model_name: str = Field(min_length=1, max_length=160)
    kind: Literal["http", "cli"] = "http"
    display_name: str = ""
    context_window: int = 32768
    max_output_tokens: int = 4096
    cap_tools: bool = True
    cap_json: bool = True
    cap_vision: bool = False
    price_in: float = 0.0
    price_out: float = 0.0
    enabled: bool = True


class ModelPatch(BaseModel):
    model_name: str | None = None
    kind: Literal["http", "cli"] | None = None
    display_name: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    cap_tools: bool | None = None
    cap_json: bool | None = None
    cap_vision: bool | None = None
    price_in: float | None = None
    price_out: float | None = None
    enabled: bool | None = None


class TemplatePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    system_prompt: str | None = None
    tools_json: list[str] | None = None
    default_model_id: int | None = Field(default=None, ge=1)
    max_steps: int | None = None
    stop_condition: list[str] | None = None
    meta: dict | None = None


class TemplateCreate(BaseModel):
    role_key: str = Field(min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=120)
    system_prompt: str = Field(min_length=1)
    tools_json: list[str] = Field(default_factory=list)
    memory_scope: str = "agent"
    max_steps: int = Field(default=3, ge=1, le=64)
    default_model_id: int | None = Field(default=None, ge=1)
    meta: dict = Field(default_factory=dict)


class MaterialIn(BaseModel):
    name: str = Field(default="", max_length=80)      # 留空时自动编号
    content: str = Field(min_length=1, max_length=200_000)


class RunIn(BaseModel):
    idea: str = Field(min_length=1, max_length=20000)
    template_key: str = "sdlc_v1"
    budget_tokens: int | None = None
    config: dict | None = None                        # 运行级配置：automation / params / rosters
    materials: list[MaterialIn] = Field(default_factory=list, max_length=50)


class RunConfigPatch(BaseModel):
    automation: dict | None = None
    params: dict | None = None
    rosters: dict | None = None


class ArtifactPatch(BaseModel):
    body: str = Field(min_length=1)
    status: str = "reviewed"


class GateDecision(BaseModel):
    feedback: str | None = None
    target_node: str | None = None
    decided_by: str = "human"
    artifact_body: str | None = None
    artifact_kind: str | None = None
    data: dict | None = None
    idempotency_key: str | None = None
    escalated_to: str | None = None


class GateActionRequest(GateDecision):
    """S13 的通用决策入口：action 走 12 个决策动作矩阵。"""

    action: str


class GateModePatch(BaseModel):
    mode: str = Field(pattern="^(auto|model|human)$")


class TaskIn(BaseModel):
    task_uid: str
    title: str
    deps: list[str] = Field(default_factory=list)
    design_section: str | None = None
    test_cases: list[str] = Field(default_factory=list)
    assignee: str = "dev"
    wave: int | None = None


class PlanCreate(BaseModel):
    product_name: str = Field(min_length=1, max_length=160)
    source_type: str = "text"  # artifact/upload/text
    source_ref: str | None = None
    design_text: str | None = None


class PlanTaskPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    deps: list[str] | None = None
    design_section: str | None = None
    acceptance: list[str] | None = None
    role_key: str | None = None
    node_key: str | None = None
    effort: str | None = None
    priority: str | None = None
    # 把任务挪到另一个节点（None = 不动）
    node_uid: str | None = None
    # 这次保存的版本备注（可选，进版本历史列表）
    version_note: str | None = None


class PlanNodeCreate(BaseModel):
    name: str | None = None
    type_key: str | None = None
    # 不填 = 跟随 type_key 的默认角色；填了就在计划期锁定这个位置的角色。
    role_key: str | None = None
    description: str | None = None
    x: float | None = None
    y: float | None = None


class PlanNodePatch(BaseModel):
    name: str | None = None
    type_key: str | None = None
    role_key: str | None = None
    description: str | None = None
    order_index: int | None = None
    x: float | None = None
    y: float | None = None


class PlanTaskCreate(BaseModel):
    title: str = ""
    description: str = ""
    deps: list[str] = Field(default_factory=list)
    design_section: str | None = None
    acceptance: list[str] = Field(default_factory=list)
    role_key: str = "dev"
    node_key: str | None = None
    effort: str = "M"
    priority: str = "P1"


class PlanCommit(BaseModel):
    mode: str = "save"  # save/run
    status: str = "pending"
    # 可选：本次运行的 token 预算；不传则用系统默认。
    budget_tokens: int | None = None
    # run 模式下追加「代码评审节点」与「验收门」；默认开启，可显式关闭。
    review: bool = True
    accept_gate: bool = True


class PlanLayout(BaseModel):
    """画布坐标：{task_uid: {"x": float, "y": float}}。"""

    positions: dict[str, dict[str, float]] = Field(default_factory=dict)


class PlanDep(BaseModel):
    source: str = Field(min_length=1, max_length=16)
    target: str = Field(min_length=1, max_length=16)


class TaskPatch(BaseModel):
    title: str | None = None
    deps: list[str] | None = None
    design_section: str | None = None
    test_cases: list[str] | None = None
    assignee: str | None = None
    wave: int | None = None
    status: str | None = None


class MemoryPatch(BaseModel):
    content: str | None = None
    status: str | None = None
    subject: str | None = None


class RetryIn(BaseModel):
    feedback: str | None = None
    # 增量字段全部带默认值：旧请求体（仅 feedback）保持兼容。
    reset_downstream: bool = False
    expected_status: str | None = None


class NodeResetIn(BaseModel):
    reset_downstream: bool = True
    expected_status: str | None = None


class NodeSkipIn(BaseModel):
    reason: str | None = None
    cascade_downstream: bool = False
    expected_status: str | None = None


class NodeFeedbackIn(BaseModel):
    # 必填语义由端点校验（空/缺失 → 400 feedback_required，而不是框架 422）。
    feedback: str = Field(default="", max_length=4000)


class WorkflowPut(BaseModel):
    """覆盖流程定义：definition 是整份定义（phases/nodes），name 只改显示名。"""

    definition: dict
    name: str | None = Field(default=None, max_length=160)


class WorkflowValidateIn(BaseModel):
    """预校验：不传 definition 就校验库里当前这份；传了就只校验、不落库。"""

    definition: dict | None = None
