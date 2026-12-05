/**
 * 路由引擎入口（spec §3 的编排层）：规范化输入 → 增量复用 → 逐边路由 → 泳道归位 → 统计。
 *
 * 为什么这一层要单独存在：`router.ts` 只关心「一条边怎么走」，但「哪些边可以复用」
 * 「泳道归位要作用在谁身上」「输出顺序必须与输入 key 一致」都是全局约束。
 * 混进 router 会让单条边的函数持有整张图的状态，测试也没法单独跑。
 */

import type { EdgeRoute, NodeRect, Point, RouteEdgeInput, RouteInput, RouteOptions, RouteOutput, RouteStats } from "./types";
import { EPS, aabbOf, inflateRect, isOrthogonalPath, labelAnchorOf, pathLength, portPoint, rectOf, round2, samePoint, segmentsOf, simplify, unionRect } from "./geometry";
import type { Rect } from "./geometry";
import { GridIndex, crossedBy } from "./spatial";
import { SegmentStore, normalizeLanes, type LanePlan } from "./lanes";
import { createPortUsage, type PortUsage } from "./ports";
import { routeOne } from "./router";
import { resolveOptions } from "./options";
import type { RouterDeps } from "./router";

export { DEFAULT_OPTIONS, resolveOptions } from "./options";
export type { EdgeRoute, EdgeRoute as Route, PortPair, RouteEdgeInput, RouteInput, RouteOptions, RouteOutput, RouteStats } from "./types";

function now(): number {
  return typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now();
}

function byKey<T extends { key: string }>(a: T, b: T): number {
  return a.key < b.key ? -1 : a.key > b.key ? 1 : 0;
}

/** 端点是否还在原位：端口点由「矩形 + side + offset」唯一决定，比记录整张节点表便宜 */
function anchorsMatch(prev: EdgeRoute, from: NodeRect, to: NodeRect): boolean {
  if (prev.points.length < 2) return false;
  if (!isOrthogonalPath(prev.points)) return false;
  const p0 = portPoint(rectOf(from), prev.ports.from, prev.ports.fromOffset);
  const p1 = portPoint(rectOf(to), prev.ports.to, prev.ports.toOffset);
  return samePoint(p0, prev.points[0]) && samePoint(p1, prev.points[prev.points.length - 1]);
}

function registerPortUsage(usage: PortUsage, uid: string, side: string, offset: number): void {
  const k = `${uid}:${side}`;
  const list = usage.get(k);
  if (list) list.push(offset);
  else usage.set(k, [offset]);
}

/**
 * 上一帧的障碍快照：键是上一帧输出的 routes Map 实例。
 *
 * 为什么要存快照而不是「无脑全量重算」：几何复用是拖拽流畅的前提（§3.9 复用率 76%~86%），
 * 但「某个第三方节点挪到了某条线上」必须能击穿复用，否则那条线会一直压在卡片上。
 * 用 WeakMap 挂在 prev 实例上，既拿到了上一帧矩形，又不引入跨调用的可变语义状态
 * （不同的 prev 实例互不影响，prev 被回收时快照一起回收）。
 */
const RECT_SNAPSHOT = new WeakMap<ReadonlyMap<string, EdgeRoute>, ReadonlyMap<string, Rect>>();

function sameRect(a: Rect, b: Rect, eps: number): boolean {
  return Math.abs(a.x - b.x) <= eps && Math.abs(a.y - b.y) <= eps && Math.abs(a.w - b.w) <= eps && Math.abs(a.h - b.h) <= eps;
}

function rectsOverlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/**
 * 本帧矩形变化量（old ∪ new）的外扩盒；没有任何变化时返回 null。
 * 为什么取并集而不是逐 uid 判：一次并集能把「挪走」和「挪来」两个方向都覆盖，
 * 且每帧只做一次矩形求并，与节点数无关。
 */
function changedBox(prev: ReadonlyMap<string, Rect>, cur: readonly Rect[], uids: readonly string[], eps: number): Rect | null {
  let box: Rect | null = null;
  for (let i = 0; i < cur.length; i += 1) {
    const r = cur[i];
    const before = prev.get(uids[i]);
    if (before && sameRect(before, r, eps)) continue;
    if (before) box = unionRect(box, before);
    box = unionRect(box, r);
  }
  for (const [uid, r] of prev) if (!uids.includes(uid)) box = unionRect(box, r);
  return box;
}

function sameNumbers(a: readonly number[] | undefined, b: readonly number[] | undefined): boolean {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) return false;
  return true;
}

function sameStrings(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) return false;
  return true;
}

