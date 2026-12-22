import { readEnum, type EnumResult } from "./enums.ts";
import { isPlainRecord } from "./paths.ts";

export interface StateTaskView {
  readonly index: number;
  readonly id: string | null;
  readonly status: EnumResult;
  readonly raw: unknown;
}

export interface StateTicketView {
  readonly index: number;
  readonly id: string | null;
  readonly taskId: string | null;
  readonly attemptNo: string | number | null;
  readonly nodeId: string | null;
  readonly role: string | null;
  readonly executor: string | null;
  readonly status: EnumResult;
  readonly raw: unknown;
}

export interface StateEvaluationView {
  readonly raw: unknown;
  readonly status: EnumResult;
  readonly cycleId: string | null;
  readonly currentEvaluationId: string | null;
  readonly currentProposalRevisionId: string | null;
  readonly currentProposalHash: string | null;
  readonly lastDecisionId: string | null;
  readonly currentAcceptanceId: string | null;
  readonly currentRound: number | null;
  readonly revisionsUsed: number | null;
  readonly maxRevisions: number | null;
  readonly waitingHuman: unknown;
  readonly humanDecisionIds: readonly string[];
  readonly budgetAdjustments: readonly unknown[];
}

export interface StateView {
  readonly raw: unknown;
  readonly seq: number | null;
  readonly runId: string | null;
  readonly status: EnumResult;
  readonly tasks: readonly StateTaskView[];
  readonly tickets: readonly StateTicketView[];
  readonly running: readonly unknown[];
  readonly queue: readonly unknown[];
  readonly quarantine: readonly unknown[];
  readonly evaluation: StateEvaluationView | null;
  readonly warnings: readonly string[];
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function copyArray(value: unknown): readonly unknown[] {
  return Array.isArray(value) ? [...value] : [];
}

function stringsOnly(value: unknown): readonly string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function noteStatus(warnings: string[], field: string, status: EnumResult): void {
  if (status.state === "unrecognized") {
    warnings.push(`${field} 值无法识别：${status.raw}`);
  }
}

function emptyState(raw: unknown, warning: string): StateView {
  return {
    raw, seq: null, runId: null, status: readEnum("runStatus", undefined), tasks: [], tickets: [],
    running: [], queue: [], quarantine: [], evaluation: null, warnings: [warning],
  };
}

/** Pure state.json projection: never computes progress, repairs fields or mutates input. */
export function projectState(raw: unknown): StateView {
  if (!isPlainRecord(raw)) return emptyState(raw, "state 不是普通对象");
  const warnings: string[] = [];
  const seq = typeof raw.seq === "number" && Number.isSafeInteger(raw.seq) && raw.seq >= 0 ? raw.seq : null;
  const status = readEnum("runStatus", raw.status);
  noteStatus(warnings, "state.status", status);
  const tasks: StateTaskView[] = [];
  if (raw.tasks !== undefined && !Array.isArray(raw.tasks)) warnings.push("state.tasks 不是数组");
  if (Array.isArray(raw.tasks)) {
    raw.tasks.forEach((item, index) => {
      if (!isPlainRecord(item)) {
        warnings.push(`state.tasks[${index}] 不是对象，已跳过`);
        return;
      }
      const itemStatus = readEnum("taskStatus", item.status);
      noteStatus(warnings, `state.tasks[${index}].status`, itemStatus);
      tasks.push({ index, id: stringOrNull(item.id), status: itemStatus, raw: item });
    });
  }
  const tickets: StateTicketView[] = [];
  if (raw.tickets !== undefined && !Array.isArray(raw.tickets)) warnings.push("state.tickets 不是数组");
  if (Array.isArray(raw.tickets)) {
    raw.tickets.forEach((item, index) => {
      if (!isPlainRecord(item)) {
        warnings.push(`state.tickets[${index}] 不是对象，已跳过`);
        return;
      }
      const ticketStatus = readEnum("ticketStatus", item.status);
      noteStatus(warnings, `state.tickets[${index}].status`, ticketStatus);
      const attempt = item.attempt_no;
      const attemptNo = typeof attempt === "string" ? attempt
        : typeof attempt === "number" && Number.isFinite(attempt) ? attempt : null;
      tickets.push({
        index, id: stringOrNull(item.id), taskId: stringOrNull(item.task_id), attemptNo,
        nodeId: stringOrNull(item.node_id), role: stringOrNull(item.role),
        executor: stringOrNull(item.executor), status: ticketStatus, raw: item,
      });
    });
  }
  let evaluation: StateEvaluationView | null = null;
  if (raw.evaluation !== undefined && raw.evaluation !== null) {
    if (!isPlainRecord(raw.evaluation)) {
      warnings.push("state.evaluation 不是对象");
    } else {
      const item = raw.evaluation;
      const evaluationStatus = readEnum("evaluationStatus", item.status);
      noteStatus(warnings, "state.evaluation.status", evaluationStatus);
      evaluation = {
        raw: item,
        status: evaluationStatus,
        cycleId: stringOrNull(item.cycle_id),
        currentEvaluationId: stringOrNull(item.current_evaluation_id),
        currentProposalRevisionId: stringOrNull(item.current_proposal_revision_id),
        currentProposalHash: stringOrNull(item.current_proposal_hash),
        lastDecisionId: stringOrNull(item.last_decision_id),
        currentAcceptanceId: stringOrNull(item.current_acceptance_id),
        currentRound: numberOrNull(item.current_round),
        revisionsUsed: numberOrNull(item.revisions_used),
        maxRevisions: numberOrNull(item.max_revisions),
        waitingHuman: item.waiting_human,
        humanDecisionIds: stringsOnly(item.human_decision_ids),
        budgetAdjustments: copyArray(item.budget_adjustments),
      };
    }
  }
  return {
    raw, seq, runId: stringOrNull(raw.run_id), status, tasks, tickets,
    running: copyArray(raw.running), queue: copyArray(raw.queue), quarantine: copyArray(raw.quarantine),
    evaluation, warnings,
  };
}
