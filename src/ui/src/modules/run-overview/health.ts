import {
  readEnum, TASK_STATUS_VALUES, TICKET_STATUS_VALUES,
  type EnumResult, type RunEvent, type RunSnapshot, type RunSliceStatus,
} from "../../core/run/index.ts";

/** Presentation meaning, not a new workflow state. Unknown stays visibly unknown. */
export type HealthTone = "done" | "active" | "human" | "blocked" | "pending" | "unknown" | "not_applicable";
export type StageId = "discuss" | "plan" | "execute" | "evaluate" | "accept";
export interface HealthStatus { readonly known: boolean; readonly text: string; readonly raw: string | null; readonly source: "state" | "summary" | "none" }
export interface OverviewHeader {
  readonly projectName: string; readonly projectSource: "summary" | "runId";
  readonly title: string; readonly titleSource: "manifest" | "evaluation" | "none";
  readonly status: HealthStatus; readonly runId: string | null;
  readonly createdAt: string | null; readonly updatedAt: string | null;
}
export interface Evidence { readonly source: string; readonly field: string; readonly value: string }
export interface StageTarget {
  readonly kind: "evidence"; readonly viewId: "overview"; readonly anchor: string;
  readonly label: string; readonly note: string;
}
export interface HealthStage {
  readonly id: StageId; readonly title: string; readonly tone: HealthTone;
  readonly status: string; readonly summary: string;
  readonly evidence: readonly Evidence[]; readonly target: StageTarget;
}
export interface TallyEntry { readonly status: string; readonly label: string; readonly count: number }
export interface UnknownEntry { readonly raw: string; readonly count: number }
export interface StatusTally { readonly total: number | null; readonly entries: readonly TallyEntry[]; readonly unknown: readonly UnknownEntry[] }
export interface WorkItem { readonly kind: "任务" | "工单"; readonly id: string; readonly status: string }
export interface OverviewIssue { readonly source: string; readonly status: RunSliceStatus; readonly message: string }
export interface RecentEvent { readonly seq: number; readonly type: string; readonly label: string; readonly ts: string | null; readonly detail: string }
export interface RecentEventsResult { readonly state: "ready" | "unavailable"; readonly cutoff: number | null; readonly items: readonly RecentEvent[]; readonly note: string }
export interface EvaluationSummary {
  readonly applicable: boolean | null; readonly available: boolean; readonly rawStatus: string | null;
  readonly round: number | null; readonly revisionsUsed: number | null; readonly maxRevisions: number | null;
  readonly sliceStatus: RunSliceStatus; readonly detailNote: string;
}
export interface RunOverview {
  readonly header: OverviewHeader; readonly attention: "none" | "attention" | "unknown";
  readonly attentionText: string; readonly stages: readonly HealthStage[];
  readonly tasks: StatusTally; readonly tickets: StatusTally;
  readonly execution: { readonly running: number | null; readonly queued: number | null; readonly quarantined: number | null };
  readonly activeItems: readonly WorkItem[]; readonly attentionItems: readonly WorkItem[];
  readonly evaluation: EvaluationSummary; readonly recentEvents: RecentEventsResult;
  readonly issues: readonly OverviewIssue[];
}

