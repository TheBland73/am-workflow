/**
 * Pure shape and aggregate-consistency guard for the read-only usage panel (#157).
 *
 * usage.json is a side ledger: a valid JSON document with missing fields, wrong
 * types, a future schema version or contradictory aggregate counts must degrade
 * the *panel* only — it must never throw during render and take down the run
 * view (state / left tree / graph stay visible). Keeping the guard in a plain
 * JS module lets the pytest e2e suite execute it directly with Node.
 */

const SUMMARY_SCHEMA_VERSION = "usage-summary/1";
const TOKEN_KEYS = ["input", "output", "cache_read", "cache_write"];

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
function isPositiveInt(value) {
  return isNonNegInt(value) && value > 0;
}

/** @param {unknown} value */
export function isTokenBuckets(value) {
  if (!isRecord(value)) return false;
  if (![...TOKEN_KEYS, "total"].every((key) => isNonNegInt(value[key]))) return false;
  return value.total === TOKEN_KEYS.reduce((sum, key) => sum + value[key], 0);
}

/** @param {unknown} value */
export function isBucket(value) {
  if (!isRecord(value) || !isTokenBuckets(value.tokens)) return false;
  if (!isNonNegInt(value.records) || !isNonNegInt(value.reported)) return false;
  if (!isNonNegInt(value.unavailable)) return false;
  if (value.reported + value.unavailable !== value.records) return false;
  if (!isNonNegInt(value.cost_known_records) || value.cost_known_records > value.reported) return false;
  if (!(value.cost_usd === null || isNonNegNumber(value.cost_usd))) return false;
  if ((value.cost_known_records === 0) !== (value.cost_usd === null)) return false;
  if (typeof value.cost_complete !== "boolean") return false;
  const complete = value.records > 0 && value.unavailable === 0 && value.cost_known_records === value.reported;
  if (value.cost_complete !== complete) return false;
  if (!isNonNegInt(value.requests) || !isNonNegInt(value.requests_known_records)) return false;
  if (value.requests_known_records > value.reported) return false;
  if (value.requests_known_records === 0 && value.requests !== 0) return false;
  if (!isNonNegInt(value.tool_calls_known_records) || value.tool_calls_known_records > value.reported) return false;
  if (!isNonNegInt(value.duration_ms)) return false;
  const calls = value.tool_calls;
  if (!isRecord(calls) || !isNonNegInt(calls.total) || !isNonNegInt(calls.errors)) return false;
  if (calls.errors > calls.total) return false;
  if (!isRecord(calls.by_name)) return false;
  let namedTotal = 0;
  for (const count of Object.values(calls.by_name)) {
    if (!isNonNegInt(count)) return false;
    namedTotal += count;
  }
  if (namedTotal !== calls.total) return false;
  return value.tool_calls_known_records > 0 || (calls.total === 0 && calls.errors === 0);
}

/** @param {unknown} value */
export function isUsageTicket(value) {
  if (!isRecord(value) || !isTokenBuckets(value.tokens)) return false;
  for (const key of ["ticket", "role", "executor", "status"]) {
    if (typeof value[key] !== "string") return false;
  }
  if (value.status !== "reported" && value.status !== "unavailable") return false;
  if (!(value.cost_usd === null || isNonNegNumber(value.cost_usd))) return false;
  if (!(value.requests === null || isNonNegInt(value.requests))) return false;
  if (!(value.tool_calls === null || isNonNegInt(value.tool_calls))) return false;
  if (!(value.harness === null || typeof value.harness === "string")) return false;
  if (!isNonNegInt(value.duration_ms)) return false;
  return true;
}

/** @param {unknown} value */
function isBucketGroup(value) {
  return isRecord(value) && Object.values(value).every(isBucket);
}

/**
 * The three grouping dimensions partition the same records as totals. Integer
 * metrics must add up exactly; cost_usd is deliberately excluded because float
 * addition is not associative.
 * @param {Record<string, any>[]} buckets
 * @param {Record<string, any>} totals
 */
