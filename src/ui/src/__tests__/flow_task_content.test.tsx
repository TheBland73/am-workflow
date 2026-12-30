import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { buildFlowDiagram } from "../modules/flow/diagram";
import { FlowDetail } from "../modules/flow/FlowWorkspace";
import { extractTaskMarkdown, parseTaskDocument, taskContentFor, taskDocumentFile, type FlowTaskDoc } from "../modules/flow/taskContent";
import type { FlowModel, FlowTask, FlowTicket } from "../modules/flow/model";
import type { GraphEdgeView, GraphNodeView } from "../core/run/graph-view";

afterEach(cleanup);

const TASK_DOC = [
  "---",
  "doc: task",
  "---",
  "# 任务拆分",
  "",
  "## Phase 1",
  "",
  "本阶段聚焦后端骨架。第一段说明。",
  "",
  "第二段补充说明。",
  "",
  "- [ ] T1.1 搭建可启动的后端骨架并实现认证接口 <!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01,TC-06; allowed-files: backend/app.py, backend/db.py; retry-limit: 3; scope: 后端骨架与认证 -->",
  "- [ ] T1.2 编写认证接口测试 <!-- id: T1.2; kind: test-code; deps: T1.1; allowed-files: tests/test_auth.py; retry-limit: 2 -->",
  "",
  "## Phase 2",
  "",
  "- [ ] T2.1 实现前端页面 <!-- id: T2.1; kind: coding; deps: T1.2; -->",
  "",
  "## 附录",
  "",
  "不属于任务说明的散文。",
].join("\n");

function modelWith(task: FlowTask, tickets: FlowTicket[] = []): FlowModel {
  const nodes: GraphNodeView[] = [
    { id: "N_start", type: "start", typeRaw: "start", typeRecognized: true, label: "Start", role: null, ticketKind: null, raw: {} },
    { id: "N_code", type: "execute", typeRaw: "execute", typeRecognized: true, label: "Code", role: "coder", ticketKind: null, raw: {} },
    { id: "N_end", type: "end", typeRaw: "end", typeRecognized: true, label: "End", role: null, ticketKind: null, raw: {} },
  ];
  const edges: GraphEdgeView[] = [
    { from: "N_start", to: "N_code", condition: null, raw: {} },
    { from: "N_code", to: "N_end", condition: null, raw: {} },
  ];
  return {
    source: "graph",
    nodes,
    nodeStatuses: {},
    edges,
    tasks: [task],
    tickets,
    attempts: [],
    tree: [],
    counts: { nodes: 3, edges: 2, tasks: 1, tickets: tickets.length, attempts: 0 },
    warnings: [],
  };
}

function doneState() {
  return { state: "known" as const, value: "DONE", raw: "DONE", display: "完成" };
}

function codingTask(overrides: Partial<FlowTask> = {}): FlowTask {
  return {
    id: "T1.1",
    title: "T1.1",
    phase: "1",
    kind: "coding",
    deps: [],
    allowedFiles: ["backend/app.py", "backend/db.py"],
    anchors: [],
    status: doneState(),
    raw: {
      kind: "coding",
      anchors: { design_section: "1", test_cases: ["TC-01", "TC-06"] },
      allowed_files: ["backend/app.py", "backend/db.py"],
      retry_limit: 3,
    },
    ...overrides,
  };
}