const EVENT_LABELS: Readonly<Record<string, string>> = {
  run_started: "运行开始", template_frozen: "模板冻结", task_created: "任务创建", ticket_selected: "工单选定",
  ticket_dispatched: "工单分派", ticket_finished: "工单结束", outcome_derived: "结果判定", retry_scheduled: "安排重试",
  quarantine_created: "工单隔离", adjudication_received: "收到裁决", human_accept: "人工接受", merge_completed: "合并完成",
  changelog_appended: "追加变更记录", task_graph_sealed: "任务图封存", run_status_changed: "运行状态变化",
  config_error: "配置错误", startup_reconciled: "启动校正", run_completed: "运行完成", run_failed: "运行失败",
  doc_status_changed: "文档状态变化", goal_snapshot_frozen: "目标快照冻结", evaluation_round_started: "评价轮次开始",
  evaluation_review_completed: "评价评审完成", evaluation_decision_recorded: "评价决定记录", evaluation_author_revised: "作者修订",
  evaluation_acceptance_recorded: "评价接受记录", evaluation_human_decision_recorded: "人工决定记录", evaluation_terminated: "评价终止",
};
const SLICE_TEXT: Readonly<Record<RunSliceStatus, string>> = {
  idle: "尚未加载", loading: "加载中", ready: "可用", missing: "缺失", "parse-error": "解析失败",
  forbidden: "无权限", "request-error": "请求失败", stale: "缓存数据（可能已过期）",
};
function record(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Readonly<Record<string, unknown>> : null;
}
function text(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
}
function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function arrayLength(value: unknown): number | null { return Array.isArray(value) ? value.length : null; }
function rawObject(snapshot: RunSnapshot): Readonly<Record<string, unknown>> | null {
  return snapshot.state.status === "ready" ? record(snapshot.state.raw) : null;
}
function sliceFailure(snapshot: RunSnapshot, source: string, status: RunSliceStatus, error?: { message?: string } | null): OverviewIssue | null {
  if (status === "ready" || status === "idle" || status === "loading") return null;
  return { source, status, message: `${SLICE_TEXT[status]}${error?.message ? `：${error.message}` : ""}` };
}
function tally(snapshot: RunSnapshot, key: "tasks" | "tickets"): StatusTally {
  const raw = rawObject(snapshot);
  const items = raw && Array.isArray(raw[key]) ? raw[key] as readonly unknown[] : null;
  if (items === null) return { total: null, entries: [], unknown: [] };
  const kind = key === "tasks" ? "taskStatus" : "ticketStatus";
  const values = key === "tasks" ? TASK_STATUS_VALUES : TICKET_STATUS_VALUES;
  const counts = new Map<string, number>(), unknown = new Map<string, number>();
  for (const item of items) {
    const status = readEnum(kind, record(item)?.status);
    const map = status.state === "known" ? counts : unknown;
    const label = status.raw ?? "（缺失）";
    map.set(label, (map.get(label) ?? 0) + 1);
  }
  return {
    total: items.length,
    entries: values.map((value) => ({ status: value, label: readEnum(kind, value).display, count: counts.get(value) ?? 0 })),
    unknown: [...unknown].map(([rawStatus, count]) => ({ raw: rawStatus, count })),
  };
}
function tallyLine(value: StatusTally): string {
  if (value.total === null) return "不可用";
  if (value.total === 0) return "0 项";
  const pieces = value.entries.filter((item) => item.count > 0).map((item) => `${item.label} ${item.count}`);
  pieces.push(...value.unknown.map((item) => `未识别「${item.raw}」${item.count === 0 ? "" : ` ${item.count}`}`));
  return `${value.total} 项：${pieces.join(" · ")}`;
}
function statusEvidence(value: EnumResult): string {
  return value.state === "known" ? `${value.raw}（${value.display}）`
    : value.state === "unrecognized" ? `未识别，原文：${value.raw}` : "缺失";
}
function target(id: StageId, title: string): StageTarget {
  return {
    kind: "evidence", viewId: "overview", anchor: `stage-${id}`, label: `查看${title}依据`,
    note: "当前先定位到本页的只读依据；完整阶段视图尚未提供。",
  };
}
function evidence(source: string, field: string, value: string): Evidence { return { source, field, value }; }
function unavailableStages(reason: string): HealthStage[] {
  const titles: ReadonlyArray<readonly [StageId, string]> = [
    ["discuss", "讨论收敛"], ["plan", "任务规划"], ["execute", "执行与验证"], ["evaluate", "评价"], ["accept", "验收与封存"],
  ];
  return titles.map(([id, title]) => ({
    id, title, tone: "unknown", status: "不可用", summary: reason,
    evidence: [evidence("state.json", "state", reason)], target: target(id, title),
  }));
}
function aggregate(statuses: readonly EnumResult[]): { tone: HealthTone; status: string; summary: string } {
  const counts = new Map<string, number>(), unknown: string[] = [];
  for (const status of statuses) {
    if (status.state === "known" && status.value !== null) counts.set(status.value, (counts.get(status.value) ?? 0) + 1);
    else unknown.push(status.state === "unrecognized" ? `「${status.raw}」` : "缺失值");
  }
  const get = (...keys: string[]): number => keys.reduce((sum, key) => sum + (counts.get(key) ?? 0), 0);
  const human = get("NEEDS_HUMAN"), blocked = get("BLOCKED", "FAILED", "FAILED_DRIFT", "INTERRUPTED");
  const active = get("RUNNING"), pending = get("TODO", "READY", "QUEUED"), done = get("DONE");
  const pieces: string[] = [];
  if (human) pieces.push(`${human} 项等待人工`);
  if (blocked) pieces.push(`${blocked} 项阻塞或失败`);
  if (active) pieces.push(`${active} 项运行中`);
  if (pending) pieces.push(`${pending} 项待处理`);
  if (done) pieces.push(`${done} 项完成`);
  if (unknown.length) pieces.push(`未识别状态 ${unknown.join("、")}`);
  const summary = pieces.join(" · ") || "尚无条目";
  if (human) return { tone: "human", status: "等待人工处理", summary };
  if (blocked) return { tone: "blocked", status: "存在阻塞或失败", summary };
  if (active) return { tone: "active", status: "进行中", summary };
  if (pending) return { tone: "pending", status: "待执行", summary };
  if (unknown.length) return { tone: "unknown", status: "存在未识别状态", summary };
  return { tone: "done", status: "已完成", summary };
}
function taskStage(snapshot: RunSnapshot, id: "discuss" | "plan", title: string, members: (taskId: string | null) => boolean): HealthStage {
  const state = snapshot.state.data;
  if (snapshot.state.status !== "ready" || state === null) {
    return { id, title, tone: "unknown", status: "不可用", summary: `state.json ${SLICE_TEXT[snapshot.state.status]}`, evidence: [evidence("state.json", "state.tasks", "状态不可用")], target: target(id, title) };
  }
  const selected = state.tasks.filter((task) => members(task.id));
  const value = `匹配任务：${selected.length === 0 ? "无" : selected.map((task) => `${task.id ?? `#${task.index + 1}`}=${statusEvidence(task.status)}`).join("；")}`;
  const ev = evidence("state.json", "state.tasks[].status", value);
  if (selected.length === 0) {
    const source = rawObject(snapshot)?.tasks;
    const empty = Array.isArray(source) && source.length === 0;
    return { id, title, tone: empty ? "pending" : "unknown", status: empty ? "尚未产生任务" : Array.isArray(source) ? "无法归属" : "任务数据不可用",
      summary: empty ? "运行状态中尚无任务记录。" : Array.isArray(source) ? "现有任务中没有可归属到本阶段的标准任务，无法判断。" : "state.tasks 缺失或结构不可用，不能当作空列表。",
      evidence: [ev], target: target(id, title) };
  }
  return { id, title, ...aggregate(selected.map((task) => task.status)), evidence: [ev], target: target(id, title) };
}

