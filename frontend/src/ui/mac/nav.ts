import type { IconName } from "./icons";

export type NavName =
  | "group" | "runs" | "plans" | "providers" | "agents" | "nodeTypes" | "analytics" | "storage";
export type NavItem = {
  name: NavName;
  /** Real router path — the shell never invents routes. */
  to: string;
  label: string;
  en: string;
  icon: IconName;
};

export type NavGroup = {
  title: string;
  items: NavItem[];
};

/** 侧栏分组照 macOS 应用的常规做法：上面是工作区，下面是配置。
 *
 * 2026-11-29「编排运行一体化」：工作台下线独立的「运行」入口 —— 运行是编排的叠加层，
 * 入口收在编排页里（/plans/:id?run=<runId>）。/runs 深链仍可用，只是不再占导航位。
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    title: "工作台",
    items: [
      { name: "group", to: "/group", label: "组会", en: "GROUP MEETINGS", icon: "meetings" },
      { name: "agents", to: "/templates", label: "角色", en: "AGENTS", icon: "agents" },
      { name: "plans", to: "/plans", label: "编排", en: "PLANS", icon: "plans" },
      { name: "analytics", to: "/analytics", label: "统计", en: "ANALYTICS", icon: "chart" },
    ],
  },
  {
    title: "配置",
    items: [
      { name: "providers", to: "/providers", label: "供应商", en: "PROVIDERS", icon: "providers" },
      { name: "nodeTypes", to: "/node-types", label: "节点类型", en: "NODE TYPES", icon: "layers" },
      { name: "storage", to: "/settings", label: "存储目录", en: "STORAGE", icon: "file" },
    ],
  },
];

export const NAV: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

/** Longest matching path wins, so /runs/abc still highlights 运行. */
export function activeNav(pathname: string): NavName | null {
  let best: NavItem | null = null;
  for (const item of NAV) {
    if (pathname === item.to || pathname.startsWith(`${item.to}/`)) {
      if (!best || item.to.length > best.to.length) best = item;
    }
  }
  return best?.name ?? null;
}
