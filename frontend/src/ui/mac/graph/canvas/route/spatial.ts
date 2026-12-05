/**
 * 空间索引、线段冲突判定、最小堆。
 *
 * 为什么从 obstacles.ts 拆出来：那个文件要同时装「可见性图 + A* + 网格索引」，已经
 * 428 行、越过单文件 400 行的硬约束；索引本身是纯数据结构，与路由算法没有耦合，
 * 拆开后「查冲突」这条热点路径可以单独读、单独改。
 *
 * 为什么用均匀网格而不是四叉树：障碍数量是个位到几十个（一屏卡片），网格的查询常数
 * 比树低一个量级、构造是 O(n)，而 A* 每次松弛都要查一次冲突 —— 这条路径的速度直接
 * 决定拖拽时的帧率（§3.10：8ms 内出结果）。
 */

import type { Point } from "./types";
import { clamp, rectContainsStrict, segHitsRect, unionRect, type Rect } from "./geometry";
/* ────────────────────────────── 网格索引 ────────────────────────────── */

const MAX_CELLS = 1024;

export class GridIndex {
  private readonly rects: readonly Rect[];
  private readonly cell: number;
  private readonly ox: number;
  private readonly oy: number;
  private readonly cols: number;
  private readonly rows: number;
  private readonly buckets: number[][];
  private readonly stamp: Int32Array;
  private tick = 0;

  constructor(rects: readonly Rect[], cell = 240) {
    this.rects = rects;
    let box: Rect | null = null;
    for (const r of rects) box = unionRect(box, r);
    const b = box ?? { x: 0, y: 0, w: 0, h: 0 };
    /* 卡片全挤在角落时 cell 会退化，夹一个下限避免桶数爆炸 */
    let step = Math.max(cell, 32);
    let cols = Math.max(1, Math.ceil(b.w / step) + 1);
    let rows = Math.max(1, Math.ceil(b.h / step) + 1);
    while (cols * rows > MAX_CELLS) {
      step *= 2;
      cols = Math.max(1, Math.ceil(b.w / step) + 1);
      rows = Math.max(1, Math.ceil(b.h / step) + 1);
    }
    this.cell = step;
    this.ox = b.x - step;
    this.oy = b.y - step;
    this.cols = cols + 1;
    this.rows = rows + 1;
    this.buckets = new Array(this.cols * this.rows);
    for (let i = 0; i < this.buckets.length; i += 1) this.buckets[i] = [];
    this.stamp = new Int32Array(rects.length).fill(-1);
    for (let i = 0; i < rects.length; i += 1) this.insert(i, rects[i]);
  }

  get size(): number {
    return this.rects.length;
  }

  rect(i: number): Rect {
    return this.rects[i];
  }

  /** 点是否落在某个矩形内部（严格内部；贴边算自由，见 §3.2） */
  hitPoint(p: Point): number {
    const list = this.cellList(p, p);
    for (const i of list) if (rectContainsStrict(this.rects[i], p)) return i;
    return -1;
  }

  /** 第一段线段穿过的矩形下标；-1 = 没穿。skip 用于放过两端的自身矩形 */
  hit(a: Point, b: Point, skip?: readonly number[]): number {
    for (const i of this.cellList(a, b)) {
      if (skip && skip.includes(i)) continue;
      if (segHitsRect(a, b, this.rects[i])) return i;
    }
    return -1;
  }

  hitsAll(a: Point, b: Point): number[] {
    const out: number[] = [];
    for (const i of this.cellList(a, b)) {
      if (segHitsRect(a, b, this.rects[i])) out.push(i);
    }
    return out;
  }

  /** 与区域相交的矩形（用于挑局部障碍） */
  collect(region: Rect): number[] {
    return this.cellList({ x: region.x, y: region.y }, { x: region.x + region.w, y: region.y + region.h }).filter((i) =>
      segHitsRect({ x: region.x, y: region.y }, { x: region.x + region.w, y: region.y + region.h }, this.rects[i]),
    );
  }

  private insert(index: number, r: Rect): void {
    const c0 = this.colOf(r.x);
    const c1 = this.colOf(r.x + r.w);
    const r0 = this.rowOf(r.y);
    const r1 = this.rowOf(r.y + r.h);
    for (let col = c0; col <= c1; col += 1) {
      for (let row = r0; row <= r1; row += 1) this.buckets[row * this.cols + col].push(index);
    }
  }

  private colOf(x: number): number {
    return clamp(Math.floor((x - this.ox) / this.cell), 0, this.cols - 1);
  }

  private rowOf(y: number): number {
    return clamp(Math.floor((y - this.oy) / this.cell), 0, this.rows - 1);
  }

  /**
   * 线段包围盒覆盖的桶里的矩形下标（去重）。
   * 超过 MAX_CELLS 个桶就直接线性扫：桶数爆炸时逐桶遍历比扫全部矩形还慢。
   */
  private cellList(a: Point, b: Point): number[] {
    const c0 = this.colOf(Math.min(a.x, b.x));
    const c1 = this.colOf(Math.max(a.x, b.x));
    const r0 = this.rowOf(Math.min(a.y, b.y));
    const r1 = this.rowOf(Math.max(a.y, b.y));
    if ((c1 - c0 + 1) * (r1 - r0 + 1) > MAX_CELLS) {
      return this.rects.map((_, i) => i);
    }
    this.tick += 1;
    const out: number[] = [];
    for (let row = r0; row <= r1; row += 1) {
      for (let col = c0; col <= c1; col += 1) {
        for (const i of this.buckets[row * this.cols + col]) {
          if (this.stamp[i] === this.tick) continue;
          this.stamp[i] = this.tick;
          out.push(i);
        }
      }
    }
    return out;
  }
}

/** 线段穿过哪些非端点节点（§3.5 的 crossed；用实际矩形、不用膨胀矩形） */
export function crossedBy(points: readonly Point[], exclude: readonly string[], ids: readonly string[], index: GridIndex): string[] {
  const hits = new Set<string>();
  for (let i = 1; i < points.length; i += 1) {
    for (const ri of index.hitsAll(points[i - 1], points[i])) {
      const uid = ids[ri];
      if (!exclude.includes(uid)) hits.add(uid);
    }
  }
  return [...hits].sort();
}

/* ────────────────────────────── 二叉堆 ────────────────────────────── */

export class MinHeap {
  private readonly items: number[] = [];

  constructor(private readonly less: (a: number, b: number) => boolean) {}

  get size(): number {
    return this.items.length;
  }

  push(v: number): void {
    const a = this.items;
    a.push(v);
    let i = a.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (!this.less(a[i], a[p])) break;
      const t = a[i];
      a[i] = a[p];
      a[p] = t;
      i = p;
    }
  }

  pop(): number {
    const a = this.items;
    const top = a[0];
    const last = a.pop() as number;
    if (a.length > 0) {
      a[0] = last;
      let i = 0;
      for (;;) {
        const l = i * 2 + 1;
        const r = l + 1;
        let m = i;
        if (l < a.length && this.less(a[l], a[m])) m = l;
        if (r < a.length && this.less(a[r], a[m])) m = r;
        if (m === i) break;
        const t = a[i];
        a[i] = a[m];
        a[m] = t;
        i = m;
      }
    }
    return top;
  }
}

/* ──────────────────────── 局部正交可见性图 ──────────────────────── */
