export type RunStatus =
  | "created" | "running" | "paused" | "waiting_human" | "finished" | "failed" | "stopped";

export interface Run {
  id: string;
  workflow_id: number;
  status: RunStatus;
  current_phase: string | null;
  idea: string;
  created_at: string | null;
  finished_at: string | null;
  budget_tokens: number;
  error: string | null;
  nodes_total?: number;
  nodes_done?: number;
  /** 编排来源：三字段全空 = 非编排产生的运行（模板直跑 / 历史 legacy） */
  plan_id?: string | null;
  plan_version?: number | null;
  definition_hash?: string | null;
}

export interface NodeAttemptInfo {
  attempt_no: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  tokens_in: number;
  tokens_out: number;
  error: string | null;
}

export interface Node {
  id: number;
  node_key: string;
  type: string;
  name: string;
  phase: string;
  status: string;
  assignee: Record<string, unknown>;
  deps: string[];
  wave: number | null;
  max_attempts: number;
  attempts: number;
  config: Record<string, unknown>;
  attempt?: NodeAttemptInfo | null;
}

export interface NodeAttemptDetail {
  id: number;
  attempt_no: number;
  model_id: number | null;
  status: string;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  tokens_in: number;
  tokens_out: number;
}

export interface NodeMessage {
  role: string;
  content: string;
  tool_call_id?: string | null;
}

/** 上下游节点的轻量引用（GET /nodes/{id}）。 */
export interface NodeDownstreamRef {
  node_key: string;
  name: string;
  status: string;
}

/** 节点当前挂起的人工门（GET /nodes/{id}）；无门时为 null。 */
export interface NodeGateRef {
  id: number;
  node_id: number;
  node_key: string;
  status: string;
}

export type NodeDetail = Omit<Node, "attempts"> & {
  attempts: NodeAttemptDetail[];
  messages: NodeMessage[];
  max_attempts: number;
  order_index: number;
  run_status: string;
  upstream: NodeDownstreamRef[];
  downstream: NodeDownstreamRef[];
  open_gate: NodeGateRef | null;
  can_retry: boolean;
  can_reset: boolean;
  can_skip: boolean;
  can_feedback: boolean;
  can_edit_config: boolean;
  events: StreamEvent[];
  artifact_kinds: string[];
};

/** POST /nodes/{id}/retry 请求体。expected_status 用于幂等保护（契约 §4）。 */
export interface RetryNodeBody {
  feedback?: string;
  reset_downstream?: boolean;
  expected_status?: string;
}

/** POST /nodes/{id}/reset 请求体。 */
export interface ResetNodeBody {
  reset_downstream?: boolean;
  expected_status?: string;
}

/** POST /nodes/{id}/skip 请求体。 */
export interface SkipNodeBody {
  reason?: string;
  cascade_downstream?: boolean;
  expected_status?: string;
}

/** 节点动作端点的统一响应（契约 §4；feedback 响应没有 run_id）。 */
export interface NodeActionResponse {
  node_id: number;
  status: string;
  run_id?: string;
  reset_nodes?: string[];
  closed_gates?: number;
  feedback?: string;
}

export interface Task {
  task_uid: string;
  title: string;
  deps: string[];
  design_section?: string | null;
  test_cases: string[];
  assignee: Record<string, unknown>;
  wave: number | null;
  status: string;
}

export interface Gate {
  id: number;
  node_id: number;
  node_key: string;
  status: string;
  feedback: string | null;
  decided_by: string | null;
  created_at?: string | null;
  decided_at: string | null;
  title?: string | null;
  description?: string | null;
  /** 门禁关联的工件种类；快照行直接带这个字段，旧数据回退到节点配置。 */
  artifact?: string | null;
  /** 会议内确认点的类型（clarify / roster / consensus / escalation）；普通人工门为空。 */
  kind?: string | null;
  /** 会议内确认点所属会议；普通人工门为空。 */
  meeting_id?: number | null;
  /** 门的载荷与判定（确认点带 unresolved 议题、表态矩阵等）。 */
  payload?: Record<string, unknown>;
  decision?: Record<string, unknown>;
  /** 驳回时要带回的 target_node（后端能自动推断前，前端照抄这个字段）。 */
  reject_target?: string | null;
}

export interface ArtifactRecord {
  kind: string;
  version: number;
  path: string;
  status: string;
  created_by_node: string | null;
}

export interface Usage {
  tokens_in: number;
  tokens_out: number;
  total: number;
  remaining: number;
  budget: number;
}

