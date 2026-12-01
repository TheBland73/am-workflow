/**
 * 画布的数据契约：节点/边的视图模型、组件 props、交互模式的类型。
 * 本文件只有类型与常量声明，没有运行时代码。
 */

import type { PlanEdgeKind } from "../../../../api/types";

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

export interface View {
  x: number;
  y: number;
  k: number;
}

export type LinkSide = "out" | "in";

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

export interface EditDraft {
  title: string;
  typeKey: string;
  roleKey: string;
  description: string;
}
