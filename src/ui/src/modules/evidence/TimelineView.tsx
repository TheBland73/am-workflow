import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ModuleContext } from "../../core/registry/index.ts";
import { requestRunLocate, type RunDataPort, type RunLocateTarget, type RunSnapshot } from "../../core/run/index.ts";
import {
  EMPTY_FILTERS, evidenceSearch, filterTimeline, hasActiveFilters, isEvidenceDirectory, joinEvidencePath, parseEvidenceQuery,
  timelineCounts, type EvidenceQuery, type EvidenceQueryPatch, type TimelineFilters, type TimelineFocus, type TimelineItem,
} from "./model.ts";
import { useEventPages } from "./useEventPages.ts";

/** Upper bound on rendered event rows; older loaded rows stay reachable by window controls. */
export const TIMELINE_RENDER_LIMIT = 200;

export interface EvidenceReadOnlyProps {
  readonly port: RunDataPort;
  readonly runId: string;
  readonly snapshot: RunSnapshot;
}

function currentQuery(): EvidenceQuery {
  return parseEvidenceQuery(typeof window === "undefined" ? "" : window.location.search);
}

function focusKey(focus: TimelineFocus | null): string {
  if (!focus) return "";
  if (focus.kind === "event") return `event:${focus.seq}`;
  return focus.kind === "log" ? `log:${focus.ticketId}` : `${focus.kind}:${focus.id}`;
}

function matchesFocus(item: TimelineItem, focus: TimelineFocus | null): boolean {
  if (!focus) return false;
  switch (focus.kind) {
    case "event": return item.seq === focus.seq;
    case "task": return item.taskId === focus.id;
    case "ticket": return item.ticketId === focus.id;
    default: return false;
  }
}

function focusLabel(focus: TimelineFocus | null): string {
  if (!focus) return "";
  switch (focus.kind) {
    case "event": return `事件 #${focus.seq}`;
    case "task": return `任务 ${focus.id}`;
    case "ticket": return `票据 ${focus.id}`;
    case "log": return `日志 ${focus.ticketId}`;
  }
}

function nodeTarget(raw: Readonly<Record<string, unknown>>): RunLocateTarget | null {
  const value = raw.node_id ?? raw.nodeId;
  return typeof value === "string" && value.trim().length > 0 ? { kind: "node", nodeId: value.trim() } : null;
}

function evaluationTarget(raw: Readonly<Record<string, unknown>>): RunLocateTarget | null {
  const id = raw.evaluation_id;
  const round = raw.round_no;
  const evaluationId = typeof id === "string" && id.trim().length > 0 ? id.trim() : undefined;
  const roundNo = typeof round === "number" && Number.isSafeInteger(round) && round > 0 ? round : undefined;
  return evaluationId !== undefined || roundNo !== undefined
    ? { kind: "evaluation", ...(evaluationId === undefined ? {} : { evaluationId }), ...(roundNo === undefined ? {} : { roundNo }) }
    : null;
}

