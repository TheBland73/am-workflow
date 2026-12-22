import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { App, ErrorBoundary } from "./app";
import { isUsageSummary, usageLoadState } from "./usage.js";
import "./styles/tokens.css";

type RunState = { run_id?: string; status?: string };

type TokenBuckets = {
  input: number;
  output: number;
  cache_read: number;
  cache_write: number;
  total: number;
};

type UsageBucket = {
  records: number;
  reported: number;
  unavailable: number;
  tokens: TokenBuckets;
  cost_usd: number | null;
  cost_known_records: number;
  cost_complete: boolean;
  requests: number;
  requests_known_records: number;
  tool_calls: { total: number; errors: number; by_name: Record<string, number> };
  tool_calls_known_records: number;
  duration_ms: number;
};

type UsageTicket = {
  ticket: string;
  role: string;
  executor: string;
  harness: string | null;
  reporter: string;
  status: string;
  tokens: TokenBuckets;
  cost_usd: number | null;
  requests: number | null;
  tool_calls: number | null;
  duration_ms: number;
};

type UsageSummary = {
  schema_version: string;
  run_id: string;
  generated_at: string;
  records: number;
  reported_records: number;
  unavailable_records: number;
  totals: UsageBucket;
  by_executor: Record<string, UsageBucket>;
  by_harness: Record<string, UsageBucket>;
  by_model: Record<string, UsageBucket>;
  by_ticket: UsageTicket[];
  degraded: string[];
  retention: { days: number; expires_at: string | null };
};

type UsageLoad = "loading" | "ready" | "missing" | "error";

function costLabel(usd: number | null, complete: boolean): string {
  if (usd === null || usd === undefined) return "未上报";
  const amount = `USD ${usd.toFixed(6)}`;
  return complete ? amount : `${amount}（不完整）`;
}

function UsagePanel({ usage, load }: { usage: UsageSummary | null; load: UsageLoad }) {
  return (
    <section aria-label="usage" style={{ marginTop: 24, borderTop: "1px solid #ccc", paddingTop: 12 }}>
      <h2>用量与成本（usage）</h2>
      {load === "loading" && <p>正在读取 usage…</p>}
      {load === "missing" && (
        <p>无 usage 记录（旧 run、usage 未启用或尚未执行）——不影响 run 状态与判定。</p>
      )}
      {load === "error" && (
        <p>usage.json 字段缺失或类型异常（已降级显示，run 状态不受影响）。</p>
      )}
      {load === "ready" && usage && isUsageSummary(usage) && (
        <div>
          <p>
            records: {usage.records}（reported {usage.reported_records}，unavailable{" "}
            {usage.unavailable_records}）· retention: {usage.retention.days} 天 · expires_at:{" "}
            {usage.retention.expires_at ?? "—"}
          </p>
          <p>
            tokens — input: {usage.totals.tokens.input} · output: {usage.totals.tokens.output} ·
            cache_read: {usage.totals.tokens.cache_read} · cache_write:{" "}
            {usage.totals.tokens.cache_write} · total: {usage.totals.tokens.total}
          </p>
          <p>
            cost: {costLabel(usage.totals.cost_usd, usage.totals.cost_complete)} · cost_complete:{" "}
            {String(usage.totals.cost_complete)} · requests: {usage.totals.requests} · tool_calls:{" "}
            {usage.totals.tool_calls.total}（errors {usage.totals.tool_calls.errors}）·
            duration_ms: {usage.totals.duration_ms}
          </p>
          {usage.degraded.length > 0 && (
            <p>degraded（未上报 usage 的票）: {usage.degraded.join(", ")}</p>
          )}
          <h3>by_executor</h3>
          <table>
            <thead>
              <tr>
                <th>executor</th>
                <th>records</th>
                <th>tokens.total</th>
                <th>cost</th>
                <th>requests</th>
                <th>tool_calls</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(usage.by_executor).map(([name, bucket]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td>{bucket.records}</td>
                  <td>{bucket.tokens.total}</td>
                  <td>{costLabel(bucket.cost_usd, bucket.cost_complete)}</td>
                  <td>{bucket.requests}</td>
                  <td>{bucket.tool_calls.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>by_ticket</h3>
          <table>
            <thead>
              <tr>
                <th>ticket</th>
                <th>role</th>
                <th>executor</th>
                <th>harness</th>
                <th>status</th>
                <th>tokens.total</th>
                <th>cost_usd</th>
                <th>requests</th>
                <th>tool_calls</th>
              </tr>
            </thead>
            <tbody>
              {usage.by_ticket.map((row) => (
                <tr key={row.ticket}>
                  <td>{row.ticket}</td>
                  <td>{row.role}</td>
                  <td>{row.executor}</td>
                  <td>{row.harness ?? "—"}</td>
                  <td>{row.status}</td>
                  <td>{row.tokens.total}</td>
                  <td>{row.cost_usd === null ? "未上报" : row.cost_usd.toFixed(6)}</td>
                  <td>{row.requests ?? "—"}</td>
                  <td>{row.tool_calls ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

class UsageBoundary extends React.Component<
  { children: React.ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  render(): React.ReactNode {
    if (this.state.failed) {
      return <p>usage 面板显示降级（数据异常），run 状态不受影响。</p>;
    }
    return this.props.children;
  }
}


function UsageRunner() {
  const [state, setState] = useState<RunState | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [usageLoad, setUsageLoad] = useState<UsageLoad>("loading");

  useEffect(() => {
    let active = true;
    fetch("/data/state.json")
      .then((response) => (response.ok ? response.json() : null))
      .then((value) => active && setState(value))
      .catch(() => active && setState(null));
    fetch("/data/usage.json")
      .then((response) => {
        if (response.status === 404) return { value: null };
        if (!response.ok) throw new Error(`usage ${response.status}`);
        return response.json().then((value) => ({ value }));
      })
      .then(({ value }) => {
        if (!active) return;
        const load = usageLoadState(value);
        if (load === "ready") {
          setUsage(value as UsageSummary);
        }
        setUsageLoad(load);
      })
      .catch(() => active && setUsageLoad("error"));
    return () => {
      active = false;
    };
  }, []);

  return (
    <div>
      <p>
        run: {state?.run_id ?? "—"} · status: {state?.status ?? "—"}
      </p>
      <UsageBoundary>
        <UsagePanel usage={usage} load={usageLoad} />
      </UsageBoundary>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    <App />
    <UsageRunner />
  </ErrorBoundary>,
);
