import { useEffect, useMemo, useRef, useState } from "react";
import { FLOW_FILE_LIMIT, type FlowFileRef } from "./flowFiles.ts";
import { extractTaskMarkdown, TASK_DOCUMENT_PATH } from "./taskContent.ts";

export type FlowFileTextResult =
  | { readonly ok: true; readonly content: string }
  | { readonly ok: false; readonly message: string };

export type FlowFileLoader = (path: string) => Promise<FlowFileTextResult>;

export interface FlowNodeFilesProps {
  /** Identity of the selected node/task; switching it closes the preview and collapses long lists. */
  readonly ownerId: string;
  readonly files: readonly FlowFileRef[];
  readonly loadFile?: FlowFileLoader;
  /** Right-aligned note in the section heading; defaults to the node wording. */
  readonly hint?: string;
  /** Empty-state copy; defaults to the node wording. */
  readonly emptyText?: string;
  /**
   * When set, previewing `artifacts/task.md` shows only the slice that belongs to this
   * task (its own entry plus its phase heading/prose) instead of the whole document.
   */
  readonly taskDocumentTaskId?: string;
}

interface PreviewState {
  readonly path: string;
  readonly status: "loading" | "ready" | "error" | "missing";
  readonly content?: string;
  readonly message?: string;
  /** True when the shown text is one task's slice of a shared document. */
  readonly scoped?: boolean;
}

const ORIGIN_LABEL: Readonly<Record<string, string>> = {
  scope: "写入范围",
  evidence: "证据",
};

function originText(file: FlowFileRef): string {
  if (file.label !== null) return file.label;
  return file.origins.filter((origin) => origin !== "doc").map((origin) => ORIGIN_LABEL[origin] ?? origin).join(" · ");
}

function taskText(file: FlowFileRef): string {
  if (file.taskIds.length === 0) return "";
  if (file.taskIds.length <= 2) return file.taskIds.join(" ");
  return `${file.taskIds[0]} +${file.taskIds.length - 1}`;
}

function FileBadge({ file }: { readonly file: FlowFileRef }) {
  return <span className="flow-file-badge" data-kind={file.kind} aria-hidden="true">{file.ext || "FILE"}</span>;
}

/**
 * Files bound to the selected workflow node: stage documents first, then task scope
 * and evidence files. Published documents open an inline preview below the list.
 */