function groupsMatchTotals(buckets, totals) {
  const sums = {
    records: 0,
    reported: 0,
    unavailable: 0,
    cost_known_records: 0,
    requests: 0,
    requests_known_records: 0,
    tool_calls_known_records: 0,
    duration_ms: 0,
  };
  const tokens = { input: 0, output: 0, cache_read: 0, cache_write: 0, total: 0 };
  let callTotal = 0;
  let callErrors = 0;
  for (const bucket of buckets) {
    for (const key of Object.keys(sums)) sums[key] += bucket[key];
    for (const key of Object.keys(tokens)) tokens[key] += bucket.tokens[key];
    callTotal += bucket.tool_calls.total;
    callErrors += bucket.tool_calls.errors;
  }
  return Object.keys(sums).every((key) => sums[key] === totals[key])
    && Object.keys(tokens).every((key) => tokens[key] === totals.tokens[key])
    && callTotal === totals.tool_calls.total
    && callErrors === totals.tool_calls.errors;
}

/**
 * Ticket rows are the per-record projection of the same aggregate. Only
 * reported rows contribute tokens/cost/requests/tool calls; duration includes
 * every row, matching the server's sum formula.
 * @param {Record<string, any>[]} tickets
 * @param {Record<string, any>} totals
 * @param {string[]} degraded
 */
function ticketsMatchTotals(tickets, totals, degraded) {
  if (tickets.length !== totals.records) return false;
  let reported = 0;
  let unavailable = 0;
  let costKnown = 0;
  let requests = 0;
  let requestsKnown = 0;
  let toolCalls = 0;
  let toolCallsKnown = 0;
  let duration = 0;
  const tokens = { input: 0, output: 0, cache_read: 0, cache_write: 0, total: 0 };
  const degradedTickets = [];
  for (const row of tickets) {
    duration += row.duration_ms;
    if (row.status === "unavailable") {
      unavailable += 1;
      degradedTickets.push(row.ticket);
      continue;
    }
    reported += 1;
    for (const key of Object.keys(tokens)) tokens[key] += row.tokens[key];
    if (row.cost_usd !== null) costKnown += 1;
    if (row.requests !== null) {
      requests += row.requests;
      requestsKnown += 1;
    }
    if (row.tool_calls !== null) {
      toolCalls += row.tool_calls;
      toolCallsKnown += 1;
    }
  }
  return reported === totals.reported
    && unavailable === totals.unavailable
    && costKnown === totals.cost_known_records
    && requests === totals.requests
    && requestsKnown === totals.requests_known_records
    && toolCalls === totals.tool_calls.total
    && toolCallsKnown === totals.tool_calls_known_records
    && duration === totals.duration_ms
    && Object.keys(tokens).every((key) => tokens[key] === totals.tokens[key])
    && degraded.length === degradedTickets.length
    && degraded.every((ticket, index) => ticket === degradedTickets[index]);
}

/** @param {unknown} value */
export function isUsageSummary(value) {
  if (!isRecord(value)) return false;
  if (value.schema_version !== SUMMARY_SCHEMA_VERSION) return false;
  if (typeof value.run_id !== "string" || value.run_id.length === 0) return false;
  if (typeof value.generated_at !== "string" || value.generated_at.length === 0) return false;
  if (!isNonNegInt(value.records) || !isNonNegInt(value.reported_records)) return false;
  if (!isNonNegInt(value.unavailable_records)) return false;
  if (value.reported_records + value.unavailable_records !== value.records) return false;
  if (!isBucket(value.totals)) return false;
  if (value.totals.records !== value.records) return false;
  if (value.totals.reported !== value.reported_records) return false;
  if (value.totals.unavailable !== value.unavailable_records) return false;
  for (const group of [value.by_executor, value.by_harness, value.by_model]) {
    if (!isBucketGroup(group) || !groupsMatchTotals(Object.values(group), value.totals)) return false;
  }
  if (!Array.isArray(value.by_ticket) || !value.by_ticket.every(isUsageTicket)) return false;
  if (!Array.isArray(value.degraded) || !value.degraded.every((item) => typeof item === "string")) {
    return false;
  }
  if (!ticketsMatchTotals(value.by_ticket, value.totals, value.degraded)) return false;
  if (!isRecord(value.retention) || !isPositiveInt(value.retention.days)) return false;
  return value.retention.expires_at === null
    || (typeof value.retention.expires_at === "string" && value.retention.expires_at.length > 0);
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
