import type { ComponentType, LazyExoticComponent, ReactNode } from "react";

/** A UI extension point. Shell modules are either app-scoped or run-scoped. */
export type ModuleScope = "app" | "run";

export const NAVIGATION_GROUPS = ["run", "library", "settings"] as const;
export type NavigationGroup = (typeof NAVIGATION_GROUPS)[number];

/** Opaque, host-declared capability marker such as `run:inspect`. */
export type CapabilityId = string;

/** Host-supplied capability fact, including inactive entries and their reason. */
export interface CapabilityFact {
  readonly id: CapabilityId;
  readonly active: boolean;
  readonly label?: string;
  readonly detail?: string;
}

export interface NavigationLocation {
  readonly moduleId: string;
  readonly viewId: string;
  /** Present when the host is mounted for one run; contributions read it from context.location. */
  readonly runId?: string;
}

/** Runtime capability view owned by the host, never by a shell contribution. */
export interface CapabilityContext {
  readonly active: readonly CapabilityId[];
  has(capability: CapabilityId): boolean;
  /** Explain an unavailable or undeclared marker without inventing a reason. */
  describe?(capability: CapabilityId): string;
  /** Last host-provided facts, bounded and read-only. */
  readonly facts?: readonly CapabilityFact[];
}

export type NotificationTone = "info" | "success" | "warning" | "error";

export interface NotificationInput {
  readonly tone?: NotificationTone;
  readonly title: string;
  readonly message?: string;
}

export interface ShellNotification extends NotificationInput {
  readonly id: string;
  readonly tone: NotificationTone;
}

/** Shared, host-controlled surface passed to views, inspectors and commands. */
export interface ModuleContext {
  readonly capabilities: CapabilityContext;
  readonly location: NavigationLocation;
  navigate(location: NavigationLocation): void;
  /** Register the mounted view's unsaved-work guard; pass null when it unmounts. */
  registerLeaveGuard?(guard: (() => boolean) | null): void;
  notify(notification: NotificationInput): void;
}

export interface ModuleSurfaceProps {
  readonly context: ModuleContext;
}

/** A lazily imported view. The component is not invoked by the registry. */
export interface ViewContribution {
  readonly id: string;
  readonly title: string;
  readonly description?: string;
  readonly component: LazyExoticComponent<ComponentType<ModuleSurfaceProps>>;
}

export interface NavigationContribution {
  readonly viewId: string;
  readonly group: NavigationGroup;
  readonly label?: string;
  readonly icon?: ReactNode;
}

export interface InspectorContribution {
  readonly id: string;
  readonly title: string;
  readonly component: ComponentType<ModuleSurfaceProps>;
}

export interface CommandContribution {
  readonly id: string;
  readonly title: string;
  readonly description?: string;
  readonly keywords?: readonly string[];
  readonly run: (context: ModuleContext) => void | Promise<void>;
}

/** Static module declaration. Importing a manifest has no observable side effect. */
export interface ModuleManifest {
  readonly id: string;
  readonly title: string;
  readonly description?: string;
  readonly scope: ModuleScope;
  readonly order: number;
  readonly requires: readonly CapabilityId[];
  readonly views: readonly ViewContribution[];
  readonly nav?: NavigationContribution;
  /** Additional navigation entries for sibling views in this module. */
  readonly navs?: readonly NavigationContribution[];
  readonly inspector?: InspectorContribution;
  readonly commands?: readonly CommandContribution[];
}

export interface RegistryInput {
  readonly modules: readonly ModuleManifest[];
  readonly capabilities: readonly CapabilityId[];
}

export interface ModuleRegistry {
  readonly modules: readonly ModuleManifest[];
  readonly capabilities: readonly CapabilityId[];
}

export type RegistryErrorCode =
  | "invalid-registry"
  | "invalid-contribution"
  | "empty-id"
  | "empty-title"
  | "invalid-order"
  | "invalid-scope"
  | "invalid-navigation-group"
  | "unknown-capability"
  | "unknown-view"
  | "duplicate-module-id"
  | "duplicate-view-id"
  | "duplicate-command-id"
  | "duplicate-inspector-id"
  | "duplicate-capability";

export interface RegistryError {
  readonly code: RegistryErrorCode;
  readonly path: string;
  readonly message: string;
}

export type RegistryValidationResult =
  | { readonly ok: true; readonly registry: ModuleRegistry }
  | { readonly ok: false; readonly errors: readonly RegistryError[] };

export interface NavigationEntry {
  readonly moduleId: string;
  readonly viewId: string;
  readonly title: string;
  readonly group: NavigationGroup;
  readonly icon?: ReactNode;
}

export interface CommandEntry {
  readonly moduleId: string;
  readonly id: string;
  readonly title: string;
  readonly description?: string;
  readonly keywords: readonly string[];
  readonly run: CommandContribution["run"];
}

export type ViewResolution =
  | {
      readonly status: "available";
      readonly module: ModuleManifest;
      readonly view: ViewContribution;
      readonly inspector?: InspectorContribution;
    }
  | {
      readonly status: "disabled";
      readonly module: ModuleManifest;
      readonly view: ViewContribution;
      readonly missing: readonly CapabilityId[];
    }
  | { readonly status: "unknown"; readonly reason: "module" | "view" };
