/**
 * 画布的度量常量与自动布局。
 * `autoLayout` 是纯函数：给定节点与换列宽度，算每个节点的世界坐标。
 */

import type { CanvasNode, NodeSize, Point } from "./types";

export const NODE_W = 176;
/* 卡面只剩「类型 / 名字 / 状态」三行，92px 里有三分之一是空的；
   72px 刚好装下它们，画布多出来的高度留给行间距。 */
export const NODE_H = 72;
/* 排版只认 NODE_H：展开卡向下长出来的那截是「浮」在下一行上的（z-index + 阴影），
   不参与 autoLayout，所以点开一张卡不会把别的卡顶走。 */
export const PAD_X = 48;
export const PAD_Y = 48;
/** 展开卡里最多列几条任务：再多卡片就长得比屏幕还高，剩下用一个只读的 +N 小格收尾 */
export const MAX_NODE_TASKS = 8;
/** 列头一行小字占据的高度 */
export const HEAD_H = 26;
/* 列距 = 卡宽 + 空隙，和后端 plan_graph.COLUMN_WIDTH 取同一个值：
   编译坐标（0/220/440…）与画布格点必须是同一套数，否则拖一下就会错半列。 */
export const COLUMN_W = 220;
export const COL_GAP = COLUMN_W - NODE_W;
export const ROW_GAP = 18;
/** 一整行的高度：卡高 + 行间空隙。上下错开的卡吸到这条格线上就自动对齐 */
export const ROW_H = NODE_H + ROW_GAP;
export const MIN_K = 0.3;
export const MAX_K = 1.6;
/** 自动适配时的最小缩放：再小卡片文字就看不清了，宁可留给用户拖动 */
export const FIT_MIN_K = 0.5;
/** 拖动吸附：和画布 16px 网格纸对齐，卡片边缘不会落在半格 */
export const GRID = 16;
/** 双击判定窗口（ms）：两次单击落在同一张卡内就进编辑，不再展开/收起 */
export const DOUBLE_PRESS_MS = 320;

export const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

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

/* ── 拖动吸附 ───────────────────────────────────────────────────────────
   横竖用同一套：都吸 16px 网格纸。上下移动不该比左右更「钝」，
   所以纵向不再按整行 ROW_H(90) 跳，和横向一模一样。 */

/* ── 尺寸与位置：唯一入口 ──────────────────────────────────────────────
   路由（EdgeLayer）与命中（use-interactions）必须读同一份矩形，否则「看起来
   在卡上、判定却空了」。实测尺寸缺省时回退固定卡面（首帧 / jsdom / 未挂载）。 */

const FALLBACK_SIZE: NodeSize = { w: NODE_W, h: NODE_H };

/** 卡片实测尺寸；没有可用实测值就回退 `NODE_W/NODE_H` */
export function sizeOf(sizes: Record<string, NodeSize> | undefined, uid: string): NodeSize {
  const size = sizes?.[uid];
  return size && size.w > 0 && size.h > 0 ? size : FALLBACK_SIZE;
}

/**
 * 节点在**世界坐标**里的位置：拖拽中的那张卡读 `drag.point`，其余读布局坐标。
 * 拖节点时它的连线要跟着手指走；不这么写就会出现「线留在原地、卡在手上」。
 */
export function nodePosition(
  pos: Record<string, Point>,
  drag: { uid: string; point: Point } | null,
  uid: string,
): Point {
  if (drag?.uid === uid) return drag.point;
  return pos[uid] ?? { x: 0, y: 0 };
}

/** 拖动吸附：x、y 都对齐 16px 网格纸。 */
export function snapNodePoint(point: Point): Point {
  /* 归一到 +0：Math.round(-0.4) 会给出 -0，存进布局里会出现 "-0" 这种坐标 */
  const snap = (value: number) => {
    const snapped = Math.round(value / GRID) * GRID;
    return snapped === 0 ? 0 : snapped;
  };
  return { x: snap(point.x), y: snap(point.y) };
}