/** 冷启动全量帧的实测口径（P2-1）：只写一份，供 `__pcPerf` 取证，不参与路由 */
function writeColdStats(stats: RouteStats): void {
  if (typeof window === "undefined") return;
  const g = globalThis as unknown as { __pcPerf?: Record<string, unknown> };
  g.__pcPerf = { ...(g.__pcPerf ?? {}), cold: { ...stats, at: Date.now() } };
}

/**
 * 主入口。契约见 route/types.ts：`routeEdges(input) → { routes, stats }`。
 * 纯函数性质：同输入逐点相等（§8.1），不读时钟以外的外部状态。
 */
export function routeEdges(input: RouteInput): RouteOutput {
  const t0 = now();
  const opt: RouteOptions = resolveOptions(input.options);

  const nodes = input.nodes
    .filter((n) => Number.isFinite(n.x) && Number.isFinite(n.y) && Number.isFinite(n.w) && Number.isFinite(n.h) && typeof n.uid === "string")
    /* 为什么把 w/h<=0 兜成 1 而不是丢掉：首帧实测尺寸未就绪时 w/h 常常是 0，丢掉这些节点会让
       障碍表出现空窗——首帧算出的线在第二帧就不再合法，正是 P0-1 漏报的成因之一。
       spec §3.1 第 1 条本来就要求 `max(1, 实测值)`。 */
    .map((n) => (n.w >= 1 && n.h >= 1 ? n : { ...n, w: Math.max(1, n.w), h: Math.max(1, n.h) }))
    .slice()
    .sort((a, b) => (a.uid < b.uid ? -1 : a.uid > b.uid ? 1 : 0));
  const uids = nodes.map((n) => n.uid);
  const byUid = new Map<string, number>();
  for (let i = 0; i < uids.length; i += 1) byUid.set(uids[i], i);
  const inflated = nodes.map((n) => inflateRect(rectOf(n), opt.obstacleGap));
  const actual = nodes.map((n) => rectOf(n));
  const committed = new SegmentStore(opt.edgeGap);
  const deps: RouterDeps = {
    opt,
    byUid,
    obs: new GridIndex(inflated),
    act: new GridIndex(actual),
    uids,
    committed,
    usage: createPortUsage(),
  };

  /* 边先按 key 升序；同 key 保留第一条，保证输出 Map 的键序与输入一致 */
  const seenKey = new Set<string>();
  const edges: RouteEdgeInput[] = [];
  for (const e of input.edges.slice().sort(byKey)) {
    if (seenKey.has(e.key)) continue;
    seenKey.add(e.key);
    edges.push(e);
  }

  const routes = new Map<string, EdgeRoute>();
  const plans: LanePlan[] = [];
  const pending: { edge: RouteEdgeInput; fromIdx: number; toIdx: number }[] = [];
  let reused = 0;

  /* 障碍变化量：矩形动过的节点（含新增/消失）一次性并成外扩盒，用来击穿几何复用 */
  const prevRects = input.prev ? RECT_SNAPSHOT.get(input.prev) : undefined;
  const movedBox = prevRects ? changedBox(prevRects, actual, uids, opt.reuseEpsilon) : null;
  const dirtyRadius = opt.obstacleGap + opt.laneMaxGap;

  /* 第一遍：能复用就复用。dirty 是「本帧动过的节点 uid」（types.ts），undefined 表示全量重算 */
  for (const edge of edges) {
    const fromIdx = byUid.get(edge.from);
    const toIdx = byUid.get(edge.to);
    if (fromIdx === undefined || toIdx === undefined) continue;
    const prev = input.prev?.get(edge.key);
    const canReuse =
      prev !== undefined &&
      input.dirty !== undefined &&
      !input.dirty.has(edge.from) &&
      !input.dirty.has(edge.to) &&
      !input.dirty.has(edge.key) &&
      anchorsMatch(prev, nodes[fromIdx], nodes[toIdx]);
    /* 端点没动，但有第三方卡片挪到了这条线附近（或从线上挪走）→ 旧几何不再可信，重算。
       用 bbox 相交做粗筛（外扩 obstacleGap + laneMaxGap，等于泳道能占的最大边距），
       比逐段判更快，且「挪走」这种情形也只有 bbox 能覆盖。 */
    const blocked = prev !== undefined && movedBox !== null && rectsOverlap(inflateRect(movedBox, dirtyRadius), inflateRect(aabbOf(prev.points), opt.reuseEpsilon));
    if (canReuse && prev && !blocked) {
      routes.set(edge.key, prev);
      reused += 1;
      for (const s of segmentsOf(prev.points, edge.key)) committed.add(s);
      registerPortUsage(deps.usage, edge.from, prev.ports.from, prev.ports.fromOffset);
      registerPortUsage(deps.usage, edge.to, prev.ports.to, prev.ports.toOffset);
      /* 复用项不复制 points：保持数组同一性，下游 memo 才不会因为「内容一样但引用变了」重渲染 */
      plans.push({ key: edge.key, points: prev.points, locked: true });
      continue;
    }
    pending.push({ edge, fromIdx, toIdx });
  }

  /* 第二遍：按 key 升序逐边计算（顺序即「已提交段」的先后，决定冲突规避的确定性） */
  for (const item of pending) {
    const route = routeOne(nodes[item.fromIdx], nodes[item.toIdx], item.edge.key, deps, item.fromIdx, item.toIdx);
    routes.set(item.edge.key, route);
    plans.push({ key: item.edge.key, points: route.points, locked: false });
  }

  /* 第三遍：动态泳道归位（只动本帧新算的线；复用的线锁死，避免每帧抖动） */
  normalizeLanes(plans, opt, inflated);

  /* 第四遍：`crossed`/`length`/`label` 一律从最终 points 现算，绝不从 prev 继承。
     为什么：它们是「当前矩形集合 × 当前路径」的派生值，任何一侧变了就必须跟着变；
     一旦跟着几何一起复用，就会出现 P0-1 的双向不一致（真穿卡不淡 / 没穿卡却淡）。
     代价是每帧 O(边数 × 段数) 的网格查询，21 条边实测 <1ms。 */
  const planPoints = new Map<string, Point[]>();
  for (const plan of plans) planPoints.set(plan.key, plan.points);

  const out = new Map<string, EdgeRoute>();
  for (const edge of edges) {
    const route = routes.get(edge.key);
    if (!route) continue;
    const pts = planPoints.get(edge.key) ?? route.points;
    const crossed = crossedBy(pts, [edge.from, edge.to], uids, deps.act);
    const length = round2(pathLength(pts));
    const label = labelAnchorOf(pts, opt.labelMinSpan);
    /* 派生值完全没变时沿用旧对象：同一份 points/crossed → 同一个引用，
       这样边层的 memo 不会因为「每帧新建对象」而全量重渲染。 */
    const same =
      pts === route.points &&
      sameStrings(crossed, route.crossed) &&
      length === route.length &&
      (label === route.label || (label !== null && route.label !== null && label.x === route.label.x && label.y === route.label.y));
    out.set(edge.key, same ? route : { ...route, points: pts, label, crossed, length });
  }

  /* 给下一帧留障碍快照（键是本帧的 routes Map，WeakMap 自动回收） */
  const snapshot = new Map<string, Rect>();
  for (let i = 0; i < uids.length; i += 1) snapshot.set(uids[i], actual[i]);
  RECT_SNAPSHOT.set(out, snapshot);

  const computed = out.size - reused;
  const stats: RouteStats = { total: out.size, reused, computed, ms: now() - t0 };
  if (input.prev === undefined && input.dirty === undefined) writeColdStats(stats);
  return { routes: out, stats };
}

