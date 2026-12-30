/**
 * #89 独立验收夹具（verify-author 所有，不属于实现）。
 *
 * 这里只 import 三个公开目录根部：core/registry、shell、modules。
 * 用真实 React lazy / createRoot / AppShell 在浏览器的生产构建里验证可观察行为。
 * 故障、延迟、通知与导航均由这个夹具提供；不读取 shell 内部状态。
 */
import React, { lazy, useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  NAVIGATION_GROUPS,
  createCapabilityContext,
  isModuleEnabled,
  listCommands,
  listNavigation,
  missingCapabilities,
  resolveView,
  validateRegistry,
} from "../../src/ui/src/core/registry";
import type {
  CapabilityContext,
  CapabilityId,
  CommandContribution,
  InspectorContribution,
  ModuleContext,
  ModuleManifest,
  ModuleRegistry,
  ModuleSurfaceProps,
  NavigationLocation,
  NavigationContribution,
  ViewContribution,
} from "../../src/ui/src/core/registry";
import { AppShell } from "../../src/ui/src/shell";
import type { NavigationContext } from "../../src/ui/src/shell";
import { builtInModules } from "../../src/ui/src/modules";

type AnyRecord = Record<string, any>;
const Q: AnyRecord = {
  ready: false,
  applyNavigation: true,
  hostLocation: { moduleId: "content", viewId: "studio" },
  activeCaps: ["verify:alpha"],
  navigateCalls: [],
  runs: {},
  commandContexts: [],
  surfaceContexts: [],
  loaders: {
    studio: 0,
    quick: 0,
    library: 0,
    locked: 0,
    settings: 0,
    renderfail: 0,
    loadfail: 0,
    inspectfail: 0,
  },
  renderAttempts: 0,
  inspectorAttempts: 0,
  renderFault: false,
  inspectorFault: false,
  fetchCalls: 0,
  slotClicks: { leading: 0, center: 0, trailing: 0 },
  builtIn: {
    isArray: Array.isArray(builtInModules),
    length: Array.isArray(builtInModules) ? builtInModules.length : -1,
    ids: Array.isArray(builtInModules) ? builtInModules.map((m: ModuleManifest) => m.id) : [],
  },
};
(window as any).__verify89 = Q;

function snapshot(context: ModuleContext): AnyRecord {
  return {
    location: { ...context.location },
    capabilities: [...context.capabilities.active],
    hasAlpha: context.capabilities.has("verify:alpha"),
    hasMissing: context.capabilities.has("verify:missing"),
  };
}

function recordSurface(surface: string, action: string, context: ModuleContext): void {
  Q.surfaceContexts.push({ surface, action, ...snapshot(context) });
}

function recordCommand(command: string, context: ModuleContext): void {
  Q.runs[command] = (Q.runs[command] ?? 0) + 1;
  Q.commandContexts.push({ command, ...snapshot(context) });
}

function ContextReadout({ surface, context }: { surface: string; context: ModuleContext }) {
  return (
    <dl data-verify-context={surface}>
      <dt>位置</dt>
      <dd data-verify-location={`${context.location.moduleId}/${context.location.viewId}`}>
        {context.location.moduleId}/{context.location.viewId}
      </dd>
      <dt>能力</dt>
      <dd data-verify-capabilities={context.capabilities.active.join(",")}>
        {context.capabilities.active.join(",") || "-"}
      </dd>
    </dl>
  );
}

function StudioView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="studio">
      <h1>创作工作台（独立验收夹具）</h1>
      <ContextReadout surface="studio-view" context={context} />
      <button
        type="button"
        data-verify-action="view-notify"
        onClick={() => {
          recordSurface("view", "notify", context);
          context.notify({ tone: "info", title: "来自视图的通知", message: "视图使用外部通知" });
        }}
      >
        视图通知
      </button>
      <button
        type="button"
        data-verify-action="view-navigate"
        onClick={() => {
          recordSurface("view", "navigate", context);
          context.navigate({ moduleId: "settings", viewId: "prefs" });
        }}
      >
        视图跳转
      </button>
    </section>
  );
}

function QuickView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="quick">
      <h1>快捷入口（独立验收夹具）</h1>
      <ContextReadout surface="quick-view" context={context} />
    </section>
  );
}

function LibraryHomeView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="library-home">
      <h1>素材首页（独立验收夹具）</h1>
      <ContextReadout surface="library-view" context={context} />
    </section>
  );
}

