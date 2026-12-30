import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/** Run-scoped flow inspection: graph, structured tree, and read-only inspector. */
export const flowModule = {
  id: "flow",
  title: "流程",
  description: "以运行图与结构化树检查任务项、票、尝试和证据入口；布局调整仅保存本运行的展示坐标。",
  scope: "run",
  order: 10,
  requires: ["run:read"],
  views: [
    {
      id: "flow.flow",
      title: "流程",
      description: "运行图、结构化树与只读检查器。",
      component: lazy(() => import("./FlowView")),
    },
  ],
  nav: { viewId: "flow.flow", group: "run", label: "流程", icon: createElement(Glyph, { name: "flow" }) },
} satisfies ModuleManifest;
