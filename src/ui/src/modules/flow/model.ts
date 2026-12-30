import type {
  EnumResult,
  GraphNodeView,
  GraphView,
  StateTaskView,
  StateView,
} from "../../core/run/index.ts";

export type FlowViewName = "graph" | "tree";
export type FlowSource = "graph" | "state-only" | "empty";

export interface FlowTask {
  readonly id: string;
  readonly title: string;
  readonly phase: string | null;
  readonly kind: string | null;
  readonly deps: readonly string[];
  readonly allowedFiles: readonly string[];
  readonly anchors: readonly string[];
  /** Authority task status from state.tasks (absent when the task has no state entry). */
  readonly status?: EnumResult;
  readonly raw: unknown;
}

export interface FlowTicket {
  readonly id: string;
  readonly taskId: string | null;
  readonly attemptNo: string | number | null;
  readonly nodeId: string | null;
  readonly role: string | null;
  readonly executor: string | null;
  readonly kind: string | null;
  readonly status: EnumResult;
  readonly raw: unknown;
}

export interface FlowAttempt {
  readonly token: string;
  readonly taskId: string;
  readonly index: number;
  readonly attemptNo: string | number | null;
  readonly outcome: string | null;
  readonly startedAt: string | null;
  readonly finishedAt: string | null;
  readonly raw: unknown;
}

export interface FlowTreeItem {
  readonly id: string;
  readonly label: string;
  readonly detail?: string;
  readonly selectId?: string;
  readonly children: readonly FlowTreeItem[];
}

export interface FlowModel {
  readonly source: FlowSource;
  readonly nodes: readonly GraphNodeView[];
  readonly nodeStatuses: Readonly<Record<string, { readonly text: string; readonly known: boolean }>>;
  readonly edges: GraphView["edges"];
  readonly tasks: readonly FlowTask[];
  readonly tickets: readonly FlowTicket[];
  readonly attempts: readonly FlowAttempt[];
  readonly tree: readonly FlowTreeItem[];
  readonly counts: {
    readonly nodes: number;
    readonly edges: number;
    readonly tasks: number;
    readonly tickets: number;
    readonly attempts: number;
  };
  readonly warnings: readonly string[];
}

export interface SelectionResolution {
  readonly status: "none" | "found" | "missing";
  readonly requested: string | null;
  readonly canonical: string | null;
  readonly kind: "node" | "task" | "ticket" | "attempt" | null;
}

export type EvidenceKind = "artifact" | "log" | "quarantine" | "probe" | "timeline";

export interface EvidenceIntent {
  readonly target: "timeline";
  readonly runId: string;
  readonly kind: EvidenceKind;
  readonly nodeId: string | null;
  readonly ticketId: string | null;
  readonly attemptNo: string | number | null;
  readonly ref: string | null;
}

export interface EvidenceJumpResult {
  readonly handled: boolean;
  readonly message?: string;
}

export type EvidenceIntentHandler = (intent: EvidenceIntent) => EvidenceJumpResult | void | Promise<EvidenceJumpResult | void>;

export interface InspectorLink {
  readonly id: string;
  readonly label: string;
}

export interface InspectorAttempt {
  readonly attemptNo: string | number | null;
  readonly outcome: string | null;
  readonly startedAt: string | null;
  readonly finishedAt: string | null;
}

export interface InspectorEvidence {
  readonly kind: EvidenceKind;
  readonly label: string;
  readonly ref: string | null;
  readonly intent: EvidenceIntent;
}

export interface InspectorField {
  readonly field: string;
  readonly value: string;
}

export interface InspectorModel {
  readonly status: "none" | "missing" | "found";
  readonly requested: string | null;
  readonly kind: "node" | "task" | "ticket" | "attempt" | null;
  readonly canonicalId: string | null;
  readonly title: string;
  readonly id: string | null;
  readonly typeLabel: string | null;
  readonly typeRaw: string | null;
  readonly typeRecognized: boolean | null;
  readonly statusText: string;
  readonly statusKnown: boolean;
  readonly roleText: string;
  readonly taskId: string | null;
  readonly dependencies: readonly InspectorLink[];
  readonly dependents: readonly InspectorLink[];
  readonly attemptsRecorded: boolean;
  readonly attemptsMalformed: boolean;
  readonly attempts: readonly InspectorAttempt[];
  readonly reviewMerge: readonly InspectorField[];
  readonly allowedFilesRecorded: boolean;
  readonly allowedFiles: readonly string[];
  readonly evidence: readonly InspectorEvidence[];
  readonly timelineIntent: EvidenceIntent | null;
}

