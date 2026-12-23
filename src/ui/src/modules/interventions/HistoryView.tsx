import { useEffect, useMemo, useRef, useState } from "react";
import { HttpReceiptsPort, type ReceiptsPort } from "../../core/control";
import { HttpRunDataPort } from "../../core/run/http-port";
import { useRunStore, type RunSnapshot, type RunStore } from "../../core/run";
import type { RunDataPort } from "../../core/run/types";
import {
  loadHistorySnapshot, materializeHistory, type HistoryEntry, type ManualHistory, type RejectedEntry,
} from "./history";
import "./history.css";

interface Props {
  readonly runId: string | null;
  readonly store: RunStore;
  readonly dataPort?: RunDataPort;
  readonly receiptsPort?: ReceiptsPort;
}

const AUTHORITY_TONE: Readonly<Record<string, string>> = {
  local_non_authoritative: "local", orchestrator_rejection: "rejected", formal_automatic: "automatic",
  formal_human: "human", formal_acceptance: "acceptance", formal_event: "event",
};
const SOURCE_EMPTY: Readonly<Record<string, string>> = {
  local: "还没有本机提交或失败回执。提交一条操作后，本机观察会留在这里；它始终不是正式记录。",
  rejected: "编排器没有留下被拒命令原件。",
  formal: "还没有可读取的自动结论、人工决定、接受记录或正式评价事件。",
};

export function HistoryEntryCard({ entry, scope }: { readonly entry: HistoryEntry; readonly scope: string }) {
  return <article className={`hv-card hv-card-${AUTHORITY_TONE[entry.authority] ?? "event"}`} data-authority={entry.authority} data-entry-id={entry.id} data-history-entry data-testid={`history-entry-${scope}`}>
    <header className="hv-card-head">
      <div><span className="hv-source">{entry.sourceLabel}</span><span className="hv-authority">{entry.authority === "local_non_authoritative" ? "仅本机 · 非权威" : entry.authority === "orchestrator_rejection" ? "编排器拒绝 · 不生效" : "正式记录 · 权威"}</span></div>
      <time>{entry.time ?? "时间未记录 · —"}</time>
    </header>
    <h3>{entry.title}</h3><p className="hv-card-status">{entry.status}</p>
    {entry.relation && <p className="hv-relation" role="note"><strong>关联核对</strong>{entry.relation}</p>}
    <dl>{entry.fields.map((field) => <div key={field.label}><dt>{field.label}</dt><dd>{field.value}</dd></div>)}</dl>
    <details><summary>查看完整记录（原始字段）</summary><pre>{entry.raw}</pre></details>
  </article>;
}

function RejectionCard({ entry }: { readonly entry: RejectedEntry }) {
  const reason = entry.reason;
  return <article className="hv-card hv-card-rejected" data-testid="rejected-entry" data-key={entry.key}>
    <header className="hv-card-head"><div><span className="hv-source">编排器拒绝原件</span><span className="hv-authority">不生效 · 原因随命令保存</span></div><code>{entry.key}</code></header>
    <h3>被拒命令 · {entry.key}</h3>
    <p className="hv-card-status">{reason.state === "missing" ? "rejected (no reason)" : reason.state === "valid" ? `rejected · ${reason.code ?? "未给拒绝码"} · ${reason.message ?? "未给原因说明"}` : reason.detail ?? "拒绝原因格式损坏"}</p>
    {reason.state === "missing" && <p className="hv-relation">编排器保留了命令原件，但没有找到拒绝原因旁车（rejected (no reason)）；不能推断原因。</p>}
    {reason.state === "valid" && <dl><div><dt>拒绝码</dt><dd>{reason.code ?? "—"}</dd></div><div><dt>原因</dt><dd>{reason.message ?? "—"}</dd></div><div><dt>拒绝时间</dt><dd>{reason.at ?? "—"}</dd></div></dl>}
    {reason.state === "malformed" && reason.raw !== null && <div><p className="hv-relation">拒绝原因不可解析或字段不完整，以下按原始文件文本展示：</p><pre data-testid="rejection-raw-reason">{reason.raw}</pre></div>}
    {reason.state === "valid" && reason.raw !== null && <details><summary>查看拒绝原因原件</summary><pre>{reason.raw}</pre></details>}
    <p className="hv-relation"><strong>边界</strong>{entry.association}{entry.actionKey ? ` 幂等键 ${entry.actionKey}。` : " 未识别出幂等键。"}</p>
    {entry.commandError && <p className="hv-relation">{entry.commandError}</p>}
    {entry.commandRaw !== null && <details><summary>查看被拒命令原件</summary><pre>{entry.commandRaw}</pre></details>}
  </article>;
}

