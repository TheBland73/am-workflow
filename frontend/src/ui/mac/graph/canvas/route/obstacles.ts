/**
 * 局部正交可见性图与 A*（§3.2 / §3.4）。
 *
 * 网格索引与线段冲突判定在 `spatial.ts`：那边负责「怎么快速查冲突」，这边负责
 * 「怎么在冲突里找一条拐点最少的正交折线」。唯一耦合是 GridIndex 的查询接口。
 */

import type { Point, RouteOptions } from "./types";
import { EPS, SIDE_ORDER, clamp, dist, inflateRect, manhattan, pointKey, round2, segment, type Rect } from "./geometry";
import { MinHeap, type GridIndex } from "./spatial";
export interface VisGraph {
  pts: Point[];
  adj: number[][];
  key: Map<string, number>;
}

const MAX_LOCAL_OBSTACLES = 14;

/**
 * 构建局部 Hanan 网格（§3.2 的实现形态）。
 *
 * 为什么不是「纯角点可见性图」：纯角点图在两个节点 x 坐标不重合时会不连通——
 * 网格布局里每列卡片 x 相同，跨列边缘就找不到一个公共的 y 走廊，A* 必然失败。
 * Hanan 网格是它的超集（所有障碍边界延长线的交点），在保留「正交可见性」语义的
 * 同时保证连通，节点数也仍然可控（局部区域 × 附近 14 个障碍）。
 *
 * stub 点必须在建图前注入：这样每个端口对的 stub 天然是图顶点，一条边只建一次图。
 */
export function buildVisGraph(stubs: readonly Point[], region: Rect, index: GridIndex, opt: RouteOptions): VisGraph {
  const pad = opt.obstacleGap * 2 + opt.laneMaxGap;
  const area = inflateRect(region, pad);
  const xs = new Set<number>();
  const ys = new Set<number>();
  xs.add(round2(area.x));
  xs.add(round2(area.x + area.w));
  ys.add(round2(area.y));
  ys.add(round2(area.y + area.h));
  const center = { x: area.x + area.w / 2, y: area.y + area.h / 2 };
  const picked = index
    .collect(area)
    .sort((ia, ib) => {
      const ra = index.rect(ia);
      const rb = index.rect(ib);
      const da = manhattan(center, { x: ra.x + ra.w / 2, y: ra.y + ra.h / 2 });
      const db = manhattan(center, { x: rb.x + rb.w / 2, y: rb.y + rb.h / 2 });
      return da !== db ? da - db : ia - ib;
    })
    .slice(0, MAX_LOCAL_OBSTACLES);
  for (const i of picked) {
    const r = index.rect(i);
    xs.add(round2(clamp(r.x, area.x, area.x + area.w)));
    xs.add(round2(clamp(r.x + r.w, area.x, area.x + area.w)));
    ys.add(round2(clamp(r.y, area.y, area.y + area.h)));
    ys.add(round2(clamp(r.y + r.h, area.y, area.y + area.h)));
  }
  for (const p of stubs) {
    xs.add(round2(p.x));
    ys.add(round2(p.y));
  }
  const xsSorted = [...xs].sort((a, b) => a - b);
  const ysSorted = [...ys].sort((a, b) => a - b);

  const pts: Point[] = [];
  const key = new Map<string, number>();
  /* x 外层、y 内层 → 顶点 id 顺序 == (x,y) 字典序，正好满足 §3.4「邻居按 (x,y,id) 排序」 */
  for (const x of xsSorted) {
    for (const y of ysSorted) {
      const p = { x, y };
      if (index.hitPoint(p) >= 0) continue;
      key.set(pointKey(p), pts.length);
      pts.push(p);
    }
  }
  const adj: number[][] = pts.map(() => []);
  /* 同一列（x 相同）上相邻两点连边；pts 是 x 外层顺序，所以列内 y 是升序 */
  for (let i = 0; i < pts.length; i += 1) {
    const p = pts[i];
    for (let j = i + 1; j < pts.length; j += 1) {
      const q = pts[j];
      if (Math.abs(q.x - p.x) > EPS) break;
      if (index.hit(p, q) < 0) {
        adj[i].push(j);
        adj[j].push(i);
      }
    }
  }
  /* 同一行（y 相同）上相邻两点连边 */
  const byRow = new Map<number, number[]>();
  for (let i = 0; i < pts.length; i += 1) {
    const yk = round2(pts[i].y);
    const list = byRow.get(yk);
    if (list) list.push(i);
    else byRow.set(yk, [i]);
  }
  for (const list of byRow.values()) {
    for (let k = 1; k < list.length; k += 1) {
      const i = list[k - 1];
      const j = list[k];
      if (index.hit(pts[i], pts[j]) < 0) {
        adj[i].push(j);
        adj[j].push(i);
      }
    }
  }
  for (const list of adj) list.sort((a, b) => a - b);
  return { pts, adj, key };
}