function LockedView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="locked">
      <h1>受限入口（能力开启后才加载）</h1>
      <ContextReadout surface="locked-view" context={context} />
    </section>
  );
}

function SettingsPrefsView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="settings-prefs">
      <h1>偏好设置（独立验收夹具）</h1>
      <ContextReadout surface="settings-view" context={context} />
    </section>
  );
}

function RenderFailView({ context }: ModuleSurfaceProps) {
  Q.renderAttempts += 1;
  // A latched fault stays active across React's possible concurrent re-renders.
  if (Q.renderFault === true) throw new Error("VERIFY89_RENDER_FAIL: synthetic view crash");
  return (
    <section data-verify-view="render-recovered">
      <h1>渲染故障在重试后恢复</h1>
      <ContextReadout surface="render-recovered" context={context} />
    </section>
  );
}

function InspectFailView({ context }: ModuleSurfaceProps) {
  return (
    <section data-verify-view="inspectfail-view">
      <h1>检查器故障时此视图保持可见</h1>
      <ContextReadout surface="inspectfail-view" context={context} />
    </section>
  );
}

function FlakyInspector({ context }: ModuleSurfaceProps) {
  Q.inspectorAttempts += 1;
  if (Q.inspectorFault === true) throw new Error("VERIFY89_INSPECTOR_FAIL: synthetic inspector crash");
  return (
    <div data-verify-inspector="inspect-fail-recovered">
      <strong>检查器在重试后恢复</strong>
      <ContextReadout surface="inspect-recovered" context={context} />
    </div>
  );
}

function StudioInspector({ context }: ModuleSurfaceProps) {
  return (
    <div data-verify-inspector="studio">
      <strong>内容检查器（独立验收夹具）</strong>
      <ContextReadout surface="studio-inspector" context={context} />
      <button
        type="button"
        data-verify-action="inspector-notify"
        onClick={() => {
          recordSurface("inspector", "notify", context);
          context.notify({ tone: "info", title: "来自检查器的通知", message: "检查器使用外部通知" });
        }}
      >
        检查器通知
      </button>
      <button
        type="button"
        data-verify-action="inspector-navigate"
        onClick={() => {
          recordSurface("inspector", "navigate", context);
          context.navigate({ moduleId: "settings", viewId: "prefs" });
        }}
      >
        检查器跳转
      </button>
    </div>
  );
}

let resolveLibraryView: ((value: { default: React.ComponentType<ModuleSurfaceProps> }) => void) | null = null;
const libraryPromise = new Promise<{ default: React.ComponentType<ModuleSurfaceProps> }>((resolve) => {
  resolveLibraryView = resolve;
});
Q.resolveLibrary = () => {
  resolveLibraryView?.({ default: LibraryHomeView });
};

const loaders = Q.loaders as Record<string, number>;
const StudioLazy = lazy(() => {
  loaders.studio += 1;
  return Promise.resolve({ default: StudioView });
});
const QuickLazy = lazy(() => {
  loaders.quick += 1;
  return Promise.resolve({ default: QuickView });
});
const LibraryLazy = lazy(() => {
  loaders.library += 1;
  return libraryPromise;
});
const LockedLazy = lazy(() => {
  loaders.locked += 1;
  return Promise.resolve({ default: LockedView });
});
const SettingsLazy = lazy(() => {
  loaders.settings += 1;
  return Promise.resolve({ default: SettingsPrefsView });
});
const RenderFailLazy = lazy(() => {
  loaders.renderfail += 1;
  return Promise.resolve({ default: RenderFailView });
});
const LoadFailLazy = lazy(() => {
  loaders.loadfail += 1;
  return Promise.reject(new Error("VERIFY89_LOAD_FAIL: synthetic import rejection"));
});
const InspectFailLazy = lazy(() => {
  loaders.inspectfail += 1;
  return Promise.resolve({ default: InspectFailView });
});

