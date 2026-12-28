/** Read-only projections for human history. Local receipts and rejected originals are never formal proof. */
import type { LocalReceipt, LocalReceiptLedger } from "../../../../shared/local-receipts.ts";
import type { RunDataPort } from "../../core/run/index.ts";
import type { RunEvent } from "../../core/run/events.ts";
import { loadEvaluationLedger, type EvaluationLedger, type JsonObject, type Resource } from "../evaluation/index.ts";

export type HistoryAuthority =
  | "local_non_authoritative"
  | "orchestrator_rejection"
  | "formal_automatic"
  | "formal_human"
  | "formal_acceptance"
  | "formal_event";

export interface HistoryField { readonly label: string; readonly value: string; }
export interface HistoryEntry {
  readonly id: string;
  readonly authority: HistoryAuthority;
  readonly sourceLabel: string;
  readonly title: string;
  readonly status: string;
  readonly time: string | null;
  readonly fields: readonly HistoryField[];
  readonly raw: string;
  readonly commandKeys: readonly string[];
  readonly relation: string | null;
  readonly order: number;
}

export interface RejectedReason {
  readonly state: "valid" | "missing" | "malformed" | "unreadable";
  readonly code: string | null;
  readonly message: string | null;
  readonly at: string | null;
  readonly raw: string | null;
  readonly detail: string | null;
}
export interface RejectedEntry {
  readonly key: string;
  readonly path: string;
  readonly command: JsonObject | null;
  readonly commandRaw: string | null;
  readonly commandError: string | null;
  readonly reason: RejectedReason;
  readonly actionKey: string | null;
  readonly association: string;
}
export type RejectedLedger =
  | { readonly state: "ok"; readonly entries: readonly RejectedEntry[] }
  | { readonly state: "error"; readonly message: string };

export interface HistoryCollections {
  readonly local: readonly LocalReceipt[] | null;
  readonly localReadable: boolean;
  readonly localDropped: number;
  readonly localMessage: string | null;
  readonly rejections: readonly RejectedEntry[];
  readonly formal: readonly HistoryEntry[];
  readonly issues: readonly string[];
}

export interface ManualHistory {
  readonly formal: readonly HistoryEntry[];
  readonly rejections: readonly RejectedEntry[];
  readonly local: readonly HistoryEntry[];
  readonly timeline: readonly HistoryEntry[];
  readonly issues: readonly string[];
  readonly localReadable: boolean;
  readonly localDropped: number;
  readonly localMessage: string | null;
}

const isRecord = (value: unknown): value is JsonObject => typeof value === "object" && value !== null && !Array.isArray(value);
const str = (value: unknown): string | null => typeof value === "string" && value.length > 0 ? value : null;
const compact = (value: unknown): string => value === undefined ? "—" : typeof value === "string" ? value || "—" : JSON.stringify(value, null, 2);
const pretty = (value: unknown): string => { try { return JSON.stringify(value, null, 2); } catch { return String(value); } };
const fields = (record: JsonObject, labels: readonly [string, string][]): HistoryField[] =>
  labels.filter(([key]) => record[key] !== undefined).map(([key, label]) => ({ label, value: compact(record[key]) }));
const timeOf = (record: JsonObject, candidates: readonly string[]): string | null => {
  for (const key of candidates) { const value = str(record[key]); if (value !== null) return value; }
  return null;
};
const validTime = (value: string | null): number | null => {
  if (value === null) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
};
const COMMIT_KEYS = ["command_file", "action_key", "idempotency_key"] as const;

function commandKeys(record: JsonObject): string[] {
  const keys = new Set<string>();
  for (const name of COMMIT_KEYS) {
    const value = str(record[name]);
    if (value !== null) keys.add(value.replace(/\.json$/i, "").toLowerCase());
  }
  return [...keys];
}

export const EVENT_LABELS: Readonly<Record<string, string>> = Object.freeze({
  evaluation_round_started: "评价轮次开始",
  evaluation_review_completed: "评价评审完成",
  evaluation_decision_recorded: "自动评价结论记录",
  evaluation_author_revised: "作者修订",
  evaluation_acceptance_recorded: "接受记录",
  evaluation_human_decision_recorded: "人工决定记录",
  evaluation_terminated: "评价终止",
  adjudication_received: "裁决已收到",
  human_accept: "人工接受",
});
export const FORMAL_EVENT_NAMES = Object.freeze(Object.keys(EVENT_LABELS));

