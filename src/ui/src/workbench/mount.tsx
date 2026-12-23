import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "../app";
import { workbenchRunModules } from "../modules";
import { interventionsModule } from "../modules/interventions/manifest";
import { runIdFromPath } from "./run-route";
import { RunWorkbench } from "./RunWorkbench";
import type { ThemePreference } from "../shared/ui";
import type { CapabilityId } from "../core/registry";

/** Capabilities explicitly granted by the local read-only app host. Declaring a requirement never grants it. */
export const HOST_RUN_CAPABILITIES: readonly CapabilityId[] = Object.freeze(["run:read"]);

export interface MountRunRouteOptions {
  /** Override the host grant (for embedding or capability-off verification). */
  readonly activeCapabilities?: readonly CapabilityId[];
}

function initialTheme(): ThemePreference {
  const requested = new URLSearchParams(window.location.search).get("theme");
  return requested === "light" || requested === "dark" ? requested : "system";
}

/** Browser bootstrap for a run-scoped URL; returns false so other routes keep the host's default app. */
export function mountRunRoute(container: HTMLElement, options: MountRunRouteOptions = {}): boolean {
  const runId = runIdFromPath(window.location.pathname);
  if (runId === null) return false;
  createRoot(container).render(
    <ErrorBoundary>
      <RunWorkbench
        runId={runId}
        modules={[...workbenchRunModules, interventionsModule]}
        initialTheme={initialTheme()}
        activeCapabilities={options.activeCapabilities ?? HOST_RUN_CAPABILITIES}
      />
    </ErrorBoundary>,
  );
  return true;
}
