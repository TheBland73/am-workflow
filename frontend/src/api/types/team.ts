/** 团队域：策略、分配、家族默认、异构度报告。 */

/** 团队策略：同构（同一模型）/ 异构（同族不同模型）/ 跨供应商（按供应商轮转）。 */
export type TeamStrategy = "homogeneous" | "heterogeneous" | "vendor-diverse";

/** 角色实例：一个节点上「谁干活、用哪个模型、拿多少资源」。 */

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