/* ────────────────────────────── A* ────────────────────────────── */

export interface AstarCost {
  bendCost: number;
  /** 边 (v0 → v1) 的额外代价；Infinity 表示硬冲突、不可走 */
  extra: (v0: number, v1: number) => number;
}

export interface AstarResult {
  verts: number[];
  bends: number;
}

/**
 * 状态 = (顶点, incomingDir)（§3.4），dir：0 无 / 1 right / 2 down / 3 left / 4 up。
 *
 * 为什么状态里带方向：不带的话 A* 眼里「右-下-右」和「右-右」等价，最短路会挑到
 * 一条拐点极多的折线；把「拐弯 = bendCost」折进状态转移，才能在搜索时就按视觉代价最优。
 */
export function astar(graph: VisGraph, start: number, goal: number, cost: AstarCost): AstarResult | null {
  const n = graph.pts.length;
  if (start < 0 || goal < 0 || start >= n || goal >= n) return null;
  const goalPoint = graph.pts[goal];
  const states = n * 5;
  const g = new Array<number>(states).fill(Infinity);
  const f = new Array<number>(states).fill(Infinity);
  const parent = new Int32Array(states).fill(-1);
  const done = new Uint8Array(states);
  const dirOfEdge = (v0: number, v1: number): number => {
    const a = graph.pts[v0];
    const b = graph.pts[v1];
    if (Math.abs(b.x - a.x) > Math.abs(b.y - a.y)) return b.x > a.x ? 1 : 3;
    return b.y > a.y ? 2 : 4;
  };
  const compareState = (sa: number, sb: number): number => {
    const fa = f[sa];
    const fb = f[sb];
    if (Math.abs(fa - fb) > 1e-9) return fa - fb;
    const ga = g[sa];
    const gb = g[sb];
    if (Math.abs(ga - gb) > 1e-9) return ga - gb;
    const va = Math.floor(sa / 5);
    const vb = Math.floor(sb / 5);
    if (va !== vb) return va - vb;
    return (sa % 5) - (sb % 5);
  };
  const heap = new MinHeap((a, b) => compareState(a, b) < 0);
  const startState = start * 5;
  g[startState] = 0;
  f[startState] = manhattan(graph.pts[start], goalPoint);
  heap.push(startState);
  let goalState = -1;
  while (heap.size > 0) {
    const state = heap.pop();
    if (done[state]) continue;
    done[state] = 1;
    const v = Math.floor(state / 5);
    if (v === goal) {
      goalState = state;
      break;
    }
    const inDir = state % 5;
    const cur = g[state];
    for (const next of graph.adj[v]) {
      const extra = cost.extra(v, next);
      if (!Number.isFinite(extra)) continue;
      const dir = dirOfEdge(v, next);
      const bend = inDir !== 0 && dir !== inDir ? cost.bendCost : 0;
      const ns = next * 5 + dir;
      const ng = cur + dist(graph.pts[v], graph.pts[next]) + extra + bend;
      if (ng >= g[ns] - 1e-9) continue;
      g[ns] = ng;
      f[ns] = ng + manhattan(graph.pts[next], goalPoint);
      parent[ns] = state;
      heap.push(ns);
    }
  }
  if (goalState < 0) return null;
  const verts: number[] = [];
  let s = goalState;
  while (s >= 0) {
    verts.push(Math.floor(s / 5));
    s = parent[s];
  }
  verts.reverse();
  let bends = 0;
  for (let i = 2; i < verts.length; i += 1) {
    const d0 = dirOfEdge(verts[i - 2], verts[i - 1]);
    const d1 = dirOfEdge(verts[i - 1], verts[i]);
    if (d0 !== d1) bends += 1;
  }
  return { verts, bends };
}

/** 端口侧序索引，供评分排序做确定性 tie-break */
export function sideRank(side: string): number {
  const i = SIDE_ORDER.indexOf(side as (typeof SIDE_ORDER)[number]);
  return i < 0 ? 99 : i;
}

/** 失效保护：A* 图退化（两点重合）时返回 null 而不是抛错 */
export function graphPathOf(graph: VisGraph, verts: readonly number[]): Point[] | null {
  if (verts.length < 2) return null;
  const out: Point[] = [];
  for (const v of verts) {
    const p = graph.pts[v];
    if (!p) return null;
    out.push(p);
  }
  return out;
}

/** 一条正交线段的最小可通行性（供 router 的直线候选做同一口径校验） */
export function freeSegment(a: Point, b: Point, index: GridIndex): boolean {
  const s = segment(a, b);
  if (!s) return false;
  return index.hit(a, b) < 0;
}
