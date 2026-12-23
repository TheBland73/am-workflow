/** Read-only evaluation dossier: one immutable ledger snapshot, one selected round. */
import { useCallback, useEffect, useMemo, useState } from "react";
import type { MouseEvent, ReactNode } from "react";
import type { ModuleContext } from "../../core/registry";
import { HttpRunDataPort, RunStore, isValidRunId, useRunStore } from "../../core/run/index.ts";
import { asArray, asObject } from "../../domain";
import { runIdFromPath } from "../../workbench/run-route";
import { DecisionAndRetro, EnumValue, HumanDecisionsAndAcceptance, ReviewGrid, ToneBadge } from "./DossierCards";
import { loadEvaluationLedger, type EvaluationBundle, type EvaluationLedger, type Resource } from "./loader";
import { MarkdownReport } from "./MarkdownReport";
import {
  cycleOf, okData, projectBudget, rawOrDash, reportTextExcerpts, reportVersionCheck, revisionOf, roundOf,
  statusText, stringValue, summarizeStatus, targetIntegrity, WAITING_REASON_LABELS,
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
  if (resource === null) return <div className="ev-gap" role="note"><strong>{subject}未提供</strong><p>原始记录没有指向可读取的路径；不补写内容。</p></div>;
  if (resource.state === "ok") return null;
  return (
    <div className="ev-gap" role="note">
      <strong>{subject}{resource.error.kind === "missing" ? "不存在" : "无法读取"}</strong>
      <p><code>{resource.path}</code> · {resource.error.reason}</p>
      <p>缺口保留为未知，不从别的文件推断。</p>
    </div>
  );
}

function ChapterHead({ no, kicker, title, children }: { readonly no: string; readonly kicker: string; readonly title: string; readonly children: ReactNode }) {
  return (
    <header className="ev-chapter__head">
      <span className="ev-chapter__no" aria-hidden="true">{no}</span>
      <div><span className="ev-chapter__kicker">{kicker}</span><h2>{title}</h2><p>{children}</p></div>
    </header>
  );
}

function StatusHero({ ledger, raw, runId, selected, isCurrent }: {
  readonly ledger: EvaluationLedger; readonly raw: Record<string, unknown> | null; readonly runId: string | null;
  readonly selected: EvaluationBundle | null; readonly isCurrent: boolean;
}) {
  const status = summarizeStatus(raw, ledger);
  const cycle = cycleOf(raw, ledger.evaluations);
  return (
    <header className="ev-hero">
      <div className="ev-hero__copy">
        <div className="ev-hero__eyebrow"><span>EVALUATION DOSSIER</span><i aria-hidden="true" /><span>评价档案</span></div>
        <h1>每一轮取舍，<br /><em>都留下依据。</em></h1>
        <p className="ev-hero__lede">把三席评审、规则裁定和人工留痕摊开读。这里只陈列已有记录，不用一句话替掉了为什么。</p>
        <dl className="ev-hero__meta">
          <div><dt>RUN</dt><dd><code>{runId ?? "未指定"}</code></dd></div>
          <div><dt>周期</dt><dd><code>{cycle ?? "—"}</code></dd></div>
          <div><dt>正在读</dt><dd><code>{selected?.id ?? "尚无可用轮次"}</code></dd></div>
          <div><dt>指针</dt><dd>{raw === null ? "未记录" : isCurrent ? "当前轮次" : "其他轮次"}</dd></div>
        </dl>
      </div>
      <aside className="ev-status" data-tone={status.tone} aria-label="运行当前评价状态">
        <div className="ev-status__top"><span>运行当前状态</span><span className="ev-status__pulse" aria-hidden="true" /></div>
        <strong className="ev-status__label">{status.statusLabel}</strong>
        <h2>{status.headline}</h2>
        <p>{status.lead}</p>
        <div className="ev-status__raw"><span>状态原文</span><code>{status.raw === null ? "—（没有 evaluation 指针）" : status.raw}</code></div>
      </aside>
    </header>
  );
}

