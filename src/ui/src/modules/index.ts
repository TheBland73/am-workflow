import type { ModuleManifest } from "../core/registry";
import { sampleAlphaModule } from "./sample-alpha/manifest";
import { sampleBetaModule } from "./sample-beta/manifest";
import { runOverviewModule } from "./run-overview/manifest";
import { evidenceModule } from "./evidence/manifest";
import { flowModule } from "./flow/manifest";
import { evaluationModule } from "./evaluation/manifest";
import { settingsModule } from "./settings/manifest";
import { startModule } from "./start/manifest";
import { homeModule } from "./home/manifest";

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
export const runModules: readonly ModuleManifest[] = [runOverviewModule, evaluationModule, evidenceModule];

/** Run workbench contributions mounted by the browser entry; keeps #97's base aggregate contract intact. */
export const workbenchRunModules: readonly ModuleManifest[] = [...runModules, flowModule];

/**
 * Complete module set mounted by the production workbench. Kept separate from
 * the two-specimen aggregate so existing #89/#91 registry contracts stay exact.
 */
export const workbenchModules: readonly ModuleManifest[] = [...builtInModules, homeModule, startModule, settingsModule];
