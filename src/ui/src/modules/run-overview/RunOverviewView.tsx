import { useEffect, useMemo, useRef, useState } from "react";
import type { ModuleContext } from "../../core/registry";
import {
  HttpRunDataPort, RunStore, isValidRunId, useRunStore,
} from "../../core/run/index.ts";
import { runIdFromPath } from "../../workbench/run-route";
import {
  projectRunOverview,
  type EvaluationSummary, type HealthStage, type HealthTone,
  type OverviewHeader, type RunOverview, type StatusTally,
} from "./health";
import "./overview.css";

const TONE_TEXT: Readonly<Record<HealthTone, string>> = {
  done: "已完成", active: "进行中", human: "等待人工", blocked: "受阻",
  pending: "待开始", unknown: "未知", not_applicable: "不适用",
};
const TONE_MARK: Readonly<Record<HealthTone, string>> = {
  done: "✓", active: "●", human: "◆", blocked: "×", pending: "○", unknown: "?", not_applicable: "–",
};

function formatTime(value: string | null, withDate = true): string {
  if (value === null) return "未提供";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    ...(withDate ? { month: "2-digit", day: "2-digit" } : {}),
    hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(date);
}

function goalText(rawManifest: unknown, evaluationGoal: unknown): string | null {
  const pick = (value: unknown): string | null => {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
    const idea = (value as Record<string, unknown>).idea;
    return typeof idea === "string" && idea.trim().length > 0 ? idea.trim() : null;
  };
  return pick(rawManifest) ?? pick(evaluationGoal);
}

function isProjectNameDuplicate(projectName: string, title: string): boolean {
  const normalize = (value: string) => value.replace(/\s+/g, " ").replace(/(?:…|\.{3})$/, "").trim().toLocaleLowerCase();
  const name = normalize(projectName);
  const goal = normalize(title);
  return name.length > 0 && (goal === name || goal.startsWith(name));
}

function Hero({ header, attention, goal }: { header: OverviewHeader; attention: RunOverview["attention"]; goal: string | null }) {
  const title = header.title || "尚未提供运行目标";
  const showProjectName = !isProjectNameDuplicate(header.projectName, title);
  return (
    <header className="ov-hero" data-attention={attention}>
      <div className="ov-hero__copy">
        <div className="ov-hero__eyebrow">
          <span>RUN OVERVIEW</span>
          {showProjectName ? <><i aria-hidden="true" /><span>{header.projectName}</span></> : null}
        </div>
        <h1 id="ov-run-title" title={header.title || undefined}>{title}</h1>
        {goal !== null && goal !== header.title ? (
          <div className="ov-hero__goal"><span>原始目标</span><p>{goal}</p></div>
        ) : header.titleSource === "none" ? <p className="ov-hero__missing">目标原文尚未到达；页面不补写标题。</p> : null}
        <dl className="ov-meta">
          <div><dt>运行 ID</dt><dd><code>{header.runId ?? "未提供"}</code></dd></div>
          <div><dt>创建</dt><dd title={header.createdAt ?? undefined}>{formatTime(header.createdAt)}</dd></div>
          <div><dt>最近更新</dt><dd title={header.updatedAt ?? undefined}>{formatTime(header.updatedAt)}</dd></div>
          <div><dt>标题来源</dt><dd>{header.titleSource === "manifest" ? "运行清单原文" : header.titleSource === "evaluation" ? "评价目标快照" : "暂无"}</dd></div>
        </dl>
      </div>
      <div className="ov-hero__status" data-known={header.status.known}>
        <span className="ov-hero__status-label">运行状态</span>
        <strong><i aria-hidden="true" />{header.status.text}</strong>
        <small>{header.status.known ? "来自权威状态" : `来源：${header.status.source === "summary" ? "摘要（非权威）" : "尚未就绪"}`}</small>
      </div>
    </header>
  );
}

function Signal({ overview }: { overview: RunOverview }) {
  const tone = overview.attention === "none" ? "done" : overview.attention === "attention" ? "human" : "unknown";
  const title = overview.attention === "none" ? "当前未见需要人工介入的信号" : overview.attention === "attention" ? "有事项需要关注" : "状态尚未完整对齐";
  return (
    <aside className="ov-signal" data-tone={tone} role="status" aria-label="运行关注信号">
      <span className="ov-signal__mark" aria-hidden="true">{overview.attention === "none" ? "✓" : overview.attention === "attention" ? "◆" : "?"}</span>
      <div><strong>{title}</strong><p>{overview.attentionText}</p></div>
      <span className="ov-signal__source">{overview.attention === "none" ? "无待处理信号" : overview.attention === "attention" ? "ATTENTION" : "UNVERIFIED"}</span>
    </aside>
  );
}

