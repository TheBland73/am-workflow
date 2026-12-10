/** 运行域：一次运行、节点、尝试、门、产物、评审与指标。 */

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
  /** 美元预算上限；0 = 不限（S18） */
  budget_usd?: number;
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

/** 上下游节点的轻量引用（GET /nodes/{id}）。 */
export interface NodeDownstreamRef {
  node_key: string;
  name: string;
  status: string;
}

/** 节点当前挂起的人工门（GET /nodes/{id}）；无门时为 null。 */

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

/** POST /nodes/{id}/retry 请求体。expected_status 用于幂等保护（契约 §4）。 */
export interface RetryNodeBody {
  feedback?: string;
  reset_downstream?: boolean;
  expected_status?: string;
}

/** POST /nodes/{id}/reset 请求体。 */

/** POST /nodes/{id}/reset 请求体。 */
export interface ResetNodeBody {
  reset_downstream?: boolean;
  expected_status?: string;
}

/** POST /nodes/{id}/skip 请求体。 */

/** POST /nodes/{id}/skip 请求体。 */
export interface SkipNodeBody {
  reason?: string;
  cascade_downstream?: boolean;
  expected_status?: string;
}

/** 节点动作端点的统一响应（契约 §4；feedback 响应没有 run_id）。 */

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
  /** S13：决策单锚点与可点动作白名单（旧门为空，后端按配置即时算）。 */
  epoch?: number;
  target_hash?: string | null;
  requested_actions?: string[];
}

/** S13 通用决策入口的请求体：action 走 12 个决策动作矩阵。 */
export interface GateActionBody {
  action: string;
  feedback?: string | null;
  target_node?: string | null;
  decided_by?: string;
  artifact_kind?: string | null;
  artifact_body?: string | null;
  data?: Record<string, unknown>;
  idempotency_key?: string | null;
  escalated_to?: string | null;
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
    used_usd?: number;
    budget_usd?: number;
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
