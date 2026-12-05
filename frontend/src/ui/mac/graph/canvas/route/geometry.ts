/**
 * 几何基元：矩形、正交线段、端口点、折线化简、标签锚点。
 *
 * 为什么独立成一层：端口评分、A*、泳道归位、crossed 判定这四件事都要回答同一个问题
 * 「这条正交线段穿不穿过那个矩形」。如果各自写一份，浮点 eps 一旦不一致，就会出现
 * 「A* 认为能过、校验认为穿了」的自相矛盾路线——那种 bug 在画布上表现为线穿过卡片，
 * 排查成本极高。所以这里只有一个 `segHitsRect`，一个 `EPS`。
 */

import type { NodeRect, Point, PortSide, RouteOptions } from "./types";

/** 浮点比较统一容差（§3.2）；「贴边算不算穿透」这个口径全库只在这里定义一次 */
export const EPS = 0.01;

/** 端口对的确定性顺序：§3.3 排序键里的 outSide / inSide 序 */
export const SIDE_ORDER: readonly PortSide[] = ["right", "bottom", "left", "top"];

/**
 * 真正可以接线的一侧：只有左右。
 *
 * 上下不再起线、也不再落线（2026-12 需求）。类型 `PortSide` 仍保留四个值，
 * 因为 `portNormal`/`portPoint` 的几何是通用的；只是**候选生成**与**交互命中**
 * 都只从这两个值里取，所以 `portCandidates` 的枚举量从 16 组降到 4 组。
 */
export const LINK_SIDES: readonly PortSide[] = ["right", "left"];

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 正交线段；dir 由较大的位移分量决定，len 恒为正 */
export interface Seg {
  a: Point;
  b: Point;
  dir: "h" | "v";
  len: number;
  /** 归属的节点 uid 或路线 key，仅用于调试与冲突报告 */
  owner: string;
}

export function rectOf(node: NodeRect): Rect {
  return { x: node.x, y: node.y, w: node.w, h: node.h };
}

export function inflateRect(r: Rect, by: number): Rect {
  return { x: r.x - by, y: r.y - by, w: r.w + by * 2, h: r.h + by * 2 };
}

export function rectOfInflated(node: NodeRect, by: number): Rect {
  return inflateRect(rectOf(node), by);
}

export function centerOf(node: NodeRect): Point {
  return { x: node.x + node.w / 2, y: node.y + node.h / 2 };
}

export function rectContains(r: Rect, p: Point): boolean {
  return p.x >= r.x - EPS && p.x <= r.x + r.w + EPS && p.y >= r.y - EPS && p.y <= r.y + r.h + EPS;
}

/** 严格内部：贴边不算「在矩形里」，否则网格点会把自己的边界线全判成占用 */
export function rectContainsStrict(r: Rect, p: Point): boolean {
  return p.x > r.x + EPS && p.x < r.x + r.w - EPS && p.y > r.y + EPS && p.y < r.y + r.h - EPS;
}

export function clamp(value: number, lo: number, hi: number): number {
  if (hi < lo) return lo;
  return value < lo ? lo : value > hi ? hi : value;
}

/** 定点取整，用于所有「必须逐点相等」的输出（§8.1）：-0 也归一成 0 */
export function round2(v: number): number {
  const r = Math.round(v * 100) / 100;
  return r === 0 ? 0 : r;
}

export function roundPoint(p: Point): Point {
  return { x: round2(p.x), y: round2(p.y) };
}

export function samePoint(a: Point, b: Point): boolean {
  return Math.abs(a.x - b.x) <= EPS && Math.abs(a.y - b.y) <= EPS;
}

export function dist(a: Point, b: Point): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function manhattan(a: Point, b: Point): number {
  return Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
}

export function pointKey(p: Point): string {
  return `${round2(p.x)},${round2(p.y)}`;
}

export function aabbOf(points: readonly Point[]): Rect {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of points) {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  }
  if (!Number.isFinite(minX)) return { x: 0, y: 0, w: 0, h: 0 };
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}

export function unionRect(a: Rect | null, b: Rect): Rect {
  if (!a) return b;
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  const x2 = Math.max(a.x + a.w, b.x + b.w);
  const y2 = Math.max(a.y + a.h, b.y + b.h);
  return { x, y, w: x2 - x, h: y2 - y };
}

export function inflatePoint(p: Point, by: number): Rect {
  return { x: p.x - by, y: p.y - by, w: by * 2, h: by * 2 };
}

/** 端口外法线；stub 与「首末段方向校验」都用它 */
export function portNormal(side: PortSide): Point {
  switch (side) {
    case "left":
      return { x: -1, y: 0 };
    case "right":
      return { x: 1, y: 0 };
    case "top":
      return { x: 0, y: -1 };
    default:
      return { x: 0, y: 1 };
  }
}

/**
 * 端口切向：offset 增大方向。
 * offset 的定义是「沿该边从左上起点走多远 / 该边长」（§3.3），所以 left/right 上 offset
 * 增大是向下，top/bottom 上 offset 增大是向右。自环的两个分支靠这个方向拉开。
 */