type Rec = Readonly<Record<string, unknown>>;

function rec(value: unknown): Rec | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Rec : null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function strList(value: unknown): readonly string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function attemptNoOf(value: unknown): string | number | null {
  return typeof value === "string" ? value : typeof value === "number" && Number.isFinite(value) ? value : null;
}

function cmp(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

export function attemptToken(taskId: string, attemptNo: string | number | null, index: number): string {
  return `attempt:${taskId}:${attemptNo === null ? "未记录" : String(attemptNo)}:${index}`;
}

function taskFromGraph(task: GraphView["tasks"][number]): FlowTask {
  const raw = rec(task.raw);
  return {
    id: task.id,
    title: task.title ?? str(raw?.title) ?? str(raw?.name) ?? task.id,
    phase: task.phase ?? str(raw?.phase),
    kind: task.kind ?? str(raw?.kind),
    deps: task.deps.length > 0 ? task.deps : strList(raw?.deps),
    allowedFiles: task.allowedFiles.length > 0 ? task.allowedFiles : strList(raw?.allowed_files),
    anchors: task.anchors.length > 0 ? task.anchors : strList(raw?.anchors),
    raw: task.raw,
  };
}

function taskFromState(task: StateTaskView, id: string): FlowTask {
  const raw = rec(task.raw);
  return {
    id,
    title: str(raw?.title) ?? str(raw?.name) ?? id,
    phase: str(raw?.phase),
    kind: str(raw?.kind),
    deps: strList(raw?.deps),
    allowedFiles: strList(raw?.allowed_files),
    anchors: strList(raw?.anchors),
    raw: task.raw,
  };
}

function attemptFromRaw(taskId: string, index: number, raw: Rec): FlowAttempt {
  const attemptNo = attemptNoOf(raw.attempt_no);
  return {
    token: attemptToken(taskId, attemptNo, index),
    taskId,
    index,
    attemptNo,
    outcome: str(raw.outcome),
    startedAt: str(raw.started_at),
    finishedAt: str(raw.finished_at),
    raw,
  };
}

function taskItem(task: FlowTask): FlowTreeItem {
  return {
    id: `task:${task.id}`,
    label: task.title === task.id ? task.id : `${task.id} · ${task.title}`,
    selectId: task.id,
    children: [],
  };
}

function buildTree(source: FlowSource, tasks: readonly FlowTask[], tickets: readonly FlowTicket[], attempts: readonly FlowAttempt[]): readonly FlowTreeItem[] {
  const sortedTasks = [...tasks].sort((a, b) => cmp(a.id, b.id));
  let taskChildren: FlowTreeItem[];
  if (source === "graph") {
    const phases = new Map<string, FlowTask[]>();
    for (const task of sortedTasks) {
      const phase = task.phase ?? "未标注阶段";
      phases.set(phase, [...(phases.get(phase) ?? []), task]);
    }
    const names = [...phases.keys()].sort((a, b) => {
      if (a === "未标注阶段") return b === "未标注阶段" ? 0 : 1;
      if (b === "未标注阶段") return -1;
      return cmp(a, b);
    });
    taskChildren = names.map((phase) => ({
      id: `group:phase:${phase}`,
      label: `阶段：${phase}`,
      children: (phases.get(phase) ?? []).map(taskItem),
    }));
  } else {
    taskChildren = sortedTasks.map(taskItem);
  }
  const tasksGroup: FlowTreeItem = {
    id: "group:tasks",
    label: source === "state-only" ? "任务项（仅来自 state）" : "任务项",
    children: taskChildren,
  };
  const ticketsGroup: FlowTreeItem = {
    id: "group:tickets",
    label: "票",
    children: [...tickets].sort((a, b) => cmp(`${a.taskId ?? ""}\u0000${String(a.attemptNo ?? "")}\u0000${a.id}`, `${b.taskId ?? ""}\u0000${String(b.attemptNo ?? "")}\u0000${b.id}`))
      .map((ticket) => ({
        id: `ticket:${ticket.id}`,
        label: `${ticket.id} · ${ticket.taskId ?? "未关联任务"} · ${ticket.status.display}`,
        detail: ticket.role ?? undefined,
        selectId: `ticket:${ticket.id}`,
        children: [],
      })),
  };
  const attemptsGroup: FlowTreeItem = {
    id: "group:attempts",
    label: "尝试",
    children: [...attempts].sort((a, b) => cmp(a.taskId, b.taskId) || a.index - b.index).map((attempt) => ({
      id: `attempt-item:${attempt.token}`,
      label: `${attempt.taskId} · 尝试 #${attempt.attemptNo ?? "未记录"} · ${attempt.outcome ?? "结果未记录"}`,
      selectId: attempt.token,
      children: [],
    })),
  };
  const dependencyGroups: FlowTreeItem[] = sortedTasks.map((task) => {
    const deps = [...new Set(task.deps)].sort(cmp);
    const dependents = sortedTasks.filter((other) => other.deps.includes(task.id)).map((other) => other.id);
    const children: FlowTreeItem[] = [
      ...deps.map((dep, index) => ({ id: `dep:${task.id}:${index}:${dep}`, label: `依赖 → ${dep}`, selectId: dep, children: [] })),
      ...dependents.map((id, index) => ({ id: `dependent:${task.id}:${index}:${id}`, label: `被依赖 ← ${id}`, selectId: id, children: [] })),
    ];
    return {
      id: `depgroup:${task.id}`,
      label: `${task.id} · ${deps.length > 0 || dependents.length > 0 ? "依赖关系" : "无记录依赖"}`,
      children,
    };
  });
  return [
    tasksGroup,
    ticketsGroup,
    attemptsGroup,
    { id: "group:deps", label: "依赖分组", children: dependencyGroups },
  ];
}

/**
 * Pure projection over the already parsed graph/state slices. Graph structure is
 * never synthesized from state; missing graph degrades to state-only task items.
 */
export function buildFlowModel(graph: GraphView | null, state: StateView | null): FlowModel {
  const graphUsable = graph !== null && (graph.nodes.length > 0 || graph.edges.length > 0 || graph.tasks.length > 0);
  const stateHasItems = state !== null && (state.tasks.length > 0 || state.tickets.length > 0);
  const source: FlowSource = graphUsable ? "graph" : stateHasItems ? "state-only" : graph !== null ? "graph" : "empty";
  const warnings: string[] = [...(graph?.warnings ?? []), ...(state?.warnings ?? [])];
  const taskMap = new Map<string, FlowTask>();
  if (graph !== null) {
    for (const task of graph.tasks) {
      if (!taskMap.has(task.id)) taskMap.set(task.id, taskFromGraph(task));
    }
  }
  if (state !== null) {
    for (const stateTask of state.tasks) {
      if (stateTask.id === null) {
        warnings.push(`state.tasks[${stateTask.index}] 缺少 id，未加入树`);
        continue;
      }
      if (!taskMap.has(stateTask.id)) taskMap.set(stateTask.id, taskFromState(stateTask, stateTask.id));
    }
  }
  const stateTaskById = new Map<string, StateTaskView>();
  for (const stateTask of state?.tasks ?? []) {
    if (stateTask.id !== null && !stateTaskById.has(stateTask.id)) stateTaskById.set(stateTask.id, stateTask);
  }
  const tasks: FlowTask[] = [...taskMap.values()].map((task) => {
    const status = stateTaskById.get(task.id)?.status;
    return status === undefined ? task : { ...task, status };
  });
  const tickets: FlowTicket[] = [];
  const seenTickets = new Set<string>();
  for (const ticket of state?.tickets ?? []) {
    if (ticket.id === null) {
      warnings.push(`state.tickets[${ticket.index}] 缺少 id，未加入树`);
      continue;
    }
    if (seenTickets.has(ticket.id)) {
      warnings.push(`state.tickets[${ticket.index}] 重复 id：${ticket.id}`);
      continue;
    }
    seenTickets.add(ticket.id);
    const raw = rec(ticket.raw);
    tickets.push({
      id: ticket.id,
      taskId: ticket.taskId,
      attemptNo: ticket.attemptNo,
      nodeId: ticket.nodeId,
      role: ticket.role,
      executor: ticket.executor,
      kind: str(raw?.kind),
      status: ticket.status,
      raw: ticket.raw,
    });
  }
  const attempts: FlowAttempt[] = [];
  const seenAttempts = new Set<string>();
  const collectAttempts = (taskId: string, rawValue: unknown): void => {
    const raw = rec(rawValue);
    if (raw === null || !Array.isArray(raw.attempts)) return;
    raw.attempts.forEach((item, index) => {
      const entry = rec(item);
      if (entry === null) {
        warnings.push(`任务 ${taskId} 的 attempts[${index}] 不是对象，已跳过`);
        return;
      }
      const attempt = attemptFromRaw(taskId, index, entry);
      if (seenAttempts.has(attempt.token)) return;
      seenAttempts.add(attempt.token);
      attempts.push(attempt);
    });
  };
  for (const task of tasks) {
    collectAttempts(task.id, task.raw);
    const stateTask = state?.tasks.find((candidate) => candidate.id === task.id);
    if (stateTask !== undefined) collectAttempts(task.id, stateTask.raw);
  }
  const nodeStatuses: Record<string, { readonly text: string; readonly known: boolean }> = {};
  for (const node of graph?.nodes ?? []) {
    const stateTask = state?.tasks.find((candidate) => candidate.id === node.id);
    nodeStatuses[node.id] = formatAuthority(stateTask?.status);
  }
  return {
    source,
    nodes: graph?.nodes ?? [],
    nodeStatuses,
    edges: graph?.edges ?? [],
    tasks,
    tickets,
    attempts,
    tree: buildTree(source, tasks, tickets, attempts),
    counts: {
      nodes: graph?.nodes.length ?? 0,
      edges: graph?.edges.length ?? 0,
      tasks: tasks.length,
      tickets: tickets.length,
      attempts: attempts.length,
    },
    warnings,
  };
}

export function parseFlowLocation(search: string): { readonly view: FlowViewName; readonly node: string | null } {
  const params = new URLSearchParams(search);
  const node = str(params.get("node"));
  const ticket = str(params.get("ticket"));
  return {
    view: params.get("view") === "tree" ? "tree" : "graph",
    node: node ?? (ticket === null ? null : ticket.startsWith("ticket:") ? ticket : `ticket:${ticket}`),
  };
}

export function resolveSelection(model: FlowModel, requested: string | null): SelectionResolution {
  if (requested === null || requested.length === 0) {
    return { status: "none", requested: null, canonical: null, kind: null };
  }
  if (model.nodes.some((node) => node.id === requested)) {
    return { status: "found", requested, canonical: requested, kind: "node" };
  }
  if (model.tasks.some((task) => task.id === requested)) {
    return { status: "found", requested, canonical: requested, kind: "task" };
  }
  if (requested.startsWith("ticket:")) {
    const id = requested.slice("ticket:".length);
    if (model.tickets.some((ticket) => ticket.id === id)) {
      return { status: "found", requested, canonical: requested, kind: "ticket" };
    }
  }
  if (model.tickets.some((ticket) => ticket.id === requested)) {
    return { status: "found", requested, canonical: `ticket:${requested}`, kind: "ticket" };
  }
  const attempt = model.attempts.find((candidate) => candidate.token === requested
    || `attempt:${candidate.taskId}:${candidate.attemptNo === null ? "未记录" : String(candidate.attemptNo)}` === requested);
  if (attempt !== undefined) {
    return { status: "found", requested, canonical: attempt.token, kind: "attempt" };
  }
  return { status: "missing", requested, canonical: null, kind: null };
}

export const TIMELINE_MODULE_ID = "timeline" as const;
export const TIMELINE_EVIDENCE_VIEW_ID = "timeline.evidence" as const;

/** Stable cross-module intent. Step 12 owns the timeline receiver; this module only emits it. */
export function evidenceIntentUrl(intent: EvidenceIntent): string {
  const params = new URLSearchParams();
  params.set("tab", TIMELINE_MODULE_ID);
  params.set("view", TIMELINE_EVIDENCE_VIEW_ID);
  params.set("evidence", intent.kind);
  if (intent.nodeId !== null) params.set("node", intent.nodeId);
  if (intent.ticketId !== null) params.set("ticket", intent.ticketId);
  if (intent.attemptNo !== null) params.set("attempt", String(intent.attemptNo));
  if (intent.ref !== null) params.set("ref", intent.ref);
  return `/runs/${encodeURIComponent(intent.runId)}?${params.toString()}`;
}

function formatAuthority(result: EnumResult | undefined): { text: string; known: boolean } {
  if (result === undefined || result.state === "missing") return { text: "未记录", known: false };
  if (result.state === "unrecognized") return { text: `未识别（${result.raw}）`, known: false };
  return { text: `${result.display}（${result.raw}）`, known: true };
}

function emptyInspector(status: "none" | "missing", requested: string | null): InspectorModel {
  return {
    status, requested, kind: null, canonicalId: null, title: "", id: null, typeLabel: null, typeRaw: null,
    typeRecognized: null, statusText: "", statusKnown: false, roleText: "", taskId: null,
    dependencies: [], dependents: [], attemptsRecorded: false, attemptsMalformed: false, attempts: [],
    reviewMerge: [], allowedFilesRecorded: false, allowedFiles: [], evidence: [], timelineIntent: null,
  };
}

function rawRole(...raws: readonly unknown[]): string | null {
  for (const raw of raws) {
    const role = str(rec(raw)?.role);
    if (role !== null) return role;
  }
  return null;
}

function rawType(...raws: readonly unknown[]): string | null {
  for (const raw of raws) {
    const type = str(rec(raw)?.type);
    if (type !== null) return type;
  }
  return null;
}

const REVIEW_MERGE_FIELDS = [
  "review", "reviews", "review_result", "review_status", "review_verdict", "verdict",
  "merge", "merge_result", "merge_status", "merged", "merge_commit", "merge_sha",
] as const;

function formatFieldValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try { return JSON.stringify(value) ?? String(value); } catch { return String(value); }
}

