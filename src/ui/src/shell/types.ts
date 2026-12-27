import type { ReactNode } from "react";
import type { CapabilityContext, ModuleRegistry, NavigationLocation } from "../core/registry";

/** Controlled navigation owned by the host; AppShell never keeps a private route copy. */
export interface NavigationContext {
  readonly location: NavigationLocation;
  readonly navigate: (location: NavigationLocation) => void;
}

/** Host-owned pieces rendered in the top bar alongside the built-in controls. */
export interface ShellToolbarSlots {
  readonly leading?: ReactNode;
  readonly center?: ReactNode;
  readonly trailing?: ReactNode;
}

/** Official brand marks available to the shell's connected-harness rail. */
export type HarnessBrand = "claude";

/** Host-owned description of one external harness currently connected to this workbench. */
export interface ConnectedHarness {
  readonly id: string;
  readonly name: string;
  readonly brand: HarnessBrand;
}

export interface AppShellProps {
  readonly registry: ModuleRegistry;
  readonly navigation: NavigationContext;
  readonly capabilities: CapabilityContext;
  readonly toolbar?: ShellToolbarSlots;
  /** Optional host-owned strip between the top bar and the active view. */
  readonly subnav?: ReactNode;
  /** External harnesses connected by the host; rendered with their official brand marks. */
  readonly harnesses?: readonly ConnectedHarness[];
  readonly appName?: string;
  readonly subtitle?: string;
  readonly defaultInspectorOpen?: boolean;
}