export interface NodeMetric {
  node_key: string;
  type: string;
  name: string;
  phase: string;
  status: string;
  attempts: number;
  retries: number;
  exec_ms: number;
  tokens_in: number;
  tokens_out: number;
  last_error: string | null;
}

export type ReviewSeverity = "blocker" | "major" | "minor";

export interface ReviewIssue {
  severity: ReviewSeverity;
  task_uid: string;
  file: string;
  message: string;
  suggestion: string;
}

export interface ReviewHistoryItem {
  round: number;
  verdict: string;
  issues?: number;
  blocking?: number;
  at?: string;
  summary?: string;
}

export interface ReviewNodeMetric {
  node_key: string;
  name: string;
  verdict: string | null;
  round: number;
  max_rounds: number;
  issues: number;
  blocking: number;
  summary: string;
  reviewed_at: string | null;
  attempts: number;
  exec_ms: number;
  blocks: number;
  history: ReviewHistoryItem[];
}

export interface ReviewMetrics {
  total: number;
  verdict: string | null;
  round: number;
  max_rounds: number;
  first_pass: boolean;
  rework_count: number;
  blocks: number;
  issues: number;
  blocking: number;
  severities: Record<string, number>;
  avg_review_ms: number;
  nodes: ReviewNodeMetric[];
}

export interface RunReview {
  available: boolean;
  run_id: string;
  run_status: string;
  node_id?: number;
  node_key?: string;
  node_status?: string;
  verdict?: string | null;
  summary?: string | null;
  issues: ReviewIssue[];
  blocking: number;
  targets: string[];
  round: number;
  max_rounds: number;
  reviewed_at?: string | null;
  files: string[];
  history: ReviewHistoryItem[];
  escalated: boolean;
  can_rework: boolean;
  artifact?: ArtifactRecord | null;
  body?: string;
}

export interface RunMetrics {
  run_id: string;
  status: string;
  wall_ms: number;
  nodes: Record<string, number>;
  execution: {
    attempts: number;
    retries: number;
    busy_ms: number;
    avg_attempt_ms: number;
    p95_attempt_ms: number;
    max_attempt_ms: number;
    stale_attempts: number;
  };
  usage: {
    tokens_in: number;
    tokens_out: number;
    total: number;
    estimated_cost: number;
  };
  gates: {
    total: number;
    open: number;
    approved: number;
    rejected: number;
    avg_decision_ms: number;
    open_wait_ms: number;
  };
  events: number;
  per_node: NodeMetric[];
  review?: ReviewMetrics;
}

export interface Snapshot {
  run: Run;
  workflow: { key: string; name: string; phases: string[] };
  phase_names: Record<string, string>;
  nodes: Node[];
  tasks: Task[];
  gates: Gate[];
  artifacts: ArtifactRecord[];
  usage: Usage;
  stats: { events: number; event_types: number; tool_calls: number };
}

export interface StreamEvent {
  seq: number | null;
  type: string;
  node_id: number | null;
  ts: string;
  payload: Record<string, unknown>;
}

export interface Provider {
  id: number;
  name: string;
  protocol: string;
  base_url: string;
  api_key_masked: string;
  has_key: boolean;
  extra_headers: Record<string, string>;
  timeout_s: number;
  max_concurrency: number;
  enabled: boolean;
  models_count: number;
  models_created?: number;
}

export interface RemoteModel {
  id: string;
  owned_by: string;
  created: number;
}

export interface TestResult {
  ok: boolean;
  message: string;
  latency_ms?: number;
  reply?: string;
  models?: RemoteModel[];
}

export interface ModelEntry {
  id: number;
  provider_id: number;
  model_name: string;
  display_name: string;
  context_window: number;
  max_output_tokens: number;
  cap_tools: boolean;
  cap_vision: boolean;
  cap_json: boolean;
  price_in: number | null;
  price_out: number | null;
  enabled: boolean;
}

export interface AgentTemplate {
  id: number;
  role_key: string;
  name: string;
  system_prompt: string;
  tools_json: string[];
  memory_scope: string;
  default_model_id: number | null;
  max_steps: number;
  /** 内置角色（由代码播种）不能删除；自定义角色的 builtin 为 false */
  builtin?: boolean;
  stop_condition?: string[];
  /** 会议元数据（后端 agent_templates.meta_json）：标了能参加哪种会议 */
  meta?: { meeting_roles?: string[]; [key: string]: unknown } | null;
}

export interface Preset {
  key: string;
  name: string;
  protocol: string;
  base_url: string;
  models: Array<{
    model_name: string;
    display_name: string;
    context_window: number;
    max_output_tokens: number;
    cap_tools?: boolean;
    cap_json?: boolean;
  }>;
}