function formalEvent(event: RunEvent): HistoryEntry | null {
  const raw = event.raw;
  const name = str(raw.event);
  if (name === null || !(name in EVENT_LABELS)) return null;
  const record = isRecord(raw.payload) ? raw.payload : raw;
  const keys = commandKeys(raw).concat(commandKeys(record));
  return {
    id: `event-${event.seq}`, authority: "formal_event", sourceLabel: "正式事件", title: `正式事件 · ${EVENT_LABELS[name] ?? name}`,
    status: name, time: str(raw.ts) ?? timeOf(record, ["created_at", "recorded_at"]),
    fields: fields(raw, [["seq", "事件序号"], ["event", "事件类型"], ["evaluation_id", "评价"], ["round_no", "轮次"], ["decision_id", "自动决定"], ["human_decision_id", "人工决定"], ["acceptance_id", "接受记录"], ["outcome", "结论"], ["decision", "决定"], ["reason", "原因"], ["reason_codes", "原因码"], ["rule_id", "规则"], ["task_id", "任务项"], ["proposal_revision_id", "修订"]]),
    raw: pretty(raw), commandKeys: [...new Set(keys)], relation: null, order: 10_000 + event.seq,
  };
}

/** Project only reviewable orchestrator records and append-only formal events, keeping superseded rounds. */
export function projectFormal(ledger: EvaluationLedger, events: readonly RunEvent[]): { entries: HistoryEntry[]; issues: string[] } {
  const entries: HistoryEntry[] = [];
  const issues: string[] = [...ledger.notices];
  const automatic = new Set<string>();
  const humans = new Set<string>();
  const acceptances = new Set<string>();
  const bad = (resource: Resource<unknown>, what: string): void => {
    if (resource.state === "error") issues.push(`${what}（${resource.path}）：${resource.error.kind === "missing" ? "缺失" : `不可读 · ${resource.error.reason}`}`);
  };
  if (ledger.state.state === "error") bad(ledger.state, "评价总账");
  ledger.evaluations.forEach((bundle, index) => {
    const base = index * 100;
    if (bundle.decision.state === "ok") {
      const rec = bundle.decision.data;
      const id = str(rec.decision_id) ?? `formal-decision-${bundle.id}-${index}`;
      automatic.add(id);
      entries.push({
        id: `decision:${id}`, authority: "formal_automatic", sourceLabel: "正式记录 · 自动评价", title: `自动评价结论 · ${compact(rec.outcome)}`,
        status: compact(rec.outcome), time: timeOf(rec, ["recorded_at", "created_at", "decided_at"]),
        fields: [{ label: "评价", value: bundle.id }, ...fields(rec, [["decision_id", "自动决定 ID"], ["round_no", "轮次"], ["outcome", "结论"], ["rule_id", "规则"], ["reason_codes", "原因码"], ["next_action", "下一步"], ["target", "目标"], ["open_blocking_finding_ids", "未关闭阻断项"], ["budget", "修订预算"]])],
        raw: pretty(rec), commandKeys: commandKeys(rec), relation: null, order: base + 10,
      });
    } else if (bundle.decision.error.kind !== "missing") bad(bundle.decision, `${bundle.id} 自动决定`);
    bundle.humanDecisions.forEach((item, humanIndex) => {
      if (item.record.state !== "ok") { bad(item.record, `${bundle.id} 人工决定 ${item.id}`); return; }
      const rec = item.record.data;
      const id = str(rec.human_decision_id) ?? item.id;
      humans.add(item.id); humans.add(id);
      const report = item.report.state === "ok" ? "报告已读取" : item.report.error.kind === "missing" ? "报告缺失" : `报告不可读：${item.report.error.reason}`;
      if (item.report.state === "error" && item.report.error.kind !== "missing") issues.push(`${bundle.id} 人工决定 ${id} 报告不可读`);
      entries.push({
        id: `human:${id}`, authority: "formal_human", sourceLabel: "正式记录 · 人工决定", title: `人工决定 · ${compact(rec.decision)}`,
        status: compact(rec.decision), time: timeOf(rec, ["created_at", "recorded_at", "decided_at"]),
        fields: [{ label: "评价", value: str(rec.evaluation_id) ?? bundle.id }, ...fields(rec, [["human_decision_id", "人工决定 ID"], ["round_no", "轮次"], ["decision", "决定"], ["reason", "理由"], ["required_changes", "要求修改"], ["conditions", "条件"], ["waivers", "豁免"], ["risks", "风险"], ["risk", "风险"], ["extra_revisions", "追加修订"], ["automation_decision_id", "对应自动结论"], ["command_file", "命令原件"], ["proposal_revision_id", "提案修订"]]), { label: "人工报告", value: report }],
        raw: pretty(rec), commandKeys: commandKeys(rec), relation: null, order: base + 20 + humanIndex,
      });
    });
  });
  ledger.acceptances.forEach((bundle, index) => {
    if (bundle.record.state !== "ok") { bad(bundle.record, `接受记录 ${bundle.id}`); return; }
    const rec = bundle.record.data;
    const id = str(rec.acceptance_id) ?? bundle.id;
    acceptances.add(bundle.id); acceptances.add(id);
    entries.push({
      id: `acceptance:${id}`, authority: "formal_acceptance", sourceLabel: "正式记录 · 接受", title: `接受记录 · ${compact(rec.acceptance_kind)}`,
      status: compact(rec.acceptance_kind), time: timeOf(rec, ["accepted_at", "created_at", "recorded_at"]),
      fields: [{ label: "接受记录", value: id }, ...fields(rec, [["acceptance_kind", "类型"], ["evaluation_id", "评价"], ["decision_id", "自动结论"], ["human_decision_id", "人工决定"], ["conditions", "条件"], ["waived_blocking_findings", "豁免的阻断项"], ["advisory_findings", "建议项"], ["command_file", "命令原件"]])],
      raw: pretty(rec), commandKeys: commandKeys(rec), relation: null, order: 50_000 + index,
    });
  });
  for (const event of events) {
    const name = str(event.raw.event);
    if (name === "evaluation_decision_recorded" && str(event.raw.decision_id) !== null && automatic.has(str(event.raw.decision_id)!)) continue;
    if (name === "evaluation_human_decision_recorded" && str(event.raw.human_decision_id) !== null && humans.has(str(event.raw.human_decision_id)!)) continue;
    if (name === "evaluation_acceptance_recorded" && str(event.raw.acceptance_id) !== null && acceptances.has(str(event.raw.acceptance_id)!)) continue;
    const entry = formalEvent(event);
    if (entry !== null) entries.push(entry);
  }
  entries.sort((a, b) => {
    const ta = validTime(a.time); const tb = validTime(b.time);
    if (ta !== null && tb !== null && ta !== tb) return ta - tb;
    if (ta !== null && tb === null) return -1;
    if (ta === null && tb !== null) return 1;
    return a.order - b.order;
  });
  return { entries, issues: [...new Set(issues)] };
}

