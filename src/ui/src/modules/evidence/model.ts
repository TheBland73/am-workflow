import { KNOWN_EVENT_NAMES, isAllowedRunDataPath, type RunEvent, type RunSnapshot } from "../../core/run/index.ts";

export const EVENT_LABELS: Readonly<Record<string, string>> = Object.freeze({
  run_started: "运行开始", template_frozen: "模板冻结", task_created: "任务创建", ticket_selected: "工单选定",
  ticket_dispatched: "工单分派", ticket_finished: "工单结束", outcome_derived: "结果判定", retry_scheduled: "安排重试",
  quarantine_created: "工单隔离", adjudication_received: "收到裁决", human_accept: "人工接受", merge_completed: "合并完成",
  changelog_appended: "追加变更记录", task_graph_sealed: "任务图封存", run_status_changed: "运行状态变化",
  config_error: "配置错误", startup_reconciled: "启动对账", run_completed: "运行完成", run_failed: "运行失败",
  doc_status_changed: "文档状态变化", goal_snapshot_frozen: "目标快照冻结", evaluation_round_started: "评价轮次开始",
  evaluation_review_completed: "评价评审完成", evaluation_decision_recorded: "评价决定记录", evaluation_author_revised: "作者修订",
  evaluation_acceptance_recorded: "评价接受记录", evaluation_human_decision_recorded: "人工决定记录", evaluation_terminated: "评价终止",
});

export interface TimelineItem {
  readonly seq: number;
  readonly event: string;
  readonly unknown: boolean;
  readonly label: string;
  readonly summary: string;
  readonly timestamp: string | null;
  readonly runId: string | null;
  readonly taskId: string | null;
  readonly ticketId: string | null;
  readonly raw: Readonly<Record<string, unknown>>;
  readonly rawLine: string;
}

/** The store's own alignment counters, kept distinct instead of folding them into one "bad" total. */
export interface TimelineCounts {
  readonly pending: number;
  readonly malformed: number;
  readonly duplicates: number;
  readonly unknown: number;
  readonly otherRun: number;
  readonly outOfOrder: number;
}

/** Unknown-confirmed and unknown-pending rows are part of pending; foreign rows are never confirmable. */
export function timelineCounts(events: RunSnapshot["events"]): TimelineCounts {
  return {
    pending: events.pending.length + (events.unknownPending?.length ?? 0),
    malformed: events.parseErrorCount,
    duplicates: events.duplicateCount,
    unknown: events.unknownEventCount ?? ((events.unknownConfirmed?.length ?? 0) + (events.unknownPending?.length ?? 0)),
    otherRun: events.foreignRunCount ?? 0,
    outOfOrder: events.outOfOrderCount,
  };
}

export interface ScopedEvent { readonly seq: number; readonly raw: Readonly<Record<string, unknown>>; readonly rawLine: string }

function record(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Readonly<Record<string, unknown>> : null;
}
function text(raw: Readonly<Record<string, unknown>>, key: string): string | null {
  const value = raw[key];
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
}
function scalar(raw: Readonly<Record<string, unknown>>, key: string): string | null {
  const value = raw[key];
  if (typeof value === "string") return value.trim().length > 0 ? value.trim() : null;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "boolean") return value ? "是" : "否";
  return null;
}
function list(raw: Readonly<Record<string, unknown>>, key: string): readonly unknown[] | null {
  return Array.isArray(raw[key]) ? raw[key] as readonly unknown[] : null;
}
function parts(...values: Array<string | null | false | undefined>): string {
  return values.filter((value): value is string => typeof value === "string" && value.length > 0).join(" · ");
}
function arrow(raw: Readonly<Record<string, unknown>>, from: string, to: string): string | null {
  const a = scalar(raw, from), b = scalar(raw, to);
  return a !== null || b !== null ? `${a ?? "—"} → ${b ?? "—"}` : null;
}

