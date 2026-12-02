/** 计划页的派生换算层：查询结果 / 任务列表 → 画布要的列、卡、边、徽标、阶段格。
 *
 *  这里只做「输入 → 视图模型」的纯计算：不取数、不订阅、不建 state。
 *  useQuery / useMutation 与全部交互状态仍在 PlanPage（键与缓存只有一份），
 *  所以本文件的每个函数都能脱离 React 直接单测（derive.spec.ts）。
 */
import type {
  ArtifactRecord,
  Gate,
  Node,
  PlanEdge,
  PlanNode,
  PlanSnapshot,
  PlanTask,
  PlanValidationError,
  TeamAssignment,
} from "../../api/types";
import { nodeStatusTone, type Tone } from "../../ui/mac/run-format";
import type {
  CanvasEdge,
  CanvasNode,
  Point,
  RunNodeBadge,
} from "../../ui/mac/graph/plan-canvas";
import { FAMILY_ORDER, nodeFamily, type NodeFamily } from "../../ui/mac/graph/node-visual";
import { stageEdges, type MemberTone, type StageCell } from "../../ui/mac/graph/stage-view";
import { ROLE_LABEL, savedLayout } from "./format";
import { type ColumnTask, type GraphColumn, type GraphTask } from "./columns";

/* ------------------------------------------------------------------ */
/* 颜色：校验 / 运行叠加层 → 任务色                                     */
/* ------------------------------------------------------------------ */

/** 计划态：只有校验出错标红；快照校验通过时其余任务算落地。 */
export function toneMapper(errorUids: Set<string>, snapshotOk: boolean): (uid: string) => Tone {
  return (uid) => {
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };
}

/** 运行叠加层：task_uid → 运行态 tone。dev_<uid> 节点的 config.task_uid 是唯一桥。 */
export function runToneMap(nodes: Node[] | undefined): Map<string, Tone> {
  const map = new Map<string, Tone>();
  for (const node of nodes ?? []) {
    const uid = (node.config as { task_uid?: string } | null | undefined)?.task_uid;
    if (uid) map.set(uid, nodeStatusTone(node.status));
  }
  return map;
}

/** 运行色优先；没跑到的任务再退回校验色 —— 同一张画布，只换染色不改结构。 */
export function runToneMapper(
  runTone: Map<string, Tone>,
  errorUids: Set<string>,
  snapshotOk: boolean,
): (uid: string) => Tone {
  return (uid) => {
    const tone = runTone.get(uid);
    if (tone) return tone;
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };
}

/** 任务行 / 左栏卡上的版本号。历史回看是另一份只读快照，没有「当前版本」可谈，
 *  所以只读时留空，避免把今天的 v7 印在昨天的快照上。 */
export function versionLabels(tasks: PlanTask[], readOnly: boolean): Map<string, string> {
  const map = new Map<string, string>();
  if (readOnly) return map;
  tasks.forEach((task) => map.set(task.task_uid, task.version_label));
  return map;
}

/* ------------------------------------------------------------------ */
/* 列 → 任务卡 / 依赖边                                                */
/* ------------------------------------------------------------------ */

export function buildCanvasNodes(columns: GraphColumn[], overlayRunId: string): CanvasNode[] {
  return columns.flatMap((column) =>
    column.tasks.map((task) => ({
      uid: task.uid,
      title: task.title,
      meta: ROLE_LABEL[task.role],
      /* 任务卡也按角色上色：dev 是执行色、test/review 是校验金、design/pm 是计划蓝 */
      roleKey: task.role,
      effort: task.effort,
      badge: task.uid,
      phase: column.key,
      phaseTitle: column.title,
      phaseIndex: column.index,
      /* 计划态：只有校验出错的任务标红，其余保持中性白卡（校验通过全染绿反而没信息）；
         运行叠加态：直接把运行状态色透到卡片上。 */
      tone: overlayRunId || task.tone === "bad" ? task.tone : "idle",
      done: task.tone === "ok",
      critical: task.critical,
    })),
  );
}

export function buildCanvasEdges(tasks: ColumnTask[], criticalPath: string[]): CanvasEdge[] {
  const known = new Set(tasks.map((task) => task.task_uid));
  const edges: CanvasEdge[] = [];
  tasks.forEach((task) => {
    task.deps.forEach((dep) => {
      if (!known.has(dep)) return;
      edges.push({ from: dep, to: task.task_uid, critical: criticalPath.includes(task.task_uid) });
    });
  });
  return edges;
}

/* ------------------------------------------------------------------ */
/* 运行节点 ↔ 计划节点                                                 */
/* ------------------------------------------------------------------ */

/** 运行节点 ↔ 计划节点对位表：dev 节点自带 config.node_uid（提交时写进 config），
 *  其余按类型对位（QA 门 ↔ verify、交叉判定 ↔ review、验收门 ↔ gate_accept）。
 *  对不上的节点没有结果行 —— 编排行只画它真的跑过的东西。 */
