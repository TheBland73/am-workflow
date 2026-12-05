/** 计划页的五个抽屉：源文件 / 提交 / 版本历史 / 节点 / 任务。
 *
 *  打开条件、选中对象与提交表单都留在 PlanPage（sheet / draft / verUid 这些是单实例状态，
 *  mutation 与查询也在父层），这里只按「什么时候该开哪个」装配子组件：
 *  props 显式传入，回调由父层给，本文件不取数、不改数据。
 */
import type { ReactNode } from "react";

import type {
  NodeType,
  PlanHeader,
  PlanNode,
  PlanTask,
  PlanTaskVersion,
  PlanTaskVersionDetail,
} from "../../api/types";
/* 引入顺序沿用 PlanPage 原来的逐个 import 顺序：CSS 按模块首次求值顺序拼接。 */
import { SourceSheet } from "./source-sheet";
import { CommitSheet } from "./commit-sheet";
import { VersionSheet } from "./version-sheet";
import { NodeSheet } from "./node-sheet";
import { TaskSheet } from "./task-sheet";
import type { SheetKind } from "./sheet";
import type { Draft } from "./version";
import type { RoleNames } from "./derive";

export interface PlanSheetsProps {
  sheet: SheetKind;
  planId: string;
  plan: PlanHeader;
  tasks: PlanTask[];
  snapshotVersion: number;
  selected: PlanTask | null;
  selectedNodeUid: string | null;
  selectedNode: PlanNode | null;
  draft: Draft | null;
  busy: string | null;
  locked: boolean;
  confirmDelete: boolean;
  /* 版本历史浮层 */
  verUid: string | null;
  verPick: number | null;
  verCurrent: PlanTask | null;
  verItems: PlanTaskVersion[];
  versionListLoading: boolean;
  versionListError: string | null;
  versionDetailLoading: boolean;
  versionDetailError: string | null;
  versionDetail: PlanTaskVersionDetail | undefined;
  /* 节点抽屉（只读：类型、角色、挂载任务） */
  nodeTypes: readonly NodeType[];
  roleNames: RoleNames;
  nodeTypesLoading: boolean;
  nodeTypesError: string | null;
  /* 提交抽屉 */
  commitMode: "save" | "run";
  commitBudget: number;
  commitReview: boolean;
  commitAccept: boolean;
  commitRunNodes: number;
  commitValidBudget: boolean;
  commitPending: boolean;
  commitError: string | null;
  /* 回调 */
  onClose: () => void;
  onDraft: (draft: Draft) => void;
  onConfirmDelete: () => void;
  onDelete: () => void;
  onSave: () => void;
  onCloseTask: () => void;
  /** 抽屉里点任务：跳到左侧任务栏并定位。 */
  onPickTask: (uid: string) => void;
  onCommitMode: (mode: "save" | "run") => void;
  onCommitBudget: (budget: number) => void;
  onCommitReview: (on: boolean) => void;
  onCommitAccept: (on: boolean) => void;
  onCommitSubmit: () => void;
  onVerPick: (version: number) => void;
  onCloseVersions: () => void;
  /** 夹在版本浮层与结构抽屉之间的浮层（运行态节点检视），位置固定，别挪。 */
  overlay?: ReactNode;
}

export function PlanSheets({
  sheet, planId, plan, tasks, snapshotVersion, selected, selectedNodeUid, selectedNode,
  draft, busy, locked, confirmDelete,
  verUid, verPick, verCurrent, verItems, versionListLoading, versionListError,
  versionDetailLoading, versionDetailError, versionDetail,
  nodeTypes, roleNames, nodeTypesLoading, nodeTypesError,
  commitMode, commitBudget, commitReview, commitAccept, commitRunNodes, commitValidBudget,
  commitPending, commitError,
  onClose, onDraft, onConfirmDelete, onDelete, onSave, onCloseTask, onPickTask,
  onCommitMode, onCommitBudget, onCommitReview, onCommitAccept, onCommitSubmit,
  onVerPick, onCloseVersions, overlay,
}: PlanSheetsProps) {
  return (
    <>
      {/* ---------- 抽屉：源文件 / 提交 / 版本 ---------- */}
      {sheet === "source" ? <SourceSheet plan={plan} onClose={onClose} /> : null}

      {sheet === "commit" ? (
        <CommitSheet
          taskCount={tasks.length}
          snapshotVersion={snapshotVersion}
          mode={commitMode}
          onMode={onCommitMode}
          budget={commitBudget}
          onBudget={onCommitBudget}
          review={commitReview}
          onReview={onCommitReview}
          accept={commitAccept}
          onAccept={onCommitAccept}
          runNodes={commitRunNodes}
          validBudget={commitValidBudget}
          submitting={commitPending}
          error={commitError}
          onSubmit={onCommitSubmit}
          onClose={onClose}
        />
      ) : null}

      {verUid ? (
        <VersionSheet
          taskUid={verUid}
          current={verCurrent}
          items={verItems}
          pick={verPick}
          onPick={onVerPick}
          listLoading={versionListLoading}
          listError={versionListError}
          detailLoading={versionDetailLoading}
          detailError={versionDetailError}
          detail={versionDetail}
          onClose={onCloseVersions}
        />
      ) : null}

      {overlay}

      {/* ---------- 抽屉：节点 / 任务 ---------- */}
      {sheet === "node" && selectedNodeUid ? (
        <NodeSheet
          nodeUid={selectedNodeUid}
          node={selectedNode}
          types={nodeTypes}
          tasks={tasks}
          roleName={roleNameOf(selectedNode, roleNames)}
          onPick={onPickTask}
          onClose={onClose}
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
          onDraft={onDraft}
          onConfirmDelete={onConfirmDelete}
          onDelete={onDelete}
          onSave={onSave}
          onClose={onCloseTask}
        />
      ) : null}
    </>
  );
}

/** 节点详情里显示的角色名：显式覆盖的优先，跟随类型时也报确定的角色名。 */
function roleNameOf(node: PlanNode | null | undefined, names: RoleNames) {
  const key = node?.role_key;
  if (!key) return null;
  return names.byKey.get(key) ?? key;
}

