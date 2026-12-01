import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../../api/client";
import type { Node } from "../../api/types";
import type { Tone } from "./run-format";
import { Btn, Chip, Dot, IconButton } from "./kit";
import { Icon } from "./icons";

/**
 * 节点运行检视：原来独立运行页左栏那一套（裁决 / 重试 / 跳过 / 产出 / 错误）
 * 收进编排画布右侧的一个抽屉里，点节点就开，运行结果不再需要另开界面。
 *
 * 数据现拉 `GET /nodes/{id}`：一次就带回尝试记录、用量、开放门禁与可用动作。
 */

export interface RunNodeInspectorProps {
  runId: string;
  node: Node;
  /** 门禁的标题/说明来自运行快照里的 Gate 行，节点详情里只有门 id。 */
  gateHint?: string | null;
  onClose: () => void;
  onNotice?: (tone: "ok" | "bad", text: string) => void;
}

const STATUS_LABEL: Record<string, string> = {
  pending: "待跑",
  running: "运行中",
  waiting_human: "等待裁决",
  done: "已完成",
  failed: "失败",
  skipped: "已跳过",
  stopped: "已停止",
};

const STATUS_TONE: Record<string, Tone> = {
  running: "run",
  waiting_human: "wait",
  failed: "bad",
  stopped: "stop",
  done: "ok",
  skipped: "idle",
  pending: "idle",
};

function attemptMs(started: string | null, finished: string | null): number {
  if (!started || !finished) return 0;
  const ms = new Date(finished).getTime() - new Date(started).getTime();
  return Number.isFinite(ms) && ms > 0 ? ms : 0;
}

function msText(ms: number): string {
  if (!ms) return "—";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)} 分 ${Math.round((ms % 60_000) / 1000)} 秒`;
}

function tokensText(n: number): string {
  if (!n) return "0";
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}k` : String(n);
}

function Field({ k, v }: { k: string; v: string }) {
  return (
    <div className="mc-ni-field">
      <span className="mc-ni-key">{k}</span>
      <b className="mc-ni-val">{v}</b>
    </div>
  );
}

