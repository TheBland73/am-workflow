import { NAVIGATION_GROUPS } from "./types";
import type {
  CapabilityContext,
  CapabilityId,
  CommandEntry,
  ModuleManifest,
  ModuleRegistry,
  NavigationEntry,
  NavigationLocation,
  ViewResolution,
} from "./types";

/** Effective availability is computed from host context; manifests are never changed. */
export function isModuleEnabled(module: ModuleManifest, capabilities: CapabilityContext): boolean {
  return module.requires.every((marker) => capabilities.has(marker));
}

export function missingCapabilities(module: ModuleManifest, capabilities: CapabilityContext): CapabilityId[] {
  return module.requires.filter((marker) => !capabilities.has(marker));
}

/** Enabled navigation entries, grouped run → library → settings, module order within a group. */
export function listNavigation(registry: ModuleRegistry, capabilities: CapabilityContext): NavigationEntry[] {
  const entries: NavigationEntry[] = [];
  for (const group of NAVIGATION_GROUPS) {
    for (const module of registry.modules) {
      if (!isModuleEnabled(module, capabilities)) continue;
      for (const nav of [module.nav, ...(module.navs ?? [])]) {
        if (nav?.group !== group) continue;
        const view = module.views.find((candidate) => candidate.id === nav.viewId);
        if (!view) continue;
        entries.push({
          moduleId: module.id,
          viewId: view.id,
          title: nav.label ?? view.title,
          group,
          ...(nav.icon !== undefined ? { icon: nav.icon } : {}),
        });
      }
    }
  }
  return entries;
}

/** Enabled commands in module order, preserving declaration order inside each module. */
export function listCommands(registry: ModuleRegistry, capabilities: CapabilityContext): CommandEntry[] {
  const entries: CommandEntry[] = [];
  for (const module of registry.modules) {
    if (!isModuleEnabled(module, capabilities)) continue;
    for (const command of module.commands ?? []) {
      entries.push({
        moduleId: module.id,
        id: command.id,
        title: command.title,
        ...(command.description !== undefined ? { description: command.description } : {}),
        keywords: [...(command.keywords ?? [])],
        run: command.run,
      });
    }
  }
  return entries;
}

/** Resolve a host-supplied location without importing or invoking its view. */
export function resolveView(
  registry: ModuleRegistry,
  location: NavigationLocation,
  capabilities: CapabilityContext,
): ViewResolution {
  const module = registry.modules.find((candidate) => candidate.id === location.moduleId);
  if (!module) return { status: "unknown", reason: "module" };
  const view = module.views.find((candidate) => candidate.id === location.viewId);
  if (!view) return { status: "unknown", reason: "view" };
  if (!isModuleEnabled(module, capabilities)) {
    return { status: "disabled", module, view, missing: missingCapabilities(module, capabilities) };
  }
  return {
    status: "available",
    module,
    view,
    ...(module.inspector ? { inspector: module.inspector } : {}),
  };
}
