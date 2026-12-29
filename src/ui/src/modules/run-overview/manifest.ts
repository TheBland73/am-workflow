import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/**
 * Run-scoped workbench home. The host mounts this manifest under /runs/:runId;
 * sibling run modules join the same sub-navigation without shell imports.
 */
export const runOverviewModule = {
  id: "run-overview",
  title: "运行概览",
  description: "只读呈现运行头部、健康轨道、待办与最近事件。",
  scope: "run",
  order: 0,
  requires: ["run:read"],
  views: [
    {
      id: "run-overview.overview",
      title: "概览",
      description: "当前运行的健康与下一步定位。",
      component: lazy(() => import("./RunOverviewView")),
    },
  ],
  nav: { viewId: "run-overview.overview", group: "run", label: "概览", icon: createElement(Glyph, { name: "overview" }) },
} satisfies ModuleManifest;
