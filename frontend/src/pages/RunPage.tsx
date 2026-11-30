import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { message } from "antd";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api, subscribeRun } from "../api/client";
import type {
  ArtifactRecord, Gate, Node, NodeDetail, RunMetrics, RunReview, Snapshot, StreamEvent,
} from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { useCrumbs } from "../ui/mac/crumbs";
import { Btn, Divider, Dot, IconButton, KV, PageHeader, Tabs } from "../ui/mac/kit";
import { CheckpointCard } from "../ui/mac/checkpoint-card";
import { MeetingPane } from "../ui/mac/meeting-pane";
import { RunConfigPane } from "../ui/mac/run-config-pane";
import { Icon } from "../ui/mac/icons";
import {
  STATUS_LABEL, absTime, ideaTitle, phaseLabel, relTime, spanText, statusTone, tokens,
} from "../ui/mac/run-format";
import { PlanCanvas, type CanvasEdge, type CanvasNode } from "../ui/mac/graph/plan-canvas";
import {
  stageEdges as buildStageEdges,
  stageKeyOf,
  stageNodes as buildStageNodes,
  stageUid,
  type MemberTone,
  type StageCell,
} from "../ui/mac/graph/stage-view";
import { clamp, readSize, writeSize, SplitHandle } from "../ui/mac/split";
import "../ui/mac/run.css";
import "../ui/mac/graph/plan-canvas.css";

type RunPane = "nodes" | "graph" | "events" | "review" | "artifacts" | "meetings" | "config" | "overview";

const ARTIFACT_LABELS: Record<string, string> = {
  // discussion 现在由讨论会议写（会议纪要），review 由评审会议写（评审与确认报告）
  idea: "想法", discussion: "会议纪要", proposal: "方案", review: "评审与确认报告",
  requirement: "需求", design: "设计", task: "任务", test: "测试", changelog: "交付日志",
};
const ARTIFACT_KINDS = Object.keys(ARTIFACT_LABELS);
const SEV_LABEL: Record<string, string> = { blocker: "阻塞", major: "重要", minor: "建议" };

const NODE_LABEL: Record<string, string> = {
  pending: "等待", ready: "就绪", running: "运行中", done: "完成",
  failed: "失败", skipped: "跳过", waiting_human: "等待人工",
};

function nodeTone(status: string): "idle" | "run" | "wait" | "ok" | "bad" | "stop" {
  if (status === "done") return "ok";
  if (status === "running") return "run";
  if (status === "waiting_human") return "wait";
  if (status === "failed") return "bad";
  if (status === "skipped") return "stop";
  return "idle";
}

