/** 计划页的事件编排层：画布 / 抽屉 / 选中 / 任务编辑的父层回调。
 *
 *  为什么搬出页面：PlanPage.tsx 只剩「状态 + 派生 + JSX」之后，最大的
 *  一块就是这些回调本身。它们只做编排——读当前 render 的派生值、调 setter、
 *  调 api、按顺序通知父层刷新——不持有任何 state / ref，也不订阅任何东西。
 *
 *  红线（与 use-plan-mutations 同一套）：
 *  - `selectedUid` / `draft` / `sheet` / `note` / `locked` / `undoStack` / timer ref
 *    的唯一实例仍在 PlanPage.tsx，这里只收 setter、当前值与回调；
 *  - `notify` / `refreshAll` / `scheduleValidate` 由父层注入，提示条文案不搬家；
 *    `PlanKeys` / `invalidate` 直接 import 同目录的 query-keys.ts；
 *  - `subscribePlan`、`flushGenText`、undo 的 keydown 监听仍留在父层。
 */

import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { QueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type {
  PlanEdge,
  PlanEdgeKind,
  PlanEdges,
  PlanHeader,
  PlanNode,
  PlanNodes,
  PlanTask,
} from "../../api/types";
import { type NodeEditPatch, type Point } from "../../ui/mac/graph/plan-canvas";
import { stageKeyOf } from "../../ui/mac/graph/stage-view";
import { clamp, writeSize } from "../../ui/mac/split";
import { withLayoutStamp } from "./format";
import { PlanKeys, invalidate } from "./query-keys";
import type { SheetKind } from "./sheet";
import { type Draft, draftOf } from "./version";
import type { UndoEntry } from "./use-undo";

export interface UsePlanHandlersOptions {
  planId: string;
  plan: PlanHeader | null;
  tasks: PlanTask[];
  selected: PlanTask | null;
  draft: Draft | null;
  sheet: SheetKind;
  locked: boolean;
  readOnly: boolean;
  overlayRunId: string;
  layout: Record<string, Point>;
  /** 撤销拖动时要拿「按下前」的坐标；ref 的唯一实例仍在父层。 */
  layoutRef: MutableRefObject<Record<string, Point>>;
  planEdges: PlanEdge[];
  planNodes: PlanNode[];
  taskFingerprint: string;
  client: QueryClient;
  /** 顶部提示条：文案与 timer 都归父层，这里只决定何时提示。 */
  notify: (tone: "ok" | "bad", text: string) => void;
  refreshAll: () => void;
  scheduleValidate: () => void;
  pushUndo: (entry: UndoEntry) => void;
  saveLayout: (positions: Record<string, Point>) => void;
  refetchNodes: () => Promise<unknown>;

  setSelectedUid: Dispatch<SetStateAction<string | null>>;
  setInspectUid: Dispatch<SetStateAction<string | null>>;
  setSheet: Dispatch<SetStateAction<SheetKind>>;
  setDraft: Dispatch<SetStateAction<Draft | null>>;
  setConfirmDelete: Dispatch<SetStateAction<boolean>>;
  setDepPick: Dispatch<SetStateAction<string>>;
  setVerUid: Dispatch<SetStateAction<string | null>>;
  setVerPick: Dispatch<SetStateAction<number | null>>;
  setAssignUid: Dispatch<SetStateAction<string | null>>;
  setTeamPanelOpen: Dispatch<SetStateAction<boolean>>;
  setOpenNodes: Dispatch<SetStateAction<string[]>>;
  setRailW: Dispatch<SetStateAction<number>>;
  setLowerH: Dispatch<SetStateAction<number>>;
  setClosedPhases: Dispatch<SetStateAction<string[]>>;
  setStageSel: Dispatch<SetStateAction<string | null>>;
  setHiddenKinds: Dispatch<SetStateAction<PlanEdgeKind[]>>;
  setCommitBudget: Dispatch<SetStateAction<number>>;
  setCommitMode: Dispatch<SetStateAction<"save" | "run">>;
  setLayoutDraft: Dispatch<SetStateAction<Record<string, Point>>>;
  setBusy: Dispatch<SetStateAction<string | null>>;
}

export function usePlanHandlers({
  planId,
  plan,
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
  saveLayout,
  refetchNodes,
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
}: UsePlanHandlersOptions) {
  function toggleNode(uid: string) {
    const key = uid.startsWith("node:") ? uid.slice(5) : uid;
    setOpenNodes((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
    );
  }

  /* 新建的节点默认落在 agent.task；建完直接把抽屉打开，类型选择器就在最上面，
     省得再点一次卡片才知道新节点是什么类型。 */
  async function addNode() {
    const node = await api.createPlanNode(planId, { name: "新节点" });
    await refetchNodes();
    setSelectedUid(`node:${node.node_uid}`);
    setSheet("node");
  }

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
      invalidate(client, PlanKeys.edges(planId));
      refreshAll();
      scheduleValidate();
    } catch (error) {
      if (before) client.setQueryData(cacheKey, before);
      notify("bad", `删除连线失败：${(error as Error).message}`);
      invalidate(client, PlanKeys.edges(planId));
    }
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
      invalidate(client, PlanKeys.nodes(planId), PlanKeys.plan(planId), PlanKeys.phases(planId));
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
      invalidate(client, PlanKeys.taskVersions(planId));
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
    saveLayout(withLayoutStamp(next));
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

  return {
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
  };
}

/** 页面级事件编排的类型：PlanBody / PlanPage 都按它取句柄，不再重复形状。 */
export type PlanHandlers = ReturnType<typeof usePlanHandlers>;