/** Human summary uses only published payload fields; it never maps an event to workflow state. */
export function summarizeEvent(event: string, raw: Readonly<Record<string, unknown>>): string {
  const n = (key: string): string | null => list(raw, key) === null ? null : `${(list(raw, key) as readonly unknown[]).length} 项`;
  switch (event) {
    case "run_started": return parts(scalar(raw, "max_concurrency") && `最大并发 ${scalar(raw, "max_concurrency")}`, text(raw, "project_path"));
    case "template_frozen": return parts(scalar(raw, "node_count") && `${scalar(raw, "node_count")} 个节点`, scalar(raw, "edge_count") && `${scalar(raw, "edge_count")} 条边`, scalar(raw, "template_frozen_at") && `冻结于 ${scalar(raw, "template_frozen_at")}`);
    case "task_created": return parts(text(raw, "phase"), text(raw, "kind"), text(raw, "playbook"));
    case "ticket_selected": return parts(text(raw, "ticket"), text(raw, "kind"), text(raw, "role"), text(raw, "reason"));
    case "ticket_dispatched": return parts(scalar(raw, "attempt") && `尝试 #${scalar(raw, "attempt")}`, text(raw, "ticket"), text(raw, "executor"), scalar(raw, "pid") && `PID ${scalar(raw, "pid")}`);
    case "ticket_finished": return parts(text(raw, "status"), scalar(raw, "attempt") && `尝试 #${scalar(raw, "attempt")}`, scalar(raw, "exit_code") && `退出码 ${scalar(raw, "exit_code")}`, scalar(raw, "duration_ms") && `${scalar(raw, "duration_ms")} ms`, text(raw, "error"));
    case "outcome_derived": return parts(text(raw, "outcome"), text(raw, "reason"));
    case "retry_scheduled": return parts(scalar(raw, "attempt") && `下次尝试 #${scalar(raw, "attempt")}`, scalar(raw, "retry_limit") && `上限 ${scalar(raw, "retry_limit")}`, text(raw, "reason"));
    case "quarantine_created": return parts(text(raw, "outcome"), scalar(raw, "attempt") && `尝试 #${scalar(raw, "attempt")}`, text(raw, "quarantine_path"));
    case "adjudication_received": return parts(text(raw, "decision"), text(raw, "reason"));
    case "human_accept": return parts(text(raw, "reason"), text(raw, "commit") && `提交 ${text(raw, "commit")}`);
    case "merge_completed": return parts(text(raw, "commit"), n("files_modified") && `修改 ${n("files_modified")}`);
    case "changelog_appended": return parts(scalar(raw, "changelog_seq") && `记录 #${scalar(raw, "changelog_seq")}`, text(raw, "status"), text(raw, "commit"));
    case "task_graph_sealed": return parts(scalar(raw, "task_count") && `${scalar(raw, "task_count")} 个任务`, scalar(raw, "coding_task_count") && `编码 ${scalar(raw, "coding_task_count")}`, scalar(raw, "test_code_task_count") && `测试 ${scalar(raw, "test_code_task_count")}`);
    case "run_status_changed": return parts(arrow(raw, "from", "to"), text(raw, "reason"), scalar(raw, "needs_human_count") && `待人工 ${scalar(raw, "needs_human_count")}`);
    case "config_error": return parts(text(raw, "phase"), text(raw, "code"), text(raw, "message"));
    case "startup_reconciled": return parts(n("interrupted_tickets") && `中断票 ${n("interrupted_tickets")}`, n("cleaned_worktrees") && `清理工作树 ${n("cleaned_worktrees")}`, n("orphan_pids") && `孤儿进程 ${n("orphan_pids")}`);
    case "run_completed": return parts(scalar(raw, "task_count") && `${scalar(raw, "task_count")} 个任务`, scalar(raw, "sealed") && `已封存`, text(raw, "changelog_path"));
    case "run_failed": return parts(text(raw, "phase"), text(raw, "reason"));
    case "doc_status_changed": return parts(text(raw, "doc_id"), text(raw, "artifact"), arrow(raw, "from", "to"));
    case "goal_snapshot_frozen": return parts(text(raw, "goal_id"), scalar(raw, "version") && `版本 ${scalar(raw, "version")}`, text(raw, "path"));
    case "evaluation_round_started": return parts(text(raw, "evaluation_id"), scalar(raw, "round_no") && `第 ${scalar(raw, "round_no")} 轮`, text(raw, "proposal_revision_id"));
    case "evaluation_review_completed": return parts(text(raw, "evaluation_id"), text(raw, "seat"), scalar(raw, "round_no") && `第 ${scalar(raw, "round_no")} 轮`, text(raw, "review_id"));
    case "evaluation_decision_recorded": return parts(text(raw, "outcome"), text(raw, "evaluation_id"), text(raw, "rule_id"), n("reason_codes") && `${n("reason_codes")}原因`);
    case "evaluation_author_revised": return parts(text(raw, "evaluation_id"), text(raw, "proposal_revision_id"), scalar(raw, "round_no") && `第 ${scalar(raw, "round_no")} 轮`);
    case "evaluation_acceptance_recorded": return parts(text(raw, "acceptance_kind"), text(raw, "acceptance_id"), text(raw, "evaluation_id"));
    case "evaluation_human_decision_recorded": return parts(text(raw, "decision"), text(raw, "reason"), text(raw, "human_decision_id"));
    case "evaluation_terminated": return parts(text(raw, "evaluation_id"), text(raw, "reason"));
    default: return "事件不在已发布词表中，保留原始内容";
  }
}

