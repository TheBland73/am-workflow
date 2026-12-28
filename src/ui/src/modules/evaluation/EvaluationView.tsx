/** Read-only evaluation dossier: one immutable ledger snapshot, one selected round. */
import { useCallback, useEffect, useMemo, useState } from "react";
import type { MouseEvent, ReactNode } from "react";
import type { ModuleContext } from "../../core/registry";
import { HttpRunDataPort, RunStore, isValidRunId, useRunStore } from "../../core/run/index.ts";
import { asArray } from "../../domain";
import { runIdFromPath } from "../../workbench/run-route";
import { DecisionAndRetro, HumanDecisionsAndAcceptance, ReviewGrid, ToneBadge } from "./DossierCards";
import { loadEvaluationLedger, type EvaluationBundle, type EvaluationLedger, type Resource } from "./loader";
import { MarkdownReport } from "./MarkdownReport";
import {
  cycleOf, okData, projectBudget, rawOrDash, reportTextExcerpts, reportVersionCheck, revisionOf, roundOf,
  statusText, summarizeStatus, targetIntegrity,
} from "./model";
import "./evaluation.css";

/** Keep the round rail compact; older rounds load into the DOM only when unfolded. */
export const EVALUATION_RECENT_ROUNDS = 24;

interface RequestedRound {
  readonly id: string | null;
  readonly round: number | null;
  readonly invalidRound: string | null;
}

interface Resolution {
  readonly bundle: EvaluationBundle | null;
  readonly missing: string | null;
}

function readRequest(search: string): RequestedRound {
  const params = new URLSearchParams(search);
  const id = params.get("evaluationId")?.trim() || null;
  const rawRound = params.get("round")?.trim() ?? "";
  let round: number | null = null;
  let invalidRound: string | null = null;
  if (rawRound !== "") {
    if (/^\d+$/.test(rawRound) && Number(rawRound) > 0) round = Number(rawRound);
    else invalidRound = rawRound;
  }
  return { id, round, invalidRound };
}

function resolveSelection(ledger: EvaluationLedger, raw: Record<string, unknown> | null, request: RequestedRound): Resolution {
  const available = ledger.evaluations;
  if (request.id !== null) {
    const found = available.find((bundle) => bundle.id === request.id) ?? null;
    return found ? { bundle: found, missing: null } : {
      bundle: null, missing: `没有找到评价 ${request.id}。它可能不存在，或不属于这次运行。请从上方已有轮次中选择。`,
    };
  }
  if (request.round !== null) {
    const found = available.find((bundle) => roundOf(bundle) === request.round) ?? null;
    return found ? { bundle: found, missing: null } : {
      bundle: null, missing: `没有找到第 ${request.round} 轮评价。它可能尚未开始，或轮次编号未记录。请从上方已有轮次中选择。`,
    };
  }
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  if (currentId !== null) {
    const current = available.find((bundle) => bundle.id === currentId);
    if (current) return { bundle: current, missing: null };
  }
  const sorted = [...available].sort((left, right) => (roundOf(left) ?? 0) - (roundOf(right) ?? 0) || left.id.localeCompare(right.id));
  return { bundle: sorted[sorted.length - 1] ?? null, missing: null };
}

function dossierHref(currentHref: string, evaluationId: string, round: number | null): string {
  const url = new URL(currentHref, "http://se.local");
  url.searchParams.set("tab", "evaluation");
  url.searchParams.set("evaluationId", evaluationId);
  if (round !== null && round > 0) url.searchParams.set("round", String(round));
  else url.searchParams.delete("round");
  url.hash = "";
  return `${url.pathname}${url.search}`;
}

function ResourceGap({ resource, subject }: { readonly resource: Resource<unknown> | null; readonly subject: string }) {
  if (resource === null) return <div className="ev-gap" role="note"><strong>{subject}未提供</strong><p>原始记录没有指向可读取的路径。</p></div>;
  if (resource.state === "ok") return null;
  return (
    <div className="ev-gap" role="note">
      <strong>{subject}{resource.error.kind === "missing" ? "不存在" : "无法读取"}</strong>
      <p><code>{resource.path}</code> · {resource.error.reason}</p>
    </div>
  );
}

function ChapterHead({ title, children }: { readonly title: string; readonly children?: ReactNode }) {
  return (
    <header className="ev-chapter__head">
      <h2>{title}</h2>
      {children ? <p>{children}</p> : null}
    </header>
  );
}

