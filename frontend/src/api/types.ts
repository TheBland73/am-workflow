export type RunStatus =
  | "created" | "running" | "waiting_human" | "finished" | "failed" | "stopped";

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

/* ---------- 组会 ---------- */

export type MeetingStatus = "draft" | "running" | "paused" | "finished" | "failed";
export type MeetingStage = "opening" | "explore" | "debate" | "converge" | "closed";

export interface Meeting {
  id: string;
  title: string;
  idea: string;
  status: MeetingStatus;
  stage: MeetingStage;
  preset: string;
  mode: string;
  max_turns: number;
  turns_used: number;
  host_every: number;
  budget_tokens: number;
  tokens_in: number;
  tokens_out: number;
  single_step: boolean;
  pending_speaker: string | null;
  last_speaker: string | null;
  state_seq: number;
  run_id: string | null;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string | null;
}

export interface MeetingParticipant {
  id: number;
  role_key: string;
  display_name: string;
  seat: number;
  model_id: number | null;
  persona: string;
  is_host: boolean;
  status: "active" | "left";
  speak_count: number;
  tokens_in: number;
  tokens_out: number;
  joined_at: string | null;
  left_at: string | null;
}

export interface MeetingPatch {
  say?: string;
  addresses?: string[];
  decisions?: Array<{ op: string; id?: string; text?: string; rationale?: string }>;
  questions?: Array<{ op: string; id?: string; text?: string }>;
  conflicts?: Array<{ op: string; id?: string; severity?: string; text?: string }>;
  consensus?: Array<{ op: string; ref?: string; text?: string }>;
  changes?: Array<{ kind?: string; text?: string }>;
  next_speaker?: string | null;
  agenda?: string[];
  [key: string]: unknown;
}

export interface MeetingMessage {
  id: number;
  seq: number;
  turn: number;
  speaker_type: "agent" | "human" | "host";
  role_key: string;
  speaker_name: string;
  content: string;
  structured_ok: boolean;
  patch: MeetingPatch;
  addresses: string[];
  model_id: number | null;
  model_name: string | null;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number | null;
  temperature: number;
  prompt_tokens_est: number | null;
  context_notes: string[];
  notes: string | null;
  edited_by: string | null;
  edited_at: string | null;
  superseded_by: number | null;
  error: string | null;
  created_at: string | null;
}

export interface MeetingPrompt {
  system?: string;
  user?: string;
  model?: string | null;
  temperature?: number;
  role_key?: string;
  is_host?: boolean;
  estimated_tokens?: number;
  [key: string]: unknown;
}

export interface MeetingMessageDetail extends MeetingMessage {
  prompt: MeetingPrompt;
  raw_output: string | null;
}

export interface DecisionState {
  id: string;
  text: string;
  rationale?: string;
  status: "proposed" | "accepted" | "rejected" | "withdrawn";
  frozen?: boolean;
  accepted_by?: string | null;
  proposed_by?: string;
  created_seq?: number;
  updated_seq?: number;
  history?: Array<{ seq: number; op: string; text?: string; status?: string; by?: string; note?: string }>;
}

export interface QuestionState {
  id: string;
  text: string;
  status: "open" | "closed";
  raised_by?: string;
  created_seq?: number;
  closed_seq?: number;
}

export interface ConflictState {
  id: string;
  text: string;
  severity: "blocker" | "major" | "minor";
  status: "open" | "closed";
  raised_by?: string;
  resolved_by?: string;
  created_seq?: number;
  closed_seq?: number;
}

export interface ChangeState {
  seq: number;
  kind: string;
  text: string;
  by?: string;
}

export interface MeetingState {
  decisions: Record<string, DecisionState>;
  questions: Record<string, QuestionState>;
  conflicts: Record<string, ConflictState>;
  consensus: Record<string, { id: string; text: string; ref?: string; seq?: number }>;
  changes: ChangeState[];
  agenda: string[];
  rejected: Array<{ seq: number; reason: string; op?: string; target?: string }>;
  counters: Record<string, number>;
  revisions?: number;
  withdrawals?: number;
  version: number;
}

export interface MetricBlock {
  value?: number;
  ratio?: number;
  total?: number;
  formula: string;
  [key: string]: number | string | null | undefined | Record<string, number>;
}

export interface MeetingMetrics {
  decisions: MetricBlock;
  questions: MetricBlock;
  conflicts: MetricBlock & { severity?: Record<string, number> };
  consensus: MetricBlock;
  volatility: MetricBlock;
  coverage: MetricBlock;
  pressure: MetricBlock;
  settled: MetricBlock;
  convergence: MetricBlock & { stability?: number | null };
  progress: MetricBlock;
  rejected_patches: number;
}

export interface MeetingSnapshotPoint {
  seq: number;
  turn: number;
  convergence: number | null;
  created_at: string | null;
}

export interface MeetingDetail {
  meeting: Meeting;
  participants: MeetingParticipant[];
  messages: MeetingMessage[];
  state: MeetingState;
  metrics: MeetingMetrics;
  snapshots: MeetingSnapshotPoint[];
}

export interface MeetingListItem extends Meeting {
  messages: number;
  participants: number;
  metrics: MeetingMetrics;
}

export interface MeetingPreset {
  key: string;
  name: string;
  tagline: string;
  roles: string[];
  max_turns: number;
  budget_tokens: number;
  host_every: number;
  mode?: string;
}

export interface MeetingGraphNode {
  id: string;
  kind: "person" | "item";
  label: string;
  role_key?: string;
  seat?: number;
  is_host?: boolean;
}

export interface MeetingGraphEdge {
  from: string;
  to: string;
  kind: string;
  seq: number;
}

export interface MeetingGraph {
  nodes: MeetingGraphNode[];
  edges: MeetingGraphEdge[];
}

export interface MeetingDiffItem {
  op: string;
  id?: string;
  before?: string;
  after?: string;
  status?: string;
  lines?: string[];
}

export interface MeetingDiff {
  from: number;
  to: number;
  diff: {
    decisions: MeetingDiffItem[];
    questions: MeetingDiffItem[];
    conflicts: MeetingDiffItem[];
    consensus: MeetingDiffItem[];
    changes: MeetingDiffItem[];
  };
  metrics: { before: MeetingMetrics | null; after: MeetingMetrics | null };
}

export interface MeetingEvent {
  seq: number;
  type: string;
  payload: Record<string, unknown>;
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