/** Read-only manual action history. No run files are written and no control command is submitted here. */
export default function HistoryView({ runId, store, dataPort: injectedData, receiptsPort: injectedReceipts }: Props) {
  const dataPort = useMemo<RunDataPort>(() => injectedData ?? new HttpRunDataPort({ baseUrl: "" }), [injectedData]);
  const receiptsPort = useMemo<ReceiptsPort>(() => injectedReceipts ?? new HttpReceiptsPort({ baseUrl: "" }), [injectedReceipts]);
  const snapshot = useRunStore(store, (value: RunSnapshot) => value);
  const [history, setHistory] = useState<ManualHistory | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const requestId = useRef(0);
  const events = snapshot.events.confirmed;
  const lastSeq = events.length > 0 ? events[events.length - 1].seq : 0;
  const ready = snapshot.runId === runId && snapshot.events.status !== "idle" && snapshot.events.status !== "loading";
  const eventKey = `${events.length}:${lastSeq}:${snapshot.events.resetCount}`;

  useEffect(() => {
    if (runId === null || runId === "" || !ready) return undefined;
    const controller = new AbortController();
    const current = ++requestId.current;
    setBusy(true);
    setLoadError(null);
    void loadHistorySnapshot(dataPort, receiptsPort, runId, store.getSnapshot().events.confirmed, controller.signal)
      .then((loaded) => { if (current === requestId.current) setHistory(materializeHistory(loaded)); })
      .catch((error: unknown) => {
        if (current === requestId.current && !controller.signal.aborted) setLoadError(error instanceof Error ? error.message : "读取人工操作历史失败");
      })
      .finally(() => { if (current === requestId.current) setBusy(false); });
    return () => controller.abort();
  }, [runId, dataPort, receiptsPort, store, eventKey, ready, reload]);

  const refresh = async (): Promise<void> => {
    setBusy(true); setNotice(null);
    try { await store.refresh(); } catch { /* The store exposes transport failure through its snapshot. */ }
    setReload((value) => value + 1);
  };
  const clearLocal = async (): Promise<void> => {
    if (runId === null || runId === "") return;
    if (!window.confirm("只清除这台电脑上的本机回执，不删除编排器正式记录、被拒原件或运行文件。继续吗？")) return;
    setBusy(true); setNotice(null);
    try {
      const cleared = await receiptsPort.clear(runId);
      setNotice(cleared.message);
      setReload((value) => value + 1);
    } catch (error) { setNotice(`清除本机回执失败：${error instanceof Error ? error.message : "未知错误"}`); setBusy(false); }
  };

  return <section className="hv-page" data-testid="history-view" aria-busy={busy}>
    <header className="hv-intro">
      <div><span className="iv-eyebrow">HUMAN HISTORY · 人工记录</span><h2>把“我提交过”与“正式发生了什么”分开核对</h2><p>本机回执、编排器拒绝原件、正式人工决定 / 接受记录与正式评价事件并列保留。只有正式记录能说明权威结果；旧自动结论与人工决定不会被最新状态覆盖。</p></div>
      <div className="hv-intro-actions"><button type="button" className="iv-secondary" onClick={() => void refresh()} disabled={busy} data-testid="history-refresh">{busy ? "读取中…" : "刷新历史"}</button><button type="button" className="iv-quiet" onClick={() => void clearLocal()} disabled={busy || history === null || history.local === null} data-testid="history-clear-receipts">清除本机回执</button></div>
    </header>
    {notice && <p className="hv-notice" role="status" data-testid="history-notice">{notice}</p>}
    {loadError && <p className="hv-error" role="alert">读取历史失败：{loadError}。可点击“刷新历史”重试；不会根据失败推断任何记录为空。</p>}
    {!ready && !loadError && <p className="hv-loading" role="status">正在等待权威事件与历史来源读取完成…</p>}
    {history !== null && <>
      {history.issues.length > 0 && <div className="hv-issues" role="status" data-testid="history-issues"><strong>部分来源有缺口（不会用空列表冒充无记录）</strong><ul>{history.issues.map((issue, index) => <li key={`${index}:${issue}`}>{issue}</li>)}</ul></div>}
      <section className="hv-section" data-testid="history-local" data-source="local">
        <header><div><span className="hv-number">01</span><h3>本机提交回执</h3><span className="hv-tag hv-tag-local">仅本机 · 非权威</span></div><p>记录本机提交尝试与网络失败；可能被限额淘汰，清除只影响本机，不修改正式档案。等待编排器确认的关联仍标记“待核对”。</p></header>
        {history.local.length === 0 ? <p className="hv-empty">{history.localReadable ? SOURCE_EMPTY.local : "本机回执文件损坏或不可读；不会把它误当作没有记录。可刷新重试，或清除损坏的本机文件（不影响正式记录）。"}</p> : <div className="hv-grid">{history.local.map((entry) => <HistoryEntryCard key={entry.id} entry={entry} scope="local" />)}</div>}
        {history.localDropped > 0 && <p className="hv-footnote">本机限额已淘汰 {history.localDropped} 条较早回执。</p>}
      </section>
      <section className="hv-section" data-testid="history-rejected" data-source="rejected">
        <header><div><span className="hv-number">02</span><h3>编排器拒绝原件</h3><span className="hv-tag hv-tag-rejected">只读 · 不生效</span></div><p>直接读取 <code>control/rejected</code> 中的命令原件与原因旁车；坏原因原样显示，缺失原因明确写出 <code>rejected (no reason)</code>。</p></header>
        {history.rejections.length === 0 ? <p className="hv-empty">{SOURCE_EMPTY.rejected}</p> : <div className="hv-grid">{history.rejections.map((entry) => <RejectionCard key={entry.key} entry={entry} />)}</div>}
      </section>
      <section className="hv-section" data-testid="history-formal" data-source="formal">
        <header><div><span className="hv-number">03</span><h3>正式记录</h3><span className="hv-tag hv-tag-formal">权威 · 编排器写入</span></div><p>自动评价结论、人工决定、接受记录与正式评价事件均来自只读档案；每份正式记录可展开原始字段核对。</p></header>
        {history.formal.length === 0 ? <p className="hv-empty">{SOURCE_EMPTY.formal}</p> : <div className="hv-grid">{history.formal.map((entry) => <HistoryEntryCard key={entry.id} entry={entry} scope="formal" />)}</div>}
      </section>
      <section className="hv-section hv-timeline" data-testid="history-timeline" data-source="timeline">
        <header><div><span className="hv-number">04</span><h3>按时间核对 · 保留历史轮次</h3><span className="hv-tag hv-tag-formal">正式优先 · 本机并列</span></div><p>本机回执带虚线标识，不替代正式记录；旧的自动结论、人工决定、接受记录与事件继续保留并确定先后。</p></header>
        {history.timeline.length === 0 ? <p className="hv-empty">尚无任何本机回执或正式记录。</p> : <div className="hv-timeline-list">{history.timeline.map((entry) => <HistoryEntryCard key={`timeline:${entry.id}`} entry={entry} scope="timeline" />)}</div>}
      </section>
    </>}
    <footer className="hv-footnote">读取边界：正式记录只来自公开的只读运行档案和已确认事件；不读取或展示 <code>control/done</code> 或内部状态文件。</footer>
  </section>;
}
