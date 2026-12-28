/// <reference types="vite/client" />
/**
 * #89 shell + module registry acceptance.
 * Tests consume only package-root entries: core/registry, shell, modules.
 */
import { act, lazy, useMemo, useState } from "react";
import type { ComponentType, ReactNode } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createCapabilityContext,
  isModuleEnabled,
  listCommands,
  listNavigation,
  missingCapabilities,
  resolveView,
  validateRegistry,
} from "../core/registry";
import type {
  ModuleManifest,
  ModuleSurfaceProps,
  NavigationLocation,
  RegistryInput,
} from "../core/registry";
import { AppShell } from "../shell";
import type { NavigationContext } from "../shell";

const shellSources = import.meta.glob("../shell/**/*.{ts,tsx,css}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

function AlphaView({ context }: ModuleSurfaceProps) {
  return (
    <section data-testid="alpha-view">
      <h1>Alpha 视图已加载</h1>
      <p>{context.location.moduleId} / {context.location.viewId}</p>
    </section>
  );
}

function BetaView({ context }: ModuleSurfaceProps) {
  return <section data-testid="beta-view"><h1>Beta 视图已加载</h1><p>{context.capabilities.active.join(",")}</p></section>;
}

function AlphaInspector({ context }: ModuleSurfaceProps) {
  return <div data-testid="alpha-inspector">检查器 · {context.location.moduleId}</div>;
}

function baseInput(): RegistryInput {
  return {
    capabilities: ["beta:read", "alpha:read"],
    modules: [
      { id: "beta", title: "Beta 模块", scope: "app", order: 10, requires: ["beta:read"], views: [{ id: "beta-view", title: "Beta", component: lazy(async () => ({ default: BetaView })) }], nav: { viewId: "beta-view", group: "library" } },
      { id: "alpha", title: "Alpha 模块", scope: "run", order: 20, requires: ["alpha:read"], views: [{ id: "alpha-view", title: "Alpha", component: lazy(async () => ({ default: AlphaView })) }, { id: "alpha-second", title: "Alpha 2", component: lazy(async () => ({ default: AlphaView })) }], nav: { viewId: "alpha-view", group: "run" }, inspector: { id: "alpha-inspector", title: "Alpha 检查器", component: AlphaInspector }, commands: [{ id: "alpha-hello", title: "Alpha 生成报告", keywords: ["report"], run: () => undefined }] },
    ],
  };
}

function validated(input: RegistryInput) {
  const result = validateRegistry(input);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.registry;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("#89 registry contract", () => {
  it("rejects duplicate ids, invalid groups and unknown capability markers with structured paths", () => {
    const input = baseInput();
    const [beta, alpha] = input.modules;
    const modules: ModuleManifest[] = [
      beta,
      alpha,
      { ...beta, title: "重复模块" },
      { ...alpha, id: "alpha-copy", views: [{ ...alpha.views[0]!, id: "alpha-copy-view", title: "同一视图 id", component: alpha.views[0]!.component }, { ...alpha.views[1]!, id: "alpha-view" }], inspector: { ...alpha.inspector!, id: "alpha-inspector" }, commands: [{ ...alpha.commands![0]!, run: () => undefined }, { ...alpha.commands![0]!, id: "alpha-hello" }], nav: { viewId: "beta-view", group: "invalid" as "run" } },
      { ...beta, id: "gamma", requires: ["undeclared:cap"] },
    ];
    const result = validateRegistry({ capabilities: [...input.capabilities, "beta:read"], modules });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    const codes = result.errors.map((issue) => issue.code);
    expect(codes).toContain("duplicate-capability");
    expect(codes).toContain("duplicate-module-id");
    expect(codes).toContain("duplicate-view-id");
    expect(codes).toContain("duplicate-command-id");
    expect(codes).toContain("duplicate-inspector-id");
    expect(codes).toContain("invalid-navigation-group");
    expect(codes).toContain("unknown-capability");
    expect(codes).toContain("unknown-view");
    expect(result.errors.every((issue) => issue.path.startsWith("modules[") || issue.path.startsWith("capabilities["))).toBe(true);
    expect(result.errors.find((issue) => issue.code === "duplicate-module-id")?.path).toBe("modules[2].id");
    expect(result.errors.find((issue) => issue.code === "unknown-capability")?.path).toBe("modules[4].requires[0]");
  });

  it("reports empty ids, bad input and contribution shape errors without throwing", () => {
    const malformed: unknown[] = [
      [{ capabilities: "none", modules: "none" }, ["invalid-registry"]],
      [{ capabilities: [""], modules: [null, { id: " ", title: "", scope: "other", order: Number.NaN, requires: [1], views: [null, { id: "v", title: "V", component: undefined }], nav: { viewId: "missing", group: "run" }, inspector: { id: "i", title: "I", component: null }, commands: "none" }] }, ["empty-id", "invalid-scope", "invalid-order", "invalid-contribution", "empty-title", "unknown-view"]],
      [{ capabilities: [], modules: [{ id: "m", title: "M", scope: "app", order: 1, requires: [], views: [], nav: { viewId: "x", group: "nope" } }] }, ["invalid-navigation-group", "unknown-view"]],
    ];
    for (const [raw, expected] of malformed as Array<[unknown, string[]]>) {
      expect(() => validateRegistry(raw as RegistryInput)).not.toThrow();
      const result = validateRegistry(raw as RegistryInput);
      expect(result.ok).toBe(false);
      if (result.ok) continue;
      for (const code of expected) expect(result.errors.map((issue) => issue.code)).toContain(code);
      expect(result.errors.every((issue) => issue.message.length > 0 && issue.path.length > 0)).toBe(true);
    }
  });

  it("does not invoke lazy views, inspectors or commands while validating and returns deterministic frozen registries", () => {
    const viewLoader = vi.fn(async () => ({ default: AlphaView }));
    const command = vi.fn();
    const inspector = vi.fn(() => null);
    const result = validateRegistry({
      capabilities: ["z:cap", "a:cap"],
      modules: [
        { id: "z", title: "Z", scope: "app", order: 2, requires: [], views: [{ id: "z-view", title: "Z", component: lazy(viewLoader) }], commands: [{ id: "z-cmd", title: "Z cmd", run: command }] },
        { id: "a", title: "A", scope: "run", order: 1, requires: ["a:cap"], views: [{ id: "a-view", title: "A", component: lazy(async () => ({ default: AlphaView })) }], inspector: { id: "a-ins", title: "A", component: inspector } },
        { id: "b", title: "B", scope: "run", order: 1, requires: [], views: [{ id: "b-view", title: "B", component: lazy(async () => ({ default: BetaView })) }] },
      ],
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.registry.modules.map((module) => module.id)).toEqual(["a", "b", "z"]);
    expect(result.registry.capabilities).toEqual(["a:cap", "z:cap"]);
    expect(Object.isFrozen(result.registry)).toBe(true);
    expect(Object.isFrozen(result.registry.modules)).toBe(true);
    expect(Object.isFrozen(result.registry.capabilities)).toBe(true);
    expect(viewLoader).not.toHaveBeenCalled();
    expect(command).not.toHaveBeenCalled();
    expect(inspector).not.toHaveBeenCalled();
  });

  it("derives enabled navigation, commands and view resolution from capability context", () => {
    const registry = validated(baseInput());
    const none = createCapabilityContext(["duplicate", "duplicate"]);
    expect(none.active).toEqual(["duplicate"]);
    expect(Object.isFrozen(none.active)).toBe(true);
    expect(listNavigation(registry, none)).toEqual([]);
    expect(listCommands(registry, none)).toEqual([]);
    const alpha = registry.modules.find((module) => module.id === "alpha")!;
    expect(isModuleEnabled(alpha, none)).toBe(false);
    expect(missingCapabilities(alpha, none)).toEqual(["alpha:read"]);
    expect(resolveView(registry, { moduleId: "alpha", viewId: "alpha-view" }, none)).toMatchObject({ status: "disabled", missing: ["alpha:read"] });
    expect(resolveView(registry, { moduleId: "missing", viewId: "alpha-view" }, none)).toEqual({ status: "unknown", reason: "module" });
    expect(resolveView(registry, { moduleId: "alpha", viewId: "missing" }, none)).toEqual({ status: "unknown", reason: "view" });
    const alphaOnly = createCapabilityContext(["alpha:read"]);
    expect(listNavigation(registry, alphaOnly)).toMatchObject([{ moduleId: "alpha", viewId: "alpha-view", group: "run", title: "Alpha" }]);
    expect(listCommands(registry, alphaOnly)).toMatchObject([{ moduleId: "alpha", id: "alpha-hello", keywords: ["report"] }]);
    const all = createCapabilityContext(["alpha:read", "beta:read"]);
    const nav = listNavigation(registry, all);
    expect(nav.map((entry) => [entry.moduleId, entry.group])).toEqual([["alpha", "run"], ["beta", "library"]]);
    expect(resolveView(registry, { moduleId: "alpha", viewId: "alpha-view" }, all)).toMatchObject({ status: "available", inspector: { id: "alpha-inspector" } });
  });

  it("keeps every shell production source free of concrete module imports", () => {
    const files = Object.keys(shellSources);
    expect(files.length).toBeGreaterThan(0);
    const importPattern = /(?:from\s+|import\s*\(\s*|require\s*\(\s*)["'][^"']*modules\/[^"']*["']/g;
    for (const [file, source] of Object.entries(shellSources)) {
      expect(source.match(importPattern) ?? [], file).toEqual([]);
      expect(source).not.toContain("preview-shell");
    }
    const appShell = shellSources["../shell/AppShell.tsx"] ?? "";
    expect(appShell).toContain("export function AppShell");
    expect(appShell).not.toMatch(/data-testid=["'](?:alpha|beta)-view/);
  });
});

interface HarnessProps {
  readonly registry: ReturnType<typeof validated>;
  readonly capabilities?: readonly string[];
  readonly initial?: NavigationLocation;
}

function Harness({ registry, capabilities = ["alpha:read", "beta:read"], initial = { moduleId: "alpha", viewId: "alpha-view" } }: HarnessProps) {
  const [location, setLocation] = useState(initial);
  const [active, setActive] = useState<readonly string[]>(capabilities);
  const context = useMemo(() => createCapabilityContext(active), [active]);
  const navigate = vi.fn((next: NavigationLocation) => setLocation(next));
  const navigation: NavigationContext = { location, navigate };
  return (
    <div>
      <span data-testid="host-controls">
        <button type="button" onClick={() => setActive(["alpha:read", "beta:read"])}>开启全部能力</button>
        <button type="button" onClick={() => setActive([])}>关闭全部能力</button>
      </span>
      <AppShell registry={registry} navigation={navigation} capabilities={context} appName="验收工作台" subtitle="TEST FIXTURE" toolbar={{ leading: <span data-testid="toolbar-leading">宿主工具</span>, center: <span data-testid="toolbar-center">宿主中心</span>, trailing: <span data-testid="toolbar-trailing">宿主尾部</span> }} />
      <output data-testid="host-location">{location.moduleId}/{location.viewId}</output>
    </div>
  );
}

describe("#89 shell integration", () => {
  it("generates grouped navigation from manifests and switches lazily loaded views without changing shell code", async () => {
    const user = userEvent.setup();
    let resolveAlpha!: (value: { default: ComponentType<ModuleSurfaceProps> }) => void;
    const alphaLoader = vi.fn(() => new Promise<{ default: ComponentType<ModuleSurfaceProps> }>((resolve) => { resolveAlpha = resolve; }));
    const betaLoader = vi.fn(async () => ({ default: BetaView }));
    const registry = validated({
      capabilities: ["alpha:read", "beta:read"],
      modules: [
        { id: "alpha", title: "Alpha", scope: "run", order: 20, requires: ["alpha:read"], views: [{ id: "overview", title: "Alpha 总览", component: lazy(alphaLoader) }], nav: { viewId: "overview", group: "run" } },
        { id: "beta", title: "Beta", scope: "app", order: 10, requires: ["beta:read"], views: [{ id: "catalog", title: "Beta 目录", component: lazy(betaLoader) }], nav: { viewId: "catalog", group: "library" } },
      ],
    });
    render(<Harness registry={registry} initial={{ moduleId: "alpha", viewId: "overview" }} />);
    expect(screen.getByText("正在加载「Alpha 总览」").closest('[role="status"]')).toHaveTextContent("正在加载");
    expect(screen.getByTestId("toolbar-leading")).toHaveTextContent("宿主工具");
    expect(screen.getByTestId("toolbar-center")).toHaveTextContent("宿主中心");
    expect(screen.getByTestId("toolbar-trailing")).toHaveTextContent("宿主尾部");
    expect(screen.getByText("Alpha 总览")).toBeInTheDocument();
    expect(alphaLoader).toHaveBeenCalledTimes(1);
    expect(betaLoader).not.toHaveBeenCalled();
    await act(async () => { resolveAlpha({ default: AlphaView }); });
    expect(await screen.findByTestId("alpha-view")).toHaveTextContent("alpha / overview");
    expect(betaLoader).not.toHaveBeenCalled();
    const navigation = screen.getByRole("navigation", { name: "主导航" });
    const navButtons = within(navigation).getAllByRole("button");
    expect(navButtons.map((button) => button.getAttribute("aria-label"))).toEqual(["Alpha 总览", "Beta 目录"]);
    expect(within(navigation).getAllByRole("heading").map((heading) => heading.textContent)).toEqual(["运行", "资源库"]);
    expect(navigation).not.toHaveTextContent(/RUN \/|LIBRARY \/|SETTINGS/);
    const sidebar = screen.getByRole("complementary", { name: "侧栏" });
    expect(sidebar).not.toHaveTextContent("壳已就绪");
    expect(sidebar).not.toHaveTextContent("NAVIGATE");
    const commandTrigger = screen.getByRole("button", { name: "打开命令面板" });
    expect(commandTrigger).toHaveTextContent("Ctrl K");
    expect(commandTrigger).not.toHaveTextContent("搜索或运行命令");
    expect(navButtons[0]).toHaveAttribute("aria-current", "page");
    await user.click(navButtons[1]!);
    expect(await screen.findByTestId("beta-view")).toHaveTextContent("alpha:read,beta:read");
    expect(betaLoader).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("host-location")).toHaveTextContent("beta/catalog");
    expect(within(navigation).getAllByRole("button")[1]).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("此视图没有检查器")).toBeInTheDocument();
  });

  it("lists only enabled commands, filters by title, runs with host context and catches command failures", async () => {
    const user = userEvent.setup();
    const alphaRun = vi.fn();
    const betaRun = vi.fn();
    const registry = validated({
      capabilities: ["alpha:read", "beta:read"],
      modules: [
        { id: "alpha", title: "Alpha", scope: "run", order: 1, requires: ["alpha:read"], views: [{ id: "alpha-home", title: "Alpha 首页", component: lazy(async () => ({ default: AlphaView })) }], nav: { viewId: "alpha-home", group: "run" }, commands: [{ id: "report", title: "生成周报", keywords: ["export"], run: alphaRun }, { id: "explode", title: "触发失败命令", run: async () => { throw new Error("命令演练失败"); } }] },
        { id: "beta", title: "Beta", scope: "app", order: 2, requires: ["beta:read"], views: [{ id: "beta-home", title: "Beta 首页", component: lazy(async () => ({ default: BetaView })) }], commands: [{ id: "theme", title: "切换主题", run: betaRun }] },
      ],
    });
    render(<Harness registry={registry} initial={{ moduleId: "alpha", viewId: "alpha-home" }} />);
    await screen.findByTestId("alpha-view");
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const dialog = screen.getByRole("dialog", { name: "命令面板" });
    const input = within(dialog).getByRole("combobox", { name: "搜索命令" });
    await waitFor(() => expect(input).toHaveFocus());
    expect(within(dialog).getAllByRole("option")).toHaveLength(3);
    expect(within(dialog).getByText("切换主题")).toBeInTheDocument();
    await user.type(input, "生成周报");
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
    expect(within(dialog).getByText("生成周报")).toBeInTheDocument();
    expect(within(dialog).queryByText("切换主题")).not.toBeInTheDocument();
    await user.clear(input);
    await user.type(input, "不存在的关键字");
    expect(within(dialog).getByText("没有找到这条命令")).toBeInTheDocument();
    await user.clear(input);
    await user.type(input, "export");
    await user.click(within(dialog).getByRole("option", { name: /生成周报/ }));
    expect(alphaRun).toHaveBeenCalledTimes(1);
    expect(alphaRun.mock.calls[0]![0]).toMatchObject({ location: { moduleId: "alpha", viewId: "alpha-home" }, capabilities: { active: ["alpha:read", "beta:read"] } });
    expect(betaRun).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "命令面板" })).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    await user.click(within(screen.getByRole("dialog")).getByRole("option", { name: /触发失败命令/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("命令执行失败");
    expect(screen.getByRole("alert")).toHaveTextContent("命令演练失败");
    expect(screen.getByRole("navigation", { name: "主导航" })).toBeInTheDocument();
  });

  it("isolates a crashing module view, keeps chrome usable, switches modules and retries recovery", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    let broken = true;
    function FlakyView() {
      if (broken) throw new Error("模块绘图崩溃");
      return <div data-testid="recovered-view">视图恢复成功</div>;
    }
    const registry = validated({
      capabilities: ["alpha:read", "beta:read"],
      modules: [
        { id: "alpha", title: "Alpha", scope: "run", order: 1, requires: ["alpha:read"], views: [{ id: "flaky", title: "故障视图", component: lazy(async () => ({ default: FlakyView })) }, { id: "alpha-home", title: "稳定视图", component: lazy(async () => ({ default: AlphaView })) }], nav: { viewId: "flaky", group: "run" }, inspector: { id: "alpha-inspector", title: "Alpha 检查器", component: AlphaInspector } },
        { id: "beta", title: "Beta", scope: "app", order: 2, requires: ["beta:read"], views: [{ id: "beta-home", title: "Beta 首页", component: lazy(async () => ({ default: BetaView })) }], nav: { viewId: "beta-home", group: "run" } },
      ],
    });
    render(<Harness registry={registry} initial={{ moduleId: "alpha", viewId: "flaky" }} />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("这个视图暂时没有响应");
    expect(alert).toHaveTextContent("模块绘图崩溃");
    expect(screen.getByRole("navigation", { name: "主导航" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "打开命令面板" })).toBeEnabled();
    expect(screen.getByTestId("alpha-inspector")).toHaveTextContent("检查器 · alpha");
    expect(screen.getByRole("complementary", { name: "检查器" })).toBeInTheDocument();
    expect(screen.getByTestId("toolbar-leading")).toHaveTextContent("宿主工具");
    await waitFor(() => expect(consoleError).toHaveBeenCalled());
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "重试当前视图" }));
    expect(await screen.findByTestId("recovered-view")).toHaveTextContent("视图恢复成功");
    fireEvent.click(screen.getByRole("button", { name: "Beta 首页" }));
    expect(await screen.findByTestId("beta-view")).toBeInTheDocument();
    expect(screen.getByTestId("host-location")).toHaveTextContent("beta/beta-home");
  });

  it("collapses the sidebar and inspector, renders inspector context, and handles disabled and unknown locations", async () => {
    const user = userEvent.setup();
    const registry = validated({ capabilities: ["alpha:read"], modules: [baseInput().modules[1]!] });
    const view = render(<Harness registry={registry} capabilities={["alpha:read"]} initial={{ moduleId: "alpha", viewId: "alpha-view" }} />);
    expect(await screen.findByTestId("alpha-view")).toBeInTheDocument();
    expect(await screen.findByTestId("alpha-inspector")).toHaveTextContent("检查器 · alpha");
    expect(screen.getByText("alpha:read", { selector: "dd" })).toBeInTheDocument();
    const sidebar = screen.getByRole("complementary", { name: "侧栏" });
    const collapseSidebar = screen.getByRole("button", { name: "折叠侧栏" });
    expect(collapseSidebar).toHaveAttribute("aria-expanded", "true");
    await user.click(collapseSidebar);
    expect(sidebar.closest(".se-shell")).toHaveAttribute("data-sidebar-open", "false");
    expect(screen.getByRole("button", { name: "展开侧栏" })).toHaveAttribute("aria-expanded", "false");
    expect(within(screen.getByRole("complementary", { name: "侧栏" })).getByRole("button", { name: "Alpha" })).toBeInTheDocument();
    expect(sidebar).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "折叠检查器" })[0]!);
    expect(screen.queryByRole("complementary", { name: "检查器" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "展开检查器" }));
    expect(await screen.findByTestId("alpha-inspector")).toBeInTheDocument();
    view.rerender(<Harness registry={registry} capabilities={["alpha:read"]} initial={{ moduleId: "alpha", viewId: "alpha-view" }} />);
    fireEvent.click(screen.getByRole("button", { name: "关闭全部能力" }));
    await waitFor(() => expect(screen.getByRole("navigation", { name: "主导航" })).toHaveTextContent("当前能力上下文下没有可用的导航视图"));
    expect(await screen.findByText("当前能力还没有开启")).toBeInTheDocument();
    expect(screen.getByText("alpha:read", { selector: "code" })).toBeInTheDocument();
    expect(screen.queryByTestId("alpha-view")).not.toBeInTheDocument();
    expect(screen.queryByTestId("alpha-inspector")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "开启全部能力" }));
    expect(await screen.findByTestId("alpha-view")).toBeInTheDocument();
  });

  it("isolates an inspector crash from its view and allows retry", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    let inspectorBroken = true;
    function InspectorBoom() {
      if (inspectorBroken) throw new Error("检查器演示崩溃");
      return <p>检查器恢复</p>;
    }
    const registry = validated({
      capabilities: ["alpha:read"],
      modules: [{ id: "alpha", title: "Alpha", scope: "run", order: 1, requires: ["alpha:read"], views: [{ id: "home", title: "Alpha 首页", component: lazy(async () => ({ default: AlphaView })) }], nav: { viewId: "home", group: "run" }, inspector: { id: "boom", title: "故障检查器", component: InspectorBoom } }],
    });
    render(<Harness registry={registry} capabilities={["alpha:read"]} initial={{ moduleId: "alpha", viewId: "home" }} />);
    expect(await screen.findByTestId("alpha-view")).toBeInTheDocument();
    expect(await screen.findByText("检查器内容未能显示")).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "检查器" })).toHaveTextContent("检查器演示崩溃");
    inspectorBroken = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "重试检查器" }));
    expect(await screen.findByText("检查器恢复")).toBeInTheDocument();
    expect(screen.getByTestId("alpha-view")).toBeInTheDocument();
    expect(consoleError).toHaveBeenCalled();
  });

  it("shows an unknown-location state with no crash and offers a return to the first available view", async () => {
    const user = userEvent.setup();
    const registry = validated({ capabilities: ["alpha:read"], modules: [baseInput().modules[1]!] });
    render(<Harness registry={registry} capabilities={["alpha:read"]} initial={{ moduleId: "ghost", viewId: "nowhere" }} />);
    expect(screen.getByText("没有找到这个视图")).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "检查器" })).toHaveTextContent("等待一个有效视图");
    await user.click(screen.getByRole("button", { name: "回到第一个可用视图" }));
    expect(await screen.findByTestId("alpha-view")).toBeInTheDocument();
    expect(screen.getByTestId("host-location")).toHaveTextContent("alpha/alpha-view");
  });
});
