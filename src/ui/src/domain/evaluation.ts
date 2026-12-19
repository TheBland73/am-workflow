/** Pure evaluation selectors (spec-ui §3.3, PLAN §4); reads records as-is, never recomputes rules. */
import { SEAT_ORDER, type Seat } from "./status";
import { isPlainObject } from "./types";

export type JsonObject = Record<string, unknown>;
export const SEATS = SEAT_ORDER;
export const SHORT_SEAT: Record<Seat, string> = { requirement: "需求", feasibility: "技术", delivery: "交付" };
const OUTCOME_LABELS: Record<string, string> = { pass: "通过", revise: "退回修改", needs_human: "等待人工决定" };
const RESOLUTION_LABELS: Record<string, string> = { resolved: "已解决", unresolved: "仍未解决", withdrawn: "撤回" };

export type FileState<T> = { state: "ok"; data: T } | { state: "missing" } | { state: "unreadable" };
export interface EvaluationData {
  loaded: boolean;
  evaluationId: string | null;
  goal: FileState<JsonObject>;
  request: FileState<JsonObject>;
  reviews: Record<Seat, FileState<JsonObject>>;
  decision: FileState<JsonObject>;
}

export function outcomeLabel(value: unknown): string | null {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(OUTCOME_LABELS, value) ? OUTCOME_LABELS[value] : null;
}
export function resolutionLabel(value: unknown): string | null {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(RESOLUTION_LABELS, value) ? RESOLUTION_LABELS[value] : null;
}
export function asArray(value: unknown): unknown[] { return Array.isArray(value) ? value : []; }
export function asObject(value: unknown): JsonObject | null { return isPlainObject(value) ? value : null; }
export function text(value: unknown, fallback = "—"): string {
  return typeof value === "string" && value !== "" ? value : typeof value === "number" ? String(value) : fallback;
}

export interface FindingView { raw: JsonObject; id: string; seat: string; severity: string; kind: string; status: string; }
export function findingsOf(review: JsonObject | null): FindingView[] {
  if (!review) return [];
  const out: FindingView[] = [];
  for (const raw of asArray(review.findings)) {
    if (!isPlainObject(raw) || typeof raw.id !== "string" || raw.id === "") continue;
    out.push({ raw, id: raw.id, seat: text(raw.seat, ""), severity: text(raw.severity), kind: text(raw.kind), status: text(raw.status) });
  }
  return out;
}

export interface RetroResult { findingId: string; resolution: string; reason: string; seat: string; }
export function collectRetroResults(decision: JsonObject | null, reviews: Array<JsonObject | null>): RetroResult[] {
  const map = new Map<string, RetroResult>();
  const add = (raw: unknown) => {
    if (!isPlainObject(raw) || typeof raw.finding_id !== "string" || raw.finding_id === "" || map.has(raw.finding_id)) return;
    map.set(raw.finding_id, {
      findingId: raw.finding_id, resolution: resolutionLabel(raw.resolution) ?? "—",
      reason: text(raw.reason, ""), seat: text(raw.seat, ""),
    });
  };
  if (decision) for (const item of asArray(decision.prior_finding_results)) add(item);
  for (const review of reviews) if (review) for (const item of asArray(review.prior_finding_reviews)) add(item);
  return [...map.values()];
}

export function collectPriorIds(decision: JsonObject | null, reviews: Array<JsonObject | null>, request: JsonObject | null): Set<string> {
  const ids = new Set<string>();
  const addList = (list: unknown, key: string) => {
    for (const item of asArray(list)) if (isPlainObject(item) && typeof item[key] === "string") ids.add(item[key]);
  };
  if (decision) addList(decision.prior_finding_results, "finding_id");
  for (const review of reviews) if (review) addList(review.prior_finding_reviews, "finding_id");
  if (request) addList(request.prior_blocking_findings, "id");
  return ids;
}

export function collectNewFindings(reviews: Array<JsonObject | null>, priorIds: Set<string>): FindingView[] {
  const out: FindingView[] = [];
  for (const review of reviews) for (const finding of findingsOf(review)) if (!priorIds.has(finding.id)) out.push(finding);
  return out;
}

export function collectAdvisory(reviews: Array<JsonObject | null>): FindingView[] {
  const out: FindingView[] = [];
  for (const review of reviews) for (const finding of findingsOf(review)) if (finding.severity === "advisory") out.push(finding);
  return out;
}

export function openBlockingCounts(decision: JsonObject | null): string {
  const counts: Record<Seat, number> = { requirement: 0, feasibility: 0, delivery: 0 };
  for (const raw of asArray(decision?.open_blocking_finding_ids)) {
    if (typeof raw !== "string") continue;
    const seat = raw.split("/")[1];
    if (seat === "requirement" || seat === "feasibility" || seat === "delivery") counts[seat] += 1;
  }
  const parts = SEATS.filter((seat) => counts[seat] > 0).map((seat) => `${counts[seat]} 条${SHORT_SEAT[seat]}意见`);
  return parts.length > 0 ? `来自：${parts.join("、")}` : "来自：无打开阻断项";
}

export interface BudgetView { max: string; used: string; remaining: string; adjustments: string; }
export function budgetView(decision: JsonObject | null, evaluation: JsonObject | null): BudgetView {
  const raw = asObject(decision?.budget);
  const extraTotal = asArray(evaluation?.budget_adjustments).reduce<number>((sum, item) => {
    if (!isPlainObject(item)) return sum;
    const extra = item.extra_revisions;
    return typeof extra === "number" && Number.isFinite(extra) && extra > 0 ? sum + extra : sum;
  }, 0);
  const effectiveMax = typeof evaluation?.max_revisions === "number" ? evaluation.max_revisions + extraTotal : undefined;
  const maxRaw = raw?.max_revisions ?? effectiveMax;
  const usedRaw = raw?.revisions_used ?? evaluation?.revisions_used;
  let remainingRaw = raw?.revisions_remaining;
  if (typeof remainingRaw !== "number" && typeof maxRaw === "number" && typeof usedRaw === "number") {
    remainingRaw = Math.max(0, maxRaw - usedRaw);
  }
  const adjustments = asArray(evaluation?.budget_adjustments)
    .filter(isPlainObject)
    .map((item) => {
      const id = text(item.human_decision_id, "");
      const extra = typeof item.extra_revisions === "number" ? `(+${item.extra_revisions})` : "";
      return id ? `${id}${extra}` : extra;
    })
    .filter((entry) => entry !== "");
  return {
    max: typeof maxRaw === "number" ? String(maxRaw) : "—",
    used: typeof usedRaw === "number" ? String(usedRaw) : "—",
    remaining: typeof remainingRaw === "number" ? String(remainingRaw) : "—",
    adjustments: adjustments.length > 0 ? adjustments.join("、") : "无",
  };
}
