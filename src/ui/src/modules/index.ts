import type { ModuleManifest } from "../core/registry";

/**
 * Production module aggregation entry.
 * Each future feature contributes a static manifest here; this step intentionally ships none.
 * Importing this module performs no requests, file reads or state changes.
 */
export const builtInModules: readonly ModuleManifest[] = [];
