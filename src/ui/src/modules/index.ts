import type { ModuleManifest } from "../core/registry";
import { sampleAlphaModule } from "./sample-alpha/manifest";
import { sampleBetaModule } from "./sample-beta/manifest";
import { runOverviewModule } from "./run-overview/manifest";

/**
 * Production module aggregation entry.
 * A new built-in module contributes its own folder and one static manifest here.
 * Importing this module performs no requests, file reads or state changes.
 */
export const builtInModules: readonly ModuleManifest[] = [sampleAlphaModule, sampleBetaModule];

/**
 * Run-scoped contributions mounted inside the run workbench. Adding a flow,
 * timeline or evaluation manifest here adds it to every run's sub-navigation.
 * The standalone demonstration modules above remain unchanged.
 */
export const runModules: readonly ModuleManifest[] = [runOverviewModule];
