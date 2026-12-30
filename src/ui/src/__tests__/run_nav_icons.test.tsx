import { isValidElement, type ReactElement } from "react";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { createCapabilityContext, listNavigation, validateRegistry } from "../core/registry";
import { workbenchRunModules } from "../modules";
import { interventionsModule } from "../modules/interventions";
import { AppShell } from "../shell";

afterEach(cleanup);

const iconByLabel = [
  ["概览", "overview"],
  ["待处理", "pending"],
  ["评价档案", "evaluation"],
  ["流程", "flow"],
  ["证据", "evidence"],
  ["用量与成本", "layers"],
] as const;

describe("run navigation icons", () => {
  it("declares a distinct semantic icon for each of the six run entries", () => {
    const checked = validateRegistry({
      modules: [...workbenchRunModules, interventionsModule],
      capabilities: ["run:read", "run:control"],
    });
    expect(checked.ok).toBe(true);
    if (!checked.ok) return;

    const entries = listNavigation(checked.registry, createCapabilityContext(["run:read", "run:control"]))
      .filter((entry) => entry.group === "run");
    expect(entries.map((entry) => [entry.moduleId, entry.title])).toEqual([
      ["run-overview", "概览"],
      ["interventions", "待处理"],
      ["evaluation", "评价档案"],
      ["flow", "流程"],
      ["evidence", "证据"],
      ["usage", "用量与成本"],
    ]);
    const glyphNames = entries.map((entry) => {
      expect(isValidElement(entry.icon)).toBe(true);
      return (entry.icon as ReactElement<{ name?: string }>).props.name;
    });
    expect(glyphNames).toEqual(iconByLabel.map(([, glyph]) => glyph));
  });

  it("renders six different SVG drawings in the shell instead of the shared play fallback", () => {
    const checked = validateRegistry({
      modules: [...workbenchRunModules, interventionsModule],
      capabilities: ["run:read", "run:control"],
    });
    expect(checked.ok).toBe(true);
    if (!checked.ok) return;

    const capabilities = createCapabilityContext(["run:read", "run:control"]);
    render(
      <AppShell
        registry={checked.registry}
        navigation={{ location: { moduleId: "unavailable", viewId: "unavailable" }, navigate: () => undefined }}
        capabilities={capabilities}
        appName="Software Engine"
        subtitle="TEST"
      />,
    );

    const navigation = screen.getByRole("navigation", { name: "主导航" });
    const drawings = iconByLabel.map(([label, glyph]) => {
      const button = within(navigation).getByRole("button", { name: label });
      const svg = button.querySelector<SVGSVGElement>(".se-shell__nav-icon svg");
      expect(svg).not.toBeNull();
      expect(svg?.getAttribute("data-glyph")).toBe(glyph);
      return svg?.innerHTML ?? "";
    });
    expect(new Set(drawings).size).toBe(6);
    expect(drawings.every((drawing) => !drawing.includes('r="9"'))).toBe(true);
  });
});