/* 图谱按阶段（粗颗粒度）编排：uid 用前缀区分，避免和真实 node_key 撞名 */
function plainText(text: string) {
  return text
    .replace(/```[a-z]*\n?([\s\S]*?)```/gi, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/^\s*[-*]\s+/gm, "· ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function durationText(start: string | null | undefined, end: string | null | undefined) {
  if (!start) return "—";
  const from = new Date(start).getTime();
  const to = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(from) || Number.isNaN(to)) return "—";
  const sec = Math.max(0, Math.floor((to - from) / 1000));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分`;
  const hour = Math.floor(min / 60);
  if (hour < 24) return `${hour} 小时 ${min % 60} 分`;
  return `${Math.floor(hour / 24)} 天 ${hour % 24} 小时`;
}

function eventText(event: StreamEvent) {
  const payload = event.payload ?? {};
  const key = String(payload.node_key ?? "");
  switch (event.type) {
    case "run_created": return "运行已创建";
    case "run_finished": return "运行完成";
    case "run_error": return `运行失败：${String(payload.message ?? "")}`;
    case "run_recovered": return "进程恢复，重新排队";
    case "phase_entered": return `进入阶段 ${String(payload.phase ?? "")}`;
    case "node_started": return `${key} 开始`;
    case "node_finished": return `${key} 完成`;
    case "node_failed": return `${key} 失败：${String(payload.message ?? "")}`;
    case "node_retried": return `${key} 已重试`;
    case "node_retry_scheduled": return `${key} 将在 ${String(payload.delay_s ?? "")}s 后重试（第 ${String(payload.next_attempt ?? "")} 次）`;
    case "nodes_reset": return `重置 ${Array.isArray(payload.nodes) ? payload.nodes.length : 0} 个节点`;
    case "gate_requested": return `等待审批：${key}`;
    case "gate_decided": return `审批 ${String(payload.action ?? "")}：${key}`;
    case "artifact_written": return `写入工件 ${String(payload.kind ?? "")} v${String(payload.version ?? "")}`;
    case "task_created": return `新增任务 ${String(payload.task_uid ?? "")}`;
    case "task_updated": return `更新任务 ${String(payload.task_uid ?? "")}`;
    case "node_tool_call": return `${key} 调用 ${String(payload.name ?? "")}`;
    case "node_tool_result": return `${key} 工具返回${payload.is_error ? "（错误）" : ""}`;
    case "memory_written": return `写入记忆 ${String(payload.subject ?? "")}`;
    default: return event.type;
  }
}

/** 门禁节点被打开时，沿依赖链标出会被暂停的下游节点。 */
function heldKeys(nodes: Node[], gate: Gate | null) {
  const result = new Set<string>();
  const gateNode = nodes.find((node) => node.id === gate?.node_id);
  if (!gateNode) return result;
  const queue = nodes.filter((node) => node.deps.includes(gateNode.node_key));
  while (queue.length) {
    const node = queue.shift()!;
    if (result.has(node.node_key)) continue;
    if (node.status === "done" || node.status === "skipped") continue;
    result.add(node.node_key);
    for (const candidate of nodes) {
      if (candidate.deps.includes(node.node_key) && !result.has(candidate.node_key)) {
        queue.push(candidate);
      }
    }
  }
  return result;
}

export default function RunPage() {
  const params = useParams();
  const location = useLocation();
  // 这个页面由 App.tsx 直接按路径渲染，不在 <Route path="/runs/:runId"> 里，
  // 所以 useParams 拿不到值时从 pathname 兜底解析。
  const runId = params.runId ?? location.pathname.match(/^\/runs\/([^/]+)\/?$/)?.[1] ?? "";
  const navigate = useNavigate();
  const client = useQueryClient();
  const [messageApi, holder] = message.useMessage();

  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [logSheet, setLogSheet] = useState(false);
  const [nodeDetail, setNodeDetail] = useState<NodeDetail | null>(null);
  const [nodeLoading, setNodeLoading] = useState(false);
  const [nodeBusy, setNodeBusy] = useState<string | null>(null);
  const [nodeFeedback, setNodeFeedback] = useState("");
  const [artifact, setArtifact] = useState<{ kind: string; body: string; original: string; version: number } | null>(null);
  const [savingArtifact, setSavingArtifact] = useState(false);
  const [reviewSheet, setReviewSheet] = useState(false);
  const [reworkUids, setReworkUids] = useState<string[]>([]);
  const [reworkNote, setReworkNote] = useState("");
  // 会议总览页跳过来时带 ?pane=meetings，首次进页就停在会议面板
  const [pane, setPane] = useState<RunPane>(() => {
    const want = new URLSearchParams(window.location.search).get("pane");
    const panes: RunPane[] = ["nodes", "graph", "events", "review", "artifacts", "meetings", "config", "overview"];
    return panes.includes(want as RunPane) ? (want as RunPane) : "nodes";
  });
  const [closedPhases, setClosedPhases] = useState<string[]>([]);
  // 左栏宽度可拖，尺寸记在 localStorage
  const [leftW, setLeftW] = useState(() => readSize("am.run.leftW", 300));

  const stopped = (status?: string) => status === "finished" || status === "failed" || status === "stopped";

  /** 手动切 tab 时清掉 URL 上的 ?pane=，否则刷新又会跳回会议面板。 */
  function changePane(next: RunPane) {
    setPane(next);
    const url = new URL(window.location.href);
    if (url.searchParams.has("pane")) {
      url.searchParams.delete("pane");
      window.history.replaceState(null, "", url.toString());
    }
  }

  const snapshotQuery = useQuery({
    queryKey: ["snapshot", runId],
    queryFn: () => api.getRun(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) => (stopped(query.state.data?.run.status) ? false : 8000),
    retry: 1,
  });

  const metricsQuery = useQuery({
    queryKey: ["metrics", runId],
    queryFn: () => api.metrics(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) => (stopped(query.state.data?.status) ? false : 8000),
    retry: 1,
  });

  const reviewQuery = useQuery({
    queryKey: ["review", runId],
    queryFn: () => api.runReview(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) => (stopped(query.state.data?.run_status) ? false : 8000),
    retry: 1,
  });

  const review: RunReview | undefined = reviewQuery.data;
  const metrics: RunMetrics | undefined = metricsQuery.data;

  /* 面包屑：运行记录 / 运行 <id>（编排产生的 run 会走编排页的 ?run= 叠加层）。 */
  useCrumbs([{ label: `运行 ${runId}` }]);

  useEffect(() => {
    // 只在评审阻塞时预选要返工的任务；通过后清空，避免把正常评审误显示成待返工。
    setReworkUids(review?.verdict === "block" ? review?.targets ?? [] : []);
  }, [review?.reviewed_at, review?.targets, review?.verdict]);

  useEffect(() => {
    if (!runId) return;
    setEvents([]);
    const seen = new Set<number>();
    const unsubscribe = subscribeRun(runId, (event) => {
      if (event.seq != null) {
        if (seen.has(event.seq)) return;
        seen.add(event.seq);
      }
      setEvents((previous) => [...previous.slice(-399), event]);
      if (event.type !== "node_token") {
        client.invalidateQueries({ queryKey: ["snapshot", runId] });
        client.invalidateQueries({ queryKey: ["metrics", runId] });
        client.invalidateQueries({ queryKey: ["review", runId] });
      }
    }, 0);
    return unsubscribe;
  }, [client, runId]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setNodeDetail(null);
      setArtifact(null);
      setLogSheet(false);
      setReviewSheet(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const rework = useMutation({
    mutationFn: () => api.reworkReview(runId, reworkUids, reworkNote.trim() || undefined),
    onSuccess: () => {
      messageApi.success("已退回选中任务，评审将在验证通过后重跑");
      setReworkNote("");
      client.invalidateQueries({ queryKey: ["snapshot", runId] });
      client.invalidateQueries({ queryKey: ["metrics", runId] });
      client.invalidateQueries({ queryKey: ["review", runId] });
    },
    onError: (error: Error) => messageApi.error(error.message),
  });

  const snapshot: Snapshot | undefined = snapshotQuery.data;

  const phases = snapshot?.workflow.phases ?? [];
  const nodes = snapshot?.nodes ?? [];
  const openGate = snapshot?.gates.find((gate) => gate.status === "open") ?? null;
  const held = useMemo(() => heldKeys(nodes, openGate), [nodes, openGate]);
  const doneCount = nodes.filter((node) => node.status === "done" || node.status === "skipped").length;
  const usage = snapshot?.usage;
  const budgetShare = usage && usage.budget > 0 ? usage.total / usage.budget : 0;

  const phaseCells = useMemo(
    () => phases.map((phase) => {
      const list = nodes.filter((node) => node.phase === phase);
      const done = list.filter((node) => node.status === "done" || node.status === "skipped").length;
      return {
        phase,
        label: snapshot?.phase_names[phase] ?? phaseLabel(phase),
        done,
        total: list.length,
        here: snapshot?.run.current_phase === phase,
        wait: list.some((node) => node.status === "waiting_human"),
      };
    }),
    [nodes, phases, snapshot?.phase_names, snapshot?.run.current_phase],
  );

  const numbered = useMemo(() => {
    const plain = nodes.filter((node) => node.type !== "HUMAN_GATE");
    const gates = nodes.filter((node) => node.type === "HUMAN_GATE");
    return (node: Node) => (node.type === "HUMAN_GATE"
      ? `G${String(gates.findIndex((item) => item.id === node.id) + 1).padStart(2, "0")}`
      : String(plain.findIndex((item) => item.id === node.id) + 1).padStart(2, "0"));
  }, [nodes]);

  const openNode = async (node: Node) => {
    setNodeLoading(true);
    setNodeDetail(null);
    setNodeFeedback("");
    try {
      setNodeDetail(await api.getNode(node.id));
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setNodeLoading(false);
    }
  };

  /* 节点动作：重试 / 重置 / 跳过 / 注入反馈。
     后端用 expected_status 做幂等保护，这里直接把当前状态带过去，
     避免两个页签同时点导致的状态错位。 */
  async function actOnNode(kind: "retry" | "reset" | "skip" | "feedback") {
    if (!nodeDetail) return;
    const expected = { expected_status: nodeDetail.status };
    if (kind === "feedback" && !nodeFeedback.trim()) {
      messageApi.warning("先写下要注入给这个节点的反馈");
      return;
    }
    setNodeBusy(kind);
    try {
      const result = kind === "retry"
        ? await api.retryNode(nodeDetail.id, { reset_downstream: false, ...expected })
        : kind === "reset"
          ? await api.resetNode(nodeDetail.id, { reset_downstream: true, ...expected })
          : kind === "skip"
            ? await api.skipNode(nodeDetail.id, { reason: "运行页手动跳过", ...expected })
            : await api.injectFeedback(nodeDetail.id, nodeFeedback.trim());
      messageApi.success(
        kind === "retry"
          ? "已重新排队"
          : kind === "reset"
            ? `已重置${result.reset_nodes?.length ? `（连带 ${result.reset_nodes.length} 个下游节点）` : ""}`
            : kind === "skip"
              ? "已跳过"
              : "反馈已注入",
      );
      setNodeFeedback("");
      setNodeDetail(await api.getNode(nodeDetail.id));
      client.invalidateQueries({ queryKey: ["snapshot", runId] });
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setNodeBusy(null);
    }
  }

  // 这个运行是由哪份编排提交出来的：编排页与运行页互相可跳转
  const plansQuery = useQuery({ queryKey: ["plans", "linked"], queryFn: () => api.plans(), staleTime: 30_000 });
  const linkedPlan = plansQuery.data?.items.find((item) => item.run_id === runId) ?? null;

  /* 粗颗粒度编排：一个阶段一张卡（阶段内的节点在左侧「阶段」与「节点」页看）。
     聚合口径与编排页共用 stage-view。 */
  const stageCells = useMemo<StageCell[]>(
    () =>
      phaseCells.map((cell, index) => {
        const list = nodes.filter((node) => node.phase === cell.phase);
        return {
          key: cell.phase,
          index: index + 1,
          title: cell.label,
          subtitle: "阶段",
          tones: list.map<MemberTone>((node) => {
            const tone = nodeTone(node.status);
            return tone === "stop" ? "idle" : tone;
          }),
          done: cell.done,
          total: list.length,
          here: cell.here,
        };
      }),
    [nodes, phaseCells],
  );

  const graphNodes = useMemo<CanvasNode[]>(
    () => buildStageNodes(stageCells, { unit: "节点" }),
    [stageCells],
  );

  /* 阶段间依赖由成员节点的依赖推导：跨阶段才有边，同阶段内部折叠掉 */
  const graphEdges = useMemo<CanvasEdge[]>(
    () =>
      buildStageEdges(
        nodes.map((node) => ({ uid: node.node_key, stage: node.phase, deps: node.deps ?? [] })),
      ),
    [nodes],
  );

  const openArtifact = async (record: ArtifactRecord) => {
    try {
      const detail = await api.getArtifact(runId, record.kind);
      setArtifact({ kind: record.kind, body: detail.body, original: detail.body, version: record.version });
    } catch (error) {
      messageApi.error((error as Error).message);
    }
  };

  const saveArtifact = async () => {
    if (!artifact) return;
    setSavingArtifact(true);
    try {
      await api.patchArtifact(runId, artifact.kind, artifact.body, "reviewed");
      messageApi.success("已保存为新版本（reviewed）");
      setArtifact(null);
      client.invalidateQueries({ queryKey: ["snapshot", runId] });
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setSavingArtifact(false);
    }
  };

  const stopRun = async () => {
    try {
      await api.stopRun(runId);
      client.invalidateQueries({ queryKey: ["snapshot", runId] });
    } catch (error) {
      messageApi.error((error as Error).message);
    }
  };

  if (snapshotQuery.isLoading) {
    return (
      <Shell>
        <PageHeader eyebrow={`运行 ${runId}`} title="读取运行…" sub="正在拉取快照" />
        <div className="mc-sec">
          {[0, 1, 2, 3, 4].map((row) => (
            <div key={row} className="mc-skel" style={{ height: 14, marginBottom: 10, width: `${92 - row * 9}%` }} />
          ))}
        </div>
      </Shell>
    );
  }

  if (snapshotQuery.isError || !snapshot) {
    return (
      <Shell>
        {holder}
        <PageHeader
          eyebrow={runId.toUpperCase()}
          title="运行读取失败"
          sub={(snapshotQuery.error as Error)?.message ?? "后端没有返回这个运行"}
          right={<IconButton icon="back" label="返回列表" onClick={() => navigate("/runs")} />}
        />
        <div className="mc-sec">
          <p className="mc-muted" style={{ fontSize: 12 }}>
            检查后端是否在 8099 上运行；列表页仍在每 4 秒重试。
          </p>
          <Btn onClick={() => snapshotQuery.refetch()}>重试</Btn>
        </div>
      </Shell>
    );
  }

  const { run, stats } = snapshot;
  const activeArtifacts = snapshot.artifacts.filter((item) => item.status === "active");
  const pendingKinds = ARTIFACT_KINDS.filter(
    (kind) => !activeArtifacts.some((item) => item.kind === kind),
  );
  const stoppable = run.status === "running" || run.status === "waiting_human";
  const recentEvents = events.slice(-40).reverse();

  return (
    <Shell>
      {holder}
      <PageHeader
        eyebrow={run.id.toUpperCase()}
        title={ideaTitle(run.idea)}
        sub={(
          <span className="mc-run-facts">
            <span className="mc-run-status">
              <Dot tone={statusTone(run.status)} />
              {STATUS_LABEL[run.status]}
            </span>
            <span>阶段 <b>{snapshot.phase_names[run.current_phase ?? ""] ?? "—"}</b></span>
            <span>进度 <b>{doneCount}/{nodes.length}</b></span>
            <span>创建 <b>{absTime(run.created_at)}</b></span>
            <span>用时 <b>{durationText(run.created_at, run.finished_at)}</b></span>
            <span>预算 <b>{run.budget_tokens > 0 ? tokens(run.budget_tokens) : "已用尽"}</b></span>
          </span>
        )}
        right={(
          <>
            <IconButton icon="back" label="返回运行列表" onClick={() => navigate("/runs")} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                snapshotQuery.refetch();
                metricsQuery.refetch();
                reviewQuery.refetch();
              }}
            />
            {stoppable ? <Btn onClick={stopRun}>停止运行</Btn> : null}
            {linkedPlan ? (
              <Btn onClick={() => navigate(`/plans/${linkedPlan.id}`)}>打开编排</Btn>
            ) : null}
            <Btn primary onClick={() => navigate("/runs")}>
              <Icon name="plus" size={13} />
              新建运行
            </Btn>
          </>
        )}
      />

      <div className="mc-run-cols">
        <aside className="mc-run-left" style={{ width: leftW }}>
          {openGate?.kind ? (
            <CheckpointCard
              gate={openGate}
              onDone={() => client.invalidateQueries({ queryKey: ["snapshot", runId] })}
            />
          ) : (
            <GateCard
              snapshot={snapshot}
              gate={openGate}
              heldCount={held.size}
              onDecided={() => client.invalidateQueries({ queryKey: ["snapshot", runId] })}
            />
          )}

          <section className="mc-side-sec">
            <div className="mc-side-head">
              <span className="mc-side-title">进度</span>
              <span className="mc-mono">{Math.round((doneCount / Math.max(1, nodes.length)) * 100)}%</span>
            </div>
            <div className="mc-prog">
              <i style={{ width: `${Math.round((doneCount / Math.max(1, nodes.length)) * 100)}%` }} />
            </div>
            <p className="mc-side-note">
              {doneCount} / {nodes.length} 节点完成
              {held.size ? ` · ${held.size} 被暂停` : ""}
            </p>
          </section>

          <section className="mc-side-sec">
            <div className="mc-side-head">
              <span className="mc-side-title">阶段</span>
              <span className="mc-side-note">
                {phaseCells.filter((cell) => cell.total > 0 && cell.done === cell.total).length} / {phaseCells.length} 完成
              </span>
            </div>
            <div className="mc-phase-groups">
              {phaseCells.map((cell, index) => {
                const expanded = !closedPhases.includes(cell.phase);
                const list = nodes.filter((node) => node.phase === cell.phase);
                return (
                  <div className="mc-phase-group" key={cell.phase}>
                    <button
                      type="button"
                      className={`mc-phase-card${cell.here ? " is-here" : ""}`}
                      aria-expanded={expanded}
                      onClick={() => setClosedPhases((previous) => (previous.includes(cell.phase)
                        ? previous.filter((item) => item !== cell.phase)
                        : [...previous, cell.phase]))}
                    >
                      <Icon name={expanded ? "down" : "right"} size={10} className="mc-phase-caret" />
                      <span className="mc-phase-card-name">
                        {String(index + 1).padStart(2, "0")}
                        {" "}
                        {cell.label}
                      </span>
                      <span className={`mc-phase-count${cell.total > 0 && cell.done === cell.total ? " is-done" : ""}`}>
                        {cell.done}/{cell.total || "—"}
                      </span>
                    </button>
                    {expanded ? (
                      <div className="mc-phase-tasks">
                        {list.length === 0 ? (
                          <p className="mc-side-note">这个阶段还没有节点。</p>
                        ) : list.map((node) => (
                          <button
                            key={node.id}
                            type="button"
                            className="mc-phase-task"
                            onClick={() => openNode(node)}
                          >
                            <Dot tone={nodeTone(node.status)} />
                            <span className="mc-phase-task-code">{numbered(node)}</span>
                            <span className="mc-phase-task-name">{node.name}</span>
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </section>
        </aside>

        <SplitHandle
          orientation="v"
          label="调整节点栏宽度"
          onDelta={(delta) =>
            setLeftW((current) => {
              const next = clamp(current + delta, 220, 520);
              writeSize("am.run.leftW", next);
              return next;
            })
          }
        />

        <div className="mc-run-right">
          <Tabs
            items={[
              { value: "nodes", label: "节点", count: nodes.length },
              { value: "graph", label: "图谱" },
              { value: "events", label: "事件", count: events.length },
              { value: "review", label: "评审" },
              { value: "artifacts", label: "工件", count: activeArtifacts.length },
              { value: "meetings", label: "会议" },
              { value: "config", label: "参数" },
              { value: "overview", label: "概览" },
            ]}
            value={pane}
            onChange={changePane}
          />
          <div className="mc-run-pane" data-active={pane}>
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

          {review?.available ? (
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
          ) : null}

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

          <section className="mc-sec" data-pane="meetings">
            <div className="mc-sec-head">
              <span className="mc-sec-title">会议</span>
              <span className="mc-sec-note">discuss / review / confirm 的实例与议点账本</span>
            </div>
            <MeetingPane runId={runId} />
          </section>

          <section className="mc-sec" data-pane="config">
            <RunConfigPane runId={runId} templateKey={snapshot.workflow.key} />
          </section>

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
          </div>
        </div>
      </div>

      {nodeDetail || nodeLoading ? (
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
      ) : null}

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

      {logSheet ? (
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
      ) : null}

      {reviewSheet ? (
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
      ) : null}
    </Shell>
  );
}

function GateCard({
  snapshot, gate, heldCount, onDecided,
}: {
  snapshot: Snapshot;
  gate: Gate | null;
  heldCount: number;
  onDecided: () => void;
}) {
  const client = useQueryClient();
  const [messageApi, holder] = message.useMessage();
  const [feedback, setFeedback] = useState("");
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState("");
  const [original, setOriginal] = useState("");

  const node = snapshot.nodes.find((item) => item.id === gate?.node_id);
  const kind = String(gate?.artifact ?? node?.config?.artifact ?? "");
  const escalation = Boolean(node?.config?.escalation);
  const title = plainText(String(gate?.title ?? node?.config?.title ?? node?.name ?? "人工审批"));
  const description = String(gate?.description ?? node?.config?.description ?? "");

  useEffect(() => {
    setFeedback("");
    setTarget("");
    setEditing(false);
    if (!gate || !kind) {
      setBody("");
      setOriginal("");
      return;
    }
    api.getArtifact(snapshot.run.id, kind)
      .then((detail) => {
        setBody(detail.body);
        setOriginal(detail.body);
      })
      .catch(() => {
        setBody("");
        setOriginal("");
      });
  }, [gate?.id, kind, snapshot.run.id]);

  const artifact = snapshot.artifacts.find((item) => item.kind === kind && item.status === "active");
  const waited = gate?.created_at ? durationText(gate.created_at, null) : "—";

  const submit = async (action: "approve" | "reject") => {
    if (!gate) return;
    if (action === "reject" && (!feedback.trim() || !target)) {
      messageApi.warning("驳回需要填写意见并指定重做节点");
      return;
    }
    setBusy(true);
    try {
      await api.decideGate(gate.id, action, {
        feedback: feedback.trim() || undefined,
        target_node: action === "reject" ? target : undefined,
        decided_by: "user",
        artifact_kind: action === "approve" && body !== original && kind ? kind : undefined,
        artifact_body: action === "approve" && body !== original && kind ? body : undefined,
      });
      messageApi.success(action === "approve" ? "已通过" : "已驳回，相关节点将重做");
      onDecided();
      client.invalidateQueries({ queryKey: ["snapshot", snapshot.run.id] });
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!gate || !node) {
    const last = snapshot.gates[0];
    return (
      <section className="mc-side-sec">
        {holder}
        <div className="mc-side-title">当前门</div>
        <p className="mc-gate-desc">
          {last ? (
            <>
              最近一次：{last.node_key} ·{" "}
              {last.status === "approved" ? (
                <span className="mc-ok-mark">
                  <Icon name="checkCircle" size={13} />
                  已通过
                </span>
              ) : last.status === "rejected" ? (
                "已驳回"
              ) : (
                last.status
              )}
            </>
          ) : (
            "当前没有待审批的人工门。"
          )}
          <br />
          运行走到人工门时，裁决卡会出现在这里。
        </p>
      </section>
    );
  }

  const gateNo = snapshot.nodes.filter((item) => item.type === "HUMAN_GATE").findIndex((item) => item.id === node.id) + 1;

  return (
    <section className="mc-side-sec">
      {holder}
      <div className="mc-side-title mc-gate-title">
        <span className="mc-gate-name">{title}</span>
        <span className="mc-eyebrow">门禁 {String(gateNo).padStart(2, "0")}</span>
      </div>

      {escalation ? (
        <p className="mc-notice">
          {String(node.config.feedback ?? "该节点自动重试已达上限，已升级为人工决策。")}
        </p>
      ) : null}
      {description ? <p className="mc-gate-desc">{plainText(description)}</p> : null}

      <div className="mc-gate-art">
        <span>{kind ? `${kind}.md` : "无关联工件"}</span>
        <b>{artifact ? `v${artifact.version}` : "—"}</b>
      </div>
      {kind ? (
        <button type="button" className="mc-link" onClick={() => setEditing(true)}>
          {body !== original ? "已改工件 · 继续编辑" : "编辑工件"}
        </button>
      ) : null}

      <div className="mc-gate-form" style={{ marginTop: 10 }}>
        <textarea
          className="mc-field mc-field-area"
          rows={3}
          placeholder="裁决意见：驳回时必须填写"
          value={feedback}
          onChange={(event) => setFeedback(event.target.value)}
        />
        <select
          className="mc-select"
          value={target}
          onChange={(event) => setTarget(event.target.value)}
          aria-label="驳回后重做的节点"
        >
          <option value="">驳回后重做节点（驳回必选）</option>
          {snapshot.nodes
            .filter((item) => item.id !== gate.node_id)
            .map((item) => (
              <option key={item.id} value={item.node_key}>{item.name}（{item.node_key}）</option>
            ))}
        </select>
        <div className="mc-gate-actions">
          <Btn primary disabled={busy} onClick={() => submit("approve")}>通过</Btn>
          <Btn
            type="button"
            disabled={busy || !feedback.trim() || !target}
            onClick={() => submit("reject")}
          >
            驳回
          </Btn>
        </div>
      </div>

      <p className="mc-gate-desc" style={{ marginTop: 10, marginBottom: 0, fontSize: 11 }}>
        已等待 {waited} · 下游 {heldCount} 个节点暂停
      </p>

      {editing ? (
        <Sheet
          title={`编辑 ${kind}.md`}
          sub="通过时作为新版本写入，并标记 approved"
          onClose={() => setEditing(false)}
          wide
          footer={<Btn primary onClick={() => setEditing(false)}>完成编辑</Btn>}
        >
          <div className="mc-sheet-body">
            <textarea
              className="mc-editor"
              value={body}
              onChange={(event) => setBody(event.target.value)}
            />
          </div>
        </Sheet>
      ) : null}
    </section>
  );
}

function Sheet({
  title, sub, onClose, children, footer, wide,
}: {
  title: string;
  sub?: string;
  onClose: () => void;
  children: React.ReactNode;
  footer?: React.ReactNode;
  wide?: boolean;
}) {
  return (
    <div className="mc-scrim" onMouseDown={onClose}>
      <div
        className="mc-sheet"
        style={wide ? { width: 760 } : undefined}
        onMouseDown={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{title}</div>
            {sub ? <div className="mc-sheet-sub">{sub}</div> : null}
          </div>
          <button type="button" className="mc-iconbtn" onClick={onClose} aria-label="关闭">
            <Icon name="close" />
          </button>
        </div>
        <div className="mc-sheet-body-wrap">{children}</div>
        {footer ? <div className="mc-sheet-foot">{footer}</div> : null}
      </div>
    </div>
  );
}