function receiptActionLabel(type: string): string {
  return ({ pause: "暂停", resume: "继续", "rerun-ticket": "重跑任务项", adjudicate: "人工裁决", "evaluation-decision": "评价人工决定", unknown: "未知操作" } as Record<string, string>)[type] ?? type;
}
export function receiptOutcomeLabel(outcome: LocalReceipt["outcome"]): string {
  return ({ submitted: "已提交，待编排器处理", processed: "已处理", duplicate_pending: "重复幂等键，待处理中", rejected_by_service: "服务拒绝", sealed: "已封存，拒绝操作", failed: "提交失败", network_failure: "网络结果未知，不代表已生效" } as Record<string, string>)[outcome] ?? outcome;
}

export function projectLocal(ledger: LocalReceiptLedger | null, formal: readonly HistoryEntry[], rejected: readonly RejectedEntry[]): HistoryEntry[] {
  if (ledger === null) return [];
  const byKey = new Map<string, HistoryEntry[]>();
  for (const entry of formal) for (const key of entry.commandKeys) byKey.set(key, [...(byKey.get(key) ?? []), entry]);
  return ledger.receipts.map((receipt, index) => {
    const key = receipt.actionKey;
    const matches = key === null ? [] : byKey.get(key.toLowerCase()) ?? [];
    const rejectedMatch = key !== null && rejected.some((item) => item.key.toLowerCase() === key.toLowerCase());
    const relation = key === null ? "待核对：本机回执未带幂等键，不能认定对应哪份正式记录。"
      : matches.length > 0 ? `已按幂等键关联正式记录：${matches.map((item) => item.title).join("；")}。关联不改写正式结论。`
      : rejectedMatch ? "待核对：同幂等键有编排器拒绝原件，没有正式生效记录；以拒绝原因和正式记录为准。"
      : "待核对：正式记录中尚无同一幂等键的确认；本机回执仅是本机观察，不能证明命令生效。";
    const action = receipt.action;
    return {
      id: `local:${receipt.id}`, authority: "local_non_authoritative", sourceLabel: "仅本机 · 非权威", title: `${receiptActionLabel(action.type)} · 本机操作回执`,
      status: receiptOutcomeLabel(receipt.outcome), time: receipt.recordedAt,
      fields: [
        { label: "本机结果", value: `${receipt.outcome} · ${receiptOutcomeLabel(receipt.outcome)}` },
        ...fields({ actionKey: receipt.actionKey, httpStatus: receipt.httpStatus, code: receipt.code, message: receipt.message, taskId: action.taskId, evaluationId: action.evaluationId, decision: action.decision, killRunning: action.killRunning, reason: action.reason, requiredChanges: action.requiredChanges }, [["actionKey", "幂等键"], ["httpStatus", "HTTP 状态"], ["code", "代码"], ["message", "服务消息"], ["taskId", "任务项"], ["evaluationId", "评价"], ["decision", "决定"], ["killRunning", "同时终止运行"], ["reason", "理由"], ["requiredChanges", "要求修改"]]),
      ],
      raw: pretty(receipt), commandKeys: key === null ? [] : [key.toLowerCase()], relation, order: 20_000 + index,
    };
  });
}

