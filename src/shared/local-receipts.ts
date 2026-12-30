/**
 * Application-local write receipts. They are deliberately separate from run
 * evidence: only reviewable orchestrator records can establish what happened.
 */
export const LOCAL_RECEIPTS_SOURCE = "local_non_authoritative" as const;
export const LOCAL_RECEIPT_LIMITS = Object.freeze({ perRun: 200, total: 2000 });

export const LOCAL_RECEIPT_ACTIONS = [
  "pause", "resume", "rerun-ticket", "adjudicate", "evaluation-decision", "unknown",
] as const;
export type LocalReceiptActionType = (typeof LOCAL_RECEIPT_ACTIONS)[number];

export const LOCAL_RECEIPT_OUTCOMES = [
  "submitted", "processed", "duplicate_pending", "rejected_by_service",
  "sealed", "failed", "network_failure",
] as const;
export type LocalReceiptOutcome = (typeof LOCAL_RECEIPT_OUTCOMES)[number];

export interface LocalReceiptAction {
  readonly type: LocalReceiptActionType;
  readonly taskId: string | null;
  readonly evaluationId: string | null;
  readonly decision: string | null;
  readonly killRunning: boolean | null;
  readonly reason: string | null;
  readonly requiredChanges: readonly string[];
}

export interface LocalReceipt {
  readonly id: string;
  readonly runId: string;
  readonly actionKey: string | null;
  readonly action: LocalReceiptAction;
  readonly outcome: LocalReceiptOutcome;
  readonly httpStatus: number | null;
  readonly code: string | null;
  readonly message: string | null;
  readonly recordedAt: string;
}

export interface LocalReceiptLedger {
  readonly runId: string;
  readonly source: typeof LOCAL_RECEIPTS_SOURCE;
  readonly readable: boolean;
  readonly receipts: readonly LocalReceipt[];
  readonly droppedCount: number;
  readonly limits: typeof LOCAL_RECEIPT_LIMITS;
  readonly message: string | null;
}

export interface LocalReceiptClear {
  readonly cleared: number;
  readonly message: string;
}

type Dict = Record<string, unknown>;
const isDict = (value: unknown): value is Dict =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const nullableString = (value: unknown): value is string | null => value === null || typeof value === "string";
const included = <T extends string>(list: readonly T[], value: unknown): value is T =>
  typeof value === "string" && (list as readonly string[]).includes(value);

export function isLocalReceiptAction(value: unknown): value is LocalReceiptAction {
  const nullableBoolean = (item: unknown): item is boolean | null => item === null || typeof item === "boolean";
  return isDict(value) && included(LOCAL_RECEIPT_ACTIONS, value.type)
    && nullableString(value.taskId) && nullableString(value.evaluationId) && nullableString(value.decision)
    && nullableBoolean(value.killRunning) && nullableString(value.reason)
    && Array.isArray(value.requiredChanges) && value.requiredChanges.length <= 64
    && value.requiredChanges.every((item) => typeof item === "string");
}

export function isLocalReceipt(value: unknown): value is LocalReceipt {
  return isDict(value) && typeof value.id === "string" && value.id.length > 0
    && typeof value.runId === "string" && value.runId.length > 0
    && nullableString(value.actionKey) && isLocalReceiptAction(value.action)
    && included(LOCAL_RECEIPT_OUTCOMES, value.outcome)
    && (value.httpStatus === null || (typeof value.httpStatus === "number" && Number.isInteger(value.httpStatus)
      && value.httpStatus >= 100 && value.httpStatus <= 599))
    && nullableString(value.code) && nullableString(value.message)
    && typeof value.recordedAt === "string" && value.recordedAt.length > 0;
}

export function isLocalReceiptLedger(value: unknown): value is LocalReceiptLedger {
  if (!isDict(value) || typeof value.runId !== "string" || value.runId.length === 0
    || value.source !== LOCAL_RECEIPTS_SOURCE || typeof value.readable !== "boolean"
    || !Array.isArray(value.receipts) || !value.receipts.every(isLocalReceipt)
    || typeof value.droppedCount !== "number" || !Number.isSafeInteger(value.droppedCount) || value.droppedCount < 0
    || !isDict(value.limits) || value.limits.perRun !== LOCAL_RECEIPT_LIMITS.perRun
    || value.limits.total !== LOCAL_RECEIPT_LIMITS.total || !nullableString(value.message)) return false;
  return value.receipts.every((receipt) => receipt.runId === value.runId);
}

export function isLocalReceiptClear(value: unknown): value is LocalReceiptClear {
  return isDict(value) && typeof value.cleared === "number" && Number.isSafeInteger(value.cleared)
    && value.cleared >= 0 && typeof value.message === "string";
}