function StagePanel({ stages, selected, onSelect }: {
  stages: readonly HealthStage[]; selected: HealthStage | null; onSelect: (id: HealthStage["id"]) => void;
}) {
  return (
    <section className="ov-section" aria-labelledby="ov-stages-title">
      <div className="ov-section__head">
        <div><span className="ov-kicker">HEALTH TRACK</span><h2 id="ov-stages-title">运行健康轨道</h2></div>
        <p>从讨论到验收的五个观察位。点击阶段，到本页定位它的判断依据。</p>
      </div>
      <ol className="ov-rail">
        {stages.map((stage, index) => (
          <li key={stage.id} data-tone={stage.tone}>
            <button
              type="button" className="ov-stage" data-tone={stage.tone}
              aria-pressed={selected?.id === stage.id} aria-controls={stage.target.anchor}
              aria-label={`${stage.title}，${TONE_TEXT[stage.tone]}，${stage.status}。${stage.target.label}`}
              onClick={() => onSelect(stage.id)}
            >
              <span className="ov-stage__top"><span className="ov-stage__no">{String(index + 1).padStart(2, "0")}</span><span className="ov-stage__mark" aria-hidden="true">{TONE_MARK[stage.tone]}</span></span>
              <strong>{stage.title}</strong>
              <span className="ov-stage__state">{stage.status}<small>{TONE_TEXT[stage.tone]}</small></span>
              <span className="ov-stage__summary">{stage.summary}</span>
              <span className="ov-stage__link">{stage.target.label}<b aria-hidden="true">↘</b></span>
            </button>
          </li>
        ))}
      </ol>
      {selected ? (
        <div className="ov-evidence" id={selected.target.anchor} tabIndex={-1} role="region" aria-live="polite" aria-label={`${selected.title}依据`}>
          <div className="ov-evidence__head">
            <div><span className="ov-kicker">EVIDENCE / {selected.id.toUpperCase()}</span><h3>{selected.title} · 判断依据</h3></div>
            <span className="ov-pill" data-tone={selected.tone}>{TONE_MARK[selected.tone]} {TONE_TEXT[selected.tone]}</span>
          </div>
          <p className="ov-evidence__note">{selected.target.note}</p>
          <div className="ov-table-wrap">
            <table className="ov-table">
              <thead><tr><th scope="col">来源</th><th scope="col">字段</th><th scope="col">观测值</th></tr></thead>
              <tbody>{selected.evidence.map((item, index) => (
                <tr key={`${item.source}-${item.field}-${index}`}><td><code>{item.source}</code></td><td>{item.field}</td><td>{item.value}</td></tr>
              ))}</tbody>
            </table>
          </div>
          {selected.evidence.length === 0 ? <p className="ov-muted">这一阶段没有可展示的依据，不能据此判断为完成。</p> : null}
        </div>
      ) : <p className="ov-rail__hint">选择任一阶段，可展开对应依据。完整流程视图尚未提供，本页只定位已观测到的证据。</p>}
    </section>
  );
}

function TallyCard({ title, caption, tally }: { title: string; caption: string; tally: StatusTally }) {
  return (
    <article className="ov-card ov-tally">
      <div className="ov-card__head"><div><span className="ov-kicker">{caption}</span><h3>{title}</h3></div><div className="ov-total"><b>{tally.total ?? "—"}</b><small>总数</small></div></div>
      {tally.entries.length > 0 ? (
        <ul className="ov-tally__list">{tally.entries.map((entry) => (
          <li key={entry.status}><span><i aria-hidden="true" />{entry.label}{entry.label !== entry.status ? <code>{entry.status}</code> : null}</span><b>{entry.count}</b></li>
        ))}</ul>
      ) : tally.total === 0 ? <p className="ov-muted">当前没有{title}记录。</p> : tally.total === null ? <p className="ov-muted">权威计数尚未到达，无法汇总各状态。</p> : <p className="ov-muted">没有可归类的已知状态。</p>}
      {tally.unknown.length > 0 ? (
        <div className="ov-unknown"><strong>未识别状态 · 保留原文</strong><ul>{tally.unknown.map((entry) => <li key={entry.raw}><code>{entry.raw}</code><span>× {entry.count}</span></li>)}</ul></div>
      ) : null}
    </article>
  );
}