export function TimelineView({ port, runId, snapshot, context }: EvidenceReadOnlyProps & { readonly context?: ModuleContext }): JSX.Element {
  const pages = useEventPages(port, runId, snapshot, true);
  const [query, setQuery] = useState<EvidenceQuery>(currentQuery);
  const activeFocus = query.focus;
  const focusId = focusKey(activeFocus);
  const filtersActive = hasActiveFilters(query.filters);
  const committed = useRef({ search: typeof window === "undefined" ? "" : window.location.search, query });
  committed.current = { search: typeof window === "undefined" ? "" : window.location.search, query };

  const rewrite = useCallback((nextSearch: string): void => {
    if (typeof window !== "undefined") {
      window.history.replaceState(window.history.state, "", `${window.location.pathname}${nextSearch}${window.location.hash}`);
    }
    const next = parseEvidenceQuery(nextSearch);
    committed.current = { search: nextSearch, query: next };
    setQuery(next);
  }, []);

  const commit = useCallback((patch: EvidenceQueryPatch): void => {
    rewrite(evidenceSearch(committed.current.search, patch));
  }, [rewrite]);

  const filtersChanged = useCallback((key: keyof TimelineFilters, value: string): void => {
    const filters: TimelineFilters = { ...committed.current.query.filters, [key]: value };
    committed.current = { ...committed.current, query: { ...committed.current.query, filters, focus: null } };
    setQuery(committed.current.query);
    rewrite(evidenceSearch(committed.current.search, { filters, focus: null }));
  }, [rewrite]);

  const openFile = useCallback((file: string): void => {
    const search = evidenceSearch(committed.current.search, { file });
    rewrite(search);
    context?.navigate({ moduleId: "evidence", viewId: "evidence.files", runId });
  }, [context, rewrite, runId]);

  const locateTarget = useCallback((target: RunLocateTarget): void => {
    if (requestRunLocate({ runId, target, origin: "evidence.timeline" })) return;
    if (target.kind === "log") {
      // Standalone timelines still navigate; inside the run module the shared locator confirms first.
      const directory = `logs/${target.ticketId}`;
      if (!isEvidenceDirectory(directory)) return;
      const file = target.file === undefined ? null : joinEvidencePath(directory, target.file);
      const search = evidenceSearch(committed.current.search, {
        filters: EMPTY_FILTERS, focus: { kind: "log", ticketId: target.ticketId, file },
        file, clearFile: file === null, directory,
      });
      rewrite(search);
      context?.navigate({ moduleId: "evidence", viewId: "evidence.files", runId });
      return;
    }
    const title = target.kind === "task" ? "工作流任务尚未接入"
      : target.kind === "ticket" ? "工作流工单尚未接入"
      : target.kind === "node" ? "工作流节点尚未接入"
      : "评价轮次尚未接入";
    context?.notify({ tone: "info", title, message: "当前工作区没有可接收这种定位的视图；证据时间线保持原位。" });
  }, [context, rewrite, runId]);

  useEffect(() => {
    const onPop = (): void => setQuery(currentQuery());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // Resource deep links win over stale filters. Selecting a filter yourself deliberately clears focus.
  useEffect(() => {
    if (!activeFocus || activeFocus.kind === "log" || !filtersActive) return;
    commit({ filters: EMPTY_FILTERS, focus: activeFocus });
  }, [activeFocus, commit, filtersActive]);

  useEffect(() => {
    if (activeFocus?.kind === "log" && context) {
      context.navigate({ moduleId: "evidence", viewId: "evidence.files", runId });
    }
  }, [activeFocus, context, runId]);

  const filtered = useMemo(() => filterTimeline(pages.items, query.filters), [pages.items, query.filters]);
  // Keep the DOM bounded even when a fallback port supplies a whole snapshot or
  // the reader has walked many older pages. The full loaded set stays in the
  // model; only this window is rendered at once.
  const [windowShift, setWindowShift] = useState(0);
  const filterKey = `${runId}\u0000${query.filters.task}\u0000${query.filters.ticket}\u0000${query.filters.event}\u0000${query.filters.keyword}`;
  useEffect(() => { setWindowShift(0); }, [filterKey]);
  const counts = timelineCounts(snapshot.events);
  const matched = useMemo(() => pages.items.filter((item) => matchesFocus(item, activeFocus)), [pages.items, activeFocus]);
  const waitingForHistory = Boolean(activeFocus && activeFocus.kind !== "log" && !filtersActive && matched.length === 0 && pages.nextBefore !== null);
  const autoPages = useRef({ key: "", count: 0 });
  useEffect(() => {
    if (autoPages.current.key !== focusId) autoPages.current = { key: focusId, count: 0 };
  }, [focusId]);
  useEffect(() => {
    if (!waitingForHistory || pages.loading || pages.loadingOlder || pages.olderError || !pages.paged) return;
    if (autoPages.current.count >= 64) return;
    autoPages.current.count += 1;
    pages.loadOlder();
  }, [waitingForHistory, pages]);

  const focusMissing = Boolean(activeFocus && activeFocus.kind !== "log" && !filtersActive && pages.initialized && matched.length === 0
    && (pages.nextBefore === null || autoPages.current.count >= 64));

  const scrollRef = useRef<HTMLDivElement>(null);
  const locatedKey = useRef("");
  const followLatest = useRef(true);
  const newestSeq = pages.items.reduce((highest, item) => Math.max(highest, item.seq), 0);
  const previousNewest = useRef<number | null>(null);
  const [newCount, setNewCount] = useState(0);

  useEffect(() => {
    const node = scrollRef.current;
    if (!pages.initialized) return;
    if (previousNewest.current === null) {
      previousNewest.current = newestSeq;
      requestAnimationFrame(() => { if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight; });
      return;
    }
    if (newestSeq > previousNewest.current) {
      const old = previousNewest.current;
      const fresh = pages.items.filter((item) => item.seq > old).length;
      previousNewest.current = newestSeq;
      if (followLatest.current && !activeFocus) {
        requestAnimationFrame(() => { if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight; });
      } else if (fresh > 0) setNewCount((count) => count + fresh);
    }
  }, [newestSeq, pages.initialized, pages.items, activeFocus]);

  useEffect(() => {
    if (!activeFocus || activeFocus.kind === "log" || filtersActive) { locatedKey.current = ""; return; }
    if (matched.length === 0) return;
    const target = matched[matched.length - 1]!;
    const key = `${focusId}@${target.seq}`;
    if (locatedKey.current === key) return;
    locatedKey.current = key;
    followLatest.current = false;
    const row = scrollRef.current?.querySelector<HTMLElement>(`[data-seq="${target.seq}"]`);
    row?.scrollIntoView?.({ block: "center" });
  }, [activeFocus, filtersActive, focusId, matched]);

  const clearFocus = useCallback((): void => {
    locatedKey.current = "";
    followLatest.current = true;
    commit({ focus: null });
  }, [commit]);
  const clearFilters = useCallback((): void => {
    commit({ filters: EMPTY_FILTERS, focus: null });
  }, [commit]);
  const jumpLatest = (): void => {
    if (activeFocus) clearFocus();
    followLatest.current = true;
    setNewCount(0);
    setWindowShift(0);
    requestAnimationFrame(() => { if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight; });
  };
  const setFollow = (): void => {
    const node = scrollRef.current;
    if (!node) return;
    const atBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 48;
    followLatest.current = atBottom;
    if (atBottom) setNewCount(0);
  };
  const visibleWindow = (() => {
    if (filtered.length <= TIMELINE_RENDER_LIMIT) return { start: 0, rows: filtered };
    const latestStart = filtered.length - TIMELINE_RENDER_LIMIT;
    let start = Math.max(0, latestStart - windowShift * TIMELINE_RENDER_LIMIT);
    if (activeFocus && activeFocus.kind !== "log") {
      const target = matched[matched.length - 1];
      const targetIndex = target === undefined ? -1 : filtered.findIndex((item) => item.seq === target.seq);
      if (targetIndex >= 0) start = Math.max(0, Math.min(targetIndex, latestStart));
    }
    return { start, rows: filtered.slice(start, start + TIMELINE_RENDER_LIMIT) };
  })();

  return (
    <section className="evidence-view evidence-timeline" aria-labelledby="evidence-timeline-title">
      <header className="evidence-head">
        <div><p className="eyebrow">EVIDENCE / CONFIRMED EVENTS</p><h2 id="evidence-timeline-title">事件时间线</h2></div>
        <p className="evidence-head__meta">已载入 {pages.items.length} 条已确认事件 · 当前显示 {visibleWindow.rows.length} 条{visibleWindow.rows.length !== filtered.length ? ` / 已筛出 ${filtered.length} 条（DOM 仅保留一个有界窗口）` : ""}{filtersActive ? "（仅当前已载入范围）" : ""}</p>
      </header>
      {filtered.length > TIMELINE_RENDER_LIMIT ? (
        <div className="evidence-inline-status" role="group" aria-label="时间线显示窗口" data-testid="timeline-window-controls">
          <span>为保持页面流畅，只渲染 {TIMELINE_RENDER_LIMIT} 条已确认事件。</span>
          <button type="button" className="evidence-link" disabled={activeFocus !== null && activeFocus.kind !== "log" || visibleWindow.start === Math.max(0, filtered.length - TIMELINE_RENDER_LIMIT)} onClick={() => setWindowShift((shift) => Math.max(0, shift - 1))}>显示更新 {TIMELINE_RENDER_LIMIT} 条</button>
          <button type="button" className="evidence-link" disabled={activeFocus !== null && activeFocus.kind !== "log" || visibleWindow.start === 0} onClick={() => { followLatest.current = false; setWindowShift((shift) => shift + 1); }}>显示更早 {TIMELINE_RENDER_LIMIT} 条</button>
        </div>
      ) : null}

      <div className="evidence-diagnostics" role="group" aria-label="事件对齐计数" data-testid="timeline-counts">
        <span title="高于运行状态游标、尚待确认的事件，包含未识别类型">未确认<b>{counts.pending}</b></span>
        <span title="损坏、截断或缺少有效 seq/event 的事件行">坏行<b>{counts.malformed}</b></span>
        <span title="重复 seq；只保留首次出现的事件">重复<b>{counts.duplicates}</b></span>
        <span title="事件类型不在已发布词表中；原文仍按只读 JSON 展示">未识别类型<b>{counts.unknown}</b></span>
        {counts.otherRun > 0 ? <span title="run_id 不属于当前运行，不会进入时间线">其他运行<b>{counts.otherRun}</b></span> : null}
        {counts.outOfOrder > 0 ? <span title="到达时 seq 逆序；确认仍以权威游标为准">乱序到达<b>{counts.outOfOrder}</b></span> : null}
      </div>

      <div className="evidence-filters" role="search" aria-label="筛选事件">
        <label>task ID<input aria-label="按 task 筛选" data-testid="filter-task" value={query.filters.task} onChange={(event) => filtersChanged("task", event.target.value)} placeholder="精确 task_id" /></label>
        <label>ticket ID<input aria-label="按 ticket 筛选" data-testid="filter-ticket" value={query.filters.ticket} onChange={(event) => filtersChanged("ticket", event.target.value)} placeholder="精确 ticket" /></label>
        <label>事件类型<select aria-label="按事件类型筛选" data-testid="filter-event" value={query.filters.event} onChange={(event) => filtersChanged("event", event.target.value)}>
          <option value="">全部事件</option>
          {Object.entries(Object.fromEntries(pages.items.map((item) => [item.event, item.label]))).sort((a, b) => a[1].localeCompare(b[1], "zh-CN")).map(([name, label]) => <option key={name} value={name}>{label} · {name}</option>)}
        </select></label>
        <label>关键词<input aria-label="按关键词筛选" data-testid="filter-keyword" value={query.filters.keyword} onChange={(event) => filtersChanged("keyword", event.target.value)} placeholder="摘要、原始行或 seq" /></label>
        {filtersActive ? <button type="button" className="evidence-link" onClick={clearFilters}>清空筛选</button> : null}
      </div>

      {activeFocus && activeFocus.kind !== "log" ? (
        <div className={`evidence-focus ${focusMissing ? "is-missing" : matched.length > 0 ? "is-found" : "is-searching"}`} role="status" data-testid="timeline-focus-status">
          <span>{focusMissing ? `时间线内没有找到${focusLabel(activeFocus)}` : matched.length > 0 ? `已定位：${focusLabel(activeFocus)}${matched.length > 1 ? `（${matched.length} 条关联事件）` : ""}` : pages.loadingOlder || waitingForHistory ? `正在向历史载入，寻找${focusLabel(activeFocus)}…` : `等待定位：${focusLabel(activeFocus)}`}</span>
          <button type="button" className="evidence-link" onClick={clearFocus}>清除定位</button>
        </div>
      ) : null}

      {pages.error && pages.initialized ? <div className="evidence-notice is-error" role="alert">刷新失败：{pages.error}。已保留已载入内容。<button type="button" className="evidence-link" onClick={pages.reload}>重试刷新</button></div> : null}
      {pages.error && !pages.initialized ? <div className="evidence-empty is-error" role="alert"><strong>事件读取失败</strong><p>{pages.error}</p><button type="button" className="evidence-button" onClick={pages.reload}>重新读取事件</button></div> : null}

      <div className="evidence-timeline__scroller" ref={scrollRef} onScroll={setFollow} aria-label="已确认事件列表" tabIndex={0} data-testid="timeline-scroller">
        {!pages.initialized && !pages.error ? <div className="evidence-empty" role="status">正在读取已确认事件…</div> : null}
        {pages.initialized && filtered.length === 0 ? <div className="evidence-empty"><strong>{filtersActive ? "没有符合筛选条件的事件" : "暂无已确认事件"}</strong>{filtersActive ? <p>调整或清空筛选条件后再查看。</p> : <p>服务端确认事件后，会在下一次只读刷新中出现在这里。</p>}</div> : null}
        <ol className="timeline-list">
          {visibleWindow.rows.map((item) => {
            const focused = matchesFocus(item, activeFocus);
            const linkedFile = item.event === "quarantine_created" && typeof item.raw.quarantine_path === "string" ? item.raw.quarantine_path : null;
            const node = nodeTarget(item.raw);
            const evaluation = evaluationTarget(item.raw);
            const ticketWorkflow = item.ticketId && /^[A-Za-z][A-Za-z0-9._-]*$/.test(item.ticketId) ? item.ticketId : null;
            const logAvailable = ticketWorkflow !== null && isEvidenceDirectory(`logs/${ticketWorkflow}`);
            return (
              <li key={item.seq} className={`timeline-row ${focused ? "is-focused" : ""} ${item.unknown ? "is-unknown" : ""}`} data-testid="timeline-event" data-seq={item.seq} data-event={item.event} data-unknown={item.unknown ? "true" : "false"} data-focused={focused ? "true" : undefined}>
                <div className="timeline-row__rail"><span className="timeline-row__dot" aria-hidden="true" /><span className="timeline-row__seq">#{item.seq}</span></div>
                <div className="timeline-row__body">
                  <div className="timeline-row__head">
                    <div><span className="timeline-row__label">{item.label}</span><code className="timeline-row__event">{item.event}</code>{item.unknown ? <span className="badge is-warning">未识别事件类型</span> : null}</div>
                    <time dateTime={item.timestamp ?? undefined} className="timeline-row__time">{item.timestamp ?? "—"}</time>
                  </div>
                  <p className="timeline-row__summary">{item.summary}</p>
                  <div className="timeline-row__chips">
                    {item.taskId ? <span className="mono-chip">task · {item.taskId}</span> : null}
                    {item.ticketId ? <span className="mono-chip">ticket · {item.ticketId}</span> : null}
                    {item.runId ? <span className="mono-chip">run · {item.runId}</span> : null}
                    {linkedFile ? <button type="button" className="evidence-link" onClick={() => openFile(linkedFile)}>查看相关记录 →</button> : null}
                  </div>
                  {item.taskId || ticketWorkflow || node || evaluation ? <div className="timeline-row__actions" aria-label={`事件 #${item.seq} 的关联对象`}>
                    {item.taskId ? <button type="button" className="timeline-action" onClick={() => locateTarget({ kind: "task", taskId: item.taskId! })} title="在运行工作流中定位任务">定位任务 {item.taskId}</button> : null}
                    {ticketWorkflow ? <button type="button" className="timeline-action" onClick={() => locateTarget({ kind: "ticket", ticketId: ticketWorkflow })} title="在运行工作流中定位工单">定位工单 {ticketWorkflow}</button> : null}
                    {logAvailable && ticketWorkflow ? <button type="button" className="timeline-action" onClick={() => locateTarget({ kind: "log", ticketId: ticketWorkflow })}>查看工单日志 {ticketWorkflow}</button> : null}
                    {node ? <button type="button" className="timeline-action" onClick={() => locateTarget(node)} title="定位工作流节点">定位节点 {node.kind === "node" ? node.nodeId : ""}</button> : null}
                    {evaluation ? <button type="button" className="timeline-action" onClick={() => locateTarget(evaluation)} title="定位评价轮次">{`定位评价轮次 ${evaluation.kind === "evaluation" ? (evaluation.roundNo === undefined ? evaluation.evaluationId ?? "" : `第 ${evaluation.roundNo} 轮${evaluation.evaluationId ? ` · ${evaluation.evaluationId}` : ""}`) : ""}`}</button> : null}
                  </div> : null}
                  <details className="timeline-row__raw"><summary>原始事件 JSON（只读）</summary><pre>{JSON.stringify(item.raw, null, 2)}</pre></details>
                </div>
              </li>
            );
          })}
        </ol>
        {pages.loadingOlder ? <div className="evidence-inline-status" role="status">正在读取更早事件…</div> : null}
        {pages.olderError ? <div className="evidence-notice is-error" role="alert">读取更早事件失败：{pages.olderError}。已保留当前时间线。<button type="button" className="evidence-link" onClick={pages.loadOlder}>重试更早一页</button></div> : null}
      </div>

      <footer className="evidence-timeline__foot">
        <div>{pages.nextBefore !== null ? <button type="button" className="evidence-button evidence-button--quiet" onClick={pages.loadOlder} disabled={pages.loadingOlder || !pages.paged}>向历史载入更早一页</button> : pages.initialized && pages.paged ? <span>已到事件文件起点 · 共 {pages.items.length} 条</span> : pages.initialized ? <span>当前端口回退为已确认事件快照</span> : null}</div>
        <span className="evidence-confirmation-status" role="status" data-testid="timeline-confirmation-status">{counts.pending > 0 ? `有 ${counts.pending} 条未确认事件` : "等待事件"}</span>
        {newCount > 0 ? <button type="button" className="evidence-new-events" onClick={jumpLatest}>↓ {newCount} 条新事件，回到最新</button> : null}
      </footer>
    </section>
  );
}
