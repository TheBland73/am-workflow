/// <reference types="vite/client" />
/**
 * Independent #91 harness. It consumes only public package-root entries and
 * injects a throwing lazy view in memory; production sources stay untouched.
 */
import { StrictMode, lazy, useCallback, useMemo, useState } from "react";
import type { LazyExoticComponent, ComponentType } from "react";
import { createRoot } from "react-dom/client";
import {
  createCapabilityContext,
  isModuleEnabled,
  listCommands,
  listNavigation,
  resolveView,
  validateRegistry,
} from "../../src/ui/src/core/registry";
import type {
  CapabilityId,
  ModuleManifest,
  ModuleRegistry,
  ModuleSurfaceProps,
  NavigationLocation,
} from "../../src/ui/src/core/registry";
import { builtInModules } from "../../src/ui/src/modules";
import { AppShell } from "../../src/ui/src/shell";
import type { NavigationContext } from "../../src/ui/src/shell";

const PREVIEW_CAPABILITIES: readonly CapabilityId[] = ["run:read", "library:read", "settings:read", "beta:shell"];
const INJECTED_ALPHA = "VERIFY91_INJECTED_FAULT_sample-alpha";
const INJECTED_BETA = "VERIFY91_INJECTED_FAULT_sample-beta";

type FaultMode = "none" | "alpha" | "beta";

function AlphaHarness({ context }: ModuleSurfaceProps) {
  const [count, setCount] = useState(0);
  return (
    <section data-verify91="alpha-good">
      <h1>Alpha harness view</h1>
      <p>alpha local count {count}</p>
      <button type="button" onClick={() => setCount((value) => value + 1)}>alpha local +1</button>
      <button type="button" onClick={() => context.notify({ tone: "info", title: "Alpha harness notice" })}>alpha notify</button>
    </section>
  );
}

function BetaHarness({ context }: ModuleSurfaceProps) {
  const [flipped, setFlipped] = useState(false);
  return (
    <section data-verify91="beta-good">
      <h1>Beta harness view</h1>
      <p>beta local side {flipped ? "B" : "A"}</p>
      <button type="button" onClick={() => setFlipped((value) => !value)}>beta local flip</button>
      <button type="button" onClick={() => context.notify({ tone: "success", title: "Beta harness notice" })}>beta notify</button>
    </section>
  );
}

function AlphaFault(): never {
  throw new Error(INJECTED_ALPHA);
}

function BetaFault(): never {
  throw new Error(INJECTED_BETA);
}

const GoodAlpha = lazy(async () => ({ default: AlphaHarness }));
const GoodBeta = lazy(async () => ({ default: BetaHarness }));
const FaultAlpha = lazy(async () => ({ default: AlphaFault }));
const FaultBeta = lazy(async () => ({ default: BetaFault }));

function isReactLazy(value: unknown): boolean {
  return (
    (typeof value === "object" || typeof value === "function")
    && value !== null
    && (value as { $$typeof?: unknown }).$$typeof === Symbol.for("react.lazy")
  );
}

function rawModules(): readonly unknown[] {
  return builtInModules.map((module) => ({
    id: module.id,
    title: module.title,
    description: module.description ?? null,
    scope: module.scope,
    order: module.order,
    requires: [...module.requires],
    views: module.views.map((view) => ({
      id: view.id,
      title: view.title,
      description: view.description ?? null,
      componentType: typeof view.component,
      componentIsReactLazy: isReactLazy(view.component),
    })),
    nav: module.nav
      ? {
          viewId: module.nav.viewId,
          group: module.nav.group,
          label: module.nav.label ?? null,
          hasIcon: module.nav.icon !== undefined && module.nav.icon !== null,
        }
      : null,
    inspector: module.inspector ? { id: module.inspector.id, title: module.inspector.title } : null,
    commands: (module.commands ?? []).map((command) => ({
      id: command.id,
      title: command.title,
      description: command.description ?? null,
      keywords: [...(command.keywords ?? [])],
      runType: typeof command.run,
    })),
  }));
}

function declaredCapabilities(): readonly CapabilityId[] {
  const required = builtInModules.flatMap((module) => [...module.requires]);
  return Array.from(new Set<CapabilityId>([...PREVIEW_CAPABILITIES, ...required]));
}

