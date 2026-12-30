/**
 * #157 pure runtime guard: versioned shape plus aggregate consistency, without
 * rendering React or touching a server. Invalid documents must map to "error".
 */
import { describe, expect, it } from "vitest";
import { isBucket, isTokenBuckets, isUsageSummary, usageLoadState } from "../usage.js";

interface TokenFixture {
  input: number;
  output: number;
  cache_read: number;
  cache_write: number;
  total: number;
}

interface BucketFixture {
  records: number;
  reported: number;
  unavailable: number;
  tokens: TokenFixture;
  cost_usd: number | null;
  cost_known_records: number;
  cost_complete: boolean;
  requests: number;
  requests_known_records: number;
  tool_calls: { total: number; errors: number; by_name: Record<string, number> };
  tool_calls_known_records: number;
  duration_ms: number;
}

function reportedBucket(): BucketFixture {
  return {
    records: 1,
    reported: 1,
    unavailable: 0,
    tokens: { input: 100, output: 20, cache_read: 5, cache_write: 0, total: 125 },
    cost_usd: 0.5,
    cost_known_records: 1,
    cost_complete: true,
    requests: 2,
    requests_known_records: 1,
    tool_calls: { total: 3, errors: 1, by_name: { bash: 1, read: 2 } },
    tool_calls_known_records: 1,
    duration_ms: 1234,
  };
}

function validSummary() {
  const bucket = reportedBucket();
  return {
    schema_version: "usage-summary/1",
    run_id: "r",
    generated_at: "2026-12-18T00:00:05Z",
    records: 1,
    reported_records: 1,
    unavailable_records: 0,
    totals: bucket,
    by_executor: { cli: reportedBucket() },
    by_harness: { pi: reportedBucket() },
    by_model: { "deepseek-flash": reportedBucket() },
    by_ticket: [{
      ticket: "T1.1-a1-N_code",
      role: "coder",
      executor: "cli",
      harness: "pi",
      status: "reported",
      tokens: { input: 100, output: 20, cache_read: 5, cache_write: 0, total: 125 },
      cost_usd: 0.5 as number | null,
      requests: 2 as number | null,
      tool_calls: 3 as number | null,
      duration_ms: 1234,
    }],
    degraded: [] as string[],
    retention: { days: 30, expires_at: "2027-01-17T00:00:05Z" as string | null },
  };
}

function emptySummary() {
  const bucket: BucketFixture = {
    records: 0,
    reported: 0,
    unavailable: 0,
    tokens: { input: 0, output: 0, cache_read: 0, cache_write: 0, total: 0 },
    cost_usd: null,
    cost_known_records: 0,
    cost_complete: false,
    requests: 0,
    requests_known_records: 0,
    tool_calls: { total: 0, errors: 0, by_name: {} },
    tool_calls_known_records: 0,
    duration_ms: 0,
  };
  return {
    schema_version: "usage-summary/1",
    run_id: "r",
    generated_at: "2026-12-18T00:00:05Z",
    records: 0,
    reported_records: 0,
    unavailable_records: 0,
    totals: bucket,
    by_executor: {},
    by_harness: {},
    by_model: {},
    by_ticket: [],
    degraded: [],
    retention: { days: 30, expires_at: null },
  };
}

function rejected(mutate: (summary: ReturnType<typeof validSummary>) => void): void {
  const summary = structuredClone(validSummary());
  mutate(summary);
  expect(isUsageSummary(summary)).toBe(false);
  expect(usageLoadState(summary)).toBe("error");
}

describe("usage runtime guard", () => {
  it("accepts a coherent reported summary and a coherent empty ledger", () => {
    expect(isUsageSummary(validSummary())).toBe(true);
    expect(usageLoadState(validSummary())).toBe("ready");
    expect(isUsageSummary(emptySummary())).toBe(true);
    expect(usageLoadState(emptySummary())).toBe("ready");
    expect(usageLoadState(null)).toBe("missing");
    expect(usageLoadState(undefined)).toBe("missing");
  });

  it("rejects missing, unknown and future schema versions", () => {
    const missingVersion: Partial<ReturnType<typeof validSummary>> = validSummary();
    delete missingVersion.schema_version;
    expect(isUsageSummary(missingVersion)).toBe(false);
    expect(usageLoadState(missingVersion)).toBe("error");
    rejected((summary) => { summary.schema_version = "usage-summary/2"; });
    rejected((summary) => { summary.schema_version = "usage-summary/0"; });
    rejected((summary) => { Reflect.set(summary, "schema_version", 1); });
  });

  it("rejects contradictory token, cost and count invariants inside buckets", () => {
    rejected((summary) => { summary.totals.tokens.total += 1; });
    rejected((summary) => { summary.totals.tokens.cache_read += 1; });
    rejected((summary) => { summary.by_executor.cli.tokens.total = 124; });
    rejected((summary) => { summary.totals.records = 2; });
    rejected((summary) => { summary.totals.reported = 0; });
    rejected((summary) => { summary.totals.unavailable = 1; });
    rejected((summary) => { summary.totals.cost_known_records = 2; });
    rejected((summary) => { summary.totals.cost_known_records = 0; });
    rejected((summary) => { summary.totals.cost_usd = null; });
    rejected((summary) => { summary.totals.cost_usd = Number.NaN; });
    rejected((summary) => { summary.totals.cost_complete = false; });
    rejected((summary) => { summary.totals.requests_known_records = 2; });
    rejected((summary) => { summary.totals.requests_known_records = 0; });
    rejected((summary) => { summary.totals.tool_calls_known_records = 2; });
    rejected((summary) => { summary.totals.tool_calls.errors = 4; });
    rejected((summary) => { summary.totals.tool_calls.by_name.bash = 2; });
    const missingCostCount = reportedBucket() as Partial<BucketFixture>;
    delete missingCostCount.cost_known_records;
    expect(isBucket(missingCostCount)).toBe(false);
    expect(isTokenBuckets({ input: 1, output: 1, cache_read: 0, cache_write: 0, total: 3 })).toBe(false);
  });

  it("rejects top-level counters, groups, ticket rows and degraded entries that disagree", () => {
    rejected((summary) => { summary.records = 2; });
    rejected((summary) => { summary.reported_records = 0; });
    rejected((summary) => { summary.unavailable_records = 1; });
    rejected((summary) => { summary.totals.records = 2; });
    rejected((summary) => { summary.totals.reported = 0; });
    rejected((summary) => { Reflect.set(summary.by_executor, "other", reportedBucket()); });
    rejected((summary) => { summary.by_harness.pi.duration_ms = 1; });
    rejected((summary) => { summary.by_model["deepseek-flash"].requests = 3; });
    rejected((summary) => { summary.by_ticket[0].tokens.total = 124; });
    rejected((summary) => { summary.by_ticket[0].tokens.input = 99; });
    rejected((summary) => { summary.by_ticket[0].cost_usd = null; });
    rejected((summary) => { summary.by_ticket[0].requests = null; });
    rejected((summary) => { summary.by_ticket[0].tool_calls = null; });
    rejected((summary) => { summary.by_ticket[0].duration_ms = 1; });
    rejected((summary) => { summary.by_ticket[0].status = "done"; });
    rejected((summary) => { summary.by_ticket.push(structuredClone(summary.by_ticket[0])); });
    rejected((summary) => { summary.by_ticket = []; });
    rejected((summary) => { summary.degraded = ["ghost"]; });
    rejected((summary) => { summary.retention.days = 0; });
    rejected((summary) => { summary.run_id = ""; });
  });
});
