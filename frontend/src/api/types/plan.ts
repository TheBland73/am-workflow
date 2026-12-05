/** 计划域：任务、节点、边、校验、覆盖度、快照、阶段、活动流。 */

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

/** 一条任务的全部版本：current 是当前版本号，items 新→旧。 */
export interface PlanTaskVersions {
  task_uid: string;
  current: number;
  items: PlanTaskVersion[];
}

/** 计划里的一层「节点」：任务的容器（计划 → 节点 → 任务 → 任务版本）。 */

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

/** 边的语义：编排图不是流水线，一条边说明一种流转。 */
export type PlanEdgeKind = "flow" | "parallel" | "join" | "rework" | "reject" | "approve";

/** 一条连线：from_node → to_node，kind 决定画法与引擎语义。 */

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

/** 变更日志：工作流自己写下的流水（编译、建运行、节点完成/失败、门判定）。 */
export interface ChangeLogItem {
  id: number;
  run_id: string | null;
  plan_id: string | null;
  kind: "plan" | "node" | "gate" | "artifact" | "task" | "meeting" | "run" | string;
  action: string;
  title: string;
  ref: string | null;
  detail: string | null;
  actor: string | null;
  created_at: string | null;
}

export interface ChangeLogs {
  total: number;
  items: ChangeLogItem[];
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
