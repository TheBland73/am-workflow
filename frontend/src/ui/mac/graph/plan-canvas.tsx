import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Icon } from "../icons";
import type { PlanEdgeKind } from "../../../api/types";
import { nodeVisual } from "./node-visual";

/**
 * 可编辑的计划图谱画布。
 * 纯 React + SVG：平移、缩放、拖节点、拖拽连线、选中连线删除、阶段分列。
 * 不依赖 @xyflow/react（已从依赖里移除）。
 *
 * 两条渲染规则：
 *   1) 节点按「家族」上色（node-visual.ts），状态只留在小圆点 + 左侧细条上；
 *   2) 边按 kind 区分线型，rework / reject 从卡片下方绕回（back-edge），不穿卡片。
 *
 * 编辑约定（用户第 4 条诉求）：
 *   - 连线：悬停/选中后中点的 × 按钮、右键菜单、Delete/Backspace 三条路都能删；
 *   - 节点：双击或 Enter 就地编辑（标题 / 类型 / 角色 / 描述），Esc 取消、⌘/Ctrl+Enter 保存；
 *   - 选择：Shift 点选、Shift 拖框选，Delete 批量删；Ctrl+Z 的撤销栈在 PlanPage（图改动统一入口）。
 */

export type NodeTone = "idle" | "run" | "wait" | "ok" | "bad" | "stop";

export interface CanvasNode {
  uid: string;
  title: string;
  /** 第二行小字：角色 */
  meta: string;
  /** 右上角工作量徽标（S/M/L/XL） */
  effort?: string;
  /** 左上角 mono 编号，缺省用 uid */
  badge?: string;
  phase: string;
  phaseTitle: string;
  phaseIndex: number;
  tone: NodeTone;
  /** 是否算作「已完成」；不给就按 tone === "ok" 判（列头计数用） */
  done?: boolean;
  critical?: boolean;
  /** 节点卡 = 容器：展开时在下方列出它的任务（点行打开任务抽屉） */
  open?: boolean;
  tasks?: { uid: string; title: string; version?: string }[];
  /** 后端节点类型（`judge.review`、`agent.task`…）：决定卡片家族、图标与小标签 */
  typeKey?: string | null;
  /** 后端角色键（dev / review / qa…）：type_key 缺失或未知时的家族线索 */
  roleKey?: string | null;
  /** 一句话说明；就地编辑会写回后端 */
  description?: string | null;
  /** 后端 `config.task_uid`：运行结果徽标按它反查（见 runNodes） */
  taskUid?: string | null;
}

export interface CanvasEdge {
  from: string;
  to: string;
  critical?: boolean;
  label?: string;
  /** 边语义；缺省 flow（RunPage 的依赖边不带 kind） */
  kind?: PlanEdgeKind;
  /** 悬停时作为 tooltip 的判定条件 */
  condition?: string;
}

export interface Point {
  x: number;
  y: number;
}

/**
 * 节点卡上的「这次运行」结果徽标：由 PlanPage 从 run.nodes 折算出来。
 * 只描述结果，不改结构 —— 没有 badge 的节点卡与从前完全一样。
 */
export type RunNodeBadge = {
  /** pending / running / done / failed / skipped / waiting_human…；只用来挑状态点的颜色 */
  status: string;
  /** 该节点已用 token（cached 的部分算在这里面，一起显示） */
  tokens?: number;
  /** 耗时毫秒 */
  ms?: number;
  /** 产出文件名，如 task_T1.py / design.md */
  artifact?: string;
  /** 一句话摘要，可选 */
  note?: string;
};

/** 就地编辑保存的增量：只带用户真正改过的字段，避免把默认值写死。 */
export interface NodeEditPatch {
  title?: string;
  typeKey?: string;
  roleKey?: string | null;
  description?: string;
}

export interface PlanCanvasProps {
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  /** 由后端 layout 提供的坐标；缺省时自动排版 */
  positions?: Record<string, Point>;
  selected: string | null;
  onSelect: (uid: string | null) => void;
  onMove?: (uid: string, point: Point) => void;
  onConnect?: (from: string, to: string) => void;
  /** 删一条边；kind 有值时只删这一种语义的边 */
  onEdgeDelete?: (from: string, to: string, kind?: PlanEdgeKind) => void;
  /** 就地编辑节点（PlanPage 负责 PATCH + 失效查询 + 撤销栈） */
  onNodeEdit?: (uid: string, patch: NodeEditPatch) => Promise<void> | void;
  /** Delete 批量删节点；PlanPage 负责确认之外的 API 调用与 toast */
  onNodesDelete?: (uids: string[]) => void;
  /** 画布右键菜单里的「新建节点」 */
  onAddNode?: () => void;
  /** 就地编辑的类型下拉（缺省只读展示 type_key） */
  nodeTypes?: { type_key: string; name: string }[];
  /** 就地编辑的角色下拉（缺省不出现角色选择） */
  roles?: { role_key: string; name: string }[];
  /** 双击节点（打开详情 / 编辑抽屉）——保留给旧调用方，双击优先进就地编辑 */
  onOpen?: (uid: string) => void;
  /** 点节点卡里列出的任务：打开那条任务 */
  onTaskOpen?: (uid: string) => void;
  readonly?: boolean;
  /** 粗颗粒：卡片只留编号与标题（节点几何保持一致，两个视图的坐标可以互认） */
  compact?: boolean;
  /** 每行最多排几列：给了就把列折成多行（阶段多的时候避免一条超长的横带） */
  wrap?: number;
  /** 顶部工具条右侧的补充内容 */
  toolbarExtra?: React.ReactNode;
  emptyHint?: string;
  /** 值变化时强制重新适配视口（进/出全屏、切换数据源时用） */
  fitKey?: string | number;
  /** 初始是否显示小地图 */
  minimap?: boolean;
  /** 被页头过滤掉的边类型：整条不画（也能省掉无用的连线计算） */
  hiddenKinds?: PlanEdgeKind[];
  /**
   * 这次运行的结果：key 先按画布 uid（`node:<node_uid>`）命中，再依次退回
   * node_uid / `task_uid` / 展开列表里的任务 / 卡上编号 —— 调用方不用统一口径。
   * 不给（或以群聊页、计划编辑页的身份复用画布）时卡片高度一分不差。
   */
  runNodes?: Record<string, RunNodeBadge>;
}

const NODE_W = 176;
const NODE_H = 92;
/* 排版只认 NODE_H：展开卡向下长出来的那截是「浮」在下一行上的（z-index + 阴影），
   不参与 autoLayout，所以点开一张卡不会把别的卡顶走。 */
const PAD_X = 48;
const PAD_Y = 48;
/** 展开卡里最多列几条任务：再多卡片就长得比屏幕还高，剩下用一个只读的 +N 小格收尾 */
const MAX_NODE_TASKS = 8;
/** 列头一行小字占据的高度 */
const HEAD_H = 26;
const COL_GAP = 36;
const ROW_GAP = 18;
const MIN_K = 0.3;
const MAX_K = 1.6;
/** 自动适配时的最小缩放：再小卡片文字就看不清了，宁可留给用户拖动 */
const FIT_MIN_K = 0.5;
/** 拖动吸附：和画布 16px 网格纸对齐，卡片边缘不会落在半格 */
const GRID = 16;
/** 双击判定窗口（ms）：两次单击落在同一张卡内就进编辑，不再展开/收起 */
const DOUBLE_PRESS_MS = 320;

interface View {
  x: number;
  y: number;
  k: number;
}

type LinkSide = "out" | "in";

interface EdgeRef {
  from: string;
  to: string;
  kind: PlanEdgeKind;
}

type MenuState =
  | { kind: "edge"; x: number; y: number; edge: EdgeRef }
  | { kind: "node"; x: number; y: number; uid: string }
  | { kind: "canvas"; x: number; y: number }
  | null;

interface EditDraft {
  title: string;
  typeKey: string;
  roleKey: string;
  description: string;
}

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

/* ── 运行结果行：数字缩写 ─────────────────────────────────────────────── */
/** 卡片只有 176px：token 一律缩到 4 个字符内（842 / 1.2k / 12.4k / 1.2M）。 */
function shortTokens(value: number): string {
  const n = Math.max(0, Math.round(value));
  if (n < 1000) return String(n);
  const trim = (x: number) => (x >= 100 ? String(Math.round(x)) : x.toFixed(1).replace(/\.0$/, ""));
  const k = n / 1000;
  /* 999_999 四舍五入后是 1000k：直接进位到 M，别让卡上出现「1000k」 */
  if (k < 999.5) return `${trim(k)}k`;
  return `${trim(n / 1_000_000)}M`;
}