function collectReviewMerge(raws: readonly unknown[]): InspectorField[] {
  const records = raws.map(rec).filter((item): item is Rec => item !== null);
  const fields: InspectorField[] = [];
  for (const field of REVIEW_MERGE_FIELDS) {
    for (const record of records) {
      const value = record[field];
      if (value !== undefined && value !== null) {
        fields.push({ field, value: formatFieldValue(value) });
        break;
      }
    }
  }
  return fields;
}

function collectAllowedFiles(raws: readonly unknown[]): { recorded: boolean; values: readonly string[] } {
  for (const raw of raws) {
    const value = rec(raw)?.allowed_files;
    if (Array.isArray(value)) return { recorded: true, values: value.filter((item): item is string => typeof item === "string") };
  }
  return { recorded: false, values: [] };
}

function collectAttempts(raws: readonly unknown[]): { recorded: boolean; malformed: boolean; items: readonly InspectorAttempt[] } {
  for (const raw of raws) {
    const value = rec(raw)?.attempts;
    if (value === undefined || value === null) continue;
    if (!Array.isArray(value)) return { recorded: false, malformed: true, items: [] };
    let malformed = false;
    const items: InspectorAttempt[] = [];
    value.forEach((item, index) => {
      const entry = rec(item);
      if (entry === null) {
        malformed = true;
        items.push({ attemptNo: null, outcome: null, startedAt: null, finishedAt: null });
        return;
      }
      const no = attemptNoOf(entry.attempt_no);
      items.push({
        attemptNo: no ?? (typeof entry.attempt_no === "number" ? String(entry.attempt_no) : null),
        outcome: str(entry.outcome),
        startedAt: str(entry.started_at),
        finishedAt: str(entry.finished_at),
      });
      void index;
    });
    return { recorded: true, malformed, items };
  }
  return { recorded: false, malformed: false, items: [] };
}

