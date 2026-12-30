/// <reference types="vite/client" />
/**
 * #97 settings surface at public component and registry boundaries.
 * Network and the Electron bridge are injected fakes; appearance writes only to jsdom's document root.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppearancePanel } from "../modules/settings/AppearancePanel";
import { EnvironmentPanel } from "../modules/settings/EnvironmentPanel";
import { AboutPanel } from "../modules/settings/AboutPanel";
import { CAPABILITIES_CHANGED_EVENT } from "../modules/settings/api";
import { settingsModule } from "../modules/settings/manifest";
import { workbenchModules } from "../modules";
import { createCapabilityContext, isModuleEnabled, listNavigation, validateRegistry } from "../core/registry";
import { PreferencesProvider, type PreferencesClient } from "../shell/preferences";
import { DEFAULT_APP_SETTINGS, type AppSettings, type SettingsSnapshot } from "../../../shared/settings-contract";
import {
  UNCHECKED_ENVIRONMENT,
  type EnvironmentCheck,
  type EnvironmentSnapshot,
} from "../../../shared/environment-contract";
import type { DiagnosticsAbout, DiagnosticsBundle } from "../../../shared/diagnostics-contract";
import type { DesktopBridge } from "../../../shared/desktop-contract";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete (window as unknown as { seDesktop?: Partial<DesktopBridge> }).seDesktop;
  for (const attribute of ["data-theme", "data-theme-preference", "data-motion", "data-ui-scale"]) {
    document.documentElement.removeAttribute(attribute);
  }
  document.documentElement.removeAttribute("style");
});

function appearanceSnapshot(settings: AppSettings, status: SettingsSnapshot["status"] = "saved", warning: string | null = null): SettingsSnapshot {
  return { settings, status, warning };
}

function statefulClient(initial: SettingsSnapshot) {
  let current = initial;
  const get = vi.fn(async (): Promise<SettingsSnapshot> => current);
  const save = vi.fn(async (settings: AppSettings): Promise<SettingsSnapshot> => {
    current = { settings, status: "saved", warning: null };
    return current;
  });
  const client: PreferencesClient = { get, save };
  return { client, get, save };
}

function appearanceTree(client: PreferencesClient) {
  return (
    <PreferencesProvider client={client}>
      <AppearancePanel />
    </PreferencesProvider>
  );
}

const persistedDark: AppSettings = { schemaVersion: 2, theme: "dark", uiScale: "120", reduceMotion: "reduce" };

describe("#97 appearance previews on the root, persists only explicitly and reports truthful save states", () => {
  it("previews theme, zoom and reduced motion live without saving, then persists once on request", async () => {
    const { client, save } = statefulClient(appearanceSnapshot(DEFAULT_APP_SETTINGS, "defaults"));
    render(appearanceTree(client));
    const dark = await screen.findByRole("radio", { name: /^深色/ });
    expect(screen.getByRole("radio", { name: /^标准/ })).toBeChecked();
    expect(screen.getByTestId("effective-appearance")).toHaveTextContent("当前生效：浅色 · 缩放 100% · 允许动态效果（跟随系统）");
    fireEvent.click(dark);
    fireEvent.click(screen.getByRole("radio", { name: /^宽松/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^减少动态效果/ }));
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme", "dark");
      expect(document.documentElement).toHaveAttribute("data-theme-preference", "dark");
      expect(document.documentElement).toHaveAttribute("data-motion", "reduce");
      expect(document.documentElement).toHaveAttribute("data-ui-scale", "110");
    });
    expect(document.documentElement.style.fontSize).toBe("110%");
    expect(screen.getByTestId("effective-appearance")).toHaveTextContent("当前生效：深色 · 缩放 110% · 减少动态效果");
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByText("有未保存的更改")).toBeInTheDocument();
    expect(screen.getByText("当前正在预览未保存的设置")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith({ schemaVersion: 2, theme: "dark", uiScale: "110", reduceMotion: "reduce" });
    await screen.findByText("保存成功");
    expect(screen.getByText("设置已保存到本机应用数据目录。")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "保存设置" })).toBeDisabled();
  });

  it("restoring defaults is an unsaved preview, never a success notice, and a later save writes the defaults", async () => {
    const { client, save } = statefulClient(appearanceSnapshot(persistedDark));
    render(appearanceTree(client));
    await screen.findByRole("radio", { name: /^深色/ });
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme", "dark");
      expect(document.documentElement.style.fontSize).toBe("120%");
    });
    expect(screen.getByText("已同步")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "恢复默认值" }));
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme-preference", "light");
      expect(document.documentElement).toHaveAttribute("data-theme", "light");
      expect(document.documentElement).toHaveAttribute("data-motion", "system");
      expect(document.documentElement).toHaveAttribute("data-ui-scale", "100");
      expect(document.documentElement.style.fontSize).toBe("100%");
    });
    expect(screen.getByRole("radio", { name: /^标准/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /^深色/ })).not.toBeChecked();
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByText("有未保存的更改")).toBeInTheDocument();
    expect(screen.queryByText("保存成功")).toBeNull();
    expect(screen.queryByText(/已预览默认外观/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith(DEFAULT_APP_SETTINGS);
    await screen.findByText("保存成功");
    expect(screen.queryByText("有未保存的更改")).toBeNull();
  });

  it("offers only explicit light and dark themes and observes only live motion changes", async () => {
    let dark = true;
    let reduced = false;
    const listeners = new Map<string, Set<() => void>>();
    const matchMedia = vi.fn((query: string) => ({
      media: query,
      get matches() { return query.includes("color-scheme") ? dark : reduced; },
      addEventListener(_event: "change", listener: () => void) {
        const set = listeners.get(query) ?? new Set<() => void>();
        set.add(listener);
        listeners.set(query, set);
      },
      removeEventListener(_event: "change", listener: () => void) { listeners.get(query)?.delete(listener); },
    }));
    vi.stubGlobal("matchMedia", matchMedia);
    const { client } = statefulClient(appearanceSnapshot(DEFAULT_APP_SETTINGS, "defaults"));
    const view = render(appearanceTree(client));
    await screen.findByRole("radio", { name: /^深色/ });
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme", "light");
    });
    expect(document.documentElement).toHaveAttribute("data-theme-preference", "light");
    const themeGroup = screen.getByRole("radiogroup", { name: "主题" });
    const themeRadios = within(themeGroup).getAllByRole("radio") as HTMLInputElement[];
    expect(themeRadios.map((radio) => radio.value)).toEqual(["light", "dark"]);
    expect(within(themeGroup).getByRole("radio", { name: /^浅色/ })).toBeChecked();
    expect(themeGroup.textContent).not.toMatch(/跟随系统|系统/);
    expect(screen.getByTestId("effective-appearance")).toHaveTextContent("当前生效：浅色 · 缩放 100% · 允许动态效果（跟随系统）");
    expect(matchMedia.mock.calls.map(([query]) => query)).not.toContain("(prefers-color-scheme: dark)");
    expect(listeners.get("(prefers-color-scheme: dark)")).toBeUndefined();
    act(() => {
      dark = false;
      reduced = true;
      for (const listener of listeners.get("(prefers-reduced-motion: reduce)") ?? []) listener();
    });
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme", "light");
      expect(screen.getByTestId("effective-appearance")).toHaveTextContent("当前生效：浅色 · 缩放 100% · 减少动态效果（跟随系统）");
    });
    view.unmount();
    for (const set of listeners.values()) expect(set.size).toBe(0);
  });

  it("undo returns the preview to the last saved appearance without writing", async () => {
    const { client, save } = statefulClient(appearanceSnapshot(DEFAULT_APP_SETTINGS, "defaults"));
    render(appearanceTree(client));
    fireEvent.click(await screen.findByRole("radio", { name: /^深色/ }));
    await waitFor(() => expect(document.documentElement).toHaveAttribute("data-theme", "dark"));
    expect(screen.getByText("有未保存的更改")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "撤销更改" }));
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute("data-theme-preference", "light");
      expect(document.documentElement).toHaveAttribute("data-theme", "light");
    });
    expect(screen.getByRole("radio", { name: /^浅色/ })).toBeChecked();
    expect(screen.getByText("已同步")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撤销更改" })).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
  });

  it("requires an explicit confirm to overwrite a corrupt settings file and only then saves", async () => {
    const { client, save } = statefulClient(appearanceSnapshot(DEFAULT_APP_SETTINGS, "corrupt", "设置文件无法解析，原文件仍然保留且未被修改。"));
    render(appearanceTree(client));
    await screen.findByText("已保存的设置文件无法解析，原文件仍然保留");
    expect(screen.getByText("文件损坏")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "确认覆盖并保存" })).toBeEnabled();
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认覆盖并保存" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith(DEFAULT_APP_SETTINGS);
    await screen.findByText("保存成功");
    expect(screen.queryByText("文件损坏")).toBeNull();
  });

  it("keeps the preview and shows the reason when saving fails", async () => {
    const save = vi.fn(async () => { throw new Error("磁盘只读，写入被拒绝。"); });
    const client: PreferencesClient = { get: async () => appearanceSnapshot(DEFAULT_APP_SETTINGS, "defaults"), save };
    render(appearanceTree(client));
    fireEvent.click(await screen.findByRole("radio", { name: /^深色/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
    await screen.findByText("设置没有保存");
    expect(screen.getByText(/磁盘只读，写入被拒绝。/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^深色/ })).toBeChecked();
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(screen.getByText("有未保存的更改")).toBeInTheDocument();
    expect(screen.queryByText("保存成功")).toBeNull();
  });
});

function responseOf(data: unknown): Response {
  return { ok: true, status: 200, json: async () => ({ ok: true, data }) } as Response;
}

function environmentCheck(overrides: Partial<EnvironmentCheck>): EnvironmentCheck {
  return {
    id: "os-architecture",
    label: "操作系统与架构",
    group: "required",
    required: true,
    status: "ready",
    summary: "Windows x64",
    detail: "",
    version: null,
    location: null,
    hint: null,
    checkedAt: "2026-12-22T12:00:00.000Z",
    ...overrides,
  };
}

const checkingEnvironment: EnvironmentSnapshot = {
  state: "checking",
  readiness: "checking",
  checkedAt: null,
  startedAt: "2026-12-22T12:00:00.000Z",
  durationMs: null,
  checks: [],
};

const readyEnvironment: EnvironmentSnapshot = {
  state: "checked",
  readiness: "ready",
  checkedAt: "2026-12-22T12:00:01.000Z",
  startedAt: "2026-12-22T12:00:00.000Z",
  durationMs: 42,
  checks: [
    environmentCheck({}),
    environmentCheck({ id: "python-runtime", label: "Python 运行时", summary: "真实解释器可用", version: "3.11.9", location: "/home/alice/.venv/bin/python" }),
    environmentCheck({ id: "git", label: "Git", group: "optional", required: false, status: "warning", summary: "未检测到 Git，版本历史功能暂不可用", hint: "安装 Git 并确保它在 PATH 中可用" }),
    environmentCheck({ id: "model-credential", label: "模型凭证", group: "credentials", required: false, status: "warning", summary: "未配置模型凭证", hint: "设置模型要求的环境变量名称，无需在此输入密钥" }),
  ],
};

describe("#97 environment panel drives real check state and refreshes capabilities on every terminal path", () => {
  it("starts unchecked, deduplicates an in-flight check, polls to completion and emits a capability refresh once", async () => {
    let resolvePost!: (response: Response) => void;
    let postCalls = 0;
    let environmentGets = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/environment/check" && init?.method === "POST") {
        postCalls += 1;
        return new Promise<Response>((resolve) => { resolvePost = resolve; });
      }
      if (path === "/api/environment") {
        environmentGets += 1;
        if (postCalls === 0) return Promise.resolve(responseOf(UNCHECKED_ENVIRONMENT));
        return Promise.resolve(responseOf(environmentGets === 2 ? checkingEnvironment : readyEnvironment));
      }
      return Promise.reject(new Error(`unexpected request ${path}`));
    });
    vi.stubGlobal("fetch", fetchMock);
    const dispatched = vi.spyOn(window, "dispatchEvent");
    const capabilityEvents = () => dispatched.mock.calls.filter(([event]) => event.type === CAPABILITIES_CHANGED_EVENT).length;

    render(<EnvironmentPanel />);
    const start = await screen.findByRole("button", { name: "开始检查" });
    expect(screen.getAllByText("尚未检查").length).toBeGreaterThan(0);
    expect(screen.getByText("还没有检查这台电脑")).toBeInTheDocument();
    expect(screen.queryByText("就绪")).toBeNull();
    fireEvent.click(start);
    expect(screen.getByRole("button", { name: "正在检查…" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "正在检查…" }));
    expect(postCalls).toBe(1);
    await act(async () => {
      resolvePost(responseOf(checkingEnvironment));
      await Promise.resolve();
    });
    expect(await screen.findByRole("button", { name: "正在检查…" })).toBeDisabled();
    expect(screen.getByText("正在读取真实环境信息")).toBeInTheDocument();
    expect(screen.queryByText("运行必备项")).toBeNull();

    await screen.findByText("运行环境已就绪", undefined, { timeout: 4000 });
    expect(screen.getByText("运行必备项")).toBeInTheDocument();
    expect(screen.getByText("可选工具")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "模型凭证", level: 3 })).toBeInTheDocument();
    expect(screen.getByText("Python 运行时")).toBeInTheDocument();
    expect(screen.getByText("3.11.9")).toBeInTheDocument();
    expect(screen.getByText("未检测到 Git，版本历史功能暂不可用")).toBeInTheDocument();
    expect(screen.getByText("安装 Git 并确保它在 PATH 中可用")).toBeInTheDocument();
    expect(screen.getByText(/最近检查：/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新检查" })).toBeEnabled();
    expect(screen.queryByText("尚未检查")).toBeNull();
    await waitFor(() => expect(capabilityEvents()).toBe(1));
    expect(postCalls).toBe(1);
    expect(environmentGets).toBe(3);
  });

  it("emits a capability refresh when the POST returns an already-finished snapshot without polling", async () => {
    let postCalls = 0;
    let environmentGets = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/environment/check") {
        postCalls += 1;
        return responseOf(readyEnvironment);
      }
      if (path === "/api/environment") {
        environmentGets += 1;
        return responseOf(UNCHECKED_ENVIRONMENT);
      }
      throw new Error(`unexpected request ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const dispatched = vi.spyOn(window, "dispatchEvent");
    const capabilityEvents = () => dispatched.mock.calls.filter(([event]) => event.type === CAPABILITIES_CHANGED_EVENT).length;

    render(<EnvironmentPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "开始检查" }));
    await screen.findByText("运行环境已就绪");
    await waitFor(() => expect(capabilityEvents()).toBe(1));
    expect(postCalls).toBe(1);
    expect(environmentGets).toBe(1);
    expect(screen.getByRole("button", { name: "重新检查" })).toBeEnabled();
  });

  it("degrades a lost poll to checked/unknown, stops polling, shows the error and still refreshes capabilities", async () => {
    let environmentGets = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/environment/check") return Promise.resolve(responseOf(checkingEnvironment));
      if (path === "/api/environment") {
        environmentGets += 1;
        if (environmentGets === 1) return Promise.resolve(responseOf(UNCHECKED_ENVIRONMENT));
        return Promise.reject(new Error("socket closed"));
      }
      return Promise.reject(new Error(`unexpected request ${path}`));
    });
    vi.stubGlobal("fetch", fetchMock);
    const dispatched = vi.spyOn(window, "dispatchEvent");
    const capabilityEvents = () => dispatched.mock.calls.filter(([event]) => event.type === CAPABILITIES_CHANGED_EVENT).length;

    render(<EnvironmentPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "开始检查" }));
    await screen.findByText("结果未知", undefined, { timeout: 3000 });
    expect(screen.getByText("仍有项目无法确认")).toBeInTheDocument();
    expect(screen.getByText(/本次检查结果没有取回，请重新检查。/)).toBeInTheDocument();
    expect(screen.queryByText("运行环境已就绪")).toBeNull();
    expect(screen.getByRole("button", { name: "重新检查" })).toBeEnabled();
    await waitFor(() => expect(capabilityEvents()).toBe(1));
    expect(environmentGets).toBe(2);
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(environmentGets).toBe(2);
  });
});

const aboutFixture: DiagnosticsAbout = {
  name: "SE",
  version: "0.1.0",
  platform: "win32",
  buildChannel: "production",
  runtime: { electron: "45.8.2", chromium: "146.0.1", node: "24.11.0" },
  dataDir: "C:\\Users\\Alice\\AppData\\SE",
  logDir: "C:\\Users\\Alice\\AppData\\SE\\logs",
};

const diagnosticsFixture: DiagnosticsBundle = {
  schemaVersion: 1,
  generatedAt: "2026-12-22T12:00:02.000Z",
  about: aboutFixture,
  environment: UNCHECKED_ENVIRONMENT,
  capabilities: [{ id: "settings:read", label: "设置", active: true, detail: "可用" }],
  recentErrors: [],
};

function installBridge(saveDiagnosticBundle: DesktopBridge["saveDiagnosticBundle"]): void {
  Object.defineProperty(window, "seDesktop", {
    configurable: true,
    writable: true,
    value: { saveDiagnosticBundle } as unknown as DesktopBridge,
  });
}

describe("#97 about and diagnostics export only go through the desktop save bridge", () => {
  it("shows real runtime fields and reports the chosen path after the native bridge saves the allow-listed bundle", async () => {
    const save = vi.fn(async () => ({ status: "saved" as const, path: "C:\\Users\\Alice\\Documents\\diagnostics.json" }));
    installBridge(save);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/about") return responseOf(aboutFixture);
      if (path === "/api/diagnostics") return responseOf(diagnosticsFixture);
      throw new Error(`unexpected request ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AboutPanel />);
    await screen.findByText("v0.1.0");
    expect(screen.getByText("45.8.2")).toBeInTheDocument();
    expect(screen.getByText("146.0.1")).toBeInTheDocument();
    expect(screen.getByText("24.11.0")).toBeInTheDocument();
    expect(screen.getByText(/正式构建/)).toBeInTheDocument();
    expect(screen.getByText("C:\\Users\\Alice\\AppData\\SE")).toBeInTheDocument();
    expect(screen.getByText("C:\\Users\\Alice\\AppData\\SE\\logs")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "导出脱敏诊断包" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(diagnosticsFixture));
    await screen.findByText("诊断包已导出");
    expect(screen.getByText("C:\\Users\\Alice\\Documents\\diagnostics.json")).toBeInTheDocument();
    expect(fetchMock.mock.calls.map(([path]) => String(path))).toEqual(["/api/about", "/api/diagnostics"]);
  });

  it("reports canceled and failed native saves distinctly without retrying or uploading", async () => {
    const save = vi.fn()
      .mockResolvedValueOnce({ status: "canceled" as const })
      .mockResolvedValueOnce({ status: "failed" as const, reason: "目标文件被占用，未能写入。" });
    installBridge(save);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/about") return responseOf(aboutFixture);
      if (path === "/api/diagnostics") return responseOf(diagnosticsFixture);
      throw new Error(`unexpected request ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AboutPanel />);
    const button = await screen.findByRole("button", { name: "导出脱敏诊断包" });
    await screen.findByText("v0.1.0");
    fireEvent.click(button);
    await screen.findByText("已取消导出");
    expect(screen.getByText("没有写入任何文件。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "导出脱敏诊断包" }));
    await screen.findByText("导出失败");
    expect(screen.getByText("目标文件被占用，未能写入。")).toBeInTheDocument();
    expect(save).toHaveBeenCalledTimes(2);
    expect(save).toHaveBeenNthCalledWith(1, diagnosticsFixture);
    expect(save).toHaveBeenNthCalledWith(2, diagnosticsFixture);
    expect(fetchMock.mock.calls.map(([path]) => String(path))).toEqual(["/api/about", "/api/diagnostics", "/api/diagnostics"]);
  });

  it("explains the missing desktop bridge instead of falling back to a browser download", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/about") return responseOf(aboutFixture);
      throw new Error(`unexpected request ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AboutPanel />);
    await screen.findByText("v0.1.0");
    expect(screen.getByText(/没有桌面保存桥/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "导出脱敏诊断包" }));
    await screen.findByText("导出失败");
    expect(screen.getByText(/当前环境没有桌面保存桥/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.map(([path]) => String(path))).toEqual(["/api/about"]);
  });
});

describe("#97 settings module registration", () => {
  it("is an app-scoped settings-nav module gated by settings:read", () => {
    expect(settingsModule).toMatchObject({
      id: "app-settings",
      scope: "app",
      requires: ["settings:read"],
      nav: { viewId: "preferences", group: "settings" },
    });
    expect(workbenchModules).toContain(settingsModule);
    const result = validateRegistry({ modules: workbenchModules, capabilities: ["settings:read"] });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const enabled = listNavigation(result.registry, createCapabilityContext(["settings:read"]));
    expect(enabled).toContainEqual(expect.objectContaining({ moduleId: "app-settings", viewId: "preferences", group: "settings" }));
    expect(listNavigation(result.registry, createCapabilityContext([])).some((entry) => entry.moduleId === "app-settings")).toBe(false);
    expect(isModuleEnabled(settingsModule, createCapabilityContext(["settings:read"]))).toBe(true);
    expect(isModuleEnabled(settingsModule, createCapabilityContext([]))).toBe(false);
  });
});
