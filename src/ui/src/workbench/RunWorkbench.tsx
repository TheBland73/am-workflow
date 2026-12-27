import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  createCapabilityContext,
  isModuleEnabled,
  resolveView,
  validateRegistry,
} from "../core/registry";
import type { CapabilityFact, CapabilityId, ModuleManifest, ModuleRegistry, NavigationLocation } from "../core/registry";
import { isRunId } from "../../../shared/app-contract.ts";
import { AppShell } from "../shell/AppShell";
import { CURRENT_HARNESSES } from "../shell/harness-integrations";
import type { ConnectedHarness } from "../shell/types";
import { applyTheme } from "../shared/ui";
import type { ThemePreference } from "../shared/ui";
import { runPath } from "./run-route";
import "./workbench.css";

export interface RunWorkbenchProps {
  readonly runId: string;
  readonly modules: readonly ModuleManifest[];
  readonly initialTheme?: ThemePreference;
  /** Host-granted capabilities. Omitted means every capability declared by the contributions. */
  readonly activeCapabilities?: readonly CapabilityId[];
  /** Host-provided active/inactive facts used only to explain disabled entries. */
  readonly capabilityFacts?: readonly CapabilityFact[];
  /** Optional navigation adapter; production defaults to a full-page same-origin navigation. */
  readonly navigateTo?: (path: string) => void;
  /** External harnesses connected by the host. */
  readonly harnesses?: readonly ConnectedHarness[];
}

function createRegistry(modules: readonly ModuleManifest[]): ModuleRegistry {
  const required = modules.flatMap((module) => [...module.requires]);
  const checked = validateRegistry({ modules, capabilities: [...new Set(required)] });
  if (!checked.ok) throw new Error(checked.errors.map((error) => error.message).join("；"));
  return checked.registry;
}

function defaultView(module: ModuleManifest | undefined) {
  return module?.views.find((candidate) => candidate.id === module.nav?.viewId) ?? module?.views[0];
}

function writeTab(module: ModuleManifest, viewId: string, available: readonly ModuleManifest[]): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  const firstModule = available[0];
  if (firstModule?.id === module.id && defaultView(firstModule)?.id === viewId) url.searchParams.delete("tab");
  else if (defaultView(module)?.id === viewId) url.searchParams.set("tab", module.id);
  else url.searchParams.set("tab", viewId);
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

/**
 * Generic host for run-scoped contributions. It owns route/theme/navigation,
 * and knows nothing about health projection or any particular module.
 */
