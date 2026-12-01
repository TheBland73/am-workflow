/** 组会驾驶舱域：阶段、收敛、产物、明细与创建。 */

import type { MeetingDetail } from "./meeting";
import type { Gate, MaterialIn } from "./run";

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
