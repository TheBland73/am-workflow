import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FlowNodeFiles } from "../modules/flow/FlowFiles.tsx";
import { FlowDetail } from "../modules/flow/FlowWorkspace";
import type { FlowDiagram } from "../modules/flow/diagram";
import {
  FLOW_FILE_LIMIT,
  flowFilesForNode,
  isFlowPreviewable,
  parseEvidenceFileRefs,
  ticketFileRefs,
} from "../modules/flow/flowFiles";
import type { FlowModel, FlowTask, FlowTicket } from "../modules/flow/model";

afterEach(cleanup);

function task(id: string, raw: Record<string, unknown>, allowedFiles: string[] = []): FlowTask {
  return {
    id, title: id, phase: "planning", kind: null, deps: [], allowedFiles, anchors: [],
    status: { state: "known", value: "DONE", raw: "DONE", display: "完成" }, raw,
  };
}

function ticket(id: string, taskId: string, raw: Record<string, unknown>, nodeId = "N_code"): FlowTicket {
  return {
    id, taskId, attemptNo: 1, nodeId, role: null, executor: null, kind: "attempt",
    status: { state: "known", value: "DONE", raw: "DONE", display: "完成" }, raw,
  };
}

function designTicket(): FlowTicket {
  return ticket("ticket-design", "P-DESIGN", {
    evidence: [
      { type: "file", ref: "backend/router.py:12-20, 30" },
      { type: "file_ref", ref: "src/ui/src/modules/flow/flow.css:1-40" },
      { type: "command", ref: "pytest -q" },
      { type: "artifact_ref", ref: "artifacts/review/security.md" },
      { type: "note", ref: "looks good" },
    ],
  });
}

function filesModel(): FlowModel {
  const tasks = [
    task("P-DESIGN", { playbook: "doc-design.v1" }, ["src/ui/src/modules/flow/flow.css", "artifacts/notes.md"]),
    task("P-EVAL", { playbook: "evaluation.v1" }, ["tests/test_flow.py"]),
    task("P-OTHER", {}),
    task("P-NONE", { playbook: "unknown.v1" }),
  ];
  const tickets = [
    designTicket(),
    ticket("ticket-eval", "P-EVAL", {
      evaluation_id: "eval-0001",
      evidence: [
        { type: "file", ref: "tests/test_flow.py:5-9" },
        { type: "file_ref", ref: "targets/goal.json:1-2" },
      ],
    }),
    ticket("ticket-other", "P-OTHER", {
      evidence: [
        { type: "file", ref: "scripts/build.ps1" },
        { type: "file_ref", ref: "src/../outside.py" },
        { type: "file_ref", ref: "docs/a.md:3; docs/a.md:9" },
      ],
    }),
  ];
  return {
    source: "graph", nodes: [], edges: [], nodeStatuses: {}, tasks, tickets, attempts: [], tree: [],
    counts: { nodes: 0, edges: 0, tasks: tasks.length, tickets: tickets.length, attempts: 0 },
    warnings: [],
  };
}

