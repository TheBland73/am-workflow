/** Pure read-only projections for the evaluation dossier. Raw records remain the source of truth. */
import {
  acceptanceValidityErrors, asArray, asObject, collectNewFindings, collectPriorIds, contentHash,
  findingsOf, isDecisionOutcome, isHumanDecision, openBlockingCounts, outcomeLabel, reportHeaderVersion,
  resolutionLabel, text,
  type FindingView, type JsonObject,
} from "../../domain";
import { HUMAN_DECISIONS, type Seat } from "../../domain/status";
import type { AcceptanceBundle, EvaluationBundle, EvaluationLedger, HumanDecisionBundle, Resource } from "./loader";

export type Tone = "ok" | "active" | "human" | "danger" | "neutral" | "unknown";
export type Locator = { readonly evaluationId: string | null; readonly round: number | null; readonly invalid: boolean };

export const EVALUATION_STATUS_LABELS: Readonly<Record<string, string>> = {
  pending: "待开始", running: "评价进行中", waiting_human: "等待人工", accepted: "已接受",
  terminated: "已终止", execution_failed: "执行失败",
};
export const HUMAN_DECISION_LABELS: Readonly<Record<string, string>> = {
  accept: "接受", request_revision: "要求修改", terminate: "终止评价", retry_evaluation: "重试评价",
};
export const ACCEPTANCE_KIND_LABELS: Readonly<Record<string, string>> = {
  auto: "自动接受", human: "人工接受", human_waiver: "人工豁免接受",
};
export const REVIEW_STATUS_LABELS: Readonly<Record<string, string>> = {
  complete: "已完成", partial: "部分完成", failed: "失败", pending: "尚未完成",
};
export const SEVERITY_LABELS: Readonly<Record<string, string>> = { blocking: "阻断项", advisory: "建议项" };
export const KIND_LABELS: Readonly<Record<string, string>> = { fixable: "可修正", owner_decision: "需负责人裁决" };
export const FINDING_STATUS_LABELS: Readonly<Record<string, string>> = {
  open: "未关闭", resolved: "已解决", withdrawn: "已撤回", waived: "已豁免",
};
export const WAITING_REASON_LABELS: Readonly<Record<string, string>> = {
  needs_human: "等待负责人决定", execution_failed: "技术执行失败",
};

export const labelOrNull = (map: Readonly<Record<string, string>>, value: unknown): string | null =>
  typeof value === "string" && Object.prototype.hasOwnProperty.call(map, value) ? map[value] ?? null : null;

export const stringValue = (value: unknown): string | null =>
  typeof value === "string" && value.trim().length > 0 ? value : null;
export const numberValue = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;
export const statusText = (value: unknown): string => {
  if (typeof value !== "string" || value.trim() === "") return "—";
  return value;
};
export const rawOrDash = (value: unknown): string => typeof value === "string" && value !== "" ? value : text(value);

export function okData<T>(resource: Resource<T> | undefined | null): T | null {
  return resource?.state === "ok" ? resource.data : null;
}

export function describeResource<T>(resource: Resource<T> | null | undefined, subject = "文件"): string {
  if (!resource) return `${subject}尚未读取`;
  if (resource.state === "ok") return "已读取";
  return resource.error.kind === "missing" ? `${subject}不存在` : `${subject}无法读取`;
}

export function roundOf(bundle: EvaluationBundle): number | null {
  const request = okData(bundle.request);
  const declared = numberValue(request?.round_no);
  if (declared !== null) return declared;
  const suffix = /^eval-(\d{4})$/.exec(bundle.id);
  return suffix ? Number(suffix[1]) : null;
}

export function revisionOf(bundle: EvaluationBundle): string | null {
  const proposal = asObject(okData(bundle.request)?.proposal);
  return stringValue(proposal?.revision_id);
}