function evidenceKind(type: string | null): EvidenceKind {
  return type === "artifact" || type === "log" || type === "quarantine" || type === "probe" ? type : "timeline";
}

function collectEvidence(
  raws: readonly unknown[],
  context: Omit<EvidenceIntent, "kind" | "ref">,
): { evidence: readonly InspectorEvidence[]; timelineIntent: EvidenceIntent } {
  const timelineIntent: EvidenceIntent = { ...context, kind: "timeline", ref: null };
  const evidence: InspectorEvidence[] = [];
  const seen = new Set<string>();
  const add = (kind: EvidenceKind, ref: string | null, label: string): void => {
    const key = `${kind}\u0000${ref ?? ""}\u0000${label}`;
    if (seen.has(key)) return;
    seen.add(key);
    evidence.push({ kind, ref, label, intent: { ...context, kind, ref } });
  };
  for (const raw of raws) {
    const record = rec(raw);
    if (record === null) continue;
    if (Array.isArray(record.evidence)) {
      record.evidence.forEach((item, index) => {
        const entry = rec(item);
        if (entry === null) {
          if (typeof item === "string") add("timeline", null, item);
          return;
        }
        const type = str(entry.type);
        const ref = str(entry.ref);
        const summary = str(entry.summary);
        add(evidenceKind(type), ref, `${type ?? "证据"}${ref === null ? "" : ` · ${ref}`}${summary === null ? "" : ` — ${summary}`}${ref === null && summary === null && type === null ? `（证据项 ${index + 1}）` : ""}`);
      });
    }
    const addList = (field: "artifacts" | "logs" | "quarantine", kind: EvidenceKind, label: string): void => {
      const list = record[field];
      if (!Array.isArray(list)) return;
      list.forEach((item) => {
        if (typeof item === "string") { add(kind, item, `${label} · ${item}`); return; }
        const entry = rec(item);
        if (entry === null) return;
        const ref = str(entry.ref) ?? str(entry.path) ?? str(entry.file);
        const summary = str(entry.summary);
        add(kind, ref, `${label}${ref === null ? "" : ` · ${ref}`}${summary === null ? "" : ` — ${summary}`}`);
      });
    };
    addList("artifacts", "artifact", "产物");
    addList("logs", "log", "日志");
    addList("quarantine", "quarantine", "隔离记录");
    const logPath = str(record.log_path);
    if (logPath !== null) add("log", logPath, `日志 · ${logPath}`);
    const artifactPath = str(record.artifact_path);
    if (artifactPath !== null) add("artifact", artifactPath, `产物 · ${artifactPath}`);
  }
  return { evidence, timelineIntent };
}

