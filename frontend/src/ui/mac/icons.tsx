import type { ReactNode } from "react";

export type IconName =
  | "runs" | "meetings" | "plans" | "providers" | "agents"
  | "search" | "plus" | "close" | "refresh" | "open" | "chevron"
  | "back" | "right" | "down" | "play" | "stop" | "clock" | "alert"
  | "check" | "checkCircle" | "circle" | "copy" | "download" | "filter" | "more" | "terminal"
  | "file" | "branch" | "gear" | "bolt" | "eye" | "trash" | "layers" | "chart" | "send";

/* 24-unit grid, 1.5 stroke, no fills — reads correctly from 12px to 24px. */
const PATHS: Record<IconName, ReactNode> = {
  runs: <><circle cx="12" cy="12" r="9" /><path d="M10 8.3 16 12l-6 3.7z" /></>,
  meetings: <path d="M4.5 5h15v11H9.5l-5 4z" />,
  plans: <><path d="M12 4 4 8l8 4 8-4z" /><path d="m4 13 8 4 8-4" /></>,
  providers: <><rect x="3" y="4" width="18" height="7" rx="2" /><rect x="3" y="13" width="18" height="7" rx="2" /><path d="M7 7.5h.01M7 16.5h.01" /></>,
  agents: <><circle cx="9" cy="8" r="3.2" /><path d="M3 20c0-3.3 2.7-5.2 6-5.2s6 1.9 6 5.2" /><path d="M16.5 5.4a3.1 3.1 0 0 1 0 5.6" /></>,
  search: <><circle cx="11" cy="11" r="6" /><path d="m20 20-3.7-3.7" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  close: <path d="m6.5 6.5 11 11M17.5 6.5l-11 11" />,
  refresh: <><path d="M20 12a8 8 0 1 1-2.7-6" /><path d="M20 4v5h-5" /></>,
  open: <><path d="M7.5 16.5 16.5 7.5" /><path d="M9.5 7.5h7v7" /></>,
  chevron: <path d="m6.5 9.5 5.5 5.5 5.5-5.5" />,
  back: <path d="M14.5 6 8.5 12l6 6" />,
  right: <path d="m9.5 6 6 6-6 6" />,
  down: <path d="M12 5v13M6.5 12.5 12 18l5.5-5.5" />,
  play: <path d="M8 5v14l11-7z" />,
  stop: <rect x="7" y="7" width="10" height="10" rx="1.6" />,
  clock: <><circle cx="12" cy="12" r="8" /><path d="M12 7.5V12l3.2 2" /></>,
  alert: <><path d="M12 4.2 3.2 20h17.6z" /><path d="M12 10v4.2M12 17h.01" /></>,
  check: <path d="m5 12.8 4.6 4.6L19 6.6" />,
  circle: <circle cx="12" cy="12" r="8" />,
  /* 通过/完成语义：闭环 1.5 + 内部大勾 2.2（勾不碰环）。 */
  checkCircle: (
    <>
      <circle cx="12" cy="12" r="8.8" />
      <path d="m7.6 12.5 2.9 2.9 5.9-6.2" strokeWidth={2.2} />
    </>
  ),
  copy: <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M15 5.5H6.5a2 2 0 0 0-2 2V16" /></>,
  download: <><path d="M12 4v10.5" /><path d="m7.5 10 4.5 4.5 4.5-4.5" /><path d="M5 19.5h14" /></>,
  filter: <path d="M4 6.5h16M7 12h10M10 17.5h4" />,
  more: <><circle cx="6" cy="12" r="1.1" /><circle cx="12" cy="12" r="1.1" /><circle cx="18" cy="12" r="1.1" /></>,
  terminal: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="m7 9.5 3 3-3 3M13 15.5h4" /></>,
  /* 纸飞机：会话发送。机头一点 + 折线，12px 下仍能认出方向。 */
  send: <><path d="M20.5 3.6 3.8 10.6l6.5 2.4 2.4 6.5z" /><path d="m20.5 3.6-10.2 9.4" /></>,
  file: <><path d="M14 4H7.5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V8.5z" /><path d="M14 4v4.5h4.5" /></>,
  branch: <><circle cx="7" cy="6" r="2.1" /><circle cx="7" cy="18" r="2.1" /><circle cx="17" cy="12" r="2.1" /><path d="M7 8.1v7.8M9.1 6H13a4 4 0 0 1 4 4" /></>,
  gear: <><circle cx="12" cy="12" r="3" /><path d="M12 3.2v2.4M12 18.4v2.4M4.4 7.6l2.1 1.2M17.5 15.2l2.1 1.2M4.4 16.4l2.1-1.2M17.5 8.8l2.1-1.2" /></>,
  bolt: <path d="M13 3 5.5 14H11l-1 7 8-11h-5.5z" />,
  eye: <><path d="M2.8 12S6.4 6.6 12 6.6 21.2 12 21.2 12 17.6 17.4 12 17.4 2.8 12 2.8 12z" /><circle cx="12" cy="12" r="2.6" /></>,
  trash: <><path d="M4.5 7h15" /><path d="M9.5 7V4.8h5V7" /><path d="m6.5 7 1 12.2h9L17.5 7" /></>,
  layers: <><path d="m12 3.5 8.5 4.6-8.5 4.6-8.5-4.6z" /><path d="m3.5 12.4 8.5 4.6 8.5-4.6" /><path d="m3.5 16.6 8.5 4.6 8.5-4.6" /></>,
  chart: <><path d="M4 20V10" /><path d="M10 20V5" /><path d="M16 20v-6" /><path d="M13.5 20H2.5" /></>,
};

export function Icon({
  name,
  size = 14,
  className,
  strokeWidth = 1.5,
}: {
  name: IconName;
  size?: number;
  className?: string;
  /** 线宽：24 格坐标里 1.5 在 12px 下只有 0.75px，小尺寸段标要传 2.4 以上才立得住。 */
  strokeWidth?: number;
}) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}
