/** Closed status/type vocabularies from spec-ui §3.2 and spec-orchestrator §4.2. */

export const RUN_STATUSES = ["running", "paused", "waiting_human", "needs_human", "completed", "failed"] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];

export const TASK_STATUSES = ["TODO", "READY", "RUNNING", "BLOCKED", "DONE", "FAILED", "NEEDS_HUMAN", "WAITING_HUMAN"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

export const TICKET_STATUSES = ["QUEUED", "RUNNING", "DONE", "FAILED", "FAILED_DRIFT", "INTERRUPTED", "NEEDS_HUMAN"] as const;
export type TicketStatus = (typeof TICKET_STATUSES)[number];

export const DOC_STATUSES = ["draft", "approved", "frozen"] as const;
export type DocStatus = (typeof DOC_STATUSES)[number];

export const EVALUATION_STATUSES = ["pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"] as const;
export type EvaluationStatus = (typeof EVALUATION_STATUSES)[number];

export const DECISION_OUTCOMES = ["pass", "revise", "needs_human"] as const;
export type DecisionOutcome = (typeof DECISION_OUTCOMES)[number];

export const HUMAN_DECISIONS = ["accept", "request_revision", "terminate", "retry_evaluation"] as const;
export type HumanDecisionType = (typeof HUMAN_DECISIONS)[number];

export const ROLE_CODES = ["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"] as const;
export type RoleCode = (typeof ROLE_CODES)[number];

export const NODE_TYPES = ["start", "end", "verify", "execute", "discussion", "evaluation", "gate", "review", "decision", "rework", "merge", "human"] as const;
export type NodeType = (typeof NODE_TYPES)[number];

export const SEAT_ORDER = ["requirement", "feasibility", "delivery"] as const;
export type Seat = (typeof SEAT_ORDER)[number];
export const SEAT_LABELS: Record<Seat, string> = {
  requirement: "需求与范围",
  feasibility: "技术可行性与风险",
  delivery: "交付与验证",
};

function guard<T extends string>(values: readonly T[]): (value: unknown) => value is T {
  const allowed = new Set<string>(values);
  return (value: unknown): value is T => typeof value === "string" && allowed.has(value);
}

export const isRunStatus = guard(RUN_STATUSES);
export const isTaskStatus = guard(TASK_STATUSES);
export const isTicketStatus = guard(TICKET_STATUSES);
export const isDocStatus = guard(DOC_STATUSES);
export const isEvaluationStatus = guard(EVALUATION_STATUSES);
export const isDecisionOutcome = guard(DECISION_OUTCOMES);
export const isHumanDecision = guard(HUMAN_DECISIONS);
export const isRoleCode = guard(ROLE_CODES);
export const isNodeType = guard(NODE_TYPES);
export const isSeat = guard(SEAT_ORDER);

export interface StatusDisplay {
  text: string;
  known: boolean;
  warning: string | null;
}

/** Unknown enum values render as an em dash plus a warning, never an approximation. */
export function displayStatus(value: unknown, check: (value: unknown) => boolean): StatusDisplay {
  if (check(value) && typeof value === "string") return { text: value, known: true, warning: null };
  return { text: "—", known: false, warning: "未知状态值" };
}

export const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export function isValidUuidV4(value: unknown): boolean {
  return typeof value === "string" && UUID_V4.test(value);
}
