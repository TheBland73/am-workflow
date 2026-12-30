import type { GraphEdgeView, GraphNodeView } from "../../core/run/index.ts";
import { nodeTone, type NodeTone } from "./layout.ts";
import type { FlowModel, FlowTask } from "./model.ts";

/**
 * Simplified workflow projection shown on the flow page.
 *
 * - `verify` nodes are folded into the work node they guard (input/output checks
 *   stay part of that step instead of becoming cards of their own).
 * - A `decision` node with a single entry is folded into its predecessor: its
 *   outgoing conditions (pass / fail / revise …) become labelled edges.
 * - Disconnected nodes are hidden.
 * - Three or more work nodes with the same predecessor and successor set are
 *   parallel siblings and render as one grouped node whose status is aggregated.
 */
export interface DiagramNode {
  readonly id: string;
  readonly label: string;
  readonly meta: string;
  readonly tone: NodeTone;
  readonly statusText: string;
  readonly statusKnown: boolean;
  /** Raw graph node ids represented by this card. */
  readonly rawIds: readonly string[];
  /** Tasks that ran on (any of) the represented nodes. */
  readonly taskIds: readonly string[];
  readonly grouped: boolean;
}

export interface DiagramEdge {
  readonly from: string;
  readonly to: string;
  readonly condition: string | null;
}

export interface FlowDiagram {
  readonly nodes: readonly DiagramNode[];
  readonly edges: readonly DiagramEdge[];
  /** Resolves any raw or display node id to the card that shows it. */
  readonly alias: Readonly<Record<string, string>>;
}

interface WorkEdge {
  from: string;
  to: string;
  condition: string | null;
}

interface Track {
  readonly id: string;
  readonly root: GraphNodeView;
  readonly rawIds: string[];
  readonly order: number;
}

function unique<T>(values: readonly T[]): T[] {
  return [...new Set(values)];
}