function executionStage(snapshot: RunSnapshot, tasks: StatusTally, tickets: StatusTally, execution: RunOverview["execution"]): HealthStage {
  const id: StageId = "execute", title = "执行与验证", state = snapshot.state.data;
  if (snapshot.state.status !== "ready" || state === null) {
    return { id, title, tone: "unknown", status: "不可用", summary: `state.json ${SLICE_TEXT[snapshot.state.status]}`,
      evidence: [evidence("state.json", "state.tasks / state.tickets", "状态不可用")], target: target(id, title) };
  }
  const selected = state.tasks.filter((task) => !(task.id ?? "").toUpperCase().startsWith("P-"));
  const counts = [
    evidence("state.json", "state.tasks[].status", tallyLine(tasks)),
    evidence("state.json", "state.tickets[].status", `${tallyLine(tickets)}（含历史尝试）`),
    evidence("state.json", "running / queue / quarantine", `运行 ${execution.running ?? "不可用"} · 排队 ${execution.queued ?? "不可用"} · 隔离 ${execution.quarantined ?? "不可用"}`),
  ];
  if (selected.length === 0) {
    const empty = tasks.total === 0;
    return { id, title, tone: empty ? "pending" : "unknown", status: empty ? "尚无执行任务" : tasks.total === null ? "任务数据不可用" : "无法归属",
      summary: empty ? "尚未生成执行任务或工单。" : tasks.total === null ? "state.tasks 缺失或结构不可用，不能当作空列表。" : "任务缺少可识别的执行归属，无法判断。", evidence: counts, target: target(id, title) };
  }
  const grouped = aggregate(selected.map((task) => task.status));
  const notes: string[] = [];
  if ((execution.quarantined ?? 0) > 0) notes.push(`${execution.quarantined} 项已隔离`);
  if (grouped.tone === "done" && notes.length > 0) {
    return { id, title, tone: "blocked", status: "存在隔离项", summary: `${grouped.summary} · ${notes.join(" · ")}`, evidence: counts, target: target(id, title) };
  }
  return { id, title, ...grouped, summary: [grouped.summary, ...notes].join(" · "), evidence: counts, target: target(id, title) };
}

