/**
 * 运行页的四个抽屉：节点详情、工件编辑、事件流、评审报告。
 *
 * 它们都是"条件渲染 + 调父层回调"的纯展示层：开关状态与数据都在 RunPage 里，
 * 因此这里不引入任何 useState / useQuery，抽出来不改变打开与关闭的时序。
 */
import type { Node, NodeDetail, RunReview, StreamEvent } from "../../api/types";
import { Btn, Divider } from "../../ui/mac/kit";
import { absTime, tokens } from "../../ui/mac/run-format";
import { ARTIFACT_LABELS, NODE_LABEL, eventText } from "./format";
import { Sheet } from "./sheet";

export function NodeDetailSheet(p: {
  nodeDetail: NodeDetail | null;
  nodeLoading: boolean;
  nodeBusy: string | null;
  nodeFeedback: string;
  setNodeDetail: (value: NodeDetail | null) => void;
  setNodeLoading: (value: boolean) => void;
  setNodeFeedback: (value: string) => void;
  actOnNode: (action: "retry" | "reset" | "skip" | "feedback") => Promise<void>;
  nodes: Node[];
  openNode: (node: Node) => void;
}) {
  const { nodeDetail, nodeLoading, nodeBusy, nodeFeedback, setNodeDetail, setNodeLoading, setNodeFeedback, actOnNode, nodes, openNode } = p;
  return (
    <>
      (
        <Sheet
          title={nodeDetail ? nodeDetail.name : "节点详情"}
          sub={nodeDetail ? `${nodeDetail.node_key} · ${nodeDetail.type} · ${NODE_LABEL[nodeDetail.status] ?? nodeDetail.status}` : "读取中…"}
          onClose={() => {
            setNodeDetail(null);
            setNodeLoading(false);
          }}
          wide
        >
          {nodeDetail ? (
            <div className="mc-sheet-body">
              {nodeDetail.can_retry || nodeDetail.can_reset || nodeDetail.can_skip || nodeDetail.can_feedback ? (
                <div className="mc-node-actions">
                  <div className="mc-node-actions-row">
                    {nodeDetail.can_retry ? (
                      <Btn
                        primary
                        disabled={Boolean(nodeBusy)}
                        onClick={() => actOnNode("retry")}
                      >
                        {nodeBusy === "retry" ? "重试中…" : "重试"}
                      </Btn>
                    ) : null}
                    {nodeDetail.can_reset ? (
                      <Btn disabled={Boolean(nodeBusy)} onClick={() => actOnNode("reset")}>
                        {nodeBusy === "reset" ? "重置中…" : "重置（含下游）"}
                      </Btn>
                    ) : null}
                    {nodeDetail.can_skip ? (
                      <Btn disabled={Boolean(nodeBusy)} onClick={() => actOnNode("skip")}>
                        {nodeBusy === "skip" ? "跳过中…" : "跳过"}
                      </Btn>
                    ) : null}
                    {nodeDetail.open_gate ? (
                      <span className="mc-node-actions-note">
                        挂起人工门 #{nodeDetail.open_gate.id}
                      </span>
                    ) : null}
                  </div>
                  {nodeDetail.can_feedback ? (
                    <div className="mc-node-actions-row">
                      <input
                        className="mc-node-feedback"
                        value={nodeFeedback}
                        onChange={(event) => setNodeFeedback(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" && !nodeBusy) actOnNode("feedback");
                        }}
                        placeholder="给这个节点注入一句反馈（追加到它的下一轮上下文）"
                        maxLength={2000}
                      />
                      <Btn
                        disabled={Boolean(nodeBusy) || !nodeFeedback.trim()}
                        onClick={() => actOnNode("feedback")}
                      >
                        {nodeBusy === "feedback" ? "注入中…" : "注入"}
                      </Btn>
                    </div>
                  ) : null}
                </div>
              ) : (
                <p className="mc-muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
                  这个节点当前没有可用动作（{NODE_LABEL[nodeDetail.status] ?? nodeDetail.status}）。
                </p>
              )}
              <div className="mc-review-metric" style={{ marginTop: 0, marginBottom: 12 }}>
                <span>相位 {nodeDetail.phase}</span>
                <span>尝试 {nodeDetail.attempts.length}/{nodeDetail.max_attempts}</span>
                <span>用量 {tokens(nodeDetail.attempts.reduce((sum, item) => sum + item.tokens_in + item.tokens_out, 0))}</span>
              </div>
              {nodeDetail.upstream.length || nodeDetail.downstream.length ? (
                <div className="mc-node-lineage">
                  {nodeDetail.upstream.length ? (
                    <div className="mc-node-lineage-row">
                      <span className="mc-node-lineage-tag">上游</span>
                      {nodeDetail.upstream.map((item) => (
                        <button
                          key={`up-${item.node_key}`}
                          type="button"
                          className="mc-link"
                          onClick={() => {
                            const target = nodes.find((node) => node.node_key === item.node_key);
                            if (target) openNode(target);
                          }}
                        >
                          {item.name}
                        </button>
                      ))}
                    </div>
                  ) : null}
                  {nodeDetail.downstream.length ? (
                    <div className="mc-node-lineage-row">
                      <span className="mc-node-lineage-tag">下游</span>
                      {nodeDetail.downstream.map((item) => (
                        <button
                          key={`down-${item.node_key}`}
                          type="button"
                          className="mc-link"
                          onClick={() => {
                            const target = nodes.find((node) => node.node_key === item.node_key);
                            if (target) openNode(target);
                          }}
                        >
                          {item.name}
                        </button>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
              <table className="mc-attempts">
                <thead>
                  <tr><th>#</th><th>状态</th><th>开始</th><th>结束</th><th>用量</th></tr>
                </thead>
                <tbody>
                  {nodeDetail.attempts.map((attempt) => (
                    <tr key={attempt.id}>
                      <td className="mono">{attempt.attempt_no}</td>
                      <td>{attempt.status}</td>
                      <td className="mono">{absTime(attempt.started_at)}</td>
                      <td className="mono">{absTime(attempt.finished_at)}</td>
                      <td className="mono">{(attempt.tokens_in + attempt.tokens_out).toLocaleString()}</td>
                    </tr>
                  ))}
                  {nodeDetail.attempts.length === 0 ? (
                    <tr><td colSpan={5} className="mc-muted">还没有尝试记录。</td></tr>
                  ) : null}
                </tbody>
              </table>
              {nodeDetail.attempts.some((item) => item.error) ? (
                <>
                  <Divider />
                  <p className="mc-plain">{nodeDetail.attempts.map((item) => item.error).filter(Boolean).join("\n\n")}</p>
                </>
              ) : null}
              <Divider />
              {nodeDetail.messages.slice(-8).map((item, index) => (
                <div key={index} className="mc-msg">
                  <b>{item.role}</b>
                  <pre>{item.content.slice(0, 1600)}</pre>
                </div>
              ))}
              {nodeDetail.messages.length === 0 ? (
                <p className="mc-muted" style={{ fontSize: 12 }}>没有留存消息。</p>
              ) : null}
            </div>
          ) : (
            <div className="mc-sheet-body">
              <div className="mc-skel" style={{ height: 14, marginBottom: 10 }} />
              <div className="mc-skel" style={{ height: 14, width: "70%" }} />
            </div>
          )}
        </Sheet>
      )
    </>
  );
}

export function ArtifactSheet(p: {
  artifact: { kind: string; body: string; original: string; version: number } | null;
  savingArtifact: boolean;
  saveArtifact: () => void;
  setArtifact: (value: { kind: string; body: string; original: string; version: number } | null) => void;
}) {
  const { artifact, savingArtifact, saveArtifact, setArtifact } = p;
  return (
    <>
      {artifact ? (
        <Sheet
          title={`${ARTIFACT_LABELS[artifact.kind] ?? artifact.kind} · ${artifact.kind}.md`}
          sub={`v${artifact.version} · 保存后写入 reviewed 版本，不覆盖历史`}
          onClose={() => setArtifact(null)}
          wide
          footer={(
            <>
              <Btn onClick={() => setArtifact(null)}>关闭</Btn>
              <Btn primary disabled={savingArtifact || artifact.body === artifact.original} onClick={saveArtifact}>
                {savingArtifact ? "保存中…" : "保存为新版本"}
              </Btn>
            </>
          )}
        >
          <div className="mc-sheet-body">
            <textarea
              className="mc-editor"
              value={artifact.body}
              onChange={(event) => setArtifact({ ...artifact, body: event.target.value })}
            />
          </div>
        </Sheet>
      ) : null}
    </>
  );
}

export function LogSheet(p: {
  events: StreamEvent[];
  setLogSheet: (open: boolean) => void;
}) {
  const { events, setLogSheet } = p;
  return (
    <>
      (
        <Sheet
          title="运行事件流"
          sub={`${events.length ? `本次打开已收 ${events.length} 条` : "还没有事件"} · 时间 类型 说明`}
          onClose={() => setLogSheet(false)}
          wide
        >
          <div className="mc-sheet-body">
            <div className="mc-events">
              {events.slice(-300).reverse().map((event, index) => (
                <div
                  key={`${event.seq ?? index}-${event.type}`}
                  className={`mc-event${event.type.includes("fail") || event.type.includes("error") ? " is-error" : ""}`}
                >
                  <time>{event.ts?.slice(11, 19) ?? "--:--:--"}</time>
                  <span className="mc-event-type">{event.type}</span>
                  <span className="mc-event-text">{eventText(event)}</span>
                </div>
              ))}
              {events.length === 0 ? <p className="mc-muted" style={{ fontSize: 12 }}>暂无事件。</p> : null}
            </div>
          </div>
        </Sheet>
      )
    </>
  );
}

export function ReviewSheet(p: {
  review: RunReview | undefined;
  setReviewSheet: (open: boolean) => void;
}) {
  const { review, setReviewSheet } = p;
  return (
    <>
      (
        <Sheet
          title="评审报告"
          sub={`第 ${review?.round ?? 0}/${review?.max_rounds ?? 0} 轮 · ${review?.reviewed_at ? absTime(review.reviewed_at) : "—"}`}
          onClose={() => setReviewSheet(false)}
          wide
        >
          <div className="mc-sheet-body">
            <p className="mc-plain">{review?.body || "报告内容为空。"}</p>
          </div>
        </Sheet>
      )
    </>
  );
}