const modulesInput: ModuleManifest[] = [
  {
    id: "settings",
    title: "偏好设置模块",
    scope: "app",
    order: 5,
    requires: [],
    views: [{ id: "prefs", title: "偏好设置", component: SettingsLazy }],
    nav: { viewId: "prefs", group: "settings", label: "偏好设置" },
    commands: [
      {
        id: "save-prefs",
        title: "保存偏好设置",
        description: "写回验证用偏好，不接触真实配置",
        keywords: ["保存", "偏好"],
        run(context) {
          recordCommand("settings.save", context);
          context.notify({ tone: "success", title: "偏好已保存", message: "来自设置模块的命令" });
        },
      },
    ],
  },
  {
    id: "renderfail",
    title: "渲染故障模块",
    scope: "run",
    order: 40,
    requires: [],
    views: [{ id: "renderfail", title: "渲染故障", component: RenderFailLazy }],
    nav: { viewId: "renderfail", group: "run", label: "渲染故障" },
  },
  {
    id: "library",
    title: "素材库模块",
    scope: "run",
    order: 20,
    requires: [],
    views: [{ id: "library", title: "素材首页", component: LibraryLazy }],
    nav: { viewId: "library", group: "library", label: "素材首页" },
    commands: [
      {
        id: "refresh",
        title: "刷新素材索引",
        description: "重建素材检索并发布结果",
        keywords: ["刷新", "素材", "索引"],
        run(context) {
          recordCommand("library.refresh", context);
          context.notify({ tone: "success", title: "索引已刷新", message: "素材索引已更新 · 命令上下文" });
        },
      },
      {
        id: "purge",
        title: "清理素材缓存",
        description: "清除验证用缩略图缓存",
        keywords: ["清理", "缓存"],
        run(context) {
          recordCommand("library.purge", context);
          context.notify({ tone: "info", title: "缓存已清理" });
        },
      },
    ],
  },
  {
    id: "content",
    title: "内容模块",
    scope: "run",
    order: 10,
    requires: ["verify:alpha"],
    views: [{ id: "studio", title: "创作工作台", component: StudioLazy }],
    nav: { viewId: "studio", group: "run", label: "创作工作台" },
    inspector: { id: "studio-inspector", title: "内容检查器", component: StudioInspector },
    commands: [
      {
        id: "publish",
        title: "发布检查通知",
        description: "为当前内容发布一条检查通知",
        keywords: ["通知", "检查"],
        run(context) {
          recordCommand("content.publish", context);
          context.notify({ tone: "info", title: "命令通知：检查已发布", message: "来自内容模块的命令" });
        },
      },
      {
        id: "compose",
        title: "跳转到偏好设置",
        description: "通过宿主外部导航切换位置",
        keywords: ["跳转", "偏好"],
        run(context) {
          recordCommand("content.jump", context);
          context.navigate({ moduleId: "settings", viewId: "prefs" });
        },
      },
    ],
  },
  {
    id: "disabled",
    title: "受限模块",
    scope: "run",
    order: 30,
    requires: ["verify:missing"],
    views: [{ id: "locked", title: "受限视图", component: LockedLazy }],
    nav: { viewId: "locked", group: "run", label: "受限入口" },
    commands: [
      {
        id: "hidden-op",
        title: "受限操作",
        description: "深藏操作，仅在能力开启后可执行",
        keywords: ["深藏"],
        run(context) {
          recordCommand("disabled.op", context);
          context.notify({ tone: "warning", title: "受限操作已执行" });
        },
      },
    ],
  },
  {
    id: "inspectfail",
    title: "检查器故障模块",
    scope: "run",
    order: 50,
    requires: [],
    views: [{ id: "inspectfail", title: "检查器故障", component: InspectFailLazy }],
    nav: { viewId: "inspectfail", group: "settings", label: "检查器故障" },
    inspector: { id: "flaky-inspector", title: "故障检查器", component: FlakyInspector },
  },
  {
    id: "loadfail",
    title: "加载故障模块",
    scope: "run",
    order: 45,
    requires: [],
    views: [{ id: "loadfail", title: "加载故障", component: LoadFailLazy }],
    nav: { viewId: "loadfail", group: "library", label: "加载故障" },
  },
  {
    id: "quick",
    title: "快捷模块",
    scope: "run",
    order: 15,
    requires: [],
    views: [{ id: "quick", title: "快捷入口", component: QuickLazy }],
    nav: { viewId: "quick", group: "run", label: "快捷入口" },
    commands: [
      {
        id: "quick-op",
        title: "快捷操作通知",
        description: "立即发布快捷操作完成通知",
        keywords: ["快捷", "通知"],
        run(context) {
          recordCommand("quick.notify", context);
          context.notify({ tone: "success", title: "命令通知：快捷操作完成" });
        },
      },
    ],
  },
];

const validated = validateRegistry({
  modules: modulesInput,
  capabilities: ["verify:missing", "verify:alpha"],
});
if (!validated.ok || "errors" in validated) {
  const message = validated.ok ? "" : validated.errors.map((item: { path: string; message: string }) => `${item.path}: ${item.message}`).join("; ");
  throw new Error(`VERIFY89_FIXTURE_REGISTRY_INVALID: ${message}`);
}
const registry: ModuleRegistry = validated.registry;

