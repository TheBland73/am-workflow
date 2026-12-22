#!/usr/bin/env python3
"""Independent runtime verification for ticket #97 (generic run workbench shell).

The verifier renders the real shell through the real application bootstrap and
through a real temporary Vite module graph. It never invokes internal pure
helpers as acceptance evidence and never reads production source as evidence.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time


REPO = Path(os.environ.get("SE_VERIFY_REPO") or Path(__file__).resolve().parents[2]).resolve()
UI = REPO / "src" / "ui"
TOKEN = secrets.token_hex(6)
RUN_ID = f"verify97-{TOKEN}"
VITEST_FILTER = f"ticket_97_verify_{TOKEN}"
PROBE_FILTER = f"ticket_97_build_probe_{TOKEN}"


def base_env() -> dict[str, str]:
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    env["FORCE_COLOR"] = "0"
    env["CI"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run(command: list[str], cwd: Path, label: str, env: dict[str, str] | None = None) -> int:
    print(f"\n$ [{label}] {subprocess.list2cmdline(command)}", flush=True)
    print(f"  cwd: {cwd}", flush=True)
    started = time.monotonic()
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        env=env or base_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
    print(
        f"  [{label}] exit={completed.returncode} elapsed={time.monotonic() - started:.2f}s",
        flush=True,
    )
    return completed.returncode


VITEST_SPEC = r"""
import { writeFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, describe, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import React, { lazy } from "react";
import type { ModuleContext, ModuleManifest, ViewContribution } from "../core/registry/types";
import { createCapabilityContext } from "../core/registry/capabilities";
import { validateRegistry } from "../core/registry/validate";
import { AppShell } from "../shell/AppShell";
import { RunWorkbench } from "../workbench/RunWorkbench";

const TOKEN = __TOKEN__;
const RUN_ID = __RUN_ID__;
const REPORT_PATH = __REPORT_PATH__;

const audit = { checks: 0, passed: [] as string[], failed: [] as string[] };

function check(condition: unknown, id: string, detail: string): void {
  if (!condition) {
    audit.failed.push(id);
    throw new Error(`[FAIL] ${id} :: ${detail}`);
  }
  audit.checks += 1;
  audit.passed.push(id);
  console.log(`[PASS] ${id} :: ${detail}`);
}

type CapturedRoot = { container: HTMLElement; root: { unmount: () => void } };
const captured: { roots: CapturedRoot[] } = vi.hoisted(() => ({ roots: [] }));

vi.mock("react-dom/client", async () => {
  const actual = await vi.importActual<typeof import("react-dom/client")>("react-dom/client");
  return {
    ...actual,
    createRoot(container: HTMLElement, options?: unknown) {
      const root = actual.createRoot(container, options as never);
      if (container.hasAttribute("data-verify97-root")) {
        captured.roots.push({ container, root });
      }
      return root;
    },
  };
});

function clearBootstrap(): void {
  for (const item of captured.roots.splice(0)) {
    try {
      item.root.unmount();
    } catch {
      // A failed mount may have no mounted root to unmount.
    }
    item.container.remove();
  }
  document.body.replaceChildren();
}

let originalMatchMedia: PropertyDescriptor | undefined;
let originalThemeMarker: string | null = null;
let originalThemePreference: string | null = null;
let originalColorScheme = "";

function installMedia(initialDark: boolean) {
  const listeners = new Set<EventListenerOrEventListenerObject>();
  const query = {
    matches: initialDark,
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addEventListener(type: string, listener: EventListenerOrEventListenerObject) {
      if (type === "change") listeners.add(listener);
    },
    removeEventListener(type: string, listener: EventListenerOrEventListenerObject) {
      if (type === "change") listeners.delete(listener);
    },
    addListener(listener: EventListenerOrEventListenerObject) {
      listeners.add(listener);
    },
    removeListener(listener: EventListenerOrEventListenerObject) {
      listeners.delete(listener);
    },
    dispatchEvent() {
      return true;
    },
  };
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn(() => query),
  });
  return {
    listeners,
    setDark(dark: boolean) {
      query.matches = dark;
      const event = { matches: dark, media: query.media } as MediaQueryListEvent;
      for (const listener of [...listeners]) {
        if (typeof listener === "function") listener(event);
        else listener.handleEvent(event);
      }
    },
  };
}

function probeModule(
  prefix: string,
  loads: string[],
  order: number,
  withNav: boolean,
): ModuleManifest {
  const id = `${prefix}-${TOKEN}`;
  const viewId = `${id}.home`;
  const title = `${prefix === "alpha" ? "甲" : "乙"}·${TOKEN}`;
  const RenderView: ViewContribution["component"] = lazy(async () => {
    loads.push(id);
    return {
      default: ({ context }: { context: any }) => (
        <section data-testid="probe-view" data-probe-id={id}>
          <output data-testid="probe-output">
            {`${id}|${viewId}|${context.location.moduleId}|${context.location.viewId}|${context.location.runId ?? ""}|${TOKEN}`}
          </output>
        </section>
      ),
    };
  }) as ViewContribution["component"];
  const manifest: ModuleManifest = {
    id,
    title,
    scope: "run",
    order,
    requires: [],
    views: [{ id: viewId, title: `${title} view`, component: RenderView }],
  };
  if (withNav) {
    manifest.nav = { viewId, group: "run", label: title };
  }
  return manifest;
}

function expectedOutput(module: ModuleManifest, runId: string | null): string {
  return `${module.id}|${module.views[0].id}|${module.id}|${module.views[0].id}|${runId ?? ""}|${TOKEN}`;
}

function gatedModule(prefix: string, requires: readonly string[], loads: string[], order: number): ModuleManifest {
  const id = `${prefix}-${TOKEN}`;
  const viewId = `${id}.home`;
  const title = `${prefix}·${TOKEN}`;
  const GatedView: ViewContribution["component"] = lazy(async () => {
    loads.push(id);
    return {
      default: ({ context }: { context: ModuleContext }) => (
        <section data-testid="gated-view" data-module-id={id}>
          <output data-testid="gated-output">
            {`${id}|${context.location.runId ?? ""}|${context.capabilities.active.join(",")}|${TOKEN}`}
          </output>
        </section>
      ),
    };
  }) as ViewContribution["component"];
  return {
    id,
    title,
    scope: "run",
    order,
    requires: [...requires],
    views: [{ id: viewId, title: `${title} view`, component: GatedView }],
    nav: { viewId, group: "run", label: title },
  };
}

function failingModule(prefix: string, loads: string[], order: number): ModuleManifest {
  const id = `${prefix}-${TOKEN}`;
  const viewId = `${id}.home`;
  const title = `${prefix}·${TOKEN}`;
  const BrokenView: ViewContribution["component"] = lazy(async () => {
    loads.push(id);
    return {
      default: () => { throw new Error(`verify97-boom-${TOKEN}`); },
    };
  }) as ViewContribution["component"];
  return {
    id,
    title,
    scope: "run",
    order,
    requires: [],
    views: [{ id: viewId, title: `${title} view`, component: BrokenView }],
    nav: { viewId, group: "run", label: title },
  };
}

function resetUrl(url: string): void {
  window.history.replaceState(null, "", url);
}

async function bootMain(url: string): Promise<HTMLElement> {
  clearBootstrap();
  resetUrl(url);
  // The real bootstrap creates its own React root, outside Testing Library's act scope.
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = false;
  const root = document.createElement("div");
  root.id = "root";
  root.setAttribute("data-verify97-root", TOKEN);
  document.body.appendChild(root);
  vi.resetModules();
  await import("../main");
  return root;
}

async function waitForSelector(container: ParentNode, selector: string, timeout = 8000): Promise<Element | null> {
  const deadline = Date.now() + timeout;
  do {
    const found = container.querySelector(selector);
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 25));
  } while (Date.now() < deadline);
  return null;
}

async function waitUntil(predicate: () => boolean, timeout = 5000): Promise<boolean> {
  const deadline = Date.now() + timeout;
  do {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 25));
  } while (Date.now() < deadline);
  return predicate();
}

function notFoundFetch() {
  return vi.fn(async () => ({
    ok: false,
    status: 404,
    text: async () => JSON.stringify({ ok: false, error: { code: "NOT_FOUND", message: "verify fixture" } }),
  }));
}

// Non-run URLs now belong to the host settings application.  Give that real
// bootstrap just enough valid host data to render its default settings view;
// unrelated optional panels still receive honest 404 envelopes.
function settingsFetch() {
  return vi.fn(async (input: unknown) => {
    const path = String(input);
    if (path === "/api/capabilities") {
      return { ok: true, status: 200, json: async () => ({ ok: true, data: { items: [{ id: "settings:read", active: true }] } }) };
    }
    if (path === "/api/settings") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          data: {
            settings: { schemaVersion: 1, theme: "system", uiScale: "100", reduceMotion: "system" },
            status: "defaults",
            warning: null,
          },
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({ ok: false, error: { code: "NOT_FOUND", message: "verify fixture" } }) };
  });
}