/* ---------- 编排工作台（ORCH-01） ---------- */

export type PlanStatus =
  | "draft" | "generating" | "generated" | "validating"
  | "valid" | "invalid" | "editing" | "committed" | "archived" | "failed";

export type PlanSourceType = "artifact" | "upload" | "text";
export type TaskRole = "dev" | "test" | "design" | "pm" | "review" | "ops";
export type TaskEffort = "S" | "M" | "L" | "XL";
export type TaskPriority = "P0" | "P1" | "P2";

export interface PlanSection {
  level: number;
  title: string;
  line: number;
  key: string;
}

export interface PlanTask {
  /** 任务所属节点（plan_nodes.node_uid），空 = 未分组 */
  node_uid?: string | null;
  id: number;
  task_uid: string;
  title: string;
  description: string;
  deps: string[];
  design_section: string;
  acceptance: string[];
  role_key: TaskRole;
  /** 行为节点标签（dev/review/test/design/ops/pm）；老数据可能没有 */
  node_key?: string;
  effort: TaskEffort;
  priority: TaskPriority;
  order_index: number;
  /** 任务内容版本号：内容每改一次 +1，历史在 plan_task_versions */
  version: number;
  /** 显示用三段式版本，如 "1.2.0" */
  version_label: string;
}

/** 任务版本列表项——只有定位与说明，正文按需再取。 */
export interface PlanTaskVersion {
  version: number;
  /** 显示用三段式版本，如 "1.2.0" */
  label: string;
  task_uid: string;
  title: string;
  /** user = 你改的；generate = 计划生成；system = 历史建档 */
  created_by: string;
  note: string | null;
  created_at: string | null;
}

/** 任务版本详情——列表项 + 该版完整内容。 */
export interface PlanTaskVersionDetail extends PlanTaskVersion {
  description: string;
  deps: string[];
  design_section: string;
  acceptance: string[];
  role_key: TaskRole;
  node_key?: string;
  effort: TaskEffort;
  priority: TaskPriority;
}

/** 一条任务的全部版本：current 是当前版本号，items 新→旧。 */
export interface PlanTaskVersions {
  task_uid: string;
  current: number;
  items: PlanTaskVersion[];
}

/** 计划里的一层「节点」：任务的容器（计划 → 节点 → 任务 → 任务版本）。 */
export interface PlanNode {
  node_uid: string;
  name: string;
  type_key: string;
  order_index: number;
  x: number | null;
  y: number | null;
  task_count: number;
  task_uids: string[];
  latest_version: string | null;
  latest_version_no: number;
  /** 节点有效角色；由后端解析显式覆盖或类型默认得到 */
  role_key?: string | null;
  /** role_key 是否来自节点显式覆盖（false = 跟随类型默认） */
  role_explicit?: boolean;
  /** 一句话说明这个位置要做什么；画布就地编辑会写回这里 */
  description?: string | null;
  created_at: string | null;
}

export interface PlanNodes {
  plan_id: string;
  total: number;
  items: PlanNode[];
}

/* ---------- 编排连线（非串行编排） ---------- */

/** 边的语义：编排图不是流水线，一条边说明一种流转。 */
export type PlanEdgeKind = "flow" | "parallel" | "join" | "rework" | "reject" | "approve";

/** 一条连线：from_node → to_node，kind 决定画法与引擎语义。 */
export interface PlanEdge {
  from_node: string;
  to_node: string;
  kind: PlanEdgeKind;
  label: string;
  /** 触发条件，例如 `verdict == block`（返工）或 `gate == rejected`（驳回） */
  condition: string;
  order_index: number;
}

export interface PlanEdges {
  plan_id: string;
  total: number;
  items: PlanEdge[];
}

/* ---------- 节点角色 ---------- */

/** 角色家族：判定 / 执行 / 协作……由后端注册表给出。 */
export interface RoleFamily {
  label: string;
  desc: string;
}

/** 角色声明的任务槽：一个位置允许挂什么任务。 */
export interface RoleTaskSlot {
  slot_key: string;
  label: string;
  desc: string;
  required: boolean;
  multiple: boolean;
  /** 空数组 = 兜底槽，不按角色筛选 */
  role_keys: string[];
}

/** 角色定义（目录项与节点角色详情共用）。 */
export interface RoleSpec {
  role_key: string;
  name: string;
  family: string;
  /** 后端附带的展示名；没有时前端按家族 key 兜底 */
  family_label?: string;
  node_type: string;
  kind: string;
  criteria: string;
  criteria_label?: string;
  mount_policy: string;
  blocking: boolean;
  human: boolean;
  dynamic: boolean;
  idempotent: boolean;
  description: string;
  when: string;
  logic: string;
  stage: string;
  task_slots: RoleTaskSlot[];
  evidence: string[];
  delegates: string;
  aliases: string[];
  legacy_types: string[];
}

