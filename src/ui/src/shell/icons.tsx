import type { ReactNode } from "react";

export type GlyphName =
  | "bell"
  | "chevronLeft"
  | "chevronRight"
  | "command"
  | "evaluation"
  | "evidence"
  | "flow"
  | "inspector"
  | "layers"
  | "overview"
  | "pending"
  | "play"
  | "roles"
  | "search"
  | "settings"
  | "sliders"
  | "spark"
  | "x";

const GLYPHS: Record<GlyphName, ReactNode> = {
  bell: <><path d="M6 9a6 6 0 0 1 12 0c0 6 2.5 6 2.5 7.5H3.5C3.5 15 6 15 6 9Z" /><path d="M10 20h4" /></>,
  chevronLeft: <path d="m14.5 5-7 7 7 7" />,
  chevronRight: <path d="m9.5 5 7 7-7 7" />,
  command: <><path d="M9 6H6.5a2.5 2.5 0 1 1 2.5-2.5V18a2.5 2.5 0 1 1-2.5-2.5H18a2.5 2.5 0 1 1-2.5 2.5V6a2.5 2.5 0 1 1 2.5-2.5" /></>,
  // A reviewed folder: the dossier has been checked, not just stored.
  evaluation: <><path d="M3 17V6.5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.5.7l1.1 1.3H19a2 2 0 0 1 2 2V17a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17Z" /><path d="m8.5 13.4 2.4 2.4 4.6-5.1" /></>,
  // A sheet with a folded corner and legible lines: an exhibit filed as evidence.
  evidence: <><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" /><path d="M14 3v4a1 1 0 0 0 1 1h4M8.5 12h7M8.5 16h7" /></>,
  // One step fanning into two successors: execution structure rather than a list.
  flow: <><rect x="8.5" y="3" width="7" height="5" rx="1.6" /><rect x="3" y="16" width="7" height="5" rx="1.6" /><rect x="14" y="16" width="7" height="5" rx="1.6" /><path d="M12 8v4M6.5 16v-2.5A1.5 1.5 0 0 1 8 12h8a1.5 1.5 0 0 1 1.5 1.5V16" /></>,
  inspector: <><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M15 4v16M6.5 9h5M6.5 13h3" /></>,
  layers: <><path d="m12 3 9 5-9 5-9-5 9-5Z" /><path d="m3 12 9 5 9-5" /><path d="m3 16 9 5 9-5" /></>,
  // Four panes: the whole run at a glance.
  overview: <><rect x="3" y="3" width="7.5" height="7.5" rx="1.8" /><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.8" /><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.8" /><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.8" /></>,
  // An inbox tray: items waiting for a person to pick them up.
  pending: <><path d="M4 13.5 6 5.8A2 2 0 0 1 7.9 4.3h8.2a2 2 0 0 1 1.9 1.5L20 13.5v4a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5v-4Z" /><path d="M4 13.5h4.3l1.5 2.5h4.4l1.5-2.5H20" /></>,
  play: <><circle cx="12" cy="12" r="9" /><path d="m10 8 6 4-6 4Z" /></>,
  roles: <><path d="M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM2.5 19c.4-3 2.3-4.8 5.5-4.8s5.1 1.8 5.5 4.8" /><path d="M15 6.2a2.8 2.8 0 0 1 0 5.6M17 14.5c2.5.4 4 2 4.4 4.5" /></>,
  search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4.5 4.5" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2.1 2.1M16.9 16.9 19 19M19 5l-2.1 2.1M7.1 16.9 5 19" /></>,
  sliders: <><path d="M4 7h8M16 7h4M4 17h3M11 17h9" /><circle cx="14" cy="7" r="2" /><circle cx="9" cy="17" r="2" /></>,
  spark: <><path d="m12 3 1.5 4.5L18 9l-4.5 1.5L12 15l-1.5-4.5L6 9l4.5-1.5L12 3Z" /><path d="m19 15 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z" /></>,
  x: <path d="m6 6 12 12M18 6 6 18" />,
};

export function Glyph({ name, size = 18 }: { name: GlyphName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false" data-glyph={name}>
      {GLYPHS[name]}
    </svg>
  );
}