export function RunWorkbench({
  runId,
  modules,
  initialTheme = "light",
  activeCapabilities,
  capabilityFacts,
  navigateTo,
  harnesses = CURRENT_HARNESSES,
}: RunWorkbenchProps) {
  const registry = useMemo(() => createRegistry(modules), [modules]);
  const capabilities = useMemo(
    () => createCapabilityContext(activeCapabilities ?? registry.capabilities, capabilityFacts),
    [activeCapabilities, capabilityFacts, registry],
  );
  const available = useMemo(
    () => [...registry.modules].sort((a, b) => a.order - b.order).filter((module) => isModuleEnabled(module, capabilities)),
    [registry, capabilities],
  );
  const [theme, setTheme] = useState<ThemePreference>(initialTheme);
  const [draftRunId, setDraftRunId] = useState(runId);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const locationFrom = useCallback((tab: string | null): NavigationLocation => {
    const requested = tab?.trim() ?? "";
    const moduleMatch = (module: ModuleManifest) => module.id === requested;
    const viewMatch = (module: ModuleManifest) => module.views.some((view) => view.id === requested);
    const chosen = requested.length === 0
      ? available[0]
      : available.find(moduleMatch) ?? available.find(viewMatch) ?? available[0];
    if (chosen) {
      const view = requested.length > 0 && viewMatch(chosen) && !moduleMatch(chosen)
        ? chosen.views.find((candidate) => candidate.id === requested)
        : defaultView(chosen);
      return { moduleId: chosen.id, viewId: view?.id ?? "unavailable", runId };
    }
    // Keep a known contribution resolvable as disabled so the shell can name its missing capabilities.
    const known = requested.length === 0
      ? registry.modules[0]
      : registry.modules.find(moduleMatch) ?? (available.length === 0 ? registry.modules.find(viewMatch) : undefined);
    if (known) {
      const view = requested.length > 0 && viewMatch(known) && !moduleMatch(known)
        ? known.views.find((candidate) => candidate.id === requested)
        : defaultView(known);
      return { moduleId: known.id, viewId: view?.id ?? "unavailable", runId };
    }
    return { moduleId: "unavailable", viewId: "unavailable", runId };
  }, [available, capabilities, registry, runId]);

  const [location, setLocation] = useState<NavigationLocation>(() => {
    const search = typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("tab");
    return locationFrom(search);
  });

  const navigate = useCallback((next: NavigationLocation): void => {
    const module = registry.modules.find((candidate) => candidate.id === next.moduleId);
    const view = module?.views.find((candidate) => candidate.id === next.viewId);
    if (!module || !view || !isModuleEnabled(module, capabilities)) return;
    const target: NavigationLocation = { moduleId: module.id, viewId: view.id, runId };
    setLocation(target);
    writeTab(module, view.id, available);
  }, [available, capabilities, registry, runId]);

  const navigation = useMemo(() => ({ location, navigate }), [location, navigate]);
  useEffect(() => {
    const dispose = applyTheme(theme);
    return dispose;
  }, [theme]);
  useEffect(() => {
    setDraftRunId(runId);
    setSwitchError(null);
  }, [runId]);
  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const onPopState = (): void => {
      const tab = new URLSearchParams(window.location.search).get("tab");
      setLocation(locationFrom(tab));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [locationFrom]);

  const resolution = resolveView(registry, location, capabilities);
  const tabs = available.map((module) => {
    const active = resolution.status === "available" && module.id === location.moduleId;
    return (
      <button
        key={module.id}
        type="button"
        className="run-subnav__tab"
        data-module-id={module.id}
        aria-current={active ? "page" : undefined}
        data-active={active}
        onClick={() => { navigate({ moduleId: module.id, viewId: defaultView(module)?.id ?? "unavailable", runId }); }}
      >
        <span>{module.title}</span>
        <small>{module.scope === "run" ? `RUN / ${module.id}` : module.id}</small>
      </button>
    );
  });
  const subnav: ReactNode = tabs.length > 0 ? (
    <nav className="run-subnav" aria-label="运行内导航" data-testid="run-subnav">
      <div className="run-subnav__tabs">{tabs}</div>
      <span className="run-subnav__context">只读工作区 · {runId}</span>
    </nav>
  ) : undefined;
  const current = resolution.status === "available" ? resolution.module.title : "运行工作台";

  const submitRun = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    const nextRunId = draftRunId.trim();
    if (!isRunId(nextRunId)) {
      setSwitchError("请输入有效的运行 ID。");
      return;
    }
    setSwitchError(null);
    const path = runPath(nextRunId);
    if (navigateTo) navigateTo(path);
    else window.location.assign(path);
  };

  const exitRun = (): void => {
    if (navigateTo) navigateTo("/");
    else window.location.assign("/");
  };

  return (
    <AppShell
      registry={registry}
      navigation={navigation}
      capabilities={capabilities}
      harnesses={harnesses}
      subnav={subnav}
      sidebarAction={{ label: "返回工作台", detail: "不影响正在运行的任务", onClick: exitRun }}
      defaultInspectorOpen={false}
      subtitle={`RUN · ${runId}`}
      toolbar={{
        leading: (
          <div className="run-workbench__leading">
            <span className="run-workbench__crumb">运行 <b>/</b> {current}</span>
            <form className="run-switch" aria-label="切换运行" onSubmit={submitRun} noValidate>
              <label htmlFor="run-switcher-input">切换运行</label>
              <input
                id="run-switcher-input"
                name="runId"
                type="text"
                value={draftRunId}
                autoComplete="off"
                spellCheck={false}
                aria-invalid={switchError ? true : undefined}
                aria-describedby={switchError ? "run-switcher-error" : undefined}
                onChange={(event) => {
                  setDraftRunId(event.target.value);
                  if (switchError) setSwitchError(null);
                }}
              />
              <button type="submit">前往</button>
              {switchError ? <span id="run-switcher-error" className="run-switch__error" role="alert">{switchError}</span> : null}
            </form>
          </div>
        ),
        trailing: (
          <div className="run-theme" role="group" aria-label="外观">
            {(["light", "dark"] as const).map((option) => (
              <button key={option} type="button" className="run-theme__option" aria-pressed={theme === option} onClick={() => setTheme(option)}>
                {option === "light" ? "浅色" : "深色"}
              </button>
            ))}
          </div>
        ),
      }}
    />
  );
}
