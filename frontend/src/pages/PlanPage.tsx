/** 计划页：只负责「取数 → 装配 → 事件接线」。
 *
 *  三层分工（Q-03 之后）：
 *  - 数据层 `./plan/use-plan-data.ts`：15 个查询与第一层派生（plan / tasks / snapshot /
 *    版本回看 / 运行叠加 / 节点与边 / 团队）。它们只读页面开关，不持有 state。
 *  - 画布层 `./plan/use-plan-graph.ts`：阶段列 → 节点卡 → 边 → 布局，以及「只有画布才关心」
 *    的几个开关（折叠 / 全屏 / 分栏 / 图例过滤 / 展开的节点）。
 *  - 正文 `./plan/plan-body.tsx`：左栏 + 视图条 + 四个 tab + 底部活动区 + 团队面板。
 *
 *  本文件保留的是「页面唯一的那份东西」：`selectedUid` / `draft` / `sheet` / `note` /
 *  `undoStack` 的单实例、三个 early state、页头页脚与抽屉层的装配，以及 fade 之外的
 *  两个 effect（选中兜底、noteTimer 清理）。工单红线：这些 state 不允许下沉。
 */

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { Shell } from "../ui/mac/Shell";
import { RunNodeInspector } from "../ui/mac/run-node-inspector";
import { type PlanTab } from "./plan/columns";
import {
  budgetValid, errorMessage, pendingGateHint, runNodeCount,
} from "./plan/derive";
import { MissingPlanId, PlanFailed, PlanLoading } from "./plan/early";
import { PlanPageHeader } from "./plan/header";
import { PlanRunBars } from "./plan/run-bars";
import { PlanSheets } from "./plan/sheets";
import { PlanFoot, planStatusLine } from "./plan/foot";
import type { Note } from "./plan/note";
import { useUndo } from "./plan/use-undo";
import { PlanKeys, invalidate } from "./plan/query-keys";
import { usePlanData } from "./plan/use-plan-data";
import { usePlanGraph } from "./plan/use-plan-graph";
import { usePlanHandlers } from "./plan/use-plan-handlers";
import { usePlanMutations } from "./plan/use-plan-mutations";
import { usePlanRefresh } from "./plan/use-plan-queries";
import { usePlanStream } from "./plan/use-plan-stream";
import { type SheetKind } from "./plan/sheet";
import { type Draft } from "./plan/version";
/* 正文排在抽屉层之后引入：PlanTeamPanel 带来的 team.css 要落在节点选择器 / 角色面板之后，
   而 sheets 正是那两个面板的引入者。CSS 产物按模块首次求值顺序拼接，换位置就会改哈希。 */
import { PlanBody } from "./plan/plan-body";
/* 页面样式放在最后引入：CSS 产物按模块首次求值顺序拼接，本页的 plan.css /
   plan-canvas.css 原本就在 RolePanel / NodeTypePicker / 团队面板之后，
   顺序保持原位才能让 index-*.css 逐字节不变（构建出的哈希已对账）。 */
import "../ui/mac/plan.css";
import "../ui/mac/graph/plan-canvas.css";

/* ------------------------------------------------------------------ */
/* page                                                                */
/* ------------------------------------------------------------------ */