export function cycleOf(raw: JsonObject | null, bundles: readonly EvaluationBundle[]): string | null {
  const fromState = stringValue(raw?.cycle_id);
  if (fromState) return fromState;
  for (const bundle of bundles) {
    const id = stringValue(okData(bundle.request)?.cycle_id);
    if (id) return id;
  }
  return null;
}

export interface StatusSummary {
  readonly raw: string | null;
  readonly statusLabel: string;
  readonly known: boolean;
  readonly tone: Tone;
  readonly headline: string;
  readonly lead: string;
  readonly acceptanceAssessment: AcceptanceAssessment | null;
}

export function summarizeStatus(raw: JsonObject | null, ledger: EvaluationLedger): StatusSummary {
  const rawValue = raw?.status;
  const status = stringValue(rawValue);
  const currentAcceptanceId = stringValue(raw?.current_acceptance_id);
  const acceptanceAssessment = currentAcceptanceId
    ? assessAcceptance(ledger.acceptances.find((entry) => entry.id === currentAcceptanceId)
      ?? { id: currentAcceptanceId, record: { path: `acceptances/${currentAcceptanceId}.json`, state: "error", error: { kind: "missing", reason: "文件不存在" } } }, raw, ledger)
    : null;
  if (raw === null && ledger.state.state === "error") {
    return {
      raw: null, statusLabel: "当前状态不可用", known: false, tone: "unknown", headline: "当前评价状态未能读取",
      lead: `${ledger.state.error.reason}。仍可查阅已读取的历史记录；不推断通过、失败或尚未开始。`, acceptanceAssessment,
    };
  }
  if (raw === null) {
    return {
      raw: null, statusLabel: "无评价指针", known: false, tone: "neutral", headline: "当前还没有评价数据",
      lead: "状态中没有 evaluation 切片。可能尚未开始，或这次运行没有启用评价；下方不把空记录当作通过。", acceptanceAssessment,
    };
  }
  if (status === null || !Object.prototype.hasOwnProperty.call(EVALUATION_STATUS_LABELS, status)) {
    return {
      raw: status, statusLabel: "评价状态未识别", known: false, tone: "unknown",
      headline: status ? `评价状态未识别：${status}` : "评价状态缺失",
      lead: "保留原始状态值，仅把其他可读记录陈列出来；不推断通过、失败或处理动作。", acceptanceAssessment,
    };
  }
  if (status === "accepted") {
    if (currentAcceptanceId === null) {
      return {
        raw: status, statusLabel: "已接受", known: true, tone: "danger", headline: "状态记为已接受，却缺少当前接受记录",
        lead: "没有 current_acceptance_id，无法给出可消费的接受依据；状态原文与记录缺口分开保留。", acceptanceAssessment,
      };
    }
    if (!acceptanceAssessment?.valid) {
      return {
        raw: status, statusLabel: "已接受", known: true, tone: "danger", headline: "接受依据无效，不能消费",
        lead: acceptanceAssessment?.errors[0] ?? "当前接受记录未通过完整性校验。状态字段没有被改写，但这份记录不能作为已完成依据。",
        acceptanceAssessment,
      };
    }
    return {
      raw: status, statusLabel: "已接受", known: true, tone: "ok", headline: "已接受 · 接受依据有效",
      lead: "自动决定、人工决定与接受记录分别留痕；当前接受记录已通过结构、冻结方案及当前指针校验。", acceptanceAssessment,
    };
  }
  if (status === "execution_failed") {
    return {
      raw: status, statusLabel: "执行失败", known: true, tone: "danger", headline: "技术失败，尚未完成评价",
      lead: "评价执行没有走完，系统没有给出质量结论。这里不是等待裁定方案好坏；按规则只能重试评价或终止。", acceptanceAssessment,
    };
  }
  if (status === "waiting_human") {
    const waiting = asObject(raw?.waiting_human);
    const reason = stringValue(waiting?.reason);
    if (reason === "execution_failed") {
      return {
        raw: status, statusLabel: "等待处理 · 执行失败", known: true, tone: "danger", headline: "技术失败，尚未完成评价",
        lead: "评审没有产出可裁定的质量结论，不能接受或退回，也不能展示为通过。需要重试评价，或终止本次评价。", acceptanceAssessment,
      };
    }
    if (reason === "needs_human") {
      return {
        raw: status, statusLabel: "等待人工决定", known: true, tone: "human", headline: "规则把问题交给了你",
        lead: "当前不是自动通过。你可以附理由接受、要求修改（追加一次修订预算）或终止；接受未关闭的阻断项时，必须写清风险与下游条件。", acceptanceAssessment,
      };
    }
    return {
      raw: status, statusLabel: "等待人工", known: true, tone: "unknown", headline: "正在等待人工，但原因未记录或无法识别",
      lead: waiting === null ? "状态写着等待人工，waiting_human 却是空的；不猜测这是质量取舍还是执行故障。" : `waiting_human.reason 原值：${rawOrDash(waiting.reason)}。不推断可执行的决定。`, acceptanceAssessment,
    };
  }
  if (status === "terminated") {
    return {
      raw: status, statusLabel: "已终止", known: true, tone: "danger", headline: "评价已终止，下游保持阻塞",
      lead: "人工结束了本次评价。自动决定和已有评审记录仍然保留，不把终止显示为通过或验收。", acceptanceAssessment,
    };
  }
  if (status === "running") {
    return {
      raw: status, statusLabel: "评价进行中", known: true, tone: "active", headline: "评审仍在进行中",
      lead: "当前没有最终质量结论。可先查阅已记录的输入、报告和历史轮次，不把未完成当成通过。", acceptanceAssessment,
    };
  }
  return {
    raw: status, statusLabel: "尚未开始", known: true, tone: "neutral", headline: "评价尚未开始",
    lead: raw?.waiting_human ? "状态为待开始，但存在 waiting_human 字段；请核对原始状态，不据此生成决定。" : "状态为待开始，尚无本轮最终结论。", acceptanceAssessment,
  };
}