function evaluationEnabled(snapshot: RunSnapshot, manifest: Readonly<Record<string, unknown>> | null): boolean | null {
  if (snapshot.state.status === "ready" && snapshot.state.data?.evaluation) return true;
  if (manifest !== null && Object.prototype.hasOwnProperty.call(manifest, "evaluation")) return manifest.evaluation !== null && manifest.evaluation !== undefined;
  if (snapshot.summary.status === "ready" && snapshot.summary.data?.manifest) return snapshot.summary.data.manifest.evaluation !== null;
  return null;
}
function evaluationView(snapshot: RunSnapshot, enabled: boolean | null): { result: EvaluationSummary; stage: HealthStage } {
  const id: StageId = "evaluate", title = "评价", state = snapshot.state.data, raw = state?.evaluation ?? null;
  const sliceStatus = snapshot.evaluation.status;
  const base = { applicable: enabled, available: false, rawStatus: raw?.status.raw ?? null, round: raw?.currentRound ?? null,
    revisionsUsed: raw?.revisionsUsed ?? null, maxRevisions: raw?.maxRevisions ?? null, sliceStatus };
  if (snapshot.state.status !== "ready" || state === null) {
    const note = `state.json ${SLICE_TEXT[snapshot.state.status]}`;
    return { result: { ...base, detailNote: note }, stage: { id, title, tone: "unknown", status: "不可用", summary: note,
      evidence: [evidence("state.json", "state.evaluation", "状态不可用")], target: target(id, title) } };
  }
  if (raw === null) {
    if (enabled === null) {
      return { result: { ...base, detailNote: "评价配置不可用" }, stage: { id, title, tone: "unknown", status: "无法判断",
        summary: "没有评价指针，也无法确认是否启用评价。", evidence: [evidence("state.json", "state.evaluation", "缺失"), evidence("manifest.json", "evaluation", "不可用")], target: target(id, title) } };
    }
    if (!enabled) {
      return { result: { ...base, detailNote: "旧流程未启用评价" }, stage: { id, title, tone: "not_applicable", status: "不适用",
        summary: "该运行未启用评价，不以评价状态判断完成。", evidence: [evidence("state.json", "state.evaluation", "缺失"), evidence("manifest.json", "evaluation", "未启用")], target: target(id, title) } };
    }
    return { result: { ...base, detailNote: "评价尚未初始化" }, stage: { id, title, tone: "pending", status: "待评价",
      summary: "运行已配置评价，状态中尚无评价指针。", evidence: [evidence("state.json", "state.evaluation", "尚未初始化"), evidence("manifest.json", "evaluation", "已配置")], target: target(id, title) } };
  }
  const revision = raw.revisionsUsed !== null || raw.maxRevisions !== null
    ? `${raw.revisionsUsed ?? "未知"}/${raw.maxRevisions ?? "未知"}` : "未知";
  const ev = [
    evidence("state.json", "state.evaluation.status", statusEvidence(raw.status)),
    evidence("state.json", "current_round / revisions", `当前轮次 ${raw.currentRound ?? "未知"} · 已修订/上限 ${revision}`),
    evidence("评价详情", "evaluation slice", SLICE_TEXT[sliceStatus]),
  ];
  if (sliceStatus !== "ready") {
    return { result: { ...base, detailNote: `评价详情${SLICE_TEXT[sliceStatus]}` }, stage: { id, title, tone: "unknown", status: "评价详情不可用",
      summary: `状态原文：${statusEvidence(raw.status)}；详情${SLICE_TEXT[sliceStatus]}，不据此判定评价成功。`, evidence: ev, target: target(id, title) } };
  }
  const toneMap: Record<string, HealthTone> = { pending: "pending", running: "active", waiting_human: "human", accepted: "done", terminated: "blocked", execution_failed: "blocked" };
  const status = raw.status.state === "known" && raw.status.value ? raw.status.value : null;
  if (status === null || !(status in toneMap)) {
    return { result: { ...base, available: true, detailNote: "评价状态未识别" }, stage: { id, title, tone: "unknown", status: "未识别",
      summary: `状态原文：${statusEvidence(raw.status)}`, evidence: ev, target: target(id, title) } };
  }
  return { result: { ...base, available: true, detailNote: "评价详情可用" }, stage: { id, title, tone: toneMap[status], status: raw.status.display,
    summary: `第 ${raw.currentRound ?? "未知"} 轮 · 修订 ${revision} · 状态 ${raw.status.display}`, evidence: ev, target: target(id, title) } };
}