/** 目录里的家族分组：后端按数组返回，同时带上该家族的角色。 */
export interface RoleFamilyEntry extends RoleFamily {
  key: string;
  roles: RoleSpec[];
}

/** 落在某个节点上的任务（角色视角）。 */
export interface NodeRoleTask {
  task_uid: string;
  title: string;
  role_key?: string;
  node_key?: string | null;
  slot?: string | null;
}

/** 槽位预览：槽定义 + 实际落进来的任务。
 * 后端有两种序列化形状（槽定义嵌套在 slot 里，或平铺），这里都兼容。 */
export interface NodeRoleSlot {
  /** 平铺形状 */
  slot_key?: string;
  label?: string;
  desc?: string;
  required?: boolean;
  multiple?: boolean;
  role_keys?: string[];
  /** 嵌套形状 */
  slot?: RoleTaskSlot;
  filled?: boolean;
  tasks: NodeRoleTask[];
}

/** 挂载问题：blocking 决定是否卡住后续流程。 */
export interface NodeRoleIssue {
  code: string;
  message: string;
  /** 平铺形状的槽位 key，可能是空字符串 */
  slot?: string;
  /** 后端实际字段 */
  slot_key?: string;
  /** 后端实际严重度；blocking=true 才是卡点 */
  severity?: string;
  /** 部分响应直接给布尔值 */
  blocking?: boolean;
  task_uid?: string;
}

/** GET /plans/{plan_id}/roles/{node_uid} */
export interface NodeRoleView {
  plan_id: string;
  node_uid: string;
  /** 节点实际生效的角色 key */
  node_role: string;
  role: RoleSpec;
  task_count: number;
  tasks: NodeRoleTask[];
  slots: NodeRoleSlot[];
  unassigned: NodeRoleTask[];
  issues: NodeRoleIssue[];
  blocking: number;
  mount_policy: string;
}

/** GET /roles：家族有数组（当前后端）和 key→对象（旧响应）两种形状。 */
export interface RoleCatalog {
  count: number;
  families: RoleFamilyEntry[] | Record<string, RoleFamily>;
  /** 判据形态字典，面板用不到但保留完整契约 */
  criteria?: Array<{ key: string; label?: string; desc?: string }>;
  roles: RoleSpec[];
}

export interface PlanMetrics {
  task_count?: number;
  wave_count?: number;
  max_parallel?: number;
  critical_path_tasks?: number;
  critical_path_points?: number;
  total_points?: number;
  role_distribution?: Record<string, number>;
}

export interface PlanValidationError {
  code: string;
  message: string;
  task_uid?: string | null;
  hint?: string;
  details?: Record<string, unknown>;
}

export interface PlanValidation {
  ok: boolean;
  errors: PlanValidationError[];
  warnings?: PlanValidationError[];
}

export interface PlanCoverageSection {
  title: string;
  key: string;
  level: number;
  line: number;
  tasks: string[];
}

export interface PlanCoverage {
  total: number;
  covered: number;
  ratio: number;
  sections: PlanCoverageSection[];
  uncovered: string[];
  orphan_tasks: string[];
}

export interface PlanDagEdge {
  from: string;
  to: string;
}

export interface PlanSnapshot {
  version: number;
  metrics: PlanMetrics;
  waves: Record<string, string[]>;
  critical_path: string[];
  dag: { nodes?: string[]; edges?: PlanDagEdge[] };
  coverage?: PlanCoverage;
  validation: PlanValidation;
  is_valid: boolean;
  created_at: string | null;
}

export interface PlanSnapshotDetail extends PlanSnapshot {
  /** 该版本里的任务原样快照（只读回看用，字段与 /plans/{id} 的 tasks 同构） */
  tasks: PlanSnapshotTask[];
}

export interface PlanSnapshotTask {
  task_uid: string;
  title: string;
  description: string;
  deps: string[];
  design_section: string | null;
  acceptance: string[];
  role_key: TaskRole;
  node_key: string;
  effort: TaskEffort;
  priority: TaskPriority;
}

export interface PlanPoint {
  x: number;
  y: number;
}

export interface PlanHeader {
  id: string;
  product_name: string;
  source_type: PlanSourceType;
  source_ref: string | null;
  status: PlanStatus;
  model_id: number | null;
  model_name?: string | null;
  error: string | null;
  run_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  design_text?: string;
  raw_output?: string | null;
  sections: PlanSection[];
  budget_tokens?: number;
  layout?: Record<string, PlanPoint>;
}

