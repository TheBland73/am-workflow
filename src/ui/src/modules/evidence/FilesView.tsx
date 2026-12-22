import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ModuleContext } from "../../core/registry/index.ts";
import {
  requestRunLocate, type DirectoryEntry, type RunDataPreview, type RunDataPort, type RunLocateTarget, type RunSnapshot,
} from "../../core/run/index.ts";
import {
  EVIDENCE_CATEGORIES, categoryForPath, evidenceSearch, isEvidenceDirectory, isEvidencePath, joinEvidencePath,
  parseEvidenceQuery, readDocStatus, type EvidenceCategory,
} from "./model.ts";
import { describeReadError } from "./useEventPages.ts";

type PreviewState =
  | { readonly phase: "idle" }
  | { readonly phase: "loading"; readonly path: string }
  | { readonly phase: "ready"; readonly path: string; readonly preview: RunDataPreview; readonly fallbackText: boolean }
  | { readonly phase: "error"; readonly path: string; readonly message: string; readonly forbidden: boolean };

interface ListingState {
  readonly path: string | null;
  readonly entries: readonly DirectoryEntry[];
  readonly loading: boolean;
  readonly error: string | null;
}

function locationSearch(): string { return typeof window === "undefined" ? "" : window.location.search; }
function parentOf(path: string): string {
  const index = path.lastIndexOf("/");
  return index < 0 ? "" : path.slice(0, index);
}

function workflowLinkFor(path: string | null): { readonly target: RunLocateTarget; readonly label: string } | null {
  if (!path) return null;
  const log = /^logs\/([A-Za-z][A-Za-z0-9._-]*)(?:\/|$)/.exec(path);
  if (log?.[1]) return { target: { kind: "ticket", ticketId: log[1] }, label: `回到工作流 · 工单 ${log[1]}` };
  const quarantined = /^quarantine\/([A-Za-z0-9][A-Za-z0-9._-]*)(?:\/|$)/.exec(path);
  if (quarantined?.[1]) return { target: { kind: "task", taskId: quarantined[1] }, label: `回到工作流 · 任务 ${quarantined[1]}` };
  return null;
}