function acceptanceStage(snapshot: RunSnapshot, enabled: boolean | null): HealthStage {
  const id: StageId = "accept", title = "验收与封存", state = snapshot.state.data;
  const sealed = snapshot.summary.status === "ready" ? snapshot.summary.data?.sealed ?? null : null;
  const sealedText = sealed === null ? "不可用" : sealed ? "已封存" : "未封存";
  const ev = (pointer: string, recordText: string, mode: string): Evidence[] => [
    evidence("state.json / manifest.json", "evaluation", mode),
    evidence("state.json", "current_acceptance_id", pointer),
    evidence("验收记录", "record", recordText),
    evidence("运行摘要", "sealed", sealedText),
  ];
  if (snapshot.state.status !== "ready" || state === null) {
    return { id, title, tone: "unknown", status: "不可用", summary: `state.json ${SLICE_TEXT[snapshot.state.status]}`,
      evidence: [evidence("state.json", "state", "状态不可用"), evidence("运行摘要", "sealed", sealedText)], target: target(id, title) };
  }
  if (enabled === false) {
    if (snapshot.summary.status !== "ready") {
      return { id, title, tone: "unknown", status: "封存状态不可用", summary: "旧流程未启用评价；运行摘要不可用，无法确认是否已验收封存。",
        evidence: ev("不适用（旧流程）", "不适用", "未启用评价"), target: target(id, title) };
    }
    if (sealed) {
      return { id, title, tone: "done", status: "已验收封存", summary: "旧流程运行已完成并封存；评价与独立验收记录不适用。",
        evidence: ev("不适用（旧流程）", "不适用", "未启用评价"), target: target(id, title) };
    }
    return { id, title, tone: state.status.value === "completed" ? "active" : "pending", status: state.status.value === "completed" ? "待封存" : "尚未封存",
      summary: "旧流程未启用评价；运行摘要显示尚未封存。", evidence: ev("不适用（旧流程）", "不适用", "未启用评价"), target: target(id, title) };
  }
  if (enabled === null) {
    return { id, title, tone: "unknown", status: "无法判断", summary: "无法确认是否启用评价，不能套用旧流程完成规则。",
      evidence: ev("未知", "未检查", "未知"), target: target(id, title) };
  }
  const evaluationState = state.evaluation;
  const pointer = evaluationState?.currentAcceptanceId ?? null;
  if (pointer === null) {
    const contradiction = evaluationState?.status.state === "known" && evaluationState.status.value === "accepted";
    const terminal = evaluationState?.status.state === "known" && ["terminated", "execution_failed"].includes(evaluationState.status.value ?? "");
    return { id, title, tone: contradiction ? "unknown" : terminal ? "blocked" : "pending",
      status: contradiction ? "验收依据不一致" : terminal ? "流程已终止" : "尚未验收",
      summary: contradiction ? "状态显示评价已接受，却没有当前验收指针；保留为不可判定。" : terminal ? "评价未通过正常接受路径结束，尚无验收记录。" : "当前尚无验收指针，不能显示为已接受。",
      evidence: ev("缺失", "未检查", "已启用评价"), target: target(id, title) };
  }
  if (snapshot.acceptance.status !== "ready") {
    return { id, title, tone: "unknown", status: "验收记录不可用", summary: `验收指针存在，但验收记录${SLICE_TEXT[snapshot.acceptance.status]}。`,
      evidence: ev(pointer, SLICE_TEXT[snapshot.acceptance.status], "已启用评价"), target: target(id, title) };
  }
  const recordView = snapshot.acceptance.record;
  if (!recordView?.valid || recordView.acceptanceId !== pointer || snapshot.acceptance.acceptanceId !== pointer) {
    const why = recordView?.warnings?.length ? recordView.warnings.join("；") : "记录缺失、无效或与当前指针不一致";
    return { id, title, tone: "unknown", status: "验收记录无效", summary: `不据此判定验收成功：${why}`,
      evidence: ev(pointer, `无效：${why}`, "已启用评价"), target: target(id, title) };
  }
  const kindText = recordView.acceptanceKind.state === "known" ? recordView.acceptanceKind.raw : "未识别类型";
  if (sealed === null) {
    return { id, title, tone: "unknown", status: "封存状态不可用", summary: `验收记录有效（${kindText}），但运行摘要不可用，无法确认是否已封存。`,
      evidence: ev(pointer, `有效，${kindText}，${recordView.acceptanceId}`, "已启用评价"), target: target(id, title) };
  }
  if (sealed) {
    return { id, title, tone: "done", status: "已验收封存", summary: `有效验收记录（${kindText}），运行已封存。`,
      evidence: ev(pointer, `有效，${kindText}，${recordView.acceptanceId}`, "已启用评价"), target: target(id, title) };
  }
  return { id, title, tone: "active", status: "验收已记录，待封存", summary: `有效验收记录（${kindText}）；运行尚未封存。`,
    evidence: ev(pointer, `有效，${kindText}，${recordView.acceptanceId}`, "已启用评价"), target: target(id, title) };
}

