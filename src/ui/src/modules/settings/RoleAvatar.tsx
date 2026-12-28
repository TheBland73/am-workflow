import type { ReactNode } from "react";
import type { RoleCode } from "../../../shared/roles-contract";

const W = 1.7;

const ART: Record<RoleCode, ReactNode> = {
  pm: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <path d="M43 6h11a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4h-6l-4 3v-3h-1a4 4 0 0 1-4-4v-7a4 4 0 0 1 4-4Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth="1.4" />
      <path d="M46 13.5h1M51 13.5h1M56 13.5h1" stroke="var(--role-avatar-accent)" strokeWidth="2.5" strokeLinecap="round" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="28" rx="12" ry="15" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M20 29c-1-10 3-17 12-17 9 0 14 6 13 16-3-3-6-6-10-8-3 4-9 7-15 9Z" fill="var(--role-avatar-ink)" />
      <path d="M26 29.5h.1M38 29.5h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M28.5 35c2.2 2.4 4.8 2.4 7 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <path d="m26 48 6 6 6-6" fill="none" stroke="var(--role-avatar-paper)" strokeWidth={W} strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  architect: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <path d="M5 4h12v12H5ZM5 10h12M11 4v12" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="1.2" opacity=".8" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="29" rx="12" ry="15" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M19 28c-1-11 5-17 13-17 9 0 14 6 13 17-4-1-8-3-11-7-4 4-9 6-15 7Z" fill="var(--role-avatar-ink)" />
      <g fill="none" stroke="var(--role-avatar-ink)" strokeWidth="1.8">
        <rect x="20" y="27" width="10" height="7" rx="2" />
        <rect x="34" y="27" width="10" height="7" rx="2" />
        <path d="M30 30h4M17 29l3 1M47 29l-3 1" />
      </g>
      <path d="M26 30h.1M38 30h.1" stroke="var(--role-avatar-ink)" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M28.5 37c2.3 1.7 4.7 1.7 7 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <path d="m32 48 3 4-3 9-3-9Z" fill="var(--role-avatar-bg)" stroke="var(--role-avatar-paper)" strokeWidth="1.2" />
    </>
  ),
  planner: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <rect x="45" y="5" width="13" height="16" rx="1.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth="1.3" />
      <path d="m48 11 1.5 1.5L52 10M48 17h6M54 4h-3" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="29" rx="12" ry="15" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <circle cx="21" cy="13" r="6" fill="var(--role-avatar-ink)" />
      <path d="M19 29c-1-9 4-15 13-15s14 6 13 15c-5-2-9-5-12-8-4 4-9 6-14 8Z" fill="var(--role-avatar-ink)" />
      <path d="M26 29.5h.1M38 29.5h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M29 35c2 2 4 2 6 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <circle cx="20" cy="37" r="1.8" fill="var(--role-avatar-accent)" />
      <path d="M24 48h16M27 52h10" stroke="var(--role-avatar-paper)" strokeWidth="1.8" strokeLinecap="round" />
    </>
  ),
  coder: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <path d="m48 7-4 5 4 5M54 7l4 5-4 5M52 6l-3 12" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="28" rx="12" ry="15" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M20 28c0-9 5-15 13-15s13 6 13 15c-3-4-6-7-9-9-3 3-8 3-12 1-1 3-3 5-5 8Z" fill="var(--role-avatar-ink)" />
      <path d="M18 29c0-12 7-18 14-18s14 6 14 18" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="3" strokeLinecap="round" />
      <rect x="14" y="25" width="7" height="12" rx="3" fill="var(--role-avatar-ink)" />
      <rect x="43" y="25" width="7" height="12" rx="3" fill="var(--role-avatar-ink)" />
      <path d="M47 37c0 6-3 8-8 8" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="2" strokeLinecap="round" />
      <circle cx="38" cy="45" r="2.5" fill="var(--role-avatar-accent)" />
      <path d="M26 29h.1M37 29h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M28.5 35c2 1.7 4.5 1.7 6.5 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <path d="M24 49h16" stroke="var(--role-avatar-paper)" strokeWidth="1.8" strokeLinecap="round" strokeDasharray="3 3" />
    </>
  ),
  tester: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <circle cx="9" cy="10" r="4.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-accent)" strokeWidth="1.8" />
      <path d="m12.5 13.5 5 5" stroke="var(--role-avatar-accent)" strokeWidth="2.2" strokeLinecap="round" />
      <path d="M42 21c9-3 12 4 10 13-1 5-4 8-7 11 0-8-2-14-6-18Z" fill="var(--role-avatar-ink)" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="28" rx="12" ry="15" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M19 29c-1-10 5-16 13-16 8 0 13 5 13 14-4-2-7-5-9-8-4 5-10 8-17 10Z" fill="var(--role-avatar-ink)" />
      <circle cx="43" cy="22" r="2" fill="var(--role-avatar-accent)" />
      <path d="M26 29.5h.1M38 29.5h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M27.5 34.5c3 3 6.5 3 9 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <path d="m27 49 5 5 6-9" fill="none" stroke="var(--role-avatar-paper)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  reviewer: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <path d="m45 17 9-12 4 3-9 12-5 1Z" fill="var(--role-avatar-accent)" stroke="var(--role-avatar-ink)" strokeWidth="1.2" strokeLinejoin="round" />
      <path d="m45 17 9-12" stroke="var(--role-avatar-paper)" strokeWidth="1" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M19 28c-1-11 4-17 13-17s15 7 14 19l1 12c-3 2-6 2-9 1H26c-4 1-7 1-9-1l1-12Z" fill="var(--role-avatar-ink)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="29" rx="11.5" ry="14.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M20 27c1-10 6-15 12-15s12 5 12 15c-4-2-7-5-9-8-4 3-9 5-15 7Z" fill="var(--role-avatar-ink)" />
      <path d="M26 30h.1M38 30h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M28 36c2.5 1.2 5 1.2 7.5 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <path d="M25 49h5l2 4 2-4h5" fill="none" stroke="var(--role-avatar-paper)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  fixer: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <path d="M4 15 12 7l2 2-8 8ZM10 3a5 5 0 0 1 6 7l-3 3-3-3 3-3a3 3 0 0 0-3-4Z" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <path d="M24 49 27 64M40 49l-3 15" stroke="var(--role-avatar-ink)" strokeWidth="2" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="30" rx="11.5" ry="14" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M18 27c0-11 5-18 14-18s14 7 14 18Z" fill="var(--role-avatar-accent)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <path d="M16 28c10 3 22 3 32 0v4H16Z" fill="var(--role-avatar-accent)" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinejoin="round" />
      <path d="M32 10v9M27 14h10" stroke="var(--role-avatar-paper)" strokeWidth="2" strokeLinecap="round" />
      <path d="M26 31h.1M38 31h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M28.5 37c2.2 1.8 4.8 1.8 7 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <rect x="28" y="50" width="8" height="6" rx="1.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-accent)" strokeWidth="1.3" />
    </>
  ),
  evaluator: (
    <>
      <rect width="64" height="64" fill="var(--role-avatar-bg)" />
      <rect x="46" y="5" width="12" height="15" rx="1.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-accent)" strokeWidth="1.5" />
      <path d="M49 8h6M49 15l1.7 1.7 3-3.5" fill="none" stroke="var(--role-avatar-accent)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M9 64c1.8-10.3 8.4-16.3 18.2-18.2h9.6C46.6 47.7 53.2 53.7 55 64Z" fill="var(--role-avatar-accent)" />
      <circle cx="21" cy="20" r="8" fill="var(--role-avatar-ink)" />
      <circle cx="30" cy="13" r="9" fill="var(--role-avatar-ink)" />
      <circle cx="41" cy="18" r="8" fill="var(--role-avatar-ink)" />
      <circle cx="18" cy="31" r="6" fill="var(--role-avatar-ink)" />
      <circle cx="45" cy="31" r="6" fill="var(--role-avatar-ink)" />
      <path d="M27 39h10v10c-2.3 2.7-7.7 2.7-10 0Z" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <ellipse cx="32" cy="29" rx="11.5" ry="14.5" fill="var(--role-avatar-paper)" stroke="var(--role-avatar-ink)" strokeWidth={W} />
      <circle cx="23" cy="22" r="4.5" fill="var(--role-avatar-ink)" />
      <circle cx="32" cy="19" r="5" fill="var(--role-avatar-ink)" />
      <circle cx="41" cy="22" r="4.5" fill="var(--role-avatar-ink)" />
      <path d="M26 30h.1M38 30h.1" stroke="var(--role-avatar-ink)" strokeWidth="2.3" strokeLinecap="round" />
      <path d="M28 36c2.5 2 5.5 2 8 0" fill="none" stroke="var(--role-avatar-ink)" strokeWidth={W} strokeLinecap="round" />
      <circle cx="19" cy="37" r="1.8" fill="var(--role-avatar-accent)" />
      <path d="m27 50 4 4 7-8" fill="none" stroke="var(--role-avatar-paper)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
};

export function RoleAvatar({ code, size = "md" }: { code: RoleCode; size?: "sm" | "md" | "lg" }) {
  return (
    <span className={`se-role-avatar se-role-avatar--${size}`} data-role={code} aria-hidden="true">
      <svg viewBox="0 0 64 64" fill="none" focusable="false" strokeLinecap="round" strokeLinejoin="round">
        {ART[code]}
      </svg>
    </span>
  );
}