export function FilesView({ port, runId, context }: {
  readonly port: RunDataPort; readonly runId: string; readonly snapshot: RunSnapshot; readonly context?: ModuleContext;
}): JSX.Element {
  const initialQuery = parseEvidenceQuery(locationSearch());
  const initialPath = initialQuery.file ?? initialQuery.directory;
  const [query, setQuery] = useState(initialQuery);
  const [category, setCategory] = useState<EvidenceCategory>(initialPath ? categoryForPath(initialPath) : "artifacts");
  const categoryInfo = EVIDENCE_CATEGORIES.find((entry) => entry.id === category) ?? EVIDENCE_CATEGORIES[0]!;
  const initialDir = initialQuery.file
    ? (initialQuery.directory && initialQuery.directory === parentOf(initialQuery.file) ? initialQuery.directory : parentOf(initialQuery.file))
    : initialQuery.directory ?? categoryInfo.root ?? "";
  const [browseDir, setBrowseDir] = useState(initialDir);
  const [listing, setListing] = useState<ListingState>({ path: null, entries: [], loading: false, error: null });
  const [preview, setPreview] = useState<PreviewState>({ phase: "idle" });
  const [manifest, setManifest] = useState<{ loading: boolean; value: unknown; error: string | null }>({ loading: false, value: undefined, error: null });
  const [retryTick, setRetryTick] = useState(0);
  const searchRef = useRef(locationSearch());
  const selectedFile = query.file;
  const isManifest = category === "manifest";
  const isQuarantine = category === "quarantine";
  const workflowLink = workflowLinkFor(selectedFile ?? browseDir);

  const rewriteSearch = useCallback((search: string): void => {
    searchRef.current = search;
    if (typeof window !== "undefined") {
      window.history.replaceState(window.history.state, "", `${window.location.pathname}${search}${window.location.hash}`);
    }
    setQuery(parseEvidenceQuery(search));
  }, []);

  useEffect(() => {
    const onPop = (): void => {
      const next = parseEvidenceQuery(locationSearch());
      searchRef.current = locationSearch();
      setQuery(next);
      const path = next.file ?? next.directory;
      setCategory(path ? categoryForPath(path) : "artifacts");
      const info = EVIDENCE_CATEGORIES.find((entry) => entry.id === (path ? categoryForPath(path) : "artifacts"))!;
      setBrowseDir(next.file
        ? (next.directory && next.directory === parentOf(next.file) ? next.directory : parentOf(next.file))
        : next.directory ?? info.root ?? "");
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // External deep links select their owning category and reveal the containing directory.
  useEffect(() => {
    if (!selectedFile || category === categoryForPath(selectedFile)) return;
    setCategory(categoryForPath(selectedFile));
    setBrowseDir(parentOf(selectedFile));
  }, [category, selectedFile]);

  const chooseCategory = (id: EvidenceCategory): void => {
    const info = EVIDENCE_CATEGORIES.find((entry) => entry.id === id)!;
    setCategory(id);
    setBrowseDir(info.root ?? "");
    setPreview({ phase: "idle" });
    rewriteSearch(evidenceSearch(searchRef.current, { file: null, directory: info.root }));
  };

  const openFile = (path: string): void => {
    if (!isEvidencePath(path)) return;
    if (categoryForPath(path) !== category) setCategory(categoryForPath(path));
    const directory = path === "manifest.json" ? null : parentOf(path);
    setBrowseDir(directory ?? "");
    rewriteSearch(evidenceSearch(searchRef.current, { file: path, directory }));
  };

  const chooseDirectory = (path: string): void => {
    if (!isEvidenceDirectory(path)) return;
    setCategory(categoryForPath(path));
    setBrowseDir(path);
    setPreview({ phase: "idle" });
    rewriteSearch(evidenceSearch(searchRef.current, { file: null, directory: path }));
  };

  // Directory reads are scoped to the selected category root; quarantine only lists its top level names.
  useEffect(() => {
    if (isManifest) {
      setListing({ path: null, entries: [], loading: false, error: null });
      return;
    }
    if (!categoryInfo.root || !browseDir || !isEvidencePath(browseDir)) return;
    let cancelled = false;
    setListing((old) => ({ ...old, loading: true, error: null }));
    void port.listDirectory(runId, browseDir).then((result) => {
      if (cancelled) return;
      if (!result.ok) {
        setListing({ path: browseDir, entries: [], loading: false, error: describeReadError(result.error) });
        return;
      }
      if (result.data.path !== browseDir) {
        setListing({ path: browseDir, entries: [], loading: false, error: "目录响应与请求的路径不一致，已忽略" });
        return;
      }
      const entries = [...result.data.entries].sort((a, b) => a.type === b.type ? a.name.localeCompare(b.name) : a.type === "dir" ? -1 : 1);
      setListing({ path: browseDir, entries, loading: false, error: null });
    }, (failure: unknown) => {
      if (!cancelled) setListing({ path: browseDir, entries: [], loading: false, error: failure instanceof Error ? failure.message : String(failure) });
    }).catch((failure: unknown) => {
      if (!cancelled) setListing({ path: browseDir, entries: [], loading: false, error: failure instanceof Error ? failure.message : String(failure) });
    });
    return () => { cancelled = true; };
  }, [browseDir, categoryInfo.root, isManifest, port, retryTick, runId]);

  // Manifest is the one designated JSON evidence card, read through the RunDataPort rather than a filesystem shortcut.
  useEffect(() => {
    if (!isManifest || selectedFile !== "manifest.json") { setManifest({ loading: false, value: undefined, error: null }); return; }
    let cancelled = false;
    setManifest({ loading: true, value: undefined, error: null });
    void port.readJson(runId, "manifest.json").then((result) => {
      if (cancelled) return;
      if (result.ok) setManifest({ loading: false, value: result.data, error: null });
      else setManifest({ loading: false, value: undefined, error: describeReadError(result.error) });
    }, (failure: unknown) => {
      if (!cancelled) setManifest({ loading: false, value: undefined, error: failure instanceof Error ? failure.message : String(failure) });
    });
    return () => { cancelled = true; };
  }, [isManifest, port, retryTick, runId, selectedFile]);

  // Only an allowlisted evidence path reaches the preview transport. Text is always rendered as text.
  useEffect(() => {
    if (!selectedFile || (selectedFile === "manifest.json" && isManifest)) { setPreview({ phase: "idle" }); return; }
    if (!isEvidencePath(selectedFile) || isQuarantine) {
      setPreview({ phase: "error", path: selectedFile, message: isQuarantine ? "隔离区只列目录名，内容读取不提供" : "路径不在证据白名单内", forbidden: true });
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    setPreview({ phase: "loading", path: selectedFile });
    const reader = port.readFilePreview;
    const pending: Promise<void> = typeof reader === "function"
      ? reader.call(port, runId, selectedFile, { signal: controller.signal }).then((result) => {
          if (cancelled) return;
          if (result.ok && result.data.path !== selectedFile) {
            setPreview({ phase: "error", path: selectedFile, message: "预览响应与请求的路径不一致，已忽略", forbidden: false });
          } else if (result.ok) setPreview({ phase: "ready", path: selectedFile, preview: result.data, fallbackText: false });
          else setPreview({ phase: "error", path: selectedFile, message: describeReadError(result.error), forbidden: result.error.kind === "forbidden" });
        }, (failure: unknown) => {
          if (!cancelled) setPreview({ phase: "error", path: selectedFile, message: failure instanceof Error ? failure.message : String(failure), forbidden: false });
        })
      : port.readText(runId, selectedFile, { signal: controller.signal }).then((result) => {
          if (cancelled) return;
          if (!result.ok) { setPreview({ phase: "error", path: selectedFile, message: describeReadError(result.error), forbidden: result.error.kind === "forbidden" }); return; }
          const preview: RunDataPreview = {
            path: selectedFile, kind: "preview", contentType: "text/plain; charset=utf-8", byteLength: new TextEncoder().encode(result.data).length,
            bytesRead: new TextEncoder().encode(result.data).length, limitBytes: Number.MAX_SAFE_INTEGER, state: "text", text: result.data, truncated: false,
          };
          setPreview({ phase: "ready", path: selectedFile, preview, fallbackText: true });
        }, (failure: unknown) => {
          if (!cancelled) setPreview({ phase: "error", path: selectedFile, message: failure instanceof Error ? failure.message : String(failure), forbidden: false });
        });
    void pending;
    return () => { cancelled = true; controller.abort(); };
  }, [isQuarantine, port, retryTick, runId, selectedFile]);

  const crumbs = useMemo(() => {
    if (isManifest || !categoryInfo.root) return [];
    if (browseDir === categoryInfo.root) return [{ label: categoryInfo.title, path: categoryInfo.root }];
    const rest = browseDir.slice(categoryInfo.root.length + 1).split("/").filter(Boolean);
    const rows = [{ label: categoryInfo.title, path: categoryInfo.root }];
    let running = categoryInfo.root;
    for (const part of rest) { running = `${running}/${part}`; rows.push({ label: part, path: running }); }
    return rows;
  }, [browseDir, categoryInfo.root, categoryInfo.title, isManifest]);

  const enterDirectory = (entry: DirectoryEntry): void => {
    if (entry.type !== "dir" || !categoryInfo.root || !browseDir) return;
    const next = joinEvidencePath(browseDir, entry.name);
    if (next && isEvidenceDirectory(next)) chooseDirectory(next);
  };
  const returnToWorkflow = (target: RunLocateTarget): void => {
    if (requestRunLocate({ runId, target, origin: "evidence.files" })) return;
    context?.notify({
      tone: "info",
      title: target.kind === "task" ? "工作流任务尚未接入" : "工作流工单尚未接入",
      message: "当前工作区没有可接收该定位的工作流视图；证据目录保持原位。",
    });
  };

  return (
    <section className="evidence-view evidence-files" aria-labelledby="evidence-files-title">
      <header className="evidence-head">
        <div><p className="eyebrow">EVIDENCE / READ-ONLY FILES</p><h2 id="evidence-files-title">证据文件</h2></div>
        <p className="evidence-head__meta">运行 {runId} · 仅只读预览</p>
      </header>

      <div className="evidence-categories" role="tablist" aria-label="证据类别">
        {EVIDENCE_CATEGORIES.map((entry) => (
          <button key={entry.id} type="button" role="tab" aria-selected={category === entry.id} data-active={category === entry.id} className="evidence-category" onClick={() => chooseCategory(entry.id)}>
            <span>{entry.title}</span><small>{entry.note}</small>
          </button>
        ))}
      </div>
      {workflowLink ? <div className="evidence-return" data-testid="evidence-workflow-link">
        <span>此证据归属运行工作流中的对象</span>
        <button type="button" className="evidence-link" onClick={() => returnToWorkflow(workflowLink.target)}>{workflowLink.label} →</button>
      </div> : null}

      <div className="evidence-workspace">
        <aside className="evidence-browser" aria-label={`${categoryInfo.title}目录`}>
          <div className="evidence-browser__head">
            <div><span className="eyebrow">FILE BROWSER</span><h3>{categoryInfo.title}</h3></div>
            {!isManifest ? <button type="button" className="evidence-icon-button" aria-label="刷新目录" title="刷新目录" onClick={() => setRetryTick((tick) => tick + 1)}>↻</button> : null}
          </div>
          {!isManifest ? <nav className="evidence-breadcrumb" aria-label="当前目录">
            {crumbs.map((crumb, index) => <span key={crumb.path}>{index > 0 ? <span aria-hidden="true"> / </span> : null}<button type="button" onClick={() => chooseDirectory(crumb.path)} aria-current={crumb.path === browseDir ? "location" : undefined}>{crumb.label}</button></span>)}
          </nav> : null}
          {isManifest ? <button type="button" className={`evidence-file-row ${selectedFile === "manifest.json" ? "is-selected" : ""}`} onClick={() => openFile("manifest.json")} data-testid="file-manifest">
            <span className="file-glyph" aria-hidden="true">{ }</span><span><strong>manifest.json</strong><small>运行清单原始 JSON</small></span>
          </button> : listing.loading && listing.path !== browseDir ? <div className="evidence-inline-status" role="status">正在读取目录…</div> : null}
          {!isManifest && listing.loading ? <div className="evidence-inline-status" role="status">正在读取目录…</div> : null}
          {!isManifest && listing.error ? <div className="evidence-notice is-error" role="alert"><p>目录读取失败：{listing.error}</p><button type="button" className="evidence-link" onClick={() => setRetryTick((tick) => tick + 1)}>重试</button></div> : null}
          {!isManifest && !listing.loading && !listing.error && listing.path === browseDir && listing.entries.length === 0 ? <div className="evidence-empty is-compact"><strong>此目录为空</strong><p>没有可列出的证据条目。</p></div> : null}
          <ul className="evidence-entry-list">
            {!isManifest && listing.path === browseDir && !listing.error ? listing.entries.flatMap((entry) => {
              const child = browseDir ? joinEvidencePath(browseDir, entry.name) : null;
              if (!child) return [];
              if (entry.type === "dir") {
                if (!isEvidenceDirectory(child)) return [];
                return [<li key={entry.name}><button type="button" className="evidence-file-row is-dir" onClick={() => enterDirectory(entry)} data-testid="directory-entry"><span className="file-glyph" aria-hidden="true">▸</span><span><strong>{entry.name}</strong><small>目录</small></span></button></li>];
              }
              if (!isEvidencePath(child)) return [];
              if (isQuarantine) return [<li key={entry.name}><div className="evidence-file-row is-passive" aria-disabled="true" data-testid="quarantine-name"><span className="file-glyph" aria-hidden="true">⌁</span><span><strong>{entry.name}</strong><small>仅目录名 · 内容读取不提供</small></span></div></li>];
              return [<li key={entry.name}><button type="button" className={`evidence-file-row ${selectedFile === child ? "is-selected" : ""}`} aria-pressed={selectedFile === child} onClick={() => openFile(child)} data-testid="file-entry"><span className="file-glyph" aria-hidden="true">≡</span><span><strong>{entry.name}</strong><small>只读文件</small></span></button></li>];
            }) : null}
          </ul>
        </aside>

        <article className="evidence-preview" aria-live="polite" aria-label="文件预览">
          {!selectedFile ? <div className="evidence-empty"><strong>选择一个文件开始预览</strong><p>{categoryInfo.note}</p></div> : null}
          {selectedFile && preview.phase === "loading" && preview.path === selectedFile ? <div className="evidence-empty" role="status"><strong>正在读取预览…</strong><p>{selectedFile}</p></div> : null}
          {selectedFile && preview.phase === "error" && preview.path === selectedFile ? <div className="evidence-empty is-error" role="alert"><strong>{preview.forbidden ? "此内容不可预览" : "预览读取失败"}</strong><p>{preview.message}</p><button type="button" className="evidence-button" onClick={() => setRetryTick((tick) => tick + 1)}>重试读取</button></div> : null}
          {selectedFile && preview.phase === "ready" && preview.path === selectedFile ? <FilePreviewBody preview={preview.preview} path={selectedFile} fallback={preview.fallbackText} /> : null}
          {selectedFile === "manifest.json" && isManifest ? <div className="evidence-preview__below">
            {manifest.loading ? <div className="evidence-inline-status" role="status">正在读取运行清单…</div> : null}
            {manifest.error ? <div className="evidence-notice is-error" role="alert">清单读取失败：{manifest.error}<button type="button" className="evidence-link" onClick={() => setRetryTick((tick) => tick + 1)}>重试</button></div> : null}
            {!manifest.loading && !manifest.error && manifest.value !== undefined && selectedFile === "manifest.json" ? <ManifestSummary value={manifest.value} /> : null}
          </div> : null}
        </article>
      </div>
      <p className="evidence-footnote">所有材料都在浏览器里以不可信文本只读呈现；不会执行命令、渲染原始 HTML 或修改运行文件。预览达到字节上限时明确标记截断。</p>
    </section>
  );
}

const MANIFEST_ROLES = ["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"] as const;
const EVALUATION_FIELDS = ["cycle_id", "policy_version", "template_version", "checklist_version", "max_revisions"] as const;

function objectValue(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Readonly<Record<string, unknown>> : null;
}

function displayValue(value: unknown): string {
  if (typeof value === "string") return value.length > 0 ? value : "—";
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "boolean") return value ? "是" : "否";
  return "—";
}

/** Fixed manifest fields only; unrelated or future fields never leak into the UI. */
function ManifestSummary({ value }: { readonly value: unknown }): JSX.Element {
  const manifest = objectValue(value);
  if (!manifest) return <div className="evidence-notice is-warning" role="alert">运行清单不是对象，无法显示角色、版本与评价信息。</div>;
  const roleRows = (Array.isArray(manifest.roles) ? manifest.roles : []).flatMap((item) => {
    const row = objectValue(item);
    const role = row?.role;
    if (!row || typeof role !== "string" || !(MANIFEST_ROLES as readonly string[]).includes(role)) return [];
    const executor = row.executor === "cli" || row.executor === "direct" ? row.executor : "—";
    return [{ role, model: displayValue(row.model), executor }];
  });
  const versionRows = Object.entries(objectValue(manifest.versions) ?? {});
  const evaluation = objectValue(manifest.evaluation);
  return (
    <div className="manifest-summary" data-testid="manifest-summary">
      <details open><summary>角色配置（只读）</summary>
        {roleRows.length === 0 ? <p className="evidence-empty is-compact">角色表为空</p> : <table>
          <thead><tr><th>role</th><th>model</th><th>executor</th></tr></thead>
          <tbody>{roleRows.map((row, index) => <tr key={`${row.role}-${index}`}><td>{row.role}</td><td>{row.model}</td><td>{row.executor}</td></tr>)}</tbody>
        </table>}
      </details>
      <details open><summary>版本（只读）</summary>
        {versionRows.length === 0 ? <p className="evidence-empty is-compact">版本表为空</p> : <dl className="manifest-values">
          {versionRows.map(([key, item]) => <div key={key}><dt>{key}</dt><dd>{displayValue(item)}</dd></div>)}
        </dl>}
      </details>
      <details open><summary>评价配置（只读）</summary>
        <dl className="manifest-values">
          {EVALUATION_FIELDS.map((field) => <div key={field}><dt>{field}</dt><dd>{displayValue(evaluation?.[field])}</dd></div>)}
        </dl>
      </details>
    </div>
  );
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function FilePreviewBody({ preview, path, fallback }: { readonly preview: RunDataPreview; readonly path: string; readonly fallback: boolean }): JSX.Element {
  const text = preview.state === "text";
  const badge = readDocStatus(text ? preview.text ?? "" : "");
  const showDocBadge = path.startsWith("artifacts/") && text && (path.toLowerCase().endsWith(".md") || badge.tone !== "missing");
  return <>
    <header className="evidence-preview__head">
      <div><span className="eyebrow">READ-ONLY PREVIEW</span><h3>{path}</h3></div>
      <div className="evidence-preview__badges">
        {showDocBadge ? <span className={`doc-badge is-${badge.tone}`} data-testid="doc-status-badge">{badge.label}</span> : null}
        {preview.truncated ? <span className="badge is-warning">预览已截断</span> : null}
        {fallback ? <span className="badge is-muted">文本回退预览</span> : null}
      </div>
    </header>
    <dl className="evidence-preview__meta">
      <div><dt>类型</dt><dd>{text ? "文本" : preview.state === "binary" ? "二进制" : "无法解码"}</dd></div>
      <div><dt>预览字节</dt><dd>{formatBytes(preview.bytesRead)} / {formatBytes(preview.byteLength)}</dd></div>
      {preview.truncated ? <div><dt>显示范围</dt><dd>仅前 {formatBytes(preview.bytesRead)}，完整内容更大</dd></div> : null}
    </dl>
    {preview.truncated ? <div className="evidence-notice is-warning" role="status">预览已截断：为控制浏览器负载，只显示文件开头 {preview.bytesRead.toLocaleString()} / {preview.byteLength.toLocaleString()} 字节。下方内容不是完整文件。</div> : null}
    {text ? <pre className="evidence-preview__text" data-testid="preview-text" tabIndex={0}>{preview.text}</pre> : <div className="evidence-empty is-compact"><strong>{preview.state === "binary" ? "二进制文件，不展示内容" : "无法按 UTF-8 解码"}</strong><p>仅报告字节数量，不猜测其含义，也不尝试执行。</p></div>}
  </>;
}
