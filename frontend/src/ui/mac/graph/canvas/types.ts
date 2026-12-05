/**
 * 画布的数据契约：节点/边的视图模型、组件 props、交互模式的类型。
 * 本文件只有类型与常量声明，没有运行时代码。
 */

import type {
  Dispatch,
  MutableRefObject,
  PointerEvent as ReactPointerEvent,
  RefObject,
  SetStateAction,
} from "react";
import type { PlanEdgeKind } from "../../../../api/types";
import type { PortSide, RouteOptions, RouteStats } from "./route/types";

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

/** 卡片实测尺寸；路由不能用固定 NODE_H，否则展开的任务区会被线穿过。 */
export interface NodeSize {
  w: number;
  h: number;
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

export interface PlanCanvasProps {
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  /** 由后端 layout 提供的坐标；缺省时自动排版 */
  positions?: Record<string, Point>;
  selected: string | null;
  onSelect: (uid: string | null) => void;
  onMove?: (uid: string, point: Point) => void;
  /**
   * @deprecated 用 onLinkResult：它带 ok/reason，页面能区分「重复」「反向」「只读」。
   * 两者同时给时 onLinkResult 优先；保留它是为了让 RunPage 等旧调用点零改动。
   */
  onConnect?: (from: string, to: string) => void;
  /**
   * 连线结果（成功与失败都会回调）。from → to 始终是**语义方向**：
   * 从 in 手柄起线时，落点节点才是 from，页面无需再判断手柄角色。
   */
  onLinkResult?: (result: CanvasLinkResult) => void;
  /** 是否显示四边起线手柄与落点高亮；默认 true，只读画布可传 false 降噪 */
  showLinkHints?: boolean;
  /** 打开后把路由耗时/复用率写到 window.__pcPerf，供页面联调与性能验收 */
  perfDebug?: boolean;
  /** 路由参数覆盖；只影响画布展示，不改后端数据 */
  routing?: Partial<RouteOptions>;
  /** 落点命中膨胀（px），默认 8；大屏/触屏可调大 */
  linkHitSlop?: number;
  /** 删除一条边；kind 有值时只删这一种语义的边 */
  onEdgeDelete?: (from: string, to: string, kind?: PlanEdgeKind) => void;
  /** Delete 批量删节点；PlanPage 负责确认之外的 API 调用与 toast */
  onNodesDelete?: (uids: string[]) => void;
  /** 画布右键菜单里的「新建节点」：从节点类型里挑一个 */
  onAddNode?: () => void;
  /** 双击 / Enter：打开节点详情（只读面板） */
  onOpen?: (uid: string) => void;
  /** 点节点卡里列出的任务：跳到左侧任务栏那一条 */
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

export interface View {
  x: number;
  y: number;
  k: number;
}

/** 连线语义：out=本节点是上游，in=本节点是下游。物理边由 PortSide 单独表达。 */
export type LinkSide = "out" | "in";

export type CanvasLinkReason = "self" | "duplicate" | "reverse" | "readonly" | "ok";

export interface CanvasLinkResult {
  /** 语义源；从 in 手柄起线时这里已经换成落点节点 */
  from: string;
  /** 语义目标 */
  to: string;
  ok: boolean;
  reason: CanvasLinkReason;
}

/**
 * 拖线中的草稿。preview 是 hook 用「起点端口 → 指针」的便宜折线（不是最终 A* 路径），
 * 只服务即时反馈；落线后由引擎重算，所以这里不承诺与 EdgeRoute 完全一致。
 */
export interface CanvasLinkDraft {
  from: string;
  side: LinkSide;
  /** 起线手柄所在的物理边；A* 会重算，但预览线要从这里出发 */
  fromPort: PortSide;
  cursor: Point;
  /** 命中节点（落点矩形已膨胀 linkHitSlop） */
  over: string | null;
  /** 落点候选端口；null 表示指针还不在任何节点上 */
  overPort: PortSide | null;
  preview: Point[];
}

export interface EdgeRef {
  from: string;
  to: string;
  kind: PlanEdgeKind;
}

export type MenuState =
  | { kind: "edge"; x: number; y: number; edge: EdgeRef }
  | { kind: "node"; x: number; y: number; uid: string }
  | { kind: "canvas"; x: number; y: number }
  | null;

export type InteractionMode = "idle" | "pan" | "node" | "link" | "marquee";

export interface DragDraft {
  uid: string;
  /** 拖拽中的世界坐标；路由的 positionOf 必须读它，而不是 pos[uid] */
  point: Point;
}

export interface MarqueeRect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/**
 * 交互 hook 的入参。把签名放在 types 里，PlanCanvas 与单测才能对同一份契约编程；
 * 具体手势实现仍在 use-interactions.ts，本文件不引入任何运行时依赖。
 */
export interface UseCanvasInteractionsArgs {
  nodes: CanvasNode[];
  pos: Record<string, Point>;
  /** 实测卡片尺寸（展开卡更高）；缺省回退 NODE_W/NODE_H */
  sizes?: Record<string, NodeSize>;
  view: View;
  readonly: boolean;
  menu: MenuState;
  confirmNodes: string[] | null;
  selSet: string[];
  viewportRef: RefObject<HTMLDivElement | null>;
  toWorld: (clientX: number, clientY: number) => Point;
  focusCanvas: () => void;
  setPos: Dispatch<SetStateAction<Record<string, Point>>>;
  setView: Dispatch<SetStateAction<View>>;
  setSelSet: Dispatch<SetStateAction<string[]>>;
  setEdgeSel: Dispatch<SetStateAction<EdgeRef | null>>;
  setMenu: Dispatch<SetStateAction<MenuState>>;
  setConfirmNodes: Dispatch<SetStateAction<string[] | null>>;
  /** 用户手动平移/缩放过：自动 fit 不再打扰 */
  userMoved: MutableRefObject<boolean>;
  onSelect: (uid: string | null) => void;
  onOpen?: (uid: string) => void;
  /** @deprecated 由 onLinkResult 取代；二者同时给时 onLinkResult 优先 */
  onConnect?: (from: string, to: string) => void;
  onLinkResult?: (result: CanvasLinkResult) => void;
  onMove?: (uid: string, point: Point) => void;
  /** false 时不渲染/不响应四边手柄；只读仍由 readonly 兜底 */
  showLinkHints?: boolean;
  /** 落点矩形膨胀，默认 8 */
  linkHitSlop?: number;
}

export interface CanvasInteractions {
  /** 当前手势（ref：pointermove 里读，不进渲染） */
  mode: MutableRefObject<InteractionMode>;
  drag: DragDraft | null;
  link: CanvasLinkDraft | null;
  marquee: MarqueeRect | null;
  panning: boolean;
  /** 预览折线扫过的节点（不含源）；用于拖线时 .is-crossed 半透明 */
  linkCrossed: ReadonlySet<string>;
  onPanePointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onNodePointerDown: (event: ReactPointerEvent<HTMLDivElement>, uid: string) => void;
  /**
   * side 是物理边，role 是语义（out/in）。用户从任意边起线，
   * 端口最终由引擎按评分重算，所以这里不再把 left 写死成 in。
   */
  onHandlePointerDown: (
    event: ReactPointerEvent<HTMLElement>,
    uid: string,
    side: PortSide,
    role: LinkSide,
  ) => void;
  onPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
  /** 与 up 分开：pointercancel 绝不落线 */
  onPointerCancel: (event: ReactPointerEvent<HTMLDivElement>) => void;
  /** 指针离开画布：清掉 link，避免预览线卡在屏幕上 */
  onPointerLeave: (event: ReactPointerEvent<HTMLDivElement>) => void;
  /** Esc / 右键调用；幂等 */
  cancelLink: () => void;
}

export interface CanvasPerfFrame {
  frame: number;
  /** 本帧真正跑了几次 routeEdges */
  routed: number;
  /** 本帧复用的边数 */
  reused: number;
  ms: number;
}

/** perfDebug 打开时挂到 window.__pcPerf；生产默认不写，避免无谓分配。 */
export interface CanvasPerfSnapshot {
  routing: RouteStats;
  frame: number;
  pointerMoves: number;
  frames: CanvasPerfFrame[];
}

declare global {
  interface Window {
    __pcPerf?: CanvasPerfSnapshot;
  }
}