function probeContract(): unknown {
  const modules = rawModules();
  const declared = declaredCapabilities();
  const validation = validateRegistry({ modules: builtInModules, capabilities: declared });
  if (!validation.ok) {
    return {
      moduleCount: builtInModules.length,
      modules,
      declaredCapabilities: declared,
      validation: { ok: false, errors: validation.errors.map((error) => ({ code: error.code, path: error.path, message: error.message })) },
    };
  }
  const registry = validation.registry;
  const previewCapabilities = createCapabilityContext(PREVIEW_CAPABILITIES);
  const navigation = listNavigation(registry, previewCapabilities);
  const commands = listCommands(registry, previewCapabilities);
  const resolved = navigation.map((entry) => {
    const result = resolveView(registry, { moduleId: entry.moduleId, viewId: entry.viewId }, previewCapabilities);
    if (result.status === "available") {
      return {
        status: "available",
        moduleId: result.module.id,
        viewId: result.view.id,
        viewTitle: result.view.title,
        hasInspector: Boolean(result.inspector),
      };
    }
    if (result.status === "disabled") return { status: "disabled", missing: [...result.missing] };
    return { status: "unknown", reason: result.reason };
  });
  return {
    moduleCount: builtInModules.length,
    modules,
    declaredCapabilities: declared,
    previewCapabilities: PREVIEW_CAPABILITIES,
    validation: {
      ok: true,
      ids: registry.modules.map((module) => module.id),
      capabilities: [...registry.capabilities],
    },
    enabledUnderPreview: builtInModules.map((module) => ({ id: module.id, enabled: isModuleEnabled(module, previewCapabilities) })),
    navigation: navigation.map((entry) => ({
      moduleId: entry.moduleId,
      viewId: entry.viewId,
      title: entry.title,
      group: entry.group,
      hasIcon: Boolean(entry.icon),
    })),
    commands: commands.map((entry) => ({
      moduleId: entry.moduleId,
      id: entry.id,
      title: entry.title,
      description: entry.description ?? null,
      keywords: [...entry.keywords],
    })),
    resolved,
  };
}

function modulesWithFault(fault: FaultMode): readonly ModuleManifest[] {
  return builtInModules.map((module) => {
    const faultAlpha = fault === "alpha" && module.id === "sample-alpha";
    const faultBeta = fault === "beta" && module.id === "sample-beta";
    if (!faultAlpha && !faultBeta) return module;
    const injected: LazyExoticComponent<ComponentType<ModuleSurfaceProps>> = faultAlpha ? FaultAlpha : FaultBeta;
    return {
      ...module,
      views: module.views.map((view, index) => (index === 0 ? { ...view, component: injected } : view)),
    };
  });
}

function HarnessHost({ registry, declared }: { readonly registry: ModuleRegistry; readonly declared: readonly CapabilityId[] }) {
  const capabilities = useMemo(() => createCapabilityContext(declared), [declared]);
  const initialLocation = useMemo<NavigationLocation>(() => {
    const first = listNavigation(registry, capabilities)[0];
    return first ? { moduleId: first.moduleId, viewId: first.viewId } : { moduleId: "__missing__", viewId: "__missing__" };
  }, [registry, capabilities]);
  const [location, setLocation] = useState<NavigationLocation>(initialLocation);
  const navigate = useCallback((next: NavigationLocation): void => setLocation(next), []);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);
  return (
    <AppShell
      registry={registry}
      navigation={navigation}
      capabilities={capabilities}
      appName="Verify91 Harness"
      subtitle="INDEPENDENT FAULT INJECTION"
    />
  );
}

const params = new URLSearchParams(window.location.search);
const faultValue = params.get("fault");
const fault: FaultMode = faultValue === "alpha" || faultValue === "beta" ? faultValue : "none";
const contract = probeContract();
const declared = declaredCapabilities();
let runtimeRegistry: ModuleRegistry | null = null;
let runtimeError: string | null = null;
try {
  const validation = validateRegistry({ modules: modulesWithFault(fault), capabilities: declared });
  if (!validation.ok) {
    runtimeError = validation.errors.map((error) => `${error.path}: ${error.message}`).join("; ");
  } else {
    runtimeRegistry = validation.registry;
  }
} catch (error) {
  runtimeError = error instanceof Error ? error.message : String(error);
}

(window as unknown as { __verify91Harness: unknown }).__verify91Harness = {
  ready: true,
  fault,
  contract,
  runtimeError,
  goodLazyFlags: {
    alpha: isReactLazy(GoodAlpha),
    beta: isReactLazy(GoodBeta),
  },
};

const root = document.getElementById("root");
if (!root) throw new Error("Verify91 harness root is missing.");

createRoot(root).render(
  <StrictMode>
    {runtimeRegistry ? (
      <HarnessHost registry={runtimeRegistry} declared={declared} />
    ) : (
      <pre data-verify91="harness-error">{runtimeError ?? "harness registry unavailable"}</pre>
    )}
  </StrictMode>,
);
