import { NODE_TYPE_VALUES, ROLE_VALUES } from "./enums.ts";
import { isPlainRecord } from "./paths.ts";

export interface GraphNodeView {
  readonly id: string;
  readonly type: string;
  readonly typeRaw: string | null;
  readonly typeRecognized: boolean;
  readonly label: string;
  readonly role: string | null;
  readonly ticketKind: string | null;
  readonly raw: unknown;
}

export interface GraphEdgeView {
  readonly from: string;
  readonly to: string;
  readonly condition: string | null;
  readonly raw: unknown;
}

export interface GraphTaskView {
  readonly id: string;
  readonly title: string | null;
  readonly phase: string | null;
  readonly kind: string | null;
  readonly deps: readonly string[];
  readonly allowedFiles: readonly string[];
  readonly anchors: readonly string[];
  readonly raw: unknown;
}

export interface GraphView {
  readonly raw: unknown;
  readonly nodes: readonly GraphNodeView[];
  readonly edges: readonly GraphEdgeView[];
  readonly tasks: readonly GraphTaskView[];
  readonly playbooks: Readonly<Record<string, unknown>> | null;
  readonly templateFrozenAt: string | null;
  readonly taskGraphSealedAt: string | null;
  readonly warnings: readonly string[];
}

const KNOWN_NODE_TYPES: ReadonlySet<string> = new Set(NODE_TYPE_VALUES);
const KNOWN_ROLES: ReadonlySet<string> = new Set(ROLE_VALUES);

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function stringArray(value: unknown): readonly string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function emptyGraph(raw: unknown, warning: string): GraphView {
  return {
    raw, nodes: [], edges: [], tasks: [], playbooks: null,
    templateFrozenAt: null, taskGraphSealedAt: null, warnings: [warning],
  };
}

/**
 * Pure graph.json projection. Actual files keep nodes/edges/playbooks under
 * `workflow`; flat inputs are tolerated for forward-compatible reads.
 */
export function projectGraph(raw: unknown): GraphView {
  if (!isPlainRecord(raw)) return emptyGraph(raw, "graph 不是普通对象");
  const warnings: string[] = [];
  let workflow: Readonly<Record<string, unknown>> | null = null;
  if (raw.workflow !== undefined) {
    if (isPlainRecord(raw.workflow)) workflow = raw.workflow;
    else warnings.push("graph.workflow 不是对象");
  } else {
    warnings.push("graph.workflow 缺失");
  }
  const sourceNodes = workflow !== null && "nodes" in workflow ? workflow.nodes : raw.nodes;
  const sourceEdges = workflow !== null && "edges" in workflow ? workflow.edges : raw.edges;
  const sourcePlaybooks = workflow !== null && "playbooks" in workflow ? workflow.playbooks : raw.playbooks;
  const nodes: GraphNodeView[] = [];
  if (sourceNodes !== undefined && !Array.isArray(sourceNodes)) warnings.push("graph nodes 不是数组");
  if (Array.isArray(sourceNodes)) {
    sourceNodes.forEach((item, index) => {
      if (!isPlainRecord(item)) { warnings.push(`graph.nodes[${index}] 不是对象，已跳过`); return; }
      if (typeof item.id !== "string" || item.id.length === 0) {
        warnings.push(`graph.nodes[${index}] 缺少 id，已跳过`); return;
      }
      const typeRaw = typeof item.type === "string" ? item.type : null;
      const typeRecognized = typeRaw !== null && KNOWN_NODE_TYPES.has(typeRaw);
      const type = typeRecognized ? typeRaw as string : "unknown";
      const rawLabel = text(item.label);
      const label = rawLabel ?? (typeRecognized ? type : item.id) ?? item.id;
      nodes.push({
        id: item.id, type, typeRaw, typeRecognized, label,
        role: typeof item.role === "string" && KNOWN_ROLES.has(item.role) ? item.role : null,
        ticketKind: text(item.ticket_kind), raw: item,
      });
    });
  } else if (sourceNodes === undefined) {
    warnings.push("graph 节点区缺失");
  }
  const edges: GraphEdgeView[] = [];
  if (sourceEdges !== undefined && !Array.isArray(sourceEdges)) warnings.push("graph edges 不是数组");
  if (Array.isArray(sourceEdges)) {
    sourceEdges.forEach((item, index) => {
      if (!isPlainRecord(item) || typeof item.from !== "string" || !item.from || typeof item.to !== "string" || !item.to) {
        warnings.push(`graph.edges[${index}] 缺少端点，已跳过`); return;
      }
      edges.push({ from: item.from, to: item.to, condition: text(item.condition), raw: item });
    });
  } else if (sourceEdges === undefined) {
    warnings.push("graph 边区缺失");
  }
  const tasks: GraphTaskView[] = [];
  if (raw.tasks !== undefined && !Array.isArray(raw.tasks)) warnings.push("graph.tasks 不是数组");
  if (Array.isArray(raw.tasks)) {
    raw.tasks.forEach((item, index) => {
      if (!isPlainRecord(item) || typeof item.id !== "string" || item.id.length === 0) {
        warnings.push(`graph.tasks[${index}] 缺少 id，已跳过`); return;
      }
      tasks.push({
        id: item.id, title: text(item.title), phase: text(item.phase), kind: text(item.kind),
        deps: stringArray(item.deps), allowedFiles: stringArray(item.allowed_files),
        anchors: stringArray(item.anchors), raw: item,
      });
    });
  } else if (raw.tasks === undefined) {
    warnings.push("graph.tasks 缺失");
  }
  let playbooks: Readonly<Record<string, unknown>> | null = null;
  if (isPlainRecord(sourcePlaybooks)) playbooks = { ...sourcePlaybooks };
  else if (sourcePlaybooks !== undefined) warnings.push("graph.playbooks 不是对象");
  return {
    raw, nodes, edges, tasks, playbooks,
    templateFrozenAt: text(raw.template_frozen_at),
    taskGraphSealedAt: text(raw.task_graph_sealed_at),
    warnings,
  };
}