describe("file binding model", () => {
  it("extracts file paths and line ranges from free-form evidence refs", () => {
    expect(parseEvidenceFileRefs("backend/router.py:248-264 (routes), backend/a.py:12, 15-18; tests/test_api.py")).toEqual([
      { path: "backend/router.py", lines: "248-264" },
      { path: "backend/a.py", lines: "12, 15-18" },
      { path: "tests/test_api.py", lines: null },
    ]);
    expect(parseEvidenceFileRefs("no files mentioned here")).toEqual([]);
    expect(ticketFileRefs(designTicket()).map((ref) => ref.path)).toEqual([
      "backend/router.py", "src/ui/src/modules/flow/flow.css", "artifacts/review/security.md",
    ]);
  });

  it("mirrors the server publication whitelist for previewable files", () => {
    expect(isFlowPreviewable("artifacts/design.md")).toBe(true);
    expect(isFlowPreviewable("targets/goal.json")).toBe(true);
    expect(isFlowPreviewable("evaluations/eval-0001/evaluation.md")).toBe(true);
    expect(isFlowPreviewable("logs/run-1/result.json")).toBe(true);
    expect(isFlowPreviewable("artifacts/notes.md")).toBe(false);
    expect(isFlowPreviewable("backend/router.py")).toBe(false);
    expect(isFlowPreviewable("evaluations/../evaluation.md")).toBe(false);
    expect(isFlowPreviewable("artifacts/../../secret.md")).toBe(false);
  });

  it("binds a node's tasks to stage documents, scope files and evidence files with merged metadata", () => {
    const model = filesModel();
    const files = flowFilesForNode(model, ["P-DESIGN"]);
    expect(files.map((file) => file.path)).toEqual([
      "artifacts/design.md",
      "artifacts/notes.md",
      "artifacts/review/security.md",
      "src/ui/src/modules/flow/flow.css",
      "backend/router.py",
    ]);
    const design = files.find((file) => file.path === "artifacts/design.md")!;
    expect(design).toMatchObject({ label: "设计文档", kind: "doc", previewable: true, taskIds: ["P-DESIGN"], dir: "artifacts/", name: "design.md" });
    const css = files.find((file) => file.path === "src/ui/src/modules/flow/flow.css")!;
    expect(css).toMatchObject({ origins: ["scope", "evidence"], lines: "1-40", previewable: false, kind: "code" });
    const router = files.find((file) => file.path === "backend/router.py")!;
    expect(router).toMatchObject({ lines: "12-20, 30", origins: ["evidence"], taskIds: ["P-DESIGN"], previewable: false, kind: "code" });
    const review = files.find((file) => file.path === "artifacts/review/security.md")!;
    expect(review).toMatchObject({ label: null, kind: "doc", origins: ["evidence"], previewable: true });
  });

  it("binds evaluation reports through the ticket's evaluation id and merges repeated file refs", () => {
    const model = filesModel();
    const files = flowFilesForNode(model, ["P-EVAL"]);
    expect(files[0]).toMatchObject({
      path: "evaluations/eval-0001/evaluation.md", label: "评价报告", previewable: true, origins: ["doc"], taskIds: ["P-EVAL"],
    });
    const goal = files.find((file) => file.path === "targets/goal.json")!;
    expect(goal).toMatchObject({ previewable: true, lines: "1-2", taskIds: ["P-EVAL"] });
    const tests = files.find((file) => file.path === "tests/test_flow.py")!;
    expect(tests).toMatchObject({ kind: "test", origins: ["scope", "evidence"], lines: "5-9" });
  });

  it("ignores traversal paths, unknown tasks and unsupported evidence types", () => {
    const model = filesModel();
    expect(flowFilesForNode(model, ["P-NONE"])).toEqual([]);
    expect(flowFilesForNode(model, ["missing"])).toEqual([]);
    const files = flowFilesForNode(model, ["P-OTHER"]);
    expect(files.map((file) => file.path)).toEqual(["docs/a.md", "scripts/build.ps1"]);
    expect(files[0]!.lines).toBe("3; 9");
  });
});

