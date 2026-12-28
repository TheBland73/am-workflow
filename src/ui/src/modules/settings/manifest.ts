import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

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
    {
      id: "roles",
      title: "角色",
      description: "8 个固定角色与对应配置文件。",
      component: lazy(() => import("./RolesView")),
    },
  ],
  nav: { viewId: "preferences", group: "settings", label: "设置与诊断" },
  navs: [
    {
      viewId: "roles",
      group: "settings",
      label: "角色",
      icon: createElement(Glyph, { name: "roles" }),
    },
  ],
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
