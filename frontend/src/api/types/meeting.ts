/** 会议域：组会列表、参会人、回合、决策点。 */

import type { Gate } from "./run";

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
