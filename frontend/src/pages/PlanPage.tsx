import {
  useCallback, useEffect, useMemo, useRef, useState,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api, subscribePlan } from "../api/client";
import type { PlanEdgeKind, PlanEdges, PlanNodes, PlanSnapshot, PlanTask, PlanTaskVersion, PlanValidationError, TeamAssignment } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { useCrumbs } from "../ui/mac/crumbs";
import { Empty } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { nodeStatusTone, type Tone } from "../ui/mac/run-format";
import { type CanvasEdge, type CanvasNode, type NodeEditPatch, type Point } from "../ui/mac/graph/plan-canvas";
import { FAMILY_ORDER, nodeFamily, type NodeFamily } from "../ui/mac/graph/node-visual";
import {
  stageEdges as buildStageEdges,
  stageKeyOf,
  stageNodes as buildStageNodes,
  type MemberTone,
  type StageCell,
} from "../ui/mac/graph/stage-view";
import { RunNodeInspector } from "../ui/mac/run-node-inspector";
import type { RunNodeBadge } from "../ui/mac/graph/plan-canvas";
import { clamp, readSize, writeSize } from "../ui/mac/split";
import { ROLE_LABEL, savedLayout, withLayoutStamp } from "./plan/format";
import { type ColumnTask, type PlanTab, buildColumns } from "./plan/columns";
import { type SheetKind } from "./plan/sheet";
import { type Draft, draftOf } from "./plan/version";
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
import { SourceSheet } from "./plan/source-sheet";
import { CommitSheet } from "./plan/commit-sheet";
import { VersionSheet } from "./plan/version-sheet";
import { NodeSheet } from "./plan/node-sheet";
import { TaskSheet } from "./plan/task-sheet";
import { PlanFoot, planStatusLine } from "./plan/foot";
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

  /* 失效键表：键只在这里拼一次，各 mutation 只挑自己要失效的那几条。
     前缀键与精确键各给一个工厂（名字带 All 的是前缀），手抄才是粒度写串的来源。 */
  const KEY = {
    plan: (id: string) => ["plan", id] as const,
    plans: () => ["plans"] as const,
    /* ["plan-phases"] 扫所有计划的前缀，["plan-phases", id] 只扫本计划 */
    phasesAll: () => ["plan-phases"] as const,
    phases: (id: string) => ["plan-phases", id] as const,
    nodes: (id: string) => ["plan-nodes", id] as const,
    edges: (id: string) => ["plan-edges", id] as const,
    activityAll: () => ["plan-activity"] as const,
    snapshots: (id: string) => ["plan-snapshots", id] as const,
    nodeRole: (id: string, nodeUid: string) => ["plan-node-role", id, nodeUid] as const,
    taskVersions: (id: string) => ["task-versions", id] as const,
  };

  /* 逐条失效：入参顺序即发送顺序，全 void，不串行等 Promise。 */
  function invalidate(...keys: ReadonlyArray<readonly unknown[]>) {
    for (const queryKey of keys) void client.invalidateQueries({ queryKey });
  }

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
  const validateTimer = useRef<number | null>(null);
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
  const errors = useMemo<PlanValidationError[]>(
    () => viewSnapshot?.validation?.errors ?? [],
    [viewSnapshot],
  );
  const errorUids = useMemo(
    () => new Set(errors.map((item) => item.task_uid).filter((uid): uid is string => Boolean(uid))),
    [errors],
  );
  const criticalPath = useMemo(() => viewSnapshot?.critical_path ?? [], [viewSnapshot]);

  /* 任务集合的内容指纹：标题或依赖变了也要重取，不能只看「数量 + 版本」，
     否则会出现 tab 写着 19 个任务、画布却还画着旧的 18 张卡。 */
  const taskFingerprint = useMemo(
    () => tasks.map((task) => `${task.task_uid}:${task.title}:${task.deps.join(",")}`).join("|"),
    [tasks],
  );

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

  /* 暂停/继续：暂停在节点边界生效，运行中的那批节点会先跑完。 */
  const pauseRun = useMutation({
    mutationFn: () => api.pauseRun(overlayRunId as string),
    onSuccess: () => {
      void overlayQuery.refetch();
      notify("ok", "已暂停：现在可以改图，改完点「继续运行」");
    },
    onError: (error: Error) => notify("bad", error.message),
  });
  const resumeRun = useMutation({
    mutationFn: () => api.resumeRun(overlayRunId as string),
    onSuccess: () => {
      void overlayQuery.refetch();
      notify("ok", "已继续运行");
    },
    onError: (error: Error) => notify("bad", error.message),
  });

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

  const toneOf = (uid: string): Tone => {
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };

  /* 运行叠加层：task_uid → 运行态 tone。dev_<uid> 节点的 config.task_uid 是唯一桥。
     同一个对象、同一张画布 —— 运行只是换了一套染色，不改结构。 */
  const runTone = useMemo(() => {
    const map = new Map<string, Tone>();
    for (const node of overlayQuery.data?.nodes ?? []) {
      const uid = (node.config as { task_uid?: string } | null | undefined)?.task_uid;
      if (uid) map.set(uid, nodeStatusTone(node.status));
    }
    return map;
  }, [overlayQuery.data]);

  const toneWithRun = (uid: string): Tone => {
    const tone = runTone.get(uid);
    if (tone) return tone;
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };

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
  const versionOf = useMemo(() => {
    const map = new Map<string, string>();
    if (readOnly) return map;
    tasks.forEach((task) => map.set(task.task_uid, task.version_label));
    return map;
  }, [tasks, readOnly]);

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
  const layout = useMemo(
    () => ({ ...savedLayout(plan?.layout), ...layoutDraft }),
    [plan?.layout, layoutDraft],
  );
  /* 撤销一次拖动要拿「按下前」的坐标：layout 是派生值，用 ref 存最新快照，
     这样撤销时不会把之后别的节点的移动一起抹掉。 */
  const layoutRef = useRef(layout);
  layoutRef.current = layout;

  const canvasNodes = useMemo<CanvasNode[]>(
    () => graphColumns.flatMap((column) =>
      column.tasks.map((task) => ({
        uid: task.uid,
        title: task.title,
        meta: ROLE_LABEL[task.role],
        /* 任务卡也按角色上色：dev 是执行色、test/review 是校验金、design/pm 是计划蓝 */
        roleKey: task.role,
        effort: task.effort,
        badge: task.uid,
        phase: column.key,
        phaseTitle: column.title,
        phaseIndex: column.index,
        /* 计划态：只有校验出错的任务标红，其余保持中性白卡（校验通过全染绿反而没信息）；
           运行叠加态：直接把运行状态色透到卡片上。 */
        tone: overlayRunId || task.tone === "bad" ? task.tone : "idle",
        done: task.tone === "ok",
        critical: task.critical,
      })),
    ),
    [graphColumns, overlayRunId],
  );

  const canvasEdges = useMemo<CanvasEdge[]>(() => {
    const known = new Set(viewTasks.map((task) => task.task_uid));
    const edges: CanvasEdge[] = [];
    viewTasks.forEach((task) => {
      task.deps.forEach((dep) => {
        if (!known.has(dep)) return;
        edges.push({ from: dep, to: task.task_uid, critical: criticalPath.includes(task.task_uid) });
      });
    });
    return edges;
  }, [viewTasks, criticalPath]);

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
  const runNodeOf = useMemo(() => {
    const rows = overlayQuery.data?.nodes ?? [];
    const planRows = planNodes;
    const map = new Map<string, (typeof rows)[number]>();
    if (rows.length === 0) return map;
    for (const row of rows) {
      const uid = (row.config as { node_uid?: string } | null | undefined)?.node_uid;
      if (uid && !map.has(uid)) map.set(uid, row);
    }
    const verify = rows.find((row) => row.type === "VERIFY");
    const review = rows.find((row) => row.node_key === "review");
    const gate = rows.find((row) => row.type === "HUMAN_GATE");
    for (const planNode of planRows) {
      if (map.has(planNode.node_uid)) continue;
      if (planNode.type_key === "judge.sqa" && verify) map.set(planNode.node_uid, verify);
      else if (planNode.type_key === "judge.senior" && review) map.set(planNode.node_uid, review);
      else if (planNode.type_key === "human.gate" && gate) map.set(planNode.node_uid, gate);
    }
    return map;
  }, [overlayQuery.data, planNodes]);

  const runBadges = useMemo(() => {
    const artifacts = overlayQuery.data?.artifacts ?? [];
    const out: Record<string, RunNodeBadge> = {};
    for (const [uid, row] of runNodeOf) {
      const attempt = (
        row as {
          attempt?: {
            started_at: string | null;
            finished_at: string | null;
            tokens_in: number;
            tokens_out: number;
            error: string | null;
          } | null;
        }
      ).attempt;
      const ms =
        attempt?.started_at && attempt.finished_at
          ? Math.max(
              0,
              new Date(attempt.finished_at).getTime() - new Date(attempt.started_at).getTime(),
            )
          : undefined;
      const artifact = artifacts.find((item) => item.created_by_node === row.node_key);
      out[uid] = {
        status: row.status,
        tokens: attempt ? attempt.tokens_in + attempt.tokens_out : undefined,
        ms,
        artifact: artifact ? artifact.kind : undefined,
        note: attempt?.error || undefined,
      };
    }
    return out;
  }, [runNodeOf, overlayQuery.data]);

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
  const roleNames = useMemo(() => {
    const byKey = new Map<string, string>();
    const byType = new Map<string, string>();
    (roleCatalogQuery.data?.roles ?? []).forEach((role) => {
      byKey.set(role.role_key, role.name);
      if (!byType.has(role.node_type)) byType.set(role.node_type, role.name);
    });
    return { byKey, byType };
  }, [roleCatalogQuery.data]);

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
  const teamAssignments = useMemo(
    () => teamDetailQuery.data?.assignments ?? [],
    [teamDetailQuery.data],
  );
  const candidatesQuery = useQuery({
    queryKey: ["team-candidates"],
    queryFn: () => api.teamCandidates(),
    staleTime: 60_000,
  });
  const candidates = useMemo(() => candidatesQuery.data?.items ?? [], [candidatesQuery.data]);
  /* 候选名表：卡片 meta 与抽屉提示都只拿得到 model_id，名字从这里反查。 */
  const modelLabelById = useMemo(() => {
    const map = new Map<number, string>();
    candidates.forEach((item) => map.set(item.model_id, item.display_name || item.model_name));
    return map;
  }, [candidates]);
  const assignmentByNode = useMemo(() => {
    const map = new Map<string, TeamAssignment>();
    teamAssignments.forEach((item) => map.set(item.node_uid, item));
    return map;
  }, [teamAssignments]);

  const selectedNode = useMemo(
    () => planNodes.find((node) => node.node_uid === selectedNodeUid) ?? null,
    [planNodes, selectedNodeUid],
  );
  const nodeOfTask = useMemo(() => {
    const map = new Map<string, string>();
    viewTasks.forEach((task) => {
      const uid = (task as PlanTask & { node_uid?: string | null }).node_uid;
      if (uid) map.set(task.task_uid, uid);
    });
    return map;
  }, [viewTasks]);
  /* 展开的节点（画布内在节点卡下方直接长出任务区，不再弹抽屉） */
  const [openNodes, setOpenNodes] = useState<string[]>([]);
  function toggleNode(uid: string) {
    const key = uid.startsWith("node:") ? uid.slice(5) : uid;
    setOpenNodes((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
    );
  }
  /* 任务 → 所在列（阶段），节点卡靠它决定落在哪一列 */
  const columnOfTask = useMemo(() => {
    const map = new Map<string, { key: string; title: string; index: number }>();
    graphColumns.forEach((column) => {
      column.tasks.forEach((task) => {
        map.set(task.uid, { key: column.key, title: column.title, index: column.index });
      });
    });
    return map;
  }, [graphColumns]);
  const lastColumn = graphColumns[graphColumns.length - 1];
  /* 一个节点恰好一张卡：卡落在该节点第一个任务所在的列，
     没任务的新节点落在最后一列 —— 按列展开会同一节点在每列各画一次。 */
  const nodeCards = useMemo<CanvasNode[]>(
    () =>
      planNodes.map((node) => {
        const members = columnTasks.filter((task) => nodeOfTask.get(task.uid) === node.node_uid);
        const home = members.length
          ? columnOfTask.get(members[0].uid)
          : lastColumn
            ? { key: lastColumn.key, title: lastColumn.title, index: lastColumn.index }
            : undefined;
        const bad = members.some((task) => task.tone === "bad");
        const ok = members.length > 0 && members.every((task) => task.tone === "ok");
        const live = members.some((task) => task.tone === "run" || task.tone === "wait");
        const open = openNodes.includes(node.node_uid);
        /* 后端的 role_key 已是有效角色；老响应没有时按 type_key 的默认角色兜底。 */
        const roleName = (node.role_key ? roleNames.byKey.get(node.role_key) : undefined)
          ?? roleNames.byType.get(node.type_key)
          ?? node.role_key
          ?? "";
        const assigned = assignmentByNode.get(node.node_uid);
        const assignedName = assigned && assigned.model_id != null
          ? modelLabelById.get(assigned.model_id) ?? assigned.model_name ?? ""
          : "";
        /* 有分配就把模型短名顶到最前面（卡片只有 176px，尾巴会被省略号吃掉），
           display_name 超长截断到 10 字，别把角色和任务数挤没 */
        const modelShort = assignedName
          ? `${assignedName.length > 10 ? `${assignedName.slice(0, 10)}…` : assignedName} · `
          : "";
        const baseMeta = `${roleName ? `${roleName} · ` : ""}${node.task_count} 任务 · v${node.latest_version ?? "1.0.0"}`;
        return {
          uid: `node:${node.node_uid}`,
          title: node.name,
          meta: `${modelShort}${baseMeta}`,
          /* 家族视觉：type_key 决定颜色 / 图标 / 小标签，role_key 兜底 */
          typeKey: node.type_key,
          roleKey: node.role_key,
          description: node.description ?? "",
          open,
          tasks: open
            ? members.map((task) => ({
                uid: task.uid,
                title: task.title,
                version: versionOf.get(task.uid),
              }))
            : undefined,
          badge: node.node_uid,
          phase: home?.key ?? "all",
          phaseTitle: home?.title ?? "",
          phaseIndex: home?.index ?? 1,
          /* 计划还没跑：只有校验出错标红，其余中性 —— 全绿等于没有状态 */
          tone: bad ? "bad" : overlayRunId ? (ok ? "ok" : live ? "run" : "idle") : "idle",
          done: ok,
          critical: members.some((task) => task.critical),
        };
      }),
    [planNodes, columnTasks, nodeOfTask, columnOfTask, lastColumn, overlayRunId, openNodes, versionOf, roleNames, assignmentByNode, modelLabelById],
  );
  /* 画布从左到右按阶段顺序，节点卡也跟着排，避免 N3 跑到 N4 前面 */
  const orderedNodeCards = useMemo(
    () => [...nodeCards].sort((a, b) => a.phaseIndex - b.phaseIndex),
    [nodeCards],
  );

  const nodeEdges = useMemo<CanvasEdge[]>(() => {
    const seen = new Set<string>();
    const edges: CanvasEdge[] = [];
    viewTasks.forEach((task) => {
      const to = nodeOfTask.get(task.task_uid);
      if (!to) return;
      task.deps.forEach((dep) => {
        const from = nodeOfTask.get(dep);
        if (!from || from === to) return;
        const key = `${from}->${to}`;
        if (seen.has(key)) return;
        seen.add(key);
        edges.push({ from: `node:${from}`, to: `node:${to}`, critical: criticalPath.includes(task.task_uid) });
      });
    });
    return edges;
  }, [viewTasks, nodeOfTask, criticalPath]);

  /* 后端编译出的边优先（带 kind：扇出 / 汇聚 / 返工 / 驳回 / 通过）；
     编译边没覆盖到的节点对，再按任务依赖补一条纯 flow —— 手工加一条边时
     不能把其余「还没编译进图」的依赖线全弄丢。端点必须落在画布上确实存在的
     节点卡上，否则会拉出一条指向 (0,0) 的杂线。 */
  const graphEdges = useMemo<CanvasEdge[]>(() => {
    const known = new Set(orderedNodeCards.map((card) => card.uid));
    /* 同一对节点可能同时有 flow 与 rework，但同类型重复只画一次（后端重编译时会有旧边残留） */
    const seen = new Set<string>();
    /* 编译边已经覆盖的节点对：同一对不再补依赖线，否则一根线画两遍 */
    const covered = new Set<string>();
    const edges: CanvasEdge[] = [];
    planEdges.forEach((edge) => {
      const from = `node:${edge.from_node}`;
      const to = `node:${edge.to_node}`;
      if (!known.has(from) || !known.has(to)) return;
      covered.add(`${from}->${to}`);
      const key = `${from}->${to}->${edge.kind}`;
      if (seen.has(key)) return;
      seen.add(key);
      edges.push({
        from,
        to,
        kind: edge.kind,
        label: edge.label ?? undefined,
        condition: edge.condition ?? undefined,
      });
    });
    /* 编译边没覆盖到的节点对，补上依赖推导的纯 flow 线 */
    nodeEdges.forEach((edge) => {
      if (covered.has(`${edge.from}->${edge.to}`)) return;
      if (!known.has(edge.from) || !known.has(edge.to)) return;
      edges.push(edge);
    });
    return edges;
  }, [planEdges, nodeEdges, orderedNodeCards]);

  /* 图例只列当前图里真有的家族：空家族不占位置 */
  const graphFamilies = useMemo<NodeFamily[]>(() => {
    const seen = new Set<NodeFamily>();
    orderedNodeCards.forEach((card) => seen.add(nodeFamily(card.typeKey, card.roleKey)));
    return FAMILY_ORDER.filter((family) => seen.has(family));
  }, [orderedNodeCards]);
  /* 节点卡与任务卡各用一套坐标：节点卡的 key 以 ``node:`` 开头，
     老的任务坐标不会被套到节点上（否则卡片会散落到奇怪的位置）。 */
  const nodeLayout = useMemo(
    () => Object.fromEntries(Object.entries(layout).filter(([key]) => key.startsWith("node:"))),
    [layout],
  );
  /* 新建的节点默认落在 agent.task；建完直接把抽屉打开，类型选择器就在最上面，
     省得再点一次卡片才知道新节点是什么类型。 */
  async function addNode() {
    const node = await api.createPlanNode(planId, { name: "新节点" });
    await nodeQuery.refetch();
    setSelectedUid(`node:${node.node_uid}`);
    setSheet("node");
  }

  /* 「工作流监视」是粗颗粒度视图：一张卡 = 一个阶段，卡只报完成度与聚合状态。
     细到任务、可拖拽连线的图在「编排图表」里。
     聚合口径与运行页共用 stage-view，避免同一个阶段在两页显示成两种颜色。 */
  const stageCells = useMemo<StageCell[]>(
    () =>
      graphColumns.map((column) => ({
        key: column.key,
        index: column.index,
        title: column.title || `阶段 ${column.index}`,
        subtitle: column.title,
        tones: column.tasks.map<MemberTone>((task) => (task.tone === "stop" ? "idle" : task.tone)),
        done: column.tasks.filter((task) => task.tone === "ok").length,
        total: column.tasks.length,
      })),
    [graphColumns],
  );

  const stageNodes = useMemo<CanvasNode[]>(
    () => buildStageNodes(stageCells, { unit: "任务" }),
    [stageCells],
  );

  const stageEdges = useMemo<CanvasEdge[]>(
    () =>
      buildStageEdges(
        graphColumns.flatMap((column) =>
          column.tasks.map((task) => ({ uid: task.uid, stage: column.key, deps: task.deps })),
        ),
      ),
    [graphColumns],
  );

  const saveLayout = useMutation({
    mutationFn: (positions: Record<string, Point>) => api.savePlanLayout(planId, positions),
    onError: (error: Error) => notify("bad", `布局保存失败：${error.message}`),
  });

  /* 图上新建一条连线：走编译边接口（带 kind）。RunPage 复用画布时只给 deps，
     但这里的目标是节点级编排，node:N1 → N1 的转换在下面 connectNodes 统一做。 */
  const connectEdge = useMutation({
    mutationFn: (edge: { from: string; to: string; kind: PlanEdgeKind }) =>
      api.addPlanEdge(planId, { from_node: edge.from, to_node: edge.to, kind: edge.kind }),
    onSuccess: (_result, edge) => {
      notify("ok", `已建立 ${edge.kind.toUpperCase()} 连线 ${edge.from} → ${edge.to}`);
      invalidate(KEY.edges(planId));
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* ---------- 图改动的撤销栈 ----------
     只回滚「边 / 节点属性 / 依赖」这三类可重放操作，栈上限 20 条。
     删节点不进栈：uid 由后端重建，撤销会得到一个同名不同 id 的新节点，
     看着像撤销实际把引用全断了，不如不做（画布和面板都写明了这一点）。 */
  type UndoEntry = { label: string; run: () => Promise<void> };
  const undoStack = useRef<UndoEntry[]>([]);
  const [undoCount, setUndoCount] = useState(0);
  const undoing = useRef(false);
  const undoRef = useRef<() => void>(() => {});

  function pushUndo(entry: UndoEntry) {
    undoStack.current = [...undoStack.current.slice(-19), entry];
    setUndoCount(undoStack.current.length);
  }

  async function undoLast() {
    if (undoing.current || readOnly) return;
    const entry = undoStack.current[undoStack.current.length - 1];
    if (!entry) {
      notify("bad", "没有可撤销的图改动");
      return;
    }
    undoing.current = true;
    try {
      await entry.run();
      undoStack.current = undoStack.current.slice(0, -1);
      setUndoCount(undoStack.current.length);
      notify("ok", `已撤销：${entry.label}`);
      invalidate(KEY.edges(planId), KEY.nodes(planId));
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", `撤销失败：${(error as Error).message}`);
    } finally {
      undoing.current = false;
    }
  }
  undoRef.current = () => {
    void undoLast();
  };

  /* Ctrl/⌘+Z 撤销最近一次图改动：输入框里不拦（那是文本撤销） */
  useEffect(() => {
    function onUndoKey(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      event.preventDefault();
      undoRef.current();
    }
    window.addEventListener("keydown", onUndoKey);
    return () => window.removeEventListener("keydown", onUndoKey);
  }, []);

  /* A 节点下所有任务 → B 节点下所有任务：能删的依赖全删，返回删成功的对。
     画布上「依赖推导出来的线」是 task.deps 推的（见 nodeEdges），拿不到它的 id，
     只能按端点两两试删；本来就没依赖的那几对会 404，直接跳过。 */
  async function dropTaskDepsBetween(fromNode: string, toNode: string) {
    const sources = planNodes.find((node) => node.node_uid === fromNode)?.task_uids ?? [];
    const targets = planNodes.find((node) => node.node_uid === toNode)?.task_uids ?? [];
    const removed: { source: string; target: string }[] = [];
    /* 一对节点底下可能各有几十个任务，两两试删会打出上百个 404：
       最多试 36 对，够覆盖常见的 3×3 以内编排，剩下的等 Compile 重建。 */
    let attempts = 0;
    for (const target of targets) {
      for (const source of sources) {
        if (attempts >= 36) return removed;
        attempts += 1;
        try {
          await api.removePlanDep(planId, source, target);
          removed.push({ source, target });
        } catch {
          /* 这对任务本来就没依赖：跳过，不打断整批 */
        }
      }
    }
    return removed;
  }

  /* 删一条连线：编译边按 kind 精确删（同一对节点可以并存 flow + rework）；
     没有编译边时说明这根线是任务依赖推导出来的，就去删底层依赖。
     先做本地乐观更新（线立刻消失），失败回滚并刷一次真数据兜底。 */
  async function removeGraphEdge(from: string, to: string, kind?: PlanEdgeKind) {
    if (readOnly) return;
    const fromNode = from.startsWith("node:") ? from.slice(5) : from;
    const toNode = to.startsWith("node:") ? to.slice(5) : to;
    const matched = planEdges.filter(
      (edge) =>
        edge.from_node === fromNode &&
        edge.to_node === toNode &&
        (!kind || edge.kind === kind),
    );
    if (matched.length === 0) {
      const removed = await dropTaskDepsBetween(fromNode, toNode);
      if (removed.length === 0) {
        notify("bad", "这条线来自任务依赖，但没找到可删的依赖；试试先 Compile 成编排边");
        return;
      }
      notify("ok", `已删除 ${removed.length} 条任务依赖 ${fromNode} → ${toNode}`);
      pushUndo({
        label: `${fromNode} → ${toNode} 的任务依赖`,
        run: async () => {
          for (const item of removed) await api.addPlanDep(planId, item.source, item.target);
        },
      });
      refreshAll();
      scheduleValidate();
      return;
    }
    const cacheKey = ["plan-edges", planId] as const;
    const before = client.getQueryData<PlanEdges>(cacheKey);
    client.setQueryData<PlanEdges>(cacheKey, (current) =>
      current
        ? {
            ...current,
            total: Math.max(0, current.total - matched.length),
            items: current.items.filter(
              (edge) =>
                !matched.some(
                  (hit) =>
                    hit.from_node === edge.from_node &&
                    hit.to_node === edge.to_node &&
                    hit.kind === edge.kind,
                ),
            ),
          }
        : current,
    );
    try {
      for (const edge of matched) {
        await api.removePlanEdge(planId, fromNode, toNode, edge.kind);
      }
      /* 顺手清掉同一对节点的任务依赖：不清的话依赖线会立刻把删掉的边补回来，
         用户看到的就是「点了 × 线还在」。清不掉不算失败。 */
      let depRemoved: { source: string; target: string }[] = [];
      try {
        depRemoved = await dropTaskDepsBetween(fromNode, toNode);
      } catch {
        depRemoved = [];
      }
      notify(
        "ok",
        `已删除 ${matched.length} 条连线 ${fromNode} → ${toNode}` +
          (depRemoved.length > 0 ? `，同时清掉 ${depRemoved.length} 条任务依赖` : ""),
      );
      pushUndo({
        label: `${fromNode} → ${toNode} 的 ${matched.length} 条连线`,
        run: async () => {
          for (const edge of matched) {
            await api.addPlanEdge(planId, {
              from_node: edge.from_node,
              to_node: edge.to_node,
              kind: edge.kind,
              label: edge.label,
              condition: edge.condition,
            });
          }
          for (const item of depRemoved) await api.addPlanDep(planId, item.source, item.target);
        },
      });
      invalidate(KEY.edges(planId));
      refreshAll();
      scheduleValidate();
    } catch (error) {
      if (before) client.setQueryData(cacheKey, before);
      notify("bad", `删除连线失败：${(error as Error).message}`);
      invalidate(KEY.edges(planId));
    }
  }

  /* 画布上把 A 的把手拖到 B：节点 uid 去掉 node: 前缀再落库，
     同一对节点已经有线就不重复建（后端会回 409）。 */
  function connectNodes(from: string, to: string) {
    if (readOnly || from === to) return;
    const fromNode = from.startsWith("node:") ? from.slice(5) : from;
    const toNode = to.startsWith("node:") ? to.slice(5) : to;
    const exists = graphEdges.some((edge) => edge.from === from && edge.to === to);
    if (exists) {
      notify("bad", `${fromNode} → ${toNode} 已经有连线了`);
      return;
    }
    connectEdge.mutate({ from: fromNode, to: toNode, kind: "flow" });
  }

  /* 就地编辑节点：先乐观改缓存（标题/类型/描述立刻反映到卡片和右侧详情），
     失败回滚；成功后失效节点与计划缓存，让计数、阶段统计、校验都重算。 */
  async function saveNodeEdit(uid: string, patch: NodeEditPatch) {
    if (readOnly) throw new Error("计划已提交或归档，节点只读");
    const nodeUid = uid.startsWith("node:") ? uid.slice(5) : uid;
    const cacheKey = ["plan-nodes", planId, taskFingerprint] as const;
    const before = client.getQueryData<PlanNodes>(cacheKey);
    const prev = before?.items.find((node) => node.node_uid === nodeUid);
    client.setQueryData<PlanNodes>(cacheKey, (current) =>
      current
        ? {
            ...current,
            items: current.items.map((node) =>
              node.node_uid === nodeUid
                ? {
                    ...node,
                    name: patch.title ?? node.name,
                    type_key: patch.typeKey ?? node.type_key,
                    ...(patch.roleKey !== undefined ? { role_key: patch.roleKey || null } : {}),
                    ...(patch.description !== undefined ? { description: patch.description } : {}),
                  }
                : node,
            ),
          }
        : current,
    );
    try {
      await api.patchPlanNode(planId, nodeUid, {
        name: patch.title,
        type_key: patch.typeKey,
        role_key: patch.roleKey,
        description: patch.description,
      });
      notify("ok", `已更新节点 ${nodeUid}`);
      if (prev) {
        pushUndo({
          label: `${nodeUid} 的属性`,
          run: () =>
            api
              .patchPlanNode(planId, nodeUid, {
                name: prev.name,
                type_key: prev.type_key,
                role_key: prev.role_key ?? "",
                description: prev.description ?? "",
              })
              .then(() => undefined),
        });
      }
      invalidate(KEY.nodes(planId), KEY.plan(planId), KEY.phases(planId));
      scheduleValidate();
    } catch (error) {
      if (before) client.setQueryData(cacheKey, before);
      notify("bad", `节点保存失败：${(error as Error).message}`);
      throw error;
    }
  }

  /* 批量删节点：后端在节点下还挂任务时会拒绝，所以逐个别删、统计成败，
     不让一个失败把整批回滚掉（用户框选十张卡，能删几张是几张）。 */
  async function deleteNodes(uids: string[]) {
    if (readOnly || uids.length === 0) return;
    const plain = uids.map((uid) => (uid.startsWith("node:") ? uid.slice(5) : uid));
    const failed: string[] = [];
    let done = 0;
    for (const uid of plain) {
      try {
        await api.deletePlanNode(planId, uid);
        done += 1;
      } catch {
        failed.push(uid);
      }
    }
    if (done === 0) {
      notify("bad", `没删掉：${failed.join("、")} 下面还挂着任务，先移走任务再删节点`);
      return;
    }
    notify(
      failed.length ? "bad" : "ok",
      failed.length
        ? `已删 ${done} 个节点；${failed.join("、")} 有任务，未删`
        : `已删除 ${done} 个节点`,
    );
    setSelectedUid((current) =>
      current && plain.includes(current.startsWith("node:") ? current.slice(5) : current) ? null : current,
    );
    if (sheet === "node") setSheet("none");
    refreshAll();
    scheduleValidate();
  }

  /* 换节点类型就是换 PATCH 的 type_key：后端会重算默认角色，
     显式指定过角色的节点不动（role_explicit），所以这里不碰 role_key。 */
  const switchNodeType = useMutation({
    mutationFn: (vars: { nodeUid: string; typeKey: string }) =>
      api.patchPlanNode(planId, vars.nodeUid, { type_key: vars.typeKey }),
    onSuccess: (_saved, vars) => {
      const type = (nodeTypesQuery.data?.items ?? []).find((item) => item.type_key === vars.typeKey);
      notify("ok", `节点类型已切到 ${type?.name ?? vars.typeKey}`);
      invalidate(KEY.nodes(planId), KEY.nodeRole(planId, vars.nodeUid));
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", `换类型失败：${error.message}`),
  });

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
          invalidate(KEY.nodes(planId), KEY.edges(planId));
        })
        .catch(() => undefined);
      invalidate(KEY.plan(planId), KEY.plans());
      return;
    }
    resetGenText();
    setNote({ tone: "bad", text: "生成失败，查看计划错误信息" });
    invalidate(KEY.plan(planId));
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
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
    /* 离场时撤掉未提交的帧，否则回调落在已卸载组件上。 */
    if (genFlushRef.current !== null) window.cancelAnimationFrame(genFlushRef.current);
  }, []);

  /* ---------- mutations ---------- */

  function refreshAll() {
    invalidate(
      KEY.plan(planId),
      KEY.phasesAll(),
      KEY.nodes(planId),
      KEY.activityAll(),
      KEY.snapshots(planId),
      KEY.edges(planId),
      KEY.plans(),
    );
  }

  function scheduleValidate() {
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
    validateTimer.current = window.setTimeout(async () => {
      try {
        await api.validatePlan(planId);
        invalidate(KEY.plan(planId), KEY.phasesAll(), KEY.activityAll());
      } catch (error) {
        notify("bad", (error as Error).message);
      }
    }, 400);
  }

  async function validateNow() {
    if (!planId) return;
    setBusy("validate");
    try {
      const next = await api.validatePlan(planId);
      notify("ok", next.snapshot?.validation.ok ? "校验通过" : "校验完成，仍有问题");
      refreshAll();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const generate = useMutation({
    mutationFn: () => api.generatePlan(planId),
    onSuccess: () => {
      setSelectedUid(null);
      resetGenText();
      notify("ok", "已开始生成");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* 「Compile」：把节点编排重新编译成非串行的图（扇出 / 汇合 / 返工 / 驳回）。
     force = 即使已经算过也重算：用户按这颗按钮就是想重排一次。 */
  const compileGraph = useMutation({
    mutationFn: () => api.compilePlan(planId, { force: true }),
    onSuccess: (result) => {
      notify("ok", `已编译图 · ${result.nodes} 个节点 / ${result.edges} 条边`);
      invalidate(KEY.nodes(planId), KEY.edges(planId), KEY.plan(planId));
    },
    onError: (error: Error) => notify("bad", `编译失败：${error.message}`),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelPlan(planId),
    onSuccess: () => {
      notify("ok", "已取消生成");
      invalidate(KEY.plan(planId));
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const archive = useMutation({
    mutationFn: () => api.archivePlan(planId),
    onSuccess: () => {
      notify("ok", "计划已归档");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const restore = useMutation({
    mutationFn: (version: number) => api.restorePlanSnapshot(planId, version),
    onSuccess: (_data, version) => {
      setRestoreTarget(null);
      notify("ok", `已恢复到 v${version}`);
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const commit = useMutation({
    mutationFn: (mode: "save" | "run") => api.commitPlan(
      planId,
      mode,
      mode === "run" ? commitBudget : null,
      mode === "run" ? commitReview : false,
      mode === "run" ? commitAccept : false,
    ),
    onSuccess: (result, mode) => {
      setSheet("none");
      notify(
        "ok",
        mode === "run"
          ? `已提交并创建运行${result.run_id ? ` ${result.run_id}` : ""}`
          : "已保存为已提交计划",
      );
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  async function saveTask() {
    if (!selected || !draft) return;
    const title = draft.title.trim();
    if (!title) {
      notify("bad", "标题不能为空");
      return;
    }
    setBusy("save");
    try {
      /* version_note 跟着内容一起提交：后端只在内容真有变化时升版并留档，
         所以「打开抽屉点了保存」不会刷出一个空版本。 */
      const saved = await api.patchPlanTask(planId, selected.task_uid, {
        title,
        description: draft.description.trim(),
        deps: draft.deps,
        design_section: draft.section,
        acceptance: draft.acceptance.split("\n").map((line) => line.trim()).filter(Boolean),
        role_key: draft.role,
        effort: draft.effort,
        priority: draft.priority,
        version_note: draft.note.trim() || null,
      });
      setSheet("none");
      setDraft(null);
      notify(
        "ok",
        saved.version > selected.version
          ? `已保存 ${selected.task_uid} · v${saved.version_label}`
          : `已保存 ${selected.task_uid}，内容没变，未升版`,
      );
      refreshAll();
      /* 版本变了，浮层里那份历史也就旧了 */
      invalidate(KEY.taskVersions(planId));
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function deleteTask() {
    if (!selected) return;
    setBusy("delete");
    try {
      const result = await api.deletePlanTask(planId, selected.task_uid);
      notify("ok", `已删除 ${selected.task_uid}，解除 ${result.removed_from.length} 处依赖`);
      setSelectedUid(null);
      setDraft(null);
      setSheet("none");
      setConfirmDelete(false);
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  /* ---------- sheet openers ---------- */

  function openTaskSheet() {
    if (!selected || locked) return;
    setDraft(draftOf(selected));
    setConfirmDelete(false);
    setDepPick("");
    setSheet("task");
  }

  function openCommit() {
    if (!plan) return;
    const budget = plan.budget_tokens && plan.budget_tokens >= 10_000 ? plan.budget_tokens : 400_000;
    setCommitBudget(budget);
    setCommitMode(tasks.length > 0 ? "run" : "save");
    setSheet("commit");
  }

  function pickTask(uid: string) {
    setSelectedUid(uid);
    setDraft(null);
  }

  /* 点版本徽标 → 版本历史浮层；先预选点开的那一版，打开就有内容可看 */
  /* 只带 uid：打开时按「当前版」自动定位，徽标不需要知道序号 */
  function openTaskVersions(uid: string) {
    setVerUid(uid);
    setVerPick(null);
  }

  function closeTaskVersions() {
    setVerUid(null);
    setVerPick(null);
  }

  /* 双击节点 / 点「编辑任务」→ 右侧抽屉（单栏布局里靠它编辑） */
  function openTaskByUid(uid: string | null) {
    if (!uid || locked) return;
    const hit = tasks.find((task) => task.task_uid === uid);
    if (!hit) return;
    setSelectedUid(uid);
    setDraft(draftOf(hit));
    setConfirmDelete(false);
    setDepPick("");
    setSheet("task");
  }

  /* ---------- 节点资源分配 ---------- */

  /* 团队配置是 session 级入口：一次配完当前计划的所有节点，所以打开时
     不带任何节点定位；面板内部点某一行再由 onTargetChange 回传高亮。 */
  function openPanel() {
    setAssignUid(null);
    setTeamPanelOpen(true);
  }

  function closeAssign() {
    setTeamPanelOpen(false);
    setAssignUid(null);
  }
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

  /* ---------- 区块回调 ---------- */

  /* 各区块只拿 props；状态、mutation、副作用全留在这里，缩放下沉只是把
     内联闭包搬成了具名函数，调用顺序与原先逐条一致。 */

  function handleRailResize(delta: number) {
    setRailW((current) => {
      const next = clamp(current + delta, 220, 520);
      writeSize("am.plan.railW", next);
      return next;
    });
  }

  function handleLowerResize(delta: number) {
    setLowerH((current) => {
      const next = clamp((current || 260) - delta, 160, 720);
      writeSize("am.plan.lowerH", next);
      return next;
    });
  }

  function handleTogglePhase(key: string) {
    setClosedPhases((current) =>
      current.includes(key)
        ? current.filter((item) => item !== key)
        : [...current, key],
    );
  }

  function handleStageSelect(uid: string | null) {
    setStageSel(uid);
    const key = uid ? stageKeyOf(uid) : null;
    if (key) setClosedPhases((current) => current.filter((item) => item !== key));
  }

  function handleToggleKind(kind: PlanEdgeKind) {
    setHiddenKinds((current) =>
      current.includes(kind)
        ? current.filter((item) => item !== kind)
        : [...current, kind],
    );
  }

  function handleNodeSelect(uid: string | null) {
    if (readOnly) return;
    if (!uid) {
      setSelectedUid(null);
      setInspectUid(null);
      if (sheet === "node") setSheet("none");
      closeAssign();
      return;
    }
    /* 画布里 Shift 多选后点中的那张卡就是主选中：右侧详情跟它走 */
    setSelectedUid(uid);
    if (sheet === "node") setSheet("none");
    /* 运行态：单击节点直接打开运行检视（就是原来的运行页左栏） */
    if (overlayRunId && uid.startsWith("node:")) {
      setInspectUid(uid.slice("node:".length));
    }
  }

  function handleNodeOpen(uid: string) {
    if (readOnly) return;
    /* 点卡片只在它下面展开/收起挂着的任务：配置是 session 级的事，
       节点不再是配置入口，否则一碰卡片就被面板盖住画布。 */
    setSelectedUid(uid);
    if (sheet === "node") setSheet("none");
    toggleNode(uid);
  }

  function handleNodeMove(uid: string, point: Point) {
    const previous = layout[uid];
    const next = { ...layout, [uid]: point };
    setLayoutDraft(next);
    saveLayout.mutate(withLayoutStamp(next));
    /* 拖动落点也进撤销栈：Ctrl+Z 把这张卡放回原位 */
    if (previous && (previous.x !== point.x || previous.y !== point.y)) {
      const before = { x: previous.x, y: previous.y };
      pushUndo({
        label: `${uid.replace(/^node:/, "")} 的位置`,
        run: async () => {
          const back = { ...layoutRef.current, [uid]: before };
          setLayoutDraft(back);
          await api.savePlanLayout(planId, withLayoutStamp(back));
        },
      });
    }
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
  const flatGraphTasks = graphColumns.flatMap((column) => column.tasks);
  const doneCount = flatGraphTasks.filter((task) => task.tone === "ok").length;
  const donePct = flatGraphTasks.length ? Math.round((doneCount / flatGraphTasks.length) * 100) : 0;
  const runNodes = tasks.length + 1 + (commitReview ? 1 : 0) + (commitAccept ? 1 : 0);
  const budgetValid = commitBudget >= 10_000 && commitBudget <= 20_000_000;
  const activityVisible = showAllActivity ? activityItems : activityItems.slice(0, 8);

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
          donePct={donePct}
          doneCount={doneCount}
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
                undoCount={undoCount}
                onUndo={() => undoRef.current()}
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

      {/* ---------- 抽屉：源文件 / 提交 / 版本 ---------- */}
      {sheet === "source" ? (
        <SourceSheet plan={plan} onClose={() => setSheet("none")} />
      ) : null}

      {sheet === "commit" ? (
        <CommitSheet
          taskCount={tasks.length}
          snapshotVersion={snapshot?.version ?? 0}
          mode={commitMode}
          onMode={setCommitMode}
          budget={commitBudget}
          onBudget={setCommitBudget}
          review={commitReview}
          onReview={setCommitReview}
          accept={commitAccept}
          onAccept={setCommitAccept}
          runNodes={runNodes}
          validBudget={budgetValid}
          submitting={commit.isPending}
          error={commit.isError ? (commit.error instanceof Error ? commit.error.message : "提交失败") : null}
          onSubmit={() => commit.mutate(commitMode)}
          onClose={() => setSheet("none")}
        />
      ) : null}

      {verUid ? (
        <VersionSheet
          taskUid={verUid}
          current={verCurrent}
          items={verItems}
          pick={verPick}
          onPick={setVerPick}
          listLoading={taskVersionsQuery.isPending}
          listError={
            taskVersionsQuery.isError ? (taskVersionsQuery.error as Error).message : null
          }
          detailLoading={taskVersionQuery.isPending}
          detailError={
            taskVersionQuery.isError ? (taskVersionQuery.error as Error).message : null
          }
          detail={taskVersionQuery.data}
          onClose={closeTaskVersions}
        />
      ) : null}

      {/* 运行态检视：跟着运行态那一次点击走，和结构编辑的选中态互不干扰 */}
      {overlayRun && overlayRunId && inspectUid
        ? (() => {
            const runNode = runNodeOf.get(inspectUid);
            if (!runNode) return null;
            const gate = overlayQuery.data?.gates.find(
              (item) => item.node_id === runNode.id && item.status === "pending",
            );
            return (
              <RunNodeInspector
                runId={overlayRunId}
                node={runNode}
                gateHint={gate?.title || gate?.description || null}
                onClose={() => setInspectUid(null)}
                onNotice={notify}
              />
            );
          })()
        : null}

      {/* ---------- 抽屉：节点 / 任务 ---------- */}
      {sheet === "node" && selectedNodeUid ? (
        <NodeSheet
          planId={planId}
          nodeUid={selectedNodeUid}
          node={selectedNode}
          types={nodeTypesQuery.data?.items ?? []}
          typesLoading={nodeTypesQuery.isLoading}
          typesError={
            nodeTypesQuery.isError ? (nodeTypesQuery.error as Error).message : null
          }
          switching={switchNodeType.isPending}
          locked={locked}
          onSwitchType={(typeKey) =>
            switchNodeType.mutate({ nodeUid: selectedNodeUid, typeKey })
          }
          onClose={() => setSheet("none")}
        />
      ) : null}

      {sheet === "task" && selected && draft ? (
        <TaskSheet
          task={selected}
          draft={draft}
          sections={plan.sections}
          tasks={tasks}
          busy={busy}
          locked={locked}
          confirmDelete={confirmDelete}
          onDraft={setDraft}
          onConfirmDelete={() => setConfirmDelete(true)}
          onDelete={() => void deleteTask()}
          onSave={() => void saveTask()}
          onClose={() => {
            setSheet("none");
            setDraft(null);
            setConfirmDelete(false);
          }}
        />
      ) : null}
    </Shell>
  );
}