function StatusHero({ ledger, raw, runId, selected }: {
  readonly ledger: EvaluationLedger; readonly raw: Record<string, unknown> | null; readonly runId: string | null;
  readonly selected: EvaluationBundle | null;
}) {
  const status = summarizeStatus(raw, ledger);
  const cycle = cycleOf(raw, ledger.evaluations);
  return (
    <header className="ev-hero">
      <div className="ev-hero__copy">
        <h1>评价档案</h1>
        <dl className="ev-hero__meta">
          <div><dt>运行</dt><dd><code>{runId ?? "未指定"}</code></dd></div>
          <div><dt>周期</dt><dd><code>{cycle ?? "—"}</code></dd></div>
          <div><dt>正在读</dt><dd><code>{selected?.id ?? "尚无可用轮次"}</code></dd></div>
        </dl>
      </div>
      <aside className="ev-status" data-tone={status.tone} aria-label="运行当前评价状态">
        <div className="ev-status__top"><span>运行当前状态</span><span className="ev-status__pulse" aria-hidden="true" /></div>
        <div className="ev-status__summary">
          <strong className="ev-status__label">{status.statusLabel}</strong>
          <h2>{status.headline}</h2>
        </div>
        <p>{status.lead}</p>
        <div className="ev-status__raw"><span>状态原文</span><code>{status.raw === null ? "—（没有 evaluation 指针）" : status.raw}</code></div>
      </aside>
    </header>
  );
}

function DossierLink({ href, evaluationId, onSelect, current, className, children }: {
  readonly href: string; readonly evaluationId: string; readonly onSelect?: (id: string) => void;
  readonly current?: boolean; readonly className?: string; readonly children: ReactNode;
}) {
  const handleClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!onSelect || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onSelect(evaluationId);
  };
  return <a href={href} className={className} onClick={handleClick} aria-current={current ? "true" : undefined}>{children}</a>;
}

function RoundRail({ ledger, raw, selected, request, missing, onSelect, currentHref }: {
  readonly ledger: EvaluationLedger; readonly raw: Record<string, unknown> | null; readonly selected: EvaluationBundle | null;
  readonly request: RequestedRound; readonly missing: string | null; readonly onSelect?: (id: string) => void; readonly currentHref: string;
}) {
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  const rounds = ledger.evaluations;
  const older = rounds.length > EVALUATION_RECENT_ROUNDS ? rounds.slice(0, -EVALUATION_RECENT_ROUNDS) : [];
  const recent = older.length > 0 ? rounds.slice(-EVALUATION_RECENT_ROUNDS) : rounds;
  const selectedIsOlder = selected !== null && older.some((bundle) => bundle.id === selected.id);
  const [olderOpen, setOlderOpen] = useState(false);
  const showOlder = olderOpen || selectedIsOlder;
  const renderRound = (bundle: EvaluationBundle, index: number) => {
    const round = roundOf(bundle);
    const active = selected?.id === bundle.id;
    return (
      <li key={bundle.id} data-selected={active || undefined}>
        <DossierLink href={dossierHref(currentHref, bundle.id, round)} evaluationId={bundle.id} onSelect={onSelect} current={active} className="ev-round">
          <span className="ev-round__num">{String(round ?? index + 1).padStart(2, "0")}</span>
          <span className="ev-round__body">
            <small>{round === null ? "轮次未记" : `第 ${round} 轮`}{currentId === bundle.id ? " · 当前指针" : ""}</small>
            <strong>{bundle.id}</strong>
            <span><code>{revisionOf(bundle) ?? "修订未记"}</code></span>
          </span>
          <span className="ev-round__arrow" aria-hidden="true">{active ? "●" : "↗"}</span>
        </DossierLink>
      </li>
    );
  };
  return (
    <nav className="ev-rounds" aria-label="评价轮次">
      <div className="ev-rounds__intro">
        <p><b>{ledger.evaluations.length}</b> 份评价记录</p>
      </div>
      {rounds.length > 0 ? (
        <div className="ev-rounds__stack">
          {older.length > 0 ? (
            <details className="ev-rounds__older" open={showOlder} onToggle={(event) => setOlderOpen(event.currentTarget.open)}>
              <summary>更早 {older.length} 轮评价已折叠 · 展开查看（最近 {recent.length} 轮保持可见）</summary>
              {showOlder ? <ol className="ev-rounds__track">{older.map(renderRound)}</ol> : null}
            </details>
          ) : null}
          <ol className="ev-rounds__track">{recent.map((bundle, offset) => renderRound(bundle, older.length + offset))}</ol>
        </div>
      ) : <p className="ev-rounds__empty">还没有评价文件。</p>}
      {missing !== null || request.invalidRound !== null ? (
        <div className="ev-rounds__problem" role="status">
          {missing !== null ? <p>{missing}</p> : null}
          {request.invalidRound !== null ? <p>地址中的 round=<code>{request.invalidRound}</code> 不是有效轮次，已忽略该筛选。</p> : null}
        </div>
      ) : null}
    </nav>
  );
}

