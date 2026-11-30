import type { CSSProperties } from "react";

export type TaskMarkState = "done" | "doing" | "todo";

/* 与 ui/mac/icons.tsx 的 checkCircle 共用同一套几何：24 网格、闭环 r=8.8（描边 1.5）、
   内部大勾 2.2，勾的三个点 (7.6,12.5) → (10.5,15.4) → (16.4,9.2) 都在环内，不碰环壁。
   任务栏状态点、快照「有效」、门「已通过」、组会「已采纳」四处是同一支字形。 */
const CHECK_PATH = "m7.6 12.5 2.9 2.9 5.9-6.2";
const RING_R = 8.8;
const RING_W = 1.5;
const CHECK_W = 2.2;

export function TaskMark({
  state,
  size = 16,
  style,
}: {
  state: TaskMarkState;
  size?: number;
  style?: CSSProperties;
}) {
  return (
    <svg
      className={`mc-task-mark is-${state}`}
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={RING_W}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      style={style}
    >
      <circle cx="12" cy="12" r={RING_R} />
      {state === "done" ? (
        <path d={CHECK_PATH} strokeWidth={CHECK_W} />
      ) : state === "doing" ? (
        <circle cx="12" cy="12" r="3.4" fill="currentColor" stroke="none" />
      ) : null}
    </svg>
  );
}
