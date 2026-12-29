import { useEffect, useMemo, useState } from "react";
import type { ModuleContext } from "../../core/registry/index.ts";
import {
  HttpRunDataPort, RUN_LOCATE_EVENT, RunStore, isValidRunId, useRunStore,
  type RunLocateDetail, type RunLocateTarget,
} from "../../core/run/index.ts";
import { runIdFromPath } from "../../workbench/run-route.ts";
import { FilesView } from "./FilesView.tsx";
import { TimelineView } from "./TimelineView.tsx";
import { EMPTY_FILTERS, evidenceSearch, isEvidenceDirectory, isEvidencePath, joinEvidencePath, parseEvidenceQuery, type EvidenceQueryPatch } from "./model.ts";
import "./evidence.css";

const ID = /^[A-Za-z][A-Za-z0-9._-]*$/;
const EVALUATION_ID = /^eval-\d{4}$/;

function validTaskId(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(value);
}

export default function EvidenceView({ context }: { readonly context: ModuleContext }): JSX.Element {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const store = useMemo(() => new RunStore(port), [port]);
  const snapshot = useRunStore(store);
  const valid = runId !== null && isValidRunId(runId);
  const [locatorRevision, setLocatorRevision] = useState(0);
  useEffect(() => {
    if (!valid || runId === null) return;
    store.openRun(runId);
    return () => { store.closeRun(); };
  }, [runId, store, valid]);

  useEffect(() => {
    if (!valid || runId === null) return;
    const onLocate = (rawEvent: Event): void => {
      const intent = (rawEvent as CustomEvent<RunLocateDetail>).detail;
      if (!intent || intent.runId !== runId || !intent.target) return;
      const target: RunLocateTarget = intent.target;
      const reject = (title: string, message: string): void => {
        // The caller gets false: a rejected/invalid target is a notification, not an accepted jump.
        context.notify({ tone: "error", title, message });
      };
      const clearRouteLocators = (search: string): URLSearchParams => {
        const query = new URLSearchParams(search);
        for (const stale of ["view", "node", "attempt", "ref", "evidence", "evaluationId", "round"]) query.delete(stale);
        return query;
      };
      const accept = (viewId: string, patch: EvidenceQueryPatch): void => {
        rawEvent.preventDefault();
        const search = clearRouteLocators(evidenceSearch(window.location.search, patch)).toString();
        window.history.replaceState(window.history.state, "", `${window.location.pathname}${search ? `?${search}` : ""}${window.location.hash}`);
        setLocatorRevision((value) => value + 1);
        context.navigate({ moduleId: "evidence", viewId, runId });
      };
      const acceptEvaluation = (evaluationId: string | undefined, roundNo: number | undefined): void => {
        rawEvent.preventDefault();
        const search = evidenceSearch(window.location.search, {
          filters: EMPTY_FILTERS, focus: null, file: null, clearFile: true, directory: null,
        });
        const query = clearRouteLocators(search);
        query.set("tab", "evaluation");
        if (evaluationId !== undefined) query.set("evaluationId", evaluationId);
        if (roundNo !== undefined) query.set("round", String(roundNo));
        const serialized = query.toString();
        window.history.replaceState(window.history.state, "", `${window.location.pathname}${serialized ? `?${serialized}` : ""}${window.location.hash}`);
        context.navigate({ moduleId: "evaluation", viewId: "evaluation.dossier", runId });
      };
      const acceptFlow = (node: string): void => {
        if (node.trim().length === 0) {
          reject("工作流定位无效", "工作流定位需要非空的节点、任务或票 ID。证据视图保持原位。");
          return;
        }
        rawEvent.preventDefault();
        const search = evidenceSearch(window.location.search, {
          filters: EMPTY_FILTERS, focus: null, file: null, clearFile: true, directory: null,
        });
        const query = clearRouteLocators(search);
        query.set("tab", "flow");
        query.set("node", node);
        window.history.replaceState(window.history.state, "", `${window.location.pathname}?${query.toString()}${window.location.hash}`);
        context.navigate({ moduleId: "flow", viewId: "flow.flow", runId });
      };
      switch (target.kind) {
        case "task":
          if (!validTaskId(target.taskId)) {
            reject("任务定位无效", "任务定位需要非空 task ID。证据视图保持原位。");
            return;
          }
          acceptFlow(target.taskId);
          return;
        case "ticket":
          if (!ID.test(target.ticketId)) {
            reject("票定位无效", "票定位需要合法的 ticket ID。证据视图保持原位。");
            return;
          }
          // Ticket intent emitted by the workflow evidence inspector targets its timeline.
          // Evidence's own controls instead return to the canonical workflow ticket selection.
          if (intent.origin !== undefined && intent.origin.startsWith("evidence.")) {
            acceptFlow(`ticket:${target.ticketId}`);
          } else {
            accept("evidence.timeline", { filters: EMPTY_FILTERS, focus: { kind: "ticket", id: target.ticketId }, file: null, clearFile: true, directory: null });
          }
          return;
        case "event":
          if (!Number.isSafeInteger(target.seq) || target.seq < 1) {
            reject("事件定位无效", "事件定位需要正整数的 seq。证据视图保持原位。");
            return;
          }
          accept("evidence.timeline", { filters: EMPTY_FILTERS, focus: { kind: "event", seq: target.seq }, file: null, clearFile: true, directory: null });
          return;
        case "log": {
          const directory = `logs/${target.ticketId}`;
          if (!ID.test(target.ticketId) || !isEvidenceDirectory(directory)) {
            reject("日志定位无效", "票日志定位需要合法的 ticket ID。证据视图保持原位。");
            return;
          }
          let file: string | null = null;
          if (target.file !== undefined) {
            const joined = joinEvidencePath(directory, target.file);
            if (joined === null || !isEvidencePath(joined)) {
              reject("日志文件无效", "日志定位的 file 必须是票目录下的文件名。证据视图保持原位。");
              return;
            }
            file = joined;
          }
          accept("evidence.files", {
            filters: EMPTY_FILTERS, focus: { kind: "log", ticketId: target.ticketId, file },
            file, clearFile: file === null, directory,
          });
          return;
        }
        case "node":
          acceptFlow(target.nodeId);
          return;
        case "evaluation":
          if ((target.evaluationId !== undefined && !EVALUATION_ID.test(target.evaluationId))
            || (target.roundNo !== undefined && (!Number.isSafeInteger(target.roundNo) || target.roundNo < 1))
            || (target.evaluationId === undefined && target.roundNo === undefined)) {
            reject("评价轮次定位无效", "评价定位需要合法的 evaluationId（如 eval-0001）或正整数 roundNo。证据视图保持原位。");
            return;
          }
          acceptEvaluation(target.evaluationId, target.roundNo);
          return;
      }
    };
    window.addEventListener(RUN_LOCATE_EVENT, onLocate);
    return () => window.removeEventListener(RUN_LOCATE_EVENT, onLocate);
  }, [context, runId, valid]);

  if (!valid || runId === null) {
    return <div className="evidence-page"><div className="evidence-empty is-error" role="alert"><strong>未找到有效的运行地址</strong><p>请从运行列表进入，或检查地址中的 runId。</p></div></div>;
  }

  const files = context.location.viewId.endsWith(".files");
  const switchView = (viewId: string): void => {
    // `focusKind=log` is a files-only locator. Left in the address when switching to the
    // timeline, TimelineView reads it on mount and immediately redirects back to files.
    if (viewId === "evidence.timeline" && parseEvidenceQuery(window.location.search).focus?.kind === "log") {
      const search = evidenceSearch(window.location.search, { focus: null });
      window.history.replaceState(window.history.state, "", `${window.location.pathname}${search}${window.location.hash}`);
    }
    context.navigate({ moduleId: "evidence", viewId, runId });
  };
  return (
    <div className="evidence-page" data-view={files ? "files" : "timeline"}>
      <nav className="evidence-tabs" aria-label="证据视图" role="tablist">
        <button type="button" role="tab" aria-selected={!files} aria-controls="evidence-view-panel" data-testid="evidence-tab-timeline" onClick={() => switchView("evidence.timeline")}>事件时间线</button>
        <button type="button" role="tab" aria-selected={files} aria-controls="evidence-view-panel" data-testid="evidence-tab-files" onClick={() => switchView("evidence.files")}>证据与文件</button>
      </nav>
      <div id="evidence-view-panel" role="tabpanel">
      {files
        ? <FilesView key={`${runId}:files:${locatorRevision}`} port={port} runId={runId} snapshot={snapshot} context={context} />
        : <TimelineView key={`${runId}:timeline:${locatorRevision}`} port={port} runId={runId} snapshot={snapshot} context={context} />}
      </div>
    </div>
  );
}