function EvaluationCard({ evaluation }: { evaluation: EvaluationSummary }) {
  const applicability = evaluation.applicable === false ? "本运行未启用评价" : evaluation.applicable === true ? "本运行已启用评价" : "是否启用评价尚未确认";
  return (
    <article className="ov-card ov-evaluation">
      <div className="ov-card__head">
        <div><span className="ov-kicker">EVALUATION</span><h3>评价与修订</h3></div>
        <span className="ov-pill" data-tone={evaluation.available ? "active" : "unknown"}>{evaluation.available ? "数据可用" : "数据未就绪"}</span>
      </div>
      <p className="ov-evaluation__lead">{applicability}。{evaluation.applicable === null ? "不把缺失配置当成旧流程。" : ""}</p>
      <dl className="ov-facts">
        <div><dt>原始状态</dt><dd>{evaluation.rawStatus !== null ? <code>{evaluation.rawStatus}</code> : "—"}</dd></div>
        <div><dt>当前轮次</dt><dd>{evaluation.round !== null ? `第 ${evaluation.round} 轮` : "—"}</dd></div>
        <div><dt>已用修订</dt><dd>{evaluation.revisionsUsed !== null ? evaluation.revisionsUsed : "—"}</dd></div>
        <div><dt>修订上限</dt><dd>{evaluation.maxRevisions !== null ? evaluation.maxRevisions : "—"}</dd></div>
        <div><dt>数据切片</dt><dd><code>{evaluation.sliceStatus}</code></dd></div>
      </dl>
      <p className="ov-evaluation__detail">{evaluation.detailNote}</p>
    </article>
  );
}

function WorkList({ title, caption, empty, items }: { title: string; caption: string; empty: string; items: RunOverview["activeItems"] }) {
  return (
    <article className="ov-card ov-work">
      <div className="ov-card__head"><div><span className="ov-kicker">{caption}</span><h3>{title}</h3></div><span className="ov-count">{items.length}</span></div>
      {items.length > 0 ? <ul className="ov-work__list">{items.map((item) => (
        <li key={`${item.kind}-${item.id}`}><span className="ov-kind">{item.kind}</span><code>{item.id}</code><span className="ov-work__status">{item.status}</span></li>
      ))}</ul> : <p className="ov-muted">{empty}</p>}
    </article>
  );
}

function EventsCard({ events }: { events: RunOverview["recentEvents"] }) {
  return (
    <article className="ov-card ov-events">
      <div className="ov-card__head">
        <div><span className="ov-kicker">RECENT ACTIVITY</span><h3>最近事件</h3></div>
        <span className="ov-pill" data-tone={events.state === "ready" ? "done" : "unknown"}>{events.cutoff !== null ? `对齐至 #${events.cutoff}` : "尚未对齐"}</span>
      </div>
      <p className="ov-events__note">{events.note}</p>
      {events.state === "unavailable" ? <div className="ov-unavailable" role="status"><b>事件流暂不可用</b><span>不能用事件推测进度；上方健康信息仍来自各数据切片。</span></div>
        : events.items.length === 0 ? <p className="ov-muted">截至权威状态对齐序号，没有可展示的最近事件。</p>
        : (
          <ol className="ov-events__list">{events.items.map((event) => (
            <li key={`${event.seq}-${event.type}-${event.ts ?? ""}`}>
              <span className="ov-events__seq">#{event.seq}</span>
              <div className="ov-events__body">
                <div><strong>{event.label}</strong><code>{event.type}</code><time dateTime={event.ts ?? undefined} title={event.ts ?? undefined}>{formatTime(event.ts)}</time></div>
                <p>{event.detail || "无补充说明"}</p>
              </div>
            </li>
          ))}</ol>
        )}
    </article>
  );
}

