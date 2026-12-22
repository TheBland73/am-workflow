import { lazy } from "react";
import type { ModuleManifest } from "../../core/registry";

/** Static, side-effect-free declaration for the Beta demonstration module. */
export const sampleBetaModule = {
  id: "sample-beta",
  title: "示例 Beta",
  description: "第二份无业务样张，用来观察独立状态、导航切换和通知。",
  scope: "app",
  order: 200,
  requires: [],
  views: [
    {
      id: "sample-beta.home",
      title: "Beta 工作台",
      description: "带 A/B 本地提示的示例视图。",
      component: lazy(() => import("./BetaView")),
    },
  ],
  nav: { viewId: "sample-beta.home", group: "library", label: "示例 Beta" },
  commands: [
    {
      id: "sample-beta.mark",
      title: "示例 Beta：记下验收标记",
      description: "执行后显示一条来自 Beta 样张的本地通知。",
      keywords: ["示例", "Beta", "验收", "sample"],
      run(context) {
        context.notify({
          tone: "success",
          title: "示例 Beta 已记下验收标记",
          message: "这是本地演示标记，没有写入文件或发起请求。",
        });
      },
    },
  ],
} satisfies ModuleManifest;
