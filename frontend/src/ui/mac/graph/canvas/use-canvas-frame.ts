/**
 * pointermove 的帧合并队列（spec §5.2）。
 *
 * 一帧只提交一次：move 事件只把**原始**屏幕坐标写进 `pending`，真正的量化与落点
 * 判定放在 rAF 回调里。触控板一帧能发十几个 move，不合并的话每个都 setState，
 * 60 节点的画布直接掉到 20fps 以下。
 *
 * 三个动作的语义（调用方按手势时机选）：
 *   - `schedule`：排一帧，同帧重复调用只保留最后一次坐标；
 *   - `flush`：丢掉排队中的坐标，**立刻**用给定坐标刷一帧 —— 指针抬起时用，
 *     否则「快速拖到目标立刻松手」会落在线还没走到的地方；
 *   - `cancel`：只清队列不刷帧 —— 取消手势/卸载时用。
 */

import { useCallback, useEffect, useRef } from "react";

interface PendingMove {
  x: number;
  y: number;
}

export interface CanvasFrameQueue {
  schedule(clientX: number, clientY: number): void;
  flush(clientX: number, clientY: number): void;
  cancel(): void;
}

export function useCanvasFrame(onFlush: (clientX: number, clientY: number) => void): CanvasFrameQueue {
  /* 回调每渲染都可能换（它闭包里带着最新的 pos/view），但队列本身要稳定，
     所以最新回调挂 ref，rAF 回调只认 ref.current。 */
  const flushRef = useRef(onFlush);
  flushRef.current = onFlush;
  const pending = useRef<PendingMove | null>(null);
  const frame = useRef(0);

  const cancel = useCallback(() => {
    if (frame.current) cancelAnimationFrame(frame.current);
    frame.current = 0;
    pending.current = null;
  }, []);

  const schedule = useCallback((clientX: number, clientY: number) => {
    pending.current = { x: clientX, y: clientY };
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const next = pending.current;
      pending.current = null;
      if (next) flushRef.current(next.x, next.y);
    });
  }, []);

  const flush = useCallback(
    (clientX: number, clientY: number) => {
      cancel();
      flushRef.current(clientX, clientY);
    },
    [cancel],
  );

  /* 卸载时别把 rAF 留在队列里：它还会去 setState */
  useEffect(() => cancel, [cancel]);

  return { schedule, flush, cancel };
}