export function FlowNodeFiles({ ownerId, files, loadFile, hint, emptyText, taskDocumentTaskId }: FlowNodeFilesProps) {
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [expanded, setExpanded] = useState(false);
  const previewRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setPreview(null);
    setExpanded(false);
  }, [ownerId, taskDocumentTaskId]);

  useEffect(() => {
    if (preview === null || preview.status === "loading") return;
    previewRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [preview]);

  const groups = useMemo(() => {
    const docs: FlowFileRef[] = [];
    const rest: FlowFileRef[] = [];
    for (const file of files) {
      if (file.label !== null || file.kind === "doc") docs.push(file);
      else rest.push(file);
    }
    return { docs, rest };
  }, [files]);

  const openPreview = (path: string): void => {
    if (preview?.path === path && preview.status !== "loading") {
      setPreview(null);
      return;
    }
    setPreview({ path, status: "loading" });
    const scopeTaskId = path === TASK_DOCUMENT_PATH ? taskDocumentTaskId : undefined;
    const request = loadFile === undefined
      ? Promise.resolve<FlowFileTextResult>({ ok: false, message: "未连接文件读取接口" })
      : loadFile(path);
    request.then(
      (result) => {
        setPreview((current) => {
          if (current === null || current.path !== path) return current;
          if (!result.ok) return { path, status: "error", message: result.message };
          if (scopeTaskId !== undefined) {
            const slice = extractTaskMarkdown(result.content, scopeTaskId);
            if (slice === null) {
              return { path, status: "missing", scoped: true, message: `任务拆分文档中没有「${scopeTaskId}」的条目。` };
            }
            return { path, status: "ready", content: slice, scoped: true };
          }
          return { path, status: "ready", content: result.content };
        });
      },
      (error: unknown) => {
        setPreview((current) => {
          if (current === null || current.path !== path) return current;
          return { path, status: "error", message: error instanceof Error ? error.message : String(error) };
        });
      },
    );
  };

  const renderRow = (file: FlowFileRef, index: number) => {
    const active = preview?.path === file.path;
    const tags = originText(file);
    const tasks = taskText(file);
    const title = [
      `${file.path}${file.lines === null ? "" : `:${file.lines}`}`,
      tags,
      file.taskIds.length > 0 ? `任务：${file.taskIds.join("、")}` : "",
    ].filter((part) => part.length > 0).join("\n");
    const body = (
      <>
        <FileBadge file={file} />
        <span className="flow-file-main">
          <span className="flow-file-name" title={title}>{file.name}</span>
          <span className="flow-file-sub">
            {file.dir.length > 0 ? <span className="flow-file-dir" title={file.dir}>{file.dir}</span> : null}
            {file.lines === null ? null : <span className="flow-file-lines" title={`记录的行：${file.lines}`}>行 {file.lines}</span>}
            {tags.length > 0 ? <span className="flow-file-origin" data-origins={file.origins.join(" ")}>{tags}</span> : null}
            {tasks.length > 0 ? <span className="flow-file-tasks">{tasks}</span> : null}
          </span>
        </span>
        {file.previewable ? (
          <span className="flow-file-action" aria-hidden="true">{active ? "收起" : "预览"}</span>
        ) : null}
      </>
    );
    return (
      <li key={file.path} className="flow-file-item">
        {file.previewable ? (
          <button
            type="button"
            className={`flow-file is-previewable${active ? " is-open" : ""}`}
            data-file-path={file.path}
            data-file-kind={file.kind}
            aria-expanded={active}
            title={title}
            onClick={() => openPreview(file.path)}
          >
            {body}
          </button>
        ) : (
          <div
            className="flow-file is-static"
            data-file-path={file.path}
            data-file-kind={file.kind}
            title={title}
          >
            {body}
          </div>
        )}
      </li>
    );
  };

  const previewFile = preview === null ? undefined : files.find((file) => file.path === preview.path);
  const restVisible = expanded ? groups.rest : groups.rest.slice(0, FLOW_FILE_LIMIT);
  const hiddenCount = groups.rest.length - restVisible.length;

  return (
    <div className="flow-detail-block flow-detail-files" data-detail-block="files">
      <h3 className="flow-detail-label">
        相关文件
        <span className="flow-detail-count">{files.length}</span>
        {files.length > 0 ? <span className="flow-files-hint">{hint ?? "由节点任务、写入范围与执行证据关联"}</span> : null}
      </h3>

      {files.length === 0 ? (
        <p className="flow-detail-empty">{emptyText ?? "该节点对应的任务没有记录相关文件。"}</p>
      ) : null}

      {groups.docs.length > 0 ? (
        <section className="flow-file-group" data-file-group="docs" aria-label="文档">
          <h4 className="flow-file-group-title">文档<span>{groups.docs.length}</span></h4>
          <ul className="flow-file-grid">{groups.docs.map(renderRow)}</ul>
        </section>
      ) : null}

      {groups.rest.length > 0 ? (
        <section className="flow-file-group" data-file-group="code" aria-label="代码与其他文件">
          <h4 className="flow-file-group-title">代码与其他文件<span>{groups.rest.length}</span></h4>
          <ul className="flow-file-grid">{restVisible.map(renderRow)}</ul>
          {groups.rest.length > FLOW_FILE_LIMIT ? (
            <button
              type="button"
              className="flow-files-more"
              aria-expanded={expanded}
              onClick={() => setExpanded((value) => !value)}
            >
              {expanded ? "收起文件列表" : `展开其余 ${hiddenCount} 个文件`}
            </button>
          ) : null}
        </section>
      ) : null}

      {preview !== null ? (
        <div className="flow-file-preview" data-file-preview={preview.path} aria-label="文件预览" ref={previewRef}>
          <header className="flow-file-preview-head">
            {previewFile === undefined ? null : <FileBadge file={previewFile} />}
            <code className="flow-file-preview-path">{preview.path}</code>
            <span className="flow-file-preview-note">
              {preview.status === "loading"
                ? "正在读取…"
                : preview.status === "error"
                  ? "读取失败"
                  : preview.status === "missing"
                    ? "未找到条目"
                    : preview.scoped
                      ? `运行产物 · 仅显示 ${taskDocumentTaskId ?? ""}`
                      : "运行产物"}
            </span>
            <button
              type="button"
              className="flow-file-preview-close"
              onClick={() => setPreview(null)}
            >
              收起预览
            </button>
          </header>
          {preview.status === "loading" ? <p className="flow-file-preview-message">正在读取文件内容…</p> : null}
          {preview.status === "error" ? (
            <p className="flow-file-preview-message is-error" role="alert">读取失败：{preview.message}</p>
          ) : null}
          {preview.status === "missing" ? (
            <p className="flow-file-preview-message">{preview.message}</p>
          ) : null}
          {preview.status === "ready" ? (
            <pre className="flow-file-preview-body" tabIndex={0} aria-label={`${preview.path} 内容`}>{preview.content}</pre>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
