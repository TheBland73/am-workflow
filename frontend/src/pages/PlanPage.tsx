import {
  useCallback, useEffect, useMemo, useRef, useState,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api, subscribePlan } from "../api/client";
import type { PlanEdgeKind, PlanSnapshot, PlanTaskVersion } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { useCrumbs } from "../ui/mac/crumbs";
import { Empty } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { type Tone } from "../ui/mac/run-format";
import { type CanvasEdge, type CanvasNode, type Point } from "../ui/mac/graph/plan-canvas";
import { stageNodes as buildStageNodes } from "../ui/mac/graph/stage-view";
import { RunNodeInspector } from "../ui/mac/run-node-inspector";
import { readSize } from "../ui/mac/split";
import { type ColumnTask, type PlanTab, buildColumns } from "./plan/columns";
import {
  budgetValid, buildCanvasEdges, buildCanvasNodes, buildColumnOfTask, buildGraphEdges,
  buildNodeCards, buildNodeEdges, buildNodeOfTask, buildRoleNames, buildRunBadges, buildRunNodeOf,
  buildStageCells, buildStageLinks, errorMessage, errorUidSet, filterNodeLayout, graphFamiliesOf,
  mergeLayout, pendingGateHint, progressOf, runNodeCount, runToneMap, runToneMapper,
  snapshotErrors, sortNodeCards, taskFingerprintOf, toneMapper, versionLabels,
} from "./plan/derive";
import { type SheetKind } from "./plan/sheet";
import { type Draft } from "./plan/version";
import type { Note } from "./plan/note";
import { MissingPlanId, PlanFailed, PlanLoading } from "./plan/early";
import { PlanPageHeader } from "./plan/header";
import { PlanRunBars } from "./plan/run-bars";
import { PlanRail } from "./plan/rail";
import { PlanViewBar } from "./plan/view-bar";
import { TasksTab } from "./plan/tasks-tab";
import { FlowTab } from "./plan/flow-tab";
import { GraphTab } from "./plan/graph-tab";
import { PlanDock } from "./plan/plan-dock";
import { PlanSheets } from "./plan/sheets";
import { PlanFoot, planStatusLine } from "./plan/foot";
import { useUndo } from "./plan/use-undo";
import { useTeamAssign } from "./plan/use-team-assign";
import { usePlanMutations } from "./plan/use-plan-mutations";
import { usePlanHandlers } from "./plan/use-plan-handlers";
import { PlanKeys, invalidate } from "./plan/query-keys";
import { usePlanRefresh } from "./plan/use-plan-queries";
/* 团队面板排在 plan/* 之后引入：它带来的 team.css 要落在节点选择器/角色面板之后。 */
import { PlanTeamPanel } from "../ui/mac/team/plan-team-panel";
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

  /* ---------- 缓存键 / 失效 ---------- */

  /* 键表与 invalidate 都在 ./plan/query-keys.ts：mutation / handlers 两个子 hook
     直接 import 同一份词汇表，页面不再把它当 props 往下递。 */

  const [selectedUid, setSelectedUid] = useState<string | null>(null);
  /* 运行态点开的那张卡：检视抽屉跟着它走，跟结构编辑的选中态分开存 */
  const [inspectUid, setInspectUid] = useState<string | null>(null);
  const [genText, setGenText] = useState("");
  const [note, setNote] = useState<Note | null>(null);
  const [sheet, setSheet] = useState<SheetKind>("none");
  const [focusSection, setFocusSection] = useState<string | null>(null);
  const [restoreTarget, setRestoreTarget] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [, setDepPick] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [showAllActivity, setShowAllActivity] = useState(false);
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
  /* 团队条的选项浮层：开合只影响这一行，关掉即还原，不参与页面上其他浮层的状态。 */

  const noteTimer = useRef<number | null>(null);
  const streamRef = useRef<HTMLPreElement | null>(null);
  /* 生成流正文先攒在 ref，再按帧并进 state：每个 token 直接 setState 都要把
     已经收到的全文重拼一遍，长度线性增长时总拷贝量是平方级的，长篇输出会把
     主线程拖住。缓冲区不截断，只合并提交次数，字数因此能一直长下去。 */
  const genBufRef = useRef("");
  const genFlushRef = useRef<number | null>(null);

  /* ---------- queries ---------- */

  const planQuery = useQuery({
    queryKey: ["plan", planId],
    queryFn: () => api.getPlan(planId),
    enabled: Boolean(planId),
    retry: 1,
    refetchInterval: (query) => {
      const status = query.state.data?.plan.status;
      return status === "generating" || status === "validating" ? 2000 : false;
    },
  });

  const detail = planQuery.data;
  const plan = detail?.plan;
  /* 面包屑：编排 / <计划名或 ID> / 运行 <runId>，运行态是叠加层，所以用运行段收尾。 */
  useCrumbs([
    { label: plan?.product_name?.trim() || planId, to: `/plans/${planId}` },
    ...(overlayRunId ? [{ label: `运行 ${overlayRunId}` }] : []),
  ]);
  const tasks = useMemo(() => detail?.tasks ?? [], [detail]);
  const snapshot = detail?.snapshot ?? null;

  /* 历史版本只读回看：拿该版 tasks_json，画布据此重画，不碰任何规划数据。
     定义必须早于依赖它的派生值（past/viewTasks），否则 TS2448。 */
  const snapViewQuery = useQuery({
    queryKey: ["plan-snapshot-view", planId, viewing ?? 0],
    queryFn: () => api.planSnapshot(planId, viewing as number),
    enabled: Boolean(planId) && viewing != null,
    staleTime: 60_000,
  });
  const snapshotsQuery = useQuery({
    queryKey: ["plan-snapshots", planId],
    queryFn: () => api.planSnapshots(planId),
    enabled: Boolean(planId),
  });

  /* 任务版本历史：浮层打开才取，关掉即释放；列表和正文分两个 key，
     翻列表不会连锁重取正文（正文只认选中那一版）。 */
  const taskVersionsQuery = useQuery({
    queryKey: ["task-versions", planId, verUid ?? ""],
    queryFn: () => api.taskVersions(planId, verUid as string),
    enabled: Boolean(planId) && verUid != null,
  });
  const taskVersionQuery = useQuery({
    queryKey: ["task-version", planId, verUid ?? "", verPick ?? 0],
    queryFn: () => api.taskVersion(planId, verUid as string, verPick as number),
    enabled: Boolean(planId) && verUid != null && verPick != null,
  });
  /* 浮层里的「当前版」用它对比：任务可能刚被别处改过，用最新一次查询结果 */
  const verCurrent = useMemo(
    () => tasks.find((task) => task.task_uid === verUid) ?? null,
    [tasks, verUid],
  );
  const verItems: PlanTaskVersion[] = useMemo(
    () => taskVersionsQuery.data?.items ?? [],
    [taskVersionsQuery.data],
  );

  /* 历史被清空、或选中的版本已不存在时退回最新一版，避免右侧空一片 */
  useEffect(() => {
    if (verUid == null) return;
    if (verItems.length === 0) return;
    if (verPick != null && verItems.some((item) => item.version === verPick)) return;
    const fallback = verItems.find((item) => item.version === verCurrent?.version) ?? verItems[0];
    setVerPick(fallback.version);
  }, [verUid, verPick, verItems, verCurrent?.version]);

  /* 画布数据源：默认是当前编辑内容；viewing 非空时换成那一版快照里的任务。 */
  const past = viewing != null ? snapViewQuery.data ?? null : null;
  const viewSnapshot: PlanSnapshot | null = past ?? snapshot;
  const viewTasks: ColumnTask[] = past ? past.tasks : tasks;
  const readOnly = viewing != null;
  const errors = useMemo(() => snapshotErrors(viewSnapshot), [viewSnapshot]);
  const errorUids = useMemo(() => errorUidSet(errors), [errors]);
  const criticalPath = useMemo(() => viewSnapshot?.critical_path ?? [], [viewSnapshot]);

  /* 任务集合的内容指纹：标题或依赖变了也要重取，不能只看「数量 + 版本」，
     否则会出现 tab 写着 19 个任务、画布却还画着旧的 18 张卡。 */
  const taskFingerprint = useMemo(() => taskFingerprintOf(tasks), [tasks]);

  const phasesQuery = useQuery({
    queryKey: ["plan-phases", planId, snapshot?.version ?? 0, taskFingerprint],
    queryFn: () => api.planPhases(planId),
    enabled: Boolean(planId) && tasks.length > 0 && viewing == null,
  });

  const activityQuery = useQuery({
    queryKey: ["plan-activity", planId, snapshot?.version ?? 0],
    queryFn: () => api.planActivity(planId, 60),
    enabled: Boolean(planId),
  });

  /* 运行叠加层：同一个对象、同一张画布，运行态只是多一层染色与一条状态带。
     结构编辑在运行态下不禁用（禁改属于下一迭代），但卡片颜色一律以运行状态为准。 */
  const overlayQuery = useQuery({
    queryKey: ["plan-overlay-run", overlayRunId],
    queryFn: () => api.getRun(overlayRunId),
    enabled: Boolean(overlayRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.run.status;
      return status && ["created", "queued", "running", "waiting_human"].includes(status)
        ? 3000
        : false;
    },
  });
  const overlayRun = overlayQuery.data?.run ?? null;

  /* ---------- derived ---------- */

  /* 历史版本回看按「锁定」处理：编辑、生成、校验、提交一律不可用。 */
  /* 运行态是唯一的硬锁：run 正在跑就不许改图，暂停或没在跑都能改（后端同口径 409 plan_running）。 */
  const runRunning = overlayRun?.status === "running";
  const runPaused = overlayRun?.status === "paused";
  const locked = plan?.status === "archived" || readOnly || runRunning;
  const snapshotOk = viewSnapshot?.is_valid === true;
  const generating = plan?.status === "generating" || plan?.status === "validating";
  const canCommit =
    (plan?.status === "valid" || plan?.status === "editing" || plan?.status === "committed") &&
    !readOnly && !runRunning;
  const empty = tasks.length === 0;

  const toneOf = toneMapper(errorUids, snapshotOk);

  /* 运行叠加层：task_uid → 运行态 tone。dev_<uid> 节点的 config.task_uid 是唯一桥。
     同一个对象、同一张画布 —— 运行只是换了一套染色，不改结构。 */
  const runTone = useMemo(() => runToneMap(overlayQuery.data?.nodes), [overlayQuery.data]);

  const toneWithRun = runToneMapper(runTone, errorUids, snapshotOk);

  const readonlyTone = useCallback((): Tone => (viewSnapshot?.is_valid ? "ok" : "idle"), [
    viewSnapshot?.is_valid,
  ]);

  const graphColumns = useMemo(
    () => buildColumns(
      viewing == null ? phasesQuery.data?.phases : undefined,
      viewTasks,
      viewSnapshot,
      /* 历史版本只读：沿用「快照校验通过即视为全部落地」的口径，
         所以通过的历史版仍显示 100%，未通过的显示未完成 —— 这是那一版的真实结论。 */
      readOnly ? readonlyTone : overlayRunId ? toneWithRun : toneOf,
    ),
    // toneWithRun / toneOf only depend on runTone / errorUids / snapshotOk / readOnly.
    [phasesQuery.data, viewTasks, viewSnapshot, readOnly, errorUids, snapshotOk, runTone, overlayRunId, readonlyTone],
  );

  const selected = useMemo(
    () => tasks.find((task) => task.task_uid === selectedUid) ?? null,
    [tasks, selectedUid],
  );

  /* 画布上的节点卡 uid 形如 node:<node_uid>；从同一个 selectedUid 里解析，
     这样节点和任务共用一套选中态，不会出现两份互相打架的选择。 */
  const selectedNodeUid = selectedUid?.startsWith("node:") ? selectedUid.slice("node:".length) : null;

  /* 任务行 / 左栏卡上的版本号。历史回看是另一份只读快照，没有「当前版本」可谈，
     所以 readOnly 时留空，避免把今天的 v7 印在昨天的快照上。 */
  const versionOf = useMemo(() => versionLabels(tasks, readOnly), [tasks, readOnly]);

  /* ---------- 画布：节点 / 依赖 / 布局 ---------- */

  const [layoutDraft, setLayoutDraft] = useState<Record<string, Point>>({});
  // 左栏阶段折叠：默认全展开
  const [closedPhases, setClosedPhases] = useState<string[]>([]);
  /* 「工作流监视」里被点中的阶段卡（uid = stage:<columnKey>） */
  const [stageSel, setStageSel] = useState<string | null>(null);
  const [tab, setTab] = useState<PlanTab>("graph");
  // 可拖分栏：左栏宽度 / 底部活动区高度（高度 0 表示跟随内容）
  const [railW, setRailW] = useState(() => readSize("am.plan.railW", 288));
  const [lowerH, setLowerH] = useState(() => readSize("am.plan.lowerH", 0));
  /* 编排图表全屏：只把画布容器抬成 fixed 覆盖层，组件实例不重挂，
     视图（平移/缩放）与进行中的拖拽都不会丢。 */
  const [canvasFull, setCanvasFull] = useState(false);
  useEffect(() => {
    if (!canvasFull) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCanvasFull(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [canvasFull]);

  useEffect(() => {
    setLayoutDraft({});
  }, [planId]);

  // 服务端保存的坐标优先；拖动中的草稿覆盖在上面。
  // 布局算法换过（阶段容器 + 网格铺卡），旧坐标会把阶段块拉得互相错位，
  // 所以只认带当前版本标记的布局，其余当没有自定义布局处理。
  const layout = useMemo(() => mergeLayout(plan?.layout, layoutDraft), [plan?.layout, layoutDraft]);
  /* 撤销一次拖动要拿「按下前」的坐标：layout 是派生值，用 ref 存最新快照，
     这样撤销时不会把之后别的节点的移动一起抹掉。 */
  const layoutRef = useRef(layout);
  layoutRef.current = layout;

  const canvasNodes = useMemo<CanvasNode[]>(
    () => buildCanvasNodes(graphColumns, overlayRunId),
    [graphColumns, overlayRunId],
  );

  const canvasEdges = useMemo<CanvasEdge[]>(
    () => buildCanvasEdges(viewTasks, criticalPath),
    [viewTasks, criticalPath],
  );

  const columnTasks = useMemo(() => graphColumns.flatMap((column) => column.tasks), [graphColumns]);
  /* 节点层：计划 → 节点 → 任务 → 任务版本。
     画布一列一个阶段，列里放该阶段的节点卡；节点由后端 plan_nodes 提供
     （按章节自动建、也可手建），任务通过 node_uid 挂上去。 */
  const nodeQuery = useQuery({
    queryKey: ["plan-nodes", planId, taskFingerprint],
    queryFn: () => api.planNodes(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planNodes = nodeQuery.data?.items ?? [];

  /* 运行节点 ↔ 计划节点对位表：dev 节点自带 config.node_uid（提交时写进 config），
     其余按类型对位（QA 门 ↔ verify、交叉判定 ↔ review、验收门 ↔ gate_accept）。
     对不上的节点没有结果行 —— 编排行只画它真的跑过的东西。 */
  const runNodeOf = useMemo(
    () => buildRunNodeOf(overlayQuery.data?.nodes, planNodes),
    [overlayQuery.data, planNodes],
  );

  const runBadges = useMemo(
    () => buildRunBadges(runNodeOf, overlayQuery.data?.artifacts ?? []),
    [runNodeOf, overlayQuery.data],
  );

  /* 编译后的计划图：边自带 kind（flow / parallel / join / rework / reject / approve），
     端点用 node_uid 指代，加 `node:` 前缀才是画布 uid。 */
  const edgeQuery = useQuery({
    queryKey: ["plan-edges", planId],
    queryFn: () => api.planEdges(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planEdges = edgeQuery.data?.items ?? [];
  /* 图例过滤只是「看图的视角」，纯前端状态，不落后端 */
  const [hiddenKinds, setHiddenKinds] = useState<PlanEdgeKind[]>([]);

  /* 节点类型注册表：节点抽屉要它，画布的就地编辑也要它——只按抽屉开关，
     用户双击节点时下拉会是空的，所以图视图常开。 */
  const nodeTypesQuery = useQuery({
    queryKey: ["node-types", "enabled"],
    queryFn: () => api.nodeTypes(),
    enabled: Boolean(planId) && (sheet === "node" || (!readOnly && tab === "graph")),
    staleTime: 5 * 60_000,
  });

  /* 角色目录是低频注册表数据，长 staleTime 让计划页里的节点卡和抽屉共用一份缓存。 */
  const roleCatalogQuery = useQuery({
    queryKey: ["role-catalog"],
    queryFn: () => api.roleCatalog(),
    staleTime: 5 * 60_000,
  });
  const roleNames = useMemo(() => buildRoleNames(roleCatalogQuery.data?.roles), [roleCatalogQuery.data]);

  /* ---------------- 团队 / 节点分配 ----------------
     键与 TeamPage 共用：["teams"] 全量列表（这里只挑 plan_id 命中的那一份）、
     ["team", id] 详情、["team-heterogeneity", id] 体检、["team-candidates"] 候选。
     共用同一批键的好处是：用户去 /team 改完再回来，画布上的模型短名立刻是新值。 */
  const teamsQuery = useQuery({
    queryKey: ["teams"],
    queryFn: () => api.teamConfigs(),
    staleTime: 30_000,
  });
  const planTeam = useMemo(
    () => (teamsQuery.data?.items ?? []).find((item) => item.plan_id === planId) ?? null,
    [teamsQuery.data, planId],
  );
  const teamId = planTeam?.id ?? "";
  const teamDetailQuery = useQuery({
    queryKey: ["team", teamId],
    queryFn: () => api.getTeam(teamId),
    enabled: Boolean(teamId),
  });
  const candidatesQuery = useQuery({
    queryKey: ["team-candidates"],
    queryFn: () => api.teamCandidates(),
    staleTime: 60_000,
  });
  /* 分配派生（候选名表 / node_uid → assignment 对位表）进 useTeamAssign；
     两个查询仍留在本页：键与 TeamPage 共用，缓存不搬家。 */
  const team = useTeamAssign({
    detail: teamDetailQuery.data,
    candidateData: candidatesQuery.data,
  });

  const selectedNode = useMemo(
    () => planNodes.find((node) => node.node_uid === selectedNodeUid) ?? null,
    [planNodes, selectedNodeUid],
  );
  const nodeOfTask = useMemo(() => buildNodeOfTask(viewTasks), [viewTasks]);
  /* 展开的节点（画布内在节点卡下方直接长出任务区，不再弹抽屉） */
  const [openNodes, setOpenNodes] = useState<string[]>([]);
  /* 任务 → 所在列（阶段），节点卡靠它决定落在哪一列 */
  const columnOfTask = useMemo(() => buildColumnOfTask(graphColumns), [graphColumns]);
  const lastColumn = graphColumns[graphColumns.length - 1];
  const nodeCards = useMemo<CanvasNode[]>(
    () => buildNodeCards({
      planNodes, columnTasks, nodeOfTask, columnOfTask, lastColumn, overlayRunId,
      openNodes, versionOf, roleNames, team,
    }),
    [planNodes, columnTasks, nodeOfTask, columnOfTask, lastColumn, overlayRunId, openNodes, versionOf, roleNames, team],
  );
  /* 画布从左到右按阶段顺序，节点卡也跟着排，避免 N3 跑到 N4 前面 */
  const orderedNodeCards = useMemo(() => sortNodeCards(nodeCards), [nodeCards]);

  const nodeEdges = useMemo<CanvasEdge[]>(
    () => buildNodeEdges(viewTasks, nodeOfTask, criticalPath),
    [viewTasks, nodeOfTask, criticalPath],
  );

  /* 后端编译出的边优先（带 kind：扇出 / 汇聚 / 返工 / 驳回 / 通过）；
     编译边没覆盖到的节点对，再按任务依赖补一条纯 flow —— 手工加一条边时
     不能把其余「还没编译进图」的依赖线全弄丢。 */
  const graphEdges = useMemo<CanvasEdge[]>(
    () => buildGraphEdges(planEdges, nodeEdges, orderedNodeCards),
    [planEdges, nodeEdges, orderedNodeCards],
  );

  /* 图例只列当前图里真有的家族：空家族不占位置 */
  const graphFamilies = useMemo(() => graphFamiliesOf(orderedNodeCards), [orderedNodeCards]);
  /* 节点卡与任务卡各用一套坐标：节点卡的 key 以 ``node:`` 开头，
     老的任务坐标不会被套到节点上（否则卡片会散落到奇怪的位置）。 */
  const nodeLayout = useMemo(() => filterNodeLayout(layout), [layout]);
  /* 「工作流监视」是粗颗粒度视图：一张卡 = 一个阶段，卡只报完成度与聚合状态。
     细到任务、可拖拽连线的图在「编排图表」里。 */
  const stageCells = useMemo(() => buildStageCells(graphColumns), [graphColumns]);

  const stageNodes = useMemo<CanvasNode[]>(
    () => buildStageNodes(stageCells, { unit: "任务" }),
    [stageCells],
  );

  const stageEdges = useMemo<CanvasEdge[]>(() => buildStageLinks(graphColumns), [graphColumns]);

  /* ---------- 图改动的撤销栈 ----------
     只回滚「边 / 节点属性 / 依赖」这三类可重放操作，栈上限 20 条。
     删节点不进栈：uid 由后端重建，撤销会得到一个同名不同 id 的新节点，
     看着像撤销实际把引用全断了，不如不做（画布和面板都写明了这一点）。 */
  /* 栈、重入守卫、undoRef 与 Ctrl/⌘+Z 绑定都在 useUndo 里；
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

  /* 画布连线的查重与转调在 pages/plan/use-plan-queries.ts 的 connectNodes 里：
     那里的 hook 同时管着 refreshAll / scheduleValidate，三件事共用同一条刷新链，
     所以它们一起搬过去，页面只留 pushUndo 与撤销栈。 */

  const activityItems = activityQuery.data?.items ?? [];
  const snapshotRows = snapshotsQuery.data?.items ?? [];

  /* ---------- feedback ---------- */

  const notify = (tone: "ok" | "bad", text: string) => {
    setNote({ tone, text });
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    noteTimer.current = window.setTimeout(() => setNote(null), 6000);
  };

  /* 一帧只提交一次：把 ref 里的全文交给 state，滚动 effect 依旧跟着 genText 走。 */
  const flushGenText = useCallback(() => {
    genFlushRef.current = null;
    setGenText(genBufRef.current);
  }, []);

  /* 清空要连待提交的帧一起撤掉，否则取消后还会有一帧把旧尾巴补回来。 */
  const resetGenText = useCallback(() => {
    if (genFlushRef.current !== null) {
      window.cancelAnimationFrame(genFlushRef.current);
      genFlushRef.current = null;
    }
    genBufRef.current = "";
    setGenText("");
  }, []);

  /* ---------- effects ---------- */

  useEffect(() => subscribePlan(planId, (event) => {
    if (event.type === "plan_token") {
      const chunk = typeof event.payload.token === "string" ? event.payload.token : "";
      if (chunk) {
        genBufRef.current += chunk;
        if (genFlushRef.current === null) {
          genFlushRef.current = window.requestAnimationFrame(flushGenText);
        }
      }
      return;
    }
    if (event.type === "plan_generated") {
      resetGenText();
      /* 生成结束就顺手编译一次图：节点与「非串行」的边（扇出 / 汇合 / 返工 / 驳回）
         都是编译产出的，不编译就只有依赖推导出来的直线。失败不挡生成结果。 */
      void api
        .compilePlan(planId, { force: true })
        .then(() => {
          invalidate(client, PlanKeys.nodes(planId), PlanKeys.edges(planId));
        })
        .catch(() => undefined);
      invalidate(client, PlanKeys.plan(planId), PlanKeys.plans());
      return;
    }
    resetGenText();
    setNote({ tone: "bad", text: "生成失败，查看计划错误信息" });
    invalidate(client, PlanKeys.plan(planId));
  }), [planId, client, flushGenText, resetGenText]);

  useEffect(() => {
    const node = streamRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [genText]);

  useEffect(() => {
    if (!selectedUid && tasks.length > 0) setSelectedUid(tasks[0].task_uid);
  }, [selectedUid, tasks]);

  useEffect(() => () => {
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    /* 校验防抖的 timer 归 use-plan-refresh 自己清（见 pages/plan/use-plan-queries.ts）。 */
    /* 离场时撤掉未提交的帧，否则回调落在已卸载组件上。 */
    if (genFlushRef.current !== null) window.cancelAnimationFrame(genFlushRef.current);
  }, []);

  /* ---------- 刷新链 ---------- */

  /* 全量失效 / 防抖校验 / 画布连线三件事共用一条链，一起搬进 use-plan-refresh：
     连 `validateTimer` 的清理也跟着搬过去，父层那个卸载 effect 不必再管它。
     getConnectEdge 传 getter 而不是 mutation 实例——usePlanMutations 反过来要本
     hook 的 refreshAll / scheduleValidate，直接互指会在创建顺序上成环；连线是
     事件回调，取值时 mutation 早已就绪，行为与直接引用一致。 */
  const { refreshAll, scheduleValidate, connectNodes } = usePlanRefresh({
    planId,
    readOnly,
    graphEdges,
    notify,
    getConnectEdge: () => connectEdge,
  });

  /* ---------- mutations ---------- */

  /* 11 个写操作（暂停/继续、布局、连线、换类型、生成/编译/取消/归档/回滚/提交）都在这个 hook 里：
     提示文案与失效顺序集中在那一边维护，页面只把 state setter 和刷新回调递进去。
     注意调用点必须在 notify 之后——onSuccess 闭包要引用它。 */
  const {
    pauseRun,
    resumeRun,
    saveLayout,
    connectEdge,
    switchNodeType,
    generate,
    compileGraph,
    cancel,
    archive,
    restore,
    commit,
  } = usePlanMutations({
    planId,
    notify,
    refreshAll,
    scheduleValidate,
    resetGenText,
    setSelectedUid,
    setSheet,
    setRestoreTarget,
    overlayRunId,
    refetchOverlay: () => void overlayQuery.refetch(),
    nodeTypes: nodeTypesQuery.data?.items ?? [],
    commitBudget,
    commitReview,
    commitAccept,
  });

  /* 页面级事件编排（画布 / 抽屉 / 选中 / 任务编辑）都在这个 hook 里：
     它只收当前 render 的派生值、setter 和父层回调，不持有 state / ref，
     也不订阅任何东西；notify / refreshAll / scheduleValidate 仍由这里注入，
     提示条文案不搬家，失效词汇（PlanKeys / invalidate）由两侧子 hook 自己 import。 */
  const {
    addNode,
    removeGraphEdge,
    saveNodeEdit,
    deleteNodes,
    validateNow,
    saveTask,
    deleteTask,
    openTaskSheet,
    openCommit,
    pickTask,
    openTaskVersions,
    closeTaskVersions,
    openTaskByUid,
    openPanel,
    closeAssign,
    handleRailResize,
    handleLowerResize,
    handleTogglePhase,
    handleStageSelect,
    handleToggleKind,
    handleNodeSelect,
    handleNodeOpen,
    handleNodeMove,
  } = usePlanHandlers({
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
    setOpenNodes,
    setRailW,
    setLowerH,
    setClosedPhases,
    setStageSel,
    setHiddenKinds,
    setCommitBudget,
    setCommitMode,
    setLayoutDraft,
    setBusy,
  });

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
  /* 阶段/任务数由画布派生（canvasNodes/stageNodes），页头不再承载库存数字。 */
  /* 进度面板：完成数取「校验通过」的任务（无 run 时这是唯一可核实的完成信号）。 */
  const progress = progressOf(graphColumns);
  const runNodes = runNodeCount(tasks.length, commitReview, commitAccept);
  const activityVisible = showAllActivity ? activityItems : activityItems.slice(0, 8);
  /* 运行态检视：只认运行态那一次点击，和结构编辑的选中态互不干扰。 */
  const inspectNode = inspectUid ? runNodeOf.get(inspectUid) : undefined;
  const inspectGateHint = inspectNode ? pendingGateHint(overlayQuery.data?.gates, inspectNode) : null;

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
        overlayError={overlayQuery.isError}
        runRunning={runRunning}
        runPaused={runPaused}
        runBusy={pauseRun.isPending || resumeRun.isPending}
        onTogglePause={() => (runPaused ? resumeRun.mutate() : pauseRun.mutate())}
        onExitRun={() => navigate(`/plans/${planId}`, { replace: true })}
      />

      <div className="mc-plan-body">
        <PlanRail
          width={railW}
          onResize={handleRailResize}
          donePct={progress.donePct}
          doneCount={progress.doneCount}
          taskCount={tasks.length}
          empty={empty}
          columns={graphColumns}
          closedPhases={closedPhases}
          onTogglePhase={handleTogglePhase}
          selectedUid={selectedUid}
          versionOf={versionOf}
          onPick={pickTask}
          onOpenVersions={openTaskVersions}
        />

        <div className="mc-plan-left">
          <PlanViewBar
            tab={tab}
            onTab={setTab}
            stageCount={stageNodes.length}
            activityCount={activityItems.length}
            nodeCount={canvasNodes.length}
            edgeCount={canvasEdges.length}
            stageEdgeCount={stageEdges.length}
            focused={Boolean(focusSection)}
            onClearFocus={() => setFocusSection(null)}
            onResetLayout={() => {
              setLayoutDraft({});
              saveLayout.mutate({});
            }}
            locked={locked}
          />

          {plan.error ? (
            <div className="mc-plan-errbar">
              <Icon name="alert" size={13} />
              <span><b>错误</b>{plan.error}</span>
            </div>
          ) : null}

          {/* ---------- 任务 ---------- */}
          {tab === "tasks" ? (
            <TasksTab
              empty={empty}
              columns={graphColumns}
              selectedUid={selectedUid}
              versionOf={versionOf}
              onPick={pickTask}
              onOpenVersions={openTaskVersions}
            />
          ) : null}

          {/* ---------- 活动 ---------- */}
          {tab === "activity" ? (
            <section className="mc-plan-sec">
              <div className="mc-plan-empty">
                <Empty icon="clock" title="具体活动" hint="接口已就绪，活动内容待接入。" />
              </div>
            </section>
          ) : null}

          {/* ---------- 流程 ---------- */}
          {tab === "flow" ? (
            <FlowTab
              empty={empty}
              nodes={stageNodes}
              edges={stageEdges}
              selected={stageSel}
              onSelect={handleStageSelect}
            />
          ) : null}

          {/* ---------- 画布 ---------- */}
          {tab === "graph" ? (
            <>
              <GraphTab
                genText={genText}
                streamRef={streamRef}
                empty={empty}
                locked={locked}
                onGenerate={() => generate.mutate()}
                generatingBusy={generate.isPending}
                families={graphFamilies}
                hiddenKinds={hiddenKinds}
                onToggleKind={handleToggleKind}
                nodeCount={orderedNodeCards.length}
                edgeCount={graphEdges.length}
                canvasFull={canvasFull}
                onToggleFull={() => setCanvasFull((value) => !value)}
                nodes={orderedNodeCards}
                edges={graphEdges}
                runBadges={overlayRunId ? runBadges : undefined}
                positions={nodeLayout}
                selectedId={selectedUid}
                onSelect={handleNodeSelect}
                onOpen={handleNodeOpen}
                onTaskOpen={openTaskByUid}
                onMove={handleNodeMove}
                onConnect={connectNodes}
                onEdgeDelete={removeGraphEdge}
                onNodeEdit={saveNodeEdit}
                onNodesDelete={deleteNodes}
                onAddNode={addNode}
                nodeTypes={nodeTypesQuery.data?.items ?? []}
                roles={roleCatalogQuery.data?.roles ?? []}
                readonly={locked}
                undoCount={undo.undoCount}
                onUndo={() => void undo.undoLast()}
                compiling={compileGraph.isPending}
                onCompile={() => compileGraph.mutate()}
                onResizeLower={handleLowerResize}
              />
              <PlanDock
                height={lowerH}
                activityItems={activityItems}
                activityVisible={activityVisible}
                showAllActivity={showAllActivity}
                onToggleShowAll={() => setShowAllActivity((value) => !value)}
                activityError={
                  activityQuery.isError
                    ? (activityQuery.error instanceof Error ? activityQuery.error.message : "活动加载失败")
                    : null
                }
                snapshotRows={snapshotRows}
                snapshotError={
                  snapshotsQuery.isError
                    ? (snapshotsQuery.error instanceof Error ? snapshotsQuery.error.message : "快照加载失败")
                    : null
                }
                snapshotVersion={snapshot?.version ?? 0}
                restoreTarget={restoreTarget}
                onRestoreTarget={setRestoreTarget}
                onRestore={(version) => restore.mutate(version)}
                restoring={restore.isPending}
                locked={locked}
              />
            </>
          ) : null}
        </div>

        {/* 团队配置面板：宽覆盖层，左表右体检。从 session 入口打开时不定位节点，
            面板内点行才通过 onTargetChange 把选中回写到画布。 */}
        {teamPanelOpen ? (
          <PlanTeamPanel
            planId={planId}
            planName={plan?.product_name ?? ""}
            readOnly={locked}
            targetUid={assignUid}
            onTargetChange={(uid) => {
              setAssignUid(uid);
              if (uid) setSelectedUid(`node:${uid}`);
            }}
            onClose={closeAssign}
            onNotice={(tone, text) => notify(tone, text)}
          />
        ) : null}
      </div>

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
        switching={switchNodeType.isPending}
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
        onDelete={() => void deleteTask()}
        onSave={() => void saveTask()}
        onCloseTask={() => {
          setSheet("none");
          setDraft(null);
          setConfirmDelete(false);
        }}
        onSwitchType={(typeKey) => {
          if (selectedNodeUid) switchNodeType.mutate({ nodeUid: selectedNodeUid, typeKey });
        }}
        onCommitMode={setCommitMode}
        onCommitBudget={setCommitBudget}
        onCommitReview={setCommitReview}
        onCommitAccept={setCommitAccept}
        onCommitSubmit={() => commit.mutate(commitMode)}
        onVerPick={setVerPick}
        onCloseVersions={closeTaskVersions}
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
