/** 计划页正文：左栏阶段树 + 视图切换条 + 四个 tab + 底部活动区 + 团队面板。
 *
 *  为什么搬出页面：这一段是纯装配 —— 每个子组件都要七八个 prop，而页面本身
 *  已经只剩「取数 → 传值」，再往下压一层就只剩字符串拼接了。搬到独立组件的好处是
 *  它自己声明「我到底需要哪些值」，页面提交时不必再替它记 60 个 prop 的来历。
 *
 *  红线（与工单一致）：
 *  - 不 subset 状态：`tab` / `locked` / `selectedUid` / `restoreTarget` / 团队面板开关
 *    仍由父层持有（usePlanHandlers 与 PlanSheets 也在读它们），这里只收 setter。
 *  - 只有「本组件内才会用到的两个开关」下沉到这里：`focusSection`（视图条的聚焦提示）
 *    与 `showAllActivity`（活动区展开）。它们没有第二个读者。
 *  - `PlanTeamPanel` 必须从本文件引入：它带来的 team.css 要落在节点选择器 / 角色面板之后，
 *    父层只要保证 `./plan-body` 在 `./plan/sheets` 之后 import 即可（CSS 产物顺序不变）。
 */

import { useState } from "react";

import { Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { PlanTeamPanel } from "../../ui/mac/team/plan-team-panel";
import type { CanvasLinkResult } from "../../ui/mac/graph/canvas/types";
import { type PlanTab } from "./columns";
import { FlowTab } from "./flow-tab";
import { GraphTab } from "./graph-tab";
import { PlanDock } from "./plan-dock";
import { PlanRail } from "./rail";
import { ActivityTab } from "./activity-tab";
import { TasksTab } from "./tasks-tab";
import { PlanViewBar } from "./view-bar";
import type { PlanActions } from "./use-plan-mutations";
import type { PlanData } from "./use-plan-data";
import type { PlanGraph } from "./use-plan-graph";
import type { PlanHandlers } from "./use-plan-handlers";
import type { PlanStream } from "./use-plan-stream";

export interface PlanBodyUi {
  tab: PlanTab;
  onTab: (tab: PlanTab) => void;
  locked: boolean;
  selectedUid: string | null;
  restoreTarget: number | null;
  onRestoreTarget: (version: number | null) => void;
  teamPanelOpen: boolean;
  assignUid: string | null;
  onAssignUid: (uid: string | null) => void;
  onSelectUid: (uid: string) => void;
  onCloseTeam: () => void;
  notify: (tone: "ok" | "bad", text: string) => void;
}

export interface PlanBodyProps {
  planId: string;
  data: PlanData;
  graph: PlanGraph;
  stream: PlanStream;
  actions: PlanActions;
  handlers: PlanHandlers;
  /** 连线结果（新签名）：带 ok / reason，页面据此出提示与乐观上图。 */
  onLinkResult?: (result: CanvasLinkResult) => void;
  /** @deprecated 由 onLinkResult 取代；父层还没迁移时可以只给这一条。
      连线的判因与提示在 usePlanRefresh 里，和刷新链同源，单独传。 */
  connectNodes: (from: string, to: string) => void;
  /** ?run=<runId>：非空时画布才挂运行徽标。 */
  overlayRunId: string;
  /** 撤销栈（useUndo）只在画布头部用到两个值。 */
  undo: { undoCount: number; undoLast: () => Promise<void> };
  ui: PlanBodyUi;
}

export function PlanBody({
  planId, data, graph, stream, actions, handlers, onLinkResult, connectNodes, overlayRunId, undo, ui,
}: PlanBodyProps) {
  /* 视图条里的「聚焦某节点」提示与活动区展开：只有本组件内联的这两个子面板读它们。 */
  const [focusSection, setFocusSection] = useState<string | null>(null);
  const [showAllActivity, setShowAllActivity] = useState(false);

  const { plan, tasks, empty, activityItems, snapshotRows, activityQuery, snapshotsQuery } = data;
  const {
    graphColumns, versionOf, railW, closedPhases, lowerH, canvasFull, hiddenKinds,
    stageNodes, stageEdges, canvasNodes, canvasEdges, orderedNodeCards, graphEdges,
    graphFamilies, nodeLayout, stageSel, progress, setLayoutDraft, setCanvasFull,
  } = graph;
  const activityVisible = showAllActivity ? activityItems : activityItems.slice(0, 8);

  return (
    <div className="mc-plan-body">
      <PlanRail
        width={railW}
        onResize={handlers.handleRailResize}
        donePct={progress.donePct}
        doneCount={progress.doneCount}
        taskCount={tasks.length}
        empty={empty}
        columns={graphColumns}
        closedPhases={closedPhases}
        onTogglePhase={handlers.handleTogglePhase}
        selectedUid={ui.selectedUid}
        versionOf={versionOf}
        onPick={handlers.pickTask}
        onOpenVersions={handlers.openTaskVersions}
      />

      <div className="mc-plan-left">
        <PlanViewBar
          tab={ui.tab}
          onTab={ui.onTab}
          stageCount={stageNodes.length}
          activityCount={data.changelogItems.length}
          nodeCount={canvasNodes.length}
          edgeCount={canvasEdges.length}
          stageEdgeCount={stageEdges.length}
          focused={Boolean(focusSection)}
          onClearFocus={() => setFocusSection(null)}
          onResetLayout={() => {
            setLayoutDraft({});
            actions.saveLayout.mutate({});
          }}
          locked={ui.locked}
        />

        {plan?.error ? (
          <div className="mc-plan-errbar">
            <Icon name="alert" size={13} />
            <span><b>错误</b>{plan?.error}</span>
          </div>
        ) : null}

        {/* ---------- 任务 ---------- */}
        {ui.tab === "tasks" ? (
          <TasksTab
            empty={empty}
            columns={graphColumns}
            selectedUid={ui.selectedUid}
            versionOf={versionOf}
            onPick={handlers.pickTask}
            onOpenVersions={handlers.openTaskVersions}
          />
        ) : null}

        {/* ---------- 活动：变更日志 ---------- */}
        {ui.tab === "activity" ? (
          <ActivityTab
            items={data.changelogItems}
            error={data.changelogQuery.error ? String(data.changelogQuery.error.message ?? data.changelogQuery.error) : null}
            loading={data.changelogQuery.isLoading}
            runId={plan?.run_id ?? null}
          />
        ) : null}

        {/* ---------- 流程 ---------- */}
        {ui.tab === "flow" ? (
          <FlowTab
            empty={empty}
            nodes={stageNodes}
            edges={stageEdges}
            selected={stageSel}
            onSelect={handlers.handleStageSelect}
          />
        ) : null}

        {/* ---------- 画布 ---------- */}
        {ui.tab === "graph" ? (
          <>
            <GraphTab
              genText={stream.genText}
              streamRef={stream.streamRef}
              empty={empty}
              locked={ui.locked}
              onGenerate={() => actions.generate.mutate()}
              generatingBusy={actions.generate.isPending}
              families={graphFamilies}
              hiddenKinds={hiddenKinds}
              onToggleKind={handlers.handleToggleKind}
              nodeCount={orderedNodeCards.length}
              edgeCount={graphEdges.length}
              canvasFull={canvasFull}
              onToggleFull={() => setCanvasFull((value) => !value)}
              nodes={orderedNodeCards}
              edges={graphEdges}
              runBadges={overlayRunId ? data.runBadges : undefined}
              positions={nodeLayout}
              selectedId={ui.selectedUid}
              onSelect={handlers.handleNodeSelect}
              onOpen={handlers.handleNodeOpen}
              onTaskOpen={handlers.openTaskByUid}
              onMove={handlers.handleNodeMove}
              onLinkResult={onLinkResult ?? ((result: CanvasLinkResult) => connectNodes(result.from, result.to))}
              onConnect={connectNodes}
              onEdgeDelete={handlers.removeGraphEdge}
              onNodesDelete={handlers.deleteNodes}
              onAddNode={handlers.addNode}
              nodeTypes={data.nodeTypesQuery.data?.items ?? []}
              readonly={ui.locked}
              undoCount={undo.undoCount}
              onUndo={() => void undo.undoLast()}
              compiling={actions.compileGraph.isPending}
              onCompile={() => actions.compileGraph.mutate()}
              onResizeLower={handlers.handleLowerResize}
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
              snapshotVersion={data.snapshot?.version ?? 0}
              restoreTarget={ui.restoreTarget}
              onRestoreTarget={ui.onRestoreTarget}
              onRestore={(version) => actions.restore.mutate(version)}
              restoring={actions.restore.isPending}
              locked={ui.locked}
            />
          </>
        ) : null}
      </div>

      {/* 团队配置面板：宽覆盖层，左表右体检。从 session 入口打开时不定位节点，
          面板内点行才通过 onTargetChange 把选中回写到画布。 */}
      {ui.teamPanelOpen ? (
        <PlanTeamPanel
          planId={planId}
          planName={plan?.product_name ?? ""}
          readOnly={ui.locked}
          targetUid={ui.assignUid}
          onTargetChange={(uid) => {
            ui.onAssignUid(uid);
            if (uid) ui.onSelectUid(`node:${uid}`);
          }}
          onClose={ui.onCloseTeam}
          onNotice={(tone, text) => ui.notify(tone, text)}
        />
      ) : null}
    </div>
  );
}