export interface BudgetProjection {
  readonly baseMax: string; readonly added: string; readonly effectiveMax: string;
  readonly used: string; readonly recordedRemaining: string; readonly adjustments: string;
  readonly note: string;
}

export function projectBudget(raw: JsonObject | null, bundle: EvaluationBundle | null, ledger: EvaluationLedger): BudgetProjection {
  const plan = okData(bundle?.plan);
  const decision = okData(bundle?.decision);
  const decisionBudget = asObject(decision?.budget);
  const stateBudget = asObject(raw?.budget);
  const planMax = numberValue(plan?.max_revisions);
  const baseMax = planMax ?? numberValue(raw?.max_revisions) ?? numberValue(decisionBudget?.max_revisions);
  const adjustments = new Map<string, number>();
  for (const item of asArray(raw?.budget_adjustments)) {
    const entry = asObject(item);
    if (!entry) continue;
    const extra = numberValue(entry.extra_revisions);
    const id = stringValue(entry.human_decision_id) ?? stringValue(entry.decision_id) ?? `adjustment-${adjustments.size + 1}`;
    if (extra !== null && extra > 0) adjustments.set(id, (adjustments.get(id) ?? 0) + extra);
  }
  // Older states may omit budget_adjustments; human records are then a fallback, never double-counted.
  if (asArray(raw?.budget_adjustments).length === 0) {
    for (const bundleEntry of ledger.evaluations) for (const human of bundleEntry.humanDecisions) {
      const record = okData(human.record);
      const extra = numberValue(record?.extra_revisions);
      if (record && extra !== null && extra > 0 && !adjustments.has(human.id)) adjustments.set(human.id, extra);
    }
  }
  const addedTotal = [...adjustments.values()].reduce((sum, extra) => sum + extra, 0);
  const effectiveMax = baseMax === null ? null : baseMax + addedTotal;
  const used = numberValue(raw?.revisions_used) ?? numberValue(decisionBudget?.revisions_used) ?? numberValue(stateBudget?.revisions_used);
  const effectiveRemaining = effectiveMax !== null && used !== null ? Math.max(0, effectiveMax - used) : null;
  const recordedRemaining = numberValue(decisionBudget?.revisions_remaining) ?? numberValue(stateBudget?.revisions_remaining) ?? effectiveRemaining;
  const adjustmentText = adjustments.size === 0
    ? "无"
    : [...adjustments].map(([id, extra]) => `${id} +${extra}`).join("、");
  return {
    baseMax: baseMax === null ? "—" : String(baseMax), added: String(addedTotal),
    effectiveMax: effectiveMax === null ? "—" : String(effectiveMax), used: used === null ? "—" : String(used),
    recordedRemaining: recordedRemaining === null ? "—" : String(recordedRemaining),
    adjustments: adjustmentText,
    note: planMax === null ? "基础上限取状态或决定记录；没有从缺失值估算。" : "有效上限 = 冻结计划上限 + 已记录的人工追加；另列自动决定记录时的余量。",
  };
}

