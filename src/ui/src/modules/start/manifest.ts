import { lazy } from "react";
import type { ModuleManifest } from "../../core/registry";

/** First-run wizard: preflight, explicit confirmation, and truthful start status. */
export const startModule = {
  id: "app-start",
  title: "新建运行",
  description: "检查项目与运行环境，确认想法后启动一次新运行，或继续尚未完成的运行。",
  scope: "app",
  order: 10,
  requires: [],
  views: [
    {
      id: "new",
      title: "新建运行",
      description: "从项目检查到运行确认的启动向导。",
      component: lazy(() => import("./StartView")),
    },
  ],
  commands: [
    {
      id: "app-start.open",
      title: "新建运行：打开启动向导",
      description: "检查项目并开始一次新运行，或继续可继续的运行。",
      keywords: ["开始", "新建", "运行", "启动", "向导", "start", "new"],
      run(context) {
        context.navigate({ moduleId: "app-start", viewId: "new" });
      },
    },
  ],
} satisfies ModuleManifest;