export default function PlanPage() {
  const params = useParams<{ planId?: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const planId = params.planId
    ?? location.pathname.match(/^\/plans\/([^/]+)\/?$/)?.[1]
    ?? "";
  /* 编排运行一体化：运行是编排的叠加层。?run=<runId> 时画布按运行状态染色。 */
  const overlayRunId = new URLSearchParams(location.search).get("run") ?? "";

  /* ---------- 页面 state（唯一实例，不许下沉） ---------- */

  const [selectedUid, setSelectedUid] = useState<string | null>(null);
  /* 运行态点开的那张卡：检视抽屉跟着它走，跟结构编辑的选中态分开存 */
  const [inspectUid, setInspectUid] = useState<string | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [sheet, setSheet] = useState<SheetKind>("none");
  const [restoreTarget, setRestoreTarget] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [, setDepPick] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [commitMode, setCommitMode] = useState<"save" | "run">("save");
  const [commitBudget, setCommitBudget] = useState(400_000);
  const [commitReview, setCommitReview] = useState(true);
  const [commitAccept, setCommitAccept] = useState(true);

  /* 版本回看：非空时画布切到该版本的任务快照（只读），null 表示跟随最新。 */
  const [viewing, setViewing] = useState<number | null>(null);

  /* 任务内容版本：verUid 非空时浮层打开，verPick 是浮层里选中的那一版。 */
  const [verUid, setVerUid] = useState<string | null>(null);
  const [verPick, setVerPick] = useState<number | null>(null);
  /* 节点模型分配：assignUid 是后端 node_uid（不带 "node:" 前缀）。
     面板从 session 入口打开，默认 null（不定位）；面板内点行才回填它高亮画布。 */
  const [assignUid, setAssignUid] = useState<string | null>(null);
  const [teamPanelOpen, setTeamPanelOpen] = useState(false);
  /* 视图 tab：本页持有，因为 data 层的 node-types 查询按它开关。 */
  const [tab, setTab] = useState<PlanTab>("graph");

  const noteTimer = useRef<number | null>(null);

  /* ---------- 数据层 / 画布层 / 生成流 ---------- */

  const data = usePlanData({
    planId,
    overlayRunId,
    viewing,
    verUid,
    verPick,
    setVerPick,
    sheet,
    tab,
  });
  const {
    planQuery, detail, plan, tasks, snapshot, empty, errors,
    snapViewQuery, snapshotsQuery, taskVersionsQuery, taskVersionQuery,
    verCurrent, verItems, past, readOnly, runNodeOf, overlayRun, nodeTypesQuery,
    nodeQuery, planNodes, planEdges, taskFingerprint,
  } = data;

  const graph = usePlanGraph({ planId, overlayRunId, viewing, data, selectedUid });
  const { selected, selectedNodeUid, selectedNode, layout, layoutRef } = graph;
  const stream = usePlanStream({ planId, setNote });

  /* ---------- 状态派生（只有本页 JSX 直接读的这几个） ---------- */

  const runRunning = overlayRun?.status === "running";
  const runPaused = overlayRun?.status === "paused";
  const locked = plan?.status === "archived" || readOnly || runRunning;
  const generating = plan?.status === "generating" || plan?.status === "validating";
  const canCommit =
    (plan?.status === "valid" || plan?.status === "editing" || plan?.status === "committed") &&
    !readOnly && !runRunning;

  /* ---------- feedback ---------- */

  const notify = (tone: "ok" | "bad", text: string) => {
    setNote({ tone, text });
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    noteTimer.current = window.setTimeout(() => setNote(null), 6000);
  };

  /* ---------- 撤销栈 ---------- */

  /* 图改动的撤销栈：只回滚「边 / 节点属性 / 依赖」这三类可重放操作，栈上限 20 条。
     删节点不进栈：uid 由后端重建，撤销会得到一个同名不同 id 的新节点，
     看着像撤销实际把引用全断了，不如不做（画布和面板都写明了这一点）。
     栈、重入守卫、undoRef 与 Ctrl/⌘+Z 绑定都在 useUndo 里；
     entry.run 仍由本页构造（api 调用不下沉），撤销成功后的提示 / 失效 / 刷新也由本页注入。 */
  const undo = useUndo({
    disabled: readOnly,
    onApplied: (entry) => {
      notify("ok", `已撤销：${entry.label}`);
      invalidate(client, PlanKeys.edges(planId), PlanKeys.nodes(planId));
      refreshAll();
      scheduleValidate();
    },
    onEmpty: () => notify("bad", "没有可撤销的图改动"),
    onError: (error) => notify("bad", `撤销失败：${error.message}`),
  });
  const pushUndo = undo.record;

  /* ---------- 刷新链 ---------- */

  /* 全量失效 / 防抖校验 / 画布连线三件事共用一条链，一起在 use-plan-refresh：
     连 `validateTimer` 的清理也跟着搬过去，父层那个卸载 effect 不必再管它。
     getConnectEdge 传 getter 而不是 mutation 实例——usePlanMutations 反过来要本
     hook 的 refreshAll / scheduleValidate，直接互指会在创建顺序上成环；连线是
     事件回调，取值时 mutation 早已就绪，行为与直接引用一致。 */
  const { refreshAll, scheduleValidate, connectNodes } = usePlanRefresh({
    planId,
    readOnly,
    graphEdges: graph.graphEdges,
    notify,
    getConnectEdge: () => connectEdge,
  });

  /* ---------- mutations ---------- */

  /* 11 个写操作（暂停/继续、布局、连线、换类型、生成/编译/取消/归档/回滚/提交）都在这个 hook 里：
     提示文案与失效顺序集中在那一边维护，页面只把 state setter 和刷新回调递进去。
     注意调用点必须在 notify 之后——onSuccess 闭包要引用它。 */
  const actions = usePlanMutations({
    planId,
    notify,
    refreshAll,
    scheduleValidate,
    resetGenText: stream.resetGenText,
    setSelectedUid,
    setSheet,
    setRestoreTarget,
    overlayRunId,
    refetchOverlay: () => void data.overlayQuery.refetch(),
    nodeTypes: nodeTypesQuery.data?.items ?? [],
    commitBudget,
    commitReview,
    commitAccept,
  });
  const { generate, compileGraph, connectEdge, cancel, archive, restore, commit, saveLayout } = actions;

  /* ---------- handlers ---------- */

  /* 页面级事件编排（画布 / 抽屉 / 选中 / 任务编辑）都在这个 hook 里：
     它只收当前 render 的派生值、setter 和父层回调，不持有 state / ref，
     也不订阅任何东西；notify / refreshAll / scheduleValidate 仍由这里注入，
     提示条文案不搬家，失效词汇（PlanKeys / invalidate）由两侧子 hook 自己 import。 */
  const handlers = usePlanHandlers({
    planId,
    plan: plan ?? null,
    tasks,
    selected,
    draft,
    sheet,
    locked,
    readOnly,
    overlayRunId,
    layout,
    layoutRef,
    planEdges,
    planNodes,
    taskFingerprint,
    client,
    notify,
    refreshAll,
    scheduleValidate,
    pushUndo,
    saveLayout: (positions) => saveLayout.mutate(positions),
    refetchNodes: () => nodeQuery.refetch(),
    setSelectedUid,
    setInspectUid,
    setSheet,
    setDraft,
    setConfirmDelete,
    setDepPick,
    setVerUid,
    setVerPick,
    setAssignUid,
    setTeamPanelOpen,
    setOpenNodes: graph.setOpenNodes,
    setRailW: graph.setRailW,
    setLowerH: graph.setLowerH,
    setClosedPhases: graph.setClosedPhases,
    setStageSel: graph.setStageSel,
    setHiddenKinds: graph.setHiddenKinds,
    setCommitBudget,
    setCommitMode,
    setLayoutDraft: graph.setLayoutDraft,
    setBusy,
  });
  const {
    validateNow, openTaskSheet, openCommit, openPanel,
  } = handlers;

  /* ---------- effects ---------- */

  /* 首选任务：没有任何选中时落到第一条，右栏不会一开始就空着。 */
  useEffect(() => {
    if (!selectedUid && tasks.length > 0) setSelectedUid(tasks[0].task_uid);
  }, [selectedUid, tasks]);

  useEffect(() => () => {
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    /* 校验防抖的 timer 归 use-plan-refresh 自己清（见 pages/plan/use-plan-queries.ts）。 */
  }, []);

  /* ---------- early states ---------- */

  /* 没 planId：直接给退出按钮，不渲染页面骨架（原来整页 clone 一份大箭头函数） */
  if (!planId) {
    return <MissingPlanId onBack={() => navigate("/plans")} />;
  }

  /* 首屏：只有一个加载态，不画空壳骨架，避免 15 个 query 各自闪一次 */
  if (planQuery.isPending || (!detail && planQuery.isFetching)) {
    return <PlanLoading onRetry={() => void planQuery.refetch()} />;
  }

  /* 加载失败或数据缺一块：ERROR + 重试 / 返回，不再往下渲染 */
  if (planQuery.isError || !plan || !detail) {
    return (
      <PlanFailed
        planId={planId}
        message={planQuery.error instanceof Error ? planQuery.error.message : "计划加载失败"}
        onRetry={() => void planQuery.refetch()}
        onBack={() => navigate("/plans")}
      />
    );
  }

  /* ---------- status bar copy ---------- */

  const statusLine = planStatusLine({
    generating,
    empty,
    hasSnapshot: Boolean(snapshot),
    validationOk: snapshot?.validation.ok ?? false,
    errorCount: errors.length,
    status: plan.status,
    hasRun: Boolean(plan.run_id),
  });
  const runNodes = runNodeCount(tasks.length, commitReview, commitAccept);
  /* 运行态检视：只认运行态那一次点击，和结构编辑的选中态互不干扰。 */
  const inspectNode = inspectUid ? runNodeOf.get(inspectUid) : undefined;
  const inspectGateHint = inspectNode ? pendingGateHint(data.overlayQuery.data?.gates, inspectNode) : null;

  return (
    <Shell>
      {/* 头部：标题 / 状态胶囊 / 版本切换 / 主按钮组 */}
      <PlanPageHeader
        plan={plan}
        planId={planId}
        snapshots={snapshotsQuery.data?.items ?? []}
        snapshotVersion={snapshot?.version ?? 0}
        viewing={viewing}
        onViewing={setViewing}
        onBack={() => navigate("/plans")}
        onRefresh={() => void planQuery.refetch()}
        onOpenSource={() => setSheet("source")}
        onEditTask={openTaskSheet}
        locked={locked}
        hasSelection={Boolean(selected)}
        onValidate={() => void validateNow()}
        validating={busy === "validate"}
        empty={empty}
        onOpenTeam={openPanel}
        generating={generating}
        onCancel={() => cancel.mutate()}
        cancelling={cancel.isPending}
        onGenerate={() => generate.mutate()}
        generatingBusy={generate.isPending}
        taskCount={tasks.length}
        onOpenRun={() => navigate(`/plans/${planId}?run=${plan.run_id}`)}
        canCommit={canCommit}
        onCommit={openCommit}
        onArchive={() => archive.mutate()}
        archiving={archive.isPending}
      />

      <PlanRunBars
        readOnly={readOnly}
        viewing={viewing}
        snapLoading={snapViewQuery.isLoading}
        past={past}
        snapshotVersion={snapshot?.version ?? 0}
        onExitView={() => setViewing(null)}
        overlayRunId={overlayRunId}
        overlayRun={overlayRun}
        overlayError={data.overlayQuery.isError}
        runRunning={runRunning}
        runPaused={runPaused}
        runBusy={actions.pauseRun.isPending || actions.resumeRun.isPending}
        onTogglePause={() => (runPaused ? actions.resumeRun.mutate() : actions.pauseRun.mutate())}
        onExitRun={() => navigate(`/plans/${planId}`, { replace: true })}
      />

      <PlanBody
        planId={planId}
        data={data}
        graph={graph}
        stream={stream}
        actions={actions}
        handlers={handlers}
        connectNodes={connectNodes}
        overlayRunId={overlayRunId}
        undo={undo}
        ui={{
          tab,
          onTab: setTab,
          locked,
          selectedUid,
          restoreTarget,
          onRestoreTarget: setRestoreTarget,
          teamPanelOpen,
          assignUid,
          onAssignUid: setAssignUid,
          onSelectUid: setSelectedUid,
          onCloseTeam: handlers.closeAssign,
          notify,
        }}
      />

      <PlanFoot
        status={plan.status}
        statusLine={statusLine}
        note={note}
        selectedUid={selectedUid}
      />

      {/* ---------- 抽屉层：源文件 / 提交 / 版本 / 运行检视 / 节点 / 任务 ---------- */}
      <PlanSheets
        sheet={sheet}
        planId={planId}
        plan={plan}
        tasks={tasks}
        snapshotVersion={snapshot?.version ?? 0}
        selected={selected}
        selectedNodeUid={selectedNodeUid}
        selectedNode={selectedNode}
        draft={draft}
        busy={busy}
        locked={locked}
        confirmDelete={confirmDelete}
        verUid={verUid}
        verPick={verPick}
        verCurrent={verCurrent}
        verItems={verItems}
        versionListLoading={taskVersionsQuery.isPending}
        versionListError={errorMessage(taskVersionsQuery.error)}
        versionDetailLoading={taskVersionQuery.isPending}
        versionDetailError={errorMessage(taskVersionQuery.error)}
        versionDetail={taskVersionQuery.data}
        nodeTypes={nodeTypesQuery.data?.items ?? []}
        nodeTypesLoading={nodeTypesQuery.isLoading}
        nodeTypesError={errorMessage(nodeTypesQuery.error)}
        switching={actions.switchNodeType.isPending}
        commitMode={commitMode}
        commitBudget={commitBudget}
        commitReview={commitReview}
        commitAccept={commitAccept}
        commitRunNodes={runNodes}
        commitValidBudget={budgetValid(commitBudget)}
        commitPending={commit.isPending}
        commitError={commit.isError ? (commit.error instanceof Error ? commit.error.message : "提交失败") : null}
        onClose={() => setSheet("none")}
        onDraft={setDraft}
        onConfirmDelete={() => setConfirmDelete(true)}
        onDelete={() => void handlers.deleteTask()}
        onSave={() => void handlers.saveTask()}
        onCloseTask={() => {
          setSheet("none");
          setDraft(null);
          setConfirmDelete(false);
        }}
        onSwitchType={(typeKey) => {
          if (selectedNodeUid) actions.switchNodeType.mutate({ nodeUid: selectedNodeUid, typeKey });
        }}
        onCommitMode={setCommitMode}
        onCommitBudget={setCommitBudget}
        onCommitReview={setCommitReview}
        onCommitAccept={setCommitAccept}
        onCommitSubmit={() => commit.mutate(commitMode)}
        onVerPick={setVerPick}
        onCloseVersions={handlers.closeTaskVersions}
        overlay={
          overlayRun && overlayRunId && inspectNode ? (
            <RunNodeInspector
              runId={overlayRunId}
              node={inspectNode}
              gateHint={inspectGateHint}
              onClose={() => setInspectUid(null)}
              onNotice={notify}
            />
          ) : null
        }
      />
    </Shell>
  );
}
