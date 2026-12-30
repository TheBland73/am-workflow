/**
 * Read-only view types for the usage side ledger (#157). The runtime shape
 * guard lives in `src/usage.js`; these declarations mirror exactly what that
 * guard proves before the panel renders a summary.
 */
export interface TokenBuckets {
  readonly input: number;
  readonly output: number;
  readonly cache_read: number;
  readonly cache_write: number;
  readonly total: number;
}

export interface UsageBucket {
  readonly records: number;
  readonly reported: number;
  readonly unavailable: number;
  readonly tokens: TokenBuckets;
  readonly cost_usd: number | null;
  readonly cost_known_records: number;
  readonly cost_complete: boolean;
  readonly requests: number;
  readonly requests_known_records: number;
  readonly tool_calls: {
    readonly total: number;
    readonly errors: number;
    readonly by_name: Record<string, number>;
  };
  readonly tool_calls_known_records: number;
  readonly duration_ms: number;
}

export interface UsageTicket {
  readonly ticket: string;
  readonly role: string;
  readonly executor: string;
  readonly harness: string | null;
  readonly status: string;
  readonly tokens: TokenBuckets;
  readonly cost_usd: number | null;
  readonly requests: number | null;
  readonly tool_calls: number | null;
  readonly duration_ms: number;
}

export interface UsageSummary {
  readonly schema_version: "usage-summary/1";
  readonly run_id: string;
  readonly generated_at: string;
  readonly records: number;
  readonly reported_records: number;
  readonly unavailable_records: number;
  readonly totals: UsageBucket;
  readonly by_executor: Record<string, UsageBucket>;
  readonly by_harness: Record<string, UsageBucket>;
  readonly by_model: Record<string, UsageBucket>;
  readonly by_ticket: readonly UsageTicket[];
  readonly degraded: readonly string[];
  readonly retention: {
    readonly days: number;
    readonly expires_at: string | null;
  };
}

export type UsagePhase = "loading" | "ready" | "missing" | "error";

/** A reported numeric zero stays USD 0.000000; a missing report is never coerced to zero. */
export function formatUsd(usd: number | null): string {
  return usd === null ? "未上报" : `USD ${usd.toFixed(6)}`;
}

/** Cost label: null means unreported, and an incomplete total is always called out explicitly. */
export function costLabel(usd: number | null, complete: boolean): string {
  const amount = formatUsd(usd);
  return complete ? amount : `${amount}（不完整）`;
}