describe("FlowNodeFiles", () => {
  it("groups files and previews a published document inline", async () => {
    const model = filesModel();
    const files = flowFilesForNode(model, ["P-DESIGN"]);
    const loadFile = vi.fn(async (path: string) => ({ ok: true as const, content: `# 内容 of ${path}\n第二行` }));
    const { container } = render(<FlowNodeFiles ownerId="N_code" files={files} loadFile={loadFile} />);
    expect(container.querySelector('[data-detail-block="files"] .flow-detail-count')?.textContent).toBe("5");
    const docs = container.querySelector('[data-file-group="docs"]')!;
    expect(docs.querySelectorAll(".flow-file-item")).toHaveLength(3);
    const code = container.querySelector('[data-file-group="code"]')!;
    expect(code.querySelectorAll(".flow-file-item")).toHaveLength(2);
    expect(container.querySelectorAll("button.flow-file")).toHaveLength(2);
    expect(container.querySelectorAll(".flow-file.is-static")).toHaveLength(3);
    expect(container.querySelector('[data-file-group="code"] [data-file-path="src/ui/src/modules/flow/flow.css"]')?.textContent).toContain("行 1-40");
    expect(container.querySelector('[data-file-path="backend/router.py"]')?.textContent).toContain("证据");

    const design = container.querySelector('button[data-file-path="artifacts/design.md"]') as HTMLButtonElement;
    fireEvent.click(design);
    expect(loadFile).toHaveBeenCalledWith("artifacts/design.md");
    await waitFor(() => {
      expect(container.querySelector(".flow-file-preview-body")?.textContent).toContain("# 内容 of artifacts/design.md");
    });
    expect(design.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector('[data-file-preview="artifacts/design.md"]')).not.toBeNull();

    fireEvent.click(design);
    expect(container.querySelector(".flow-file-preview")).toBeNull();
    expect(design.getAttribute("aria-expanded")).toBe("false");
  });

  it("shows read failures and renders nothing when a node has no files", async () => {
    const files = flowFilesForNode(filesModel(), ["P-DESIGN"]);
    const loadFile = vi.fn(async () => ({ ok: false as const, message: "文件未发布" }));
    const { container, rerender } = render(<FlowNodeFiles ownerId="N_code" files={files} loadFile={loadFile} />);
    fireEvent.click(container.querySelector('button[data-file-path="artifacts/design.md"]')!);
    await waitFor(() => {
      expect(container.querySelector(".flow-file-preview-message.is-error")?.textContent).toContain("读取失败：文件未发布");
    });

    rerender(<FlowNodeFiles ownerId="N_start" files={[]} loadFile={loadFile} />);
    expect(container.querySelector(".flow-file")).toBeNull();
    expect(container.querySelector(".flow-file-preview")).toBeNull();
    expect(container.textContent).toContain("该节点对应的任务没有记录相关文件");
  });

  it("collapses long file lists behind a toggle and resets when the selected node changes", () => {
    const many = Array.from({ length: FLOW_FILE_LIMIT + 2 }, (_, index) => ({
      path: `src/file-${index}.py`,
      dir: "src/",
      name: `file-${index}.py`,
      ext: "PY",
      kind: "code" as const,
      lines: null,
      taskIds: ["T1"],
      origins: ["scope" as const],
      label: null,
      previewable: false,
    }));
    const { container, rerender } = render(<FlowNodeFiles ownerId="N_a" files={many} />);
    expect(container.querySelectorAll(".flow-file.is-static")).toHaveLength(FLOW_FILE_LIMIT);
    const more = container.querySelector("button.flow-files-more")!;
    expect(more.textContent).toBe("展开其余 2 个文件");
    fireEvent.click(more);
    expect(container.querySelectorAll(".flow-file.is-static")).toHaveLength(many.length);
    expect(container.querySelector("button.flow-files-more")?.textContent).toBe("收起文件列表");

    rerender(<FlowNodeFiles ownerId="N_b" files={many} />);
    expect(container.querySelectorAll(".flow-file.is-static")).toHaveLength(FLOW_FILE_LIMIT);
    expect(container.querySelector("button.flow-files-more")?.textContent).toBe("展开其余 2 个文件");
  });
});

describe("FlowDetail file binding", () => {
  const diagram: FlowDiagram = {
    nodes: [
      {
        id: "N_start", label: "Start", meta: "start", tone: "entry", statusText: "完成", statusKnown: true,
        rawIds: ["N_start"], taskIds: [], grouped: false,
      },
      {
        id: "N_code", label: "Code", meta: "execute · coder", tone: "execute", statusText: "完成", statusKnown: true,
        rawIds: ["N_code"], taskIds: ["P-DESIGN"], grouped: false,
      },
    ],
    edges: [{ from: "N_start", to: "N_code", condition: null }],
    alias: { N_start: "N_start", N_code: "N_code" },
  };

  it("shows dependencies, tasks and related files below the graph, with an inline preview", async () => {
    const model: FlowModel = { ...filesModel(), tickets: [designTicket()] };
    const loadFile = vi.fn(async () => ({ ok: true as const, content: "# 设计文档内容" }));
    const { container } = render(
      <FlowDetail
        model={model}
        diagram={diagram}
        selectedRequested="N_code"
        selectedCanonical="N_code"
        selectedKind="node"
        onSelect={() => undefined}
        loadFile={loadFile}
      />,
    );
    expect(container.querySelector(".flow-detail-title")?.textContent).toContain("Code");
    expect(container.querySelector('[data-detail-block="dependencies"]')?.textContent).toContain("Start");
    expect(container.querySelector('[data-detail-block="tasks"]')?.textContent).toContain("P-DESIGN");
    expect(container.querySelectorAll('[data-detail-block="files"] .flow-file-item')).toHaveLength(5);

    fireEvent.click(container.querySelector('button[data-file-path="artifacts/design.md"]')!);
    await waitFor(() => {
      expect(container.querySelector(".flow-file-preview-body")?.textContent).toBe("# 设计文档内容");
    });
    expect(container.querySelector(".flow-detail-files")?.textContent).toContain("设计文档");
  });
});
