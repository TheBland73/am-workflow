/** `autoLayout` 是纯函数：坐标必须逐值固定，换算法就得改测试。 */

import { describe, expect, it } from "vitest";

import {
  COL_GAP,
  GRID,
  HEAD_H,
  MAX_ROWS,
  NODE_H,
  NODE_W,
  PAD_X,
  PAD_Y,
  ROW_GAP,
  autoLayout,
  snapNodePoint,
} from "./layout";
import type { CanvasNode } from "./types";

function node(uid: string, phaseIndex: number): CanvasNode {
  return { uid, phaseIndex, x: 0, y: 0, taskCount: 0 } as unknown as CanvasNode;
}

describe("autoLayout", () => {
  it("空输入返回空表", () => {
    expect(autoLayout([])).toEqual({});
  });

  it("单个节点落在左上角的内边距处，行高再下移表头", () => {
    const out = autoLayout([node("n1", 0)]);
    expect(out.n1).toEqual({ x: PAD_X, y: PAD_Y + HEAD_H });
  });

  it("同阶段自上而下按行距排列", () => {
    const out = autoLayout([node("a", 0), node("b", 0)]);
    expect(out.a).toEqual({ x: PAD_X, y: PAD_Y + HEAD_H });
    expect(out.b).toEqual({ x: PAD_X, y: PAD_Y + HEAD_H + (NODE_H + ROW_GAP) });
  });

  it("超过 MAX_ROWS 就在右侧开新列", () => {
    const nodes = Array.from({ length: MAX_ROWS + 1 }, (_, index) => node(`n${index}`, 0));
    const out = autoLayout(nodes);
    expect(out[`n${MAX_ROWS}`]).toEqual({
      x: PAD_X + NODE_W + COL_GAP,
      y: PAD_Y + HEAD_H,
    });
  });

  it("阶段乱序传入时按 phaseIndex 升序排（结果与传入顺无关）", () => {
    const forward = autoLayout([node("p0", 0), node("p1", 1)]);
    const backward = autoLayout([node("p1", 1), node("p0", 0)]);
    expect(backward).toEqual(forward);
    expect(forward.p1.x).toBeGreaterThan(forward.p0.x);
  });

  it("给 wrap 且列数超出时，后续阶段换到下一行带", () => {
    const narrow = autoLayout([node("a", 0), node("b", 1)], 1);
    expect(narrow.b.y).toBeGreaterThan(narrow.a.y);
    expect(narrow.b.x).toBe(PAD_X);
  });
});

describe("snapNodePoint", () => {
  it("横竖走同一套 16px 网格：上下移动和左右一样细", () => {
    expect(snapNodePoint({ x: 33, y: 47 })).toEqual({ x: 2 * GRID, y: 3 * GRID });
    expect(snapNodePoint({ x: -7, y: -9 })).toEqual({ x: 0, y: -16 });
  });

  it("纵向只跨一格就只挪 16px（不再按整行 90px 跳）", () => {
    const from = snapNodePoint({ x: 220, y: 0 });
    const to = snapNodePoint({ x: 220, y: 20 });
    expect(Math.abs(to.y - from.y)).toBe(GRID);
  });
});