export function portTangent(side: PortSide): Point {
  return side === "left" || side === "right" ? { x: 0, y: 1 } : { x: 1, y: 0 };
}

/** left/right 的边长是 h，top/bottom 的边长是 w */
export function sideLength(r: Rect, side: PortSide): number {
  return side === "left" || side === "right" ? r.h : r.w;
}

export function portPoint(r: Rect, side: PortSide, offset: number): Point {
  const o = clamp(offset, 0, 1);
  switch (side) {
    case "left":
      return { x: r.x, y: r.y + o * r.h };
    case "right":
      return { x: r.x + r.w, y: r.y + o * r.h };
    case "top":
      return { x: r.x + o * r.w, y: r.y };
    default:
      return { x: r.x + o * r.w, y: r.y + r.h };
  }
}

/**
 * 端口沿边的投影位置：把「对端中心」垂直投到这条边上再夹进 [portMin, portMax]。
 * 为什么夹住：贴在卡片角落的端口会被圆角吃掉一半，视觉上像线没接上；
 * 0.18/0.82 让端点落在直线段上，也顺手避开了 node-card 的圆角区。
 */
export function portOffsetFor(
  self: Rect,
  side: PortSide,
  target: Point,
  opt: Pick<RouteOptions, "portMin" | "portMax">,
): number {
  const along = side === "left" || side === "right" ? target.y - self.y : target.x - self.x;
  const span = sideLength(self, side);
  const raw = span <= EPS ? 0.5 : along / span;
  return clamp(raw, opt.portMin, opt.portMax);
}

/** 沿法线外推：端口点 → stub 点。stub 保证路径离开卡片时先走一段直的正交线 */
export function portStubPoint(p: Point, side: PortSide, distance: number): Point {
  const n = portNormal(side);
  return { x: p.x + n.x * distance, y: p.y + n.y * distance };
}

/** 把一个可能是斜的/零长的两段变成 Seg；斜线直接判无效（正交路由不接受斜线） */
export function segment(a: Point, b: Point, owner = ""): Seg | null {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  if (ax <= EPS && ay <= EPS) return null;
  if (ax > EPS && ay > EPS) return null;
  return { a, b, dir: ax >= ay ? "h" : "v", len: Math.hypot(dx, dy), owner };
}

export function segmentsOf(points: readonly Point[], owner = ""): Seg[] {
  const out: Seg[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const s = segment(points[i - 1], points[i], owner);
    if (s) out.push(s);
  }
  return out;
}

export function isOrthogonalPath(points: readonly Point[]): boolean {
  for (let i = 1; i < points.length; i += 1) {
    const dx = Math.abs(points[i].x - points[i - 1].x);
    const dy = Math.abs(points[i].y - points[i - 1].y);
    if (dx > EPS && dy > EPS) return false;
  }
  return points.length >= 2;
}

/**
 * 化简共线点（§3.2）：相邻两段同向则删中间点。
 *
 * 为什么这里连「反向回折」也一起删：`[a, b, c]` 里 b 在 a→c 的线段上时，反向回折
 * （b 在 a 后面）在正交路由里等价于「原地折返」，留着会让 roundPath 画出零长度的
 * 圆角，也会让 bend 计数凭空 +1。删掉之后由调用方用「首段方向 = 端口外法线」校验
 * 把这种回折直接判成无效候选，比让它隐形地留在路径里安全。
 */
export function simplify(points: readonly Point[]): Point[] {
  if (points.length <= 2) return points.map(roundPoint);
  const out: Point[] = [];
  for (const p of points) {
    const rp = roundPoint(p);
    while (out.length >= 1) {
      const last = out[out.length - 1];
      if (samePoint(last, rp)) break;
      if (out.length < 2) break;
      const prev = out[out.length - 2];
      const prevHorizontal = Math.abs(prev.y - last.y) <= EPS;
      const nowHorizontal = Math.abs(last.y - rp.y) <= EPS;
      if (prevHorizontal !== nowHorizontal) break;
      out.pop();
    }
    if (out.length > 0 && samePoint(out[out.length - 1], rp)) continue;
    out.push(rp);
  }
  return out;
}

export function bendCount(points: readonly Point[]): number {
  return Math.max(0, points.length - 2);
}

export function pathLength(points: readonly Point[]): number {
  let total = 0;
  for (let i = 1; i < points.length; i += 1) total += Math.abs(points[i].x - points[i - 1].x) + Math.abs(points[i].y - points[i - 1].y);
  return total;
}

/** 路径序列化成可比较字符串：增量复用与确定性断言的判据（§3.9） */
export function serializePath(points: readonly Point[]): string {
  let out = "";
  for (let i = 0; i < points.length; i += 1) {
    out += `${round2(points[i].x)},${round2(points[i].y)};`;
  }
  return out;
}

/**
 * 线段是否穿过矩形内部（§3.2 的判定口径）。
 * 轴向分离：如果整段都在矩形的某一侧（含 EPS 容差），就不可能穿内部；
 * 否则线段必然跨过矩形内部区域——正交线段没有「擦角而过」的中间态。
 */