export interface PlanDetail {
  plan: PlanHeader;
  tasks: PlanTask[];
  snapshot: PlanSnapshot | null;
}

export type PlanPhaseEdgeKind = "critical" | "handoff" | "normal";

export interface PlanPhaseTask {
  uid: string;
  title: string;
  role: TaskRole;
  effort: TaskEffort;
  priority: TaskPriority;
  critical: boolean;
  deps: string[];
}

export interface PlanPhase {
  index: number;
  title: string;
  key: string;
  line: number;
  task_count: number;
  roles: Partial<Record<TaskRole, number>>;
  points: number;
  cross_links: number;
  tasks: PlanPhaseTask[];
}

export interface PlanPhaseEdge {
  from: string;
  to: string;
  kind: PlanPhaseEdgeKind;
  cross: boolean;
}

export interface PlanPhases {
  plan_id: string;
  product_name: string;
  status: PlanStatus;
  total_tasks: number;
  phase_count: number;
  total_sections: number;
  covered_sections: number;
  coverage_ratio: number;
  uncovered: string[];
  orphan_tasks: string[];
  critical_path: string[];
  edges: PlanPhaseEdge[];
  phases: PlanPhase[];
}

export type PlanActivityKind = "created" | "generate" | "validate" | "commit" | "archive";

export interface PlanActivityItem {
  at: string | null;
  kind: PlanActivityKind;
  title: string;
  detail: string;
  version?: number | null;
  ok?: boolean | null;
  errors?: string[];
  warnings?: string[];
  stats?: { tasks: number; sections: number; covered: number; points: number };
  run_id?: string | null;
}

export interface PlanActivity {
  plan_id: string;
  items: PlanActivityItem[];
}

export interface PlanListItem {
  id: string;
  product_name: string;
  source_type: PlanSourceType;
  status: PlanStatus;
  error: string | null;
  run_id: string | null;
  task_count: number;
  metrics: PlanMetrics;
  updated_at: string | null;
}

export interface PlanEvent {
  seq: number;
  type: "plan_token" | "plan_generated" | "plan_failed";
  payload: { token?: string; status?: string; plan_id?: string; error?: string; [key: string]: unknown };
}

/* ---------- 会议（run 内节点实例） ----------
 * 会议不再是独立实体：它挂在某个 run 的某个节点上（PR16 的 meeting 协议运行时），
 * 所以标识是 (run_id, node_id)，接口都在 /runs/{runId}/meetings 下。 */

export interface MeetingSummary {
  id: number;
  run_id: string;
  node_id: number;
  node_key: string;
  protocol: string;
  status: string;
  phase: string;
  round: number;
}

export interface Participant {
  id: number;
  meeting_id: number;
  role_key: string | null;
  display_name: string;
  mode: string;
  system_prompt: string;
  model_id: number | null;
  source: string;
  expertise: string[];
  status: string;
  position: number;
}

export interface ParticipantIn {
  role_key?: string | null;
  display_name: string;
  persona?: string;
  model_id?: number | null;
  mode?: string;
}

export interface MeetingTurn {
  id: number;
  seq: number;
  round: number;
  phase: string;
  speaker_id: number | null;
  speaker_name: string;
  kind: string;
  decision_point_id: number | null;
  content: string;
  structured: Record<string, unknown>;
  reply_to: number | null;
  tokens_in: number;
  tokens_out: number;
  cached_tokens: number;
}

/** 议点账本：确认点的一条 D1/D2…，带表态矩阵。 */
export interface DecisionPoint {
  id: number;
  meeting_id: number;
  index: number;
  title: string;
  question: string;
  options: string[];
  raised_by: string | null;
  status: string;
  conclusion: string | null;
  rationale: string | null;
  exchange_summary: string | null;
  stances: Record<string, unknown>;
  origin_round: number | null;
  closed_round: number | null;
  superseded_by: number | null;
}

/** 会议评审意见（review 协议账本项，与评审节点的 ReviewIssue 不是一回事）：
 * id 形如 I1，人可改判采纳与否。 */
export interface MeetingIssue {
  id: string;
  severity?: string;
  category?: string;
  location?: string;
  problem?: string;
  suggestion?: string;
  accepted?: boolean;
  disposition?: string;
}

export interface MeetingDetail {
  meeting: MeetingSummary;
  participants: Participant[];
  decision_points: DecisionPoint[];
  /** 会议挂着的确认点（gates.kind 非空的那几个）。 */
  checkpoints: Gate[];
  turn_count: number;
  node_status: string | null;
  /** 评审意见账本（discussion / confirm 协议为空数组）。 */
  issues: MeetingIssue[];
}