/** 预览线（拖拽中）复用同一套几何规则，避免「松手后线突然换形状」 */
export function routePreview(from: NodeRect, to: NodeRect, options?: Partial<RouteOptions>): EdgeRoute {
  const opt = resolveOptions(options);
  const nodes = [from, to].sort((a, b) => (a.uid < b.uid ? -1 : a.uid > b.uid ? 1 : 0));
  const uids = nodes.map((n) => n.uid);
  const byUid = new Map(uids.map((u, i) => [u, i] as const));
  const committed = new SegmentStore(opt.edgeGap);
  const deps: RouterDeps = {
    opt,
    byUid,
    obs: new GridIndex(nodes.map((n) => inflateRect(rectOf(n), opt.obstacleGap))),
    act: new GridIndex(nodes.map((n) => rectOf(n))),
    uids,
    committed,
    usage: createPortUsage(),
  };
  const fi = byUid.get(from.uid) ?? 0;
  const ti = byUid.get(to.uid) ?? 1;
  return routeOne(nodes[fi], nodes[ti], `${from.uid}->${to.uid}->preview`, deps, fi, ti);
}

/** 把一条路径整理成「正交 + 去共线 + 两位小数」的规范形态（B 批画线前也能用） */
export function normalizePoints(points: readonly Point[]): Point[] {
  return simplify(points);
}

export const ROUTE_EPS = EPS;
