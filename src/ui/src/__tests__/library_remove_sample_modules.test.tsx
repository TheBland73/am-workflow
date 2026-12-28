/// <reference types="vite/client" />
/**
 * The resource library exposes the real application entries and omits the two
 * bundled demonstration modules. Covers only public package-root entries.
 */
import { useMemo, useState } from "react";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import {
  createCapabilityContext,
  listCommands,
  listNavigation,
  validateRegistry,
} from "../core/registry";
import type { CapabilityId, NavigationLocation } from "../core/registry";
import type { NavigationContext } from "../shell";
import { runModules, workbenchModules } from "../modules";
import { AppShell } from "../shell";

const capabilities: readonly CapabilityId[] = ["run:read", "settings:read"];

const productionSources = import.meta.glob("../**/*.{ts,tsx,css}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

function ProductionShell() {
  const [location, setLocation] = useState<NavigationLocation>({ moduleId: "app-home", viewId: "home" });
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate: setLocation }), [location]);
  const activeCapabilities = useMemo(() => createCapabilityContext(capabilities), []);
  const registry = useMemo(() => {
    const result = validateRegistry({ modules: workbenchModules, capabilities });
    if (!result.ok) throw new Error(JSON.stringify(result.errors));
    return result.registry;
  }, []);
  return (
    <AppShell
      registry={registry}
      navigation={navigation}
      capabilities={activeCapabilities}
      appName="验收工作台"
      subtitle="PRODUCTION MODULE AGGREGATE"
    />
  );
}

afterEach(() => {
  cleanup();
});

describe("resource library excludes demonstration modules", () => {
  it("registers only the real application modules and keeps run contributions unchanged", () => {
    expect(workbenchModules.map((module) => [module.id, module.order])).toEqual([
      ["app-home", 5],
      ["app-start", 10],
      ["app-settings", 15],
    ]);
    expect(runModules.map((module) => module.id)).toEqual(["run-overview", "evaluation", "evidence"]);
    expect([...workbenchModules, ...runModules].map((module) => module.id)).not.toEqual(
      expect.arrayContaining(["sample-alpha", "sample-beta"]),
    );
  });

  it("renders and resolves the real entries without exposing either sample", () => {
    const registryResult = validateRegistry({ modules: workbenchModules, capabilities });
    expect(registryResult.ok).toBe(true);
    if (!registryResult.ok) return;
    const context = createCapabilityContext(capabilities);
    const navigationEntries = listNavigation(registryResult.registry, context);
    expect(navigationEntries.map((entry) => entry.title)).toEqual(["首页", "设置与诊断", "角色"]);
    expect(listCommands(registryResult.registry, context).map((entry) => entry.id)).toEqual([
      "app-home.open",
      "app-start.open",
      "app-settings.open",
    ]);

    render(<ProductionShell />);
    const navigation = screen.getByRole("navigation", { name: "主导航" });
    expect(within(navigation).getByRole("button", { name: "首页" })).toHaveAttribute("aria-current", "page");
    expect(within(navigation).getByRole("button", { name: "设置与诊断" })).toBeInTheDocument();
    expect(within(navigation).getByRole("button", { name: "角色" })).toBeInTheDocument();
    expect(within(navigation).queryByText(/示例\s*(?:Alpha|Beta)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/sample-(?:alpha|beta)/)).not.toBeInTheDocument();
  });

  it("leaves no demonstration module references in production UI sources", () => {
    const entries = Object.entries(productionSources).filter(([file]) => !file.includes("/__tests__/"));
    expect(entries.length).toBeGreaterThan(0);
    for (const [file, source] of entries) {
      expect(source, file).not.toMatch(/sample-(?:alpha|beta)|示例\s*(?:Alpha|Beta)|\?suite=builtin|sampleAlphaModule|sampleBetaModule/);
    }
  });
});
