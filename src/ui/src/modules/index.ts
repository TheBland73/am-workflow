import type { ModuleManifest } from "../core/registry";
import { runOverviewModule } from "./run-overview/manifest";
import { evidenceModule } from "./evidence/manifest";
import { flowModule } from "./flow/manifest";
import { evaluationModule } from "./evaluation/manifest";
import { usageModule } from "./usage/manifest";
import { settingsModule } from "./settings/manifest";
import { startModule } from "./start/manifest";
import { homeModule } from "./home/manifest";

/**
 * Run-scoped contributions mounted inside the run workbench. Adding a flow,
 * timeline or evaluation manifest here adds it to every run's sub-navigation.
 */
export const runModules: readonly ModuleManifest[] = [runOverviewModule, evaluationModule, evidenceModule];

/** Run workbench contributions mounted by the browser entry; keeps #97's base aggregate contract intact. */
export const workbenchRunModules: readonly ModuleManifest[] = [...runModules, flowModule, usageModule];

/**
 * Production module aggregation entry.
 * A new application module contributes its own folder and one static manifest here.
 * Importing this module performs no requests, file reads or state changes.
 */
export const workbenchModules: readonly ModuleManifest[] = [homeModule, startModule, settingsModule];