describe("ticket_97 independent runtime acceptance", () => {
  it("__PROBE_FILTER__: shell, lazy tabs, real input navigation, fallback, theme", async () => {
    const loads: string[] = [];
    const alpha = probeModule("alpha", loads, 20, true);
    const beta = probeModule("beta", loads, 10, false);
    resetUrl(`/runs/${RUN_ID}`);
    const view = render(<RunWorkbench runId={RUN_ID} modules={[alpha, beta]} initialTheme="light" />);
    const nav = await screen.findByRole("navigation", { name: "运行内导航" });
    let buttons = within(nav).getAllByRole("button");
    check(buttons.length === 2, "shell.module_contributions_generate_tabs", "two registered modules -> two real tab buttons");
    check(
      buttons[0].textContent?.includes(beta.title) && buttons[1].textContent?.includes(alpha.title),
      "shell.tabs_follow_module_order",
      `order 10 before order 20: ${buttons.map((b) => b.textContent).join(" | ")}`,
    );
    check(
      buttons[0].getAttribute("aria-current") === "page" && buttons[1].getAttribute("aria-current") === null,
      "shell.initial_active_tab",
      "first ordered module is marked aria-current=page",
    );
    const firstOutput = await screen.findByTestId("probe-output");
    check(firstOutput.textContent === expectedOutput(beta, RUN_ID), "shell.run_context_reaches_lazy_view", firstOutput.textContent ?? "");
    check(view.container.querySelector(".se-shell") !== null, "shell.real_app_shell_dom_rendered", ".se-shell exists");
    check(
      loads.length === 1 && loads[0] === beta.id,
      "lazy.inactive_module_not_loaded_on_first_render",
      `loads=${JSON.stringify(loads)}`,
    );

    fireEvent.click(buttons[1]);
    await waitFor(() => {
      if (screen.getByTestId("probe-output").textContent !== expectedOutput(alpha, RUN_ID)) throw new Error("lazy alpha view not rendered");
    });
    buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(
      buttons[1].getAttribute("aria-current") === "page" && buttons[0].getAttribute("aria-current") === null,
      "tabs.real_click_selects_module",
      "alpha tab active after genuine DOM click event",
    );
    check(
      loads.length === 2 && loads[0] === beta.id && loads[1] === alpha.id,
      "lazy.module_loaded_on_demand",
      `loads=${JSON.stringify(loads)}`,
    );
    let url = new URL(window.location.href);
    check(
      url.pathname === `/runs/${RUN_ID}` && url.searchParams.get("tab") === alpha.id,
      "tabs.click_navigates_requested_subview",
      `history=${url.pathname}${url.search}`,
    );

    fireEvent.click(buttons[0]);
    await waitFor(() => {
      if (screen.getByTestId("probe-output").textContent !== expectedOutput(beta, RUN_ID)) throw new Error("lazy beta view not restored");
    });
    buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    url = new URL(window.location.href);
    check(
      url.pathname === `/runs/${RUN_ID}` && url.searchParams.get("tab") === null && buttons[0].getAttribute("aria-current") === "page",
      "tabs.return_to_default_preserves_run_identity",
      `history=${url.pathname}${url.search}`,
    );
    check(
      loads.length === 2 && loads.filter((entry) => entry === beta.id).length === 1,
      "lazy.resolved_module_reused_without_reload",
      `loads=${JSON.stringify(loads)}`,
    );
  });

  it("__PROBE_FILTER__: requested subroute and unknown-tab fallback", async () => {
    const loadsRequested: string[] = [];
    const alpha = probeModule("alpha", loadsRequested, 20, true);
    const beta = probeModule("beta", loadsRequested, 10, false);
    resetUrl(`/runs/${RUN_ID}?tab=${encodeURIComponent(alpha.id)}`);
    const requested = render(<RunWorkbench runId={RUN_ID} modules={[alpha, beta]} initialTheme="light" />);
    const output = await screen.findByTestId("probe-output");
    check(output.textContent === expectedOutput(alpha, RUN_ID), "subroute.requested_tab_renders_its_lazy_view", output.textContent ?? "");
    check(
      loadsRequested.length === 1 && loadsRequested[0] === alpha.id,
      "subroute.only_requested_lazy_module_loaded",
      `loads=${JSON.stringify(loadsRequested)}`,
    );
    let buttons = within(requested.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(buttons[1].getAttribute("aria-current") === "page", "subroute.requested_tab_marked_active", "alpha active while order-10 beta is first");
    requested.unmount();
    loadsRequested.length = 0;

    resetUrl(`/runs/${RUN_ID}?tab=${encodeURIComponent(alpha.views[0].id)}`);
    const byViewId = render(<RunWorkbench runId={RUN_ID} modules={[beta, alpha]} initialTheme="light" />);
    const viewIdOutput = await screen.findByTestId("probe-output");
    buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(
      viewIdOutput.textContent === expectedOutput(alpha, RUN_ID)
        && buttons[1].getAttribute("aria-current") === "page",
      "subroute.known_view_id_also_selects_contributed_lazy_view",
      `requested=${alpha.views[0].id}; output=${viewIdOutput.textContent}`,
    );
    byViewId.unmount();
    loadsRequested.length = 0;

    resetUrl(`/runs/${RUN_ID}?tab=ghost-${TOKEN}`);
    render(<RunWorkbench runId={RUN_ID} modules={[beta, alpha]} initialTheme="light" />);
    const fallbackOutput = await screen.findByTestId("probe-output");
    check(
      fallbackOutput.textContent === expectedOutput(beta, RUN_ID) && loadsRequested.length === 1 && loadsRequested[0] === beta.id,
      "fallback.unknown_tab_renders_first_available_lazy_view",
      `loads=${JSON.stringify(loadsRequested)} output=${fallbackOutput.textContent}`,
    );
    buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(
      buttons[0].getAttribute("aria-current") === "page" && buttons.every((b) => !b.textContent?.includes(`ghost-${TOKEN}`)),
      "fallback.unknown_tab_has_no_dead_tab_or_blank_state",
      "no ghost tab exists; first available module is visibly active",
    );
  });

  it("__PROBE_FILTER__: theme buttons apply preferences and system watcher disposal", async () => {
    const media = installMedia(false);
    const loads: string[] = [];
    const themed = probeModule("theme", loads, 1, true);
    resetUrl(`/runs/${RUN_ID}`);
    const view = render(<RunWorkbench runId={RUN_ID} modules={[themed]} initialTheme="light" />);
    await screen.findByTestId("probe-output");
    const root = document.documentElement;
    check(
      root.dataset.theme === "light" && root.dataset.themePreference === "light" && root.style.colorScheme === "light",
      "theme.initial_light_applied",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}, colorScheme=${root.style.colorScheme}`,
    );
    check(screen.getByRole("button", { name: "浅色" }).getAttribute("aria-pressed") === "true", "theme.light_control_reflects_state", "浅色 aria-pressed=true");

    fireEvent.click(screen.getByRole("button", { name: "深色" }));
    check(
      root.dataset.theme === "dark" && root.dataset.themePreference === "dark" && root.style.colorScheme === "dark",
      "theme.dark_click_applied",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}, colorScheme=${root.style.colorScheme}`,
    );
    check(screen.getByRole("button", { name: "深色" }).getAttribute("aria-pressed") === "true", "theme.dark_control_reflects_state", "深色 aria-pressed=true");

    fireEvent.click(screen.getByRole("button", { name: "浅色" }));
    check(
      root.dataset.theme === "light" && root.dataset.themePreference === "light" && root.style.colorScheme === "light",
      "theme.light_click_applied",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}`,
    );

    fireEvent.click(screen.getByRole("button", { name: "跟随系统" }));
    check(
      root.dataset.theme === "light" && root.dataset.themePreference === "system" && media.listeners.size === 1,
      "theme.system_subscribes_and_applies_current_media",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}, listeners=${media.listeners.size}`,
    );
    act(() => media.setDark(true));
    check(
      root.dataset.theme === "dark" && root.style.colorScheme === "dark",
      "theme.system_media_change_applied",
      `theme=${root.dataset.theme}, colorScheme=${root.style.colorScheme}`,
    );
    fireEvent.click(screen.getByRole("button", { name: "深色" }));
    check(
      root.dataset.theme === "dark" && root.dataset.themePreference === "dark" && media.listeners.size === 0,
      "theme.leaving_system_mode_disposes_media_watcher",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}, listeners=${media.listeners.size}`,
    );
    fireEvent.click(screen.getByRole("button", { name: "跟随系统" }));
    check(
      root.dataset.theme === "dark" && root.dataset.themePreference === "system" && media.listeners.size === 1,
      "theme.reentering_system_mode_restores_one_watcher",
      `theme=${root.dataset.theme}, preference=${root.dataset.themePreference}, listeners=${media.listeners.size}`,
    );
    view.unmount();
    check(media.listeners.size === 0, "theme.system_watcher_removed_on_unmount", `listeners=${media.listeners.size}`);
    root.dataset.theme = "dark";
    media.setDark(false);
    check(
      root.dataset.theme === "dark" && media.listeners.size === 0,
      "theme.disposed_watcher_ignores_later_media_change",
      `theme=${root.dataset.theme} remains after late media event; listeners=${media.listeners.size}`,
    );
  });

  it("__PROBE_FILTER__: navigatorless lazy module works in shell with no subnav by default", async () => {
    const loads: string[] = [];
    const solo = probeModule("solo", loads, 1, false);
    const validation = validateRegistry({ modules: [solo], capabilities: [] });
    check(validation.ok, "appshell.solo_fixture_registry_valid", "real validateRegistry accepts one navigatorless module");
    if (!validation.ok) return;
    const location = { moduleId: solo.id, viewId: solo.views[0].id };
    const capabilities = createCapabilityContext([]);
    const navigate = vi.fn();
    const view = render(
      <AppShell
        registry={validation.registry}
        navigation={{ location, navigate }}
        capabilities={capabilities}
        defaultInspectorOpen={false}
      />,
    );
    const output = await screen.findByTestId("probe-output");
    check(output.textContent === expectedOutput(solo, null), "appshell.generic_slot_carries_navigatorless_lazy_module", output.textContent ?? "");
    check(loads.length === 1 && loads[0] === solo.id, "appshell.slot_loads_contributed_lazy_view", `loads=${JSON.stringify(loads)}`);
    check(view.container.querySelector(".se-shell") !== null, "appshell.real_shell_rendered", ".se-shell exists");
    check(
      view.container.querySelector(".se-shell__subnav-slot") === null && screen.queryByRole("navigation", { name: "运行内导航" }) === null,
      "appshell.missing_subnav_contribution_renders_no_empty_navigation",
      "no .se-shell__subnav-slot and no 运行内导航 landmark",
    );
  });

  it("__PROBE_FILTER__: real main bootstrap /runs/:runId and unknown-tab recovery", async () => {
    installMedia(false);
    let fetchMock = notFoundFetch();
    vi.stubGlobal("fetch", fetchMock);
    let root = await bootMain(`/runs/${RUN_ID}?theme=dark`);
    let navigation = await waitForSelector(root, ".se-shell", 10000);
    check(navigation !== null, "bootstrap.runs_route_mounts_real_run_workbench", `/runs/${RUN_ID} reached .se-shell via main.tsx`);
    check(root.querySelector(".se-settings") === null, "bootstrap.runs_route_does_not_mount_settings_host", "settings view absent on /runs/:runId");
    const nav = await waitForSelector(root, 'nav[aria-label="运行内导航"]', 5000);
    check(nav !== null, "bootstrap.real_run_module_contributed_subnav", "运行内导航 rendered from registered run modules");
    if (nav) {
      const buttons = within(nav as HTMLElement).getAllByRole("button");
      check(
        buttons.length === 1 && Boolean(buttons[0].textContent?.includes("运行概览")) && buttons[0].getAttribute("aria-current") === "page",
        "bootstrap.actual_run_overview_contribution_selected",
        `tabs=${buttons.map((b) => b.textContent).join(" | ")}`,
      );
    }
    const lazyMarker = await waitForSelector(root, ".ov-loading, .ov-page", 10000);
    check(lazyMarker !== null, "bootstrap.real_registered_lazy_component_executed", "run-overview lazy view rendered its loading/page DOM through real registry");
    const madeRequest = await waitUntil(
      () => fetchMock.mock.calls.some((call: unknown[]) => String(call[0]).includes(`/api/runs/${RUN_ID}/data/`)),
      5000,
    );
    check(madeRequest, "bootstrap.real_lazy_view_uses_run_scoped_data_port", `fetch calls=${fetchMock.mock.calls.length}`);
    check(
      document.documentElement.dataset.theme === "dark" && document.documentElement.dataset.themePreference === "dark",
      "bootstrap.theme_query_reaches_document",
      `theme=${document.documentElement.dataset.theme}, preference=${document.documentElement.dataset.themePreference}`,
    );
    check(window.location.pathname === `/runs/${RUN_ID}`, "bootstrap.run_identity_retained_in_url", window.location.pathname);

    fetchMock = notFoundFetch();
    vi.stubGlobal("fetch", fetchMock);
    root = await bootMain(`/runs/${RUN_ID}?tab=missing-${TOKEN}&theme=light`);
    navigation = await waitForSelector(root, ".se-shell", 10000);
    check(navigation !== null && root.querySelector(".se-settings") === null, "bootstrap.unknown_query_tab_still_mounts_run_workbench", "run workbench, not the settings host");
    const fallbackNav = await waitForSelector(root, 'nav[aria-label="运行内导航"]', 5000);
    if (fallbackNav) {
      const buttons = within(fallbackNav as HTMLElement).getAllByRole("button");
      check(
        buttons.length === 1 && Boolean(buttons[0].textContent?.includes("运行概览")) && buttons[0].getAttribute("aria-current") === "page",
        "bootstrap.real_unknown_tab_falls_back_to_available_tab",
        `tabs=${buttons.map((b) => b.textContent).join(" | ")}`,
      );
    } else {
      check(false, "bootstrap.real_unknown_tab_falls_back_to_available_tab", "navigation landmark missing");
    }
    const fallbackMarker = await waitForSelector(root, ".ov-loading, .ov-page", 10000);
    check(
      fallbackMarker !== null,
      "bootstrap.real_unknown_tab_renders_lazy_view_instead_of_blank_or_dead_view",
      "fallback view executed and rendered its DOM",
    );
    check(
      document.documentElement.dataset.theme === "light" && document.documentElement.dataset.themePreference === "light",
      "bootstrap.fallback_keeps_requested_theme_applied",
      `theme=${document.documentElement.dataset.theme}, preference=${document.documentElement.dataset.themePreference}`,
    );

    fetchMock = notFoundFetch();
    vi.stubGlobal("fetch", fetchMock);
    const aliasRunId = `alias97-${TOKEN}`;
    root = await bootMain(`/run/${aliasRunId}?theme=dark`);
    navigation = await waitForSelector(root, ".se-shell", 10000);
    check(
      navigation !== null && root.querySelector(".se-settings") === null,
      "bootstrap.singular_run_alias_mounts_real_run_workbench",
      `/run/${aliasRunId} reached .se-shell and did not mount the settings host`,
    );
    const aliasNav = await waitForSelector(root, 'nav[aria-label="运行内导航"]', 5000);
    check(aliasNav !== null, "bootstrap.singular_run_alias_uses_registered_run_module_nav", "运行内导航 rendered on /run/:runId");
    const aliasMarker = await waitForSelector(root, ".ov-loading, .ov-page", 10000);
    check(aliasMarker !== null, "bootstrap.singular_run_alias_executes_real_lazy_module", "run-overview lazy view rendered through the alias route");
    const aliasRequest = await waitUntil(
      () => fetchMock.mock.calls.some((call: unknown[]) => String(call[0]).includes(`/api/runs/${aliasRunId}/data/`)),
      5000,
    );
    check(aliasRequest, "bootstrap.singular_run_alias_preserves_run_identity_for_lazy_module", `lazy data port requested /api/runs/${aliasRunId}/data/...`);
    check(
      document.documentElement.dataset.theme === "dark" && window.location.pathname === `/run/${aliasRunId}`,
      "bootstrap.singular_run_alias_keeps_url_and_requested_theme",
      `pathname=${window.location.pathname}, theme=${document.documentElement.dataset.theme}`,
    );
  });

  it("__PROBE_FILTER__: non-run and malformed run paths retain the host settings flow", async () => {
    installMedia(false);
    const paths = ["/", "/runs", "/runs/a/b", `/projects/${TOKEN}`, "/run", "/run/", "/run/a/b", `/run/not%20valid-${TOKEN}`];
    for (let index = 0; index < paths.length; index += 1) {
      const path = paths[index];
      const fetchMock = settingsFetch();
      vi.stubGlobal("fetch", fetchMock);
      const root = await bootMain(path);
      const settingsView = await waitForSelector(root, ".se-settings", 8000);
      const heading = settingsView?.querySelector("h1")?.textContent?.trim() ?? "";
      const activeItem = root.querySelector('.se-shell__navigation [aria-current="page"]')?.textContent?.trim() ?? "";
      check(
        settingsView !== null && heading === "设置与诊断" && activeItem.includes("设置与诊断"),
        `bootstrap.non_run_host_settings_rendered_${index}`,
        `${path} -> settings view and active 设置与诊断 navigation`,
      );
      const runRequests = fetchMock.mock.calls.filter((call: unknown[]) => String(call[0]).includes("/api/runs/"));
      const runSurfaces = root.querySelectorAll(
        'nav[aria-label="运行内导航"], .se-shell__subnav-slot, form[aria-label="切换运行"], .run-switch',
      ).length;
      check(
        runSurfaces === 0 && runRequests.length === 0 && !(root.textContent ?? "").includes(TOKEN),
        `bootstrap.non_run_not_run_workbench_${index}`,
        `${path} -> no run subnav/switcher/slot, no run-scoped API request, no run token in DOM`,
      );
      const pathsCalled = fetchMock.mock.calls.map((call: unknown[]) => String(call[0]));
      check(
        pathsCalled.includes("/api/capabilities") && pathsCalled.includes("/api/settings"),
        `bootstrap.non_run_host_apis_owned_${index}`,
        `${path} -> host called ${JSON.stringify([...new Set(pathsCalled)])}`,
      );
    }
  });

  it("__PROBE_FILTER__: host capabilities gate modules, lazy loaders and fallback", async () => {
    const mountPublic = await import("../workbench/mount");
    const host = mountPublic.HOST_RUN_CAPABILITIES;
    check(
      Object.isFrozen(host) && host.length === 1 && host[0] === "run:read",
      "capability.host_grants_only_run_read",
      `HOST_RUN_CAPABILITIES=${JSON.stringify(host)}, frozen=${Object.isFrozen(host)}`,
    );

    const loads: string[] = [];
    const gated = gatedModule("gated", ["run:read"], loads, 5);
    const plain = gatedModule("plain", [], loads, 10);
    resetUrl(`/runs/${RUN_ID}?tab=${encodeURIComponent(gated.id)}`);
    let view = render(
      <RunWorkbench runId={RUN_ID} modules={[gated, plain]} initialTheme="light" activeCapabilities={[]} />,
    );
    const output = await screen.findByTestId("gated-output");
    let buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(
      buttons.length === 1 && buttons[0].getAttribute("data-module-id") === plain.id && buttons[0].getAttribute("aria-current") === "page",
      "capability.disabled_module_hidden_and_requested_gated_falls_back",
      `tabs=${buttons.map((button) => button.getAttribute("data-module-id")).join(",")}`,
    );
    check(
      loads.length === 1 && loads[0] === plain.id,
      "capability.unauthorized_lazy_loader_remains_dormant",
      `loads=${JSON.stringify(loads)}; gated=${gated.id}`,
    );
    check(
      output.closest("[data-module-id]")?.getAttribute("data-module-id") === plain.id
        && output.textContent === `${plain.id}|${RUN_ID}||${TOKEN}`,
      "capability.fallback_view_receives_only_active_capabilities",
      output.textContent ?? "",
    );
    view.unmount();
    loads.length = 0;

    resetUrl(`/runs/${RUN_ID}?tab=${encodeURIComponent(gated.id)}`);
    view = render(
      <RunWorkbench runId={RUN_ID} modules={[plain, gated]} initialTheme="light" activeCapabilities={["run:read"]} />,
    );
    const grantedOutput = await screen.findByTestId("gated-output");
    buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
    check(
      grantedOutput.textContent === `${gated.id}|${RUN_ID}|run:read|${TOKEN}`
        && loads.length === 1 && loads[0] === gated.id,
      "capability.granted_module_renders_with_run_identity",
      `${grantedOutput.textContent}; loads=${JSON.stringify(loads)}`,
    );
    check(
      buttons.map((button) => button.getAttribute("data-module-id")).join("|") === `${gated.id}|${plain.id}`
        && buttons[0].getAttribute("aria-current") === "page",
      "capability.granted_nav_in_stable_order",
      `tabs=${buttons.map((button) => button.getAttribute("data-module-id")).join("|")}`,
    );
    view.unmount();
    loads.length = 0;

    resetUrl(`/runs/${RUN_ID}?tab=${encodeURIComponent(gated.id)}`);
    view = render(
      <RunWorkbench runId={RUN_ID} modules={[gated]} initialTheme="light" activeCapabilities={[]} />,
    );
    const heading = await screen.findByRole("heading", { name: "当前能力还没有开启" });
    check(
      view.container.querySelector(".se-shell") !== null
        && heading.closest('[data-view-status="disabled"]') !== null
        && screen.getByText("run:read").tagName === "CODE",
      "capability.all_disabled_shows_explicit_state_not_blank",
      heading.textContent ?? "",
    );
    check(
      loads.length === 0 && screen.queryByRole("navigation", { name: "运行内导航" }) === null
        && screen.queryByTestId("gated-output") === null,
      "capability.all_disabled_does_not_load_unauthorized_lazy_module",
      `loads=${JSON.stringify(loads)}, empty subnav omitted, lazy view absent`,
    );
    view.unmount();

    resetUrl(`/runs/${RUN_ID}`);
    view = render(<RunWorkbench runId={RUN_ID} modules={[gated]} initialTheme="light" />);
    const declaredOutput = await screen.findByTestId("gated-output");
    check(
      declaredOutput.textContent === `${gated.id}|${RUN_ID}|run:read|${TOKEN}`,
      "capability.manifest_declared_capabilities_enabled_when_host_omits_filter",
      declaredOutput.textContent ?? "",
    );
  });

  it("__PROBE_FILTER__: empty contribution set stays a real shell without dead navigation", async () => {
    resetUrl(`/runs/${RUN_ID}`);
    const view = render(<RunWorkbench runId={RUN_ID} modules={[]} initialTheme="light" activeCapabilities={[]} />);
    const heading = await screen.findByRole("heading", { name: "没有找到这个视图" });
    check(
      view.container.querySelector(".se-shell") !== null && heading.closest('[data-view-status="unknown"]') !== null,
      "empty.real_shell_remains_visible_with_unknown_view_state",
      heading.textContent ?? "",
    );
    check(
      view.container.querySelector(".se-shell__subnav-slot") === null
        && screen.queryByRole("navigation", { name: "运行内导航" }) === null,
      "empty.no_empty_subnavigation_is_rendered",
      "without contributions there is no subnav slot or landmark",
    );
    check(
      screen.queryByRole("button", { name: "回到第一个可用视图" }) === null
        && screen.queryByTestId("gated-output") === null
        && !view.container.textContent?.includes("Cannot read properties of undefined"),
      "empty.no_fake_recovery_action_or_unhandled_crash",
      "no nonexistent fallback tab, no blank screen, no TypeError text",
    );
  });

  it("__PROBE_FILTER__: run switcher is a real editable form with validation and host navigation", async () => {
    const loads: string[] = [];
    const alpha = probeModule("alpha", loads, 20, true);
    const beta = probeModule("beta", loads, 10, false);
    const navigateTo = vi.fn();
    resetUrl(`/runs/${RUN_ID}`);
    const view = render(
      <RunWorkbench runId={RUN_ID} modules={[alpha, beta]} initialTheme="light" navigateTo={navigateTo} />,
    );
    const output = await screen.findByTestId("probe-output");
    const form = screen.getByRole("form", { name: "切换运行" });
    const input = within(form).getByRole("textbox", { name: "切换运行" }) as HTMLInputElement;
    const submit = within(form).getByRole("button", { name: "前往" });
    check(
      input.tagName === "INPUT" && input.type === "text" && input.value === RUN_ID
        && !input.readOnly && !input.disabled && !submit.hasAttribute("disabled"),
      "switcher.real_text_input_and_submit_have_current_identity",
      `tag=${input.tagName}, type=${input.type}, value=${input.value}, readonly=${input.readOnly}`,
    );
    fireEvent.change(input, { target: { value: "bad id with spaces" } });
    check(input.value === "bad id with spaces", "switcher.typed_value_is_controlled_by_real_input_event", `value=${input.value}`);
    fireEvent.click(submit);
    const alert = screen.getByRole("alert");
    check(
      navigateTo.mock.calls.length === 0 && alert.textContent === "请输入有效的运行 ID。"
        && input.getAttribute("aria-invalid") === "true" && input.value === "bad id with spaces",
      "switcher.invalid_id_is_explained_and_never_navigates",
      `role=alert text=${alert.textContent}; navigations=${navigateTo.mock.calls.length}`,
    );
    const nextRunId = `next97-${TOKEN}`;
    fireEvent.change(input, { target: { value: `  ${nextRunId}  ` } });
    check(
      input.value === `  ${nextRunId}  ` && screen.queryByRole("alert") === null && !input.hasAttribute("aria-invalid"),
      "switcher.editing_clears_stale_validation",
      `value=${JSON.stringify(input.value)}`,
    );
    fireEvent.click(submit);
    check(
      navigateTo.mock.calls.length === 1 && navigateTo.mock.calls[0][0] === `/runs/${nextRunId}`,
      "switcher.valid_submit_requests_canonical_host_navigation",
      `calls=${JSON.stringify(navigateTo.mock.calls)}`,
    );
    check(
      output.textContent === expectedOutput(beta, RUN_ID)
        && window.location.pathname === `/runs/${RUN_ID}` && window.location.search === "",
      "switcher.host_adapter_keeps_current_mount_identity_until_real_navigation",
      `view output=${output.textContent}; history=${window.location.pathname}${window.location.search}`,
    );
    check(
      view.container.querySelector(".se-shell__toolbar-slot--leading form[aria-label='切换运行']") !== null,
      "switcher.control_is_hosted_in_real_shell_topbar",
      "form is inside the rendered AppShell toolbar slot",
    );
  });

  it("__PROBE_FILTER__: failing lazy contribution is isolated; healthy sibling recovers", async () => {
    const loads: string[] = [];
    const broken = failingModule("broken", loads, 1);
    const healthy = gatedModule("healthy", [], loads, 2);
    resetUrl(`/runs/${RUN_ID}`);
    const suppressed = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      const view = render(
        <RunWorkbench runId={RUN_ID} modules={[healthy, broken]} initialTheme="light" />,
      );
      const recovery = await screen.findByRole("alert");
      check(
        recovery.textContent?.includes("这个视图暂时没有响应") === true
          && view.container.querySelector(".se-shell") !== null,
        "isolation.throwing_lazy_contribution_shows_shell_recovery_not_blank",
        recovery.textContent?.replace(/\s+/g, " ").slice(0, 180) ?? "",
      );
      check(
        recovery.textContent?.includes(`verify97-boom-${TOKEN}`) === true,
        "isolation.recovery_surfaces_real_contribution_error",
        `contains verify97-boom-${TOKEN}`,
      );
      let buttons = within(screen.getByRole("navigation", { name: "运行内导航" })).getAllByRole("button");
      check(
        buttons.length === 2 && buttons[0].getAttribute("data-module-id") === broken.id
          && buttons[1].getAttribute("data-module-id") === healthy.id,
        "isolation.subnav_remains_usable_after_contribution_failure",
        `tabs=${buttons.map((button) => button.getAttribute("data-module-id")).join(",")}`,
      );
      fireEvent.click(buttons[1]);
      await waitFor(() => {
        if (screen.queryByTestId("gated-output")?.textContent !== `${healthy.id}|${RUN_ID}||${TOKEN}`) {
          throw new Error("healthy sibling view did not render after isolated failure");
        }
      });
      check(
        screen.queryByRole("alert") === null
          && screen.queryByTestId("gated-output")?.closest("[data-module-id]")?.getAttribute("data-module-id") === healthy.id,
        "isolation.healthy_sibling_tab_recovers_in_same_shell",
        screen.queryByTestId("gated-output")?.textContent ?? "",
      );
      check(
        loads.length === 2 && loads[0] === broken.id && loads[1] === healthy.id,
        "isolation.only_failed_then_selected_lazy_contributions_loaded",
        `loads=${JSON.stringify(loads)}`,
      );
    } finally {
      suppressed.mockRestore();
    }
  });
});

afterEach(() => {
  cleanup();
  clearBootstrap();
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
  vi.unstubAllGlobals();
  if (originalMatchMedia) Object.defineProperty(window, "matchMedia", originalMatchMedia);
  else Reflect.deleteProperty(window, "matchMedia");
  document.documentElement.dataset.theme = originalThemeMarker ?? "";
  if (originalThemeMarker === null) delete document.documentElement.dataset.theme;
  document.documentElement.dataset.themePreference = originalThemePreference ?? "";
  if (originalThemePreference === null) delete document.documentElement.dataset.themePreference;
  document.documentElement.style.colorScheme = originalColorScheme;
  resetUrl("/");
});

beforeAll(() => {
  originalMatchMedia = Object.getOwnPropertyDescriptor(window, "matchMedia");
  originalThemeMarker = document.documentElement.dataset.theme ?? null;
  originalThemePreference = document.documentElement.dataset.themePreference ?? null;
  originalColorScheme = document.documentElement.style.colorScheme;
});

afterAll(() => {
  writeFileSync(REPORT_PATH, JSON.stringify(audit, null, 2), "utf8");
});
""".replace("__TOKEN__", json.dumps(TOKEN)).replace("__RUN_ID__", json.dumps(RUN_ID))


BUILD_PROBE = r"""
import path from "node:path";
import { pathToFileURL } from "node:url";
import { writeFileSync } from "node:fs";

const [uiDir, reportPath] = process.argv.slice(2);
const audit = { checks: 0, passed: [], failed: [] };
function check(condition, id, detail) {
  if (!condition) {
    audit.failed.push(id);
    console.error(`[FAIL] ${id} :: ${detail}`);
    return;
  }
  audit.checks += 1;
  audit.passed.push(id);
  console.log(`[PASS] ${id} :: ${detail}`);
}

try {
  const viteUrl = pathToFileURL(path.join(uiDir, "node_modules", "vite", "dist", "node", "index.js")).href;
  const { build } = await import(viteUrl);
  const rawIds = new Set();
  const ENTRY = "virtual:verify97-entry";
  const RESOLVED = "\0virtual:verify97-entry";
  await build({
    configFile: false,
    root: uiDir,
    cacheDir: path.join(path.dirname(reportPath), "vite-cache"),
    logLevel: "error",
    plugins: [
      {
        name: "verify97-virtual-entry",
        enforce: "pre",
        resolveId(id) {
          if (id === ENTRY) return RESOLVED;
          return null;
        },
        load(id) {
          if (id === RESOLVED) {
            return 'import { RunWorkbench } from "/src/workbench/RunWorkbench.tsx"; export { RunWorkbench };';
          }
          return null;
        },
        buildEnd() {
          for (const id of this.getModuleIds()) rawIds.add(id);
        },
        generateBundle() {
          for (const id of this.getModuleIds()) rawIds.add(id);
        },
      },
    ],
    build: {
      write: false,
      minify: false,
      cssMinify: false,
      emptyOutDir: false,
      target: "es2022",
      rollupOptions: {
        input: ENTRY,
        external: ["react", "react-dom", "react-dom/client", "react/jsx-runtime", "react/jsx-dev-runtime"],
        output: { format: "es", entryFileNames: "verify97-probe.js", assetFileNames: "verify97-probe.[ext]" },
      },
    },
  });
  const normalizedUi = uiDir.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const modules = [...rawIds]
    .map((id) => String(id).replace(/\\/g, "/"))
    .filter((id) => !id.startsWith("\0"))
    .map((id) => {
      const lower = id.toLowerCase();
      return lower.startsWith(`${normalizedUi}/`) ? lower.slice(normalizedUi.length + 1) : lower;
    });
  const moduleSet = new Set(modules);
  const business = modules.filter((rel) =>
    ["src/modules/", "src/features/", "src/state/", "src/core/run/"].some((prefix) => rel.startsWith(prefix)),
  );
  check(rawIds.size >= 5, "graph.nonempty_real_compilation", `Vite analyzed ${rawIds.size} module ids`);
  check(moduleSet.has("src/workbench/runworkbench.tsx"), "graph.workbench_entry_compiled", "RunWorkbench.tsx is in the real Rollup module graph");
  check(moduleSet.has("src/shell/appshell.tsx"), "graph.generic_shell_compiled", "AppShell.tsx is in the real Rollup module graph");
  check(business.length === 0, "graph.workbench_does_not_import_business_modules", `business modules=${JSON.stringify(business)}`);
  check(modules.length > 0, "graph.dependency_ids_observed", `sample=${JSON.stringify(modules.slice(0, 5))}`);
} catch (error) {
  audit.failed.push("graph.build");
  console.error("[BUILD-PROBE-ERROR]", error?.stack ?? String(error));
  process.exitCode = 1;
} finally {
  writeFileSync(reportPath, JSON.stringify(audit, null, 2), "utf8");
}
"""


APP_SERVICE_PROBE = r"""
import { request as httpRequest } from "node:http";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { writeFileSync } from "node:fs";

const [uiDir, reportPath, runId, token] = process.argv.slice(2);
const audit = { checks: 0, passed: [], failed: [] };
function check(condition, id, detail) {
  if (!condition) {
    audit.failed.push(id);
    console.error(`[FAIL] ${id} :: ${detail}`);
    return;
  }
  audit.checks += 1;
  audit.passed.push(id);
  console.log(`[PASS] ${id} :: ${detail}`);
}

let root = "";
let service = null;
try {
  const assetsDir = path.join(uiDir, "dist");
  const expectedIndex = await readFile(path.join(assetsDir, "index.html"), "utf8");
  root = await mkdtemp(path.join(tmpdir(), `ticket97-appservice-${token}-`));
  const runsDir = path.join(root, "runs");
  await mkdir(runsDir, { recursive: true });
  const serviceModule = await import(pathToFileURL(path.join(uiDir, "server", "app-service.ts")).href);
  const platform = process.platform === "win32" || process.platform === "darwin" || process.platform === "linux" ? process.platform : "other";
  service = serviceModule.createAppService({
    appInfo: { name: "SE verify97", version: "0.1.0", platform },
    runsDir,
    assetsDir,
    secureCookies: false,
  });
  const address = await service.start();

  async function rawRequest(pathname, headers = {}) {
    return await new Promise((resolve, reject) => {
      const req = httpRequest({ host: "127.0.0.1", port: address.port, path: pathname, method: "GET", headers }, (res) => {
        const chunks = [];
        res.on("data", (chunk) => chunks.push(chunk));
        res.on("end", () => {
          const body = Buffer.concat(chunks).toString("utf8");
          let json = null;
          try { json = JSON.parse(body); } catch { /* HTML or static assets. */ }
          resolve({ status: res.statusCode ?? 0, headers: res.headers, body, json });
        });
      });
      req.on("error", reject);
      req.end();
    });
  }

  const bootUrl = new URL(address.bootstrapUrl);
  const boot = await rawRequest(`${bootUrl.pathname}${bootUrl.search}`);
  const setCookie = Array.isArray(boot.headers["set-cookie"]) ? boot.headers["set-cookie"][0] : boot.headers["set-cookie"];
  const cookie = String(setCookie ?? "").split(";")[0] ?? "";
  check(boot.status === 303 && cookie.includes("=") && /HttpOnly/i.test(String(setCookie)), "appservice.bootstrap_issues_session_cookie", `status=${boot.status}, set-cookie attributes=${String(setCookie).split(";").slice(1).join(";").trim()}`);
  const authHeaders = { Cookie: cookie, Accept: "text/html,application/json" };

  const info = await rawRequest("/api/app/info", authHeaders);
  check(info.status === 200 && info.json?.ok === true && info.json?.data?.name === "SE verify97", "appservice.authenticated_session_is_accepted", `GET /api/app/info status=${info.status}`);

  const target = `/runs/${runId}`;
  const index = await rawRequest(target, authHeaders);
  check(index.status === 200, "appservice.authenticated_run_deeplink_returns_200", `GET ${target} status=${index.status}, body=${index.body.slice(0, 160)}`);
  check(String(index.headers["content-type"] ?? "").toLowerCase().startsWith("text/html"), "appservice.run_deeplink_content_type_is_html", `content-type=${index.headers["content-type"]}`);
  check(index.body === expectedIndex, "appservice.run_deeplink_returns_exact_formal_built_index", `returned ${Buffer.byteLength(index.body)} bytes; official dist/index.html ${Buffer.byteLength(expectedIndex)} bytes`);
  check(index.body.includes('<div id="root"></div>'), "appservice.run_deeplink_index_has_real_app_mount", "official index contains #root mount");

  const scriptMatch = index.body.match(/<script[^>]+src="([^"]+)"/);
  const scriptPath = scriptMatch?.[1] ?? "";
  const script = scriptPath.startsWith("/") ? await rawRequest(scriptPath, authHeaders) : { status: 0, headers: {}, body: "" };
  check(script.status === 200 && String(script.headers["content-type"] ?? "").includes("javascript"), "appservice.returned_index_references_served_application_entry", `GET ${scriptPath || "<missing>"} status=${script.status}, content-type=${script.headers["content-type"]}`);

  const withQuery = await rawRequest(`${target}?tab=run-overview&theme=dark`, authHeaders);
  check(withQuery.status === 200 && withQuery.body === expectedIndex, "appservice.run_deeplink_with_query_returns_formal_index", `GET ${target}?tab=run-overview&theme=dark status=${withQuery.status}`);

  const alias = `/run/${runId}`;
  const aliasIndex = await rawRequest(alias, authHeaders);
  check(aliasIndex.status === 200 && aliasIndex.body === expectedIndex, "appservice.run_alias_deeplink_returns_formal_index", `GET ${alias} status=${aliasIndex.status}, content-type=${aliasIndex.headers["content-type"]}`);
  const aliasWithQuery = await rawRequest(`${alias}?tab=run-overview&theme=dark`, authHeaders);
  check(aliasWithQuery.status === 200 && aliasWithQuery.body === expectedIndex, "appservice.run_alias_with_query_returns_formal_index", `GET ${alias}?tab=run-overview&theme=dark status=${aliasWithQuery.status}`);
  const aliasTrailing = await rawRequest(`${alias}/`, authHeaders);
  check(aliasTrailing.status === 200 && aliasTrailing.body === expectedIndex, "appservice.run_alias_trailing_slash_returns_formal_index", `GET ${alias}/ status=${aliasTrailing.status}`);

  const missingPath = `/__verify97_unknown_${token}`;
  const missing = await rawRequest(missingPath, authHeaders);
  check(missing.status === 404 && missing.json?.ok === false && missing.json?.error?.code === "NOT_FOUND", "appservice.authenticated_unknown_path_remains_404", `GET ${missingPath} status=${missing.status}, body=${missing.body}`);
  for (const [label, pathname] of [
    ["extra_segment", `/runs/${runId}/extra`],
    ["empty_run_id", "/run/"],
    ["encoded_invalid_id", "/runs/not%20valid"],
  ]) {
    const malformed = await rawRequest(pathname, authHeaders);
    check(
      malformed.status === 404 && malformed.json?.ok === false && malformed.json?.error?.code === "NOT_FOUND",
      `appservice.malformed_run_path_rejected_${label}`,
      `GET ${pathname} status=${malformed.status}, error=${malformed.json?.error?.code}`,
    );
  }
} catch (error) {
  audit.failed.push("appservice.probe_exception");
  console.error("[APP-SERVICE-PROBE-ERROR]", error?.stack ?? String(error));
  process.exitCode = 1;
} finally {
  if (service !== null) await service.close().catch(() => undefined);
  if (root !== "") await rm(root, { recursive: true, force: true }).catch(() => undefined);
  writeFileSync(reportPath, JSON.stringify(audit, null, 2), "utf8");
  if (audit.failed.length > 0) process.exitCode = 1;
}
"""


BROWSER_PROBE = r"""
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:net";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [uiDir, browserPath, reportPath, runId, token] = process.argv.slice(2);
const nextRunId = `next97-${token}`;
const aliasRunId = `alias97-${token}`;
const audit = { checks: 0, passed: [], failed: [] };
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function check(condition, id, detail) {
  if (!condition) {
    audit.failed.push(id);
    console.error(`[FAIL] ${id} :: ${detail}`);
    return;
  }
  audit.checks += 1;
  audit.passed.push(id);
  console.log(`[PASS] ${id} :: ${detail}`);
}

let root = "";
let service = null;
let chrome = null;
let ws = null;
let stderr = "";
try {
  root = await mkdtemp(path.join(tmpdir(), `verify97-browser-${token}-`));
  const dist = path.join(root, "dist");
  const viteUrl = pathToFileURL(path.join(uiDir, "node_modules", "vite", "dist", "node", "index.js")).href;
  const { build } = await import(viteUrl);
  await build({
    root: uiDir,
    configFile: path.join(uiDir, "vite.config.ts"),
    cacheDir: path.join(root, "vite-cache"),
    logLevel: "error",
    build: { outDir: dist, emptyOutDir: true, minify: false, sourcemap: false },
  });
  const builtIndex = await readFile(path.join(dist, "index.html"), "utf8");
  check(builtIndex.includes('<div id="root"></div>'), "browser.fresh_built_app_has_real_root", `built ${builtIndex.length} chars into isolated temporary directory`);

  const runsDir = path.join(root, "runs");
  await mkdir(runsDir, { recursive: true });
  const serviceModule = await import(pathToFileURL(path.join(uiDir, "server", "app-service.ts")).href);
  service = serviceModule.createAppService({
    appInfo: { name: "SE verify97 browser", version: "0.1.0", platform: process.platform },
    runsDir,
    assetsDir: dist,
    secureCookies: false,
  });
  const address = await service.start();
  const origin = `http://127.0.0.1:${address.port}`;
  const bootUrl = new URL(address.bootstrapUrl);
  const boot = await fetch(bootUrl, { redirect: "manual" });
  const setCookies = boot.headers.getSetCookie ? boot.headers.getSetCookie() : [boot.headers.get("set-cookie") || ""];
  const rawCookie = String(setCookies[0] || "");
  const cookie = { name: rawCookie.split("=")[0] || "", value: rawCookie.split(";")[0].replace(/^[^=]*=/, "") };
  check(boot.status === 303 && cookie.name.length > 0 && cookie.value.length > 0, "browser.real_service_issues_session_cookie", `status=${boot.status}, cookie=${cookie.name}`);

  const debugPort = await new Promise((resolve, reject) => {
    const probe = createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const selected = probe.address().port;
      probe.close((error) => error ? reject(error) : resolve(selected));
    });
  });
  const profile = path.join(root, "profile");
  chrome = spawn(browserPath, [
    "--headless=new",
    `--remote-debugging-port=${debugPort}`,
    "--remote-debugging-address=127.0.0.1",
    "--remote-allow-origins=*",
    `--user-data-dir=${profile}`,
    "--no-sandbox",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-gpu",
    "--window-size=1440,1100",
    "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"], windowsHide: true });
  chrome.stderr.on("data", (chunk) => { stderr = (stderr + String(chunk)).slice(-4000); });
  let targets = [];
  const targetDeadline = Date.now() + 12000;
  while (Date.now() < targetDeadline) {
    try {
      targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
      if (Array.isArray(targets) && targets.some((item) => item.type === "page" && item.webSocketDebuggerUrl)) break;
    } catch { /* Chromium endpoint may not yet be bound. */ }
    await sleep(120);
  }
  const target = Array.isArray(targets) ? targets.find((item) => item.type === "page" && item.webSocketDebuggerUrl) : null;
  check(Boolean(target), "browser.real_chromium_debug_target_ready", `debug port=${debugPort}, process=${chrome.pid}`);
  if (!target) throw new Error(`No Chromium debug page: ${stderr}`);

  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error("CDP websocket failed")), { once: true });
  });
  let nextId = 0;
  const pending = new Map();
  const tracker = { navs: [], contextsCleared: 0, requests: [], exceptions: [], consoleErrors: [] };
  ws.addEventListener("message", (event) => {
    const msg = JSON.parse(String(event.data));
    if (msg.id !== undefined) {
      const waiter = pending.get(msg.id);
      if (!waiter) return;
      pending.delete(msg.id);
      clearTimeout(waiter.timer);
      if (msg.error) waiter.reject(new Error(`${waiter.method}: ${msg.error.message || JSON.stringify(msg.error)}`));
      else waiter.resolve(msg.result || {});
      return;
    }
    if (msg.method === "Page.frameNavigated" && !msg.params?.frame?.parentId) tracker.navs.push({ url: msg.params?.frame?.url || "" });
    if (msg.method === "Runtime.executionContextsCleared") tracker.contextsCleared += 1;
    if (msg.method === "Network.requestWillBeSent") tracker.requests.push({ url: msg.params?.request?.url || "", type: msg.params?.type || "" });
    if (msg.method === "Runtime.exceptionThrown") tracker.exceptions.push(msg.params?.exceptionDetails?.exception?.description || msg.params?.exceptionDetails?.text || "exception");
    if (msg.method === "Runtime.consoleAPICalled" && msg.params?.type === "error") tracker.consoleErrors.push((msg.params?.args || []).map((arg) => arg.value ?? arg.description ?? "").join(" "));
  });
  function send(method, params = {}, timeoutMs = 20000) {
    const id = ++nextId;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(`${method}: CDP timeout`)); }, timeoutMs);
      pending.set(id, { resolve, reject, timer, method });
      ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async function evaluate(expression, timeoutMs = 8000) {
    const response = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true, userGesture: true }, timeoutMs);
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text || "evaluation failed");
    return response.result?.value;
  }
  async function waitValue(expression, predicate, timeoutMs = 12000) {
    const deadline = Date.now() + timeoutMs;
    let last = null;
    while (Date.now() < deadline) {
      try { last = await evaluate(expression); if (predicate(last)) return { ok: true, value: last }; } catch { /* real navigation replaces the context */ }
      await sleep(100);
    }
    return { ok: false, value: last };
  }
  async function clickPoint(point) {
    await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y, button: "none", buttons: 0 });
    await sleep(20);
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: point.x, y: point.y, button: "left", buttons: 1, clickCount: 1 });
    await sleep(35);
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: point.x, y: point.y, button: "left", buttons: 0, clickCount: 1 });
  }
  await Promise.all(["Page.enable", "Runtime.enable", "Network.enable"].map((method) => send(method)));
  const cookieSet = await send("Network.setCookie", { ...cookie, url: origin, path: "/", httpOnly: true });
  check(cookieSet.success !== false, "browser.session_cookie_installed_in_real_browser", JSON.stringify(cookieSet));

  const shellInfo = `(() => ({
    path: location.pathname,
    href: location.href,
    title: document.title,
    shell: Boolean(document.querySelector('.se-shell')),
    runNav: Boolean(document.querySelector('nav[aria-label="运行内导航"]')),
    runSwitch: Boolean(document.querySelector('form[aria-label="切换运行"]')),
    subnavSlot: Boolean(document.querySelector('.se-shell__subnav-slot')),
    settings: Boolean(document.querySelector('.se-settings')),
    nav: [...document.querySelectorAll('nav[aria-label="运行内导航"] button')].map((el) => (el.textContent || '').trim()),
    workbenchText: (document.querySelector('.se-shell')?.textContent || '').slice(0, 1200),
    ov: Boolean(document.querySelector('.ov-loading, .ov-page')),
    theme: document.documentElement.dataset.theme || '',
    preference: document.documentElement.dataset.themePreference || '',
    marker: window.__verify97DocumentMarker || null
  }))()`;

  let navResult = await send("Page.navigate", { url: `${origin}/runs/${runId}?theme=dark` });
  check(!navResult.errorText, "browser.real_initial_run_navigation_started", `errorText=${navResult.errorText || "none"}`);
  let landed = await waitValue(shellInfo, (v) => v?.shell && v.runNav && v.runSwitch && !v.settings && v.path === `/runs/${runId}` && v.ov);
  check(landed.ok, "browser.initial_run_deeplink_mounts_shell_and_lazy_view", JSON.stringify(landed.value));
  if (!landed.ok) throw new Error(`initial workbench did not mount: ${JSON.stringify(landed.value)} stderr=${stderr}`);
  check(landed.value.runNav && landed.value.runSwitch && landed.value.subnavSlot && !landed.value.settings && landed.value.theme === "dark" && landed.value.preference === "dark", "browser.initial_run_is_workbench_not_settings_and_honors_theme_query", `runNav=${landed.value.runNav} runSwitch=${landed.value.runSwitch} settings=${landed.value.settings} theme=${landed.value.theme} preference=${landed.value.preference}`);
  await evaluate(`window.__verify97DocumentMarker = ${JSON.stringify(token)}; window.__verify97InputEvents = []; document.addEventListener('input', (event) => { if (event.target instanceof HTMLInputElement) window.__verify97InputEvents.push(event.target.value); }, true); true`);

  // The switch UI is discovered by semantics, not by a private class or id.
  const switchInfo = await evaluate(`(() => {
    const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
    const inputs = [...document.querySelectorAll('input')].filter((el) => visible(el) && !el.disabled && !el.readOnly && !['checkbox','radio','hidden','file','button','submit'].includes((el.type || 'text').toLowerCase()));
    return inputs.map((el, index) => {
      const r = el.getBoundingClientRect();
      const form = el.form || el.closest('form');
      const buttons = form ? [...form.querySelectorAll('button, input[type=submit]')].filter(visible).map((button) => {
        const b = button.getBoundingClientRect();
        return { x: b.left + b.width / 2, y: b.top + b.height / 2, text: (button.innerText || button.value || button.getAttribute('aria-label') || '').trim(), type: button.getAttribute('type') || '' };
      }) : [];
      const labels = [...(el.labels || [])].map((label) => (label.innerText || '').trim());
      return { index, type: el.type || 'text', name: el.name || '', value: el.value || '', placeholder: el.getAttribute('placeholder') || '', aria: el.getAttribute('aria-label') || '', labels, x: r.left + r.width / 2, y: r.top + r.height / 2, form: Boolean(form), buttons };
    });
  })()`);
  check(Array.isArray(switchInfo) && switchInfo.length >= 1, "switcher.real_visible_editable_input_exists", JSON.stringify(switchInfo));
  const switcher = Array.isArray(switchInfo) ? switchInfo[0] : null;
  if (!switcher) throw new Error("No visible editable run switch input found in the real built app");
  check(switcher.type === "text" || switcher.type === "search" || switcher.type === "", "switcher.control_is_text_entry", `type=${switcher.type}, name=${switcher.name}, labels=${JSON.stringify(switcher.labels)}`);
  await clickPoint(switcher);
  await sleep(100);
  const focusInfo = await evaluate(`(() => { const el = document.activeElement; return el instanceof HTMLInputElement ? { value: el.value, type: el.type } : null; })()`);
  check(focusInfo !== null, "switcher.pointer_focus_reaches_real_input", JSON.stringify(focusInfo));
  await send("Input.dispatchKeyEvent", { type: "rawKeyDown", modifiers: 2, key: "a", code: "KeyA", windowsVirtualKeyCode: 65, nativeVirtualKeyCode: 65 });
  await send("Input.dispatchKeyEvent", { type: "keyUp", modifiers: 2, key: "a", code: "KeyA", windowsVirtualKeyCode: 65, nativeVirtualKeyCode: 65 });
  await send("Input.insertText", { text: nextRunId });
  await sleep(100);
  const typed = await evaluate(`(() => ({ value: document.activeElement instanceof HTMLInputElement ? document.activeElement.value : null, events: window.__verify97InputEvents || [] }))()`);
  check(typed.value === nextRunId && typed.events.includes(nextRunId), "switcher.real_keyboard_input_updates_controlled_field_and_emits_input", JSON.stringify(typed));

  const beforeDocs = { navs: tracker.navs.length, cleared: tracker.contextsCleared, requests: tracker.requests.length };
  const submitInfo = await evaluate(`(() => {
    const active = document.activeElement;
    const form = active && (active.form || active.closest('form'));
    if (!form) return { button: null };
    const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const buttons = [...form.querySelectorAll('button, input[type=submit]')].filter(visible);
    const button = buttons.find((b) => (b.getAttribute('type') || '').toLowerCase() === 'submit') || buttons[0];
    if (!button) return { button: null };
    const r = button.getBoundingClientRect();
    return { button: { x: r.left + r.width / 2, y: r.top + r.height / 2, text: (button.innerText || button.value || button.getAttribute('aria-label') || '').trim(), type: button.getAttribute('type') || '' } };
  })()`);
  check(submitInfo?.button !== null && submitInfo?.button !== undefined, "switcher.real_submit_control_associated_with_input", JSON.stringify(submitInfo));
  if (submitInfo?.button) await clickPoint(submitInfo.button);
  else {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  }
  const switched = await waitValue(shellInfo, (v) => v?.path === `/runs/${nextRunId}` && v.shell && v.runNav && v.runSwitch && !v.settings && v.ov && v.marker === null, 15000);
  check(switched.ok, "switcher.real_activation_navigates_to_new_run", JSON.stringify(switched.value));
  if (!switched.ok) throw new Error(`run switch did not navigate: ${JSON.stringify(switched.value)} submit=${JSON.stringify(submitInfo)} stderr=${stderr}`);
  check(switched.value.runNav && switched.value.runSwitch && !switched.value.settings && switched.value.workbenchText.includes(nextRunId), "switcher.new_run_identity_reaches_workbench_dom", `path=${switched.value.path}; run workbench (not settings) carries ${nextRunId}`);
  check(tracker.navs.length > beforeDocs.navs && tracker.contextsCleared > beforeDocs.cleared, "switcher.full_page_navigation_replaces_document_and_execution_context", `frameNavigations ${beforeDocs.navs}->${tracker.navs.length}, executionContextsCleared ${beforeDocs.cleared}->${tracker.contextsCleared}`);
  const switchedRequests = await waitValue(`(() => performance.getEntriesByType('resource').map((entry) => entry.name))()`, (entries) => Array.isArray(entries) && entries.some((url) => url.includes(`/api/runs/${nextRunId}/data/`)), 6000);
  check(switchedRequests.ok, "switcher.new_run_identity_drives_lazy_module_requests", JSON.stringify(Array.isArray(switchedRequests.value) ? switchedRequests.value.filter((url) => url.includes('/api/runs/')) : switchedRequests.value));

  navResult = await send("Page.navigate", { url: `${origin}/run/${aliasRunId}?theme=light` });
  const aliased = await waitValue(shellInfo, (v) => v?.path === `/run/${aliasRunId}` && v.shell && v.runNav && v.runSwitch && !v.settings && v.ov, 12000);
  check(aliased.ok, "browser.singular_run_alias_mounts_same_real_workbench", JSON.stringify(aliased.value));
  if (aliased.ok) {
    check(aliased.value.runNav && aliased.value.runSwitch && !aliased.value.settings && aliased.value.workbenchText.includes(aliasRunId) && aliased.value.theme === "light", "browser.singular_run_alias_preserves_identity_and_theme", `path=${aliased.value.path}; theme=${aliased.value.theme}; run workbench (not settings) carries run id`);
  }
  const aliasRequests = await waitValue(`(() => performance.getEntriesByType('resource').map((entry) => entry.name))()`, (entries) => Array.isArray(entries) && entries.some((url) => url.includes(`/api/runs/${aliasRunId}/data/`)), 6000);
  check(aliasRequests.ok, "browser.singular_run_alias_identity_reaches_real_lazy_module", JSON.stringify(Array.isArray(aliasRequests.value) ? aliasRequests.value.filter((url) => url.includes('/api/runs/')) : aliasRequests.value));
  navResult = await send("Page.navigate", { url: `${origin}/` });
  const settingsInfo = `(() => ({
    path: location.pathname,
    shell: Boolean(document.querySelector('.se-shell')),
    settings: Boolean(document.querySelector('.se-settings')),
    heading: (document.querySelector('.se-settings h1')?.textContent || '').trim(),
    activeNav: (document.querySelector('.se-shell__navigation [aria-current="page"]')?.textContent || '').trim(),
    runNav: Boolean(document.querySelector('nav[aria-label="运行内导航"]')),
    runSwitch: Boolean(document.querySelector('form[aria-label="切换运行"]')),
    subnavSlot: Boolean(document.querySelector('.se-shell__subnav-slot')),
    ov: Boolean(document.querySelector('.ov-loading, .ov-page')),
    runRequests: performance.getEntriesByType('resource').map((entry) => entry.name).filter((url) => url.includes('/api/runs/'))
  }))()`;
  const settingsLanded = await waitValue(settingsInfo, (v) => v?.path === "/" && v.shell && v.settings && v.heading === "设置与诊断" && v.activeNav.includes("设置与诊断"), 15000);
  check(!navResult.errorText && settingsLanded.ok, "browser.non_run_root_mounts_host_settings_app_in_packaged_flow", JSON.stringify(settingsLanded.value));
  check(settingsLanded.ok && !settingsLanded.value.runNav && !settingsLanded.value.runSwitch && !settingsLanded.value.subnavSlot && !settingsLanded.value.ov && settingsLanded.value.runRequests.length === 0, "browser.non_run_root_does_not_mount_run_workbench_or_request_run_data", JSON.stringify(settingsLanded.value));
  check(tracker.exceptions.length === 0, "browser.real_workbench_paths_have_no_uncaught_runtime_exceptions", JSON.stringify(tracker.exceptions));
} catch (error) {
  audit.failed.push("browser.probe_exception");
  console.error("[BROWSER-PROBE-ERROR]", error?.stack ?? String(error));
  if (stderr) console.error("[CHROMIUM-STDERR-TAIL]", stderr.slice(-1200));
  process.exitCode = 1;
} finally {
  writeFileSync(reportPath, JSON.stringify(audit, null, 2), "utf8");
  console.error("[cleanup] closing browser");
  try { if (ws && ws.readyState === 1) await Promise.race([send("Browser.close", {}, 1000).catch(() => undefined), sleep(1200)]); } catch { /* ignore */ }
  try { if (ws) ws.close(); } catch { /* ignore */ }
  if (chrome && chrome.pid) {
    for (let wait = 0; wait < 8 && chrome.exitCode === null; wait += 1) await sleep(100);
    console.error("[cleanup] closing owned Chromium process tree");
    // On Windows Chrome's launcher returns immediately and the real browser tree is
    // reparented. Address only processes whose command line contains this run's
    // unique disposable profile; never touch any other browser instance.
    if (process.platform === "win32") {
      try { chrome.kill(); } catch { /* the launcher may already have exited. */ }
      const ownedCleanup = "$marker = $env:VERIFY97_OWNED_CHROME_ROOT; @(Get-CimInstance Win32_Process -Filter \"Name = 'chrome.exe'\" | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -ge 0 }) | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }";
      spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", ownedCleanup], {
        stdio: "ignore", windowsHide: true, timeout: 12000,
        env: { ...process.env, VERIFY97_OWNED_CHROME_ROOT: root },
      });
      await sleep(700);
    } else { try { chrome.kill("SIGKILL"); } catch { /* ignore */ } }
  }
  console.error("[cleanup] closing owned HTTP service");
  if (service !== null) {
    await Promise.race([service.close().catch(() => undefined), sleep(1500)]);
    if (typeof service.closeAllConnections === "function") { try { service.closeAllConnections(); } catch { /* ignore */ } }
  }
  console.error("[cleanup] removing owned temp root");
  if (root !== "") {
    if (process.platform === "win32") {
      spawnSync("cmd.exe", ["/d", "/c", "rmdir", "/s", "/q", root], { stdio: "ignore", windowsHide: true, timeout: 10000 });
    } else {
      for (let attempt = 0; attempt < 10; attempt += 1) {
        try { await rm(root, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }); break; } catch { await sleep(150); }
      }
    }
  }
  writeFileSync(reportPath, JSON.stringify(audit, null, 2), "utf8");
  console.error("[cleanup] complete");
  if (audit.failed.length > 0) process.exitCode = 1;
}
"""


def find_browser() -> str | None:
    candidates = [
        os.environ.get("SE_VERIFY_BROWSER"),
        shutil.which("chrome"),
        shutil.which("msedge"),
    ]
    for root in (
        os.environ.get("PROGRAMFILES"),
        os.environ.get("PROGRAMFILES(X86)"),
        os.environ.get("LOCALAPPDATA"),
    ):
        if root:
            candidates.extend(
                str(Path(root) / relative)
                for relative in (
                    "Google/Chrome/Application/chrome.exe",
                    "Microsoft/Edge/Application/msedge.exe",
                    "Chromium/Application/chrome.exe",
                )
            )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    if not UI.is_dir():
        print(f"VERIFY_97_FAILED: missing UI directory {UI}")
        return 1
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    node = shutil.which("node")
    if not node or not npm:
        print(f"VERIFY_97_FAILED: node={node!r} npm={npm!r}")
        return 1
    vitest_cli = UI / "node_modules" / "vitest" / "vitest.mjs"
    if not vitest_cli.is_file():
        print(f"VERIFY_97_FAILED: missing vitest CLI {vitest_cli}")
        return 1
    browser = find_browser()
    if not browser:
        print("VERIFY_97_FAILED: Chromium browser not found; set SE_VERIFY_BROWSER to chrome.exe")
        return 1

    print("VERIFY_97 ticket=97 generic-run-workbench nonce=" + TOKEN)
    print(f"VERIFY_97 repo={REPO}")
    print(f"VERIFY_97 real_browser={browser}")
    with tempfile.TemporaryDirectory(prefix=f"ticket97-{TOKEN}-") as temp_name:
        temp = Path(temp_name)
        spec = UI / "src" / "__tests__" / f"{VITEST_FILTER}.test.tsx"
        config = temp / "vitest.verify97.config.mts"
        runtime_report = temp / "runtime-report.json"
        build_probe = temp / f"{PROBE_FILTER}.mjs"
        build_report = temp / "build-report.json"
        app_probe = temp / f"ticket_97_app_service_probe_{TOKEN}.mjs"
        app_report = temp / "app-service-report.json"
        browser_probe = temp / f"verify97_browser_cdp_{TOKEN}.mjs"
        browser_report = temp / "browser-report.json"
        runtime_script = VITEST_SPEC.replace("__PROBE_FILTER__", VITEST_FILTER).replace(
            "__REPORT_PATH__", json.dumps(str(runtime_report))
        )
        vitest_config = (
            """
