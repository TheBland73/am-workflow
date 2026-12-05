/** 计划页的画布层：阶段列 → 节点卡 → 边 → 布局，以及「只有画布才关心」的本地 state。
 *
 *  为什么搬出页面：这一段是 999 行里最密的 180 行——每个值都是另一批值的函数
 *  （graphColumns → columnOfTask → nodeCards → orderedNodeCards → graphEdges），
 *  读完才知道画布在画什么。搬进来后 PlanPage 只剩「取数 → 装配 → 事件」，本 hook 剩
 *  「从数据算出图」，两边都不再夹着对方。
 *
 *  红线（与工单一致）：
 *  - 不持有页面 state：`selectedUid` 由参数传入，「选中」在这里只是派生
 *    （selected / selectedNodeUid），写回仍在父层 setSelectedUid。
 *  - 折叠、全屏、分栏宽度、图例过滤、展开的节点这些「只影响这张画布」的开关随画布搬，
 *    它们没有任何别的读者。
 *  - 所有 memo 依赖保持与原文件逐项一致：这些值彼此串联，少一项就会画旧图。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { type Tone } from "../../ui/mac/run-format";
import { type CanvasEdge, type CanvasNode, type Point } from "../../ui/mac/graph/plan-canvas";
import { stageNodes as buildStageNodes } from "../../ui/mac/graph/stage-view";
import { readSize } from "../../ui/mac/split";
import { type PlanEdgeKind } from "../../api/types";
import { buildColumns } from "./columns";
import {
  buildCanvasEdges, buildCanvasNodes, buildColumnOfTask, buildGraphEdges, buildNodeCards,
  buildNodeEdges, buildNodeOfTask, buildStageCells, buildStageLinks, filterNodeLayout,
  graphFamiliesOf, mergeLayout, progressOf, runToneMapper, sortNodeCards, toneMapper, versionLabels,
} from "./derive";
import type { PlanData } from "./use-plan-data";

export interface UsePlanGraphOptions {
  planId: string;
  /** ?run=<runId>：非空时画布按运行状态染色。 */
  overlayRunId: string;
  /** 历史版本回看：非空时阶段表也用快照里的，不看当前 phases 查询。 */
  viewing: number | null;
  data: PlanData;
  /** 选中态的唯一实例在父层；这里只读。 */
  selectedUid: string | null;
}

export function usePlanGraph({ planId, overlayRunId, viewing, data, selectedUid }: UsePlanGraphOptions) {
  const {
    plan, tasks, viewTasks, viewSnapshot, readOnly, errorUids, snapshotOk, criticalPath,
    phasesQuery, runTone, planNodes, planEdges, roleNames, team,
  } = data;

  const toneOf = toneMapper(errorUids, snapshotOk);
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

  /* ---------- 画布：节点 / 依赖 / 布局 ---------- */

  const [layoutDraft, setLayoutDraft] = useState<Record<string, Point>>({});
  // 左栏阶段折叠：默认全展开
  const [closedPhases, setClosedPhases] = useState<string[]>([]);
  /* 「工作流监视」里被点中的阶段卡（uid = stage:<columnKey>） */
  const [stageSel, setStageSel] = useState<string | null>(null);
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
  const savedNodeLayout = useMemo(() => filterNodeLayout(layout), [layout]);
  /* 编译出来的坐标是这张图的「正规排布」：六列一条线，列宽由后端定。
     没有它画布只能按 phaseIndex 自动铺，六个节点全挤在第一列竖着叠。 */
  const compiledLayout = useMemo(() => {
    const out: Record<string, Point> = {};
    planNodes.forEach((node) => {
      if (node.x == null || node.y == null) return;
      out[`node:${node.node_uid}`] = { x: node.x, y: node.y };
    });
    return out;
  }, [planNodes]);
  /* 优先级：用户拖过的位置 > 编译器排的列 > 画布的自动铺排。 */
  const nodeLayout = useMemo(
    () => ({ ...compiledLayout, ...savedNodeLayout }),
    [compiledLayout, savedNodeLayout],
  );
  /* 「工作流监视」是粗颗粒度视图：一张卡 = 一个阶段，卡只报完成度与聚合状态。
     细到任务、可拖拽连线的图在「编排图表」里。 */
  const stageCells = useMemo(() => buildStageCells(graphColumns), [graphColumns]);

  const stageNodes = useMemo<CanvasNode[]>(
    () => buildStageNodes(stageCells, { unit: "任务" }),
    [stageCells],
  );

  const stageEdges = useMemo<CanvasEdge[]>(() => buildStageLinks(graphColumns), [graphColumns]);

  /* 顶栏进度条与底栏状态行共用：全图完成数 / 总数 / 百分比 */
  const progress = useMemo(() => progressOf(graphColumns), [graphColumns]);

  /* 图例过滤只是「看图的视角」，纯前端状态，不落后端 */
  const [hiddenKinds, setHiddenKinds] = useState<PlanEdgeKind[]>([]);

  return {
    graphColumns,
    selected,
    selectedNodeUid,
    selectedNode,
    versionOf,
    layout,
    layoutRef,
    layoutDraft,
    setLayoutDraft,
    closedPhases,
    setClosedPhases,
    stageSel,
    setStageSel,
    railW,
    setRailW,
    lowerH,
    setLowerH,
    canvasFull,
    setCanvasFull,
    hiddenKinds,
    setHiddenKinds,
    openNodes,
    setOpenNodes,
    canvasNodes,
    canvasEdges,
    columnTasks,
    nodeOfTask,
    columnOfTask,
    nodeCards,
    orderedNodeCards,
    nodeEdges,
    graphEdges,
    graphFamilies,
    nodeLayout,
    stageCells,
    stageNodes,
    stageEdges,
    progress,
    toneOf,
    toneWithRun,
    readonlyTone,
  };
}

export type PlanGraph = ReturnType<typeof usePlanGraph>;
