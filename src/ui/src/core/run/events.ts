import type { EventCursor } from "./types.ts";

/** Spec-ui §1.2, in table order; membership is exact and case-sensitive. */
export const KNOWN_EVENT_NAMES: ReadonlySet<string> = Object.freeze(new Set([
  "run_started", "template_frozen", "task_created", "ticket_selected", "ticket_dispatched", "ticket_finished",
  "outcome_derived", "retry_scheduled", "quarantine_created", "adjudication_received", "human_accept", "merge_completed",
  "changelog_appended", "task_graph_sealed", "run_status_changed", "config_error", "startup_reconciled", "run_completed",
  "run_failed", "doc_status_changed", "goal_snapshot_frozen", "evaluation_round_started", "evaluation_review_completed",
  "evaluation_decision_recorded", "evaluation_author_revised", "evaluation_acceptance_recorded",
  "evaluation_human_decision_recorded", "evaluation_terminated",
]));

export interface RunEvent {
  readonly seq: number;
  readonly raw: Readonly<Record<string, unknown>>;
  readonly rawLine: string;
}

/** Internal arrival-order ledger. Confirmed/pending are derived, never persisted or trusted as state. */
export interface EventLedger {
  readonly events: readonly RunEvent[];
  readonly unknownEvents: readonly RunEvent[];
  readonly seen: ReadonlySet<number>;
  readonly maxSeq: number | null;
  readonly confirmed: readonly RunEvent[];
  readonly pending: readonly RunEvent[];
  readonly confirmedUnknown: readonly RunEvent[];
  readonly pendingUnknown: readonly RunEvent[];
  /** Well-formed rows for another run. Excluded from both confirmed sets. */
  readonly foreignRunCount: number;
  readonly rejectedCount: number;
  readonly duplicateCount: number;
  readonly parseErrorCount: number;
  readonly outOfOrderCount: number;
  readonly resetCount: number;
  readonly lastCursor: EventCursor | null;
}

export function emptyLedger(): EventLedger {
  return {
    events: [], unknownEvents: [], seen: new Set(), maxSeq: null, confirmed: [], pending: [], confirmedUnknown: [], pendingUnknown: [],
    foreignRunCount: 0, rejectedCount: 0, duplicateCount: 0, parseErrorCount: 0, outOfOrderCount: 0, resetCount: 0, lastCursor: null,
  };
}

export function alignLedger(ledger: EventLedger, stateSeq: number | null): EventLedger {
  const confirmed = stateSeq === null ? [] : ledger.events.filter((item) => item.seq <= stateSeq);
  const pending = stateSeq === null ? [] : ledger.events.filter((item) => item.seq > stateSeq);
  const confirmedUnknown = stateSeq === null ? [] : ledger.unknownEvents.filter((item) => item.seq <= stateSeq);
  const pendingUnknown = stateSeq === null ? [] : ledger.unknownEvents.filter((item) => item.seq > stateSeq);
  return { ...ledger, confirmed, pending, confirmedUnknown, pendingUnknown };
}

/** Parse one batch without touching the transport or state. Keeps arrival order, including inversions. */
export function ingestEvents(
  previous: EventLedger,
  text: string,
  runId: string,
  nextCursor: EventCursor,
  reset: boolean,
): EventLedger {
  const resetCount = previous.resetCount + (reset ? 1 : 0);
  const events = reset ? [] : [...previous.events];
  const unknownEvents = reset ? [] : [...previous.unknownEvents];
  const seen = reset ? new Set<number>() : new Set(previous.seen);
  let maxSeq = reset ? null : previous.maxSeq;
  let foreignRunCount = previous.foreignRunCount;
  let rejectedCount = previous.rejectedCount;
  let duplicateCount = previous.duplicateCount;
  let parseErrorCount = previous.parseErrorCount;
  let outOfOrderCount = previous.outOfOrderCount;
  for (const rawLine of text.split(/\r?\n/)) {
    if (rawLine.trim().length === 0) continue;
    let parsed: unknown;
    try { parsed = JSON.parse(rawLine); } catch { parseErrorCount++; continue; }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) { parseErrorCount++; continue; }
    const raw = parsed as Record<string, unknown>;
    const seq = raw.seq;
    const event = raw.event;
    if (typeof seq !== "number" || !Number.isSafeInteger(seq) || seq <= 0 || typeof event !== "string") {
      parseErrorCount++; continue;
    }
    if (raw.run_id !== runId) { foreignRunCount++; rejectedCount++; continue; }
    if (seen.has(seq)) { duplicateCount++; continue; }
    if (maxSeq !== null && seq < maxSeq) outOfOrderCount++;
    if (maxSeq === null || seq > maxSeq) maxSeq = seq;
    seen.add(seq);
    if (KNOWN_EVENT_NAMES.has(event)) events.push({ seq, raw, rawLine });
    else {
      // Keep the original payload for the evidence timeline, while retaining
      // the legacy rejected-row counter for callers of RunStore.
      rejectedCount++;
      unknownEvents.push({ seq, raw, rawLine });
    }
  }
  return alignLedger({
    events, unknownEvents, seen, maxSeq, confirmed: [], pending: [], confirmedUnknown: [], pendingUnknown: [], foreignRunCount, rejectedCount, duplicateCount,
    parseErrorCount, outOfOrderCount, resetCount, lastCursor: nextCursor,
  }, null);
}
