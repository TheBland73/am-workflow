import type { ComponentType } from "react";

import type { PanelKey } from "../../ui/mac/nav";
import AnalyticsPanel from "./AnalyticsPanel";
import GroupCreatePanel from "./GroupCreatePanel";
import GroupListPanel from "./GroupListPanel";
import GroupPanel from "./GroupPanel";
import { NodeTypesPanel } from "./NodeTypesPanel";
import PlansPanel from "./PlansPanel";
import ProvidersPanel from "./ProvidersPanel";
import RolesPanel from "./RolesPanel";
import RunsPanel from "./RunsPanel";
import { StoragePanel } from "./StoragePanel";

/** 面板清单：一块面板＝一份原来顶层页面的全部能力，只是不再占一段地址。
 *
 * P3-3 前端收敛（2026-12）：`frontend/src/pages/` 顶层只剩画布（PlanPage）与检查器（RunPage），
 * 其余能力搬到这里，由 PanelHost 挂在画布的 `?panel=` 上。
 * 面板自己需要子对象（组会 run_id）就调 `usePanelRoute().id`。
 */
export type PanelEntry = {
  label: string;
  en: string;
  Component: ComponentType;
};

export const PANELS: Record<PanelKey, PanelEntry> = {
  plans: { label: "编排列表", en: "PLANS", Component: PlansPanel },
  runs: { label: "运行记录", en: "RUNS", Component: RunsPanel },
  groups: { label: "组会列表", en: "GROUP MEETINGS", Component: GroupListPanel },
  group: { label: "组会", en: "GROUP", Component: GroupPanel },
  "group-new": { label: "新建组会", en: "NEW GROUP", Component: GroupCreatePanel },
  roles: { label: "角色", en: "AGENTS", Component: RolesPanel },
  providers: { label: "供应商", en: "PROVIDERS", Component: ProvidersPanel },
  "node-types": { label: "节点类型", en: "NODE TYPES", Component: NodeTypesPanel },
  analytics: { label: "数据统计", en: "ANALYTICS", Component: AnalyticsPanel },
  storage: { label: "存储目录", en: "STORAGE", Component: StoragePanel },
};

/** 面板标题：带子对象的面板把编号缀在标题后面，一眼看得出在看哪一条。 */
export function panelTitle(key: PanelKey, id: string | null): string {
  const entry = PANELS[key];
  return id ? `${entry.label} · ${id}` : entry.label;
}