function BudgetCard({ raw, ledger, selected }: { readonly raw: Record<string, unknown> | null; readonly ledger: EvaluationLedger; readonly selected: EvaluationBundle }) {
  const budget = projectBudget(raw, selected, ledger);
  return (
    <article className="ev-budget" id="ev-budget" aria-label="修订预算">
      <header><h3>修订预算</h3></header>
      <div className="ev-budget__numbers">
        <div><span>已用</span><strong>{budget.used}</strong></div>
        <i aria-hidden="true">/</i>
        <div><span>有效上限</span><strong>{budget.effectiveMax}</strong><small>基础 {budget.baseMax} + 追加 {budget.added}</small></div>
        <i aria-hidden="true">→</i>
        <div><span>记录余量</span><strong>{budget.recordedRemaining}</strong></div>
      </div>
      <p>{budget.note}</p>
      <p className="ev-budget__adjust"><span>人工追加来源</span><code>{budget.adjustments}</code></p>
    </article>
  );
}

function SupersededNotice({ selected, currentId, raw }: { readonly selected: EvaluationBundle; readonly currentId: string | null; readonly raw: Record<string, unknown> | null }) {
  if (raw === null) return <div className="ev-archive-note"><b>无当前状态指针</b><span>正在按已有记录陈列 {selected.id}；不推断它是否仍是当前轮次。</span></div>;
  if (currentId === selected.id) return null;
  return <div className="ev-archive-note"><b>正在阅读历史轮次</b><span>{selected.id} 不是当前指针；当前为 <code>{currentId ?? "未记录"}</code>。历史档案不覆盖正在生效的状态。</span></div>;
}

function RawJson({ resource, title, caption, open = false }: { readonly resource: Resource<unknown> | null; readonly title: string; readonly caption: string; readonly open?: boolean }) {
  const state = resource === null ? "未提供" : resource.state === "ok" ? "已读取" : resource.error.kind === "missing" ? "文件缺失" : "读取失败";
  return (
    <details className="ev-raw" open={open}>
      <summary>
        <span><strong>{title}</strong><small>{caption}</small></span>
        <ToneBadge tone={resource?.state === "ok" ? "neutral" : "unknown"}>{state}</ToneBadge>
      </summary>
      <div className="ev-raw__body">
        {resource === null ? <ResourceGap resource={null} subject={title} /> : resource.state === "ok"
          ? <pre tabIndex={0} aria-label={`${title} 原始 JSON`}>{JSON.stringify(resource.data, null, 2)}</pre>
          : <ResourceGap resource={resource} subject={title} />}
      </div>
    </details>
  );
}

function TargetRecord({ bundle }: { readonly bundle: EvaluationBundle }) {
  const integrity = targetIntegrity(bundle);
  const revision = revisionOf(bundle);
  const target = bundle.target;
  return (
    <article className="ev-record" data-ok={integrity.ok}>
      <header className="ev-record__head">
        <h3>评价时的方案快照</h3>
        <ToneBadge tone={integrity.ok ? "ok" : "unknown"}>{integrity.ok ? "哈希吻合" : "未通过核对"}</ToneBadge>
      </header>
      <p className="ev-record__path"><code>{bundle.targetPath ?? "未定位：request.json 没有有效 proposal.revision_id"}</code></p>
      <dl className="ev-hashes">
        <div><dt>修订</dt><dd><code>{revision ?? "—"}</code></dd></div>
        <div><dt>request 记录</dt><dd><code>{integrity.expected ?? "—"}</code></dd></div>
        <div><dt>原文重算</dt><dd><code>{integrity.actual ?? "—"}</code></dd></div>
      </dl>
      <p className={integrity.ok ? "ev-muted" : "ev-warning"}>{integrity.note}</p>
      {target?.state === "ok" ? (
        <details className="ev-target">
          <summary>展开冻结方案原文 <code>{target.path}</code></summary>
          <pre tabIndex={0} className="ev-target__text">{target.data}</pre>
        </details>
      ) : <ResourceGap resource={target} subject="冻结方案原文" />}
    </article>
  );
}