export function segHitsRect(a: Point, b: Point, r: Rect, eps = EPS): boolean {
  const minX = Math.min(a.x, b.x);
  const maxX = Math.max(a.x, b.x);
  const minY = Math.min(a.y, b.y);
  const maxY = Math.max(a.y, b.y);
  if (maxX <= r.x + eps) return false;
  if (minX >= r.x + r.w - eps) return false;
  if (maxY <= r.y + eps) return false;
  if (minY >= r.y + r.h - eps) return false;
  return true;
}

/** 两条同向线段在平行方向上的间距；方向不同返回 Infinity（正交段必然相交于一点，不构成平行） */
export function parallelGap(a: Seg, b: Seg): number {
  if (a.dir !== b.dir) return Infinity;
  return a.dir === "h" ? Math.abs(a.a.y - b.a.y) : Math.abs(a.a.x - b.a.x);
}

/** 两条同向线段在投影方向上的重叠长度；<=0 表示只是隔空相望 */
export function overlapLength(a: Seg, b: Seg): number {
  if (a.dir !== b.dir) return 0;
  if (a.dir === "h") {
    const a0 = Math.min(a.a.x, a.b.x);
    const a1 = Math.max(a.a.x, a.b.x);
    const b0 = Math.min(b.a.x, b.b.x);
    const b1 = Math.max(b.a.x, b.b.x);
    return Math.min(a1, b1) - Math.max(a0, b0);
  }
  const a0 = Math.min(a.a.y, a.b.y);
  const a1 = Math.max(a.a.y, a.b.y);
  const b0 = Math.min(b.a.y, b.b.y);
  const b1 = Math.max(b.a.y, b.b.y);
  return Math.min(a1, b1) - Math.max(a0, b0);
}

/** 折线是否自交（非相邻段相交）；泳道归位后自检用 */
export function pathSelfIntersects(points: readonly Point[]): boolean {
  const segs = segmentsOf(points);
  for (let i = 0; i < segs.length; i += 1) {
    for (let j = i + 2; j < segs.length; j += 1) {
      if (segsCross(segs[i], segs[j])) return true;
    }
  }
  return false;
}

/** 两条正交线段是否真正相交（端点相接视为相交；同向重叠也算） */
export function segsCross(a: Seg, b: Seg): boolean {
  const ax0 = Math.min(a.a.x, a.b.x) - EPS;
  const ax1 = Math.max(a.a.x, a.b.x) + EPS;
  const ay0 = Math.min(a.a.y, a.b.y) - EPS;
  const ay1 = Math.max(a.a.y, a.b.y) + EPS;
  const bx0 = Math.min(b.a.x, b.b.x) - EPS;
  const bx1 = Math.max(b.a.x, b.b.x) + EPS;
  const by0 = Math.min(b.a.y, b.b.y) - EPS;
  const by1 = Math.max(b.a.y, b.b.y) + EPS;
  return ax0 <= bx1 && bx0 <= ax1 && ay0 <= by1 && by0 <= ay1;
}

/** 拐点方向：用于给自环挑选「两个不同的外法线」，也用于 A* 的 incomingDir 编码 */
export function dirOf(a: Point, b: Point): 1 | 2 | 3 | 4 {
  if (Math.abs(b.x - a.x) > Math.abs(b.y - a.y)) return b.x > a.x ? 1 : 3;
  return b.y > a.y ? 2 : 4;
}

/**
 * 标签锚点（§3.5）：沿路径累计长度取中点。
 * 优先落在「长度 ≥ labelMinSpan 的水平段」上——Browser 里 SVG text 的包围盒是水平的，
 * 放在竖段上标签会压住旁边的线。没有任何足够长的水平段时退化为整条路径中点（仍保持
 * 在线上），旋转交给渲染层。
 */
export function labelAnchorOf(points: readonly Point[], minSpan: number): Point | null {
  if (points.length < 2) return null;
  const total = pathLength(points);
  const half = total / 2;
  const candidates: { px: number; len: number; x: number; y: number }[] = [];
  let acc = 0;
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1];
    const b = points[i];
    const len = Math.abs(b.x - a.x) + Math.abs(b.y - a.y);
    const horizontal = Math.abs(a.y - b.y) <= EPS && len > EPS;
    if (horizontal && len >= minSpan) {
      /* 该段上离 half 最近的点；用整段中点做首选，等价于「在段内滑到中点」 */
      const y = a.y;
      const x0 = Math.min(a.x, b.x);
      const x1 = Math.max(a.x, b.x);
      candidates.push({ px: Math.abs(acc + len / 2 - half), len, x: clamp((a.x + b.x) / 2, x0, x1), y });
    }
    acc += len;
  }
  if (candidates.length > 0) {
    candidates.sort((a, b) => (a.px !== b.px ? a.px - b.px : b.len !== a.len ? b.len - a.len : a.y !== b.y ? a.y - b.y : a.x - b.x));
    return { x: round2(candidates[0].x), y: round2(candidates[0].y) };
  }
  /* 没有够长的水平段：按契约返回 null（渲染层会退回「不显示标签」而不是把字压到竖线上） */
  return null;
}
