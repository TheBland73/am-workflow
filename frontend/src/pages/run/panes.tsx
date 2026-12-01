/**
 * 运行页右侧八个面板。原先都内联在 RunPage 里，抽出来后页面只剩数据订阅与装配。
 *
 * 这些面板都不持有状态：状态、订阅、mutation 全部留在 RunPage，
 * 通过 props 传进来，因此切 tab、SSE 重连、撤销这些语义与拆前完全一致。
 */
import type { ReactNode } from "react";
import type {
  ArtifactRecord,
  Gate,
  Node,
  NodeDetail,
  RunMetrics,
  RunReview,
  Snapshot,
  StreamEvent,
} from "../../api/types";
import { Btn, Dot, KV } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { MeetingPane } from "../../ui/mac/meeting-pane";
import { RunConfigPane } from "../../ui/mac/run-config-pane";
import { PlanCanvas } from "../../ui/mac/graph/plan-canvas";
import type { CanvasEdge, CanvasNode } from "../../ui/mac/graph/plan-canvas";
import { stageKeyOf, stageUid } from "../../ui/mac/graph/stage-view";
import { STATUS_LABEL, relTime, spanText, tokens } from "../../ui/mac/run-format";
import type { RunPane } from "./format";
import { ARTIFACT_LABELS, NODE_LABEL, SEV_LABEL, durationText, eventText, nodeTone, plainText } from "./format";

type Run = Snapshot["run"];
type Usage = Snapshot["usage"];
type Stats = { events: number; tool_calls: number };
type Cell = { phase: string; label: string; done: number; total: number; here: boolean; wait?: boolean };

export function NodesPane({
  nodes,
  held,
  snapshot,
  numbered,
  openNode,
}: {
  nodes: Node[];
  held: Set<string>;
  snapshot: Snapshot;
  numbered: (node: Node) => string;
  openNode: (node: Node) => void;
}) {
  return (
    <section className="mc-sec" data-pane="nodes">
      <div className="mc-sec-head">
        <span className="mc-sec-title">节点</span>
        <span className="mc-sec-note">点一行看尝试记录与消息</span>
      </div>
      <div className="mc-nodes">
        <div className="mc-node-cols">
          <span>#</span>
          <span>节点</span>
          <span>阶段</span>
          <span>状态</span>
          <span>用量</span>
          <span>用时</span>
        </div>
        {nodes.map((node) => {
          const tone = nodeTone(node.status);
          const tokenSum = node.attempt ? node.attempt.tokens_in + node.attempt.tokens_out : 0;
          const isHeld = held.has(node.node_key);
          return (
            <button
              key={node.id}
              type="button"
              className={`mc-node-row${tone === "bad" ? " is-bad" : ""}${tone === "run" ? " is-run" : ""}${tone === "wait" ? " is-wait" : ""}`}
              onClick={() => openNode(node)}
            >
              <span className="mc-node-code">{numbered(node)}</span>
              <span className="mc-node-name">
                {plainText(node.name)}
                {isHeld ? <span className="mc-node-mono"> · 已暂停</span> : null}
              </span>
              <span className="mc-node-mono">{snapshot.phase_names[node.phase] ?? node.phase}</span>
              <span className="mc-node-mono">
                <Dot tone={tone} />
                {" "}
                {NODE_LABEL[node.status] ?? node.status}
              </span>
              <span className="mc-node-mono">{tokenSum ? tokens(tokenSum) : "—"}</span>
              <span className="mc-node-mono">
                {node.attempt ? durationText(node.attempt.started_at, node.attempt.finished_at) : "—"}
              </span>
            </button>
          );
        })}
        {nodes.length === 0 ? (
          <p className="mc-muted" style={{ fontSize: 12, padding: "10px 0" }}>这个运行还没有生成节点。</p>
        ) : null}
      </div>
    </section>
  );
}

export function GraphPane({
  graphNodes,
  graphEdges,
  nodeDetail,
  nodes,
  setClosedPhases,
  openNode,
}: {
  graphNodes: CanvasNode[];
  graphEdges: CanvasEdge[];
  nodeDetail: NodeDetail | null;
  nodes: Node[];
  setClosedPhases: (update: (previous: string[]) => string[]) => void;
  openNode: (node: Node) => void;
}) {
  return (
    <section className="mc-sec" data-pane="graph">
      <div className="mc-sec-head">
        <span className="mc-sec-title">图谱</span>
        <span className="mc-sec-note">按阶段编排 · 点阶段展开左侧节点</span>
      </div>
      <div className="mc-run-graph">
        <PlanCanvas
          nodes={graphNodes}
          edges={graphEdges}
          selected={nodeDetail ? stageUid(nodeDetail.phase) : null}
          onSelect={(uid) => {
            if (!uid) return;
            const phase = stageKeyOf(uid);
            if (phase) {
              setClosedPhases((previous) =>
                previous.includes(phase)
                  ? previous.filter((item) => item !== phase)
                  : [...previous, phase],
              );
              return;
            }
            const hit = nodes.find((node) => node.node_key === uid);
            if (hit) openNode(hit);
          }}
          readonly
          wrap={4}
          emptyHint="这个运行还没有节点"
        />
      </div>
    </section>
  );
}