export interface AcceptanceAssessment {
  readonly id: string;
  readonly record: JsonObject | null;
  readonly valid: boolean;
  readonly label: string;
  readonly errors: readonly string[];
  readonly bundle: AcceptanceBundle;
  readonly kindLabel: string | null;
}

const ACCEPTANCE_ERROR_TEXT: Readonly<Record<string, string>> = {
  "proposal_hash mismatch": "冻结方案哈希不匹配",
  "stale revision": "不是当前方案修订版",
  "newer revision exists": "当前已有更新修订版",
  "snapshot missing": "冻结方案原文缺失，无法核对哈希",
  "latest revision unknown": "当前最新修订无法确认",
  "not current acceptance": "不是状态引用的当前接受记录",
  "not current evaluation": "不属于当前评价轮次",
  "current_proposal_hash mismatch": "哈希不匹配当前方案指针",
  "current state unavailable": "当前评价状态不可用，无法证明有效",
};

export function assessAcceptance(bundle: AcceptanceBundle, raw: JsonObject | null, ledger: EvaluationLedger): AcceptanceAssessment {
  if (bundle.record.state !== "ok") {
    const reason = bundle.record.state === "error" ? bundle.record.error.reason : "未知读取错误";
    return {
      id: bundle.id, record: null, valid: false, label: "失效 · 不可消费", errors: [`记录文件不可读（${reason}）`], bundle, kindLabel: null,
    };
  }
  const record = bundle.record.data;
  const evalId = stringValue(record.evaluation_id);
  const evaluBundle = evalId ? ledger.evaluations.find((entry) => entry.id === evalId) : undefined;
  const request = okData(evaluBundle?.request);
  const snapshot = okData(evaluBundle?.target);
  const proposal = asObject(request?.proposal);
  const currentRev = stringValue(raw?.current_proposal_revision_id);
  const requestRevisionNo = numberValue(proposal?.revision_no);
  const errors = raw === null
    ? [...acceptanceValidityErrors(record, snapshot, currentRev, requestRevisionNo, bundle.id), "current state unavailable"]
    : acceptanceValidityErrors(record, snapshot, currentRev, requestRevisionNo, bundle.id);
  if (evaluBundle === undefined) errors.push("not current evaluation");
  else if (raw !== null) {
    const currentEval = stringValue(raw.current_evaluation_id);
    if (currentEval !== evalId) errors.push("not current evaluation");
  }
  if (raw !== null) {
    if (raw.current_acceptance_id !== bundle.id) errors.push("not current acceptance");
    if (stringValue(raw.current_proposal_hash) && raw.current_proposal_hash !== record.proposal_hash) errors.push("current_proposal_hash mismatch");
  }
  const uniqueErrors = [...new Set(errors)];
  return {
    id: bundle.id, record, valid: uniqueErrors.length === 0, label: uniqueErrors.length === 0 ? "有效 · 当前可消费" : "失效 · 不可消费",
    errors: uniqueErrors.map((error) => ACCEPTANCE_ERROR_TEXT[error] ?? error), bundle,
    kindLabel: labelOrNull(ACCEPTANCE_KIND_LABELS, record.acceptance_kind),
  };
}