/** 跨运行会议总览的一行：会议本体 + 它所在运行的可读信息。 */
export interface MeetingListRow {
  id: number;
  run_id: string;
  node_id: number;
  node_key: string;
  protocol: string;
  status: string;
  phase: string;
  round: number;
  created_at: string | null;
  finished_at: string | null;
  run_status: string;
  run_phase: string | null;
  run_idea: string;
}

export interface MeetingListResult {
  items: MeetingListRow[];
  total: number;
}


/* ── 节点类型注册表 ──────────────────────────────────────────────
 * 类型是声明（端口 / 配置字段 / UI 分组），流程里的节点只是引用；
 * executor_key 决定它最终由哪段执行原语跑。 */

export type NodeTypeKind = "exec" | "wait" | "fanout" | "subflow" | "control" | "group";

export interface NodeTypePort {
  key: string;
  label: string;
  type?: string;
  required?: boolean;
}

export interface NodeTypeField {
  key: string;
  label: string;
  type?: string;
  default?: unknown;
  required?: boolean;
  help?: string;
  options?: string[];
}

export interface NodeType {
  id: number;
  type_key: string;
  name: string;
  kind: NodeTypeKind;
  executor_key: string;
  description: string;
  inputs: NodeTypePort[];
  outputs: NodeTypePort[];
  config: NodeTypeField[];
  ui: Record<string, unknown>;
  source: "builtin" | "user" | string;
  enabled: boolean;
  version: number;
  edited: boolean;
  created_at: string | null;
}

export interface NodeTypeExecutor {
  key: string;
  label: string;
  desc: string;
}

export interface NodeTypeKindInfo {
  key: NodeTypeKind;
  label: string;
}

/** 调色板条目：只带渲染节点面板需要的最小字段。 */
export interface NodeTypePaletteItem {
  type_key: string;
  name: string;
  kind: NodeTypeKind;
  description: string;
  source: string;
  icon?: string | null;
  color?: string | null;
}

export interface NodeTypePaletteGroup {
  group: string;
  items: NodeTypePaletteItem[];
}

export interface NodeTypePalette {
  groups: NodeTypePaletteGroup[];
  executors: NodeTypeExecutor[];
  kinds: NodeTypeKindInfo[];
}

export interface NodeTypeInput {
  type_key?: string;
  name: string;
  kind: NodeTypeKind;
  executor_key: string;
  description?: string;
  inputs?: NodeTypePort[];
  outputs?: NodeTypePort[];
  config?: NodeTypeField[];
  ui?: Record<string, unknown>;
}

/* ---------- Change Team Configuration ---------- */

/** 团队策略：同构（同一模型）/ 异构（同族不同模型）/ 跨供应商（按供应商轮转）。 */
export type TeamStrategy = "homogeneous" | "heterogeneous" | "vendor-diverse";

/** 角色实例：一个节点上「谁干活、用哪个模型、拿多少资源」。 */
export interface TeamAssignment {
  id: number;
  team_id: string;
  node_uid: string;
  node_name: string;
  role_key: string;
  type_key: string;
  /** 角色家族：entrance/plan/exec/control/judge/state/human/govern */
  family: string;
  model_id: number | null;
  model_name: string | null;
  provider_name: string | null;
  fallback_model_id: number | null;
  concurrency: number;
  timeout_s: number;
  budget_tokens: number;
  temperature: number;
  tags_json: string[];
  notes: string;
  /** 人工逐节点覆盖：True 时改策略/默认模型都不会动这一行。 */
  pinned: boolean;
}

/** 角色族默认模型：judge（判定）/ exec（执行）/ plan（规划），节点没写模型时按此继承。 */
export type TeamFamily = "judge" | "exec" | "plan";

export interface FamilyDefault {
  model_id: number | null;
  fallback_model_id: number | null;
}

export interface TeamConfig {
  id: string;
  name: string;
  description: string;
  plan_id: string | null;
  is_default: boolean;
  strategy: TeamStrategy;
  assignment_count: number;
  /** 计划默认模型：节点与族都没指定时的兜底。 */
  default_model_id: number | null;
  default_fallback_model_id: number | null;
  family_defaults: Partial<Record<TeamFamily, FamilyDefault>>;
  created_at: string | null;
  updated_at: string | null;
}

export interface TeamDetail extends TeamConfig {
  assignments: TeamAssignment[];
  heterogeneity: HeterogeneityReport;
}

