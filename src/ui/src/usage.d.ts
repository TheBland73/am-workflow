/**
 * Types for the plain-JS usage shape guard (`usage.js`). The guard stays
 * dependency-free so Node can execute it directly in the Python e2e suite.
 */
import type { UsageSummary } from "./modules/usage/model.ts";

export type UsageLoadState = "ready" | "missing" | "error";

export function isTokenBuckets(value: unknown): boolean;
export function isBucket(value: unknown): boolean;
export function isUsageTicket(value: unknown): boolean;
export function isUsageSummary(value: unknown): value is UsageSummary;
export function usageLoadState(value: unknown): UsageLoadState;