/** Pure, fully controllable presentation for visual and contract tests. */
export function RunOverviewScreen({ overview, goal = null, loading = false }: { overview: RunOverview; goal?: string | null; loading?: boolean }) {
  const [selectedId, setSelectedId] = useState<HealthStage["id"] | null>(null);
  const selected = overview.stages.find((stage) => stage.id === selectedId) ?? null;
  const previousSelection = useRef<HealthStage["id"] | null>(null);
  useEffect(() => {
    if (selectedId !== null && previousSelection.current !== selectedId) {
      const anchor = overview.stages.find((stage) => stage.id === selectedId)?.target.anchor;
      const node = anchor ? document.getElementById(anchor) : null;
      if (typeof node?.scrollIntoView === "function") node.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    previousSelection.current = selectedId;
  }, [overview.stages, selectedId]);

  if (loading) return <div className="ov-loading" role="status" aria-live="polite"><span /><strong>正在读取运行概览</strong><p>等待持久状态与投影结果，尚未生成健康结论。</p></div>;
  return (
    <article className="ov-page" aria-labelledby="ov-run-title">
      <div className="ov-shell">
        <Hero header={overview.header} attention={overview.attention} goal={goal} />
        <Signal overview={overview} />
        <StagePanel stages={overview.stages} selected={selected} onSelect={setSelectedId} />
        <section className="ov-section" aria-labelledby="ov-inventory-title">
          <div className="ov-section__head"><div><span className="ov-kicker">INVENTORY</span><h2 id="ov-inventory-title">运行盘点</h2></div><p>数量只认已加载的权威切片；未知原文单列，不计入任何成功或失败。</p></div>
          <div className="ov-grid ov-grid--tallies"><TallyCard title="任务" caption="TASKS / STATUS" tally={overview.tasks} /><TallyCard title="工单" caption="TICKETS / STATUS" tally={overview.tickets} /></div>
          <div className="ov-grid ov-grid--ops">
            <article className="ov-card ov-execution">
              <div className="ov-card__head"><div><span className="ov-kicker">EXECUTION QUEUE</span><h3>执行队列</h3></div></div>
              <dl className="ov-execution__stats">
                <div data-tone="active"><dt>运行中</dt><dd>{overview.execution.running ?? "—"}</dd></div>
                <div><dt>排队中</dt><dd>{overview.execution.queued ?? "—"}</dd></div>
                <div data-tone={overview.execution.quarantined ? "blocked" : "neutral"}><dt>隔离中</dt><dd>{overview.execution.quarantined ?? "—"}</dd></div>
              </dl>
              <p className="ov-muted">{overview.execution.running === null && overview.execution.queued === null && overview.execution.quarantined === null ? "权威状态尚未到达，队列计数不可用。" : "队列数来自 state.json 的当前集合，不是事件累计值。"}</p>
            </article>
            <EvaluationCard evaluation={overview.evaluation} />
          </div>
        </section>
        <section className="ov-section" aria-labelledby="ov-focus-title">
          <div className="ov-section__head"><div><span className="ov-kicker">WORK FOCUS</span><h2 id="ov-focus-title">工作焦点</h2></div><p>正在执行与需要人看一眼的事项分开列出，评价信号见上方关注条。</p></div>
          <div className="ov-grid ov-grid--work">
            <WorkList title="正在执行" caption="IN MOTION" empty="当前未列出正在执行的任务或工单。" items={overview.activeItems} />
            <WorkList title="待处理与异常" caption="NEEDS ATTENTION" empty="当前未列出需要人工处理的任务或工单。" items={overview.attentionItems} />
          </div>
        </section>
        <EventsCard events={overview.recentEvents} />
        {overview.issues.length > 0 ? (
          <section className="ov-section ov-issues" aria-labelledby="ov-issues-title">
            <div className="ov-section__head"><div><span className="ov-kicker">PROJECTION NOTES</span><h2 id="ov-issues-title">数据边界与投影提示</h2></div><p>这些是切片缺口或解析提示，不是新增的工作流状态。</p></div>
            <ul>{overview.issues.map((issue, index) => (
              <li key={`${issue.source}-${issue.status}-${index}`}><code>{issue.source}</code><span className="ov-pill" data-tone="unknown">{issue.status}</span><p>{issue.message}</p></li>
            ))}</ul>
          </section>
        ) : null}
        <footer className="ov-footer"><span>READ-ONLY RUN VIEW</span><i aria-hidden="true" /><span>持久数据投影 · 无写入口</span><span className="ov-footer__id">{overview.header.runId ?? "未选择运行"}</span></footer>
      </div>
    </article>
  );
}

/** Live container: one shared HTTP port feeds the run store and the raw manifest read. */
export default function RunOverviewView({ context }: { context: ModuleContext }) {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const store = useMemo(() => new RunStore(port), [port]);
  const snapshot = useRunStore(store);
  const [manifest, setManifest] = useState<unknown>(null);
  useEffect(() => {
    if (runId === null || !isValidRunId(runId)) return;
    store.openRun(runId);
    let live = true;
    void port.readJson(runId, "manifest.json").then((result) => { if (live && result.ok) setManifest(result.data); });
    return () => { live = false; store.closeRun(); };
  }, [port, runId, store]);
  if (runId === null || !isValidRunId(runId)) return <div className="ov-page"><div className="ov-invalid" role="alert"><strong>未找到有效的运行地址</strong><p>请从运行列表进入，或检查地址中的 runId。</p></div></div>;
  const overview = projectRunOverview(snapshot, manifest);
  const loading = (snapshot.phase === "idle" || snapshot.phase === "loading") && manifest === null;
  return <RunOverviewScreen overview={overview} goal={goalText(manifest, snapshot.evaluation.goal)} loading={loading} />;
}
