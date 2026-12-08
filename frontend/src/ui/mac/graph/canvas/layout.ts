/**
 * 画布的度量常量与自动布局。
 * `autoLayout` 是纯函数：给定节点与换列宽度，算每个节点的世界坐标。
 */

import type { CanvasNode, Point } from "./types";

export const NODE_W = 176;
export const NODE_H = 92;
/* 排版只认 NODE_H：展开卡向下长出来的那截是「浮」在下一行上的（z-index + 阴影），
   不参与 autoLayout，所以点开一张卡不会把别的卡顶走。 */
export const PAD_X = 48;
export const PAD_Y = 48;
/** 展开卡里最多列几条任务：再多卡片就长得比屏幕还高，剩下用一个只读的 +N 小格收尾 */
export const MAX_NODE_TASKS = 8;
/** 列头一行小字占据的高度 */
export const HEAD_H = 26;
export const COL_GAP = 36;
export const ROW_GAP = 18;
export const MIN_K = 0.3;
export const MAX_K = 1.6;
/** 自动适配时的最小缩放：再小卡片文字就看不清了，宁可留给用户拖动 */
export const FIT_MIN_K = 0.5;
/** 拖动吸附：和画布 16px 网格纸对齐，卡片边缘不会落在半格 */
export const GRID = 16;
/** 双击判定窗口（ms）：两次单击落在同一张卡内就进编辑，不再展开/收起 */
export const DOUBLE_PRESS_MS = 320;

export const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

/* ── 运行结果行：数字缩写 ─────────────────────────────────────────────── */
/** 卡片只有 176px：token 一律缩到 4 个字符内（842 / 1.2k / 12.4k / 1.2M）。 */

export const MAX_ROWS = 5;
/** 折行后，上下两条列带之间的行距 */
export const BAND_GAP = 34;

/** 一阶段一列；组内任务超过 MAX_ROWS 时折行成多列，列头留在组首列上方。
    给了 wrap 时，列排到 wrap 就换行，块与块之间留出 BAND_GAP 的行距。 */

export function autoLayout(nodes: CanvasNode[], wrap?: number): Record<string, Point> {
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