export function EventsPane({
  stats,
  events,
  recentEvents,
  setLogSheet,
}: {
  stats: Stats;
  events: StreamEvent[];
  recentEvents: StreamEvent[];
  setLogSheet: (open: boolean) => void;
}) {
  return (
    <section className="mc-sec" data-pane="events">
      <div className="mc-sec-head">
        <span className="mc-sec-title">事件</span>
        <span className="mc-sec-note">
          {stats.events} 事件 · {stats.tool_calls} 工具调用
          {events.length ? ` · 已收 ${events.length}` : ""}
          <button type="button" className="mc-link" onClick={() => setLogSheet(true)}>查看全部</button>
        </span>
      </div>
      <div className="mc-events">
        {recentEvents.slice(0, 8).map((event, index) => (
          <div
            key={`${event.seq ?? index}-${event.type}`}
            className={`mc-event${event.type.includes("fail") || event.type.includes("error") ? " is-error" : ""}`}
          >
            <time>{event.ts?.slice(11, 19) ?? "--:--:--"}</time>
            <span className="mc-event-type">{event.type}</span>
            <span className="mc-event-text">{eventText(event)}</span>
          </div>
        ))}
        {recentEvents.length === 0 ? (
          <p className="mc-muted" style={{ fontSize: 12, margin: 0 }}>
            还没有实时事件。运行推进时这里会滚动显示，点「查看全部」看完整流。
          </p>
        ) : null}
      </div>
    </section>
  );
}

