/**
 * 拖线预览：落点命中 + 预览折线 + 穿越集合（spec §6.4 / §7.2）。
 *
 * 一个职责：给定指针所在的世界坐标，算出「现在指向谁、预览线怎么走、谁该变半透明」，
 * 并且**只在真的变了的时候**提交 state —— 拖线时每帧都在算，多余的一次 setState
 * 就是整卡重渲染。
 *
 * 为什么单独成 hook：这段逻辑同时要读 `pos`（拖拽中的节点也要参与命中）、实测
 * `sizes`、`linkHitSlop`，还要写 `link` / `linkCrossed` 两份 state；留在
 * `use-interactions` 里会把「状态机」淹掉。
 */

import { useCallback } from "react";
import {
  DEFAULT_LINK_SLOP,
  buildPreview,
  crossedBy,
  nearestSideOf,
  portPointOf,
  sameCrossed,
  withoutUid,
} from "./interaction-geometry";
import type { BoxOf, CanvasInteractionArgs } from "./interaction-geometry";
import type { PortSide } from "./route/types";
import type { CanvasLinkDraft, Point } from "./types";

export interface LinkPreviewDeps {
  /** 渲染期挂上的最新入参（nodes / linkHitSlop 每帧都可能变） */
  latest: { current: CanvasInteractionArgs };
  /** 唯一的矩形来源：`drag?.point ?? pos[uid]` + 实测尺寸 */
  rectOf: (uid: string) => BoxOf;
  linkRef: { current: CanvasLinkDraft | null };
  crossedRef: { current: ReadonlySet<string> };
  setLink: (value: CanvasLinkDraft) => void;
  setLinkCrossed: (value: ReadonlySet<string>) => void;
}

export interface LinkPreviewApi {
  /** 命中测试：落点矩形膨胀 linkHitSlop；后画的卡在上层，所以倒序扫 */
  hitTest(world: Point): { uid: string; side: PortSide } | null;
  /** 指针移动：更新 cursor / over / preview / linkCrossed（无变化则一次 state 都不写） */
  updateLink(cursor: Point): void;
}

export function useLinkPreview(deps: LinkPreviewDeps): LinkPreviewApi {
  const { latest, rectOf, linkRef, crossedRef, setLink, setLinkCrossed } = deps;

  const hitTest = useCallback(
    (world: Point) => {
      const current = latest.current;
      const slop = Math.max(0, current.linkHitSlop ?? DEFAULT_LINK_SLOP);
      const list = current.nodes;
      for (let index = list.length - 1; index >= 0; index -= 1) {
        const rect = rectOf(list[index].uid);
        if (
          world.x >= rect.x - slop &&
          world.x <= rect.x + rect.w + slop &&
          world.y >= rect.y - slop &&
          world.y <= rect.y + rect.h + slop
        ) {
          return { uid: rect.uid, side: nearestSideOf(rect, world.x, world.y) };
        }
      }
      return null;
    },
    [latest, rectOf],
  );

  const updateLink = useCallback(
    (cursor: Point) => {
      const active = linkRef.current;
      if (!active) return;
      const hit = hitTest(cursor);
      const over = hit?.uid ?? null;
      const overPort = hit?.side ?? null;
      if (
        active.cursor.x === cursor.x &&
        active.cursor.y === cursor.y &&
        active.over === over &&
        active.overPort === overPort
      ) {
        return;
      }
      /* 预览线的终点：命中节点就用它的端口中心，否则跟着指针 */
      const target = hit ? portPointOf(rectOf(hit.uid), hit.side) : cursor;
      const preview = buildPreview(rectOf(active.from), active.fromPort, target);
      const next: CanvasLinkDraft = { ...active, cursor, over, overPort, preview };
      linkRef.current = next;
      setLink(next);
      const rects = latest.current.nodes.map((node) => rectOf(node.uid));
      const crossed = withoutUid(crossedBy(preview, rects, active.from), over);
      if (!sameCrossed(crossed, crossedRef.current)) {
        crossedRef.current = crossed;
        setLinkCrossed(crossed);
      }
    },
    [crossedRef, hitTest, latest, linkRef, rectOf, setLink, setLinkCrossed],
  );

  return { hitTest, updateLink };
}