const TASK_ATTRIBUTED_EVENTS: ReadonlySet<string> = new Set([
  "task_created", "ticket_selected", "ticket_dispatched", "ticket_finished", "outcome_derived", "retry_scheduled",
  "quarantine_created", "adjudication_received", "human_accept", "merge_completed", "changelog_appended",
  "config_error", "run_failed",
]);
const TICKET_ATTRIBUTED_EVENTS: ReadonlySet<string> = new Set([
  "ticket_selected", "ticket_dispatched", "ticket_finished", "outcome_derived", "human_accept", "merge_completed",
  "changelog_appended", "config_error", "run_failed",
]);

function timestampOf(raw: Readonly<Record<string, unknown>>): string | null {
  const value = text(raw, "ts");
  return value !== null && !Number.isNaN(Date.parse(value)) ? value : null;
}

export function buildTimelineItem(event: RunEvent | ScopedEvent, unknown: boolean): TimelineItem {
  const raw = event.raw;
  const name = typeof raw.event === "string" ? raw.event : "";
  // Attribution comes only from fields published for that event, never a lookalike on another schema.
  const taskId = !unknown && TASK_ATTRIBUTED_EVENTS.has(name) ? text(raw, "task_id") : null;
  const ticketId = !unknown && TICKET_ATTRIBUTED_EVENTS.has(name) ? text(raw, "ticket") : null;
  return {
    seq: event.seq, event: name, unknown, label: unknown ? "未识别事件类型" : (EVENT_LABELS[name] ?? "未识别事件类型"),
    summary: unknown ? `未识别事件类型「${name}」 · 保留原文，不猜测状态` : (summarizeEvent(name, raw) || "已确认事件"),
    timestamp: timestampOf(raw), runId: text(raw, "run_id"), taskId, ticketId, raw, rawLine: event.rawLine,
  };
}

export interface TimelineFilters {
  readonly task: string;
  readonly ticket: string;
  readonly event: string;
  readonly keyword: string;
}
export const EMPTY_FILTERS: TimelineFilters = Object.freeze({ task: "", ticket: "", event: "", keyword: "" });

export function hasActiveFilters(filters: TimelineFilters): boolean {
  return Boolean(filters.task || filters.ticket || filters.event || filters.keyword);
}

export function filterTimeline(items: readonly TimelineItem[], filters: TimelineFilters): readonly TimelineItem[] {
  const keyword = filters.keyword.trim().toLocaleLowerCase();
  return items.filter((item) => {
    if (filters.task && item.taskId !== filters.task) return false;
    if (filters.ticket && item.ticketId !== filters.ticket) return false;
    if (filters.event && item.event !== filters.event) return false;
    if (!keyword) return true;
    const haystack = [item.label, item.summary, item.event, String(item.seq), item.taskId ?? "", item.ticketId ?? "", item.rawLine].join("\n").toLocaleLowerCase();
    return haystack.includes(keyword);
  });
}

export type TimelineFocus =
  | { readonly kind: "event"; readonly seq: number }
  | { readonly kind: "task"; readonly id: string }
  | { readonly kind: "ticket"; readonly id: string }
  | { readonly kind: "log"; readonly ticketId: string; readonly file: string | null };

export interface EvidenceQuery {
  readonly filters: TimelineFilters;
  readonly focus: TimelineFocus | null;
  readonly file: string | null;
  readonly directory: string | null;
}