export function buildRunNodeOf(nodes: Node[] | undefined, planNodes: PlanNode[]): Map<string, Node> {
  const rows = nodes ?? [];
  const map = new Map<string, Node>();
  if (rows.length === 0) return map;
  for (const row of rows) {
    const uid = (row.config as { node_uid?: string } | null | undefined)?.node_uid;
    if (uid && !map.has(uid)) map.set(uid, row);
  }
  const verify = rows.find((row) => row.type === "VERIFY");
  const review = rows.find((row) => row.node_key === "review");
  const gate = rows.find((row) => row.type === "HUMAN_GATE");
  for (const planNode of planNodes) {
    if (map.has(planNode.node_uid)) continue;
    if (planNode.type_key === "judge.sqa" && verify) map.set(planNode.node_uid, verify);
    else if (planNode.type_key === "judge.senior" && review) map.set(planNode.node_uid, review);
    else if (planNode.type_key === "human.gate" && gate) map.set(planNode.node_uid, gate);
  }
  return map;
}

/** 节点卡左上角的徽标：状态 / 上下文长度 / 轮次耗时 / 产物类型 / 失败原因。 */
export function buildRunBadges(
  nodeOf: Map<string, Node>,
  artifacts: ArtifactRecord[],
): Record<string, RunNodeBadge> {
  const out: Record<string, RunNodeBadge> = {};
  for (const [uid, row] of nodeOf) {
    const attempt = row.attempt;
    const ms =
      attempt?.started_at && attempt.finished_at
        ? Math.max(0, new Date(attempt.finished_at).getTime() - new Date(attempt.started_at).getTime())
        : undefined;
    const artifact = artifacts.find((item) => item.created_by_node === row.node_key);
    out[uid] = {
      status: row.status,
      tokens: attempt ? attempt.tokens_in + attempt.tokens_out : undefined,
      ms,
      artifact: artifact ? artifact.kind : undefined,
      note: attempt?.error || undefined,
    };
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* 节点卡 / 节点边                                                     */
/* ------------------------------------------------------------------ */

export interface RoleNames {
  byKey: Map<string, string>;
  byType: Map<string, string>;
}

export function buildRoleNames(roles: readonly { role_key: string; name: string; node_type: string }[] | undefined): RoleNames {
  const byKey = new Map<string, string>();
  const byType = new Map<string, string>();
  (roles ?? []).forEach((role) => {
    byKey.set(role.role_key, role.name);
    if (!byType.has(role.node_type)) byType.set(role.node_type, role.name);
  });
  return { byKey, byType };
}

export function buildNodeOfTask(tasks: ColumnTask[]): Map<string, string> {
  const map = new Map<string, string>();
  tasks.forEach((task) => {
    const uid = (task as PlanTask & { node_uid?: string | null }).node_uid;
    if (uid) map.set(task.task_uid, uid);
  });
  return map;
}

/** 任务 → 所在列（阶段），节点卡靠它决定落在哪一列。 */
export function buildColumnOfTask(columns: GraphColumn[]): Map<string, { key: string; title: string; index: number }> {
  const map = new Map<string, { key: string; title: string; index: number }>();
  columns.forEach((column) => {
    column.tasks.forEach((task) => {
      map.set(task.uid, { key: column.key, title: column.title, index: column.index });
    });
  });
  return map;
}

export interface NodeCardInput {
  planNodes: PlanNode[];
  columnTasks: GraphTask[];
  nodeOfTask: Map<string, string>;
  columnOfTask: Map<string, { key: string; title: string; index: number }>;
  lastColumn: GraphColumn | undefined;
  overlayRunId: string;
  openNodes: string[];
  versionOf: Map<string, string>;
  roleNames: RoleNames;
  /** useTeamAssign 的两张表：node_uid → 分配行、model_id → 短名。 */
  team: {
    assignmentByNode: Map<string, TeamAssignment>;
    modelLabelById: Map<number, string>;
  };
}

/** 一个节点恰好一张卡：卡落在该节点第一个任务所在的列，
 *  没任务的新节点落在最后一列 —— 按列展开会同一节点在每列各画一次。 */
export function buildNodeCards(input: NodeCardInput): CanvasNode[] {
  const {
    planNodes, columnTasks, nodeOfTask, columnOfTask, lastColumn,
    overlayRunId, openNodes, versionOf, roleNames, team,
  } = input;
  return planNodes.map((node) => {
    const members = columnTasks.filter((task) => nodeOfTask.get(task.uid) === node.node_uid);
    const home = members.length
      ? columnOfTask.get(members[0].uid)
      : lastColumn
        ? { key: lastColumn.key, title: lastColumn.title, index: lastColumn.index }
        : undefined;
    const bad = members.some((task) => task.tone === "bad");
    const ok = members.length > 0 && members.every((task) => task.tone === "ok");
    const live = members.some((task) => task.tone === "run" || task.tone === "wait");
    const open = openNodes.includes(node.node_uid);
    /* 后端的 role_key 已是有效角色；老响应没有时按 type_key 的默认角色兜底。 */
    const roleName = (node.role_key ? roleNames.byKey.get(node.role_key) : undefined)
      ?? roleNames.byType.get(node.type_key)
      ?? node.role_key
      ?? "";
    const assigned = team.assignmentByNode.get(node.node_uid);
    const assignedName = assigned && assigned.model_id != null
      ? team.modelLabelById.get(assigned.model_id) ?? assigned.model_name ?? ""
      : "";
    /* 有分配就把模型短名顶到最前面（卡片只有 176px，尾巴会被省略号吃掉），
       display_name 超长截断到 10 字，别把角色和任务数挤没 */
    const modelShort = assignedName
      ? `${assignedName.length > 10 ? `${assignedName.slice(0, 10)}…` : assignedName} · `
      : "";
    const baseMeta = `${roleName ? `${roleName} · ` : ""}${node.task_count} 任务 · v${node.latest_version ?? "1.0.0"}`;
    return {
      uid: `node:${node.node_uid}`,
      title: node.name,
      meta: `${modelShort}${baseMeta}`,
      /* 家族视觉：type_key 决定颜色 / 图标 / 小标签，role_key 兜底 */
      typeKey: node.type_key,
      roleKey: node.role_key,
      description: node.description ?? "",
      open,
      tasks: open
        ? members.map((task) => ({
            uid: task.uid,
            title: task.title,
            version: versionOf.get(task.uid),
          }))
        : undefined,
      badge: node.node_uid,
      phase: home?.key ?? "all",
      phaseTitle: home?.title ?? "",
      phaseIndex: home?.index ?? 1,
      /* 计划还没跑：只有校验出错标红，其余中性 —— 全绿等于没有状态 */
      tone: bad ? "bad" : overlayRunId ? (ok ? "ok" : live ? "run" : "idle") : "idle",
      done: ok,
      critical: members.some((task) => task.critical),
    };
  });
}

/** 画布从左到右按阶段顺序，节点卡也跟着排，避免 N3 跑到 N4 前面。 */
export function sortNodeCards(cards: CanvasNode[]): CanvasNode[] {
  return [...cards].sort((a, b) => a.phaseIndex - b.phaseIndex);
}

export function buildNodeEdges(
  tasks: ColumnTask[],
  nodeOfTask: Map<string, string>,
  criticalPath: string[],
): CanvasEdge[] {
  const seen = new Set<string>();
  const edges: CanvasEdge[] = [];
  tasks.forEach((task) => {
    const to = nodeOfTask.get(task.task_uid);
    if (!to) return;
    task.deps.forEach((dep) => {
      const from = nodeOfTask.get(dep);
      if (!from || from === to) return;
      const key = `${from}->${to}`;
      if (seen.has(key)) return;
      seen.add(key);
      edges.push({ from: `node:${from}`, to: `node:${to}`, critical: criticalPath.includes(task.task_uid) });
    });
  });
  return edges;
}

/** 后端编译出的边优先（带 kind：扇出 / 汇聚 / 返工 / 驳回 / 通过）；
 *  编译边没覆盖到的节点对，再按任务依赖补一条纯 flow —— 手工加一条边时
 *  不能把其余「还没编译进图」的依赖线全弄丢。端点必须落在画布上确实存在的
 *  节点卡上，否则会拉出一条指向 (0,0) 的杂线。 */
export function buildGraphEdges(
  planEdges: PlanEdge[],
  nodeEdges: CanvasEdge[],
  cards: CanvasNode[],
): CanvasEdge[] {
  const known = new Set(cards.map((card) => card.uid));
  /* 同一对节点可能同时有 flow 与 rework，但同类型重复只画一次（后端重编译时会有旧边残留） */
  const seen = new Set<string>();
  /* 编译边已经覆盖的节点对：同一对不再补依赖线，否则一根线画两遍 */
  const covered = new Set<string>();
  const edges: CanvasEdge[] = [];
  planEdges.forEach((edge) => {
    const from = `node:${edge.from_node}`;
    const to = `node:${edge.to_node}`;
    if (!known.has(from) || !known.has(to)) return;
    covered.add(`${from}->${to}`);
    const key = `${from}->${to}->${edge.kind}`;
    if (seen.has(key)) return;
    seen.add(key);
    edges.push({
      from,
      to,
      kind: edge.kind,
      label: edge.label ?? undefined,
      condition: edge.condition ?? undefined,
    });
  });
  /* 编译边没覆盖到的节点对，补上依赖推导的纯 flow 线 */
  nodeEdges.forEach((edge) => {
    if (covered.has(`${edge.from}->${edge.to}`)) return;
    if (!known.has(edge.from) || !known.has(edge.to)) return;
    edges.push(edge);
  });
  return edges;
}

/** 图例只列当前图里真有的家族：空家族不占位置。 */
export function graphFamiliesOf(cards: CanvasNode[]): NodeFamily[] {
  const seen = new Set<NodeFamily>();
  cards.forEach((card) => seen.add(nodeFamily(card.typeKey, card.roleKey)));
  return FAMILY_ORDER.filter((family) => seen.has(family));
}

/** 节点卡与任务卡各用一套坐标：节点卡的 key 以 ``node:`` 开头，
 *  老的任务坐标不会被套到节点上（否则卡片会散落到奇怪的位置）。 */
export function filterNodeLayout(layout: Record<string, Point>): Record<string, Point> {
  return Object.fromEntries(Object.entries(layout).filter(([key]) => key.startsWith("node:")));
}

/* ------------------------------------------------------------------ */
/* 监视视图：一张卡 = 一个阶段                                          */
/* ------------------------------------------------------------------ */

/** 聚合口径与运行页共用 stage-view，避免同一个阶段在两页显示成两种颜色。 */
export function buildStageCells(columns: GraphColumn[]): StageCell[] {
  return columns.map((column) => ({
    key: column.key,
    index: column.index,
    title: column.title || `阶段 ${column.index}`,
    subtitle: column.title,
    tones: column.tasks.map<MemberTone>((task) => (task.tone === "stop" ? "idle" : task.tone)),
    done: column.tasks.filter((task) => task.tone === "ok").length,
    total: column.tasks.length,
  }));
}

/** 阶段之间的连线：任务依赖跨阶段时，连到阶段这一层。 */
export function buildStageLinks(columns: GraphColumn[]): CanvasEdge[] {
  return stageEdges(
    columns.flatMap((column) =>
      column.tasks.map((task) => ({ uid: task.uid, stage: column.key, deps: task.deps })),
    ),
  );
}

/* ------------------------------------------------------------------ */
/* 小算式：进度 / 运行节点数 / 预算 / 校验错误 / 指纹                    */
/* ------------------------------------------------------------------ */

export function progressOf(columns: GraphColumn[]): { doneCount: number; total: number; donePct: number } {
  const tasks = columns.flatMap((column) => column.tasks);
  const doneCount = tasks.filter((task) => task.tone === "ok").length;
  const donePct = tasks.length ? Math.round((doneCount / tasks.length) * 100) : 0;
  return { doneCount, total: tasks.length, donePct };
}

/** 提交后要跑的节点数：每条任务一个 dev 节点 + 计划节点，再加上可选的两个门。 */
export function runNodeCount(taskCount: number, review: boolean, accept: boolean): number {
  return taskCount + 1 + (review ? 1 : 0) + (accept ? 1 : 0);
}

export function budgetValid(budget: number): boolean {
  return budget >= 10_000 && budget <= 20_000_000;
}

export function snapshotErrors(snapshot: PlanSnapshot | null): PlanValidationError[] {
  return snapshot?.validation?.errors ?? [];
}

export function errorUidSet(errors: readonly Pick<PlanValidationError, "task_uid">[]): Set<string> {
  return new Set(errors.map((item) => item.task_uid).filter((uid): uid is string => Boolean(uid)));
}

/** 任务集合的内容指纹：标题或依赖变了也要重取，不能只看「数量 + 版本」。 */
export function taskFingerprintOf(
  tasks: readonly Pick<PlanTask, "task_uid" | "title" | "deps">[],
): string {
  return tasks.map((task) => `${task.task_uid}:${task.title}:${task.deps.join(",")}`).join("|");
}

/** 服务端保存的坐标优先；拖动中的草稿覆盖在上面。 */
export function mergeLayout(
  saved: Record<string, Point> | undefined,
  draft: Record<string, Point>,
): Record<string, Point> {
  return { ...savedLayout(saved), ...draft };
}

/** 运行态检视里的「待裁决」提示：快照的 Gate 行标题/说明，节点详情只有门 id。 */
export function pendingGateHint(
  gates: readonly Pick<Gate, "node_id" | "status" | "title" | "description">[] | undefined,
  node: Pick<Node, "id">,
): string | null {
  const gate = gates?.find((item) => item.node_id === node.id && item.status === "pending");
  return gate?.title || gate?.description || null;
}

/** 查询错误统一取文案：TanStack 的 error 是 unknown，非 Error 一律当「没有」。 */
export function errorMessage(error: unknown): string | null {
  return error instanceof Error ? error.message : null;
}
