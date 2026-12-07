import type { IconName } from "./icons";

/** 收敛后的产品面：真路由只有「画布」(`/`、`/plans/:id`) 与「检查器」(`/runs/:id`)，
 * 其余能力都是画布上的**面板**——挂在 `?panel=` 上，不各自占一段地址。
 *
 * P3-3 前端收敛（2026-12）：13 个顶层页面收成 2 个，侧栏改成面板启动器；
 * 关掉面板地址就回到画布，深链仍然可用（旧的 `/providers` 之类会一次性折成 `/?panel=providers`）。
 */
export type PanelKey =
  | "groups"
  | "group"
  | "group-new"
  | "plans"
  | "runs"
  | "providers"
  | "roles"
  | "node-types"
  | "analytics"
  | "storage";

export const PANEL_KEYS: readonly PanelKey[] = [
  "groups",
  "group",
  "group-new",
  "plans",
  "runs",
  "providers",
  "roles",
  "node-types",
  "analytics",
  "storage",
];

export type NavItem = {
  name: PanelKey;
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
 * 2026-11-29「编排运行一体化」：工作台下线独立的「运行」入口 —— 运行是编排的叠加层。
 * 2026-12 P3-3：所有入口都只是打开画布上的一块面板，不再是页面跳转。
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    title: "工作台",
    items: [
      { name: "groups", label: "组会", en: "GROUP MEETINGS", icon: "meetings" },
      { name: "roles", label: "角色", en: "AGENTS", icon: "agents" },
      { name: "plans", label: "编排", en: "PLANS", icon: "plans" },
      { name: "analytics", label: "统计", en: "ANALYTICS", icon: "chart" },
    ],
  },
  {
    title: "配置",
    items: [
      { name: "providers", label: "供应商", en: "PROVIDERS", icon: "providers" },
      { name: "node-types", label: "节点类型", en: "NODE TYPES", icon: "layers" },
      { name: "storage", label: "存储目录", en: "STORAGE", icon: "file" },
    ],
  },
];

export const NAV: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

/** 画布上开着哪块面板就高亮哪块；没开面板时按地址落到画布（编排）或检查器（运行）。
 *
 * 组会的列表、详情、新建是同一块能力的三层，侧栏只给「组会」一个高亮位。
 */
export function activePanel(pathname: string, panel: PanelKey | null): PanelKey | null {
  if (panel === "group" || panel === "group-new") return "groups";
  if (panel) return panel;
  if (pathname === "/" || pathname.startsWith("/plans")) return "plans";
  if (pathname.startsWith("/runs")) return "runs";
  return null;
}