/** 耗时：400 → 0.4s，12000 → 12s，80000 → 1m20s，3_900_000 → 1h5m。 */
function shortMs(value: number): string {
  const ms = Math.max(0, Math.round(value));
  if (ms === 0) return "0s";
  if (ms < 1000) return `${(ms / 1000).toFixed(1).replace(/\.0$/, "")}s`;
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}s`;
  const min = Math.floor(sec / 60);
  if (min < 60) return sec % 60 ? `${min}m${sec % 60}s` : `${min}m`;
  const hour = Math.floor(min / 60);
  return min % 60 ? `${hour}h${min % 60}m` : `${hour}h`;
}

type RunTone = "run" | "ok" | "bad" | "wait" | "skip" | "idle";

const RUN_LABEL: Record<string, string> = {
  pending: "排队中",
  ready: "就绪",
  running: "运行中",
  done: "完成",
  failed: "失败",
  skipped: "跳过",
  waiting_human: "等待人工",
};

/** 状态字符串 → 状态点的颜色语义。未知状态按灰点处理，不猜。 */
function runTone(status: string): RunTone {
  switch (status.trim().toLowerCase()) {
    case "done":
    case "completed":
    case "succeeded":
    case "passed":
    case "ok":
      return "ok";
    case "running":
    case "in_progress":
    case "started":
      return "run";
    case "failed":
    case "error":
    case "timeout":
    case "bad":
      return "bad";
    case "waiting_human":
    case "waiting":
    case "waiting_rework":
    case "held":
      return "wait";
    case "skipped":
    case "canceled":
    case "stopped":
      return "skip";
    default:
      return "idle";
  }
}

/**
 * 反查某张卡这次运行的结果。键的优先级：画布 uid（PlanPage 的 `node:<node_uid>`）
 * → node_uid → 后端 task_uid → 卡上编号 → 展开列表里的第一条任务。
 * 一个都没命中就返回 null，调用方据此整行不渲染。
 */
function badgeOf(node: CanvasNode, map?: Record<string, RunNodeBadge>): RunNodeBadge | null {
  if (!map) return null;
  const keys = [
    node.uid,
    node.uid.startsWith("node:") ? node.uid.slice("node:".length) : null,
    node.taskUid,
    node.badge,
    node.tasks?.[0]?.uid,
  ];
  for (const key of keys) {
    if (!key) continue;
    const hit = map[key];
    if (hit) return hit;
  }
  return null;
}

/** 单列最多容纳的节点数：超过就折成下一列，避免一列被拉成一条长线 */
const MAX_ROWS = 5;
/** 折行后，上下两条列带之间的行距 */
const BAND_GAP = 34;

/** 一阶段一列；组内任务超过 MAX_ROWS 时折行成多列，列头留在组首列上方。
    给了 wrap 时，列排到 wrap 就换行，块与块之间留出 BAND_GAP 的行距。 */
function autoLayout(nodes: CanvasNode[], wrap?: number): Record<string, Point> {
  const groups = new Map<number, CanvasNode[]>();
  for (const node of nodes) {
    const list = groups.get(node.phaseIndex) ?? [];
    list.push(node);
    groups.set(node.phaseIndex, list);
  }
  const out: Record<string, Point> = {};
  const ordered = [...groups.entries()].sort((a, b) => a[0] - b[0]);
  let column = 0;
  let bandY = PAD_Y;
  let bandRows = 0;
  ordered.forEach(([, list]) => {
    const cols = Math.max(1, Math.ceil(list.length / MAX_ROWS));
    if (wrap && column > 0 && column + cols > wrap) {
      bandY += HEAD_H + bandRows * (NODE_H + ROW_GAP) + BAND_GAP;
      column = 0;
      bandRows = 0;
    }
    list.forEach((node, index) => {
      out[node.uid] = {
        x: PAD_X + (column + Math.floor(index / MAX_ROWS)) * (NODE_W + COL_GAP),
        y: bandY + HEAD_H + (index % MAX_ROWS) * (NODE_H + ROW_GAP),
      };
    });
    const rows = Math.min(Math.max(list.length, 1), MAX_ROWS);
    column += cols;
    bandRows = Math.max(bandRows, rows);
  });
  return out;
}

export const EDGE_KINDS: PlanEdgeKind[] = ["flow", "parallel", "join", "rework", "reject", "approve"];

interface EdgeLook {
  color: string;
  width: number;
  dash?: string;
  /** 箭头颜色：critical 的 flow/parallel/join 走琥珀，其余跟自己的 kind 同色 */
  marker: PlanEdgeKind | "critical";
}

const FLOW_INK = "#8b87e8";
const CRITICAL_INK = "#d8a44a";

/** 每种边一套线型。虚线节奏不同，缩到 60% 也能一眼分出「主干 / 并行 / 汇合 / 回退 / 驳回 / 通过」。 */
export const EDGE_LOOK: Record<PlanEdgeKind, EdgeLook> = {
  flow: { color: FLOW_INK, width: 1.6, marker: "flow" },
  parallel: { color: FLOW_INK, width: 1.6, dash: "6 4", marker: "parallel" },
  join: { color: FLOW_INK, width: 2, dash: "2 3", marker: "join" },
  rework: { color: "#d94f4f", width: 1.8, dash: "5 4", marker: "rework" },
  reject: { color: "#c8961e", width: 1.8, dash: "5 4", marker: "reject" },
  approve: { color: "#34a853", width: 1.8, marker: "approve" },
};

/** 关键路径的强调色只盖在结构边上：rework / reject / approve 的颜色本身是语义，不能被改掉 */
function edgeLook(kind: PlanEdgeKind, critical?: boolean): EdgeLook {
  const base = EDGE_LOOK[kind];
  if (critical && (kind === "flow" || kind === "parallel" || kind === "join")) {
    return { ...base, color: CRITICAL_INK, width: base.width + 0.4, marker: "critical" };
  }
  return base;
}

const MARKER_FILL: Record<EdgeLook["marker"], string> = {
  flow: FLOW_INK,
  parallel: FLOW_INK,
  join: FLOW_INK,
  rework: EDGE_LOOK.rework.color,
  reject: EDGE_LOOK.reject.color,
  approve: EDGE_LOOK.approve.color,
  critical: CRITICAL_INK,
};

const MARKERS: EdgeLook["marker"][] = ["flow", "parallel", "join", "rework", "reject", "approve", "critical"];

/* 连线一律直角折线：出右侧 → 竖走 → 回到目标左侧。
   目标在源左侧（依赖回指）时，先向右让出一小段，再绕到源节点上下方的通道折回。
   这里只算折点，倒圆角交给 roundPath —— 两处分开，拖拽预览与成品线共用同一套拐点。*/
function forwardPoints(from: Point, to: Point, seed = 0): Point[] {
  const { x: x1, y: y1 } = from;
  const { x: x2, y: y2 } = to;
  if (x2 >= x1 + 32) {
    // 竖段走两列之间的空隙（靠近目标列），横段只在行的中间穿行；多条边再按序号错开几像素
    const stagger = ((seed % 4) - 1.5) * 6;
    const gutter = x2 - 44 + stagger;
    const mid = Math.max(x1 + 22, Math.min(gutter, x2 - 18));
    return [
      { x: x1, y: y1 },
      { x: mid, y: y1 },
      { x: mid, y: y2 },
      { x: x2, y: y2 },
    ];
  }
  const out = x1 + 22;
  const lane = y2 > y1 ? y1 + NODE_H / 2 + 18 : y1 - NODE_H / 2 - 18;
  return [
    { x: x1, y: y1 },
    { x: out, y: y1 },
    { x: out, y: lane },
    { x: x2 - 22, y: lane },
    { x: x2 - 22, y: y2 },
    { x: x2, y: y2 },
  ];
}

/* 回退边（rework / reject）一律走卡片下方：底边出 → 左侧列间缝隙下落 → 走廊横穿 →
   目标左侧缝隙上抬 → 底边进。走廊取两端底边里更低的那条再 +28，所以不会横穿任何卡片；
   走廊本身可能从别的列的卡片下方经过，但那是空白区，视觉上仍是「绕过去」而不是「穿过去」。*/
const BACK_STUB = 12;
const BACK_LANE_GAP = 10;
/** 走廊离卡片底边的距离 */
const BACK_OFFSET = 28;
/** 回退边在卡片左侧列间缝隙里下落 / 上抬的水平偏移 */
const BACK_GUTTER = 14;

function backPoints(from: Point, to: Point, lane = 0): Point[] {
  const start = { x: from.x + NODE_W / 2, y: from.y + NODE_H };
  const end = { x: to.x + NODE_W / 2, y: to.y + NODE_H };
  const dropX = from.x - BACK_GUTTER;
  const riseX = to.x - BACK_GUTTER;
  const corridor = Math.max(start.y, end.y) + BACK_OFFSET + lane * BACK_LANE_GAP;
  return [
    start,
    { x: start.x, y: start.y + BACK_STUB },
    { x: dropX, y: start.y + BACK_STUB },
    { x: dropX, y: corridor },
    { x: riseX, y: corridor },
    { x: riseX, y: end.y + BACK_STUB },
    { x: end.x, y: end.y + BACK_STUB },
    end,
  ];
}

/** 折线中点（按弧长）：标签药丸压在线上，长边短边都不会跑到线外 */
function pathMidpoint(points: Point[]): Point {
  if (points.length === 0) return { x: 0, y: 0 };
  if (points.length === 1) return points[0];
  const spans: number[] = [];
  let total = 0;
  for (let i = 1; i < points.length; i += 1) {
    const span = Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y);
    spans.push(span);
    total += span;
  }
  let walk = total / 2;
  for (let i = 0; i < spans.length; i += 1) {
    if (walk <= spans[i] || i === spans.length - 1) {
      const t = spans[i] > 0 ? clamp(walk / spans[i], 0, 1) : 0;
      return {
        x: points[i].x + (points[i + 1].x - points[i].x) * t,
        y: points[i].y + (points[i + 1].y - points[i].y) * t,
      };
    }
    walk -= spans[i];
  }
  return points[points.length - 1];
}

/** 拐角圆角半径；实际取值再按相邻段长收敛，短线段不会被弧掉 */
const CORNER_R = 8;

/** 把折线折点倒成圆角：每个拐点用半径 r 的二次贝塞尔切角，
    r = min(CORNER_R, 进段/2, 出段/2)，所以密集小拐角也不会互相吃掉。 */
function roundPath(points: Point[], radius = CORNER_R): string {
  if (points.length < 2) return "";
  const n = (value: number) => Math.round(value * 100) / 100;
  let d = `M ${n(points[0].x)} ${n(points[0].y)}`;
  for (let i = 1; i < points.length - 1; i += 1) {
    const prev = points[i - 1];
    const corner = points[i];
    const next = points[i + 1];
    const inLen = Math.hypot(corner.x - prev.x, corner.y - prev.y);
    const outLen = Math.hypot(next.x - corner.x, next.y - corner.y);
    if (!inLen || !outLen) continue;
    const r = Math.min(radius, inLen / 2, outLen / 2);
    if (r < 0.5) {
      d += ` L ${n(corner.x)} ${n(corner.y)}`;
      continue;
    }
    const enter = {
      x: corner.x + ((prev.x - corner.x) / inLen) * r,
      y: corner.y + ((prev.y - corner.y) / inLen) * r,
    };
    const exit = {
      x: corner.x + ((next.x - corner.x) / outLen) * r,
      y: corner.y + ((next.y - corner.y) / outLen) * r,
    };
    d += ` L ${n(enter.x)} ${n(enter.y)} Q ${n(corner.x)} ${n(corner.y)} ${n(exit.x)} ${n(exit.y)}`;
  }
  const last = points[points.length - 1];
  return `${d} L ${n(last.x)} ${n(last.y)}`;
}

function ortho(from: Point, to: Point, seed = 0): string {
  return roundPath(forwardPoints(from, to, seed));
}

/** 边的稳定键：同一对节点可以并存多种 kind，删除/悬停都要能分清。 */
function edgeKeyOf(edge: CanvasEdge): string {
  return `${edge.from}->${edge.to}->${edge.kind ?? "flow"}`;
}

export function PlanCanvas({
  nodes,
  edges,
  positions,
  selected,
  onSelect,
  onOpen,
  onTaskOpen,
  onMove,
  onConnect,
  onEdgeDelete,
  onNodeEdit,
  onNodesDelete,
  onAddNode,
  nodeTypes,
  roles,
  readonly = false,
  compact = false,
  wrap,
  toolbarExtra,
  emptyHint = "还没有节点",
  fitKey,
  minimap = false,
  hiddenKinds,
  runNodes,
}: PlanCanvasProps) {
  const uidSeed = useId().replace(/:/g, "");
  const viewportRef = useRef<HTMLDivElement | null>(null);
  /* 展开卡的 DOM：卡片是 transform 平移画出来的，没有原生滚动区，
     「把它滚进视野」只能拿真实矩形自己算（见 revealOpenNode） */
  const nodeRefs = useRef(new Map<string, HTMLDivElement>());
  const [pos, setPos] = useState<Record<string, Point>>({});
  const [view, setView] = useState<View>({ x: 24, y: 16, k: 1 });
  /* 按下时的节点与是否真的移动过：pointerup 读 state 会拿到上一轮闭包里的旧值
     （down/up 在同一批次里，drag 还是 null），所以用 ref 记录。 */
  const pressRef = useRef<{ uid: string; x: number; y: number } | null>(null);
  const movedRef = useRef(false);
  const [drag, setDrag] = useState<{ uid: string; point: Point } | null>(null);
  const [link, setLink] = useState<{ from: string; side: LinkSide; cursor: Point; over: string | null } | null>(null);
  // 指针抬起时读不到最新的 link 状态（同一帧内的 setState 还没提交），用 ref 兜底
  const linkRef = useRef<{ from: string; side: LinkSide; cursor: Point; over: string | null } | null>(null);
  const setLinkNow = (next: { from: string; side: LinkSide; cursor: Point; over: string | null } | null) => {
    linkRef.current = next;
    setLink(next);
  };
  const [edgeSel, setEdgeSel] = useState<EdgeRef | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState>(null);
  const [editing, setEditing] = useState<{ uid: string; draft: EditDraft } | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  /** 多选：`selected` 是主选中（右侧面板认它），其余成员只在画布内参与批量删。 */
  const [selSet, setSelSet] = useState<string[]>(selected ? [selected] : []);
  const [marquee, setMarquee] = useState<{ x1: number; y1: number; x2: number; y2: number } | null>(null);
  const [confirmNodes, setConfirmNodes] = useState<string[] | null>(null);
  const editTitleRef = useRef<HTMLInputElement | null>(null);
  const lastPress = useRef<{ uid: string; at: number } | null>(null);
  const [panning, setPanning] = useState(false);
  const [mini, setMini] = useState(minimap);
  const miniRef = useRef<SVGSVGElement | null>(null);
  const miniPressing = useRef(false);
  const mode = useRef<"idle" | "pan" | "node" | "link" | "marquee">("idle");
  const origin = useRef({ x: 0, y: 0, panX: 0, panY: 0, point: { x: 0, y: 0 } });

  const laidOut = useMemo(
    () => ({ ...autoLayout(nodes, wrap), ...(positions ?? {}) }),
    [nodes, positions, wrap],
  );

  useEffect(() => {
    setPos(laidOut);
  }, [laidOut]);

  /* 外部选中变化：同一条已被多选包含就保留整组，否则收敛成单张。
     （Shift 点选会先写 selSet 再 onSelect，不能反手把它清掉。） */
  useEffect(() => {
    if (!selected) {
      setSelSet([]);
      return;
    }
    setSelSet((current) => (current.includes(selected) ? current : [selected]));
  }, [selected]);

  /** 世界坐标包围盒：fit 与小地图共用同一份计算，避免两处各算一遍对不上 */
  const bounds = useMemo(() => {
    if (nodes.length === 0) return { minX: 0, minY: 0, maxX: 0, maxY: 0, w: 1, h: 1 };
    const points = nodes.map((node) => pos[node.uid] ?? { x: 0, y: 0 });
    const minX = Math.min(...points.map((p) => p.x)) - PAD_X;
    const minY = Math.min(...points.map((p) => p.y)) - PAD_Y;
    const maxX = Math.max(...points.map((p) => p.x)) + NODE_W + PAD_X;
    const maxY = Math.max(...points.map((point) => point.y)) + NODE_H + PAD_Y;
    return { minX, minY, maxX, maxY, w: Math.max(maxX - minX, 1), h: Math.max(maxY - minY, 1) };
  }, [nodes, pos]);

  const toWorld = useCallback(
    (clientX: number, clientY: number): Point => {
      const box = viewportRef.current?.getBoundingClientRect();
      if (!box) return { x: 0, y: 0 };
      return { x: (clientX - box.left - view.x) / view.k, y: (clientY - box.top - view.y) / view.k };
    },
    [view.x, view.y, view.k],
  );

  const fit = useCallback(() => {
    const box = viewportRef.current?.getBoundingClientRect();
    if (!box || nodes.length === 0) return;
    const { minX, minY, w, h } = bounds;
    // 缩得太小会看不清卡片文字，宁可让用户横向拖动
    const k = clamp(Math.min((box.width - 24) / w, (box.height - 24) / h), FIT_MIN_K, 1);
    setView({ k, x: (box.width - w * k) / 2 - minX * k, y: (box.height - h * k) / 2 - minY * k });
  }, [nodes.length, bounds]);

  /** 把某个世界坐标点摆到视口中央（小地图点击/拖动用） */
  const centerOn = useCallback(
    (point: Point) => {
      const box = viewportRef.current?.getBoundingClientRect();
      if (!box) return;
      setView((current) => ({
        ...current,
        x: box.width / 2 - point.x * current.k,
        y: box.height / 2 - point.y * current.k,
      }));
    },
    [],
  );

  /** 展开卡被视口切掉时，把整个世界挪一小段，让它整张露出来；不动缩放。
      transform 平移的画布没有可滚的滚动区，原生 scrollIntoView 会去滚外层页面
      （把整个工作台顶走），所以这里按真实矩形自己算一次「nearest」。 */
  const revealOpenNode = useCallback((uid: string) => {
    const card = nodeRefs.current.get(uid);
    const viewport = viewportRef.current;
    if (!card || !viewport) return;
    const rect = card.getBoundingClientRect();
    const box = viewport.getBoundingClientRect();
    const margin = 10;
    let dx = 0;
    let dy = 0;
    if (rect.height >= box.height - margin * 2) {
      // 卡比视口还高：只保证顶部露出来，剩下的交给用户拖
      if (rect.top < box.top + margin) dy = box.top + margin - rect.top;
    } else if (rect.bottom > box.bottom - margin) {
      dy = box.bottom - margin - rect.bottom;
    } else if (rect.top < box.top + margin) {
      dy = box.top + margin - rect.top;
    }
    if (rect.right > box.right - margin) dx = box.right - margin - rect.right;
    else if (rect.left < box.left + margin) dx = box.left + margin - rect.left;
    // 已经看得见就一点都不挪：不抢用户手动的平移
    if (dx === 0 && dy === 0) return;
    setView((current) => ({ ...current, x: current.x + dx, y: current.y + dy }));
  }, []);

  /* 只在「某张卡刚被点开」这一次把它带进视野；点开之前的展开集合作为基线。
     之后的状态刷新 / 数据换源都只更新基线，不会再把画面拽走。 */
  const openSeen = useRef<Set<string> | null>(null);
  useEffect(() => {
    const now = new Set(nodes.filter((node) => node.open).map((node) => node.uid));
    const seen = openSeen.current;
    openSeen.current = now;
    if (!seen) return; // 首帧只登记：一进页面就自己跳一下很吓人
    let latest: string | null = null;
    for (const uid of now) if (!seen.has(uid)) latest = uid;
    if (latest) revealOpenNode(latest);
  }, [nodes, revealOpenNode]);

  // 画布尺寸：用于「视口裁剪」（屏幕外的边不画，避免长斜线横穿可视区）
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const box = viewportRef.current;
    if (!box) return;
    const observer = new ResizeObserver(([entry]) => {
      setSize({ w: Math.round(entry.contentRect.width), h: Math.round(entry.contentRect.height) });
    });
    observer.observe(box);
    setSize({ w: box.clientWidth, h: box.clientHeight });
    return () => observer.disconnect();
  }, []);

  // 首次进入与视口尺寸变化时自动适配；用户一旦自己缩放/平移，就不再打扰
  const userMoved = useRef(false);
  useEffect(() => {
    if (!size.w || !size.h || nodes.length === 0) return;
    if (userMoved.current) return;
    if (!pos[nodes[0].uid]) return;
    fit();
  }, [size.w, size.h, nodes, pos, fit]);

  // fitKey 变化 = 明确要求重新适配（进出全屏、切换数据源），此时无视 userMoved
  const lastFitKey = useRef(fitKey);
  useEffect(() => {
    if (lastFitKey.current === fitKey) return;
    lastFitKey.current = fitKey;
    if (!size.w || !size.h || nodes.length === 0) return;
    userMoved.current = false;
    fit();
  }, [fitKey, fit, size.w, size.h, nodes.length]);

  function focusCanvas() {
    viewportRef.current?.focus({ preventScroll: true });
  }

  function localPoint(clientX: number, clientY: number): Point {
    const box = viewportRef.current?.getBoundingClientRect();
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) };
  }

  function clearTransient() {
    setMenu(null);
    setConfirmNodes(null);
    setMarquee(null);
  }

  /* React 把 wheel 监听在 root 上且是 passive 的，onWheel 里的 preventDefault 拦不住
     浏览器缩放（⌘/Ctrl+滚轮会整页放大）。缩放是画布的核心手势，所以自己挂一个
     non-passive 的监听，顺便把「最小缩放 / 光标为锚点」都收在这一处。 */
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;
    function onNativeWheel(event: WheelEvent) {
      if (mode.current === "link") return;
      userMoved.current = true;
      setMenu(null);
      const box = el!.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const cx = event.clientX - box.left;
        const cy = event.clientY - box.top;
        setView((current) => {
          const next = clamp(current.k * (1 - event.deltaY * 0.0016), MIN_K, MAX_K);
          return {
            k: next,
            x: cx - ((cx - current.x) / current.k) * next,
            y: cy - ((cy - current.y) / current.k) * next,
          };
        });
        return;
      }
      // 触控板横滑/竖滑都算平移：图表是双轴的，别只认 deltaY
      if (event.deltaX || event.deltaY) {
        event.preventDefault();
        setView((current) => ({
          ...current,
          x: current.x - event.deltaX,
          y: current.y - event.deltaY,
        }));
      }
    }
    el.addEventListener("wheel", onNativeWheel, { passive: false });
    return () => el.removeEventListener("wheel", onNativeWheel);
  }, []);

  function onBackgroundDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (target.closest("[data-node]") || target.closest("[data-ui]")) return;
    // 阻止浏览器原生 drag（否则把节点拖到标题栏会被浏览器当成“拖放打开新标签”）
    event.preventDefault();
    focusCanvas();
    if (menu) setMenu(null);
    if (confirmNodes) setConfirmNodes(null);
    if (editing) cancelEdit();
    if (event.shiftKey && !readonly) {
      mode.current = "marquee";
      const world = toWorld(event.clientX, event.clientY);
      setMarquee({ x1: world.x, y1: world.y, x2: world.x, y2: world.y });
      (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
      return;
    }
    mode.current = "pan";
    setPanning(true);
    origin.current = { x: event.clientX, y: event.clientY, panX: view.x, panY: view.y, point: { x: 0, y: 0 } };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    onSelect(null);
    setEdgeSel(null);
    setSelSet([]);
  }

  function onNodeDown(event: ReactPointerEvent<HTMLDivElement>, uid: string) {
    if (event.button !== 0) return;
    if (editing?.uid === uid) return;
    event.preventDefault();
    userMoved.current = true;
    const target = event.target as HTMLElement;
    if (target.closest("[data-handle]")) return;
    if (target.closest("[data-ui]")) return;
    (event.currentTarget as HTMLElement).focus({ preventScroll: true });
    event.stopPropagation();
    setEdgeSel(null);
    setMenu(null);
    /* 按下时什么都不做：一按下就打开面板会让拖动变成「边拖边弹窗」，
       真正的打开动作放在 onPointerUp 的「没移动」分支里。 */
    if (event.shiftKey && !readonly) {
      toggleNodeSelection(uid);
      return;
    }
    if (readonly) {
      setSelSet([uid]);
      return;
    }
    mode.current = "node";
    // 按下即选中：拖动后按 Delete 应该删掉手里这张卡，而不是上一次选中的那张。
    if (!selSet.includes(uid)) setSelSet([uid]);
    onSelect?.(uid);
    origin.current = {
      x: event.clientX,
      y: event.clientY,
      panX: view.x,
      panY: view.y,
      point: pos[uid] ?? { x: 0, y: 0 },
    };
    pressRef.current = { uid, x: event.clientX, y: event.clientY };
    movedRef.current = false;
    setDrag({ uid, point: origin.current.point });
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function onHandleDown(event: ReactPointerEvent<HTMLElement>, uid: string, side: LinkSide) {
    if (readonly || !onConnect) return;
    event.stopPropagation();
    event.preventDefault();
    focusCanvas();
    mode.current = "link";
    const world = toWorld(event.clientX, event.clientY);
    setLinkNow({ from: uid, side, cursor: world, over: null });
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (mode.current === "pan") {
      setView((current) => ({
        ...current,
        x: origin.current.panX + (event.clientX - origin.current.x),
        y: origin.current.panY + (event.clientY - origin.current.y),
      }));
      return;
    }
    if (mode.current === "marquee" && marquee) {
      const world = toWorld(event.clientX, event.clientY);
      setMarquee({ ...marquee, x2: world.x, y2: world.y });
      return;
    }
    if (mode.current === "node" && drag) {
      const raw = Math.hypot(event.clientX - origin.current.x, event.clientY - origin.current.y);
      if (raw > 2) movedRef.current = true;
      const dx = (event.clientX - origin.current.x) / view.k;
      const dy = (event.clientY - origin.current.y) / view.k;
      const snap = (value: number) => Math.round(value / GRID) * GRID;
      const point = { x: snap(origin.current.point.x + dx), y: snap(origin.current.point.y + dy) };
      setDrag({ uid: drag.uid, point });
      return;
    }
    if (mode.current === "link" && link) {
      const world = toWorld(event.clientX, event.clientY);
      const over = nodes.find((node) => {
        const p = pos[node.uid];
        return p && world.x >= p.x && world.x <= p.x + NODE_W && world.y >= p.y && world.y <= p.y + NODE_H;
      });
      setLinkNow({ ...link, cursor: world, over: over && over.uid !== link.from ? over.uid : null });
    }
  }

  function onPointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    if (mode.current === "marquee" && marquee) {
      const left = Math.min(marquee.x1, marquee.x2);
      const right = Math.max(marquee.x1, marquee.x2);
      const top = Math.min(marquee.y1, marquee.y2);
      const bottom = Math.max(marquee.y1, marquee.y2);
      const picked = nodes
        .filter((node) => {
          const p = pos[node.uid];
          if (!p) return false;
          return p.x + NODE_W >= left && p.x <= right && p.y + NODE_H >= top && p.y <= bottom;
        })
        .map((node) => node.uid);
      setMarquee(null);
      setSelSet(picked);
      if (picked.length > 0) onSelect(picked[0]);
      mode.current = "idle";
      if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
        (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
      }
      return;
    }
    if (mode.current === "node" && !movedRef.current) {
      const pressed = pressRef.current;
      pressRef.current = null;
      setDrag(null);
      mode.current = "idle";
      if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
        (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
      }
      if (!pressed || readonly) return;
      const now = Date.now();
      const last = lastPress.current;
      if (last && last.uid === pressed.uid && now - last.at < DOUBLE_PRESS_MS) {
        lastPress.current = null;
        beginEdit(pressed.uid);
        return;
      }
      lastPress.current = { uid: pressed.uid, at: now };
      onOpen?.(pressed.uid);
      return;
    }
    pressRef.current = null;
    if (mode.current === "node" && drag) {
      // 只是点了一下（没真正移动）就不要写布局，避免每次点击都 PATCH 一次坐标
      const moved = drag.point.x !== origin.current.point.x || drag.point.y !== origin.current.point.y;
      setPos((current) => ({ ...current, [drag.uid]: drag.point }));
      if (moved) onMove?.(drag.uid, drag.point);
      else onOpen?.(drag.uid);
      setDrag(null);
    }
    if (mode.current === "link" && link) {
      const active = linkRef.current;
      if (active?.over) {
        if (active.side === "out") onConnect?.(active.from, active.over);
        else onConnect?.(active.over, active.from);
      }
      setLinkNow(null);
    }
    if (mode.current === "pan") setPanning(false);
    mode.current = "idle";
    if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
      (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
    }
  }

  /* ---------- 选择 / 编辑 ---------- */

  function toggleNodeSelection(uid: string) {
    setSelSet((current) => {
      const next = current.includes(uid)
        ? current.filter((item) => item !== uid)
        : [...current, uid];
      return next.length > 0 ? next : [uid];
    });
    onSelect(uid);
  }

  function beginEdit(uid: string) {
    if (readonly || !onNodeEdit) return;
    const node = nodes.find((item) => item.uid === uid);
    if (!node) return;
    setMenu(null);
    setSelSet([uid]);
    setEditing({
      uid,
      draft: {
        title: node.title,
        typeKey: node.typeKey ?? "",
        roleKey: node.roleKey ?? "",
        description: node.description ?? "",
      },
    });
    onSelect(uid);
  }

  function cancelEdit() {
    if (editBusy) return;
    setEditing(null);
  }

  async function commitEdit() {
    if (!editing || !onNodeEdit || editBusy) return;
    const draft = editing.draft;
    const title = draft.title.trim();
    if (!title) return;
    setEditBusy(true);
    try {
      await onNodeEdit(editing.uid, {
        title,
        typeKey: draft.typeKey || undefined,
        roleKey: draft.roleKey,
        description: draft.description,
      });
      setEditing(null);
    } catch {
      /* 失败时保持编辑器打开：parent 已经 toast 了原因，用户改一下就能重试 */
    } finally {
      setEditBusy(false);
    }
  }

  function deleteEdgeRef(edge: EdgeRef) {
    if (!onEdgeDelete) return;
    onEdgeDelete(edge.from, edge.to, edge.kind);
    setEdgeSel(null);
    setHoverEdge(null);
    setMenu(null);
  }

  function requestNodesDelete(uids: string[]) {
    if (readonly || !onNodesDelete || uids.length === 0) return;
    setMenu(null);
    setConfirmNodes(uids);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      /* 画布自己消化掉 Esc 时才 stopPropagation：
         PlanPage 在 window 上监听 Esc 退出沉浸模式，不然一次 Esc 会把两层一起关掉。 */
      if (editing) {
        event.preventDefault();
        event.stopPropagation();
        cancelEdit();
        return;
      }
      if (menu) {
        event.stopPropagation();
        setMenu(null);
        return;
      }
      if (confirmNodes) {
        event.stopPropagation();
        setConfirmNodes(null);
        return;
      }
      if (edgeSel) {
        event.stopPropagation();
        setEdgeSel(null);
        return;
      }
      if (selSet.length > 1) {
        event.stopPropagation();
        setSelSet(selected ? [selected] : []);
        return;
      }
      if (selected) {
        event.stopPropagation();
        onSelect(null);
      }
      // 没有可取消的东西：把 Esc 留给页面（退出沉浸模式）
      return;
    }
    if (editing) return; // 编辑器自己处理键盘，画布不要抢 Delete / Enter
    const ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && event.key.toLowerCase() === "a" && !readonly) {
      event.preventDefault();
      setSelSet(nodes.map((node) => node.uid));
      return;
    }
    if (event.key === "Delete" || event.key === "Backspace") {
      if (edgeSel && onEdgeDelete) {
        event.preventDefault();
        deleteEdgeRef(edgeSel);
        return;
      }
      if (!readonly && selSet.length > 0 && onNodesDelete) {
        event.preventDefault();
        requestNodesDelete(selSet);
        return;
      }
    }
    if (event.key === "Enter" && !readonly && selSet.length === 1) {
      event.preventDefault();
      beginEdit(selSet[0]);
    }
  }

  function onCanvasContextMenu(event: ReactMouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    if (target.closest("[data-ui]")) return;
    if (target.closest(".pc-edge-hit") || target.closest(".pc-edge-kill")) return;
    event.preventDefault();
    const point = localPoint(event.clientX, event.clientY);
    if (target.closest("[data-node]")) return;
    setMenu({ kind: "canvas", x: point.x, y: point.y });
  }

  function onNodeContextMenu(event: ReactMouseEvent<HTMLDivElement>, uid: string) {
    event.preventDefault();
    event.stopPropagation();
    const point = localPoint(event.clientX, event.clientY);
    setEdgeSel(null);
    setSelSet((current) => (current.includes(uid) ? current : [uid]));
    onSelect(uid);
    setMenu({ kind: "node", x: point.x, y: point.y, uid });
  }

  function onEdgeContextMenu(event: ReactMouseEvent<SVGPathElement>, edge: CanvasEdge) {
    event.preventDefault();
    event.stopPropagation();
    const point = localPoint(event.clientX, event.clientY);
    const ref: EdgeRef = { from: edge.from, to: edge.to, kind: edge.kind ?? "flow" };
    setEdgeSel(ref);
    onSelect(edge.to);
    setMenu({ kind: "edge", x: point.x, y: point.y, edge: ref });
  }

  /* ---------- 小地图：只读节点矩形 + 当前视口框，点一下把那儿挪到中央 ---------- */
  const MINI_W = 196;
  const miniH = Math.round(clamp((MINI_W * bounds.h) / bounds.w, 68, 150));
  const miniK = Math.min(MINI_W / bounds.w, miniH / bounds.h);
  const miniView = {
    x: -view.x / view.k,
    y: -view.y / view.k,
    w: size.w / view.k,
    h: size.h / view.k,
  };

  function miniJump(event: ReactPointerEvent<SVGSVGElement>) {
    const box = miniRef.current?.getBoundingClientRect();
    if (!box) return;
    const px = ((event.clientX - box.left) / box.width) * MINI_W;
    const py = ((event.clientY - box.top) / box.height) * miniH;
    centerOn({ x: bounds.minX + px / miniK, y: bounds.minY + py / miniK });
  }

  const positionOf = (uid: string) => (drag?.uid === uid ? drag.point : pos[uid] ?? { x: 0, y: 0 });

  /** 阶段列头不再画（用户要干净的画布）：保留列间距计算，见 buildLayout 的 HEAD_H */

  /** 回退边各自的走廊车道：多条回退边不会叠在同一条线上 */
  const backLanes = useMemo(() => {
    const lanes = new Map<number, number>();
    let next = 0;
    edges.forEach((edge, index) => {
      const kind = edge.kind ?? "flow";
      if (kind === "rework" || kind === "reject") {
        lanes.set(index, next);
        next += 1;
      }
    });
    return lanes;
  }, [edges]);

  const menuStyle = menu
    ? {
        left: Math.max(8, Math.min(menu.x, Math.max(8, size.w - 214))),
        top: Math.max(8, Math.min(menu.y, Math.max(8, size.h - 190))),
      }
    : undefined;
  const menuNode = menu?.kind === "node" ? nodes.find((node) => node.uid === menu.uid) : undefined;
  const menuEdge = menu?.kind === "edge" ? menu.edge : null;

  return (
    <div
      className={`pc-canvas${panning ? " is-panning" : ""}${link ? " is-linking" : ""}${marquee ? " is-marquee" : ""}`}
      ref={viewportRef}
      onPointerDown={onBackgroundDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onKeyDown={onKeyDown}
      onContextMenu={onCanvasContextMenu}
      onDragStart={(event) => event.preventDefault()}
      onDrop={(event) => event.preventDefault()}
      tabIndex={0}
      role="application"
      aria-label={`计划图谱画布：${nodes.length} 个节点，${edges.length} 条依赖`}
      style={{
        backgroundSize: `${GRID * view.k}px ${GRID * view.k}px`,
        backgroundPosition: `${view.x}px ${view.y}px`,
      }}
    >
      <div className="pc-toolbar" data-ui>
        <div className="pc-zoom">
          <button type="button" onClick={() => { userMoved.current = true; setView((v) => ({ ...v, k: clamp(v.k - 0.12, MIN_K, MAX_K) })); }} aria-label="缩小">
            −
          </button>
          <span className="pc-zoom-val">{Math.round(view.k * 100)}%</span>
          <button type="button" onClick={() => { userMoved.current = true; setView((v) => ({ ...v, k: clamp(v.k + 0.12, MIN_K, MAX_K) })); }} aria-label="放大">
            +
          </button>
          <button type="button" onClick={() => { userMoved.current = false; fit(); }} aria-label="适配窗口">适配</button>
          <button
            type="button"
            className={mini ? "is-on" : undefined}
            aria-pressed={mini}
            aria-label="小地图"
            title="小地图：看整体编排，点一下跳到那儿"
            onClick={() => setMini((value) => !value)}
          >
            小地图
          </button>
        </div>
        {selSet.length > 1 ? <span className="pc-selcount">已选 {selSet.length}</span> : null}
        {toolbarExtra}
      </div>

      <div className="pc-world" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
        {null}

        <svg className="pc-edges" width="1" height="1" aria-hidden="true">
          <defs>
            {/* 每种边一个箭头：颜色跟线走，粗细按 strokeWidth 缩放；
                markerUnits=userSpaceOnUse 时箭尖不随线宽变化，1.6 / 2.0 的线看起来一样利落 */}
            {MARKERS.map((marker) => (
              <marker
                key={marker}
                id={`pc-arrow-${uidSeed}-${marker}`}
                viewBox="0 0 10 10"
                refX="8.2"
                refY="5"
                markerWidth="7.5"
                markerHeight="7.5"
                orient="auto"
                markerUnits="userSpaceOnUse"
              >
                <path d="M 0 1 L 9 5 L 0 9 z" fill={MARKER_FILL[marker]} />
              </marker>
            ))}
          </defs>
          {edges.map((edge, edgeIndex) => {
            const kind = edge.kind ?? "flow";
            if (hiddenKinds?.includes(kind)) return null;
            const from = positionOf(edge.from);
            const to = positionOf(edge.to);
            if (!from || !to) return null;
            if (size.w > 0) {
              const margin = 48;
              const left = (-view.x - margin) / view.k;
              const top = (-view.y - margin) / view.k;
              const right = (size.w - view.x + margin) / view.k;
              const bottom = (size.h - view.y + margin) / view.k;
              const covers = (p: Point) =>
                p.x + NODE_W > left && p.x < right && p.y + NODE_H > top && p.y < bottom;
              if (!covers(from) || !covers(to)) return null;
            }
            const back = kind === "rework" || kind === "reject";
            const points = back
              ? backPoints(from, to, backLanes.get(edgeIndex) ?? 0)
              : forwardPoints(
                  { x: from.x + NODE_W, y: from.y + NODE_H / 2 },
                  { x: to.x, y: to.y + NODE_H / 2 },
                  edgeIndex,
                );
            /* 回退边给更大的圆角：绕回来的一圈读起来是「回头」，而不是又一条折线 */
            const path = roundPath(points, back ? 16 : undefined);
            const look = edgeLook(kind, edge.critical);
            /* flow 是默认线型，不挂 pill（满屏 FLOW 会把图糊掉）；只有 label 或
               非默认 kind（返工/驳回/逻辑）才在线上标一个字，对应参考图的「logic」 */
            const label = (edge.label ?? "").trim() || (kind === "flow" ? "" : kind.toUpperCase());
            const pillW = label ? Math.max(26, label.length * 5.6 + 12) : 0;
            const mid = pathMidpoint(points);
            const key = edgeKeyOf(edge);
            const active =
              edgeSel?.from === edge.from && edgeSel?.to === edge.to && edgeSel.kind === kind;
            const showKill = !readonly && Boolean(onEdgeDelete) && (active || hoverEdge === key);
            return (
              <g
                key={key}
                className={`pc-edge is-${kind}${edge.critical ? " is-critical" : ""}${active ? " is-on" : ""}${hoverEdge === key ? " is-hover" : ""}`}
                data-kind={kind}
                onPointerEnter={() => setHoverEdge(key)}
                onPointerLeave={() => setHoverEdge((current) => (current === key ? null : current))}
              >
                <title>{edge.condition ? `${kind.toUpperCase()} · ${edge.condition}` : label}</title>
                <path
                  className="pc-edge-hit"
                  d={path}
                  onPointerDown={(event) => {
                    event.stopPropagation();
                    focusCanvas();
                    setEdgeSel({ from: edge.from, to: edge.to, kind });
                    onSelect(edge.to);
                  }}
                  onContextMenu={(event) => onEdgeContextMenu(event, edge)}
                />
                <path
                  className="pc-edge-line"
                  d={path}
                  stroke={look.color}
                  strokeWidth={look.width}
                  strokeDasharray={look.dash}
                  markerEnd={`url(#pc-arrow-${uidSeed}-${look.marker})`}
                />
                <g transform={`translate(${mid.x}, ${mid.y})`} pointerEvents="none">
                  {label ? (
                    <>
                      <rect
                        className="pc-edge-chip-bg"
                        x={-pillW / 2}
                        y={-7}
                        width={pillW}
                        height={14}
                        rx={7}
                        stroke={look.color}
                      />
                      <text className="pc-edge-chip" textAnchor="middle" y={3} fill={look.color}>
                        {label}
                      </text>
                    </>
                  ) : null}
                </g>
                {showKill ? (
                  /* 边中点的删除按钮：悬停即出现，点一下即删（不用先选中再按 Delete） */
                  <g
                    className="pc-edge-kill"
                    transform={`translate(${mid.x + pillW / 2 + 12}, ${mid.y})`}
                    onPointerDown={(event) => {
                      event.stopPropagation();
                      event.preventDefault();
                    }}
                    onClick={(event) => {
                      event.stopPropagation();
                      deleteEdgeRef({ from: edge.from, to: edge.to, kind });
                    }}
                  >
                    <title>删除这条连线</title>
                    <circle r={7.5} stroke={look.color} />
                    <path d="M -2.6 -2.6 L 2.6 2.6 M 2.6 -2.6 L -2.6 2.6" stroke={look.color} />
                  </g>
                ) : null}
              </g>
            );
          })}
          {link ? (
            <path
              className="pc-edge-temp"
              d={ortho(
                link.side === "out"
                  ? { x: (pos[link.from]?.x ?? 0) + NODE_W, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 }
                  : { x: pos[link.from]?.x ?? 0, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 },
                link.over
                  ? {
                      x: link.side === "out"
                        ? pos[link.over]?.x ?? 0
                        : (pos[link.over]?.x ?? 0) + NODE_W,
                      y: (pos[link.over]?.y ?? 0) + NODE_H / 2,
                    }
                  : link.cursor,
              )}
            />
          ) : null}
        </svg>

        {marquee ? (
          <div
            className="pc-marquee"
            style={{
              left: Math.min(marquee.x1, marquee.x2),
              top: Math.min(marquee.y1, marquee.y2),
              width: Math.abs(marquee.x2 - marquee.x1),
              height: Math.abs(marquee.y2 - marquee.y1),
            }}
          />
        ) : null}

        {nodes.map((node) => {
          const point = positionOf(node.uid);
          const isSel = selSet.includes(node.uid);
          const isPrimary = selected === node.uid;
          const visual = nodeVisual(node.typeKey, node.roleKey);
          const isEditing = editing?.uid === node.uid;
          /* 运行结果：没有 badge 时这里是 null，下面整行不渲染（高度不变的关键） */
          const run = isEditing ? null : badgeOf(node, runNodes);
          const runToneClass = run ? runTone(run.status) : "idle";
          const runTitle = run
            ? [
                RUN_LABEL[run.status] ?? run.status,
                run.tokens != null ? `${shortTokens(run.tokens)} tokens` : "",
                run.ms != null ? shortMs(run.ms) : "",
                run.artifact ?? "",
                run.note ?? "",
              ]
                .filter(Boolean)
                .join(" · ")
            : "";
          return (
            <div
              key={node.uid}
              data-node
              ref={(el) => {
                if (el) nodeRefs.current.set(node.uid, el);
                else nodeRefs.current.delete(node.uid);
              }}
              draggable={false}
              className={`pc-node is-${node.tone}${node.open ? " is-open" : ""}${isSel ? " is-on" : ""}${isPrimary ? " is-primary" : ""}${isEditing ? " is-editing" : ""}${link?.over === node.uid ? " is-target" : ""}${compact ? " is-compact" : ""}`}
              style={
                {
                  left: point.x,
                  top: point.y,
                  width: NODE_W,
                  minHeight: NODE_H,
                  "--pc-accent": visual.accent,
                  "--pc-fill": visual.fill,
                  "--pc-ink": visual.ink,
                  "--pc-chip": visual.chip,
                  "--pc-ring": visual.ring,
                } as React.CSSProperties
              }
              onPointerDown={(event) => onNodeDown(event, node.uid)}
              onContextMenu={(event) => onNodeContextMenu(event, node.uid)}
              role="button"
              tabIndex={0}
              aria-pressed={isSel}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  event.stopPropagation();
                  beginEdit(node.uid);
                } else if (event.key === " ") {
                  event.preventDefault();
                  onSelect(node.uid);
                }
              }}
            >
              <span className="pc-node-top">
                <span className="pc-node-chip" aria-hidden="true">
                  <Icon name={visual.icon} size={10} />
                </span>
                <span className="pc-node-tag" title={node.typeKey ?? node.title}>
                  {visual.tag}
                </span>
                <span className="pc-node-badge">{node.badge ?? node.uid}</span>
                {node.effort && !compact ? <span className="pc-node-eff">{node.effort}</span> : null}
              </span>
              {isEditing && editing ? (
                <div
                  className="pc-node-edit"
                  data-ui
                  onPointerDown={(event) => event.stopPropagation()}
                  onKeyDown={(event) => {
                    event.stopPropagation();
                    if (event.key === "Escape") {
                      event.preventDefault();
                      cancelEdit();
                    } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                      event.preventDefault();
                      void commitEdit();
                    } else if (event.key === "Enter" && !(event.target instanceof HTMLTextAreaElement)) {
                      event.preventDefault();
                      void commitEdit();
                    }
                  }}
                >
                  <input
                    ref={editTitleRef}
                    className="pc-edit-input"
                    value={editing.draft.title}
                    autoFocus
                    placeholder="节点名称"
                    onChange={(event) =>
                      setEditing((current) =>
                        current ? { ...current, draft: { ...current.draft, title: event.target.value } } : current,
                      )
                    }
                  />
                  <div className="pc-edit-row">
                    {nodeTypes && nodeTypes.length > 0 ? (
                      <select
                        className="pc-edit-select"
                        value={editing.draft.typeKey}
                        title="节点类型"
                        onChange={(event) =>
                          setEditing((current) =>
                            current
                              ? { ...current, draft: { ...current.draft, typeKey: event.target.value } }
                              : current,
                          )
                        }
                      >
                        {nodeTypes.map((type) => (
                          <option key={type.type_key} value={type.type_key}>
                            {type.name || type.type_key}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span className="pc-edit-static">{node.typeKey ?? "agent.task"}</span>
                    )}
                    {roles && roles.length > 0 ? (
                      <select
                        className="pc-edit-select"
                        value={editing.draft.roleKey}
                        title="节点角色（空 = 跟随类型默认）"
                        onChange={(event) =>
                          setEditing((current) =>
                            current
                              ? { ...current, draft: { ...current.draft, roleKey: event.target.value } }
                              : current,
                          )
                        }
                      >
                        <option value="">跟随类型</option>
                        {roles.map((role) => (
                          <option key={role.role_key} value={role.role_key}>
                            {role.name || role.role_key}
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </div>
                  <textarea
                    className="pc-edit-area"
                    rows={2}
                    value={editing.draft.description}
                    placeholder="这个位置要做什么（可选）"
                    onChange={(event) =>
                      setEditing((current) =>
                        current ? { ...current, draft: { ...current.draft, description: event.target.value } } : current,
                      )
                    }
                  />
                  <div className="pc-edit-actions">
                    <button type="button" className="pc-edit-btn" onClick={cancelEdit} disabled={editBusy}>
                      取消
                    </button>
                    <button
                      type="button"
                      className="pc-edit-btn is-primary"
                      onClick={() => void commitEdit()}
                      disabled={editBusy || !editing.draft.title.trim()}
                    >
                      {editBusy ? "保存中…" : "保存"}
                    </button>
                  </div>
                  <span className="pc-edit-hint">⌘/Ctrl+Enter 保存 · Esc 取消</span>
                </div>
              ) : (
                <>
                  <span className="pc-node-title" title={node.title}>
                    {node.title}
                  </span>
                  {compact ? null : (
                    <span className="pc-node-meta">
                      <i className="pc-node-dot" />
                      <span className="pc-node-meta-text">{node.meta}</span>
                    </span>
                  )}
                  {node.description && !compact ? (
                    <span className="pc-node-desc" title={node.description}>
                      {node.description}
                    </span>
                  ) : null}
                </>
              )}
              {/* 运行结果行：单行、可省略；run 为 null 时整段不渲染，卡片高度与从前一致 */}
              {run ? (
                <span className="pc-node-run" title={runTitle}>
                  <i className={`pc-run-dot is-${runToneClass}`} aria-hidden="true" />
                  {run.tokens != null ? <span className="pc-run-tok">{shortTokens(run.tokens)}</span> : null}
                  {run.ms != null ? <span className="pc-run-ms">{shortMs(run.ms)}</span> : null}
                  {run.artifact ? (
                    <span className="pc-run-art">
                      <Icon name="file" size={10} />
                      <span className="pc-run-art-text" title={run.artifact}>
                        {run.artifact}
                      </span>
                    </span>
                  ) : null}
                  {run.note ? (
                    <span className="pc-run-note" title={run.note}>
                      {run.note}
                    </span>
                  ) : null}
                </span>
              ) : null}
              <span className="pc-port is-in" aria-hidden="true" />
              <span className="pc-port is-out" aria-hidden="true" />
              {node.open && !compact && node.tasks?.length && !isEditing ? (
                <span
                  className="pc-node-tasks"
                  onPointerDown={(event) => event.stopPropagation()}
                >
                  {node.tasks.slice(0, MAX_NODE_TASKS).map((task) => (
                    <button
                      key={task.uid}
                      type="button"
                      className="pc-node-task"
                      title={task.title}
                      onClick={() => onTaskOpen?.(task.uid)}
                    >
                      <span className="pc-node-task-id">
                        <i className="pc-node-task-dot" />
                        {task.uid}
                      </span>
                      <span className="pc-node-task-sub">
                        {task.version ? `v${task.version}` : "未建档"}
                      </span>
                    </button>
                  ))}
                  {/* 超过 8 条只报个总数：只读、不进 Tab 顺序、点不动 */}
                  {node.tasks.length > MAX_NODE_TASKS ? (
                    <span
                      className="pc-node-task-more"
                      aria-hidden="true"
                      title={`还有 ${node.tasks.length - MAX_NODE_TASKS} 条任务`}
                    >
                      +{node.tasks.length - MAX_NODE_TASKS}
                    </span>
                  ) : null}
                </span>
              ) : null}
              {readonly || isEditing ? null : (
                <>
                  <span
                    data-handle="out"
                    className="pc-handle is-out"
                    onPointerDown={(event) => onHandleDown(event, node.uid, "out")}
                    title="从右侧拉出新连线（拖到目标节点）"
                  />
                  <span
                    data-handle="in"
                    className="pc-handle is-in"
                    onPointerDown={(event) => onHandleDown(event, node.uid, "in")}
                    title="从左侧接入：拖到上游节点，建立 上游 → 本节点"
                  />
                </>
              )}
            </div>
          );
        })}
      </div>

      {menu ? (
        <div className="pc-menu" data-ui style={menuStyle} role="menu">
          {menu.kind === "edge" && menuEdge ? (
            <>
              <div className="pc-menu-head">
                {menuEdge.from.replace(/^node:/, "")} → {menuEdge.to.replace(/^node:/, "")}
                <span className="pc-menu-kind">{menuEdge.kind.toUpperCase()}</span>
              </div>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item is-danger"
                onClick={() => deleteEdgeRef(menuEdge)}
              >
                删除这条连线
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onSelect(menuEdge.from);
                }}
              >
                选中上游节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onSelect(menuEdge.to);
                }}
              >
                选中下游节点
              </button>
            </>
          ) : null}
          {menu.kind === "node" && menuNode ? (
            <>
              <div className="pc-menu-head">
                {menuNode.badge ?? menuNode.uid}
                <span className="pc-menu-kind">{menuNode.typeKey ?? "NODE"}</span>
              </div>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onNodeEdit}
                onClick={() => beginEdit(menuNode.uid)}
              >
                编辑节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onOpen?.(menuNode.uid);
                }}
              >
                {menuNode.open ? "收起任务" : "展开任务"}
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onEdgeDelete}
                onClick={() => {
                  setMenu(null);
                  edges
                    .filter((edge) => edge.from === menuNode.uid || edge.to === menuNode.uid)
                    .forEach((edge) => onEdgeDelete?.(edge.from, edge.to, edge.kind ?? "flow"));
                }}
              >
                断开相关连线
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item is-danger"
                disabled={readonly || !onNodesDelete}
                onClick={() => requestNodesDelete(selSet.includes(menuNode.uid) ? selSet : [menuNode.uid])}
              >
                删除节点
              </button>
            </>
          ) : null}
          {menu.kind === "canvas" ? (
            <>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onAddNode}
                onClick={() => {
                  setMenu(null);
                  onAddNode?.();
                }}
              >
                新建节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  userMoved.current = false;
                  fit();
                }}
              >
                适配视图
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  setSelSet(nodes.map((node) => node.uid));
                }}
              >
                全选节点
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      {confirmNodes ? (
        <div className="pc-confirm" data-ui role="alertdialog" aria-label="确认删除节点">
          <span className="pc-confirm-text">
            删除 {confirmNodes.length} 个节点？
            <i>节点下还有任务时后端会拒绝删除。</i>
          </span>
          <button type="button" className="pc-confirm-btn" onClick={() => setConfirmNodes(null)}>
            取消
          </button>
          <button
            type="button"
            className="pc-confirm-btn is-danger"
            onClick={() => {
              const uids = confirmNodes;
              setConfirmNodes(null);
              onNodesDelete?.(uids);
            }}
          >
            删除
          </button>
        </div>
      ) : null}

      {mini ? (
        <div className="pc-mini" data-ui>
          <div className="pc-mini-head">
            <span>总览</span>
            <button type="button" className="pc-mini-close" aria-label="关闭小地图" onClick={() => setMini(false)}>
              ×
            </button>
          </div>
          <svg
            ref={miniRef}
            className="pc-mini-map"
            width={MINI_W}
            height={miniH}
            viewBox={`0 0 ${MINI_W} ${miniH}`}
            role="presentation"
            onPointerDown={(event) => {
              // 别让画布的平移/框选接住这串指针事件
              event.stopPropagation();
              event.preventDefault();
              miniPressing.current = true;
              event.currentTarget.setPointerCapture(event.pointerId);
              miniJump(event);
            }}
            onPointerMove={(event) => {
              if (!miniPressing.current) return;
              event.stopPropagation();
              miniJump(event);
            }}
            onPointerUp={(event) => {
              miniPressing.current = false;
              if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                event.currentTarget.releasePointerCapture(event.pointerId);
              }
            }}
            onPointerCancel={() => {
              miniPressing.current = false;
            }}
          >
            <rect className="pc-mini-bg" x={0} y={0} width={MINI_W} height={miniH} rx={5} />
            {nodes.map((node) => {
              const point = pos[node.uid];
              if (!point) return null;
              return (
                <rect
                  key={node.uid}
                  className={`pc-mini-node is-${node.tone}`}
                  x={(point.x - bounds.minX) * miniK}
                  y={(point.y - bounds.minY) * miniK}
                  width={Math.max(NODE_W * miniK, 3)}
                  height={Math.max(NODE_H * miniK, 2)}
                  rx={1.5}
                />
              );
            })}
            <rect
              className="pc-mini-view"
              x={(miniView.x - bounds.minX) * miniK}
              y={(miniView.y - bounds.minY) * miniK}
              width={Math.max(miniView.w * miniK, 8)}
              height={Math.max(miniView.h * miniK, 8)}
              rx={3}
            />
          </svg>
        </div>
      ) : null}

      <div className="pc-legend" data-ui>
        <span><i className="pc-dot is-ok" />完成</span>
        <span><i className="pc-dot is-run" />进行中</span>
        <span><i className="pc-dot is-wait" />等待中</span>
        <span><i className="pc-dot is-idle" />未开始</span>
        <span><i className="pc-dot is-bad" />失败</span>
      </div>

      {!readonly && nodes.length > 0 ? (
        <div className="pc-help" data-ui>
          <span>双击节点编辑</span>
          <span>Shift 拖框选</span>
          <span>Delete 删节点 / 删连线</span>
          <span>Ctrl+Z 撤销</span>
        </div>
      ) : null}

      {nodes.length === 0 ? <div className="pc-empty">{emptyHint}</div> : null}
    </div>
  );
}
