import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/** Human intervention center. Read projections come from RunStore; writes use the control queue only. */
export const interventionsModule = {
  id: "interventions",
  title: "待处理",
  description: "从当前权威状态定位等待人工的任务、评价与运行控制，生成带后果说明的受控命令草稿。",
  scope: "run",
  order: 5,
  requires: ["run:read", "run:control"],
  views: [
    {
      id: "interventions.center",
      title: "待处理与操作",
      description: "查看待处理上下文、审阅后果并提交受控命令。",
      component: lazy(() => import("./InterventionsView")),
    },
  ],
  nav: { viewId: "interventions.center", group: "run", label: "待处理", icon: createElement(Glyph, { name: "pending" }) },
} satisfies ModuleManifest;