function EvaluationReport({ bundle, ledger }: { readonly bundle: EvaluationBundle; readonly ledger: EvaluationLedger }) {
  const report = bundle.report;
  const version = reportVersionCheck(bundle, ledger);
  if (report.state !== "ok") {
    return <article className="ev-record"><header className="ev-record__head"><h3>评价报告原文</h3></header><ResourceGap resource={report} subject="评价报告" /></article>;
  }
  const parsed = reportTextExcerpts(report.data);
  return (
    <article className="ev-record">
      <header className="ev-record__head">
        <h3>评价报告原文</h3>
        <ToneBadge tone={version.ok ? "ok" : "unknown"}>{version.ok ? "模板版本一致" : "模板版本待核对"}</ToneBadge>
      </header>
      <p className="ev-record__path"><code>{report.path}</code></p>
      <dl className="ev-version">
        <div><dt>冻结模板版本</dt><dd><code>{version.expected ?? "—"}</code></dd></div>
        <div><dt>报告头版本</dt><dd><code>{version.actual ?? "—"}</code></dd></div>
      </dl>
      <p className={version.ok ? "ev-muted" : "ev-warning"}>{version.note}</p>
      {parsed.headers.length > 0 ? (
        <dl className="ev-report-head">{parsed.headers.map(([key, value]) => <div key={`${key}-${value}`}><dt>{key}</dt><dd><code>{value}</code></dd></div>)}</dl>
      ) : null}
      <div className="ev-paper">
        {parsed.body.trim() === "" ? <p className="ev-muted">报告原文没有正文。</p> : <MarkdownReport text={parsed.body} />}
      </div>
    </article>
  );
}

function InputSnapshot({ resource, round }: { readonly resource: Resource<Record<string, unknown>>; readonly round: number }) {
  if (resource.state !== "ok") return <ResourceGap resource={resource} subject="输入快照" />;
  const data = resource.data;
  const fingerprints = Object.keys(data).filter((key) => key.endsWith("_hash")).length;
  return (
    <div className="ev-snapshot">
      <dl className="ev-snapshot__facts">
        <div><dt>快照记录轮次</dt><dd>{rawOrDash(data.round_no ?? data.round)}</dd></div>
        <div><dt>当前查看轮次</dt><dd>{round}</dd></div>
        <div><dt>冻结输入指纹</dt><dd>{fingerprints} 项</dd></div>
      </dl>
      <RawJson resource={resource} title="输入快照原文" caption="冻结时实际看见的材料" />
    </div>
  );
}

function RecordSection({ bundle, ledger, raw }: { readonly bundle: EvaluationBundle; readonly ledger: EvaluationLedger; readonly raw: Record<string, unknown> | null }) {
  const round = roundOf(bundle);
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  return (
    <section className="ev-chapter" id="ev-records" aria-label="原始档案">
      <ChapterHead title="原始档案">
        以原始文件为准；缺失、读取失败和版本不符会直接标出。
      </ChapterHead>
      <div className="ev-record__stack">
        <EvaluationReport bundle={bundle} ledger={ledger} />
        <TargetRecord bundle={bundle} />
        <article className="ev-record">
          <header className="ev-record__head"><h3>冻结输入材料</h3><ToneBadge tone={bundle.inputSnapshot.state === "ok" ? "ok" : "unknown"}>{bundle.inputSnapshot.state === "ok" ? "已读取" : "存在缺口"}</ToneBadge></header>
          <InputSnapshot resource={bundle.inputSnapshot} round={round ?? 0} />
        </article>
        <div className="ev-raw-grid">
          <RawJson resource={bundle.request} title="评价请求" caption="request.json · 轮次、归属与冻结修订" />
          <RawJson resource={bundle.plan} title="评价计划" caption="plan.json · 模板版本与预算边界" />
          <RawJson resource={bundle.revisionRequest} title="修改请求" caption="revision-request.json · 本轮要求改什么" />
          <RawJson resource={bundle.authorResponse} title="作者回应" caption="author-response.json · 修订后的答复留痕" />
          <RawJson resource={bundle.decision} title="规则决定原文" caption="decision.json · 含规则、原因码与旧问题去向" />
        </div>
      </div>
    </section>
  );
}

