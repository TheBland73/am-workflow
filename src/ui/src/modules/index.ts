import type { ModuleManifest } from "../core/registry";
import { sampleAlphaModule } from "./sample-alpha/manifest";
import { sampleBetaModule } from "./sample-beta/manifest";

/**
 * Production module aggregation entry.
 * A new built-in module contributes its own folder and one static manifest here.
 * Importing this module performs no requests, file reads or state changes.
 */
export const builtInModules: readonly ModuleManifest[] = [sampleAlphaModule, sampleBetaModule];