export function ReviewPane({
  review,
  metrics,
  reworkUids,
  setReworkUids,
  reworkNote,
  setReworkNote,
  setReviewSheet,
  rework,
}: {
  review: RunReview;
  metrics: RunMetrics | undefined;
  reworkUids: string[];
  setReworkUids: (update: (previous: string[]) => string[]) => void;
  reworkNote: string;
  setReworkNote: (next: string) => void;
  setReviewSheet: (open: boolean) => void;
  rework: { mutate: () => void; isPending: boolean };
}) {
  return (
    <section className="mc-sec" data-pane="review">
      <div className="mc-sec-head">
        <span className="mc-sec-title">
          代码评审
          <span
            className="mc-review-verdict"
            style={{ color: review.verdict === "pass" ? "var(--mc-ok)" : "var(--mc-danger)" }}
          >
            {review.verdict === "pass" ? "PASS" : "BLOCK"}
          </span>
        </span>
        <span className="mc-sec-note">
          第 {review.round}/{review.max_rounds} 轮 · 阻塞 {review.blocking}
          {metrics?.review ? ` · 返工 ${metrics.review.rework_count} 次` : ""}
        </span>
      </div>
      <p className="mc-review-summary">{review.summary || "评审未给出摘要。"}</p>
      {review.issues.length ? (
        <ul className="mc-issues">
          {review.issues.map((issue, index) => {
            const uid = issue.task_uid || "";
            const checked = Boolean(uid) && reworkUids.includes(uid);
            return (
              <li key={`${uid}-${index}`} className={`mc-issue is-${issue.severity}`}>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={!review.can_rework || !uid}
                  onChange={(event) => {
                    if (!uid) return;
                    setReworkUids((previous) => (event.target.checked
                      ? (previous.includes(uid) ? previous : [...previous, uid])
                      : previous.filter((item) => item !== uid)));
                  }}
                  aria-label={`选择返工 ${uid || "全局问题"}`}
                />
                <span className="mc-issue-sev">{SEV_LABEL[issue.severity] ?? issue.severity}</span>
                <div className="mc-issue-body">
                  <b>{uid || "全局"}{issue.file ? ` · ${issue.file}` : ""}</b>
                  <p>{issue.message}</p>
                  {issue.suggestion ? <em>建议：{issue.suggestion}</em> : null}
                </div>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="mc-muted" style={{ fontSize: 12, margin: 0 }}>本轮没有发现问题。</p>
      )}
      <div className="mc-review-actions">
        {review.can_rework ? (
          <input
            className="mc-field"
            placeholder="给返工任务的补充说明（可选）"
            value={reworkNote}
            onChange={(event) => setReworkNote(event.target.value)}
          />
        ) : (
          <span className="mc-muted" style={{ fontSize: 11 }}>评审已归档，不可再回退</span>
        )}
        <Btn disabled={!review.body} onClick={() => setReviewSheet(true)}>查看报告</Btn>
        <Btn
          primary
          disabled={!review.can_rework || reworkUids.length === 0 || rework.isPending}
          onClick={() => rework.mutate()}
        >
          回退 {reworkUids.length} 个任务
        </Btn>
      </div>
      <div className="mc-review-metric">
        <span>问题 {metrics?.review?.issues ?? review.issues.length}</span>
        <span>阻塞 {metrics?.review?.severities?.blocker ?? 0}</span>
        <span>重要 {metrics?.review?.severities?.major ?? 0}</span>
        <span>建议 {metrics?.review?.severities?.minor ?? 0}</span>
        <span>均值 {metrics?.review ? Math.round(metrics.review.avg_review_ms / 1000) : 0}s</span>
      </div>
    </section>
  );
}

export function ArtifactsPane({
  activeArtifacts,
  pendingKinds,
  openArtifact,
}: {
  activeArtifacts: ArtifactRecord[];
  pendingKinds: string[];
  openArtifact: (item: ArtifactRecord) => void;
}) {
  return (
    <section className="mc-sec" data-pane="artifacts">
      <div className="mc-sec-head">
        <span className="mc-sec-title">工件</span>
        <span className="mc-sec-note">{activeArtifacts.length} 活跃 · 点开可改并保存为新版本</span>
      </div>
      <div className="mc-chain">
        {activeArtifacts.map((item) => (
          <button key={item.kind} type="button" className="mc-chain-item" onClick={() => openArtifact(item)}>
            {ARTIFACT_LABELS[item.kind] ?? item.kind} v{item.version}
          </button>
        ))}
        {pendingKinds.length > 0 ? (
          <span className="mc-chain-item is-pending">+{pendingKinds.length} 待生成</span>
        ) : null}
        {activeArtifacts.length === 0 ? (
          <span className="mc-muted" style={{ fontSize: 12 }}>还没有工件。运行读入想法后会按阶段写入。</span>
        ) : null}
      </div>
    </section>
  );
}

export function MeetingsPane({ runId }: { runId: string }) {
  return (
    <section className="mc-sec" data-pane="meetings">
      <div className="mc-sec-head">
        <span className="mc-sec-title">组会</span>
        <span className="mc-sec-note">discuss / review / confirm 的实例与议点账本</span>
      </div>
      <MeetingPane runId={runId} />
    </section>
  );
}

export function ConfigPane({ runId, snapshot }: { runId: string; snapshot: Snapshot }) {
  return (
    <section className="mc-sec" data-pane="config">
      <RunConfigPane runId={runId} templateKey={snapshot.workflow.key} />
    </section>
  );
}

export function OverviewPane({
  run,
  snapshot,
  doneCount,
  nodes,
  held,
  phaseCells,
  budgetShare,
  usage,
  metrics,
  stats,
}: {
  run: Run;
  snapshot: Snapshot;
  doneCount: number;
  nodes: Node[];
  held: Set<string>;
  phaseCells: Cell[];
  budgetShare: number;
  usage: Usage | undefined;
  metrics: RunMetrics | undefined;
  stats: Stats;
}) {
  return (
    <section className="mc-sec" data-pane="overview">
      <div className="mc-sec-head">
        <span className="mc-sec-title">概览</span>
        <span className="mc-sec-note">创建 {relTime(run.created_at)} · 完成 {run.finished_at ? relTime(run.finished_at) : "—"}</span>
      </div>
      <div className="mc-overview">
        <div className="mc-overview-col">
          <div className="mc-side-title">运行</div>
          <KV k="状态" v={STATUS_LABEL[run.status]} />
          <KV k="当前阶段" v={snapshot.phase_names[run.current_phase ?? ""] ?? "—"} />
          <KV k="进度" v={`${doneCount} / ${nodes.length}`} />
          <KV k="被暂停" v={`${held.size} 节点`} />
          <KV k="阶段" v={String(phaseCells.length)} />
          <KV k="节点" v={String(nodes.length)} />
        </div>

        <div className="mc-overview-col">
          <div className="mc-side-title">用量</div>
          <div className={`mc-meter${budgetShare > 0.9 ? " is-warn" : ""}`}>
            <i style={{ width: `${Math.min(100, budgetShare * 100)}%` }} />
          </div>
          <KV k="已用" v={usage ? `${tokens(usage.total)} · ${Math.round(budgetShare * 100)}%` : "—"} />
          <KV k="剩余" v={usage ? (usage.remaining > 0 ? tokens(usage.remaining) : "0") : "—"} />
          <KV k="输入" v={usage ? tokens(usage.tokens_in) : "—"} />
          <KV k="输出" v={usage ? tokens(usage.tokens_out) : "—"} />
        </div>

        <div className="mc-overview-col">
          <div className="mc-side-title">性能</div>
          <KV k="重试 / 尝试" v={metrics ? `${metrics.execution.retries} / ${metrics.execution.attempts}` : "—"} />
          <KV k="单节点 P95" v={metrics ? spanText(metrics.execution.p95_attempt_ms) : "—"} />
          <KV k="门等待" v={metrics ? spanText(metrics.gates.open_wait_ms) : "—"} />
          <KV k="事件" v={String(stats.events)} />
        </div>
      </div>
      {run.error ? <p className="mc-notice is-quiet">{run.error}</p> : null}
    </section>
  );
}

export const PANE_ORDER: RunPane[] = [
  "nodes",
  "graph",
  "events",
  "review",
  "artifacts",
  "meetings",
  "config",
  "overview",
];

export type { ReactNode, Gate };
