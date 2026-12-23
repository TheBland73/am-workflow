/**
 * #106 UI hardening: live capability withdrawal, truthful unavailable reasons,
 * error-boundary redaction, and modal focus containment.
 */
import { lazy, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  capabilityReason,
  createCapabilityContext,
  listNavigation,
  missingCapabilities,
  validateRegistry,
  type CapabilityFact,
  type ModuleManifest,
  type ModuleSurfaceProps,
} from "../core/registry";
import { workbenchModules } from "../modules";
import { RunCapabilityHost } from "../workbench/RunCapabilityHost";
import { CommandPalette } from "../shell/CommandPalette";
import { safeErrorText } from "../app/ErrorBoundary";

const RUN_ID = "20260101T000000000000Z-ui106";

function View({ context }: ModuleSurfaceProps) {
  return <div data-testid="alpha-view">{context.location.viewId}:{context.capabilities.active.join(",")}</div>;
}

const alphaModule: ModuleManifest = {
  id: "alpha",
  title: "Alpha 模块",
  scope: "run",
  order: 1,
  requires: ["alpha:read"],
  views: [{ id: "alpha-home", title: "Alpha 首页", component: lazy(() => Promise.resolve({ default: View })) }],
  nav: { viewId: "alpha-home", group: "run" },
};

function facts(items: CapabilityFact[]): Response {
  return new Response(JSON.stringify({ ok: true, data: { items } }), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("#106 UI hardening", () => {
  it("explains inactive and undeclared capabilities instead of treating missing grants as enabled", () => {
    const live = createCapabilityContext(["run:read"], [
      { id: "run:read", label: "查看运行记录", active: true, detail: "只读接口可用。" },
      { id: "run:layout:write", label: "保存布局", active: false, detail: "运行已封存，布局只读。" },
    ]);
    expect(live.active).toEqual(["run:read"]);
    expect(live.has("run:layout:write")).toBe(false);
    expect(live.describe?.("run:layout:write")).toContain("运行已封存，布局只读。");
    expect(live.describe?.("never:granted")).toContain("宿主未声明能力 never:granted");

  });

  it("keeps the main-shell module graph valid when a live capability is withdrawn", () => {
    // The production shell declares the static graph from every module's requires union.
    // Live facts then decide availability; they must never turn a revoked entry into a registry error.
    const declared = [...new Set(workbenchModules.flatMap((module) => [...module.requires]))];
    const checked = validateRegistry({ modules: workbenchModules, capabilities: declared });
    expect(checked.ok).toBe(true);
    if (!checked.ok) return;
    const live = createCapabilityContext(["run:read"], [
      { id: "run:read", label: "查看运行记录", active: true, detail: "只读接口可用。" },
      { id: "settings:read", label: "读取设置", active: false, detail: "验收受控事实：设置存储已关闭。" },
    ]);
    expect(listNavigation(checked.registry, live).some((entry) => entry.moduleId === "app-settings")).toBe(false);
    const settings = checked.registry.modules.find((module) => module.id === "app-settings");
    expect(settings).toBeDefined();
    expect(missingCapabilities(settings!, live)).toEqual(["settings:read"]);
    expect(capabilityReason(live, "settings:read")).toContain("验收受控事实：设置存储已关闭。");
    const undeclared = createCapabilityContext([], [
      { id: "run:read", label: "查看运行记录", active: false, detail: "监督器未连接。" },
    ]);
    expect(capabilityReason(undeclared, "settings:read")).toContain("宿主未声明能力 settings:read");
  });

  it("reads live facts, refreshes on capability events, and withdraws the entry on failure", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(facts([
        { id: "run:read", label: "查看运行记录", active: true, detail: "只读接口可用。" },
        { id: "alpha:read", label: "Alpha", active: true, detail: "Alpha 可用。" },
      ]))
      .mockResolvedValueOnce(facts([
        { id: "run:read", label: "查看运行记录", active: true, detail: "只读接口可用。" },
        { id: "alpha:read", label: "Alpha", active: false, detail: "授权已收回，请重新检查环境。" },
      ]))
      .mockRejectedValueOnce(new Error("本机服务已停止"));
    vi.stubGlobal("fetch", fetchMock);

    render(<RunCapabilityHost runId={RUN_ID} modules={[alphaModule]} />);
    expect(await screen.findByTestId("alpha-view")).toHaveTextContent("alpha-home:run:read,alpha:read");
    expect(fetchMock).toHaveBeenCalledWith("/api/capabilities", expect.objectContaining({ credentials: "same-origin" }));

    fireEvent(window, new Event("se:capabilities-changed"));
    await waitFor(() => expect(screen.queryByTestId("alpha-view")).not.toBeInTheDocument());
    expect(screen.getAllByText(/授权已收回，请重新检查环境/)).not.toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Alpha 首页/ })).not.toBeInTheDocument();

    fireEvent(window, new Event("se:capabilities-changed"));
    expect(await screen.findByText(/运行工作台暂时没有连上本机服务/)).toBeInTheDocument();
    expect(screen.queryByTestId("alpha-view")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新读取" })).toBeEnabled();
  });

  it("redacts paths, URLs, stacks, control characters, and secret-bearing messages", () => {
    expect(safeErrorText(new Error("模块响应超时"))).toBe("模块响应超时");
    expect(safeErrorText(new Error("C:\\Users\\someone\\secret.json 读取失败"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("http://127.0.0.1:1234/api"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("读取 /home/alice/secrets.json 失败"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("连接 127.0.0.1:10530 被拒绝"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("token=abc123"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("Error at foo (bundle.js:10)"))).toContain("页面遇到未预期的问题");
    expect(safeErrorText(new Error("坏消息\n\r\u0000"))).toBe("坏消息");
    expect(safeErrorText(new Error("长".repeat(161)))).toContain("页面遇到未预期的问题");
  });

  it("traps Tab and Shift+Tab inside the command palette and restores focus on close", () => {
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>打开命令面板</button>
          {open && <CommandPalette
            commands={[{ id: "alpha-run", moduleId: "alpha", title: "Alpha 命令", keywords: [], run: () => undefined }]}
            onClose={() => setOpen(false)}
            onExecute={() => undefined}
          />}
        </div>
      );
    }
    render(<Host />);
    const trigger = screen.getByRole("button", { name: "打开命令面板" });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "命令面板" });
    const input = screen.getByRole("combobox", { name: "搜索命令" });
    const option = screen.getByRole("option", { name: /Alpha 命令/ });
    expect(input).toHaveFocus();
    option.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(input).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(option).toHaveFocus();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "命令面板" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
});