export function RunNodeInspector({ runId, node, gateHint, onClose, onNotice }: RunNodeInspectorProps) {
  const client = useQueryClient();
  const [rejectOpen, setRejectOpen] = useState(false);
  const [feedback, setFeedback] = useState("");

  const detail = useQuery({
    queryKey: ["node-detail", node.id],
    queryFn: () => api.getNode(node.id, { messages: 0, events: 0 }),
    refetchInterval: node.status === "running" ? 2000 : false,
  });

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  function toast(tone: "ok" | "bad", text: string) {
    onNotice?.(tone, text);
  }

  function reload() {
    void client.invalidateQueries({ queryKey: ["node-detail", node.id] });
    void client.invalidateQueries({ queryKey: ["plan-overlay-run", runId] });
  }

  const decide = useMutation({
    mutationFn: (action: "approve" | "reject") => {
      const gate = detail.data?.open_gate;
      if (!gate) throw new Error("这个节点现在没有待裁决的门");
      return api.decideGate(gate.id, action, {
        feedback: action === "reject" ? feedback.trim() : undefined,
        decided_by: "user",
      });
    },
    onSuccess: (_data, action) => {
      reload();
      setRejectOpen(false);
      setFeedback("");
      toast("ok", action === "approve" ? "已通过" : "已驳回，节点会带反馈重跑");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const retry = useMutation({
    mutationFn: () => api.retryNode(node.id, { expected_status: detail.data?.status }),
    onSuccess: () => {
      reload();
      toast("ok", "已排入重试");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const skip = useMutation({
    mutationFn: () => api.skipNode(node.id, { expected_status: detail.data?.status }),
    onSuccess: () => {
      reload();
      toast("ok", "已跳过");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const attempts = detail.data?.attempts ?? [];
  const last = attempts[attempts.length - 1] ?? null;
  const gate = detail.data?.open_gate ?? null;
  const busy = decide.isPending || retry.isPending || skip.isPending;
  const status = detail.data?.status ?? node.status;
  const tone = STATUS_TONE[status] ?? "idle";
  const label = STATUS_LABEL[status] ?? status;
  const model = (node.assignee as { model?: string } | null | undefined)?.model;

  return (
    <div className="mc-ni-scrim" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <aside className="mc-ni" role="dialog" aria-modal="true" aria-label={node.name}>
        <header className="mc-ni-head">
          <div className="mc-ni-head-main">
            <b className="mc-ni-title">{node.name}</b>
            <span className="mc-ni-sub">
              {node.node_key} · {node.phase}
            </span>
          </div>
          <IconButton icon="close" label="关闭（Esc）" onClick={onClose} />
        </header>

        <div className="mc-ni-body">
          <div className="mc-ni-status">
            <Dot tone={tone} />
            <b className="mc-ni-stat">{label}</b>
            <span className="mc-ni-note">
              尝试 {attempts.length}
              {detail.data ? ` / ${detail.data.max_attempts}` : ""}
            </span>
            {node.wave != null ? <Chip tone="on">波次 {node.wave}</Chip> : null}
          </div>

          {detail.isError ? <p className="mc-ni-err">{(detail.error as Error).message}</p> : null}

          <section className="mc-ni-sec">
            <span className="mc-ni-sec-label">用量</span>
            <div className="mc-ni-fields">
              <Field k="输入" v={tokensText(last?.tokens_in ?? 0)} />
              <Field k="输出" v={tokensText(last?.tokens_out ?? 0)} />
              <Field k="耗时" v={msText(attemptMs(last?.started_at ?? null, last?.finished_at ?? null))} />
              <Field k="模型" v={model || "默认"} />
            </div>
          </section>

          {last?.error && last.status === "failed" ? (
            <section className="mc-ni-sec">
              <span className="mc-ni-sec-label">错误</span>
              <pre className="mc-ni-pre">{last.error}</pre>
            </section>
          ) : null}

          {gate ? (
            <section className="mc-ni-sec">
              <span className="mc-ni-sec-label">待裁决</span>
              <p className="mc-ni-gate-text">{gateHint || "运行在这里等你确认"}</p>
              {rejectOpen ? (
                <textarea
                  className="mc-ni-input"
                  rows={3}
                  value={feedback}
                  placeholder="写清哪里不对，节点会带着这段反馈重跑"
                  onChange={(event) => setFeedback(event.target.value)}
                />
              ) : null}
              <div className="mc-ni-acts">
                <Btn primary disabled={busy} onClick={() => decide.mutate("approve")}>
                  <Icon name="check" size={12} />通过
                </Btn>
                {rejectOpen ? (
                  <>
                    <Btn disabled={busy || !feedback.trim()} onClick={() => decide.mutate("reject")}>
                      确认驳回
                    </Btn>
                    <Btn
                      onClick={() => {
                        setRejectOpen(false);
                        setFeedback("");
                      }}
                    >
                      取消
                    </Btn>
                  </>
                ) : (
                  <Btn disabled={busy} onClick={() => setRejectOpen(true)}>
                    驳回
                  </Btn>
                )}
              </div>
            </section>
          ) : null}

          {detail.data?.artifact_kinds?.length ? (
            <section className="mc-ni-sec">
              <span className="mc-ni-sec-label">产出</span>
              <div className="mc-ni-chips">
                {detail.data.artifact_kinds.map((kind) => (
                  <Chip key={kind} tone="ok">
                    {kind}
                  </Chip>
                ))}
              </div>
            </section>
          ) : null}

          <section className="mc-ni-sec">
            <span className="mc-ni-sec-label">动作</span>
            <div className="mc-ni-acts">
              <Btn disabled={busy || !detail.data?.can_retry} onClick={() => retry.mutate()}>
                <Icon name="refresh" size={12} />重试
              </Btn>
              <Btn disabled={busy || !detail.data?.can_skip} onClick={() => skip.mutate()}>
                跳过
              </Btn>
            </div>
            {detail.data && !detail.data.can_retry && !detail.data.can_skip ? (
              <p className="mc-ni-note">当前状态下没有可用的节点动作。</p>
            ) : null}
          </section>
        </div>
      </aside>
    </div>
  );
}