function eventDetail(raw: Readonly<Record<string, unknown>>): string {
  const keys = ["task_id", "ticket_id", "status", "round", "decision_id", "evaluation_id", "reason"];
  return keys.filter((key) => typeof raw[key] === "string" || typeof raw[key] === "number").slice(0, 3)
    .map((key) => `${key}=${String(raw[key])}`).join(" · ");
}
function recentEvents(snapshot: RunSnapshot): RecentEventsResult {
  const cutoff = snapshot.state.status === "ready" ? snapshot.state.data?.seq ?? null : null;
  if (snapshot.events.status !== "ready" || cutoff === null) {
    const reason = snapshot.events.status !== "ready" ? `事件流${SLICE_TEXT[snapshot.events.status]}` : "权威 state.seq 不可用";
    return { state: "unavailable", cutoff, items: [], note: `${reason}，不展示未对齐事件。` };
  }
  const items = snapshot.events.confirmed.filter((event: RunEvent) => event.seq <= cutoff).slice(-5).map((event) => {
    const raw = event.raw;
    const type = typeof raw.event === "string" ? raw.event : "unknown";
    return { seq: event.seq, type, label: EVENT_LABELS[type] ?? `未识别事件「${type}」`, ts: text(raw.ts) ?? text(raw.timestamp), detail: eventDetail(raw) };
  });
  return { state: "ready", cutoff, items, note: items.length === 0 ? "尚无与当前状态对齐的已确认事件。" : `只显示 seq ≤ ${cutoff} 的最近 ${items.length} 条已确认事件。` };
}
function collectIssues(snapshot: RunSnapshot, enabled: boolean | null): OverviewIssue[] {
  const issues: OverviewIssue[] = [];
  const add = (value: OverviewIssue | null): void => { if (value) issues.push(value); };
  add(sliceFailure(snapshot, "summary.json", snapshot.summary.status, snapshot.summary.error));
  add(sliceFailure(snapshot, "state.json", snapshot.state.status, snapshot.state.error));
  add(sliceFailure(snapshot, "graph.json", snapshot.graph.status, snapshot.graph.error));
  add(sliceFailure(snapshot, "events.jsonl", snapshot.events.status, snapshot.events.error));
  const pointer = snapshot.state.status === "ready" ? snapshot.state.data?.evaluation ?? null : null;
  if (pointer) {
    add(sliceFailure(snapshot, "evaluation.json", snapshot.evaluation.status, snapshot.evaluation.error));
    if (pointer.currentAcceptanceId) add(sliceFailure(snapshot, "acceptance.json", snapshot.acceptance.status, snapshot.acceptance.error));
  }
  const state = snapshot.state.status === "ready" ? snapshot.state.data : null;
  if (state && state.warnings.length) issues.push({ source: "state.json", status: "ready", message: `状态投影提示：${state.warnings.slice(0, 3).join("；")}${state.warnings.length > 3 ? `（共 ${state.warnings.length} 条）` : ""}` });
  if (state && state.seq === null) issues.push({ source: "state.json", status: "ready", message: "state.seq 不可用，最近事件无法与权威状态对齐。" });
  if (snapshot.events.status === "ready" && snapshot.events.parseErrorCount > 0) issues.push({ source: "events.jsonl", status: "ready", message: `已忽略 ${snapshot.events.parseErrorCount} 条无法解析的事件行；其余记录照常显示。` });
  if (snapshot.evaluation.status === "ready" && snapshot.evaluation.warnings.length) issues.push({ source: "evaluation.json", status: "ready", message: `评价投影提示：${snapshot.evaluation.warnings.join("；")}` });
  if (snapshot.acceptance.status === "ready" && snapshot.acceptance.warnings.length) issues.push({ source: "acceptance.json", status: "ready", message: `验收投影提示：${snapshot.acceptance.warnings.join("；")}` });
  if (enabled === null && snapshot.state.status === "ready") issues.push({ source: "manifest.json", status: "missing", message: "无法确认评价配置；未假定为旧流程。" });
  return issues;
}
function headerOf(snapshot: RunSnapshot, manifest: Readonly<Record<string, unknown>> | null): OverviewHeader {
  const summary = snapshot.summary.status === "ready" ? snapshot.summary.data : null;
  const state = snapshot.state.status === "ready" ? snapshot.state.data : null;
  const manifestIdea = manifest ? text(manifest.idea) : null;
  const goal = snapshot.evaluation.status === "ready" ? record(snapshot.evaluation.goal) : null;
  const evaluationIdea = goal ? text(goal.idea) : null;
  const title = manifestIdea ?? evaluationIdea ?? "";
  const projectName = text(summary?.projectName) ?? text(snapshot.runId) ?? "未选择运行";
  let status: HealthStatus;
  if (state) {
    const value = state.status;
    status = { known: value.state === "known", raw: value.raw, source: "state",
      text: value.state === "known" ? value.display : value.state === "unrecognized" ? `未识别：${value.raw}` : "状态缺失" };
  } else {
    const fallback = summary ? readEnum("runStatus", summary.status) : null;
    status = { known: false, raw: fallback?.raw ?? null, source: fallback ? "summary" : "none",
      text: snapshot.state.status === "loading" || snapshot.state.status === "idle" ? "状态加载中" : fallback?.state === "known" ? `状态不可用（摘要：${fallback.display}）` : "状态不可用" };
  }
  return { projectName, projectSource: text(summary?.projectName) ? "summary" : "runId", title, titleSource: manifestIdea ? "manifest" : evaluationIdea ? "evaluation" : "none",
    status, runId: text(summary?.runId) ?? text(snapshot.runId), createdAt: text(summary?.createdAt), updatedAt: text(summary?.updatedAt) };
}

