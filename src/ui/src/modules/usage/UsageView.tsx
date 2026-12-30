/**
 * Read-only usage/cost panel (#157). It only reads `usage.json` through the
 * published run-data port; a missing, malformed or unreachable sidecar
 * degrades this panel alone and never touches scheduling or verdict state.
 */
import { Component, useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import type { ModuleContext } from "../../core/registry";
import { HttpRunDataPort, isValidRunId } from "../../core/run/index.ts";
import { runIdFromPath } from "../../workbench/run-route.ts";
import { isUsageSummary, usageLoadState } from "../../usage.js";
import { costLabel, formatUsd } from "./model.ts";
import type { UsageBucket, UsagePhase, UsageSummary, UsageTicket } from "./model.ts";
import "./usage.css";

interface PanelState {
  readonly phase: UsagePhase;
  readonly summary: UsageSummary | null;
  readonly message: string | null;
}

interface UsageBoundaryState {
  readonly failed: boolean;
}

/** Panel-local error boundary: a render fault in usage never takes down the run workbench. */
export class UsageBoundary extends Component<{ readonly children: ReactNode }, UsageBoundaryState> {
  state: UsageBoundaryState = { failed: false };

  static getDerivedStateFromError(): UsageBoundaryState {
    return { failed: true };
  }

  render(): ReactNode {
    if (this.state.failed) {
      return (
        <div className="us-panel us-panel--error" role="alert">
          <h2>usage 面板已降级显示</h2>
          <p>数据异常导致面板渲染失败，run 状态与判定不受影响。</p>
        </div>
      );
    }
    return this.props.children;
  }
}

function ErrorPanel({ message, onRetry }: { readonly message: string; readonly onRetry: () => void }): JSX.Element {
  return (
    <div className="us-panel us-panel--error" role="alert">
      <h2>usage 面板已降级显示</h2>
      <p>{message}。run 状态与判定不受影响。</p>
      <button type="button" className="us-retry" onClick={onRetry}>重试读取</button>
    </div>
  );
}

function ExecutorRow({ name, bucket }: { readonly name: string; readonly bucket: UsageBucket }): JSX.Element {
  return (
    <tr>
      <td><code>{name}</code></td>
      <td>{bucket.records}</td>
      <td>{bucket.tokens.total}</td>
      <td>{costLabel(bucket.cost_usd, bucket.cost_complete)}</td>
      <td>{bucket.requests}</td>
      <td>{bucket.tool_calls.total}（errors {bucket.tool_calls.errors}）</td>
      <td>{bucket.duration_ms}</td>
    </tr>
  );
}

function TicketRow({ row }: { readonly row: UsageTicket }): JSX.Element {
  const tone = row.status === "reported" ? "ok" : "warn";
  return (
    <tr>
      <td><code>{row.ticket}</code></td>
      <td>{row.role}</td>
      <td>{row.executor}</td>
      <td>{row.harness ?? "—"}</td>
      <td><span className={`us-status us-status--${tone}`}>{row.status}</span></td>
      <td>{row.tokens.total}</td>
      <td>{formatUsd(row.cost_usd)}</td>
      <td>{row.requests === null ? "—" : row.requests}</td>
      <td>{row.tool_calls === null ? "—" : row.tool_calls}</td>
      <td>{row.duration_ms}</td>
    </tr>
  );
}

function SummaryContent({ summary }: { readonly summary: UsageSummary }): JSX.Element {
  const totals = summary.totals;
  const executors = Object.entries(summary.by_executor);
  const costTone = totals.cost_usd === null || !totals.cost_complete ? " is-muted" : "";
  return (
    <>
      <div className="us-cards">
        <article className="us-card us-card--wide" aria-label="token 汇总">
          <h2>Token 用量</h2>
          <p className="us-total">{totals.tokens.total}</p>
          <dl className="us-kv">
            <div><dt>input</dt><dd>{totals.tokens.input}</dd></div>
            <div><dt>output</dt><dd>{totals.tokens.output}</dd></div>
            <div><dt>cache_read</dt><dd>{totals.tokens.cache_read}</dd></div>
            <div><dt>cache_write</dt><dd>{totals.tokens.cache_write}</dd></div>
            <div><dt>total</dt><dd>{totals.tokens.total}</dd></div>
          </dl>
        </article>
        <article className="us-card" aria-label="成本">
          <h2>成本（USD）</h2>
          <p className={`us-total us-total--cost${costTone}`}>{costLabel(totals.cost_usd, totals.cost_complete)}</p>
          <p className="us-note">cost_complete: {String(totals.cost_complete)} · 仅展示执行器上报值，不估算</p>
        </article>
        <article className="us-card" aria-label="请求与工具">
          <h2>请求与工具</h2>
          <dl className="us-kv">
            <div><dt>requests</dt><dd>{totals.requests}</dd></div>
            <div><dt>tool_calls</dt><dd>{totals.tool_calls.total}</dd></div>
            <div><dt>tool_errors</dt><dd>{totals.tool_calls.errors}</dd></div>
            <div><dt>duration_ms</dt><dd>{totals.duration_ms}</dd></div>
          </dl>
        </article>
      </div>

      <div className="us-strip" aria-label="账本覆盖与保留">
        <span>records <strong>{summary.records}</strong></span>
        <span>reported <strong>{summary.reported_records}</strong></span>
        <span>unavailable <strong>{summary.unavailable_records}</strong></span>
        <span>retention <strong>{summary.retention.days} 天</strong></span>
        <span>expires_at <strong>{summary.retention.expires_at ?? "—"}</strong></span>
      </div>

      <section className="us-block" aria-labelledby="us-degraded">
        <h2 id="us-degraded">degraded（未上报 usage 的票）</h2>
        {summary.degraded.length > 0 ? (
          <ul className="us-chips">
            {summary.degraded.map((ticket, index) => <li key={`${ticket}:${index}`}>{ticket}</li>)}
          </ul>
        ) : <p className="us-empty">无降级记录</p>}
      </section>

      <section className="us-block" aria-labelledby="us-by-executor">
        <h2 id="us-by-executor">by_executor</h2>
        <div className="us-table-wrap">
          <table className="us-table">
            <thead>
              <tr>
                <th scope="col">executor</th>
                <th scope="col">records</th>
                <th scope="col">tokens.total</th>
                <th scope="col">cost</th>
                <th scope="col">requests</th>
                <th scope="col">tool_calls</th>
                <th scope="col">duration_ms</th>
              </tr>
            </thead>
            <tbody>
              {executors.map(([name, bucket]) => <ExecutorRow key={name} name={name} bucket={bucket} />)}
              {executors.length === 0 ? <tr><td colSpan={7} className="us-empty">暂无执行器汇总</td></tr> : null}
            </tbody>
          </table>
        </div>
      </section>

      <section className="us-block" aria-labelledby="us-by-ticket">
        <h2 id="us-by-ticket">by_ticket</h2>
        <div className="us-table-wrap">
          <table className="us-table">
            <thead>
              <tr>
                <th scope="col">ticket</th>
                <th scope="col">role</th>
                <th scope="col">executor</th>
                <th scope="col">harness</th>
                <th scope="col">status</th>
                <th scope="col">tokens.total</th>
                <th scope="col">cost_usd</th>
                <th scope="col">requests</th>
                <th scope="col">tool_calls</th>
                <th scope="col">duration_ms</th>
              </tr>
            </thead>
            <tbody>
              {summary.by_ticket.map((row, index) => <TicketRow key={`${row.ticket}:${index}`} row={row} />)}
              {summary.by_ticket.length === 0 ? <tr><td colSpan={10} className="us-empty">暂无票级用量记录</td></tr> : null}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

function UsagePanel({ runId }: { readonly runId: string | null }): JSX.Element {
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const [reload, setReload] = useState(0);
  const [state, setState] = useState<PanelState>({ phase: "loading", summary: null, message: null });
  const retry = useCallback(() => {
    setState({ phase: "loading", summary: null, message: null });
    setReload((value) => value + 1);
  }, []);

  useEffect(() => {
    if (runId === null || !isValidRunId(runId)) {
      setState({ phase: "error", summary: null, message: "当前地址没有可识别的运行 ID" });
      return undefined;
    }
    const controller = new AbortController();
    let active = true;
    setState({ phase: "loading", summary: null, message: null });
    void port.readJson(runId, "usage.json", { signal: controller.signal }).then((result) => {
      if (!active) return;
      if (result.ok) {
        const load = usageLoadState(result.data);
        if (load === "ready" && isUsageSummary(result.data)) {
          setState({ phase: "ready", summary: result.data, message: null });
        } else if (load === "missing") {
          setState({ phase: "missing", summary: null, message: null });
        } else {
          setState({ phase: "error", summary: null, message: "usage.json 字段缺失或类型异常，已拒绝渲染" });
        }
        return;
      }
      if (result.error.kind === "aborted") return;
      if (result.error.kind === "missing") {
        setState({ phase: "missing", summary: null, message: null });
        return;
      }
      const detail = result.error.message || result.error.kind;
      setState({ phase: "error", summary: null, message: `读取 usage.json 失败（${result.error.kind}）：${detail}` });
    }).catch((cause: unknown) => {
      if (!active) return;
      const detail = cause instanceof Error ? cause.message : String(cause);
      setState({ phase: "error", summary: null, message: `读取 usage.json 失败（unexpected）：${detail}` });
    });
    return () => {
      active = false;
      controller.abort();
    };
  }, [port, reload, runId]);

  return (
    <section className="us-page" aria-label="用量与成本">
      <header className="us-hero">
        <div>
          <p className="us-eyebrow">USAGE · READ-ONLY LEDGER</p>
          <h1>用量与成本</h1>
          <p className="us-subtitle">旁路账本只读视图，不参与调度与判定，也不修改运行状态。</p>
        </div>
        <div className="us-hero__meta"><span>运行</span><code>{runId ?? "未指定"}</code></div>
      </header>
      {state.phase === "loading" ? (
        <div className="us-panel" role="status" aria-live="polite">正在读取 usage…</div>
      ) : null}
      {state.phase === "missing" ? (
        <div className="us-panel us-panel--missing" role="status">
          <h2>无 usage 记录</h2>
          <p>该运行可能来自旧版本、未启用 usage 采集或尚未执行；不影响 run 状态与判定。</p>
        </div>
      ) : null}
      {state.phase === "error" && state.message !== null ? <ErrorPanel message={state.message} onRetry={retry} /> : null}
      {state.phase === "ready" && state.summary !== null ? <SummaryContent summary={state.summary} /> : null}
    </section>
  );
}

export default function UsageView({ context }: { readonly context: ModuleContext }): JSX.Element {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  return (
    <UsageBoundary key={runId ?? "no-run"}>
      <UsagePanel runId={runId} />
    </UsageBoundary>
  );
}
