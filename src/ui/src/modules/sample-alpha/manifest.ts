import { lazy } from "react";
import type { ModuleManifest } from "../../core/registry";

/** Static, side-effect-free declaration for the Alpha demonstration module. */
export const sampleAlphaModule = {
  id: "sample-alpha",
  title: "示例 Alpha",
  description: "第一份无业务样张，用来观察计数、上下文和懒加载视图。",
  scope: "app",
  order: 100,
  requires: [],
  views: [
    {
      id: "sample-alpha.home",
      title: "Alpha 工作台",
      description: "带本地计数器的示例视图。",
      component: lazy(() => import("./AlphaView")),
    },
  ],
  nav: { viewId: "sample-alpha.home", group: "library", label: "示例 Alpha" },
  commands: [
    {
      id: "sample-alpha.ready",
      title: "示例 Alpha：发送就绪提示",
      description: "执行后显示一条来自 Alpha 样张的本地通知。",
      keywords: ["示例", "Alpha", "就绪", "sample"],
      run(context) {
        context.notify({
          tone: "info",
          title: "示例 Alpha 已就绪",
          message: "这条通知来自模块清单，当前视图保持不变。",
        });
      },
    },
  ],
} satisfies ModuleManifest;
