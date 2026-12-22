import { lazy } from "react";
import { validateRegistry } from "../core/registry";
import type { ModuleManifest } from "../core/registry";
import { LibraryInspector, RunInspector } from "./inspectors";

const RunOverview = lazy(async () => ({ default: (await import("./views")).RunOverview }));
const RunReports = lazy(async () => ({ default: (await import("./views")).RunReports }));
const LibraryView = lazy(async () => ({ default: (await import("./views")).LibraryView }));
const SettingsView = lazy(async () => ({ default: (await import("./views")).SettingsView }));
const FlightView = lazy(async () => ({ default: (await import("./views")).FlightView }));

const modules: readonly ModuleManifest[] = [
  {
    id: "run-center",
    title: "运行中心",
    description: "查看运行状态、待确认事项和证据档案。",
    scope: "run",
    order: 10,
    requires: ["run:read"],
    views: [
      { id: "overview", title: "运行总览", description: "当前运行和最近活动。", component: RunOverview },
      { id: "reports", title: "报告档案", description: "可回看的运行记录。", component: RunReports },
    ],
    nav: { viewId: "overview", group: "run", label: "运行总览" },
    inspector: {
      id: "run-inspector",
      title: "运行检查器",
      component: RunInspector,
    },
    commands: [
      {
        id: "new-run",
        title: "新建运行草稿",
        description: "创建一个演示运行，并发送成功通知。",
        keywords: ["创建", "新建", "run", "new"],
        run: (context) => context.notify({ tone: "success", title: "运行草稿已创建", message: "演示运行 RUN-025 已进入准备队列，没有写入真实数据。" }),
      },
      {
        id: "open-reports",
        title: "打开报告档案",
        description: "通过宿主导航上下文切换到运行中心的报告视图。",
        keywords: ["报告", "档案", "reports", "history"],
        run: (context) => {
          context.navigate({ moduleId: "run-center", viewId: "reports" });
          context.notify({ tone: "info", title: "已打开报告档案", message: "命令使用宿主导航完成视图切换。" });
        },
      },
    ],
  },
  {
    id: "component-library",
    title: "组件库",
    description: "共享界面能力、贡献点与设计约束。",
    scope: "app",
    order: 20,
    requires: ["library:read"],
    views: [{ id: "catalog", title: "界面能力目录", description: "应用壳使用的共享组件。", component: LibraryView }],
    nav: { viewId: "catalog", group: "library", label: "界面能力目录" },
    inspector: {
      id: "library-inspector",
      title: "组件边界",
      component: LibraryInspector,
    },
    commands: [
      {
        id: "announce-library",
        title: "检查组件就绪状态",
        description: "通过通知上下文返回共享组件的状态摘要。",
        keywords: ["组件", "设计", "ui", "check"],
        run: (context) => context.notify({ tone: "info", title: "七类共享组件已就绪", message: "按钮、徽标、提示、空状态、列表、分区与图标按钮均可用。" }),
      },
    ],
  },
  {
    id: "workspace-settings",
    title: "工作台偏好",
    description: "查看外观、上下文与能力标记的当前状态。",
    scope: "app",
    order: 30,
    requires: ["settings:read"],
    views: [{ id: "preferences", title: "偏好与能力", description: "宿主控制的外观和能力切换。", component: SettingsView }],
    nav: { viewId: "preferences", group: "settings", label: "偏好与能力" },
    commands: [
      {
        id: "explain-prefs",
        title: "说明能力如何生效",
        description: "读取当前能力上下文并返回一条通知。",
        keywords: ["能力", "权限", "capability", "context"],
        run: (context) => context.notify({ tone: "info", title: "当前能力上下文", message: context.capabilities.active.length > 0 ? `已激活：${context.capabilities.active.join("、")}` : "当前没有激活的能力标记。" }),
      },
    ],
  },
  {
    id: "flight-lab",
    title: "实验工作台",
    description: "由 beta:shell 能力控制，用于验证模块的启用与禁用。",
    scope: "app",
    order: 40,
    requires: ["beta:shell"],
    views: [{ id: "workbench", title: "实验工作台", description: "仅在 beta:shell 激活时加载。", component: FlightView }],
    nav: { viewId: "workbench", group: "library", label: "实验工作台" },
    commands: [
      {
        id: "flight-ping",
        title: "发送实验回执",
        description: "从 beta:shell 作用域的模块发送警告级别通知。",
        keywords: ["实验", "beta", "flight", "ping"],
        run: (context) => context.notify({ tone: "warning", title: "实验工作台在线", message: "这是一个由能力上下文启用、可随时关闭的演示模块。" }),
      },
    ],
  },
];

const result = validateRegistry({
  modules,
  capabilities: ["run:read", "library:read", "settings:read", "beta:shell"],
});
if (!result.ok) throw new Error(result.errors.map((issue) => `${issue.path}: ${issue.message}`).join("\n"));

/** Development-only fixture registry. Production aggregation lives in `modules/index.ts`. */
export const previewRegistry = result.registry;