export function acceptanceDescription(assessment: AcceptanceAssessment): string {
  if (assessment.valid) return "结构、冻结方案哈希、最新修订与当前状态指针全部一致。";
  if (assessment.record === null) return "接受记录文件未能读取，无法作为消费依据。";
  return "该记录不能作为当前完成的消费依据；原始字段仍保留在下方供核对。";
}

export interface LinkCheck { readonly ok: boolean; readonly actual: string | null; readonly expected: string | null; readonly note: string; }

export function targetIntegrity(bundle: EvaluationBundle): LinkCheck {
  const request = okData(bundle.request);
  const proposal = asObject(request?.proposal);
  const expected = stringValue(proposal?.content_hash);
  const target = okData(bundle.target);
  if (target === null) return { ok: false, actual: null, expected, note: describeResource(bundle.target, "冻结方案原文") };
  const actual = contentHash(target);
  return actual === expected
    ? { ok: true, actual, expected, note: "冻结方案原文与 request.json 记录的哈希一致。" }
    : { ok: false, actual, expected, note: "冻结方案原文与 request.json 记录的哈希不一致；只展示原文，不把它当成已核验的新版本。" };
}

export function reportVersionCheck(bundle: EvaluationBundle, ledger: EvaluationLedger): { expected: string | null; actual: string | null; ok: boolean; note: string } {
  const manifest = okData(ledger.manifest);
  const manifestEval = asObject(manifest?.evaluation);
  const expected = stringValue(manifestEval?.template_version)
    ?? stringValue(okData(bundle.plan)?.template_version)
    ?? stringValue(okData(bundle.request)?.template_version);
  const report = okData(bundle.report);
  if (report === null) return { expected, actual: null, ok: false, note: "报告文件未能读取，无法核对模板版本。" };
  const actual = reportHeaderVersion(report);
  return actual === expected && expected !== null
    ? { expected, actual, ok: true, note: "报告头版本与运行冻结模板版本一致，原文只读呈现。" }
    : { expected, actual, ok: false, note: actual === null ? "报告头没有可识别的 report_version，原文只读保留。" : "报告头版本与运行冻结版本不一致；不改写原文，也不把它当作规范报告。" };
}

export interface RetroRow {
  readonly findingId: string; readonly resolution: string | null; readonly resolutionLabel: string | null;
  readonly reason: string; readonly seat: string; readonly sources: string[]; readonly conflict: boolean;
}

export function retroRows(bundle: EvaluationBundle): RetroRow[] {
  const decision = okData(bundle.decision);
  const rows = new Map<string, {
    findingId: string; resolution: string | null; resolutionLabel: string | null; reason: string;
    seat: string; sources: string[]; resolutions: Set<string>;
  }>();
  const add = (raw: unknown, source: string) => {
    const item = asObject(raw);
    const id = stringValue(item?.finding_id);
    if (!item || !id) return;
    const resolution = stringValue(item.resolution);
    const existing = rows.get(id);
    if (!existing) {
      rows.set(id, {
        findingId: id, resolution, resolutionLabel: resolutionLabel(resolution), reason: text(item.reason, ""),
        seat: stringValue(item.seat) ?? "", sources: [source], resolutions: new Set(resolution ? [resolution] : []),
      });
      return;
    }
    if (resolution) existing.resolutions.add(resolution);
    if (!existing.sources.includes(source)) existing.sources.push(source);
    if (!existing.seat && stringValue(item.seat)) existing.seat = stringValue(item.seat) ?? "";
  };
  if (decision) for (const item of asArray(decision.prior_finding_results)) add(item, "decision.prior_finding_results");
  for (const seat of ["requirement", "feasibility", "delivery"] as const) {
    const review = okData(bundle.reviews[seat]);
    if (review) for (const item of asArray(review.prior_finding_reviews)) add(item, `reviews.${seat}.prior_finding_reviews`);
  }
  return [...rows.values()].map((row) => ({
    findingId: row.findingId, resolution: row.resolution, resolutionLabel: row.resolutionLabel,
    reason: row.reason, seat: row.seat, sources: [...row.sources], conflict: row.resolutions.size > 1,
  }));
}

