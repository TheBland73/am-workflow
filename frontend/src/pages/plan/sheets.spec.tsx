/**
 * `PlanSheets` 的装配契约：本文件只回答「什么时候开哪个抽屉、props 怎么落到子组件、
 * 关闭事件接到谁」，不测五个抽屉内部的字段校验（那些属于各自组件的用例）。
 * 五个抽屉里 node 抽屉跳过：它内嵌的 RolePanel 自己 useQuery/useMutation 取数，
 * 没有 props 注入点，要测只能连 api 替身一起伪造 RoleCatalog 全量形状，超出「最小集」。
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import type { PlanHeader, PlanTask, PlanTaskVersion } from "../../api/types";
import { renderWithQuery } from "../../test/mocks";
import { PlanSheets, type PlanSheetsProps } from "./sheets";
import { draftOf } from "./version";

function makePlan(over: Partial<PlanHeader> = {}): PlanHeader {
  return {
    id: "p-1",
    product_name: "记账 App",
    source_type: "text",
    source_ref: "notes.md",
    status: "valid",
    model_id: 3,
    model_name: "deepseek-chat",
    error: null,
    run_id: null,
    created_at: "2026-01-02T03:04:05Z",
    updated_at: null,
    design_text: "原始设计正文",
    raw_output: null,
    sections: [
      { level: 1, title: "总览", line: 1, key: "s-1" },
      { level: 2, title: "需求", line: 12, key: "s-2" },
    ],
    ...over,
  };
}

function makeTask(over: Partial<PlanTask> = {}): PlanTask {
  return {
    id: 1,
    task_uid: "t-1",
    title: "写接口",
    description: "把账单接口写出来",
    deps: [],
    design_section: "需求",
    acceptance: ["能查到账单"],
    role_key: "dev",
    effort: "M",
    priority: "P1",
    order_index: 0,
    version: 4,
    version_label: "1.2.0",
    ...over,
  };
}

function makeVersion(over: Partial<PlanTaskVersion> = {}): PlanTaskVersion {
  return {
    version: 3,
    label: "1.1.0",
    task_uid: "t-1",
    title: "写接口",
    created_by: "user",
    note: "补了缓存",
    created_at: "2026-01-02T03:04:05Z",
    ...over,
  };
}

/** 43 个 prop 的完整骨架：每例只覆盖关心的几项，避免「构造不出来」变成不测的借口。 */
function makeProps(over: Partial<PlanSheetsProps> = {}): PlanSheetsProps {
  const plan = makePlan();
  return {
    sheet: "none",
    planId: "p-1",
    plan,
    tasks: [],
    snapshotVersion: 1,
    selected: null,
    selectedNodeUid: null,
    selectedNode: null,
    draft: null,
    busy: null,
    locked: false,
    confirmDelete: false,
    verUid: null,
    verPick: null,
    verCurrent: null,
    verItems: [],
    versionListLoading: false,
    versionListError: null,
    versionDetailLoading: false,
    versionDetailError: null,
    versionDetail: undefined,
    nodeTypes: [],
    nodeTypesLoading: false,
    nodeTypesError: null,
    roleNames: { byKey: new Map(), byType: new Map() },
    commitMode: "save",
    commitBudget: 500_000,
    commitReview: false,
    commitAccept: false,
    commitRunNodes: 3,
    commitValidBudget: true,
    commitPending: false,
    commitError: null,
    onClose: vi.fn(),
    onDraft: vi.fn(),
    onConfirmDelete: vi.fn(),
    onDelete: vi.fn(),
    onSave: vi.fn(),
    onCloseTask: vi.fn(),
    onPickTask: vi.fn(),
    onCommitMode: vi.fn(),
    onCommitBudget: vi.fn(),
    onCommitReview: vi.fn(),
    onCommitAccept: vi.fn(),
    onCommitSubmit: vi.fn(),
    onVerPick: vi.fn(),
    onCloseVersions: vi.fn(),
    ...over,
  };
}

/** rerender 会整棵树换掉，provider 得自己补回来。 */
function wrap(client: Parameters<typeof QueryClientProvider>[0]["client"], ui: React.ReactElement) {
  return <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
}

