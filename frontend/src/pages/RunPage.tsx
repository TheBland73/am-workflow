import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { message } from "antd";
import { Navigate, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, subscribeRun } from "../api/client";
import type {
  ArtifactRecord, Gate, Node, NodeDetail, RunMetrics, RunReview, Snapshot, StreamEvent,
} from "../api/types";
import { useCrumbs } from "../ui/mac/crumbs";
import { Btn, Divider, Dot, IconButton, KV, PageHeader, Tabs } from "../ui/mac/kit";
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


import { Sheet } from "./run/sheet";
import { ArtifactSheet, LogSheet, NodeDetailSheet, ReviewSheet } from "./run/drawers";
import { SideRail } from "./run/side-rail";
import {
  ArtifactsPane,
  ConfigPane,
  EventsPane,
  GraphPane,
  MeetingsPane,
  NodesPane,
  OverviewPane,
  ReviewPane,
} from "./run/panes";
import {
  ARTIFACT_KINDS,
  NODE_LABEL,
  durationText,
  heldKeys,
  nodeTone,
  type RunPane,
} from "./run/format";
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
  // 组会列表页跳过来时带 ?pane=meetings，首次进页就停在会议面板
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

  /* 运行 → 计划的交接（ADR-0014）：任务分解已经发生过一次，交给编排器之后到画布上改图和提交。 */
  const handoff = useMutation({
    mutationFn: () => api.planFromRun(runId),
    onSuccess: (plan) => {
      const errors = plan.validation?.errors ?? [];
      if (errors.length) {
        messageApi.warning(`计划已生成，有 ${errors.length} 处校验未通过，到画布上改`);
      } else {
        messageApi.success("已交给编排器");
      }
      client.invalidateQueries({ queryKey: ["plans"] });
      navigate(`/plans/${plan.id}`);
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
      <>
        <PageHeader eyebrow={`运行 ${runId}`} title="读取运行…" sub="正在拉取快照" />
        <div className="mc-sec">
          {[0, 1, 2, 3, 4].map((row) => (
            <div key={row} className="mc-skel" style={{ height: 14, marginBottom: 10, width: `${92 - row * 9}%` }} />
          ))}
        </div>
      </>
    );
  }

  if (snapshotQuery.isError || !snapshot) {
    return (
      <>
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
      </>
    );
  }

  const { run, stats } = snapshot;

  // P3-3 前端收敛：编排产生的运行一律回到画布上看（运行界面＝编排界面的叠加层），
  // 原先的 `pages/RunRedirect.tsx` 折进这里 —— 少一个顶层页面，行为不变。
  // 只有没有 plan 的模板直跑才留在这个「检查器」面上。
  if (run.plan_id) {
    return <Navigate to={`/plans/${run.plan_id}?run=${run.id}`} replace />;
  }
  const activeArtifacts = snapshot.artifacts.filter((item) => item.status === "active");
  const pendingKinds = ARTIFACT_KINDS.filter(
    (kind) => !activeArtifacts.some((item) => item.kind === kind),
  );
  const stoppable = run.status === "running" || run.status === "waiting_human";
  // 任务分解已经发生过一次、还没生成过计划：这时才有「交给编排器」这个动作（ADR-0014）。
  const canHandoff = !linkedPlan && snapshot.tasks.length > 0;
  const recentEvents = events.slice(-40).reverse();

  return (
    <>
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
            {canHandoff ? (
              <Btn onClick={() => handoff.mutate()} disabled={handoff.isPending}>
                {handoff.isPending ? "正在生成计划…" : "交给编排器"}
              </Btn>
            ) : null}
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
        <SideRail
          openGate={openGate}
          snapshot={snapshot}
          held={held}
          doneCount={doneCount}
          nodes={nodes}
          phaseCells={phaseCells}
          closedPhases={closedPhases}
          setClosedPhases={setClosedPhases}
          numbered={numbered}
          openNode={openNode}
          onRefresh={() => client.invalidateQueries({ queryKey: ["snapshot", runId] })}
        />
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
              { value: "meetings", label: "组会" },
              { value: "config", label: "参数" },
              { value: "overview", label: "概览" },
            ]}
            value={pane}
            onChange={changePane}
          />
          <div className="mc-run-pane" data-active={pane}>
          <NodesPane
            nodes={nodes}
            held={held}
            snapshot={snapshot}
            numbered={numbered}
            openNode={openNode}
          />

          <GraphPane
            graphNodes={graphNodes}
            graphEdges={graphEdges}
            nodeDetail={nodeDetail}
            nodes={nodes}
            setClosedPhases={setClosedPhases}
            openNode={openNode}
          />

          <EventsPane stats={stats} events={events} recentEvents={recentEvents} setLogSheet={setLogSheet} />

          {review?.available ? (
            <ReviewPane
              review={review}
              metrics={metrics}
              reworkUids={reworkUids}
              setReworkUids={setReworkUids}
              reworkNote={reworkNote}
              setReworkNote={setReworkNote}
              setReviewSheet={setReviewSheet}
              rework={rework}
            />
          ) : null}

          <ArtifactsPane
            activeArtifacts={activeArtifacts}
            pendingKinds={pendingKinds}
            openArtifact={openArtifact}
          />

          <MeetingsPane runId={runId} />

          <ConfigPane runId={runId} snapshot={snapshot} />

          <OverviewPane
            run={run}
            snapshot={snapshot}
            doneCount={doneCount}
            nodes={nodes}
            held={held}
            phaseCells={phaseCells}
            budgetShare={budgetShare}
            usage={usage}
            metrics={metrics}
            stats={stats}
          />
          </div>
        </div>
      </div>

      <NodeDetailSheet
        nodeDetail={nodeDetail}
        nodeLoading={nodeLoading}
        nodeBusy={nodeBusy}
        nodeFeedback={nodeFeedback}
        setNodeDetail={setNodeDetail}
        setNodeLoading={setNodeLoading}
        setNodeFeedback={setNodeFeedback}
        actOnNode={actOnNode}
        nodes={nodes}
        openNode={openNode}
      />

      <ArtifactSheet
        artifact={artifact}
        savingArtifact={savingArtifact}
        saveArtifact={saveArtifact}
        setArtifact={setArtifact}
      />

      {logSheet ? <LogSheet events={events} setLogSheet={setLogSheet} /> : null}

      {reviewSheet ? <ReviewSheet review={review} setReviewSheet={setReviewSheet} /> : null}
    </>
  );
}