/** Pure projection over the store snapshot and an optional manifest. Never fills a missing success. */
export function projectRunOverview(snapshot: RunSnapshot, rawManifest: unknown = null): RunOverview {
  const manifest = record(rawManifest);
  const state = snapshot.state.status === "ready" ? snapshot.state.data : null;
  const tasks = tally(snapshot, "tasks"), tickets = tally(snapshot, "tickets");
  const raw = rawObject(snapshot), enabled = evaluationEnabled(snapshot, manifest);
  const execution = { running: arrayLength(raw?.running), queued: arrayLength(raw?.queue), quarantined: arrayLength(raw?.quarantine) };
  const discussionIds = new Set(["P-DISCUSSION", "P-GOAL"]);
  const discuss = taskStage(snapshot, "discuss", "讨论收敛", (id) => id !== null && discussionIds.has(id.toUpperCase()));
  const plan = taskStage(snapshot, "plan", "任务规划", (id) => id !== null && id.toUpperCase().startsWith("P-") && !discussionIds.has(id.toUpperCase()));
  const evaluate = evaluationView(snapshot, enabled);
  const stages = state === null ? unavailableStages(`state.json ${SLICE_TEXT[snapshot.state.status]}`)
    : [discuss, plan, executionStage(snapshot, tasks, tickets, execution), evaluate.stage, acceptanceStage(snapshot, enabled)];
  const activeItems: WorkItem[] = [], attentionItems: WorkItem[] = [];
  const statusLabel = (status: EnumResult): string => status.state === "known" ? status.raw : status.state === "unrecognized" ? `未识别：${status.raw}` : "缺失";
  const taskNeedsAttention = new Set<string>();
  for (const item of state?.tasks ?? []) {
    const id = item.id ?? `#${item.index + 1}`;
    const entry = { kind: "任务" as const, id, status: statusLabel(item.status) };
    if (item.status.state === "known" && item.status.value === "RUNNING") activeItems.push(entry);
    if (item.status.state === "known" && ["NEEDS_HUMAN", "BLOCKED", "FAILED"].includes(item.status.value ?? "")) {
      attentionItems.push(entry);
      if (item.id !== null) taskNeedsAttention.add(item.id);
    }
  }
  for (const item of state?.tickets ?? []) {
    const id = item.id ?? `#${item.index + 1}`;
    const entry = { kind: "工单" as const, id, status: statusLabel(item.status) };
    if (item.status.state === "known" && item.status.value === "RUNNING") activeItems.push(entry);
    if (item.status.state === "known" && item.status.value === "NEEDS_HUMAN" && !(item.taskId !== null && taskNeedsAttention.has(item.taskId))) attentionItems.push(entry);
  }
  const evalStatus = state?.evaluation?.status;
  const evalAttention = evalStatus?.state === "known" && ["waiting_human", "terminated", "execution_failed"].includes(evalStatus.value ?? "");
  const hasQuarantine = (execution.quarantined ?? 0) > 0;
  const acceptance = state?.evaluation?.currentAcceptanceId ? snapshot.acceptance : null;
  const invalidAcceptance = acceptance?.status === "ready" && (
    !acceptance.record?.valid || acceptance.record.acceptanceId !== state?.evaluation?.currentAcceptanceId || acceptance.acceptanceId !== state?.evaluation?.currentAcceptanceId
  );
  const unknownStatus = snapshot.summary.status !== "ready" || tasks.total === null || tickets.total === null || tasks.unknown.length > 0 || tickets.unknown.length > 0
    || (state !== null && state.status.state !== "known")
    || (evalStatus !== undefined && evalStatus.state !== "known")
    || (state?.evaluation !== null && state?.evaluation !== undefined && snapshot.evaluation.status !== "ready")
    || (state?.evaluation?.currentAcceptanceId && snapshot.acceptance.status !== "ready") || invalidAcceptance;
  const attention = state === null ? "unknown" : attentionItems.length || evalAttention || hasQuarantine ? "attention" : unknownStatus ? "unknown" : "none";
  const attentionText = attention === "unknown" ? "存在未识别或未就绪的状态，无法完整汇总" : attention === "none" ? "持久状态中未见人工等待、阻塞或隔离"
    : [attentionItems.length ? `${attentionItems.map((item) => `${item.id} ${item.status}`).join("、")}` : "", evalAttention ? `评价 ${state?.evaluation?.status.display ?? ""}` : "", hasQuarantine ? `${execution.quarantined} 项隔离` : ""].filter(Boolean).join(" · ");
  const issues = collectIssues(snapshot, enabled);
  return { header: headerOf(snapshot, manifest), attention, attentionText, stages, tasks, tickets, execution, activeItems, attentionItems,
    evaluation: evaluate.result, recentEvents: recentEvents(snapshot), issues };
}