describe("PlanSheets 装配", () => {
  it("source：抽屉标题、来源元信息与章节索引都取自 plan", () => {
    renderWithQuery(<PlanSheets {...makeProps({ sheet: "source" })} />);

    const dialog = screen.getByRole("dialog", { name: "设计来源" });
    // 子标题走 SOURCE_LABEL，别在组件里再写一份中文
    expect(within(dialog).getByText("粘贴文本")).toBeInTheDocument();
    expect(within(dialog).getByText("notes.md")).toBeInTheDocument();
    expect(within(dialog).getByText("deepseek-chat")).toBeInTheDocument();
    expect(within(dialog).getByText("2 节")).toBeInTheDocument();
    expect(within(dialog).getByText("校验通过")).toBeInTheDocument();
    // 章节行：行号补三位、层级用 · 表示、右侧给 L{level}
    expect(within(dialog).getByText("001")).toBeInTheDocument();
    expect(within(dialog).getByText("012")).toBeInTheDocument();
    expect(within(dialog).getByText("· 需求")).toBeInTheDocument();
    expect(within(dialog).getByText("L2")).toBeInTheDocument();
    expect(within(dialog).getByText("原始设计正文")).toBeInTheDocument();
  });

  it("commit：save 模式不出现预算输入，切到 run 才出现并按 props 回填", () => {
    const base = makeProps({
      sheet: "commit",
      tasks: [makeTask(), makeTask({ id: 2, task_uid: "t-2", title: "写页面" })],
    });
    const view = renderWithQuery(<PlanSheets {...base} />);

    expect(screen.getByRole("dialog", { name: "提交计划" })).toBeInTheDocument();
    expect(screen.getByText("2 任务 · v1")).toBeInTheDocument();
    expect(screen.getByText("仅把当前快照标为已提交，不创建运行。")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).toBeNull();
    expect(screen.getByRole("button", { name: "保存快照" })).toBeEnabled();

    view.rerender(
      wrap(
        view.client,
        <PlanSheets {...base} commitMode="run" commitRunNodes={4} commitBudget={500_000} />,
      ),
    );

    expect(screen.getByRole("spinbutton")).toHaveValue(500_000);
    expect(screen.getByText(/运行时共 4 个节点 = 2 任务 \+ 1 起始/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "评审节点 +1" })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "提交并运行" })).toBeEnabled();
  });

  it("版本浮层夹在 overlay 之前、任务抽屉在 overlay 之后（顺序是契约，别挪）", () => {
    const overlayText = "运行态节点检视 OVERLAY";
    const task = makeTask();
    renderWithQuery(
      <PlanSheets
        {...makeProps({
          sheet: "task",
          selected: task,
          draft: draftOf(task),
          verUid: "t-1",
          verCurrent: task,
          verItems: [],
          overlay: <div data-testid="overlay">{overlayText}</div>,
        })}
      />,
    );

    const versionDialog = screen.getByRole("dialog", { name: "版本历史" });
    expect(screen.getByRole("dialog", { name: "编辑任务" })).toBeInTheDocument();
    // 两个抽屉的子标题都是「t-1 · 当前 v1.2.0」，必须限定在版本浮层里找
    expect(within(versionDialog).getByText("t-1 · 当前 v1.2.0")).toBeInTheDocument();
    expect(within(versionDialog).getByText("这条任务还没留过档。")).toBeInTheDocument();

    const text = document.body.textContent ?? "";
    const versionAt = text.indexOf("版本历史");
    const overlayAt = text.indexOf(overlayText);
    const taskAt = text.indexOf("编辑任务");
    expect(versionAt).toBeGreaterThanOrEqual(0);
    expect(overlayAt).toBeGreaterThan(versionAt);
    expect(taskAt).toBeGreaterThan(overlayAt);
  });

  it("task：busy 锁住保存，取消与头部关闭都只回调 onCloseTask", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onCloseTask = vi.fn();
    const task = makeTask();
    renderWithQuery(
      <PlanSheets
        {...makeProps({
          sheet: "task",
          selected: task,
          draft: draftOf(task),
          busy: "save",
          onClose,
          onCloseTask,
        })}
      />,
    );

    expect(screen.getByRole("button", { name: "保存中…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "删除任务" })).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "取消" }));
    expect(onCloseTask).toHaveBeenCalledTimes(1);
    // 编辑抽屉的关闭必须走 onCloseTask（还要丢草稿），不能顺手把整个抽屉栈关了
    expect(onClose).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "关闭" }));
    expect(onCloseTask).toHaveBeenCalledTimes(2);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("sheet=none 不渲染抽屉；遮罩、Esc、页脚关闭都接到 onClose", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const props = makeProps({ onClose });
    const view = renderWithQuery(<PlanSheets {...props} />);
    expect(screen.queryByRole("dialog")).toBeNull();

    view.rerender(wrap(view.client, <PlanSheets {...props} sheet="source" />));
    const dialog = screen.getByRole("dialog", { name: "设计来源" });
    const scrim = dialog.parentElement as HTMLElement;
    expect(scrim).toHaveClass("mc-scrim");

    fireEvent.mouseDown(scrim);
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);

    // 头部图标关闭 + 页脚按钮关闭，两个入口都得在
    const closes = screen.getAllByRole("button", { name: "关闭" });
    expect(closes).toHaveLength(2);
    await user.click(closes[1]);
    expect(onClose).toHaveBeenCalledTimes(3);
  });
});