/** 计划列表用的一行团队小结。 */
export interface TeamSummary {
  team_id: string;
  plan_id: string | null;
  name: string;
  strategy: TeamStrategy;
  assignment_count: number;
  judge_nodes: number;
  distinct_models: number;
  score: number;
  ok: boolean;
}

/** 异构模型防御的检查项。 */
export interface HeterogeneityFinding {
  code: string;
  severity: "info" | "warn" | "error";
  message: string;
  nodes: string[];
}

export interface HeterogeneityReport {
  team_id: string;
  /** 0-100，越高越「异构」 */
  score: number;
  distinct_models: number;
  distinct_providers: number;
  judge_nodes: number;
  findings: HeterogeneityFinding[];
  ok: boolean;
}

/** 可绑定到节点的模型候选（含供应商信息）。 */
export interface ModelCandidate {
  model_id: number;
  model_name: string;
  display_name: string;
  provider_id: number;
  provider_name: string;
  protocol: string;
}

/* ---------- 数据统计（ANALYTICS） ---------- */

/** 统计时间窗：后端按 runs.created_at、UTC 自然日切桶。 */
export interface AnalyticsWindow {
  days: number;
  start: string;
  end: string;
  start_date: string;
  end_date: string;
  basis: string;
  timezone: string;
}

export type AnalyticsRange = 7 | 30 | 90;

export interface AnalyticsCostModel {
  model_id: number | null;
  model_name: string;
  provider: string;
  cost: number;
  total_tokens: number;
}

export interface AnalyticsCost {
  /** false = 当前范围内没有「配了单价且成交过」的模型：只展示空状态，不展示 0 元结论。 */
  available: boolean;
  currency: string | null;
  priced_models: number;
  note: string;
  estimated_cost: number;
  unpriced_tokens: number;
  by_model?: AnalyticsCostModel[];
}

export interface AnalyticsOverview {
  window: AnalyticsWindow;
  runs: {
    total: number;
    finished: number;
    failed: number;
    running: number;
    waiting_human: number;
    stopped: number;
    created: number;
  };
  success_rate: number;
  duration: {
    avg_ms: number | null;
    min_ms: number | null;
    max_ms: number | null;
    total_ms: number;
    samples: number;
    basis: string;
  };
  tokens: { input: number; output: number; total: number };
  cost: AnalyticsCost;
}

export interface AnalyticsTrendPoint {
  date: string;
  runs: number;
  finished: number;
  failed: number;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
}

export interface AnalyticsTrends {
  window: AnalyticsWindow;
  items: AnalyticsTrendPoint[];
  totals: {
    runs: number;
    finished: number;
    failed: number;
    tokens_in: number;
    tokens_out: number;
    total_tokens: number;
  };
}

export interface AnalyticsStatusItem {
  status: string;
  count: number;
  ratio: number;
}

export interface AnalyticsDistribution {
  window: AnalyticsWindow;
  total: number;
  items: AnalyticsStatusItem[];
}

export interface AnalyticsModelUsage {
  model_id: number | null;
  model_name: string;
  provider: string;
  tokens_in: number;
  tokens_out: number;
  total: number;
  attempts: number;
  cost: number;
  ratio: number;
}

export interface AnalyticsUsage {
  window: AnalyticsWindow;
  tokens: { input: number; output: number; total: number };
  by_model: AnalyticsModelUsage[];
  cost: AnalyticsCost;
}

export interface AnalyticsRunItem {
  id: string;
  idea: string;
  status: RunStatus;
  current_phase: string | null;
  created_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
  cost: number;
  cost_available: boolean;
  nodes_total: number;
  nodes_done: number;
  tasks_total: number;
  tasks_done: number;
  error: string | null;
}

export interface AnalyticsRecentRuns {
  window: AnalyticsWindow;
  limit: number;
  status: string | null;
  items: AnalyticsRunItem[];
}

export interface AnalyticsFailedItem {
  id: string;
  idea: string;
  status: RunStatus;
  current_phase: string | null;
  created_at: string | null;
  finished_at: string | null;
  failed_at: string | null;
  error: string;
  error_truncated: boolean;
  node_key: string | null;
  node_name: string | null;
  node_phase: string | null;
  node_error: string | null;
}

export interface AnalyticsFailedRuns {
  window: AnalyticsWindow;
  limit: number;
  items: AnalyticsFailedItem[];
}

/* ---------- 模板参数、运行级配置、背景材料 ---------- */

/** 一个模板参数的声明：类型、默认值、硬上下限、可选值、建议与说明。 */
export interface ParamSpec {
  type: "int" | "float" | "bool" | "str";
  default: number | string | boolean;
  min?: number;
  max?: number;
  choices?: string[];
  title: string;
  recommend?: string;
  hint?: string;
}

