/// <reference types="vite/client" />
/**
 * #91 module demonstration. Exercises only the public module aggregate,
 * registry contract and AppShell; failure injection stays in this test.
 */
import { lazy, useCallback, useMemo, useState } from "react";
import type { ComponentType } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { validateRegistry, createCapabilityContext, listCommands, listNavigation } from "../core/registry";
import type { ModuleManifest, ModuleSurfaceProps, NavigationLocation } from "../core/registry";
import { builtInModules } from "../modules";
import { AppShell } from "../shell";
import type { NavigationContext } from "../shell";

const alphaHome: NavigationLocation = { moduleId: "sample-alpha", viewId: "sample-alpha.home" };

function registryOf(modules: readonly ModuleManifest[]) {
  const result = validateRegistry({ modules, capabilities: [] });
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.registry;
}

const builtInRegistry = registryOf(builtInModules);

interface DemoHostProps {
  readonly registry?: typeof builtInRegistry;
}

function DemoHost({ registry = builtInRegistry }: DemoHostProps) {
  const [location, setLocation] = useState<NavigationLocation>(alphaHome);
  const navigate = useCallback((next: NavigationLocation) => setLocation(next), []);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);
  const capabilities = useMemo(() => createCapabilityContext([]), []);
  return (
    <div data-testid="demo-host">
      <AppShell registry={registry} navigation={navigation} capabilities={capabilities} appName="模块演示" subtitle="TWO SPECIMENS" />
      <output data-testid="host-location">{location.moduleId}/{location.viewId}</output>
    </div>
  );
}

const rawSources = import.meta.glob(
  ["../shell/**/*.{ts,tsx,css}", "../core/registry/**/*.{ts,tsx}", "../modules/**/*.{ts,tsx}"],
  { query: "?raw", import: "default", eager: true },
) as Record<string, string>;

afterEach(() => {
  vi.restoreAllMocks();
});

