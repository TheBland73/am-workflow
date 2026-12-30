import { StrictMode, useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { createCapabilityContext, validateRegistry } from "./core/registry";
import type { CapabilityId, ModuleRegistry, NavigationLocation } from "./core/registry";
import { workbenchModules } from "./modules";
import { AppShell, CURRENT_HARNESSES } from "./shell";
import type { NavigationContext } from "./shell";
import { useHostCapabilities } from "./shell/use-host-capabilities";
import { createHttpPreferencesClient, PreferencesProvider } from "./shell/preferences";
import { Button, EmptyState } from "./shared/ui";
import { ErrorBoundary } from "./app/ErrorBoundary";
import { runPathFromNavigation } from "./workbench/run-route";
import "./styles/tokens.css";

const preferencesClient = createHttpPreferencesClient();
const DEFAULT_LOCATION: NavigationLocation = { moduleId: "app-home", viewId: "home" };
const START_LOCATION: NavigationLocation = { moduleId: "app-start", viewId: "new" };

function initialLocation(): NavigationLocation {
  const path = window.location.pathname.replace(/\/+$/, "");
  return path === "/start" ? START_LOCATION : DEFAULT_LOCATION;
}

function ShellRoot() {
  const host = useHostCapabilities();
  const [location, setLocation] = useState<NavigationLocation>(initialLocation);

  useEffect(() => {
    document.title = "Software Engine · 工作台";
  }, []);

  const activeIds = useMemo<readonly CapabilityId[]>(
    () => host.facts.filter((item) => item.active).map((item) => item.id),
    [host.facts],
  );
  const declaredIds = useMemo(
    () => [...new Set(workbenchModules.flatMap((module) => [...module.requires]))],
    [],
  );
  // Declared capabilities define the static module graph. Host facts decide which entries are live,
  // so revoking one capability must disable its views inside AppShell instead of crashing the shell.
  const registryResult = useMemo(() => validateRegistry({ modules: workbenchModules, capabilities: declaredIds }), [declaredIds]);
  const capabilityContext = useMemo(() => createCapabilityContext(activeIds, host.facts), [activeIds, host.facts]);
  const navigate = useCallback((next: NavigationLocation) => {
    const runPath = runPathFromNavigation(next);
    if (runPath !== null) {
      window.location.assign(runPath);
      return;
    }
    setLocation(next);
  }, []);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);

  if (host.status === "error") {
    return (
      <main className="se-shell-boot">
        <EmptyState title="工作台暂时没有连上本机服务" description={`${host.error ?? "未能读取本机能力列表。"} 设置没有写入，也不会回退成假的环境结果。请确认应用服务仍在运行。`}>
          <Button variant="primary" onClick={() => host.refresh(true)}>重新读取</Button>
        </EmptyState>
      </main>
    );
  }
  if (host.status === "loading") {
    return <main className="se-shell-boot" role="status" aria-live="polite"><span className="se-settings__spinner" aria-hidden="true" /><p>正在连接本机工作台…</p></main>;
  }

  if (!registryResult.ok) {
    const details = registryResult.errors.map((item) => `${item.path}: ${item.message}`).join("；");
    return (
      <main className="se-shell-boot">
        <EmptyState title="模块注册表与当前能力不匹配" description={details || "注册表校验没有通过。"} />
      </main>
    );
  }

  const registry: ModuleRegistry = registryResult.registry;
  return (
    <PreferencesProvider client={preferencesClient}>
      <AppShell
        registry={registry}
        navigation={navigation}
        capabilities={capabilityContext}
        harnesses={CURRENT_HARNESSES}
        appName="Software Engine"
        subtitle="WORKBENCH · 本机"
        defaultInspectorOpen={false}
      />
    </PreferencesProvider>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Application root element was not found.");

createRoot(root).render(
  <StrictMode>
    <ErrorBoundary>
      <ShellRoot />
    </ErrorBoundary>
  </StrictMode>,
);