function registryChecks(): { ok: boolean; checks: { name: string; ok: boolean; detail: string }[] } {
  const rows: { name: string; ok: boolean; detail: string }[] = [];
  const add = (name: string, ok: boolean, detail: unknown = ""): void => {
    rows.push({ name, ok: Boolean(ok), detail: typeof detail === "string" ? detail : JSON.stringify(detail) });
  };
  const caps = createCapabilityContext(["verify:alpha", "verify:alpha"]);
  const capsWithMissing = createCapabilityContext(["verify:alpha", "verify:missing"]);
  const shape = (items: any[]): string[] =>
    items.map((item) => `${item.group ?? "cmd"}:${item.moduleId}:${item.viewId ?? item.id}:${item.title}`);

  add("public_api_exports", typeof validateRegistry === "function" && typeof createCapabilityContext === "function" && typeof listNavigation === "function" && typeof listCommands === "function" && typeof resolveView === "function", {
    groups: NAVIGATION_GROUPS,
    checks: rows.length,
  });
  add("capability_context", caps.active.length === 1 && caps.active[0] === "verify:alpha" && caps.has("verify:alpha") && !caps.has("verify:missing") && capsWithMissing.has("verify:missing"), {
    alpha: [...caps.active],
    missing: capsWithMissing.has("verify:missing"),
  });
  add("validator_valid", validated.ok && registry.modules.length === 8 && registry.capabilities.length === 2, {
    modules: registry.modules.map((m) => m.id),
    capabilities: registry.capabilities,
  });
  const nav = listNavigation(registry, caps);
  const navAgain = listNavigation(registry, caps);
  const expectedNav = [
    "run:content:studio:创作工作台",
    "run:quick:quick:快捷入口",
    "run:renderfail:renderfail:渲染故障",
    "library:library:library:素材首页",
    "library:loadfail:loadfail:加载故障",
    "settings:settings:prefs:偏好设置",
    "settings:inspectfail:inspectfail:检查器故障",
  ];
  add("selectors_navigation_groups_order", JSON.stringify(shape(nav)) === JSON.stringify(expectedNav) && JSON.stringify(shape(navAgain)) === JSON.stringify(expectedNav), shape(nav));
  const navWithMissing = listNavigation(registry, capsWithMissing);
  add("selectors_navigation_capability_filter", navWithMissing.some((e) => e.moduleId === "disabled") && shape(navWithMissing).indexOf("run:disabled:locked:受限入口") === 2, shape(navWithMissing));
  const commands = listCommands(registry, caps);
  const commandTitles = commands.map((c) => c.title);
  add("selectors_command_filter", commands.length === 6 && commandTitles.includes("刷新素材索引") && !commandTitles.includes("受限操作"), commandTitles);
  const commandsAll = listCommands(registry, capsWithMissing);
  add("selectors_command_enabled_when_capability_present", commandsAll.length === 7 && commandsAll.some((c) => c.title === "受限操作"), commandsAll.map((c) => c.title));
  const available = resolveView(registry, { moduleId: "content", viewId: "studio" }, caps);
  const disabled = resolveView(registry, { moduleId: "disabled", viewId: "locked" }, caps);
  const unknownModule = resolveView(registry, { moduleId: "ghost", viewId: "studio" }, caps);
  const unknownView = resolveView(registry, { moduleId: "content", viewId: "ghost-view" }, caps);
  add(
    "selectors_resolve_view",
    available.status === "available" && available.module.id === "content" && available.view.id === "studio" && available.inspector?.id === "studio-inspector" && disabled.status === "disabled" && JSON.stringify(disabled.missing) === JSON.stringify(["verify:missing"]) && unknownModule.status === "unknown" && unknownModule.reason === "module" && unknownView.status === "unknown" && unknownView.reason === "view",
    { available: available.status, disabled: disabled.status, disabledMissing: disabled.status === "disabled" ? disabled.missing : [], unknownModule: unknownModule.status === "unknown" ? unknownModule.reason : unknownModule.status, unknownView: unknownView.status === "unknown" ? unknownView.reason : unknownView.status },
  );
  const content = registry.modules.find((m) => m.id === "content");
  const disabledModule = registry.modules.find((m) => m.id === "disabled");
  add("selectors_module_enablement", Boolean(content && disabledModule && isModuleEnabled(content, caps) && !isModuleEnabled(disabledModule, caps) && JSON.stringify(missingCapabilities(disabledModule, caps)) === JSON.stringify(["verify:missing"]) && missingCapabilities(content, caps).length === 0), {
    content: content ? isModuleEnabled(content, caps) : null,
    disabled: disabledModule ? isModuleEnabled(disabledModule, caps) : null,
  });

  // Each invalid declaration must return a structured, located error; never throw.
  const base = (): any => ({
    capabilities: ["cap:a"],
    modules: [
      {
        id: "one",
        title: "一",
        scope: "run",
        order: 1,
        requires: ["cap:a"],
        views: [{ id: "one-view", title: "一视图", component: (() => null) as any }],
        nav: { viewId: "one-view", group: "run" },
        commands: [{ id: "one-command", title: "一命令", run: () => undefined }],
      },
      {
        id: "two",
        title: "二",
        scope: "app",
        order: 2,
        requires: [],
        views: [{ id: "two-view", title: "二视图", component: (() => null) as any }],
        commands: [{ id: "two-command", title: "二命令", run: () => undefined }],
      },
    ],
  });
  const invalidCase = (name: string, mutate: (input: any) => void, expectedCode: string, expectedPath: string): void => {
    try {
      const input = base();
      mutate(input);
      const result = validateRegistry(input);
      const wellFormed = !result.ok && Array.isArray(result.errors) && result.errors.length > 0 && result.errors.every((e: any) => typeof e.code === "string" && typeof e.path === "string" && typeof e.message === "string" && e.message.length > 0);
      const hit = !result.ok && result.errors.some((e: any) => e.code === expectedCode && e.path === expectedPath);
      add(`validator_invalid_${name}`, wellFormed && hit, result.ok ? { ok: true } : result.errors);
    } catch (error) {
      add(`validator_invalid_${name}`, false, `threw: ${String(error)}`);
    }
  };
  invalidCase("empty_module_id", (x) => { x.modules[1].id = "   "; }, "empty-id", "modules[1].id");
  invalidCase("duplicate_module_id", (x) => { x.modules[1].id = "one"; }, "duplicate-module-id", "modules[1].id");
  invalidCase("empty_view_id", (x) => { x.modules[0].views[0].id = ""; }, "empty-id", "modules[0].views[0].id");
  invalidCase("duplicate_view_id", (x) => { x.modules[1].views[0].id = "one-view"; }, "duplicate-view-id", "modules[1].views[0].id");
  invalidCase("empty_command_id", (x) => { x.modules[0].commands[0].id = ""; }, "empty-id", "modules[0].commands[0].id");
  invalidCase("duplicate_command_id", (x) => { x.modules[1].commands[0].id = "one-command"; }, "duplicate-command-id", "modules[1].commands[0].id");
  invalidCase("invalid_nav_group", (x) => { x.modules[0].nav.group = "marketing"; }, "invalid-navigation-group", "modules[0].nav.group");
  invalidCase("unknown_capability", (x) => { x.modules[0].requires.push("cap:not-declared"); }, "unknown-capability", "modules[0].requires[1]");
  invalidCase("unknown_nav_view", (x) => { x.modules[0].nav.viewId = "missing-view"; }, "unknown-view", "modules[0].nav.viewId");
  try {
    const nonObject = validateRegistry(null as any);
    add("validator_invalid_non_object", !nonObject.ok && nonObject.errors.length > 0 && nonObject.errors.every((e: any) => e.path === "registry" && e.code === "invalid-registry" && e.message.length > 0), nonObject.ok ? { ok: true } : nonObject.errors);
  } catch (error) {
    add("validator_invalid_non_object", false, `threw: ${String(error)}`);
  }

  // Purity: creating/selecting must not invoke lazy loaders, command callbacks, network or globals.
  let lazyCalls = 0;
  let commandCalls = 0;
  const pureInput: any = {
    capabilities: ["cap:a"],
    modules: [
      {
        id: "pure",
        title: "纯声明",
        scope: "run",
        order: 1,
        requires: ["cap:a"],
        views: [{ id: "pure-view", title: "纯视图", component: lazy(() => { lazyCalls += 1; return Promise.resolve({ default: (() => null) as any }); }) }],
        nav: { viewId: "pure-view", group: "run" },
        inspector: { id: "pure-inspector", title: "纯检查器", component: () => null },
        commands: [{ id: "pure-command", title: "纯命令", run: () => { commandCalls += 1; } }],
      },
    ],
  };
  const beforeKeys = Object.getOwnPropertyNames(globalThis).sort().join("|");
  let fetchBefore = -1;
  let storageBefore = "";
  const originalFetch = window.fetch;
  const originalOpen = XMLHttpRequest.prototype.open;
  let xhrCalls = 0;
  try {
    window.fetch = ((...args: Parameters<typeof fetch>) => {
      Q.fetchCalls += 1;
      return originalFetch(...args);
    }) as typeof fetch;
    XMLHttpRequest.prototype.open = function (this: XMLHttpRequest, ...args: any[]) {
      xhrCalls += 1;
      return (originalOpen as any).apply(this, args);
    } as any;
    fetchBefore = Q.fetchCalls;
    storageBefore = JSON.stringify(Object.keys(localStorage));
    const pureResult = validateRegistry(pureInput);
    if (pureResult.ok) {
      const pureCaps = createCapabilityContext(["cap:a"]);
      const pureRegistry = pureResult.registry;
      listNavigation(pureRegistry, pureCaps);
      listCommands(pureRegistry, pureCaps);
      resolveView(pureRegistry, { moduleId: "pure", viewId: "pure-view" }, pureCaps);
      isModuleEnabled(pureRegistry.modules[0], pureCaps);
      missingCapabilities(pureRegistry.modules[0], pureCaps);
    }
    const afterKeys = Object.getOwnPropertyNames(globalThis).sort().join("|");
    const storageAfter = JSON.stringify(Object.keys(localStorage));
    add("purity_no_loader_command_io_or_global_write", lazyCalls === 0 && commandCalls === 0 && Q.fetchCalls === fetchBefore && xhrCalls === 0 && beforeKeys === afterKeys && storageBefore === storageAfter, {
      lazyCalls,
      commandCalls,
      fetchCalls: Q.fetchCalls - fetchBefore,
      xhrCalls,
      globalsUnchanged: beforeKeys === afterKeys,
      localStorageUnchanged: storageBefore === storageAfter,
    });
  } catch (error) {
    add("purity_no_loader_command_io_or_global_write", false, `threw: ${String(error)}`);
  } finally {
    window.fetch = originalFetch;
    XMLHttpRequest.prototype.open = originalOpen;
  }

  return { ok: rows.every((row) => row.ok), checks: rows };
}
Q.runRegistryChecks = registryChecks;