function WaitingCallout({ raw, ledger }: { readonly raw: Record<string, unknown> | null; readonly ledger: EvaluationLedger }) {
  const waiting = asObject(raw?.waiting_human);
  const reason = typeof waiting?.reason === "string" ? waiting.reason : null;
  const status = summarizeStatus(raw, ledger);
  if (status.raw === null) return null;
  const failed = status.raw === "execution_failed" || (status.raw === "waiting_human" && reason === "execution_failed");
  const needsHuman = status.raw === "waiting_human" && reason === "needs_human";
  if (!failed && !needsHuman) return null;
  const label = reason === null ? "原因未记录" : <EnumValue map={WAITING_REASON_LABELS} value={reason} />;
  return (
    <aside className="ev-attention" data-tone={failed ? "danger" : "human"} aria-label="需要处理的状态">
      <span className="ev-attention__mark" aria-hidden="true">{failed ? "!" : "◆"}</span>
      <div>
        <span className="ev-eyebrow">{failed ? "EXECUTION FAILED / 执行故障" : "DECISION REQUIRED / 等待负责人"}</span>
        <h2>{failed ? "这次没有评出质量结论" : "规则把取舍交还给人"}</h2>
        <p>{failed
          ? "评审流程未走完。按规则需要选择重试评价或终止；这不是方案通过，也不是方案被退回修改。"
          : "当前不是自动通过。需要人工接受、附理由要求修改（追加修订预算）或终止；接受未关闭的阻断项时，必须写明风险与下游条件。"}</p>
        <div className="ev-attention__foot"><span>waiting_human.reason</span><code>{reason ?? "缺失"}</code><span>解释</span><span>{label}</span></div>
      </div>
    </aside>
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
        <span className="ev-eyebrow">ROUND STACK / 轮次栈</span>
        <p><b>{ledger.evaluations.length}</b> 份评价记录<span>每次修订留下的一轮，独立成档。</span></p>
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
      ) : <p className="ev-rounds__empty">还没有评价文件。空白不表示通过，也不表示尚未开始。</p>}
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
    <article className="ev-budget" aria-label="修订预算">
      <header><span className="ev-eyebrow">REVISION BUDGET</span><h3>修订预算</h3></header>
      <div className="ev-budget__numbers">
        <div><span>已用</span><strong>{budget.used}</strong><small>used</small></div>
        <i aria-hidden="true">/</i>
        <div><span>有效上限</span><strong>{budget.effectiveMax}</strong><small>base {budget.baseMax} + extra {budget.added}</small></div>
        <i aria-hidden="true">→</i>
        <div><span>记录余量</span><strong>{budget.recordedRemaining}</strong><small>remaining</small></div>
      </div>
      <p>{budget.note}</p>
      <p className="ev-budget__adjust"><span>人工追加来源</span><code>{budget.adjustments}</code></p>
    </article>
  );
}

function SupersededNotice({ selected, currentId, raw }: { readonly selected: EvaluationBundle; readonly currentId: string | null; readonly raw: Record<string, unknown> | null }) {
  if (raw === null) return <div className="ev-archive-note"><b>无当前状态指针</b><span>正在按已有记录陈列 {selected.id}；不推断它是否仍是当前轮次。</span></div>;
  if (currentId === selected.id) return <div className="ev-archive-note" data-current="true"><b>当前指针指向本轮</b><span>{selected.id} 是 state.evaluation.current_evaluation_id 指定的轮次。</span></div>;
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
        <div><span className="ev-eyebrow">FROZEN PROPOSAL / 冻结原文</span><h3>评价时的方案快照</h3></div>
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
        <details className="ev-target" open>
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
    return <article className="ev-record"><header className="ev-record__head"><div><span className="ev-eyebrow">EVALUATION REPORT</span><h3>评价报告原文</h3></div></header><ResourceGap resource={report} subject="评价报告" /></article>;
  }
  const parsed = reportTextExcerpts(report.data);
  return (
    <article className="ev-record">
      <header className="ev-record__head">
        <div><span className="ev-eyebrow">EVALUATION REPORT / 评价报告</span><h3>报告原文</h3></div>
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
      <RawJson resource={resource} title="输入快照原文" caption="冻结时实际看见的材料" open />
    </div>
  );
}