function links(ids: readonly string[]): InspectorLink[] {
  return [...new Set(ids)].map((id) => ({ id, label: id }));
}

/** Pure inspector projection for the currently requested node/ticket/attempt. */
export function buildInspector(model: FlowModel, state: StateView | null, requested: string | null, runId: string): InspectorModel {
  const resolution = resolveSelection(model, requested);
  if (resolution.status === "none") return emptyInspector("none", null);
  if (resolution.status === "missing") return emptyInspector("missing", requested);
  const canonical = resolution.canonical as string;
  const kind = resolution.kind as "node" | "task" | "ticket" | "attempt";
  let node: GraphNodeView | null = null;
  let task: FlowTask | null = null;
  let ticket: FlowTicket | null = null;
  let attempt: FlowAttempt | null = null;
  let stateTask: StateTaskView | null = null;
  if (kind === "node") {
    node = model.nodes.find((candidate) => candidate.id === canonical) ?? null;
    task = model.tasks.find((candidate) => candidate.id === canonical) ?? null;
    stateTask = state?.tasks.find((candidate) => candidate.id === canonical) ?? null;
  } else if (kind === "task") {
    task = model.tasks.find((candidate) => candidate.id === canonical) ?? null;
    stateTask = state?.tasks.find((candidate) => candidate.id === canonical) ?? null;
  } else if (kind === "ticket") {
    ticket = model.tickets.find((candidate) => `ticket:${candidate.id}` === canonical) ?? null;
    task = ticket?.taskId === null || ticket?.taskId === undefined ? null : model.tasks.find((candidate) => candidate.id === ticket?.taskId) ?? null;
  } else {
    attempt = model.attempts.find((candidate) => candidate.token === canonical) ?? null;
    task = attempt === null ? null : model.tasks.find((candidate) => candidate.id === attempt?.taskId) ?? null;
  }
  if (node === null && task === null && ticket === null && attempt === null) return emptyInspector("missing", requested);
  let title = "";
  let id: string | null = null;
  let typeLabel: string | null = null;
  let typeRaw: string | null = null;
  let typeRecognized: boolean | null = null;
  let authority = { text: "未记录", known: false };
  let roleText = "未记录";
  let taskId: string | null = null;
  let raws: unknown[] = [];
  if (kind === "node" && node !== null) {
    title = node.label;
    id = node.id;
    typeLabel = node.typeRecognized ? node.type : `未识别类型（原始：${node.typeRaw ?? "缺失"}）`;
    typeRaw = node.typeRaw;
    typeRecognized = node.typeRecognized;
    authority = formatAuthority(stateTask?.status);
    roleText = node.role ?? (rawRole(node.raw) === null ? "未记录" : `未识别（${rawRole(node.raw)}）`);
    taskId = task?.id ?? (stateTask !== null ? node.id : null);
    raws = [stateTask?.raw, task?.raw, node.raw];
  } else if (kind === "task" && task !== null) {
    title = task.title;
    id = task.id;
    typeLabel = `任务项${task.kind === null ? "" : ` · ${task.kind}`}`;
    typeRaw = rawType(stateTask?.raw, task.raw) ?? "task";
    authority = formatAuthority(stateTask?.status);
    roleText = rawRole(task.raw, stateTask?.raw) ?? "未记录";
    taskId = task.id;
    raws = [stateTask?.raw, task.raw];
  } else if (kind === "ticket" && ticket !== null) {
    title = ticket.id;
    id = ticket.id;
    typeLabel = `票${ticket.kind === null ? "" : ` · ${ticket.kind}`}`;
    typeRaw = rawType(ticket.raw) ?? "ticket";
    authority = formatAuthority(ticket.status);
    roleText = ticket.role ?? rawRole(ticket.raw) ?? "未记录";
    taskId = ticket.taskId;
    raws = [ticket.raw];
  } else if (kind === "attempt" && attempt !== null) {
    title = `${attempt.taskId} · 尝试 #${attempt.attemptNo ?? "未记录"}`;
    id = attempt.token;
    typeLabel = "尝试";
    typeRaw = rawType(attempt.raw) ?? "attempt";
    authority = { text: attempt.outcome === null ? "未记录" : `尝试结果：${attempt.outcome}`, known: attempt.outcome !== null };
    roleText = rawRole(attempt.raw) ?? "未记录";
    taskId = attempt.taskId;
    raws = [attempt.raw];
  }
  if (task !== null && kind !== "node") {
    if (kind !== "task") raws = [...raws, task.raw];
    const relatedTickets = model.tickets.filter((candidate) => candidate.taskId === task?.id && candidate.id !== ticket?.id);
    raws = [...raws, ...relatedTickets.map((candidate) => candidate.raw)];
  }
  const dependencyIds: string[] = [];
  const dependentIds: string[] = [];
  const dependencyTask = task;
  if (dependencyTask !== null) {
    dependencyIds.push(...dependencyTask.deps, ...model.edges.filter((edge) => edge.to === dependencyTask.id).map((edge) => edge.from));
    dependentIds.push(...model.edges.filter((edge) => edge.from === dependencyTask.id).map((edge) => edge.to));
    dependentIds.push(...model.tasks.filter((candidate) => candidate.deps.includes(dependencyTask.id)).map((candidate) => candidate.id));
  } else if (node !== null) {
    dependencyIds.push(...model.edges.filter((edge) => edge.to === node?.id).map((edge) => edge.from));
    dependentIds.push(...model.edges.filter((edge) => edge.from === node?.id).map((edge) => edge.to));
  }
  const attempts = collectAttempts(raws);
  const allowed = collectAllowedFiles(raws);
  const context = {
    target: "timeline" as const,
    runId,
    nodeId: node?.id ?? taskId,
    ticketId: ticket?.id ?? null,
    attemptNo: ticket?.attemptNo ?? attempt?.attemptNo ?? null,
  };
  const evidence = collectEvidence(raws, context);
  return {
    status: "found",
    requested,
    kind,
    canonicalId: canonical,
    title,
    id,
    typeLabel,
    typeRaw,
    typeRecognized,
    statusText: authority.text,
    statusKnown: authority.known,
    roleText,
    taskId,
    dependencies: links(dependencyIds),
    dependents: links(dependentIds),
    attemptsRecorded: attempts.recorded,
    attemptsMalformed: attempts.malformed,
    attempts: attempts.items,
    reviewMerge: collectReviewMerge(raws),
    allowedFilesRecorded: allowed.recorded,
    allowedFiles: allowed.values,
    evidence: evidence.evidence,
    timelineIntent: evidence.timelineIntent,
  };
}

export function autoLayoutNodes(nodes: readonly Pick<GraphNodeView, "id">[]): Record<string, { readonly x: number; readonly y: number }> {
  const positions: Record<string, { readonly x: number; readonly y: number }> = {};
  nodes.forEach((node, index) => {
    positions[node.id] = { x: 48 + (index % 4) * 212, y: 42 + Math.floor(index / 4) * 112 };
  });
  return positions;
}
