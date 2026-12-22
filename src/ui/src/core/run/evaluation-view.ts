import { readEnum, type EnumResult } from "./enums.ts";
import { isPlainRecord } from "./paths.ts";

export interface AcceptanceView {
  readonly valid: boolean;
  readonly raw: unknown;
  readonly acceptanceId: string | null;
  readonly acceptanceKind: EnumResult;
  readonly evaluationId: string | null;
  readonly decisionId: string | null;
  readonly humanDecisionId: string | null;
  readonly proposalRevisionId: string | null;
  readonly proposalHash: string | null;
  readonly proposalPath: string | null;
  readonly acceptedAt: string | null;
  readonly waivedBlockingFindings: readonly unknown[];
  readonly conditions: readonly unknown[];
  readonly advisoryFindings: readonly unknown[];
  readonly warnings: readonly string[];
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** Reads an AcceptanceRecord without filling missing evidence or guessing a kind. */
export function projectAcceptance(raw: unknown): AcceptanceView {
  if (!isPlainRecord(raw)) {
    return {
      valid: false, raw, acceptanceId: null, acceptanceKind: readEnum("acceptanceKind", undefined),
      evaluationId: null, decisionId: null, humanDecisionId: null, proposalRevisionId: null,
      proposalHash: null, proposalPath: null, acceptedAt: null,
      waivedBlockingFindings: [], conditions: [], advisoryFindings: [],
      warnings: ["acceptance 不是普通对象"],
    };
  }
  const warnings: string[] = [];
  const acceptanceId = text(raw.acceptance_id);
  const evaluationId = text(raw.evaluation_id);
  const decisionId = text(raw.decision_id);
  const humanDecisionId = text(raw.human_decision_id);
  const proposalRevisionId = text(raw.proposal_revision_id);
  const proposalHash = text(raw.proposal_hash);
  const acceptedAt = text(raw.accepted_at);
  const acceptanceKind = readEnum("acceptanceKind", raw.acceptance_kind);
  for (const [name, value] of [
    ["acceptance_id", acceptanceId], ["evaluation_id", evaluationId], ["decision_id", decisionId],
    ["proposal_revision_id", proposalRevisionId], ["proposal_hash", proposalHash],
  ] as const) {
    if (value === null) warnings.push(`${name} 缺失或不是非空字符串`);
  }
  if (acceptanceKind.state !== "known") warnings.push("acceptance_kind 不是已登记词表值");
  if (acceptedAt === null) warnings.push("accepted_at 缺失或不是非空字符串");

  function recordArray(name: string, value: unknown): readonly unknown[] {
    if (Array.isArray(value)) return [...value];
    warnings.push(`${name} 不是数组`);
    return [];
  }
  const waivedBlockingFindings = recordArray("waived_blocking_findings", raw.waived_blocking_findings);
  const conditions = recordArray("conditions", raw.conditions);
  const advisoryFindings = recordArray("advisory_findings", raw.advisory_findings);
  if (acceptanceKind.state === "known") {
    if (acceptanceKind.value === "auto") {
      if (humanDecisionId !== null) warnings.push("自动接受不应带 human_decision_id");
      if (waivedBlockingFindings.length > 0) warnings.push("自动接受不应豁免阻断项");
      if (conditions.length > 0) warnings.push("自动接受不应附带条件");
    } else {
      if (humanDecisionId === null) warnings.push(`${acceptanceKind.value} 接受缺少 human_decision_id`);
      if (acceptanceKind.value === "human" && waivedBlockingFindings.length > 0) {
        warnings.push("人工接受不应豁免阻断项");
      }
      if (acceptanceKind.value === "human_waiver" && waivedBlockingFindings.length === 0) {
        warnings.push("人工豁免接受缺少被豁免的阻断项");
      }
    }
  }
  return {
    valid: warnings.length === 0, raw, acceptanceId, acceptanceKind, evaluationId, decisionId,
    humanDecisionId, proposalRevisionId, proposalHash, proposalPath: text(raw.proposal_path),
    acceptedAt, waivedBlockingFindings, conditions, advisoryFindings, warnings,
  };
}
