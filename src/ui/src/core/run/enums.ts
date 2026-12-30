/** Closed vocabularies mirrored from spec-ui §3.2 and the orchestrator node table. */
export const RUN_STATUS_VALUES = Object.freeze(["running", "paused", "needs_human", "completed", "failed"] as const);
export const TASK_STATUS_VALUES = Object.freeze(["TODO", "READY", "RUNNING", "BLOCKED", "DONE", "FAILED", "NEEDS_HUMAN"] as const);
export const TICKET_STATUS_VALUES = Object.freeze(["QUEUED", "RUNNING", "DONE", "FAILED", "FAILED_DRIFT", "INTERRUPTED", "NEEDS_HUMAN"] as const);
export const DOC_STATUS_VALUES = Object.freeze(["draft", "approved", "frozen"] as const);
export const EVALUATION_STATUS_VALUES = Object.freeze(["pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"] as const);
export const DECISION_OUTCOME_VALUES = Object.freeze(["pass", "revise", "needs_human"] as const);
export const HUMAN_DECISION_VALUES = Object.freeze(["accept", "request_revision", "terminate", "retry_evaluation"] as const);
export const ACCEPTANCE_KIND_VALUES = Object.freeze(["auto", "human", "human_waiver"] as const);
export const ROLE_VALUES = Object.freeze(["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"] as const);
export const NODE_TYPE_VALUES = Object.freeze([
  "start", "end", "verify", "execute", "discussion", "evaluation", "gate", "review", "decision", "rework", "merge", "human",
] as const);

export type EnumKind =
  | "runStatus" | "taskStatus" | "ticketStatus" | "docStatus" | "evaluationStatus"
  | "decisionOutcome" | "humanDecision" | "acceptanceKind";

export type EnumResult =
  | { readonly state: "known"; readonly value: string; readonly raw: string; readonly display: string }
  | { readonly state: "unrecognized"; readonly value: null; readonly raw: string; readonly display: "未识别" }
  | { readonly state: "missing"; readonly value: null; readonly raw: null; readonly display: "—" };

interface EnumDefinition {
  readonly values: readonly string[];
  readonly displays: Readonly<Record<string, string>>;
}

const DEFINITIONS: Readonly<Record<EnumKind, EnumDefinition>> = {
  runStatus: {
    values: RUN_STATUS_VALUES,
    displays: { running: "运行中", paused: "已暂停", needs_human: "等待人工处理", completed: "已完成", failed: "已失败" },
  },
  taskStatus: {
    values: TASK_STATUS_VALUES,
    displays: { TODO: "待办", READY: "就绪", RUNNING: "运行中", BLOCKED: "阻塞", DONE: "完成", FAILED: "失败", NEEDS_HUMAN: "等待人工处理" },
  },
  ticketStatus: {
    values: TICKET_STATUS_VALUES,
    displays: { QUEUED: "排队中", RUNNING: "运行中", DONE: "完成", FAILED: "失败", FAILED_DRIFT: "失败（漂移）", INTERRUPTED: "已中断", NEEDS_HUMAN: "等待人工处理" },
  },
  docStatus: {
    values: DOC_STATUS_VALUES,
    displays: { draft: "doc:draft", approved: "doc:approved", frozen: "doc:frozen" },
  },
  evaluationStatus: {
    values: EVALUATION_STATUS_VALUES,
    displays: { pending: "待评价", running: "评价中", waiting_human: "等待人工决定", accepted: "已接受", terminated: "已终止", execution_failed: "评审执行失败" },
  },
  decisionOutcome: {
    values: DECISION_OUTCOME_VALUES,
    displays: { pass: "通过", revise: "退回修改", needs_human: "等待人工决定" },
  },
  humanDecision: {
    values: HUMAN_DECISION_VALUES,
    displays: { accept: "接受", request_revision: "要求修订", terminate: "终止", retry_evaluation: "重试评价" },
  },
  acceptanceKind: {
    values: ACCEPTANCE_KIND_VALUES,
    displays: { auto: "自动接受", human: "人工接受", human_waiver: "人工豁免接受" },
  },
};

function rawText(raw: unknown): string {
  if (typeof raw === "string") return raw;
  try {
    return String(raw);
  } catch {
    return Object.prototype.toString.call(raw);
  }
}

/** Pure closed-set reader. Unknown and empty values are never mapped to a nearby state. */
export function readEnum(kind: EnumKind, raw: unknown): EnumResult {
  if (raw === null || raw === undefined) {
    return { state: "missing", value: null, raw: null, display: "—" };
  }
  const text = rawText(raw);
  const definition = DEFINITIONS[kind];
  if (typeof raw === "string" && definition.values.includes(raw)) {
    return { state: "known", value: raw, raw, display: definition.displays[raw] ?? raw };
  }
  return { state: "unrecognized", value: null, raw: text, display: "未识别" };
}
