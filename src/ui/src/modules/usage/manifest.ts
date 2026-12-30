import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/** Read-only usage/cost panel mounted inside every run workbench (#157). */
export const usageModule = {
  id: "usage",
  title: "用量与成本",
  description: "只读查看 tool / token / 成本旁路账本；不参与调度、判定或运行状态。",
  scope: "run",
  order: 40,
  requires: ["run:read"],
  views: [
    {
      id: "usage.cost",
      title: "用量与成本",
      description: "汇总 token、成本、请求数、工具调用与降级记录。",
      component: lazy(() => import("./UsageView")),
    },
  ],
  nav: { viewId: "usage.cost", group: "run", label: "用量与成本", icon: createElement(Glyph, { name: "layers" }) },
} satisfies ModuleManifest;