describe("#91 module contract and aggregate", () => {
  it("registers exactly two ordered, independent modules with one lazy view and one command each", () => {
    expect(builtInModules.map((module) => module.id)).toEqual(["sample-alpha", "sample-beta"]);
    expect(builtInRegistry.modules.map((module) => module.id)).toEqual(["sample-alpha", "sample-beta"]);
    for (const module of builtInModules) {
      expect(module.scope).toBe("app");
      expect(module.requires).toEqual([]);
      expect(module.nav?.group).toBe("library");
      expect(module.views).toHaveLength(1);
      expect(module.commands).toHaveLength(1);
      expect((module.views[0]!.component as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.lazy"));
      expect(module.commands![0]!.run).toBeTypeOf("function");
    }
    expect(builtInModules.map((module) => [module.order, module.id, module.views[0]!.id, module.commands![0]!.id])).toEqual([
      [100, "sample-alpha", "sample-alpha.home", "sample-alpha.ready"],
      [200, "sample-beta", "sample-beta.home", "sample-beta.mark"],
    ]);
  });

  it("derives ordered navigation and commands from the aggregate without extra capabilities", () => {
    const available = createCapabilityContext([]);
    expect(listNavigation(builtInRegistry, available).map((entry) => [entry.moduleId, entry.viewId, entry.title, entry.group])).toEqual([
      ["sample-alpha", "sample-alpha.home", "示例 Alpha", "library"],
      ["sample-beta", "sample-beta.home", "示例 Beta", "library"],
    ]);
    expect(listCommands(builtInRegistry, available).map((entry) => [entry.moduleId, entry.id, entry.title])).toEqual([
      ["sample-alpha", "sample-alpha.ready", "示例 Alpha：发送就绪提示"],
      ["sample-beta", "sample-beta.mark", "示例 Beta：记下验收标记"],
    ]);
  });

  it("keeps the shell and registry generic, and the specimens within their own dependency boundary", () => {
    const shellFiles = Object.entries(rawSources).filter(([file]) => file.startsWith("../shell/"));
    const registryFiles = Object.entries(rawSources).filter(([file]) => file.startsWith("../core/registry/"));
    const sampleFiles = Object.entries(rawSources).filter(([file]) => file.startsWith("../modules/sample-"));
    expect(shellFiles.length).toBeGreaterThan(0);
    expect(registryFiles.length).toBeGreaterThan(0);
    expect(sampleFiles.map(([file]) => file)).toEqual(expect.arrayContaining([
      "../modules/sample-alpha/AlphaView.tsx",
      "../modules/sample-alpha/manifest.ts",
      "../modules/sample-beta/BetaView.tsx",
      "../modules/sample-beta/manifest.ts",
    ]));
    for (const [file, source] of [...shellFiles, ...registryFiles]) {
      expect(source, file).not.toMatch(/sample-(?:alpha|beta)|示例\s*(?:Alpha|Beta)/i);
    }
    for (const [file, source] of sampleFiles) {
      expect(source, file).not.toMatch(/\b(?:fetch|XMLHttpRequest|WebSocket|localStorage|sessionStorage|indexedDB|writeFile|readFile)\b/);
      expect(source, file).not.toMatch(/from\s+["'][^"']*(?:\/shell\/|\/features\/|\/api\/|\/state\/)/);
      if (file.startsWith("../modules/sample-alpha/")) expect(source, file).not.toMatch(/from\s+["'][^"']*sample-beta/);
      if (file.startsWith("../modules/sample-beta/")) expect(source, file).not.toMatch(/from\s+["'][^"']*sample-alpha/);
    }
  });
});

describe("#91 visible extension path", () => {
  it("switches lazy views in one live shell, keeps local state isolated and executes both commands from the palette", async () => {
    const user = userEvent.setup();
    const view = render(<DemoHost />);
    expect(await screen.findByRole("heading", { name: "示例 Alpha" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "示例 Beta" })).not.toBeInTheDocument();
    const shell = view.container.querySelector(".se-shell");
    expect(shell).not.toBeNull();

    const navigation = screen.getByRole("navigation", { name: "主导航" });
    const entries = within(navigation).getAllByRole("button");
    expect(entries.map((entry) => entry.getAttribute("aria-label"))).toEqual(["示例 Alpha", "示例 Beta"]);
    expect(within(navigation).getAllByRole("heading").map((heading) => heading.textContent)).toEqual(["资源库"]);
    expect(entries[0]).toHaveAttribute("aria-current", "page");

    await user.click(screen.getByRole("button", { name: "记录一次 Alpha 操作" }));
    expect(screen.getByText(/本视图本地计数：1/)).toBeInTheDocument();
    expect(screen.getByText("示例 Alpha：本地操作 #1")).toBeInTheDocument();

    await user.click(entries[1]!);
    expect(await screen.findByRole("heading", { name: "示例 Beta" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "示例 Alpha" })).not.toBeInTheDocument();
    expect(within(navigation).getAllByRole("button")[1]).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("当前面：A")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "切换 Beta 样张提示" }));
    expect(screen.getByText("当前面：B")).toBeInTheDocument();
    expect(screen.getByText("示例 Beta：已切换样张提示")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    let dialog = screen.getByRole("dialog", { name: "命令面板" });
    expect(within(dialog).getAllByRole("option")).toHaveLength(2);
    await user.type(within(dialog).getByRole("combobox", { name: "搜索命令" }), "验收标记");
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
    await user.click(within(dialog).getByRole("option", { name: /示例 Beta：记下验收标记/ }));
    expect(screen.queryByRole("dialog", { name: "命令面板" })).not.toBeInTheDocument();
    expect(screen.getByText("示例 Beta 已记下验收标记")).toBeInTheDocument();
    expect(view.container.querySelector(".se-shell")).toBe(shell);

    await user.click(within(navigation).getByRole("button", { name: "示例 Alpha" }));
    expect(await screen.findByRole("heading", { name: "示例 Alpha" })).toBeInTheDocument();
    expect(screen.getByText(/本视图本地计数：0/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "前往示例 Beta" }));
    expect(await screen.findByRole("heading", { name: "示例 Beta" })).toBeInTheDocument();
    expect(screen.getByTestId("host-location")).toHaveTextContent("sample-beta/sample-beta.home");

    await user.click(screen.getByRole("button", { name: "打开命令面板" }));
    dialog = screen.getByRole("dialog", { name: "命令面板" });
    await user.type(within(dialog).getByRole("combobox", { name: "搜索命令" }), "Alpha");
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
    await user.click(within(dialog).getByRole("option", { name: /示例 Alpha：发送就绪提示/ }));
    expect(screen.queryByRole("dialog", { name: "命令面板" })).not.toBeInTheDocument();
    expect(await screen.findByText("示例 Alpha 已就绪")).toBeInTheDocument();
    expect(screen.getByText("示例 Alpha：本地操作 #1")).toBeInTheDocument();
    expect(screen.getByText("这是本地演示标记，没有写入文件或发起请求。")).toBeInTheDocument();
    expect(view.container.querySelector(".se-shell")).toBe(shell);
    expect(screen.getByTestId("host-location")).toHaveTextContent("sample-beta/sample-beta.home");
    expect(screen.getByRole("button", { name: /通知，.* 条/ })).toBeInTheDocument();
  });

  it("confines a crashing sample view to its own error region and leaves the shell and other sample usable", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    function BrokenAlphaView(): never {
      throw new Error("Alpha 样张模拟渲染失败");
    }
    const failingModules: readonly ModuleManifest[] = builtInModules.map((module) => module.id === "sample-alpha" ? {
      ...module,
      views: module.views.map((entry) => ({
        ...entry,
        component: lazy(async () => ({ default: BrokenAlphaView as unknown as ComponentType<ModuleSurfaceProps> })),
      })),
    } : module);
    const user = userEvent.setup();
    const view = render(<DemoHost registry={registryOf(failingModules)} />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("这个视图暂时没有响应");
    expect(alert).toHaveTextContent("Alpha 样张模拟渲染失败");
    expect(screen.queryByRole("heading", { name: "示例 Alpha" })).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "主导航" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "打开命令面板" })).toBeEnabled();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    await waitFor(() => expect(consoleError).toHaveBeenCalled());

    await user.click(within(screen.getByRole("navigation", { name: "主导航" })).getByRole("button", { name: "示例 Beta" }));
    expect(await screen.findByRole("heading", { name: "示例 Beta" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "切换 Beta 样张提示" }));
    expect(screen.getByText("当前面：B")).toBeInTheDocument();
    expect(view.container.querySelector(".se-shell")).not.toBeNull();

    await user.click(within(screen.getByRole("navigation", { name: "主导航" })).getByRole("button", { name: "示例 Alpha" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Alpha 样张模拟渲染失败");
    expect(screen.queryByRole("heading", { name: "示例 Beta" })).not.toBeInTheDocument();
  });
});
