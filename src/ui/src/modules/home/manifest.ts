import { lazy } from "react";
import type { ModuleManifest } from "../../core/registry";

/** Workbench home: run records, environment freshness, and supervisor recovery notices. */
export const homeModule = {
  id: "app-home",
  title: "首页",
  description: "汇总运行记录、环境状态与后台任务提醒，并提供查看详情、重新检查和恢复操作的入口。",
  scope: "app",
  order: 5,
  /**
   * The home page is the application's always-available landing entry, so it
   * carries no feature gate of its own. The run/environment/supervisor APIs it
   * calls remain the authority for what data the host exposes.
   */
  requires: [],
  views: [
    {
      id: "home",
      title: "首页",
      description: "本机运行记录、环境是否新鲜、以及需要你决定的后台任务提醒。",
      component: lazy(() => import("./HomeView")),
    },
  ],
  nav: { viewId: "home", group: "library", label: "首页" },
  commands: [
    {
      id: "app-home.open",
      title: "首页：打开工作台首页",
      description: "查看运行记录、环境状态与后台任务提醒。",
      keywords: ["首页", "主页", "运行记录", "环境", "home", "dashboard"],
      run(context) {
        context.navigate({ moduleId: "app-home", viewId: "home" });
      },
    },
  ],
} satisfies ModuleManifest;
