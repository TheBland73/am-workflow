import { lazy } from "react";
import type { ModuleManifest } from "../../core/registry";

/** Built-in settings and diagnostics surface, enabled by the host capability registry. */
export const settingsModule = {
  id: "app-settings",
  title: "设置与诊断",
  description: "本机外观偏好、真实环境检查与脱敏诊断导出。",
  scope: "app",
  order: 15,
  requires: ["settings:read"],
  views: [
    {
      id: "preferences",
      title: "设置与诊断",
      description: "外观与交互、环境检查，以及关于与诊断。",
      component: lazy(() => import("./SettingsView")),
    },
  ],
  nav: { viewId: "preferences", group: "settings", label: "设置与诊断" },
  commands: [
    {
      id: "app-settings.open",
      title: "设置：打开设置与诊断",
      description: "切换到设置与诊断视图。",
      keywords: ["设置", "偏好", "外观", "环境", "诊断", "settings"],
      run(context) {
        context.navigate({ moduleId: "app-settings", viewId: "preferences" });
      },
    },
  ],
} satisfies ModuleManifest;
