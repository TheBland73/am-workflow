/**
 * 画布交互的纯几何层：端口坐标、最近边、预览折线、穿越判定、连线归一化。
 *
 * 为什么单独一层（结构门禁 file_lines = 600 是硬约束，但拆法本身要有意义）：
 *   - 这里全部是**无状态纯函数**：给定矩形与点就有确定答案，不读 React、不碰 rAF；
 *   - `use-interactions` 只剩「手势 → 状态」的编排，读起来就是一张状态机；
 *   - 路由引擎（A 批）按 `EdgeRoute.crossed` 算「静态被穿过的节点」，本文件的
 *     `crossedBy` 算「预览线扫过的节点」，两边用同一套「线段与矩形内部相交」判据，
 *     半透明的口径因此不会一边松一边紧。
 *
 * 约定（见 docs/refactor/canvas-routing-v2-spec.md §6.4 / §6.6 / §7.2）：
 *   - 端口取边中点；最近边平手时 right → bottom → left → top；
 *   - 贴边不算「穿过」：落点端口正好压在卡边上，那一下不该让目标变半透明；
 *   - 连线校验顺序 readonly → self → duplicate（同向任意 kind）→ reverse → ok。
 */

import type { PortSide } from "./route/types";
import type {
  CanvasEdge,
  CanvasLinkReason,
  Point,
  UseCanvasInteractionsArgs,
} from "./types";

/** 落点命中膨胀的默认值（px）：手柄是 12px 的点，手指很难正好戳在卡边上 */
export const DEFAULT_LINK_SLOP = 8;
/** 判定「拖动过」的原始位移（屏幕 px）：小于它仍然算一次点击 */
export const MOVE_EPS = 2;
/** 预览线出端口的直线段长度：和路由的 `portStub` 取同一个视觉节奏 */
const PREVIEW_STUB = 12;

/** 共享的空集合：没有任何节点被穿过时复用它，避免每次 setState 新对象 */
export const NO_CROSS: ReadonlySet<string> = Object.freeze(new Set<string>()) as ReadonlySet<string>;

/**
 * 契约外挂：`duplicate` / `reverse` 的判定需要看现有边表，而 `types.ts` 是只读
 * 架构契约。这里用交叉类型补一列（`PlanCanvas` 本来就有 edges），不改契约本身。
 */
export interface CanvasInteractionArgs extends UseCanvasInteractionsArgs {
  edges?: CanvasEdge[];
}

/** 轴对齐矩形（世界坐标，左上角 + 宽高） */
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 带归属的矩形：命中/穿越判定要回传是谁 */
export interface BoxOf extends Box {
  uid: string;
}

/* 归一到 +0：`Math.round(-0.4)` 会给出 -0，坐标里出现 "-0" 会让签名比较抖动 */
export function round(value: number): number {
  const out = Math.round(value);
  return out === 0 ? 0 : out;
}

/** 矩形某条边的中点（端口位置） */
export function portPointOf(rect: Box, side: PortSide): Point {
  switch (side) {
    case "left":
      return { x: rect.x, y: rect.y + rect.h / 2 };
    case "top":
      return { x: rect.x + rect.w / 2, y: rect.y };
    case "bottom":
      return { x: rect.x + rect.w / 2, y: rect.y + rect.h };
    default:
      return { x: rect.x + rect.w, y: rect.y + rect.h / 2 };
  }
}

/** 端口朝外的单位法线：预览线先沿它走一小段，再拐向指针 */
function outwardOf(side: PortSide): Point {
  switch (side) {
    case "left":
      return { x: -1, y: 0 };
    case "top":
      return { x: 0, y: -1 };
    case "bottom":
      return { x: 0, y: 1 };
    default:
      return { x: 1, y: 0 };
  }
}

/** 点到左右两条边的距离最小者；平手时取 right（与旧的四边口径一致，只是再没有上/下 */
export function nearestSideOf(rect: Box, x: number, y: number): PortSide {
  const right = rect.x + rect.w - x;
  const left = x - rect.x;
  return left < right ? "left" : "right";
}

/** 侧边 → 语义角色：左边/上边是入口（in），右边/下边是出口（out） */
export function roleOfSide(side: PortSide): "in" | "out" {
  return side === "left" || side === "top" ? "in" : "out";
}

/** 预览折线：端口 → 沿法线 stub → 正交折到目标点（不含 A*，只为即时反馈） */
export function buildPreview(rect: Box, fromPort: PortSide, target: Point): Point[] {
  const start = portPointOf(rect, fromPort);
  const normal = outwardOf(fromPort);
  const stub = { x: start.x + normal.x * PREVIEW_STUB, y: start.y + normal.y * PREVIEW_STUB };
  const points: Point[] =
    fromPort === "left" || fromPort === "right"
      ? [start, stub, { x: target.x, y: stub.y }, target]
      : [start, stub, { x: stub.x, y: target.y }, target];
  /* 相邻重复点会让 roundPath 画出零长段（视觉上是个小毛刺），这里压掉 */
  const out: Point[] = [];
  for (const point of points) {
    const last = out[out.length - 1];
    if (last && last.x === point.x && last.y === point.y) continue;
    out.push(point);
  }
  return out;
}

/** 轴对齐线段与矩形**内部**相交：贴边不算（落点端口正好压在卡边上） */
function segmentInsideRect(a: Point, b: Point, rect: Box): boolean {
  const inset = 1;
  const minX = Math.min(a.x, b.x);
  const maxX = Math.max(a.x, b.x);
  const minY = Math.min(a.y, b.y);
  const maxY = Math.max(a.y, b.y);
  return (
    maxX > rect.x + inset &&
    minX < rect.x + rect.w - inset &&
    maxY > rect.y + inset &&
    minY < rect.y + rect.h - inset
  );
}

/** 预览折线扫过的节点（不含源）：拖线时给它们加 `.is-crossed` */
export function crossedBy(points: Point[], rects: BoxOf[], skip: string): ReadonlySet<string> {
  let out: Set<string> | null = null;
  for (const rect of rects) {
    if (rect.uid === skip) continue;
    for (let index = 1; index < points.length; index += 1) {
      if (segmentInsideRect(points[index - 1], points[index], rect)) {
        (out ??= new Set<string>()).add(rect.uid);
        break;
      }
    }
  }
  return out ?? NO_CROSS;
}

/** 两个穿越集合是否等价：等价就不 setState，卡片因此不会整卡重渲染 */
export function sameCrossed(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  if (a === b) return true;
  if (a.size !== b.size) return false;
  for (const uid of a) if (!b.has(uid)) return false;
  return true;
}

/** 从集合里摘掉一个 uid（候选落点不算「被穿越」：预览线终点就压在它身上） */
export function withoutUid(source: ReadonlySet<string>, uid: string | null): ReadonlySet<string> {
  if (!uid || !source.has(uid)) return source;
  const out = new Set(source);
  out.delete(uid);
  return out;
}

/** §6.6 校验顺序：readonly → self → duplicate（同向任意 kind）→ reverse → ok */
export function linkReasonOf(
  from: string,
  to: string,
  edges: CanvasEdge[],
  readonly: boolean,
): CanvasLinkReason {
  if (readonly) return "readonly";
  if (from === to) return "self";
  for (const edge of edges) {
    if (edge.from === from && edge.to === to) return "duplicate";
  }
  for (const edge of edges) {
    if (edge.from === to && edge.to === from) return "reverse";
  }
  return "ok";
}