function ShellFixture() {
  const [location, setLocationState] = useState<NavigationLocation>({ moduleId: "content", viewId: "studio" });
  const [activeCaps, setActiveCaps] = useState<readonly CapabilityId[]>(["verify:alpha"]);
  const [slotClicks, setSlotClicks] = useState({ leading: 0, center: 0, trailing: 0 });

  const navigate = useCallback((next: NavigationLocation): void => {
    Q.navigateCalls.push({ ...next });
    if (Q.applyNavigation !== false) setLocationState({ ...next });
  }, []);
  useEffect(() => {
    Q.setLocation = (next: NavigationLocation): void => setLocationState({ ...next });
    Q.setCaps = (next: readonly CapabilityId[]): void => setActiveCaps([...next]);
    Q.hostLocation = { ...location };
    Q.activeCaps = [...activeCaps];
  }, [location, activeCaps]);
  useEffect(() => {
    Q.ready = true;
  }, []);

  const capabilities = useMemo(() => createCapabilityContext(activeCaps), [activeCaps]);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);

  const slot = (id: "leading" | "center" | "trailing", label: string) => (
    <button
      type="button"
      data-verify-slot={id}
      onClick={() => setSlotClicks((current) => ({ ...current, [id]: current[id] + 1 }))}
    >
      {label}：{slotClicks[id]} 次
    </button>
  );

  return (
    <AppShell
      registry={registry}
      navigation={navigation}
      capabilities={capabilities}
      appName="软件引擎 · 独立验收"
      subtitle="SHELL ACCEPTANCE FIXTURE"
      defaultInspectorOpen
      toolbar={{
        leading: <div data-verify-slot-host="leading">{slot("leading", "外部工具 A")}</div>,
        center: <div data-verify-slot-host="center">{slot("center", "外部工具 B")}</div>,
        trailing: <div data-verify-slot-host="trailing">{slot("trailing", "外部工具 C")}</div>,
      }}
    />
  );
}

const rootElement = document.getElementById("root");
if (!rootElement) throw new Error("VERIFY89_ROOT_MISSING");
createRoot(rootElement).render(<ShellFixture />);