function LedgerNotices({ ledger }: { readonly ledger: EvaluationLedger }) {
  if (ledger.notices.length === 0) return null;
  return (
    <details className="ev-notices">
      <summary>读取边界与目录说明 <span>{ledger.notices.length}</span></summary>
      <ul>{ledger.notices.map((notice, index) => <li key={`${index}-${notice}`}>{notice}</li>)}</ul>
    </details>
  );
}

export interface EvaluationScreenProps {
  readonly ledger: EvaluationLedger | null;
  readonly loading?: boolean;
  readonly error?: string | null;
  readonly runId?: string | null;
  readonly requestedId?: string | null;
  readonly requestedRound?: number | null;
  readonly invalidRound?: string | null;
  readonly onSelect?: (id: string) => void;
  readonly currentHref?: string;
}

/** Pure screen: tests and stories control the snapshot without any network or history access. */
export function EvaluationScreen({
  ledger, loading = false, error = null, runId = null, requestedId = null, requestedRound = null,
  invalidRound = null, onSelect, currentHref,
}: EvaluationScreenProps) {
  if (loading) {
    return (
      <div className="ev-page ev-loading" role="status" aria-live="polite">
        <div className="ev-loading__mark" aria-hidden="true" />
        <h1>正在翻阅评价档案</h1>
        <p>正在读取评价记录。</p>
      </div>
    );
  }
  if (error !== null || ledger === null) {
    return (
      <div className="ev-page">
        <div className="ev-fatal" role="alert">
          <h1>评价档案未能打开</h1>
          <p>{error ?? "没有收到评价台账快照。"}</p>
          <p>没有可显示的评价记录。</p>
        </div>
      </div>
    );
  }
  const raw = okData(ledger.state);
  const request: RequestedRound = { id: requestedId, round: requestedRound, invalidRound };
  const resolution = resolveSelection(ledger, raw, request);
  const selected = resolution.bundle;
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  const baseHref = currentHref ?? (typeof window === "undefined" ? "http://se.local/" : window.location.href);
  return (
    <article className="ev-page" aria-label="评价档案">
      <div className="ev-shell">
        <StatusHero ledger={ledger} raw={raw} runId={runId} selected={selected} />
        <RoundRail ledger={ledger} raw={raw} selected={selected} request={request} missing={resolution.missing} onSelect={onSelect} currentHref={baseHref} />
        {ledger.state.state === "error" ? <ResourceGap resource={ledger.state} subject="当前评价状态 state.json#evaluation" /> : null}
        {ledger.manifest.state === "error" ? <ResourceGap resource={ledger.manifest} subject="评价配置 manifest.json" /> : null}
        <div className="ev-workspace">
          <main className="ev-main">
            {selected !== null ? (
              <>
                <SupersededNotice selected={selected} currentId={currentId} raw={raw} />
                <BudgetCard raw={raw} ledger={ledger} selected={selected} />
                <section className="ev-chapter" id="ev-review" aria-label="三席评审">
                  <ChapterHead title="三席评审">
                    三席独立评审；阻断项决定是否停下，建议项可留到后续处理。
                  </ChapterHead>
                  <ReviewGrid bundle={selected} />
                </section>
                <section className="ev-chapter" id="ev-decision" aria-label="规则裁定与复盘">
                  <ChapterHead title="规则裁定与复盘">
                    规则决定给出下一步；复盘对照往轮问题，并列出本轮新问题。
                  </ChapterHead>
                  <DecisionAndRetro bundle={selected} />
                </section>
                <section className="ev-chapter" id="ev-human" aria-label="人工决定与接受依据">
                  <ChapterHead title="人工决定与接受记录">
                    只有当前有效指针指向、且哈希吻合的接受记录，才可用于后续步骤。
                  </ChapterHead>
                  <HumanDecisionsAndAcceptance bundle={selected} ledger={ledger} raw={raw} />
                </section>
                <RecordSection bundle={selected} ledger={ledger} raw={raw} />
              </>
            ) : resolution.missing === null ? (
              <section className="ev-no-round" aria-label="尚无评价记录">
                <h2>这里还没有评价轮次</h2>
                <p>尚未出现 <code>evaluations/eval-NNNN/</code> 评价记录。</p>
                <p>当前状态原文：<code>{rawOrDash(raw?.status)}</code>。{raw === null ? "状态里也没有 evaluation 指针。" : "有评价记录后会显示在这里。"}</p>
              </section>
            ) : (
              <section className="ev-no-round" role="alert">
                <h2>这份档案不在这轮里</h2>
                <p>{resolution.missing}</p>
                {ledger.evaluations.length > 0 ? (
                  <div className="ev-no-round__links">{ledger.evaluations.map((bundle) => (
                    <DossierLink key={bundle.id} href={dossierHref(baseHref, bundle.id, roundOf(bundle))} evaluationId={bundle.id} onSelect={onSelect}>
                      {roundOf(bundle) === null ? "" : `第 ${roundOf(bundle)} 轮 · `}{bundle.id}
                    </DossierLink>
                  ))}</div>
                ) : null}
              </section>
            )}
          </main>
        </div>
        <LedgerNotices ledger={ledger} />
      </div>
    </article>
  );
}

