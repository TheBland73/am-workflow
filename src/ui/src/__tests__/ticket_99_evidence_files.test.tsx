import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DirectoryListing, RunDataPort, RunDataPreview, RunDataResult, RunSnapshot } from "../core/run";
import { FilesView } from "../modules/evidence/FilesView";

const RUN = "20261222T120000000000Z-evidence1";
const snapshot = {} as RunSnapshot;
const good = <T,>(data: T): RunDataResult<T> => ({ ok: true, data });
const listing = (path: string, entries: DirectoryListing["entries"]): RunDataResult<DirectoryListing> => good({ path, entries });
function preview(path: string, text: string, partial: Partial<RunDataPreview> = {}): RunDataPreview {
  const byteLength = new TextEncoder().encode(text).length;
  return {
    path, kind: "preview", contentType: "text/plain; charset=utf-8", byteLength, bytesRead: byteLength,
    limitBytes: 65_536, state: "text", text, truncated: false, ...partial,
  };
}
function portFor(overrides: Partial<RunDataPort>): RunDataPort {
  const absent = vi.fn();
  return {
    listDirectory: absent, readFilePreview: absent, readText: absent, readJson: absent,
    ...overrides,
  } as unknown as RunDataPort;
}
function at(search: string): void {
  window.history.replaceState(null, "", `/runs/${RUN}${search}`);
}
beforeEach(() => at("?tab=evidence"));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("#99 readonly evidence files", () => {
  it("browses another evidence category without clearing its listing back to empty", async () => {
    const listDirectory = vi.fn((_runId: string, path: string) => Promise.resolve(listing(path, path === "logs"
      ? [{ name: "TCK-001", type: "dir" }]
      : [{ name: "note.md", type: "file" }])));
    const p = portFor({ listDirectory, readFilePreview: vi.fn().mockResolvedValue(good(preview("artifacts/note.md", "fixture"))) });
    at("?tab=evidence&file=artifacts/note.md&dir=artifacts");
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    expect(await screen.findByText("note.md")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /执行日志/ }));
    expect(await screen.findByText("TCK-001")).toBeInTheDocument();
    expect(listDirectory).toHaveBeenLastCalledWith(RUN, "logs");
  });

  it("lists quarantine names only, never requests their preview, and filters structurally invalid entries", async () => {
    const readFilePreview = vi.fn();
    const p = portFor({
      listDirectory: vi.fn().mockResolvedValue(good({
        path: "quarantine/task-1", entries: [
          { name: "secret.txt", type: "file" }, { name: "<img src=x onerror=alert(1)>", type: "file" }, { name: "../escape", type: "dir" },
        ],
      })),
      readFilePreview,
    });
    at("?tab=evidence&file=quarantine/task-1/secret.txt&dir=quarantine/task-1");
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    const names = await screen.findAllByTestId("quarantine-name");
    expect(names).toHaveLength(1);
    expect(names[0]).toHaveTextContent("secret.txt");
    expect(names[0]).toHaveTextContent("仅目录名 · 内容读取不提供");
    expect(screen.getByText("此内容不可预览")).toBeInTheDocument();
    expect(screen.getByText("隔离区只列目录名，内容读取不提供")).toBeInTheDocument();
    expect(readFilePreview).not.toHaveBeenCalled();
    expect(document.querySelector(".evidence-files img")).toBeNull();
    expect(vi.mocked(p.listDirectory)).toHaveBeenCalledWith(RUN, "quarantine/task-1");
  });

  it("renders untrusted text literally, never as HTML, and marks a bounded preview as truncated", async () => {
    const attack = "before <img src=x onerror=\"window.__filesXss=1\"> <script>window.__filesXss=2</script> after";
    const readFilePreview = vi.fn().mockResolvedValue(good(preview("artifacts/note.md", attack, {
      bytesRead: 64, byteLength: 900, truncated: true,
    })));
    const p = portFor({
      listDirectory: vi.fn().mockResolvedValue(listing("artifacts", [
        { name: "note.md", type: "file" }, { name: "<script>", type: "file" }, { name: "../escape", type: "file" }, { name: "review", type: "dir" },
      ])),
      readFilePreview,
    });
    at("?tab=evidence&file=artifacts/note.md&dir=artifacts");
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    const pre = await screen.findByTestId("preview-text");
    expect(pre).toHaveTextContent(attack);
    expect(pre.querySelector("img, script")).toBeNull();
    expect(document.querySelector(".evidence-files img, .evidence-files script")).toBeNull();
    expect((window as unknown as { __filesXss?: number }).__filesXss).toBeUndefined();
    expect(screen.getByText("预览已截断")).toBeInTheDocument();
    expect(screen.getByText(/仅前 64 B，完整内容更大/)).toBeInTheDocument();
    expect(screen.getByTestId("doc-status-badge")).toHaveTextContent("doc:未声明");
    expect(readFilePreview).toHaveBeenCalledTimes(1);
    expect(readFilePreview).toHaveBeenCalledWith(RUN, "artifacts/note.md", expect.objectContaining({ signal: expect.any(AbortSignal) }));
    const rows = screen.getAllByTestId("file-entry");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.querySelector("strong")?.textContent).toBe("note.md");
    expect(rows[0]?.querySelector("small")?.textContent).toBe("只读文件");
    expect(screen.getAllByTestId("directory-entry")).toHaveLength(1);
    expect(document.querySelector(".evidence-files script")).toBeNull();
  });

  it("describes binary and truncated states without inventing text content", async () => {
    const p = portFor({
      listDirectory: vi.fn().mockResolvedValue(listing("artifacts", [{ name: "blob.bin", type: "file" }])),
      readFilePreview: vi.fn().mockResolvedValue(good(preview("artifacts/blob.bin", "", {
        contentType: "application/octet-stream", byteLength: 80, bytesRead: 64, state: "binary", text: null, truncated: true,
      }))),
    });
    at("?tab=evidence&file=artifacts/blob.bin&dir=artifacts");
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    expect(await screen.findByText("二进制文件，不展示内容")).toBeInTheDocument();
    expect(screen.queryByTestId("preview-text")).not.toBeInTheDocument();
    expect(screen.getByText(/预览已截断：为控制浏览器负载/)).toBeInTheDocument();
    expect(screen.getByText(/64 B \/ 80 B/)).toBeInTheDocument();
  });

  it("shows directory and preview failures with retry without treating an error as evidence", async () => {
    const listDirectory = vi.fn().mockResolvedValueOnce({ ok: false, error: { kind: "missing", message: "missing fixture" } })
      .mockResolvedValueOnce(listing("artifacts", []));
    const p = portFor({ listDirectory });
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    expect(await screen.findByText(/目录读取失败：证据尚不存在或文件缺失/)).toBeInTheDocument();
    screen.getByRole("button", { name: "重试" }).click();
    expect(await screen.findByText("此目录为空")).toBeInTheDocument();
    expect(listDirectory).toHaveBeenCalledTimes(2);
  });

  it("shows only the fixed manifest projection and reads it through readJson", async () => {
    const readJson = vi.fn().mockResolvedValue(good({
      roles: [
        { role: "coder", model: "<img src=x onerror=alert(1)>", executor: "cli", api_key: "super-secret-role" },
        { role: "unknown-role", model: "hidden-model", executor: "cli" },
      ],
      versions: { schema: "se.v1", harness: "claude-test" },
      evaluation: { cycle_id: "ecycle-0001", extra_secret: "super-secret-eval" },
      secret_root: "super-secret-root",
    }));
    const p = portFor({ readJson });
    at("?tab=evidence&file=manifest.json");
    render(<FilesView port={p} runId={RUN} snapshot={snapshot} />);
    expect(await screen.findByTestId("manifest-summary")).toBeInTheDocument();
    expect(readJson).toHaveBeenCalledWith(RUN, "manifest.json");
    const summary = screen.getByTestId("manifest-summary");
    expect(summary).toHaveTextContent("coder");
    expect(summary).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(summary).toHaveTextContent("ecycle-0001");
    expect(summary).not.toHaveTextContent("unknown-role");
    expect(summary).not.toHaveTextContent("super-secret");
    expect(summary).toHaveTextContent("schema");
    expect(summary).toHaveTextContent("se.v1");
    expect(summary).toHaveTextContent("harness");
    expect(summary).toHaveTextContent("claude-test");
    expect(summary.querySelector("img")).toBeNull();
    expect(p.readText).not.toHaveBeenCalled();
    expect(p.readFilePreview).not.toHaveBeenCalled();
  });
});
