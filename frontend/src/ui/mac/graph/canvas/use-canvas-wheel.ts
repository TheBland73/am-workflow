/**
 * 画布的滚轮手势：⌘/Ctrl + 滚轮 = 以光标为锚点缩放，否则 = 平移（spec §5.2）。
 *
 * 为什么自己挂监听而不写 `onWheel`：React 把 wheel 监听在 root 上并且是 **passive**
 * 的，`onWheel` 里的 `preventDefault()` 拦不住浏览器缩放（⌘+滚轮会整页放大）。
 * 缩放是画布的核心手势，必须用 non-passive 原生监听。
 *
 * 平移同样 rAF 合并：触控板一帧能发十几个 wheel，逐个 setState 会把画布拖垮。
 */

import { useEffect, useRef } from "react";
import type { Dispatch, SetStateAction } from "react";
import { MAX_K, MIN_K, clamp } from "./layout";
import { round } from "./interaction-geometry";
import type { InteractionMode, MenuState, View } from "./types";

interface WheelDeps {
  /** 画布可交互区域：wheel 监听挂它身上，坐标也相对它换算 */
  viewportRef: { current: HTMLDivElement | null };
  /** 拖线期间锁住视口：预览线的坐标系不能在半途被滚动改掉 */
  mode: { current: InteractionMode };
  setView: Dispatch<SetStateAction<View>>;
  setMenu: Dispatch<SetStateAction<MenuState>>;
  /** 手动平移/缩放过：自动 fit 不再打扰 */
  userMoved: { current: boolean };
}

export function useCanvasWheel(deps: WheelDeps): void {
  const { viewportRef } = deps;
  /* 入参每渲染都是新对象，但监听只挂一次：最新的一份挂 ref 上给事件处理器读 */
  const latest = useRef<WheelDeps>(deps);
  latest.current = deps;

  useEffect(() => {
    const element = viewportRef.current;
    if (!element) return;
    let wheelFrame = 0;
    let wheelX = 0;
    let wheelY = 0;

    function flushWheel() {
      wheelFrame = 0;
      const dx = wheelX;
      const dy = wheelY;
      wheelX = 0;
      wheelY = 0;
      latest.current.setView((value) => {
        const x = round(value.x - dx);
        const y = round(value.y - dy);
        return value.x === x && value.y === y ? value : { ...value, x, y };
      });
    }

    function onNativeWheel(event: WheelEvent) {
      if (latest.current.mode.current === "link") return;
      const current = latest.current;
      current.userMoved.current = true;
      current.setMenu(null);
      const box = element!.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const cx = event.clientX - box.left;
        const cy = event.clientY - box.top;
        const delta = event.deltaY;
        current.setView((value) => {
          const next = clamp(value.k * (1 - delta * 0.0016), MIN_K, MAX_K);
          if (next === value.k) return value;
          return {
            k: next,
            x: round(cx - ((cx - value.x) / value.k) * next),
            y: round(cy - ((cy - value.y) / value.k) * next),
          };
        });
        return;
      }
      // 触控板横滑/竖滑都算平移：图表是双轴的，别只认 deltaY
      if (event.deltaX || event.deltaY) {
        event.preventDefault();
        wheelX += event.deltaX;
        wheelY += event.deltaY;
        if (!wheelFrame) wheelFrame = requestAnimationFrame(flushWheel);
      }
    }

    element.addEventListener("wheel", onNativeWheel, { passive: false });
    return () => {
      element.removeEventListener("wheel", onNativeWheel);
      if (wheelFrame) cancelAnimationFrame(wheelFrame);
    };
  }, [viewportRef]);
}