/** Build a timeline with local rows attached, not folded into, the authoritative formal sequence. */
export function buildManualHistory(collections: HistoryCollections): ManualHistory {
  const local = projectLocal(collections.local === null ? null : {
    runId: "", source: "local_non_authoritative", readable: collections.localReadable, receipts: collections.local, droppedCount: collections.localDropped,
    limits: { perRun: 200, total: 2000 }, message: null,
  }, collections.formal, collections.rejections);
  const timeline = [...local, ...collections.formal]
    .map((entry, position) => ({ entry, position }))
    .sort((left, right) => {
      const lt = validTime(left.entry.time);
      const rt = validTime(right.entry.time);
      if (lt !== null && rt !== null) return lt - rt || left.position - right.position;
      if (lt !== null) return -1;
      if (rt !== null) return 1;
      return left.position - right.position;
    })
    .map(({ entry }) => entry);
  return {
    formal: collections.formal, rejections: collections.rejections, local, timeline,
    issues: collections.issues, localReadable: collections.localReadable, localDropped: collections.localDropped, localMessage: collections.localMessage,
  };
}

const rejectedName = (name: string): boolean => !name.endsWith(".reason.json") && name.endsWith(".json") && !name.includes("/") && !name.includes("\\") && name.length > 5;

/** Read rejected command originals and their sidecars. Only the whitelisted read-only RunDataPort is used. */
export async function loadRejectedLedger(port: RunDataPort, runId: string, signal?: AbortSignal): Promise<RejectedLedger> {
  const base = "control/rejected";
  const listed = await port.listDirectory(runId, base, { signal });
  if (!listed.ok) return listed.error.kind === "missing" ? { state: "ok", entries: [] } : { state: "error", message: `被拒命令暂不可读：${listed.error.message}` };
  const files = listed.data.entries.filter((entry) => entry.type === "file" && rejectedName(entry.name)).map((entry) => entry.name).sort();
  const entries: RejectedEntry[] = [];
  for (const name of files) {
    const key = name.slice(0, -5);
    const commandPath = `${base}/${name}`;
    const reasonPath = `${base}/${key}.reason.json`;
    const [commandResult, reasonResult] = await Promise.all([
      port.readText(runId, commandPath, { signal }), port.readText(runId, reasonPath, { signal }),
    ]);
    let commandRaw: string | null = null; let command: JsonObject | null = null; let commandError: string | null = null;
    if (commandResult.ok) {
      commandRaw = commandResult.data;
      try { const parsed: unknown = JSON.parse(commandResult.data); if (isRecord(parsed)) command = parsed; else commandError = "命令原件不是 JSON 对象"; }
      catch { commandError = "命令原件不是有效 JSON，已原样保留"; }
    } else commandError = commandResult.error.kind === "missing" ? "命令原件尚未出现" : `命令原件不可读：${commandResult.error.message}`;
    let reason: RejectedReason;
    if (!reasonResult.ok) {
      reason = reasonResult.error.kind === "missing"
        ? { state: "missing", code: null, message: null, at: null, raw: null, detail: "rejected (no reason)" }
        : { state: "unreadable", code: null, message: null, at: null, raw: null, detail: `拒绝原因不可读：${reasonResult.error.message}` };
    } else {
      const raw = reasonResult.data;
      let parsed: unknown; let parse = true;
      try { parsed = JSON.parse(raw); } catch { parse = false; }
      if (parse && isRecord(parsed) && (str(parsed.code) !== null || str(parsed.message) !== null)) {
        reason = { state: "valid", code: str(parsed.code), message: str(parsed.message), at: str(parsed.at), raw, detail: null };
      } else reason = { state: "malformed", code: null, message: null, at: null, raw, detail: "拒绝原因格式损坏，以下为原始文本" };
    }
    // The queued filename is the idempotency key. Only use it as a relation
    // clue when the original is a readable command object; malformed originals
    // stay unpaired because their key cannot be established reliably.
    const actionKey = str(command?.action_key) ?? str(command?.idempotency_key)
      ?? (command !== null && (str(command.type) !== null || str(command.kind) !== null) ? key : null);
    entries.push({
      key, path: commandPath, command, commandRaw, commandError, reason, actionKey,
      association: "被拒原件与原因由编排器写入；不代表操作生效，也不替代正式决定或接受记录。",
    });
  }
  return { state: "ok", entries };
}

