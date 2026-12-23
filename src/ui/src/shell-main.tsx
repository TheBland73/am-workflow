import { StrictMode, useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { createCapabilityContext, validateRegistry } from "./core/registry";
import type { CapabilityId, ModuleRegistry, NavigationLocation } from "./core/registry";
import { workbenchModules } from "./modules";
import { CAPABILITIES_CHANGED_EVENT } from "./modules/settings/api";
import { AppShell } from "./shell";
import type { NavigationContext } from "./shell";
import { apiRequest, createHttpPreferencesClient, PreferencesProvider } from "./shell/preferences";
import { Button, EmptyState } from "./shared/ui";
import { ErrorBoundary } from "./app";
import "./styles/tokens.css";

const preferencesClient = createHttpPreferencesClient();
const DEFAULT_LOCATION: NavigationLocation = { moduleId: "app-settings", viewId: "preferences" };
const START_LOCATION: NavigationLocation = { moduleId: "app-start", viewId: "new" };

function initialLocation(): NavigationLocation {
  const path = window.location.pathname.replace(/\/+$/, "");
  return path === "/start" ? START_LOCATION : DEFAULT_LOCATION;
}

interface CapabilityPayload {
  readonly items?: unknown;
}

function isCapabilityList(value: unknown): value is readonly { id: string; active: boolean }[] {
  return Array.isArray(value) && value.every((item) => typeof item === "object" && item !== null
    && typeof (item as { id?: unknown }).id === "string" && typeof (item as { active?: unknown }).active === "boolean");
}

function ShellRoot() {
  const [capabilities, setCapabilities] = useState<readonly { id: string; active: boolean }[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [location, setLocation] = useState<NavigationLocation>(initialLocation);

  const loadCapabilities = useCallback(async (): Promise<void> => {
    try {
      const payload = await apiRequest<CapabilityPayload>("/api/capabilities");
      if (!isCapabilityList(payload.items)) throw new Error("能力列表响应格式无效。");
      setCapabilities(payload.items);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error && cause.message ? cause.message : "未能读取本机能力列表。");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCapabilities();
    const refresh = (): void => { void loadCapabilities(); };
    window.addEventListener(CAPABILITIES_CHANGED_EVENT, refresh);
    return () => window.removeEventListener(CAPABILITIES_CHANGED_EVENT, refresh);
  }, [loadCapabilities]);

  useEffect(() => {
    document.title = "Software Engine · 工作台";
  }, []);

  const activeIds = useMemo<readonly CapabilityId[]>(
    () => (capabilities ?? []).filter((item) => item.active).map((item) => item.id),
    [capabilities],
  );
  const registryResult = useMemo(() => validateRegistry({ modules: workbenchModules, capabilities: activeIds }), [activeIds]);
  const capabilityContext = useMemo(() => createCapabilityContext(activeIds), [activeIds]);
  const navigate = useCallback((next: NavigationLocation) => setLocation(next), []);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);

  if (capabilities === null) {
    if (!loading && error !== null) {
      return (
        <main className="se-shell-boot">
          <EmptyState title="工作台暂时没有连上本机服务" description={`${error} 设置没有写入，也不会回退成假的环境结果。请确认应用服务仍在运行。`}>
            <Button variant="primary" onClick={() => { setLoading(true); void loadCapabilities(); }}>重新读取</Button>
          </EmptyState>
        </main>
      );
    }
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