function positiveInteger(value: string | null): number | null {
  if (value === null || !/^[1-9]\d{0,12}$/.test(value)) return null;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

/** Parses only the evidence-owned parameters; unrelated host parameters survive writes. */
export function parseEvidenceQuery(search: string): EvidenceQuery {
  const query = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const kind = query.get("focusKind"), id = query.get("focusId");
  let focus: TimelineFocus | null = null;
  if (kind === "event") {
    const seq = positiveInteger(id);
    if (seq !== null) focus = { kind: "event", seq };
  } else if ((kind === "task" || kind === "ticket" || kind === "log") && id && id.trim().length > 0) {
    focus = kind === "log" ? { kind: "log", ticketId: id.trim(), file: query.get("focusFile") } : { kind, id: id.trim() };
  }
  const file = query.get("file");
  return {
    filters: { task: query.get("task") ?? "", ticket: query.get("ticket") ?? "", event: query.get("type") ?? "", keyword: query.get("q") ?? "" },
    focus,
    file: file !== null && isEvidencePath(file) ? file : null,
    directory: isEvidenceDirectory(query.get("dir") ?? "") ? query.get("dir") : null,
  };
}

const EVIDENCE_KEYS = ["task", "ticket", "type", "q", "focusKind", "focusId", "focusFile", "file", "dir"] as const;

export interface EvidenceQueryPatch {
  readonly filters?: TimelineFilters;
  readonly focus?: TimelineFocus | null;
  readonly file?: string | null;
  readonly clearFile?: boolean;
  readonly directory?: string | null;
}

/** Updates the address without reloading; other contributions' parameters stay intact. */
export function evidenceSearch(current: string, patch: EvidenceQueryPatch): string {
  const query = new URLSearchParams(current.startsWith("?") ? current.slice(1) : current);
  for (const key of EVIDENCE_KEYS) query.delete(key);
  const filters = patch.filters ?? parseEvidenceQuery(current).filters;
  if (filters.task) query.set("task", filters.task);
  if (filters.ticket) query.set("ticket", filters.ticket);
  if (filters.event) query.set("type", filters.event);
  if (filters.keyword.trim()) query.set("q", filters.keyword.trim());
  const focus = patch.focus === undefined ? parseEvidenceQuery(current).focus : patch.focus;
  if (focus) {
    query.set("focusKind", focus.kind);
    query.set("focusId", focus.kind === "event" ? String(focus.seq) : focus.kind === "log" ? focus.ticketId : focus.id);
    if (focus.kind === "log" && focus.file) query.set("focusFile", focus.file);
  }
  const file = patch.clearFile ? null : patch.file === undefined ? parseEvidenceQuery(current).file : patch.file;
  if (file && isEvidencePath(file)) query.set("file", file);
  const directory = patch.directory === undefined ? parseEvidenceQuery(current).directory : patch.directory;
  if (directory && isEvidenceDirectory(directory)) query.set("dir", directory);
  const serialized = query.toString();
  return serialized ? `?${serialized}` : "";
}

export type EvidenceCategory = "artifacts" | "logs" | "quarantine" | "rejected" | "targets" | "evaluations" | "manifest";
export interface EvidenceCategoryInfo { readonly id: EvidenceCategory; readonly title: string; readonly root: string | null; readonly note: string }
export const EVIDENCE_CATEGORIES: readonly EvidenceCategoryInfo[] = Object.freeze([
  { id: "artifacts", title: "产物文档", root: "artifacts", note: "规格列出的构建产物与评审文档；doc_status 按原文徽章显示。" },
  { id: "logs", title: "执行日志", root: "logs", note: "按工单归档的 result.json 与文本日志。" },
  { id: "quarantine", title: "隔离区", root: "quarantine", note: "只列文件名；隔离内容不提供读取。" },
  { id: "rejected", title: "被拒命令", root: "control/rejected", note: "命令包与随附的拒绝原因，原文只读。" },
  { id: "targets", title: "目标与方案", root: "targets", note: "冻结目标快照与作者修订快照。" },
  { id: "evaluations", title: "评价材料", root: "evaluations", note: "仅提供文件入口；评价轮次语义由评价中心展示。" },
  { id: "manifest", title: "运行清单", root: null, note: "manifest.json 的只读角色、版本与评价配置。" },
]);

/** Client guard mirrors the evidence subset; the app service repeats its own check. */
export function isEvidencePath(value: string): boolean {
  if (value === "manifest.json") return true;
  if (!isAllowedRunDataPath(value) || value.includes("\\") || value.includes("\0")) return false;
  return EVIDENCE_CATEGORIES.some((category) => category.root !== null && (value === category.root || value.startsWith(`${category.root}/`)));
}

export function isEvidenceDirectory(value: string): boolean {
  const part = (index: number): string => value.split("/")[index] ?? "";
  const segments = value.split("/");
  const simple = /^[A-Za-z][A-Za-z0-9._-]*$/.test(part(1));
  return ["artifacts", "logs", "quarantine", "control/rejected", "targets", "evaluations"].includes(value)
    || value === "artifacts/review"
    || (segments.length === 2 && ["logs", "quarantine", "evaluations"].includes(part(0)) && simple)
    || (segments.length === 3 && part(0) === "evaluations" && simple && (part(2) === "reviews" || part(2) === "human-decisions"));
}

export function categoryForPath(path: string): EvidenceCategory {
  return EVIDENCE_CATEGORIES.find((category) => category.root !== null && (path === category.root || path.startsWith(`${category.root}/`)))?.id ?? "manifest";
}

export function joinEvidencePath(parent: string, child: string): string | null {
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(child) || child === "." || child === "..") return null;
  const combined = parent === "" ? child : `${parent}/${child}`;
  return isEvidencePath(combined) ? combined : null;
}