type LoadState =
  | { readonly phase: "loading" }
  | { readonly phase: "ready"; readonly ledger: EvaluationLedger }
  | { readonly phase: "error"; readonly message: string };

/**
 * Live container: one HTTP port feeds RunStore and its whitelisted additions.
 * RunStore owns the live run selection; detailed dossiers load once its current
 * evaluation is known, and the URL owns the selected historical round.
 */
export default function EvaluationView({ context }: { readonly context: ModuleContext }) {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const store = useMemo(() => new RunStore(port), [port]);
  const activeRunId = useRunStore(store, (snapshot) => snapshot.runId);
  const liveEvaluationStatus = useRunStore(store, (snapshot) => snapshot.evaluation.status);
  const [state, setState] = useState<LoadState>({ phase: "loading" });
  const [search, setSearch] = useState<string>(() => typeof window === "undefined" ? "" : window.location.search);

  useEffect(() => {
    if (runId === null || !isValidRunId(runId)) return;
    store.openRun(runId);
    return () => { store.closeRun(); };
  }, [runId, store]);

  useEffect(() => {
    if (runId === null || !isValidRunId(runId) || activeRunId !== runId) return;
    if (liveEvaluationStatus === "idle" || liveEvaluationStatus === "loading") return;
    const controller = new AbortController();
    let live = true;
    setState({ phase: "loading" });
    void loadEvaluationLedger(port, runId, controller.signal).then((ledger) => {
      if (live) setState({ phase: "ready", ledger });
    }).catch((reason: unknown) => {
      if (live) setState({ phase: "error", message: reason instanceof Error ? `读取评价台账失败：${reason.message}` : "读取评价台账时发生未知错误。" });
    });
    return () => { live = false; controller.abort(); };
  }, [activeRunId, liveEvaluationStatus, port, runId]);

  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const sync = () => setSearch(window.location.search);
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);

  const select = useCallback((id: string) => {
    if (typeof window === "undefined") return;
    const ledger = state.phase === "ready" ? state.ledger : null;
    const bundle = ledger?.evaluations.find((entry) => entry.id === id) ?? null;
    const next = new URL(window.location.href);
    next.searchParams.set("tab", "evaluation");
    next.searchParams.set("evaluationId", id);
    const round = bundle ? roundOf(bundle) : null;
    if (round !== null) next.searchParams.set("round", String(round));
    else next.searchParams.delete("round");
    next.hash = "";
    window.history.pushState(window.history.state, "", `${next.pathname}${next.search}`);
    setSearch(next.search);
  }, [state]);

  if (runId === null || !isValidRunId(runId)) {
    return <div className="ev-page"><div className="ev-fatal" role="alert"><h1>未找到有效的运行地址</h1><p>请从运行列表进入，或检查地址里的运行 ID。</p></div></div>;
  }
  const request = readRequest(search);
  return (
    <EvaluationScreen
      ledger={state.phase === "ready" ? state.ledger : null}
      loading={state.phase === "loading"}
      error={state.phase === "error" ? state.message : null}
      runId={runId}
      requestedId={request.id}
      requestedRound={request.round}
      invalidRound={request.invalidRound}
      onSelect={select}
      currentHref={typeof window === "undefined" ? undefined : window.location.href}
    />
  );
}
