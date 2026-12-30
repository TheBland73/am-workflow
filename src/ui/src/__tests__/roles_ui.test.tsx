import { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createCapabilityContext, listNavigation, validateRegistry, type NavigationLocation } from "../core/registry";
import { workbenchModules } from "../modules";
import RolesView from "../modules/settings/RolesView";
import { AppShell } from "../shell";
import { ROLE_DEFINITIONS, ROLE_FILES, type RoleCode, type RoleFile, type RolesCatalog } from "../../shared/roles-contract";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const catalog: RolesCatalog = {
  roles: ROLE_DEFINITIONS.map((role) => ({
    ...role,
    files: ROLE_FILES.map((name) => ({
      name,
      content: name === "role.yaml"
        ? `id: ${role.code}\ncapabilities:\n  - fs:read\n  - shell\n`
        : name === "prompt.md"
          ? `# ${role.name}\n原始行一\n  缩进行\n`
          : `{\n  "type": "object",\n  "role": "${role.code}"\n}\n`,
    })),
  })),
};

function contentOf(code: RoleCode, name: RoleFile): string {
  const value = catalog.roles.find((role) => role.code === code)?.files.find((file) => file.name === name)?.content;
  if (value === undefined) throw new Error("missing test fixture");
  return value;
}

function responseOf(data: unknown): Response {
  return { ok: true, status: 200, json: async () => ({ ok: true, data }) } as Response;
}

describe("roles settings view", () => {
  it("lists eight roles with different avatars and opens the selected role's raw files", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => responseOf(catalog)));
    const { container } = render(<RolesView />);

    await screen.findByRole("heading", { name: "角色" });
    const list = screen.getByLabelText("角色列表");
    const buttons = within(list).getAllByRole("button");
    expect(buttons).toHaveLength(8);
    for (const definition of ROLE_DEFINITIONS) {
      expect(within(list).getByRole("button", { name: new RegExp(definition.name) })).toBeInTheDocument();
    }
    const avatars = Array.from(container.querySelectorAll(".se-roles__list .se-role-avatar"));
    expect(avatars.map((avatar) => avatar.getAttribute("data-role"))).toEqual(ROLE_DEFINITIONS.map((role) => role.code));
    expect(new Set(avatars.map((avatar) => avatar.innerHTML)).size).toBe(8);
    expect(within(list).getByRole("button", { name: /产品经理/ })).toHaveAttribute("aria-pressed", "true");

    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("pm", "role.yaml"));
    fireEvent.click(within(list).getByRole("button", { name: /架构师/ }));
    expect(screen.getByRole("heading", { name: "架构师" })).toBeInTheDocument();
    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("architect", "role.yaml"));

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([...ROLE_FILES]);
    fireEvent.click(screen.getByRole("tab", { name: "prompt.md" }));
    expect(screen.getByRole("tab", { name: "prompt.md" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("architect", "prompt.md"));

    fireEvent.click(within(list).getByRole("button", { name: /编码者/ }));
    expect(screen.getByRole("tab", { name: "role.yaml" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("coder", "role.yaml"));
  });

  it("shows a read error and retries on request", async () => {
    const fetchMock = vi.fn()
      .mockRejectedValueOnce(new Error("本机服务没有响应"))
      .mockResolvedValueOnce(responseOf(catalog));
    vi.stubGlobal("fetch", fetchMock);
    render(<RolesView />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("角色配置读取失败");
    fireEvent.click(within(alert).getByRole("button", { name: "重试" }));
    await screen.findByRole("heading", { name: "角色" });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("pm", "role.yaml"));
  });
});

describe("roles navigation", () => {
  it("adds a separate settings-group entry with its own icon and opens through the shell", async () => {
    const checked = validateRegistry({ modules: workbenchModules, capabilities: ["settings:read"] });
    expect(checked.ok).toBe(true);
    if (!checked.ok) return;
    const context = createCapabilityContext(["settings:read"]);
    const settingsEntries = listNavigation(checked.registry, context).filter((entry) => entry.group === "settings");
    expect(settingsEntries.map((entry) => [entry.moduleId, entry.viewId, entry.title])).toEqual([
      ["app-settings", "preferences", "设置与诊断"],
      ["app-settings", "roles", "角色"],
    ]);
    expect(settingsEntries[0].icon).not.toEqual(settingsEntries[1].icon);
    expect(listNavigation(checked.registry, createCapabilityContext([])).some((entry) => entry.group === "settings")).toBe(false);
    const registry = checked.registry;

    vi.stubGlobal("fetch", vi.fn(async () => responseOf(catalog)));
    function ShellHarness() {
      const [location, setLocation] = useState<NavigationLocation>({ moduleId: "app-settings", viewId: "roles" });
      return (
        <AppShell
          registry={registry}
          navigation={{ location, navigate: setLocation }}
          capabilities={context}
          appName="Software Engine"
          subtitle="TEST"
        />
      );
    }
    render(<ShellHarness />);
    const navigation = screen.getByRole("navigation", { name: "主导航" });
    const roleNav = within(navigation).getByRole("button", { name: "角色" });
    const settingsNav = within(navigation).getByRole("button", { name: "设置与诊断" });
    expect(roleNav).toHaveAttribute("aria-current", "page");
    expect(roleNav.querySelector("svg")?.innerHTML).not.toBe(settingsNav.querySelector("svg")?.innerHTML);
    await screen.findByRole("heading", { name: "角色" });
    expect(screen.getByRole("tabpanel").textContent).toBe(contentOf("pm", "role.yaml"));
  });
});