export function isQuarantineFileName(path: string): boolean {
  const segments = path.split("/");
  return segments[0] === "quarantine" && segments.length === 3 && segments.every((part) => part.length > 0);
}

export interface DocStatusBadge { readonly tone: "draft" | "approved" | "frozen" | "missing" | "unknown"; readonly label: string }
export function readDocStatus(content: string): DocStatusBadge {
  const lines = content.replace(/^\uFEFF/, "").split(/\r?\n/);
  if (lines[0]?.trim() !== "---") return { tone: "missing", label: "doc:未声明" };
  const end = lines.findIndex((line, index) => index > 0 && line.trim() === "---");
  if (end < 0) return { tone: "missing", label: "doc:未声明" };
  const entry = lines.slice(1, end).map((line) => /^\s*doc_status\s*:\s*(.*?)\s*$/.exec(line)).find(Boolean);
  const value = entry?.[1]?.replace(/^["']|["']$/g, "");
  if (!value) return { tone: "missing", label: "doc:未声明" };
  return value === "draft" || value === "approved" || value === "frozen" ? { tone: value, label: `doc:${value}` } : { tone: "unknown", label: "doc:未知状态" };
}

export interface ParsedPageEvent { readonly seq: number; readonly event: string; readonly raw: Readonly<Record<string, unknown>>; readonly rawLine: string }
/** Page content is data only: malformed fragments are ignored, never executed or treated as state. */
export function parsePageLines(text: string): readonly ParsedPageEvent[] {
  const result: ParsedPageEvent[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    if (lineIsBlank(rawLine)) continue;
    try {
      const raw: unknown = JSON.parse(rawLine);
      const obj = record(raw);
      if (!obj || typeof obj.seq !== "number" || !Number.isSafeInteger(obj.seq) || obj.seq <= 0 || typeof obj.event !== "string") continue;
      result.push({ seq: obj.seq, event: obj.event, raw: obj, rawLine });
    } catch { /* malformed event lines are counted by RunStore, not guessed here */ }
  }
  return result;
}
function lineIsBlank(line: string): boolean { return line.trim().length === 0; }

export function mergePageEvents(older: readonly ParsedPageEvent[], incoming: readonly ParsedPageEvent[]): readonly ParsedPageEvent[] {
  const bySeq = new Map<number, ParsedPageEvent>();
  for (const event of [...older, ...incoming]) bySeq.set(event.seq, event);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

/** Aligns page candidates with RunStore's authoritative confirmed/unknownConfirmed sets. */
export function confirmedFromPages(
  pages: readonly ParsedPageEvent[],
  confirmed: readonly RunEvent[],
  confirmedUnknown: readonly RunEvent[],
): readonly TimelineItem[] {
  const allowed = new Map<number, { raw: Readonly<Record<string, unknown>>; rawLine: string; unknown: boolean }>();
  for (const event of confirmed) allowed.set(event.seq, { raw: event.raw, rawLine: event.rawLine, unknown: false });
  for (const event of confirmedUnknown) allowed.set(event.seq, { raw: event.raw, rawLine: event.rawLine, unknown: true });
  const seen = new Set<number>();
  return pages.flatMap((page) => {
    // A duplicated seq in the file is counted by RunStore; the timeline keeps its first row.
    if (seen.has(page.seq)) return [];
    seen.add(page.seq);
    const authoritative = allowed.get(page.seq);
    if (!authoritative) return [];
    return [buildTimelineItem({ seq: page.seq, ...authoritative }, authoritative.unknown)];
  }).sort((a, b) => a.seq - b.seq);
}

/** Fallback for ports without the bounded page extension; this is still the RunStore ledger, never a fixture. */
export function timelineItemsFromSnapshot(
  confirmed: readonly RunEvent[],
  confirmedUnknown: readonly RunEvent[],
): readonly TimelineItem[] {
  return [
    ...confirmed.map((event) => buildTimelineItem(event, false)),
    ...confirmedUnknown.map((event) => buildTimelineItem(event, true)),
  ].sort((a, b) => a.seq - b.seq);
}
