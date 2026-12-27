import type { ConnectedHarness } from "./types";

/**
 * External harnesses connected in the current product runtime. This mirrors the
 * v1 CLI-agent registry, where Claude is the only connected harness.
 */
export const CURRENT_HARNESSES: readonly ConnectedHarness[] = Object.freeze([
  Object.freeze({ id: "claude", name: "Claude Code", brand: "claude" }),
]);