describe("task document content", () => {
  it("parses task.md items, metadata and the prose under each phase heading", () => {
    const docs = parseTaskDocument(TASK_DOC);
    expect(docs.map((doc) => doc.id)).toEqual(["T1.1", "T1.2", "T2.1"]);
    const first = docs[0]!;
    expect(first.title).toBe("搭建可启动的后端骨架并实现认证接口");
    expect(first.phase).toBe("1");
    expect(first.kind).toBe("coding");
    expect(first.playbook).toBe("coding.v1");
    expect(first.scope).toBe("后端骨架与认证");
    expect(first.deps).toEqual([]);
    expect(first.designSection).toBe("1");
    expect(first.testCases).toEqual(["TC-01", "TC-06"]);
    expect(first.allowedFiles).toEqual(["backend/app.py", "backend/db.py"]);
    expect(first.retryLimit).toBe(3);
    expect(first.notes).toEqual(["本阶段聚焦后端骨架。第一段说明。", "第二段补充说明。"]);

    const second = docs[1]!;
    expect(second.kind).toBe("test-code");
    expect(second.playbook).toBe("test-code.v1");
    expect(second.deps).toEqual(["T1.1"]);
    expect(second.notes).toHaveLength(2);

    const third = docs[2]!;
    expect(third.phase).toBe("2");
    expect(third.deps).toEqual(["T1.2"]);
    expect(third.notes).toEqual([]);
  });

  it("falls back to run records when task.md has no entry for the task", () => {
    const task = codingTask({ id: "T3.3", title: "T3.3", raw: { kind: "coding", anchors: { design_section: 2, test_cases: ["TC-09"] }, allowed_files: ["web/app.js"], retry_limit: 2 } });
    const fromRecord = taskContentFor(task, []);
    expect(fromRecord.fromDocument).toBe(false);
    expect(fromRecord.title).toBeNull();
    expect(fromRecord.kind).toBe("coding");
    expect(fromRecord.playbook).toBe("coding.v1");
    expect(fromRecord.designSection).toBe("2");
    expect(fromRecord.testCases).toEqual(["TC-09"]);
    expect(fromRecord.allowedFiles).toEqual(["web/app.js"]);
    expect(fromRecord.retryLimit).toBe(2);
    expect(fromRecord.notes).toEqual([]);

    const docs: readonly FlowTaskDoc[] = parseTaskDocument(TASK_DOC);
    const fromDoc = taskContentFor(task, docs);
    expect(fromDoc.fromDocument).toBe(false);
    const t11 = taskContentFor(codingTask(), docs);
    expect(t11.fromDocument).toBe(true);
    expect(t11.title).toBe("搭建可启动的后端骨架并实现认证接口");
    expect(t11.scope).toBe("后端骨架与认证");
    expect(t11.testCases).toEqual(["TC-01", "TC-06"]);
    expect(t11.notes).toHaveLength(2);
  });

  it("binds the shared task.md as a previewable document file for one task", () => {
    const file = taskDocumentFile("T1.1");
    expect(file.path).toBe("artifacts/task.md");
    expect(file.kind).toBe("doc");
    expect(file.label).toBe("任务拆分");
    expect(file.taskIds).toEqual(["T1.1"]);
    expect(file.previewable).toBe(true);
  });

  it("extracts only the selected task's slice of task.md", () => {
    const slice = extractTaskMarkdown(TASK_DOC, "T1.2");
    expect(slice).not.toBeNull();
    expect(slice).toContain("## Phase 1");
    expect(slice).toContain("- [ ] T1.2 编写认证接口测试");
    expect(slice).toContain("本阶段聚焦后端骨架。第一段说明。");
    expect(slice).not.toContain("T1.1 搭建");
    expect(slice).not.toContain("T2.1");
    expect(slice).not.toContain("# 任务拆分");
    expect(slice).not.toContain("doc: task");

    const second = extractTaskMarkdown(TASK_DOC, "T2.1");
    expect(second).toContain("## Phase 2");
    expect(second).toContain("- [ ] T2.1 实现前端页面");
    expect(second).not.toContain("T1.2 编写认证接口测试");
    expect(second).not.toContain("本阶段聚焦后端骨架");
    expect(second).not.toContain("不属于任务说明的散文");

    expect(extractTaskMarkdown(TASK_DOC, "T9.9")).toBeNull();
    expect(extractTaskMarkdown("", "T1.1")).toBeNull();
  });

  it("matches the extracted task by its metadata id rather than the leading checkbox id", () => {
    const doc = [
      "## Phase 1",
      "",
      "- [ ] T9.9 真实条目 <!-- id: T1.5; kind: coding; -->",
      "",
      "- [ ] T1.6 另一条 <!-- id: T9.9; kind: coding; -->",
    ].join("\n");
    const slice = extractTaskMarkdown(doc, "T1.5");
    expect(slice).toContain("T9.9 真实条目 <!-- id: T1.5");
    expect(slice).not.toContain("另一条");
  });
});