export interface HistorySnapshot {
  readonly ledger: EvaluationLedger;
  readonly rejections: RejectedLedger;
  readonly receipts: { readonly ok: true; readonly ledger: LocalReceiptLedger } | { readonly ok: false; readonly message: string };
  readonly events: readonly RunEvent[];
}

/** Load all read-only sources independently so one damaged source never hides the rest. */
export async function loadHistorySnapshot(port: RunDataPort, receiptsPort: { read(runId: string, options?: { signal?: AbortSignal }): Promise<LocalReceiptLedger> }, runId: string, events: readonly RunEvent[], signal?: AbortSignal): Promise<HistorySnapshot> {
  const [ledger, rejections, receipts] = await Promise.all([
    loadEvaluationLedger(port, runId, signal), loadRejectedLedger(port, runId, signal),
    receiptsPort.read(runId, { signal }).then((value) => ({ ok: true as const, ledger: value })).catch((error: unknown) => ({ ok: false as const, message: error instanceof Error ? error.message : String(error) })),
  ]);
  return { ledger, rejections, receipts, events };
}

export function materializeHistory(snapshot: HistorySnapshot): ManualHistory {
  const formal = projectFormal(snapshot.ledger, snapshot.events);
  const rejections = snapshot.rejections.state === "ok" ? snapshot.rejections.entries : [];
  const issues = [...formal.issues];
  if (snapshot.rejections.state === "error") issues.push(snapshot.rejections.message);
  if (!snapshot.receipts.ok) issues.push(`仅本机回执暂不可读：${snapshot.receipts.message}`);
  const localLedger = snapshot.receipts.ok ? snapshot.receipts.ledger : null;
  return buildManualHistory({ local: localLedger?.receipts ?? null, localReadable: localLedger?.readable ?? false, localDropped: localLedger?.droppedCount ?? 0, localMessage: localLedger?.message ?? null, rejections, formal: formal.entries, issues });
}
