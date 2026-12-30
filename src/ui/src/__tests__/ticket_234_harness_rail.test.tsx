import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createCapabilityContext, validateRegistry } from "../core/registry";
import type { RegistryInput } from "../core/registry";
import { AppShell, CURRENT_HARNESSES } from "../shell";
import type { ConnectedHarness, NavigationContext } from "../shell";

function emptyRegistry() {
  const input: RegistryInput = { capabilities: [], modules: [] };
  const result = validateRegistry(input);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.registry;
}

function renderShell(harnesses?: readonly ConnectedHarness[]) {
  const navigation: NavigationContext = {
    location: { moduleId: "missing", viewId: "missing" },
    navigate: vi.fn(),
  };
  return render(
    <AppShell
      registry={emptyRegistry()}
      navigation={navigation}
      capabilities={createCapabilityContext([])}
      {...(harnesses === undefined ? {} : { harnesses })}
    />,
  );
}

afterEach(cleanup);

describe("#234 connected harness rail", () => {
  it("publishes the connected Claude harness from the shell entry", () => {
    expect(CURRENT_HARNESSES).toEqual([{ id: "claude", name: "Claude Code", brand: "claude" }]);
    expect(Object.isFrozen(CURRENT_HARNESSES)).toBe(true);
    expect(Object.isFrozen(CURRENT_HARNESSES[0])).toBe(true);
  });

  it("omits the rail when the host has no connected harnesses", () => {
    renderShell();
    expect(screen.queryByRole("heading", { name: "已接入 Harness" })).not.toBeInTheDocument();
    expect(document.querySelector(".se-shell__harnesses")).toBeNull();
  });

  it("shows each host-supplied harness with the official light, dark and collapsed marks", () => {
    const harnesses: readonly ConnectedHarness[] = [
      CURRENT_HARNESSES[0]!,
      { id: "claude-review", name: "Claude Code Review", brand: "claude" },
    ];
    renderShell(harnesses);
    const rail = screen.getByRole("region", { name: "已接入 Harness" });
    expect(within(rail).queryByText("02")).not.toBeInTheDocument();
    expect(within(rail).queryByRole("heading", { name: "已接入 Harness" })).not.toBeInTheDocument();
    const list = within(rail).getByRole("list", { name: "已接入的外部 Harness" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items.map((item) => item.getAttribute("title"))).toEqual([
      "Claude Code · 已接入",
      "Claude Code Review · 已接入",
    ]);
    for (const [index, name] of ["Claude Code", "Claude Code Review"].entries()) {
      const mark = within(items[index]!).getByRole("img", { name: `${name} 官方标志` });
      const images = Array.from(mark.querySelectorAll("img"));
      expect(images).toHaveLength(3);
      expect(images.every((image) => image.getAttribute("alt") === "")).toBe(true);
      expect(images[0]!.getAttribute("src")).toMatch(/claude-icon-rounded.*\.svg$/);
      expect(images[1]!.getAttribute("src")).toMatch(/claude-code-logo-slate.*\.png$/);
      expect(images[2]!.getAttribute("src")).toMatch(/claude-code-logo-ivory.*\.png$/);
    }
    const app = screen.getByTestId("app");
    fireEvent.click(screen.getByRole("button", { name: "折叠侧栏" }));
    expect(app).toHaveAttribute("data-sidebar-open", "false");
    expect(screen.getByRole("region", { name: "已接入 Harness" })).toBeInTheDocument();
    expect(within(rail).getAllByRole("img", { name: /官方标志$/ })).toHaveLength(2);
  });
});
