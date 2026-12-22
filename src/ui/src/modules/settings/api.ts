import type { DiagnosticsBundle } from "../../../../shared/diagnostics-contract.ts";
import type { EnvironmentSnapshot } from "../../../../shared/environment-contract.ts";
import type { CapabilityItem } from "../../../../shared/environment-contract.ts";
import type { DiagnosticsAbout } from "../../../../shared/diagnostics-contract.ts";
import { apiRequest } from "../../shell/preferences";

export type { EnvironmentSnapshot, CapabilityItem, DiagnosticsBundle, DiagnosticsAbout };

export function fetchEnvironment(): Promise<EnvironmentSnapshot> {
  return apiRequest<EnvironmentSnapshot>("/api/environment");
}

export function startEnvironmentCheck(): Promise<EnvironmentSnapshot> {
  return apiRequest<EnvironmentSnapshot>("/api/environment/check", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
}

export function fetchCapabilities(): Promise<{ readonly items: readonly CapabilityItem[] }> {
  return apiRequest<{ readonly items: readonly CapabilityItem[] }>("/api/capabilities");
}

export function fetchAbout(): Promise<DiagnosticsAbout> {
  return apiRequest<DiagnosticsAbout>("/api/about");
}

export function fetchDiagnosticsBundle(): Promise<DiagnosticsBundle> {
  return apiRequest<DiagnosticsBundle>("/api/diagnostics");
}

export const CAPABILITIES_CHANGED_EVENT = "se:capabilities-changed";
