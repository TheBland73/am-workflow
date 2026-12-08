import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { api } from "../api/client";
import type {
  AnalyticsFailedItem, AnalyticsRange, AnalyticsRunItem, AnalyticsStatusItem,
  AnalyticsTrendPoint,
} from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, PageHeader, Seg } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { STATUS_LABEL, statusTone } from "../ui/mac/run-format";
import { RatioRows, StatusDonut, TrendBars } from "../ui/mac/analytics-charts";
import "../ui/mac/analytics.css";

/** Seg 只接受字符串值，这里用键名做分段，再转回后端的数字天数。 */
type RangeKey = "7" | "30" | "90";

const RANGE_OPTIONS: Array<{ label: string; value: RangeKey }> = [
  { label: "7 天", value: "7" },
  { label: "30 天", value: "30" },
  { label: "90 天", value: "90" },
];

const RECENT_COLS = "104px minmax(0, 1fr) 92px 148px 78px 86px 74px";
const FAILED_COLS = "104px 112px minmax(0, 1fr) 148px 92px";

function fmtInt(value: number | null | undefined): string {
  return typeof value === "number" ? value.toLocaleString("en-US") : "—";
}

function fmtPct(ratio: number, digits = 1): string {
  return `${(ratio * 100).toFixed(digits)}%`;
}

function fmtDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const totalSeconds = Math.round(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  if (minutes < 60) return `${minutes}m ${String(totalSeconds % 60).padStart(2, "0")}s`;
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

function fmtCost(cost: number, available: boolean): string {
  if (!available) return "—";
  if (!cost) return "0";
  return cost < 0.0001 ? cost.toExponential(2) : cost.toFixed(cost < 1 ? 4 : 2);
}

/** 与运行列表一致：后端返回未带时区的 UTC 字符串，这里按同一写法展示。 */
function fmtStamp(value: string | null | undefined): string {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

function runStatusChip(status: string) {
  const tone = statusTone(status as Parameters<typeof statusTone>[0]);
  const mapped = tone === "ok" ? "ok" : tone === "bad" ? "bad" : tone === "wait" ? "warn" : "on";
  const label = STATUS_LABEL[status as keyof typeof STATUS_LABEL] ?? status;
  return <Chip tone={mapped}>{label}</Chip>;
}

function Card({
  title,
  note,
  children,
}: {
  title: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <section className="an-card">
      <div className="an-card-head">
        <h2>{title}</h2>
        {note ? <span className="an-card-note">{note}</span> : null}
      </div>
      <div className="an-card-body">{children}</div>
    </section>
  );
}

function Failed({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="an-error">
      <span>读取失败：{message}</span>
      <Btn onClick={onRetry}>重试</Btn>
    </div>
  );
}

export default function AnalyticsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [rangeKey, setRangeKey] = useState<RangeKey>("7");
  const range = Number(rangeKey) as AnalyticsRange;
  const [statusFilter, setStatusFilter] = useState<string | null>(null);

  const overview = useQuery({
    queryKey: ["analytics", "overview", range],
    queryFn: () => api.analyticsOverview(range),
  });
  const trends = useQuery({
    queryKey: ["analytics", "trends", range],
    queryFn: () => api.analyticsTrends(range),
  });
  const distribution = useQuery({
    queryKey: ["analytics", "distribution", range],
    queryFn: () => api.analyticsDistribution(range),
  });
  const usage = useQuery({
    queryKey: ["analytics", "usage", range],
    queryFn: () => api.analyticsUsage(range),
  });
  const recent = useQuery({
    queryKey: ["analytics", "recent", range, statusFilter],
    queryFn: () => api.analyticsRecentRuns(range, statusFilter),
  });
  const failed = useQuery({
    queryKey: ["analytics", "failed", range],
    queryFn: () => api.analyticsFailedRuns(range),
  });

  const refreshing = [overview, trends, distribution, usage, recent, failed]
    .some((query) => query.isFetching);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["analytics"] });

  const summary = overview.data;
  const stat = summary?.window;
  const costAvailable = summary?.cost.available ?? false;

  const toggleStatus = (status: string) => {
    setStatusFilter((current) => (current === status ? null : status));
  };

  const statusRows: AnalyticsStatusItem[] = distribution.data?.items ?? [];

  const modelRows = useMemo(() => {
    const rows = usage.data?.by_model ?? [];
    return rows.map((item) => ({
      label: item.provider ? `${item.model_name} · ${item.provider}` : item.model_name,
      value: item.total,
      ratio: item.ratio,
      hint: [
        `IN ${fmtInt(item.tokens_in)} / OUT ${fmtInt(item.tokens_out)}`,
        `${fmtInt(item.attempts)} 次 attempt`,
        item.cost > 0 ? `费用 ${fmtCost(item.cost, true)}` : "",
      ].filter(Boolean).join(" · "),
    }));
  }, [usage.data]);

  const trendItems: AnalyticsTrendPoint[] = trends.data?.items ?? [];
  const trendTotal = trends.data?.totals.runs ?? 0;
  const recentItems: AnalyticsRunItem[] = recent.data?.items ?? [];
  const failedItems: AnalyticsFailedItem[] = failed.data?.items ?? [];

  return (
    <Shell>
      <PageHeader
        eyebrow="ANALYTICS"
        title="数据统计"
        facts={
          stat ? (
            <>
              <span>{stat.start_date} → {stat.end_date}</span>
              <span>{stat.days} 天 · {stat.timezone}</span>
            </>
          ) : (
            <span>全局统计</span>
          )
        }
        sub="运行量、成功率、耗时、Token 与费用。口径：按运行创建时间落在窗口内统计，日期按 UTC 自然日切分；成功率只算 finished，失败不计入平均耗时。"
        right={
          <>
            <Seg items={RANGE_OPTIONS} value={rangeKey} onChange={setRangeKey} />
            <Btn onClick={refresh} disabled={refreshing}>
              <Icon name="refresh" size={13} />
              {refreshing ? "刷新中" : "刷新"}
            </Btn>
          </>
        }
      />

      <div className="an-page">
        {overview.error ? (
          <Card title="全局统计" note="OVERVIEW">
            <Failed
              message={(overview.error as Error).message}
              onRetry={() => overview.refetch()}
            />
          </Card>
        ) : summary ? (
          <div className="an-kpis">
            <div className="an-kpi">
              <div className="an-kpi-label">总运行次数 <small>RUNS</small></div>
              <div className="an-kpi-value">{fmtInt(summary.runs.total)}</div>
              <div className="an-kpi-sub">窗口内全部运行</div>
            </div>
            <div className="an-kpi">
              <div className="an-kpi-label">成功运行 <small>SUCCESS</small></div>
              <div className="an-kpi-value">{fmtInt(summary.runs.finished)}</div>
              <div className="an-kpi-sub">
                失败 {fmtInt(summary.runs.failed)} · 停止 {fmtInt(summary.runs.stopped)}
              </div>
            </div>
            <div className="an-kpi is-accent">
              <div className="an-kpi-label">成功率 <small>SUCCESS RATE</small></div>
              <div className="an-kpi-value">{fmtPct(summary.success_rate)}</div>
              <div className="an-kpi-sub">
                {fmtInt(summary.runs.finished)} / {fmtInt(summary.runs.total)} 次运行
              </div>
            </div>
            <div className="an-kpi">
              <div className="an-kpi-label">平均耗时 <small>AVG DURATION</small></div>
              <div className="an-kpi-value">{fmtDuration(summary.duration.avg_ms)}</div>
              <div className="an-kpi-sub">
                {summary.duration.samples
                  ? `样本 ${fmtInt(summary.duration.samples)} 次已完成运行`
                  : "暂无已完成运行"}
              </div>
            </div>
            <div className="an-kpi">
              <div className="an-kpi-label">Token 总消耗 <small>TOKENS</small></div>
              <div className="an-kpi-value">{fmtInt(summary.tokens.total)}</div>
              <div className="an-kpi-sub">
                IN {fmtInt(summary.tokens.input)} · OUT {fmtInt(summary.tokens.output)}
              </div>
            </div>
            <div className="an-kpi">
              <div className="an-kpi-label">累计费用 <small>COST</small></div>
              <div className="an-kpi-value">
                {summary.cost.available ? fmtCost(summary.cost.estimated_cost, true) : "暂无"}
              </div>
              <div className="an-kpi-sub">
                {summary.cost.available
                  ? `${fmtInt(summary.cost.priced_models)} 个计价模型`
                  : "未配置模型单价"}
              </div>
            </div>
          </div>
        ) : (
          <div className="an-loading">统计读取中…</div>
        )}

        <div className="an-grid is-2">
          <Card title="运行趋势" note={`TOTAL ${fmtInt(trendTotal)}`}>
            {trends.error ? (
              <Failed message={(trends.error as Error).message} onRetry={() => trends.refetch()} />
            ) : trends.isLoading ? (
              <div className="an-loading">读取中…</div>
            ) : trendTotal === 0 ? (
              <div className="an-empty">当前时间范围内没有运行记录</div>
            ) : (
              <>
                <ul className="an-legend">
                  <li><i className="is-finished" />成功 {fmtInt(trends.data?.totals.finished)}</li>
                  <li><i className="is-failed" />失败 {fmtInt(trends.data?.totals.failed)}</li>
                  <li>
                    <i className="is-other" />
                    其他 {fmtInt(trendTotal - (trends.data?.totals.finished ?? 0) - (trends.data?.totals.failed ?? 0))}
                  </li>
                </ul>
                <TrendBars items={trendItems} />
                <p className="an-hint">
                  每日运行数按 UTC 自然日切分；Token 合计 {fmtInt(trends.data?.totals.total_tokens)}。
                </p>
              </>
            )}
          </Card>

          <Card title="运行状态分布" note={`TOTAL ${fmtInt(distribution.data?.total ?? 0)}`}>
            {distribution.error ? (
              <Failed
                message={(distribution.error as Error).message}
                onRetry={() => distribution.refetch()}
              />
            ) : distribution.isLoading ? (
              <div className="an-loading">读取中…</div>
            ) : (distribution.data?.total ?? 0) === 0 ? (
              <div className="an-empty">当前时间范围内没有运行记录</div>
            ) : (
              <div className="an-donut-wrap">
                <StatusDonut
                  items={statusRows}
                  total={distribution.data?.total ?? 0}
                  active={statusFilter}
                  onSelect={toggleStatus}
                />
                <ul className="an-leg">
                  {statusRows.map((item) => (
                    <li key={item.status}>
                      <button
                        type="button"
                        className="an-leg-item"
                        aria-pressed={statusFilter === item.status}
                        disabled={item.count === 0}
                        onClick={() => toggleStatus(item.status)}
                        title="按此状态筛选下方运行记录"
                      >
                        <span className="k">
                          {STATUS_LABEL[item.status as keyof typeof STATUS_LABEL] ?? item.status}
                        </span>
                        <span className="n">{fmtInt(item.count)}</span>
                        <span className="r">{fmtPct(item.ratio)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>
        </div>

        <div className="an-grid is-2-even">
          <Card title="Token 使用" note={`TOTAL ${fmtInt(usage.data?.tokens.total ?? 0)}`}>
            {usage.error ? (
              <Failed message={(usage.error as Error).message} onRetry={() => usage.refetch()} />
            ) : usage.isLoading ? (
              <div className="an-loading">读取中…</div>
            ) : modelRows.length === 0 ? (
              <div className="an-empty">当前时间范围内没有模型调用记录</div>
            ) : (
              <>
                <RatioRows rows={modelRows} unit="tokens" />
                <p className="an-hint">
                  IN {fmtInt(usage.data?.tokens.input)} / OUT {fmtInt(usage.data?.tokens.output)}
                  ，按 node_attempts.tokens_in / tokens_out 归集；未归因模型的调用单列「未记录模型」。
                </p>
              </>
            )}
          </Card>

          <Card title="成本统计" note={costAvailable ? "ESTIMATED" : "NO DATA"}>
            {usage.error ? (
              <Failed message={(usage.error as Error).message} onRetry={() => usage.refetch()} />
            ) : usage.isLoading ? (
              <div className="an-loading">读取中…</div>
            ) : !(usage.data?.cost.available ?? false) ? (
              <>
                <div className="an-empty">暂无成本数据</div>
                <p className="an-hint">
                  {usage.data?.cost.note ?? "尚未配置模型单价，暂无成本数据"}
                  。费用只按「模型单价 × 实际 token」累计，不会用 token 数量估算。
                </p>
              </>
            ) : (
              <>
                <div className="an-kpi-value">{fmtCost(usage.data?.cost.estimated_cost ?? 0, true)}</div>
                <p className="an-hint">{usage.data?.cost.note}</p>
                <RatioRows
                  rows={(usage.data?.cost.by_model ?? []).map((item) => ({
                    key: item.model_id ?? "unknown",
                    label: item.provider
                      ? `${item.model_name} · ${item.provider}`
                      : item.model_name,
                    value: item.total_tokens,
                    ratio: (usage.data?.tokens.total ?? 0) > 0
                      ? item.total_tokens / (usage.data?.tokens.total ?? 1)
                      : 0,
                    hint: `费用 ${fmtCost(item.cost, true)}`,
                  }))}
                  unit="tokens"
                />
                <p className="an-hint">
                  未计价 token：{fmtInt(usage.data?.cost.unpriced_tokens)}（没有单价或未归因模型的调用）。
                </p>
              </>
            )}
          </Card>
        </div>

        <div className="an-grid is-2-even">
          <Card title="最近运行" note={`最近 ${recent.data?.limit ?? 10} 条`}>
            {statusFilter ? (
              <div className="an-filter">
                <span>
                  已按状态筛选：
                  <b>{STATUS_LABEL[statusFilter as keyof typeof STATUS_LABEL] ?? statusFilter}</b>
                </span>
                <Btn onClick={() => setStatusFilter(null)}>清除</Btn>
              </div>
            ) : null}
            {recent.error ? (
              <Failed message={(recent.error as Error).message} onRetry={() => recent.refetch()} />
            ) : recentItems.length === 0 ? (
              <div className="an-empty">
                {statusFilter ? "当前范围内没有该状态的运行" : "当前时间范围内没有运行记录"}
              </div>
            ) : (
              <div className="an-table">
                <div className="an-trow is-head" style={{ gridTemplateColumns: RECENT_COLS }}>
                  <span>RUN</span>
                  <span>想法</span>
                  <span>状态</span>
                  <span>创建时间</span>
                  <span className="is-num">耗时</span>
                  <span className="is-num">TOKEN</span>
                  <span className="is-num">费用</span>
                </div>
                {recentItems.map((row) => (
                  <button
                    key={row.id}
                    type="button"
                    className="an-trow is-row"
                    style={{ gridTemplateColumns: RECENT_COLS }}
                    onClick={() => navigate(`/runs/${row.id}`)}
                    title={row.idea || row.id}
                  >
                    <span className="an-mono an-nowrap">{row.id}</span>
                    <span className="is-idea">{row.idea || "（未填写）"}</span>
                    <span>{runStatusChip(row.status)}</span>
                    <span className="an-mono an-nowrap is-dim">{fmtStamp(row.created_at)}</span>
                    <span className="is-num">{fmtDuration(row.duration_ms)}</span>
                    <span className="is-num">{fmtInt(row.total_tokens)}</span>
                    <span className="is-num">{fmtCost(row.cost, row.cost_available)}</span>
                  </button>
                ))}
              </div>
            )}
          </Card>

          <Card title="失败运行" note={`最近 ${failedItems.length} 条`}>
            {failed.error ? (
              <Failed message={(failed.error as Error).message} onRetry={() => failed.refetch()} />
            ) : failedItems.length === 0 ? (
              <div className="an-empty">当前时间范围内没有失败运行</div>
            ) : (
              <div className="an-table">
                <div className="an-trow is-head" style={{ gridTemplateColumns: FAILED_COLS }}>
                  <span>RUN</span>
                  <span>失败节点</span>
                  <span>错误摘要</span>
                  <span>失败时间</span>
                  <span>状态</span>
                </div>
                {failedItems.map((row) => (
                  <button
                    key={row.id}
                    type="button"
                    className="an-trow is-row"
                    style={{ gridTemplateColumns: FAILED_COLS }}
                    onClick={() => navigate(`/runs/${row.id}`)}
                    title={row.node_error || row.error}
                  >
                    <span className="an-mono an-nowrap">{row.id}</span>
                    <span className="an-mono">{row.node_name ?? row.node_key ?? "—"}</span>
                    <span className="is-err">{row.error}</span>
                    <span className="an-mono an-nowrap is-dim">{fmtStamp(row.failed_at)}</span>
                    <span>{runStatusChip(row.status)}</span>
                  </button>
                ))}
              </div>
            )}
          </Card>
        </div>

        {stat ? (
          <p className="an-hint">
            统计窗口：{stat.start_date} → {stat.end_date}（{stat.days} 天，{stat.timezone}）；
            数据来源 runs / nodes / node_attempts / tasks / model_entries，只读聚合。
          </p>
        ) : null}
      </div>
    </Shell>
  );
}