describe("task detail content", () => {
  const longNotes = "本阶段聚焦后端骨架，覆盖认证、数据库与种子数据。".repeat(14);
  const markdown = [
    "## Phase 1",
    "",
    longNotes,
    "",
    "- [ ] T1.1 搭建可启动的后端骨架并实现认证接口 <!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01,TC-06; allowed-files: backend/app.py, backend/db.py; retry-limit: 3; scope: 后端骨架与认证 -->",
    "",
    "## Phase 2",
    "",
    "- [ ] T2.1 实现前端页面 <!-- id: T2.1; kind: coding; deps: T1.1; -->",
  ].join("\n");

  it("shows the task's real title, scope, anchors, notes and bound files after loading task.md", async () => {
    const ticket: FlowTicket = {
      id: "t1", taskId: "T1.1", attemptNo: 1, nodeId: "N_code", role: "coder", executor: null, kind: "attempt", status: doneState(), raw: {},
    };
    const model = modelWith(codingTask(), [ticket]);
    const diagram = buildFlowDiagram(model);
    const loadFile = vi.fn(async (path: string) => (
      path === "artifacts/task.md" ? { ok: true as const, content: markdown } : { ok: false as const, message: "not found" }
    ));
    const { container, findByRole } = render(
      <FlowDetail
        model={model}
        diagram={diagram}
        selectedRequested="T1.1"
        selectedCanonical="T1.1"
        selectedKind="task"
        onSelect={() => {}}
        loadFile={loadFile}
      />,
    );

    await waitFor(() => {
      expect(container.querySelector(".flow-detail-title")?.textContent).toContain("搭建可启动的后端骨架并实现认证接口");
    });
    const content = container.querySelector('[data-detail-block="content"]')!;
    expect(content.textContent).toContain("阶段说明");
    expect(content.querySelector('[data-fact="scope"]')?.textContent).toBe("范围后端骨架与认证");
    expect(content.querySelector('[data-fact="kind"]')?.textContent).toBe("类型coding · coding.v1");
    expect(content.querySelector('[data-fact="design"]')?.textContent).toBe("设计章节1");
    expect(content.querySelector('[data-fact="tests"]')?.textContent).toContain("TC-01");
    expect(content.querySelector('[data-fact="tests"]')?.textContent).toContain("TC-06");
    expect(content.querySelector('[data-fact="retry"]')?.textContent).toBe("重试上限3");
    expect(content.querySelector('[data-fact="allowed"]')?.textContent).toBe("允许改动2 个文件");
    const notes = content.querySelector('[data-task-notes="true"]');
    expect(notes?.textContent).toContain(longNotes);
    expect(notes?.querySelector(".flow-task-notes-body")?.classList.contains("is-clamped")).toBe(true);
    const toggle = await findByRole("button", { name: "展开说明" });
    fireEvent.click(toggle);
    expect(notes?.querySelector(".flow-task-notes-body")?.classList.contains("is-clamped")).toBe(false);
    expect(toggle.textContent).toBe("收起说明");

    expect(container.querySelector('[data-detail-block="dependencies"]')).not.toBeNull();
    expect(container.querySelector('[data-detail-block="nodes"]')?.textContent).toContain("Code");
    const taskDoc = container.querySelector('.flow-file[data-file-path="artifacts/task.md"]');
    expect(taskDoc).not.toBeNull();
    expect(taskDoc?.textContent).toContain("任务拆分");

    fireEvent.click(taskDoc as Element);
    await waitFor(() => {
      expect(container.querySelector('[data-file-preview="artifacts/task.md"]')?.textContent).toContain(longNotes);
    });
    const preview = container.querySelector('[data-file-preview="artifacts/task.md"]')!;
    expect(preview.textContent).toContain("运行产物 · 仅显示 T1.1");
    expect(preview.querySelector(".flow-file-preview-body")?.textContent).toContain("- [ ] T1.1 搭建可启动的后端骨架并实现认证接口");
    expect(preview.textContent).not.toContain("T2.1");
    expect(loadFile).toHaveBeenCalledWith("artifacts/task.md");
  });

  it("previews only the clicked task's slice of task.md", async () => {
    const task = codingTask({
      id: "T1.2",
      title: "T1.2",
      deps: ["T1.1"],
      allowedFiles: ["tests/test_auth.py"],
      raw: { kind: "test-code", anchors: {}, allowed_files: ["tests/test_auth.py"], retry_limit: 2 },
    });
    const model = modelWith(task);
    const diagram = buildFlowDiagram(model);
    const markdown = [
      "---",
      "doc_id: task",
      "---",
      "",
      "## Phase 1",
      "",
      "- [ ] T1.1 搭建可启动的后端骨架并实现认证接口 <!-- id: T1.1; kind: coding; deps: -; -->",
      "",
      "## Phase 2",
      "",
      "- [ ] T1.2 编写认证接口测试 <!-- id: T1.2; kind: test-code; deps: T1.1; allowed-files: tests/test_auth.py; retry-limit: 2 -->",
      "",
      "## Phase 3",
      "",
      "- [ ] T2.1 实现前端页面 <!-- id: T2.1; kind: coding; deps: T1.2; -->",
    ].join("\n");
    const loadFile = vi.fn(async () => ({ ok: true as const, content: markdown }));
    const { container } = render(
      <FlowDetail
        model={model}
        diagram={diagram}
        selectedRequested="T1.2"
        selectedCanonical="T1.2"
        selectedKind="task"
        onSelect={() => {}}
        loadFile={loadFile}
      />,
    );
    await waitFor(() => {
      expect(container.querySelector(".flow-detail-title")?.textContent).toContain("编写认证接口测试");
    });
    fireEvent.click(container.querySelector('.flow-file[data-file-path="artifacts/task.md"]') as Element);
    await waitFor(() => {
      expect(container.querySelector('[data-file-preview="artifacts/task.md"]')?.textContent).toContain("编写认证接口测试");
    });
    const preview = container.querySelector('[data-file-preview="artifacts/task.md"]')!;
    expect(preview.textContent).toContain("运行产物 · 仅显示 T1.2");
    expect(preview.querySelector(".flow-file-preview-body")?.textContent).toBe([
      "## Phase 2",
      "",
      "- [ ] T1.2 编写认证接口测试 <!-- id: T1.2; kind: test-code; deps: T1.1; allowed-files: tests/test_auth.py; retry-limit: 2 -->",
    ].join("\n"));
    expect(preview.textContent).not.toContain("搭建可启动");
    expect(preview.textContent).not.toContain("实现前端页面");
    expect(preview.textContent).not.toContain("doc_id: task");
  });

  it("keeps run-record fields and explains the fallback when task.md is missing or lacks the task", async () => {
    const model = modelWith(codingTask());
    const diagram = buildFlowDiagram(model);
    const failing = vi.fn(async () => ({ ok: false as const, message: "文件不存在" }));
    const first = render(
      <FlowDetail
        model={model}
        diagram={diagram}
        selectedRequested="T1.1"
        selectedCanonical="T1.1"
        selectedKind="task"
        onSelect={() => {}}
        loadFile={failing}
      />,
    );
    await waitFor(() => {
      expect(first.container.querySelector('[data-detail-block="content"]')?.textContent).toContain("任务文档读取失败（文件不存在）");
    });
    expect(first.container.querySelector('[data-detail-block="content"]')?.textContent).toContain("TC-01");
    expect(first.container.querySelector('[data-detail-block="files"]')).not.toBeNull();
    cleanup();

    const withoutEntry = vi.fn(async () => ({ ok: true as const, content: "## Phase 1\n\n- [ ] T1.9 别的任务 <!-- id: T1.9; kind: coding; -->" }));
    const second = render(
      <FlowDetail
        model={model}
        diagram={diagram}
        selectedRequested="T1.1"
        selectedCanonical="T1.1"
        selectedKind="task"
        onSelect={() => {}}
        loadFile={withoutEntry}
      />,
    );
    await waitFor(() => {
      expect(second.container.querySelector('[data-detail-block="content"]')?.textContent).toContain("任务拆分文档中没有「T1.1」的条目");
    });
    expect(second.container.querySelector('[data-detail-block="content"]')?.textContent).toContain("TC-01");

    const docFile = second.container.querySelector('.flow-file[data-file-path="artifacts/task.md"]');
    expect(docFile).not.toBeNull();
    fireEvent.click(docFile as Element);
    await waitFor(() => {
      expect(second.container.querySelector('[data-file-preview="artifacts/task.md"]')?.textContent).toContain("任务拆分文档中没有「T1.1」的条目。");
    });
    expect(second.container.querySelector(".flow-file-preview-body")).toBeNull();
  });
});