function RecordSection({ bundle, ledger, raw }: { readonly bundle: EvaluationBundle; readonly ledger: EvaluationLedger; readonly raw: Record<string, unknown> | null }) {
  const round = roundOf(bundle);
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  return (
    <section className="ev-chapter" id="ev-records" aria-label="原始档案">
      <ChapterHead no="05" kicker="SOURCE RECORDS / 原始档案" title="不给结论打折的原文">
        结构化投影方便对照，最终仍以这些原始文件为准。缺失、读失败、版本不符都原样标出，不用摘要盖过去。
      </ChapterHead>
      <div className="ev-record__stack">
        <EvaluationReport bundle={bundle} ledger={ledger} />
        <TargetRecord bundle={bundle} />
        <article className="ev-record">
          <header className="ev-record__head"><div><span className="ev-eyebrow">FROZEN INPUTS / 输入材料</span><h3>本轮评价看见了什么</h3></div><ToneBadge tone={bundle.inputSnapshot.state === "ok" ? "ok" : "unknown"}>{bundle.inputSnapshot.state === "ok" ? "已读取" : "存在缺口"}</ToneBadge></header>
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

function IndexRail({ bundle, raw, ledger }: { readonly bundle: EvaluationBundle; readonly raw: Record<string, unknown> | null; readonly ledger: EvaluationLedger }) {
  const round = roundOf(bundle);
  const decisionId = stringValue(asObject(okData(bundle.decision))?.decision_id) ?? "—";
  return (
    <aside className="ev-rail" aria-label="本轮阅读索引">
      <div className="ev-rail__sticky">
        <span className="ev-eyebrow">IN THIS ROUND / 本轮索引</span>
        <div className="ev-rail__round"><strong>{round === null ? "轮次未记" : `第 ${round} 轮`}</strong><code>{bundle.id}</code></div>
        <nav aria-label="页内目录">
          <a href="#ev-glance"><span>01</span>本轮速览</a>
          <a href="#ev-review"><span>02</span>三席评审</a>
          <a href="#ev-decision"><span>03</span>规则裁定与复盘</a>
          <a href="#ev-human"><span>04</span>人工决定与接受依据</a>
          <a href="#ev-records"><span>05</span>原始档案</a>
        </nav>
        <dl className="ev-rail__facts">
          <div><dt>方案修订</dt><dd><code>{revisionOf(bundle) ?? "—"}</code></dd></div>
          <div><dt>规则决定</dt><dd><code>{decisionId}</code></dd></div>
          <div><dt>报告文件</dt><dd><code>{bundle.report.state === "ok" ? "已读取" : "缺失或不可读"}</code></dd></div>
        </dl>
        <p className="ev-rail__note"><b>只读档案</b>本页没有提交决定、要求修改、终止或重试的入口。当前运行状态原文为 <code>{rawOrDash(raw?.status)}</code>。</p>
        {ledger.notices.length > 0 ? <p className="ev-rail__notices">{ledger.notices.length} 条目录读取说明见页尾。</p> : null}
      </div>
    </aside>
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
        <span className="ev-eyebrow">OPENING THE DOSSIER</span>
        <h1>正在翻阅评价档案</h1>
        <p>读取轮次、三席评审与接受依据。加载中不预先显示“通过”或“已完成”。</p>
      </div>
    );
  }
  if (error !== null || ledger === null) {
    return (
      <div className="ev-page">
        <div className="ev-fatal" role="alert">
          <span className="ev-eyebrow">DOSSIER UNAVAILABLE</span>
          <h1>评价档案未能打开</h1>
          <p>{error ?? "没有收到评价台账快照。"}</p>
          <p>没有可陈列的记录；不推断评价通过、失败或未开始。</p>
        </div>
      </div>
    );
  }
  const raw = okData(ledger.state);
  const request: RequestedRound = { id: requestedId, round: requestedRound, invalidRound };
  const resolution = resolveSelection(ledger, raw, request);
  const selected = resolution.bundle;
  const currentId = typeof raw?.current_evaluation_id === "string" ? raw.current_evaluation_id : null;
  const isCurrent = selected !== null && selected.id === currentId;
  const baseHref = currentHref ?? (typeof window === "undefined" ? "http://se.local/" : window.location.href);
  return (
    <article className="ev-page" aria-label="评价档案">
      <div className="ev-shell">
        <StatusHero ledger={ledger} raw={raw} runId={runId} selected={selected} isCurrent={isCurrent} />
        <RoundRail ledger={ledger} raw={raw} selected={selected} request={request} missing={resolution.missing} onSelect={onSelect} currentHref={baseHref} />
        <WaitingCallout raw={raw} ledger={ledger} />
        {ledger.state.state === "error" ? <ResourceGap resource={ledger.state} subject="当前评价状态 state.json#evaluation" /> : null}
        {ledger.manifest.state === "error" ? <ResourceGap resource={ledger.manifest} subject="评价配置 manifest.json" /> : null}
        <div className="ev-workspace">
          <main className="ev-main">
            {selected !== null ? (
              <>
                <section className="ev-chapter" id="ev-glance" aria-label="本轮速览">
                  <ChapterHead no="01" kicker="AT A GLANCE / 本轮速览" title="先把这一轮看明白">
                    {selected.id} 是独立的评价快照。下面先对齐轮次、修订与预算，再逐席看问题。
                  </ChapterHead>
                  <SupersededNotice selected={selected} currentId={currentId} raw={raw} />
                  <div className="ev-glance">
                    <BudgetCard raw={raw} ledger={ledger} selected={selected} />
                    <dl className="ev-glance__facts">
                      <div><dt>正在阅读</dt><dd><code>{selected.id}</code></dd></div>
                      <div><dt>轮次</dt><dd>{roundOf(selected) === null ? "记录未标轮次" : `第 ${roundOf(selected)} 轮`}</dd></div>
                      <div><dt>冻结修订</dt><dd><code>{revisionOf(selected) ?? "—"}</code></dd></div>
                      <div><dt>评价周期</dt><dd><code>{cycleOf(raw, [selected]) ?? "—"}</code></dd></div>
                      <div><dt>当前状态</dt><dd>{summarizeStatus(raw, ledger).statusLabel} <code>{rawOrDash(raw?.status)}</code></dd></div>
                    </dl>
                  </div>
                </section>
                <section className="ev-chapter" id="ev-review" aria-label="三席评审">
                  <ChapterHead no="02" kicker="THREE SEATS / 三席评审" title="需求、可行、交付，各说各的证据">
                    三席是同轮独立意见，不是三次投票。阻断项决定是否停下来，建议项允许带着下文走。
                  </ChapterHead>
                  <ReviewGrid bundle={selected} />
                </section>
                <section className="ev-chapter" id="ev-decision" aria-label="规则裁定与复盘">
                  <ChapterHead no="03" kicker="VERDICT &amp; RETRO / 裁定与复盘" title="规则怎么裁，旧账怎么结">
                    规则决定只回答下一步往哪走；复盘则把往轮每条问题对回它的结局，并把本轮新发现单独列出。
                  </ChapterHead>
                  <DecisionAndRetro bundle={selected} />
                </section>
                <section className="ev-chapter" id="ev-human" aria-label="人工决定与接受依据">
                  <ChapterHead no="04" kicker="HUMAN TRACE / 人工留痕" title="人改写了哪一步，凭什么接受">
                    人工决定、自动决定和接受记录是三份不同的证据。只有当前有效指针指向、哈希吻合的接受记录，才能作为可消费依据。
                  </ChapterHead>
                  <HumanDecisionsAndAcceptance bundle={selected} ledger={ledger} raw={raw} />
                </section>
                <RecordSection bundle={selected} ledger={ledger} raw={raw} />
              </>
            ) : resolution.missing === null ? (
              <section className="ev-no-round" aria-label="尚无评价记录">
                <span className="ev-eyebrow">NO ROUNDS RECORDED</span>
                <h2>这里还没有评价轮次</h2>
                <p>运行里尚未出现符合命名规则的 <code>evaluations/eval-NNNN/</code> 目录。这不等于评价已通过，也不等于流程没有启用。</p>
                <p>当前状态原文：<code>{rawOrDash(raw?.status)}</code>。{raw === null ? "状态里也没有 evaluation 指针。" : "等待首份评价记录到达后再来核对依据。"}</p>
              </section>
            ) : (
              <section className="ev-no-round" role="alert">
                <span className="ev-eyebrow">ROUND NOT FOUND</span>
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
          {selected !== null ? <IndexRail bundle={selected} raw={raw} ledger={ledger} /> : null}
        </div>
        <LedgerNotices ledger={ledger} />
        <footer className="ev-footer"><span>READ-ONLY DOSSIER</span><i aria-hidden="true" /><span>冻结证据 · 只读投影</span><span>没有写入入口</span></footer>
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
    return <div className="ev-page"><div className="ev-fatal" role="alert"><span className="ev-eyebrow">INVALID RUN</span><h1>未找到有效的运行地址</h1><p>请从运行列表进入，或检查地址里的运行 ID。</p></div></div>;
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
