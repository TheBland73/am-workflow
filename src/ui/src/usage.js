/**
 * Pure shape guard for the read-only /data/usage.json usage panel (#157).
 *
 * usage.json is a side ledger: a valid JSON document with missing fields or
 * wrong types must degrade the *panel* only — it must never throw during
 * render and take down the run view (state / left tree / graph stay visible).
 * Keeping the guard in a plain JS module lets the pytest e2e suite execute it
 * directly with Node (no JSX transformer needed).
 */

/** @param {unknown} value */
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** @param {unknown} value */
function isNonNegInt(value) {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/** @param {unknown} value */
function isNonNegNumber(value) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

/** @param {unknown} value */
export function isTokenBuckets(value) {
  if (!isRecord(value)) return false;
  return ["input", "output", "cache_read", "cache_write", "total"].every((key) =>
    isNonNegInt(value[key]),
  );
}

/** @param {unknown} value */
export function isBucket(value) {
  if (!isRecord(value) || !isTokenBuckets(value.tokens)) return false;
  if (!isNonNegInt(value.records) || !isNonNegInt(value.reported)) return false;
  if (!isNonNegInt(value.unavailable)) return false;
  if (!(value.cost_usd === null || isNonNegNumber(value.cost_usd))) return false;
  if (typeof value.cost_complete !== "boolean") return false;
  if (!isNonNegInt(value.requests) || !isNonNegInt(value.requests_known_records)) return false;
  if (!isNonNegInt(value.tool_calls_known_records) || !isNonNegInt(value.duration_ms)) return false;
  const calls = value.tool_calls;
  if (!isRecord(calls) || !isNonNegInt(calls.total) || !isNonNegInt(calls.errors)) return false;
  if (!isRecord(calls.by_name)) return false;
  return Object.values(calls.by_name).every(isNonNegInt);
}

/** @param {unknown} value */
export function isUsageTicket(value) {
  if (!isRecord(value) || !isTokenBuckets(value.tokens)) return false;
  for (const key of ["ticket", "role", "executor", "status"]) {
    if (typeof value[key] !== "string") return false;
  }
  if (!(value.cost_usd === null || isNonNegNumber(value.cost_usd))) return false;
  if (!(value.requests === null || isNonNegInt(value.requests))) return false;
  if (!(value.tool_calls === null || isNonNegInt(value.tool_calls))) return false;
  if (!(value.harness === null || typeof value.harness === "string")) return false;
  if (!isNonNegInt(value.duration_ms)) return false;
  return true;
}

/** @param {unknown} value */
export function isUsageSummary(value) {
  if (!isRecord(value)) return false;
  if (typeof value.run_id !== "string" || typeof value.generated_at !== "string") return false;
  if (!isNonNegInt(value.records) || !isNonNegInt(value.reported_records)) return false;
  if (!isNonNegInt(value.unavailable_records)) return false;
  if (!isBucket(value.totals)) return false;
  for (const group of [value.by_executor, value.by_harness, value.by_model]) {
    if (!isRecord(group) || !Object.values(group).every(isBucket)) return false;
  }
  if (!Array.isArray(value.by_ticket) || !value.by_ticket.every(isUsageTicket)) return false;
  if (!Array.isArray(value.degraded) || !value.degraded.every((item) => typeof item === "string")) {
    return false;
  }
  if (!isRecord(value.retention) || !isNonNegInt(value.retention.days)) return false;
  if (!(value.retention.expires_at === null || typeof value.retention.expires_at === "string")) {
    return false;
  }
  return true;
}

/**
 * Decide how the panel should treat a parsed usage.json value:
 * "ready" (render it), "missing" (no record; friendly hint) or "error" (degrade).
 * @param {unknown} value
 * @returns {"ready" | "missing" | "error"}
 */
export function usageLoadState(value) {
  if (value === null || value === undefined) return "missing";
  return isUsageSummary(value) ? "ready" : "error";
}