function cmp(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

export function phaseLabel(phase: string | null): string {
  if (phase === null || phase.trim().length === 0) return "未标注阶段";
  const value = phase.trim();
  const tPhase = /^T(\d+)$/i.exec(value);
  if (tPhase !== null) return `Phase ${Number(tPhase[1])}`;
  if (/^\d+$/.test(value)) return `Phase ${value}`;
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function humanizeId(id: string): string {
  const stem = id.replace(/^N_/, "").replace(/_(execute|verify|audit)$/, "").replace(/_/g, " ").trim();
  if (stem.length === 0) return id;
  return stem.charAt(0).toUpperCase() + stem.slice(1);
}

function record(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Readonly<Record<string, unknown>>
    : null;
}

function entryNodeOf(raw: unknown): string | null {
  const value = record(raw)?.entry_node;
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** Aggregates authority status text across the raw nodes a card represents. */
function aggregateStatus(
  model: FlowModel,
  rawIds: readonly string[],
): { text: string; known: boolean } {
  const counts = new Map<string, number>();
  for (const id of rawIds) {
    const status = model.nodeStatuses[id];
    if (status?.known !== true) continue;
    counts.set(status.text, (counts.get(status.text) ?? 0) + 1);
  }
  if (counts.size === 0) return { text: "未记录", known: false };
  if (counts.size === 1) return { text: [...counts.keys()][0] ?? "未记录", known: true };
  const parts = [...counts.entries()].sort((a, b) => cmp(a[0], b[0])).map(([text, count]) => `${text} ×${count}`);
  return { text: parts.join(" · "), known: true };
}

function dominantTone(nodes: readonly GraphNodeView[]): NodeTone {
  const counts = new Map<NodeTone, number>();
  for (const node of nodes) {
    const tone = nodeTone(node);
    counts.set(tone, (counts.get(tone) ?? 0) + 1);
  }
  let best: NodeTone = "unknown";
  let bestCount = -1;
  for (const [tone, count] of counts) {
    if (count > bestCount) { best = tone; bestCount = count; }
  }
  return best;
}

export function buildFlowDiagram(model: FlowModel): FlowDiagram {
  const nodeById = new Map<string, GraphNodeView>();
  const orderOf = new Map<string, number>();
  model.nodes.forEach((node, index) => {
    if (!nodeById.has(node.id)) {
      nodeById.set(node.id, node);
      orderOf.set(node.id, index);
    }
  });
  const edges: GraphEdgeView[] = model.edges.filter((edge) => nodeById.has(edge.from) && nodeById.has(edge.to));
  const ins = new Map<string, GraphEdgeView[]>();
  const outs = new Map<string, GraphEdgeView[]>();
  for (const edge of edges) {
    ins.set(edge.to, [...(ins.get(edge.to) ?? []), edge]);
    outs.set(edge.from, [...(outs.get(edge.from) ?? []), edge]);
  }
  const typeOf = (id: string): string => nodeById.get(id)?.type ?? "";
  const isWork = (id: string): boolean => {
    const type = typeOf(id);
    return type !== "verify" && type !== "start" && type !== "end" && type !== "decision";
  };

  // 1. Fold every verify node into the work node it guards.
  const verifyIds = model.nodes.filter((node) => node.type === "verify").map((node) => node.id);
  const owners = new Map<string, string | null>();
  const resolveOwner = (verifyId: string, visiting: Set<string>): string | null => {
    if (owners.has(verifyId)) return owners.get(verifyId) ?? null;
    if (visiting.has(verifyId)) return null;
    visiting.add(verifyId);
    const sources = unique((ins.get(verifyId) ?? []).map((edge) => edge.from).filter((id) => id !== verifyId));
    const targets = unique((outs.get(verifyId) ?? []).map((edge) => edge.to).filter((id) => id !== verifyId));
    let owner: string | null = null;
    if (sources.length === 1 && isWork(sources[0]!)) owner = sources[0]!;
    else if (targets.length === 1 && isWork(targets[0]!)) owner = targets[0]!;
    else if (sources.length === 1 && typeOf(sources[0]!) === "verify") owner = resolveOwner(sources[0]!, visiting);
    else if (targets.length === 1 && typeOf(targets[0]!) === "verify") owner = resolveOwner(targets[0]!, visiting);
    owners.set(verifyId, owner);
    return owner;
  };
  for (const id of verifyIds) resolveOwner(id, new Set());

  const tracks: Track[] = [];
  const trackById = new Map<string, Track>();
  const rawToTrack = new Map<string, string>();
  for (const node of model.nodes) {
    if (node.type === "verify") continue;
    if (trackById.has(node.id)) continue;
    const track: Track = { id: node.id, root: node, rawIds: [node.id], order: orderOf.get(node.id) ?? 0 };
    tracks.push(track);
    trackById.set(track.id, track);
    rawToTrack.set(node.id, track.id);
  }
  for (const verifyId of verifyIds) {
    const owner = owners.get(verifyId) ?? null;
    const ownerTrack = owner === null ? undefined : trackById.get(owner);
    const node = nodeById.get(verifyId)!;
    if (ownerTrack !== undefined) {
      ownerTrack.rawIds.push(verifyId);
      rawToTrack.set(verifyId, ownerTrack.id);
    } else {
      const track: Track = { id: verifyId, root: node, rawIds: [verifyId], order: orderOf.get(verifyId) ?? 0 };
      tracks.push(track);
      trackById.set(track.id, track);
      rawToTrack.set(verifyId, track.id);
    }
  }
  tracks.sort((a, b) => a.order - b.order);

  const dedupe = (list: readonly WorkEdge[]): WorkEdge[] => {
    const seen = new Set<string>();
    const result: WorkEdge[] = [];
    for (const edge of list) {
      const key = `${edge.from}\u0000${edge.to}\u0000${edge.condition ?? ""}`;
      if (seen.has(key)) continue;
      seen.add(key);
      result.push(edge);
    }
    return result;
  };
  let workEdges: WorkEdge[] = [];
  for (const edge of edges) {
    const from = rawToTrack.get(edge.from);
    const to = rawToTrack.get(edge.to);
    if (from === undefined || to === undefined) continue;
    if (from === to) {
      if (edge.from === edge.to) workEdges.push({ from, to, condition: edge.condition });
      continue;
    }
    workEdges.push({ from, to, condition: edge.condition });
  }
  workEdges = dedupe(workEdges);

  // 2. Fold single-entry decision nodes into their predecessor; carry branch labels.
  const removed = new Set<string>();
  const alias: Record<string, string> = {};
  for (const [id, trackId] of rawToTrack) alias[id] = trackId;
  const routerTracks = tracks.filter((track) => track.root.type === "decision");
  for (const router of routerTracks) {
    if (removed.has(router.id)) continue;
    const incoming = workEdges.filter((edge) => edge.to === router.id && edge.from !== router.id);
    const outgoing = workEdges.filter((edge) => edge.from === router.id && edge.to !== router.id);
    const sources = unique(incoming.map((edge) => edge.from));
    if (sources.length !== 1 || outgoing.length === 0) continue;
    const source = sources[0]!;
    const rerouted: WorkEdge[] = [];
    for (const enter of incoming) {
      for (const leave of outgoing) {
        rerouted.push({
          from: source,
          to: leave.to,
          condition: leave.condition ?? enter.condition ?? null,
        });
      }
    }
    workEdges = dedupe([
      ...workEdges.filter((edge) => edge.from !== router.id && edge.to !== router.id),
      ...rerouted,
    ]);
    removed.add(router.id);
    for (const raw of router.rawIds) alias[raw] = source;
  }

  // 3. Drop disconnected nodes (noise such as unwired fixers).
  const linked = new Set<string>();
  for (const edge of workEdges) {
    linked.add(edge.from);
    linked.add(edge.to);
  }
  const hasEdges = workEdges.length > 0;
  const active = tracks.filter((track) => !removed.has(track.id) && (!hasEdges || linked.has(track.id)));
  const activeIds = new Set(active.map((track) => track.id));

  // 4. Group parallel siblings (same predecessor set, same successor set, >= 3).
  const predsOf = (id: string): string[] => unique(workEdges.filter((edge) => edge.to === id && edge.from !== id).map((edge) => edge.from)).sort(cmp);
  const succsOf = (id: string): string[] => unique(workEdges.filter((edge) => edge.from === id && edge.to !== id).map((edge) => edge.to)).sort(cmp);
  const buckets = new Map<string, Track[]>();
  for (const track of active) {
    const type = track.root.type;
    if (type === "start" || type === "end" || type === "decision") continue;
    const preds = predsOf(track.id);
    const succs = succsOf(track.id);
    if (preds.length === 0 || succs.length === 0) continue;
    const signature = `${preds.join(",")}|${succs.join(",")}`;
    buckets.set(signature, [...(buckets.get(signature) ?? []), track]);
  }
  const groupedAt = new Map<string, Track[]>(); // first track id -> members
  const memberOf = new Map<string, string>(); // track id -> group's first track id
  for (const members of buckets.values()) {
    if (members.length < 3) continue;
    groupedAt.set(members[0]!.id, members);
    for (const member of members.slice(1)) memberOf.set(member.id, members[0]!.id);
  }

  // 5. Tasks that ran on each track (tickets + attempt entry nodes).
  const trackTasks = new Map<string, Set<string>>();
  const addTask = (rawNodeId: string | null, taskId: string | null): void => {
    if (rawNodeId === null || taskId === null) return;
    const track = rawToTrack.get(rawNodeId);
    if (track === undefined || !activeIds.has(track)) return;
    const set = trackTasks.get(track) ?? new Set<string>();
    set.add(taskId);
    trackTasks.set(track, set);
  };
  for (const ticket of model.tickets) addTask(ticket.nodeId, ticket.taskId);
  for (const attempt of model.attempts) addTask(entryNodeOf(attempt.raw), attempt.taskId);
  for (const task of model.tasks) {
    if (rawToTrack.has(task.id) && activeIds.has(rawToTrack.get(task.id)!)) addTask(task.id, task.id);
  }
  const taskById = new Map(model.tasks.map((task) => [task.id, task] as const));
  const orderedTasks = (ids: Iterable<string>): string[] => {
    const wanted = new Set(ids);
    return model.tasks.filter((task) => wanted.has(task.id)).map((task) => task.id);
  };
  const trackTaskIds = (track: Track): string[] => orderedTasks(trackTasks.get(track.id) ?? []);

  // 6. Materialise diagram nodes in track order (groups take their first member's place).
  const displayNodes: DiagramNode[] = [];
  const labelCounts = new Map<string, number>();
  for (const track of active) {
    if (memberOf.has(track.id)) continue;
    const label = track.root.label.length > 0 ? track.root.label : track.root.id;
    labelCounts.set(label, (labelCounts.get(label) ?? 0) + 1);
  }
  const displayOfTrack = new Map<string, string>();
  for (const track of active) {
    if (memberOf.has(track.id)) continue;
    const members = groupedAt.get(track.id);
    if (members !== undefined) {
      const rawIds = members.flatMap((member) => member.rawIds);
      const taskIds = orderedTasks(members.flatMap((member) => trackTaskIds(member)));
      const phases = new Set(taskIds.map((id) => taskById.get(id)?.phase ?? null).filter((value): value is string => value !== null));
      const roles = new Set(members.map((member) => member.root.role).filter((value): value is string => value !== null));
      let label: string;
      if (taskIds.length > 0 && phases.size === 1) label = phaseLabel([...phases][0]!);
      else if (roles.size === 1) label = ([...roles][0] as string).charAt(0).toUpperCase() + ([...roles][0] as string).slice(1);
      else label = `并行节点 ×${members.length}`;
      const status = aggregateStatus(model, rawIds);
      const id = `group:${members.map((member) => member.id).sort(cmp).join(",")}`;
      displayNodes.push({
        id,
        label,
        meta: `${members.length} 个并行节点`,
        tone: dominantTone(members.map((member) => member.root)),
        statusText: status.text,
        statusKnown: status.known,
        rawIds,
        taskIds,
        grouped: true,
      });
      for (const member of members) {
        displayOfTrack.set(member.id, id);
        for (const raw of member.rawIds) alias[raw] = id;
      }
      continue;
    }
    const root = track.root;
    const baseLabel = root.label.length > 0 ? root.label : root.id;
    const label = (labelCounts.get(baseLabel) ?? 0) > 1 ? humanizeId(root.id) : baseLabel;
    const status = aggregateStatus(model, track.rawIds);
    const typeLabel = root.typeRecognized ? root.type : `未识别类型（${root.typeRaw ?? "缺失"}）`;
    displayNodes.push({
      id: track.id,
      label,
      meta: `${typeLabel}${root.role === null ? "" : ` · ${root.role}`}`,
      tone: nodeTone(root),
      statusText: status.text,
      statusKnown: status.known,
      rawIds: track.rawIds,
      taskIds: trackTaskIds(track),
      grouped: false,
    });
    displayOfTrack.set(track.id, track.id);
  }
  const displayIds = new Set(displayNodes.map((node) => node.id));
  for (const raw of Object.keys(alias)) {
    const display = displayOfTrack.get(alias[raw]!);
    if (display !== undefined) alias[raw] = display;
  }
  for (const node of displayNodes) alias[node.id] = node.id;

  // 7. Remap edges onto displayed cards.
  const displayEdges: DiagramEdge[] = [];
  const edgeKeys = new Set<string>();
  for (const edge of workEdges) {
    const from = displayOfTrack.get(edge.from);
    const to = displayOfTrack.get(edge.to);
    if (from === undefined || to === undefined || !displayIds.has(from) || !displayIds.has(to)) continue;
    const key = `${from}\u0000${to}\u0000${edge.condition ?? ""}`;
    if (edgeKeys.has(key)) continue;
    edgeKeys.add(key);
    displayEdges.push({ from, to, condition: edge.condition });
  }

  // 8. Cards without an authority status show useful derived context instead:
  //    task completion for work nodes, upstream/downstream counts for control nodes.
  const inDegree = new Map<string, number>();
  const outDegree = new Map<string, number>();
  for (const edge of displayEdges) {
    outDegree.set(edge.from, (outDegree.get(edge.from) ?? 0) + 1);
    inDegree.set(edge.to, (inDegree.get(edge.to) ?? 0) + 1);
  }
  const fallbackStatus = (node: DiagramNode): string => {
    if (node.taskIds.length > 0) {
      let known = 0;
      let done = 0;
      for (const id of node.taskIds) {
        const status = taskById.get(id)?.status;
        if (status?.state !== "known") continue;
        known += 1;
        if (status.value === "DONE") done += 1;
      }
      if (known === 0) return `任务 ${node.taskIds.length} 项`;
      return `${done}/${node.taskIds.length} 完成`;
    }
    return `上游 ${inDegree.get(node.id) ?? 0} · 下游 ${outDegree.get(node.id) ?? 0}`;
  };
  const nodes = displayNodes.map((node) =>
    node.statusKnown ? node : { ...node, statusText: fallbackStatus(node) },
  );

  return { nodes, edges: displayEdges, alias };
}

export function diagramNodeIdFor(diagram: FlowDiagram, requested: string | null): string | null {
  if (requested === null) return null;
  const mapped = diagram.alias[requested];
  if (mapped === undefined) return null;
  return diagram.nodes.some((node) => node.id === mapped) ? mapped : null;
}

export interface DiagramDependency {
  readonly id: string;
  readonly label: string;
  readonly condition: string | null;
}

/** Predecessor cards of a diagram node, with their branch conditions merged. */
export function diagramDependencies(diagram: FlowDiagram, nodeId: string): DiagramDependency[] {
  const bySource = new Map<string, { label: string; conditions: string[] }>();
  for (const edge of diagram.edges) {
    if (edge.to !== nodeId || edge.from === nodeId) continue;
    const source = diagram.nodes.find((node) => node.id === edge.from);
    if (source === undefined) continue;
    const entry = bySource.get(source.id) ?? { label: source.label, conditions: [] };
    if (edge.condition !== null && !entry.conditions.includes(edge.condition)) entry.conditions.push(edge.condition);
    bySource.set(source.id, entry);
  }
  return [...bySource.entries()].map(([id, entry]) => ({
    id,
    label: entry.label,
    condition: entry.conditions.length > 0 ? entry.conditions.join(" / ") : null,
  }));
}

/** Cards whose execution produced the given task. */
export function diagramNodesForTask(diagram: FlowDiagram, taskId: string): DiagramNode[] {
  return diagram.nodes.filter((node) => node.taskIds.includes(taskId));
}

export function taskTitle(task: FlowTask): string {
  return task.title.length > 0 ? task.title : task.id;
}