export interface TemplateNode {
  key: string;
  type: string;
  name?: string;
  phase?: string;
  deps?: string[];
  config?: Record<string, unknown>;
}

/** 模板定义：节点、参数表、自动化等级预设、判据文本。 */
export interface TemplateDefinition {
  key: string;
  name: string;
  phases: Array<{ key: string; name: string }>;
  params: Record<string, Record<string, ParamSpec>>;
  automation_levels: Record<string, Record<string, string>>;
  rubrics: Record<string, string>;
  nodes: TemplateNode[];
}

/** 运行级配置：自动化级别与逐确认点覆盖、会议参数、参会名单。 */
export interface RunConfig {
  automation?: { level?: string; checkpoints?: Record<string, string> };
  params?: Record<string, Record<string, unknown>>;
  rosters?: Record<string, { role_keys?: string[]; count?: number }>;
}

export interface MaterialIn {
  name?: string;
  content: string;
}

export interface MaterialRecord {
  name: string;
  chars: number;
}

/* ---------- 组会（一次组会 = 一次 run，template_key = "group_meeting"） ----------
 * 产品侧叫「组会」，内部仍走 meeting 协议；接口在 /group-meetings 下，
 * 列表是 run 粒度，详情把 run + 会议 + 收敛度 + 门 + 工件聚合在一处。 */

export type GroupStageKey =
  | "idea"
  | "discuss"
  | "proposal"
  | "review"
  | "requirement"
  | "confirm"
  | "design"
  | "design_gate"
  | "tasks"
  | "taskgraph"
  | "exec"
  | "delivery";

/** 列表一行：run 本体 + 组会视角的进度摘要。 */
export type GroupListItem = {
  run_id: string;
  idea: string;
  status: string;
  phase: string;
  created_at: string;
  finished_at: string | null;
  template_key: string;
  stage: GroupStageKey | "done";
  meeting_id: number | null;
  participants: number;
  turns: number;
  points: { total: number; agreed: number; open: number };
  requirement_ready: boolean;
};

/** 详情里的六段流水线之一。 */
export type GroupStage = {
  key: GroupStageKey;
  label: string;
  state: "pending" | "active" | "done" | "blocked";
  node_key: string;
  node_status: string | null;
  meeting_id: number | null;
  turn_count: number;
  points: { total: number; agreed: number; open: number };
  owner: string;
};

/** 显式收敛度：议题闭合比例 + 表态分布 + 轮次。 */
export type GroupConvergence = {
  protocol: string;
  round: number;
  max_rounds: number;
  closed: boolean;
  total: number;
  agreed: number;
  open: number;
  deferred: number;
  ratio: number;
  stances: { agree: number; reserve: number; oppose: number };
  converged: boolean;
};

export type GroupArtifact = {
  kind: string;
  title: string;
  node_key: string;
  updated_at: string;
  artifact_id: number;
};

export type GroupDetail = {
  run: {
    id: string;
    idea: string;
    status: string;
    phase: string;
    template_key: string;
    created_at: string;
    finished_at: string | null;
    budget_tokens: number;
    spent_tokens: number;
    /** 交接给编排后生成的计划 id（没交接时为空）。 */
    plan_id?: string | null;
  };
  stage: GroupStageKey | "done";
  stages: GroupStage[];
  meeting: MeetingDetail | null;
  meetings: { id: number; node_key: string; protocol: string; status: string; round: number }[];
  convergence: GroupConvergence;
  gates: Gate[];
  artifacts: GroupArtifact[];
  requirement: { content: string | null };
  materials: { name: string; chars: number }[];
  events: Record<string, unknown>[];
};

/** 新建组会的请求体：后端会把它组装成 RunIn 的 config。 */
export type GroupCreateIn = {
  idea: string;
  members: { role_key: string; display_name?: string | null; persona?: string | null }[];
  params: {
    rounds_max?: number;
    closure_rule?: string;
    proxy_enabled?: boolean;
    reviewers_min?: number;
    reviewers_max?: number;
  };
  level?: string;
  materials?: MaterialIn[];
  budget_tokens?: number;
};

/** 群聊流的一行（GET /group-meetings/{run_id}/turns）。
 * 后端把会议发言原样带出来（含用量），所以监视盘能按人 / 按轮拆 token。 */
export type GroupTurn = {
  id: number;
  seq: number;
  round: number;
  phase: string;
  kind: string;
  speaker: string;
  content: string;
  structured: Record<string, unknown>;
  reply_to: number | null;
  created_at: string;
  tokens_in: number;
  tokens_out: number;
  cached_tokens: number;
};
