/** Pure event-stream parsing (spec-ui §1) and state/event alignment (spec-ui §4). */
import type { RunState, RunTicket } from "./types";
export const EVENT_NAMES = [
  "run_started", "template_frozen", "task_created", "ticket_selected", "ticket_dispatched", "ticket_finished",
  "outcome_derived", "retry_scheduled", "quarantine_created", "adjudication_received", "human_accept",
  "merge_completed", "changelog_appended", "task_graph_sealed", "run_status_changed", "config_error",
  "startup_reconciled", "run_completed", "run_failed", "doc_status_changed", "goal_snapshot_frozen",
  "evaluation_round_started", "evaluation_review_completed", "evaluation_decision_recorded",
  "evaluation_author_revised", "evaluation_acceptance_recorded", "evaluation_human_decision_recorded",
  "evaluation_terminated", "human_node_waiting", "human_node_resolved", "human_node_timeout",
] as const;
const KNOWN_EVENTS = new Set<string>(EVENT_NAMES);
export interface ParsedEvent {
  seq: number; event: string; order: number; ts?: string; ticket?: string; status?: string;
  [key: string]: unknown;
}
export interface EventStream {
  offsetBytes: number; pending: string; events: ParsedEvent[]; seen: Set<string>;
  bad: number; unknown: number; runMismatch: number; duplicate: number;
}
export function createEventStream(): EventStream {
  return { offsetBytes: 0, pending: "", events: [], seen: new Set(), bad: 0, unknown: 0, runMismatch: 0, duplicate: 0 };
}
const encoder = new TextEncoder();
const decoder = new TextDecoder();
function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
/** Stable key-sorted JSON used only to detect exact duplicate event records. */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (isObject(value)) return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(",")}}`;
  return JSON.stringify(value) ?? "null";
}
/** Consume only newly appended bytes; a shorter file resets the stream from byte 0. */
export function consumeEventsText(prev: EventStream, fullText: string, runId: string | null): EventStream {
  const bytes = encoder.encode(fullText);
  let stream = prev;
  if (bytes.length < stream.offsetBytes) stream = createEventStream();
  if (bytes.length === stream.offsetBytes) return stream;
  const combined = stream.pending + decoder.decode(bytes.slice(stream.offsetBytes));
  const parts = combined.split("\n");
  const pending = parts.pop() ?? "";
  const events = stream.events.slice();
  const seen = new Set(stream.seen);
  let { bad, unknown, runMismatch, duplicate } = stream;
  for (const raw of parts) {
    const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
    if (line.trim() === "") continue;
    let parsed: unknown;
    try { parsed = JSON.parse(line); } catch { bad += 1; continue; }
    if (!isObject(parsed)) { bad += 1; continue; }
    const { seq, event: name } = parsed;
    if (typeof seq !== "number" || !Number.isInteger(seq) || seq < 1 || typeof name !== "string" || name === "") {
      bad += 1;
      continue;
    }
    if (runId !== null && parsed.run_id !== runId) { runMismatch += 1; continue; }
    if (!KNOWN_EVENTS.has(name)) { unknown += 1; continue; }
    const key = canonical(parsed);
    if (seen.has(key)) { duplicate += 1; continue; }
    seen.add(key);
    events.push({ ...parsed, seq, event: name, order: events.length });
  }
  return { offsetBytes: bytes.length, pending, events, seen, bad, unknown, runMismatch, duplicate };
}
export interface TimelineView {
  disabled: string | null; visible: ParsedEvent[]; unconfirmed: ParsedEvent[]; folded: ParsedEvent[];
  waiting: boolean; empty: boolean; offset: number; bad: number; unknown: number; runMismatch: number; duplicate: number;
  reconciled: boolean; errorEvent: boolean; sealedEvent: boolean; errorText: string;
}
/** Apply §4.2 torn-read rules: state is the sole authority; events never rewrite status. */
export function alignTimeline(stream: EventStream | null, state: RunState | null, stateLoaded: boolean): TimelineView {
  const source = stream ?? createEventStream();
  const base: TimelineView = {
    disabled: null, visible: [], unconfirmed: [], folded: [], waiting: false, empty: false,
    offset: source.offsetBytes, bad: source.bad, unknown: source.unknown, runMismatch: source.runMismatch,
    duplicate: source.duplicate, reconciled: false, errorEvent: false, sealedEvent: false, errorText: "",
  };
  if (stream === null) return base;
  if (!stateLoaded || !state) return { ...base, disabled: "state unavailable" };
  const seqRaw = state.seq;
  if (typeof seqRaw !== "number" || !Number.isInteger(seqRaw) || seqRaw < 1) {
    return { ...base, disabled: "seq unavailable" };
  }
  const tickets: RunTicket[] = Array.isArray(state.tickets) ? state.tickets : [];
  const visible: ParsedEvent[] = [];
  const folded: ParsedEvent[] = [];
  for (const event of source.events) {
    if (event.seq > seqRaw) continue;
    if (event.event === "ticket_finished" && typeof event.ticket === "string" && typeof event.status === "string") {
      const ticket = tickets.find((item) => item && item.id === event.ticket);
      if (ticket && typeof ticket.status === "string" && ticket.status !== event.status) {
        folded.push(event);
        continue;
      }
    }
    visible.push(event);
  }
  visible.sort((a, b) => a.seq - b.seq || a.order - b.order);
  const unconfirmed = source.events.filter((event) => event.seq > seqRaw);
  const maxSeq = source.events.reduce((max, event) => Math.max(max, event.seq), 0);
  let reconciled = false, errorEvent = false, sealedEvent = false, errorText = "";
  for (const event of visible) {
    if (event.event === "startup_reconciled") reconciled = true;
    if (event.event === "config_error" || event.event === "run_failed") {
      errorEvent = true;
      const detail = typeof event.message === "string" ? event.message
        : typeof event.reason === "string" ? event.reason : "";
      if (!errorText && detail) errorText = detail;
    }
    if (event.event === "run_completed" && event.sealed === true) sealedEvent = true;
  }
  return {
    ...base, visible, unconfirmed, folded,
    waiting: source.events.length === 0 || maxSeq < seqRaw,
    empty: source.events.length === 0, reconciled, errorEvent, sealedEvent, errorText,
  };
}