export function newFindings(bundle: EvaluationBundle): FindingView[] {
  const decision = okData(bundle.decision);
  const request = okData(bundle.request);
  const reviews = (["requirement", "feasibility", "delivery"] as const).map((seat) => okData(bundle.reviews[seat]));
  return collectNewFindings(reviews, collectPriorIds(decision, reviews, request));
}

export function findingsForReview(review: JsonObject | null): { items: FindingView[]; warning: string | null } {
  if (review === null) return { items: [], warning: null };
  if (!Array.isArray(review.findings)) return { items: [], warning: "记录未给出 findings 列表，不能确认没有发现问题。" };
  return { items: findingsOf(review), warning: null };
}

export function decisionContext(bundle: EvaluationBundle): {
  outcome: string | null; outcomeText: string | null; known: boolean; ruleId: string | null;
  reasonCodes: string[]; nextAction: string | null; blockingLine: string;
} {
  const decision = okData(bundle.decision);
  const outcome = stringValue(decision?.outcome);
  const ok = isDecisionOutcome(outcome);
  const nextAction = asObject(decision?.next_action);
  return {
    outcome, outcomeText: ok ? outcomeLabel(outcome) : null, known: ok, ruleId: stringValue(decision?.rule_id),
    reasonCodes: asArray(decision?.reason_codes).filter((item): item is string => typeof item === "string"),
    nextAction: stringValue(nextAction?.type), blockingLine: openBlockingCounts(decision),
  };
}

export function humanDecisionKind(value: unknown): string | null {
  return isHumanDecision(value) ? labelOrNull(HUMAN_DECISION_LABELS, value) : null;
}

export function isHumanDecisionValue(value: unknown): boolean {
  return typeof value === "string" && (HUMAN_DECISIONS as readonly string[]).includes(value);
}

export function humanConsistencyWarnings(human: HumanDecisionBundle, evaluationId: string, bundle: EvaluationBundle): string[] {
  const record = okData(human.record);
  if (!record) return [];
  const warnings: string[] = [];
  if (stringValue(record.human_decision_id) && record.human_decision_id !== human.id) warnings.push("human_decision_id 与文件名不一致");
  if (stringValue(record.evaluation_id) && record.evaluation_id !== evaluationId) warnings.push("evaluation_id 与本轮目录不一致");
  const decision = okData(bundle.decision);
  const autoId = stringValue(record.automation_decision_id);
  const decisionId = stringValue(decision?.decision_id);
  if (autoId && decisionId && autoId !== decisionId) warnings.push("automation_decision_id 与自动决定记录不一致");
  return warnings;
}

export function reportTextExcerpts(report: string): { headers: [string, string][]; body: string } {
  const lines = report.replace(/\r\n/g, "\n").split("\n");
  const headers: [string, string][] = [];
  let bodyStart = 0;
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index] ?? "";
    const match = /^([a-z_]+):\s*(.*)$/.exec(line.trim());
    if (match) {
      headers.push([match[1]!, match[2]!]);
      bodyStart = index + 1;
    } else if (line.trim() !== "") break;
  }
  return { headers, body: lines.slice(bodyStart).join("\n").replace(/^\n+/, "") };
}
