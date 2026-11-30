import { useCallback, useRef } from "react";

/**
 * 一条可拖动的分隔条。它只报告增量，尺寸与持久化由调用方持有 —— 这样同一个
 * 组件既能拖宽度（v）也能拖高度（h），不会把布局状态藏进 DOM。
 */
export function SplitHandle({
  orientation,
  label,
  onDelta,
  onEnd,
}: {
  orientation: "v" | "h";
  label: string;
  onDelta: (delta: number) => void;
  onEnd?: () => void;
}) {
  const anchor = useRef<{ x: number; y: number } | null>(null);

  const stop = useCallback(() => {
    if (!anchor.current) return;
    anchor.current = null;
    onEnd?.();
  }, [onEnd]);

  return (
    <div
      className={`mc-split is-${orientation}`}
      role="separator"
      aria-orientation={orientation === "v" ? "vertical" : "horizontal"}
      aria-label={label}
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        anchor.current = { x: event.clientX, y: event.clientY };
      }}
      onPointerMove={(event) => {
        const from = anchor.current;
        if (!from) return;
        const delta = orientation === "v" ? event.clientX - from.x : event.clientY - from.y;
        anchor.current = { x: event.clientX, y: event.clientY };
        if (delta !== 0) onDelta(delta);
      }}
      onPointerUp={stop}
      onPointerCancel={stop}
    />
  );
}

/** 读上次拖出来的尺寸；没有或坏值就用默认值。 */
export function readSize(key: string, fallback: number): number {
  try {
    const raw = Number(window.localStorage.getItem(key));
    return Number.isFinite(raw) && raw > 0 ? raw : fallback;
  } catch {
    return fallback;
  }
}

/** 记住尺寸。localStorage 关掉时静默失败，不影响拖动。 */
export function writeSize(key: string, value: number): void {
  try {
    window.localStorage.setItem(key, String(Math.round(value)));
  } catch {
    /* 忽略：隐私模式下不可写 */
  }
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}