export default ({
  root: __ROOT__,
  cacheDir: __CACHE__,
  esbuild: { jsx: "automatic" },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-utils/setup.ts"],
    include: ["src/__tests__/__FILTER__.test.tsx"],
    hookTimeout: 20000,
    testTimeout: 30000,
  },
});
""".replace("__ROOT__", json.dumps(str(UI).replace("\\", "/")))
            .replace("__CACHE__", json.dumps(str(temp / "vite-node-cache").replace("\\", "/")))
            .replace("__FILTER__", VITEST_FILTER)
        )

        state = {
            "created_spec": False,
            "vitest_exit": None,
            "build_exit": None,
            "browser_exit": None,
        }
        try:
            spec.write_text(runtime_script, encoding="utf-8", newline="\n")
            state["created_spec"] = True
            config.write_text(vitest_config, encoding="utf-8", newline="\n")
            build_probe.write_text(BUILD_PROBE, encoding="utf-8", newline="\n")
            app_probe.write_text(APP_SERVICE_PROBE, encoding="utf-8", newline="\n")
            browser_probe.write_text(BROWSER_PROBE, encoding="utf-8", newline="\n")

            rc = run(
                [node, str(app_probe), str(UI), str(app_report), RUN_ID, TOKEN],
                temp,
                "app-service-http",
            )
            state["app_exit"] = rc
            if rc != 0:
                print(f"VERIFY_97_SUMMARY STAGE=app-service-http EXIT={rc} RESULT=RED")
                return rc if rc > 0 else 1

            rc = run(
                [
                    node,
                    str(vitest_cli),
                    "run",
                    f"src/__tests__/{VITEST_FILTER}.test.tsx",
                    "--config",
                    str(config),
                    "--reporter=verbose",
                    "--disableConsoleIntercept",
                    "--maxWorkers=1",
                    "--minWorkers=1",
                    "--no-file-parallelism",
                ],
                UI,
                "vitest-runtime",
            )
            state["vitest_exit"] = rc
            if rc != 0:
                print(f"VERIFY_97_SUMMARY STAGE=vitest EXIT={rc} RESULT=RED")
                return rc if rc > 0 else 1

            rc = run(
                [node, str(build_probe), str(UI), str(build_report)], temp, "vite-module-graph"
            )
            state["build_exit"] = rc
            if rc != 0:
                print(f"VERIFY_97_SUMMARY STAGE=build-graph EXIT={rc} RESULT=RED")
                return rc if rc > 0 else 1

            rc = run(
                [node, str(browser_probe), str(UI), browser, str(browser_report), RUN_ID, TOKEN],
                temp,
                "real-chromium-e2e",
            )
            state["browser_exit"] = rc
            if rc != 0:
                print(f"VERIFY_97_SUMMARY STAGE=real-chromium-e2e EXIT={rc} RESULT=RED")
                return rc if rc > 0 else 1

            if (
                not runtime_report.is_file()
                or not build_report.is_file()
                or not app_report.is_file()
                or not browser_report.is_file()
            ):
                print("VERIFY_97_FAILED: structured check reports missing")
                return 1
            runtime = json.loads(runtime_report.read_text(encoding="utf-8"))
            graph = json.loads(build_report.read_text(encoding="utf-8"))
            app = json.loads(app_report.read_text(encoding="utf-8"))
            real_browser = json.loads(browser_report.read_text(encoding="utf-8"))
            total = (
                int(runtime["checks"])
                + int(graph["checks"])
                + int(app["checks"])
                + int(real_browser["checks"])
            )
            failed = (
                len(runtime["failed"])
                + len(graph["failed"])
                + len(app["failed"])
                + len(real_browser["failed"])
            )
            if failed != 0 or total == 0:
                print(
                    f"VERIFY_97_FAILED: runtime_checks={runtime['checks']} app_service_checks={app['checks']} graph_checks={graph['checks']} browser_checks={real_browser['checks']} failed={failed}"
                )
                return 1
            print(
                f"\nVERIFY_97_SUMMARY RESULT=GREEN RUNTIME_CHECKS={runtime['checks']} "
                f"APP_SERVICE_CHECKS={app['checks']} BUILD_GRAPH_CHECKS={graph['checks']} "
                f"REAL_BROWSER_CHECKS={real_browser['checks']} TOTAL_CHECKS={total} "
                f"VITEST_TESTS=10 APP_SERVICE_EXIT={state['app_exit']} "
                f"VITEST_EXIT={state['vitest_exit']} BUILD_EXIT={state['build_exit']} BROWSER_EXIT={state['browser_exit']}"
            )
            print(f"VERIFY_97_OK ticket=97 checks={total} runtime_tests=10 nonce={TOKEN}")
            return 0
        finally:
            # Only delete the uniquely nonce-named file this process created.
            if state["created_spec"] and spec.is_file():
                spec.unlink()
            # TemporaryDirectory removes the config, reports and isolated Vite caches.
            print("VERIFY_97_CLEANUP temporary_spec_removed=" + str(not spec.exists()))


if __name__ == "__main__":
    sys.exit(main())
