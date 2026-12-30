import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError, getDir, getText, type DirEntry } from "../api";
import { consumeEventsText, createEventStream, type EventStream } from "../domain/events";
import { SEATS, type EvaluationData, type FileState, type JsonObject, type Seat } from "../domain";
import { isPlainObject, type GraphDocument, type RunState } from "../domain/types";
export const ApiContext = createContext<string>("");
export function useApiBase(): string { return useContext(ApiContext); }
export function useSelection(): [string | null, (id: string) => void] {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  return [selectedId, setSelectedId];
}
export type DirStatus = "ok" | "missing" | "unreadable";
export interface RunSnapshot {
  stateStatus: "ok" | "unavailable";
  state: RunState | null;
  graphLoaded: boolean;
  graph: GraphDocument | null;
  manifest: Record<string, unknown> | null;
  manifestSealed: boolean;
  stream: EventStream;
  rejected: DirEntry[];
  rejectedStatus: DirStatus;
  quarantine: DirEntry[];
  quarantineStatus: DirStatus;
}
function parseJson(text: string): unknown {
  try { return JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text); } catch { return undefined; }
}
interface DirRead { status: DirStatus; entries: DirEntry[]; }
/**
 * Poll every `pollIntervalMs` (default 1000): state.json first, then new
 * events.jsonl bytes, then rejected/quarantine directories and manifest/graph.
 */
export function useRunData(pollIntervalMs?: number, refreshToken = 0): RunSnapshot | null {
  const apiBase = useApiBase();
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stream = createEventStream();
    let lastEventsText: string | null = null;
    let lastRunId: string | null = null;
    let lastSignature = "";
    const interval = pollIntervalMs ?? 1000;
    const options = apiBase ? { baseUrl: apiBase } : {};
    const readDir = async (path: string): Promise<DirRead> => {
      try {
        return { status: "ok", entries: await getDir(path, options) };
      } catch (error) {
        const missing = error instanceof ApiError && error.kind === "http" && error.status === 404;
        return { status: missing ? "missing" : "unreadable", entries: [] };
      }
    };
    const tick = async (): Promise<void> => {
      let state: RunState | null = null;
      let stateText = "";
      let stateOk = false;
      try {
        stateText = await getText("state.json", options);
        const parsed = parseJson(stateText);
        if (isPlainObject(parsed)) { state = parsed as RunState; stateOk = true; }
      } catch { stateOk = false; }
      if (cancelled) return;
      if (stateOk && state) {
        let eventsText = "";
        try { eventsText = await getText("events.jsonl", options); } catch { eventsText = ""; }
        if (cancelled) return;
        const runId = typeof state.run_id === "string" ? state.run_id : null;
        if (runId !== lastRunId) { lastRunId = runId; stream = createEventStream(); lastEventsText = null; }
        if (eventsText !== lastEventsText) {
          lastEventsText = eventsText;
          stream = consumeEventsText(stream, eventsText, runId);
        }
      }
      const rejected = await readDir("control/rejected");
      if (cancelled) return;
      const quarantine = await readDir("quarantine");
      if (cancelled) return;
      let manifest: Record<string, unknown> | null = null;
      let manifestText = "";
      try {
        manifestText = await getText("manifest.json", options);
        const parsed = parseJson(manifestText);
        if (isPlainObject(parsed)) manifest = parsed;
      } catch { manifest = null; manifestText = ""; }
      if (cancelled) return;
      const manifestSealed = manifest !== null && typeof manifest.sealed_at === "string" && manifest.sealed_at.trim() !== "";
      let graph: GraphDocument | null = null;
      let graphLoaded = false;
      let graphText = "";
      try {
        graphText = await getText("graph.json", options);
        const parsed = parseJson(graphText);
        graphLoaded = isPlainObject(parsed) && isPlainObject(parsed.workflow);
        if (graphLoaded) graph = parsed as GraphDocument;
      } catch { graphLoaded = false; graph = null; }
      if (cancelled) return;
      const signature = JSON.stringify([
        stateOk, stateText, lastEventsText, graphLoaded, graphText, manifestText,
        rejected.status, rejected.entries, quarantine.status, quarantine.entries,
        stream.offsetBytes, stream.events.length,
        stream.bad, stream.unknown, stream.runMismatch, stream.duplicate,
      ]);
      if (signature === lastSignature) return;
      lastSignature = signature;
      setSnapshot({
        stateStatus: stateOk ? "ok" : "unavailable", state, graphLoaded, graph, manifest, manifestSealed,
        stream, rejected: rejected.entries, rejectedStatus: rejected.status,
        quarantine: quarantine.entries, quarantineStatus: quarantine.status,
      });
    };
    const run = async (): Promise<void> => {
      await tick();
      if (!cancelled) timer = setTimeout(() => void run(), interval);
    };
    void run();
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [apiBase, pollIntervalMs, refreshToken]);
  return snapshot;
}
export function ApiProvider({ value, children }: { value: string; children: ReactNode }) {
  return <ApiContext.Provider value={value}>{children}</ApiContext.Provider>;
}
const EVAL_ID = /^eval-\d{4}$/;
const MISSING_EVAL: FileState<JsonObject> = { state: "missing" };
async function readEvaluationJson(path: string, options: { baseUrl?: string }): Promise<FileState<JsonObject>> {
  let raw: string;
  try {
    raw = await getText(path, options);
  } catch (error) {
    const missing = error instanceof ApiError && error.kind === "http" && error.status === 404;
    return missing ? { state: "missing" } : { state: "unreadable" };
  }
  try {
    const parsed: unknown = JSON.parse(raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw);
    return isPlainObject(parsed) ? { state: "ok", data: parsed } : { state: "unreadable" };
  } catch {
    return { state: "unreadable" };
  }
}
function emptyEvaluationData(evaluationId: string | null): EvaluationData {
  return {
    loaded: false, evaluationId, goal: MISSING_EVAL, request: MISSING_EVAL, decision: MISSING_EVAL,
    reviews: { requirement: MISSING_EVAL, feasibility: MISSING_EVAL, delivery: MISSING_EVAL },
  };
}
/** Read the fixed evaluation files for the current evaluation id (spec-ui §2.1, PLAN §6.7). */
export function useEvaluationData(
  evaluation: Record<string, unknown> | null,
  evaluationSignature: string,
): EvaluationData {
  const apiBase = useApiBase();
  const rawId = evaluation && typeof evaluation.current_evaluation_id === "string" ? evaluation.current_evaluation_id : null;
  const evaluationId = rawId && EVAL_ID.test(rawId) ? rawId : null;
  const [data, setData] = useState<EvaluationData>(() => emptyEvaluationData(evaluationId));
  useEffect(() => {
    if (!evaluationId) {
      setData(emptyEvaluationData(null));
      return;
    }
    let cancelled = false;
    setData(emptyEvaluationData(evaluationId));
    const options = apiBase ? { baseUrl: apiBase } : {};
    void (async () => {
      const base = `evaluations/${evaluationId}`;
      const [goal, request, decision, ...reviewStates] = await Promise.all([
        readEvaluationJson("targets/goal.json", options),
        readEvaluationJson(`${base}/request.json`, options),
        readEvaluationJson(`${base}/decision.json`, options),
        ...SEATS.map((seat) => readEvaluationJson(`${base}/reviews/${seat}.json`, options)),
      ]);
      if (cancelled) return;
      const reviews = {} as Record<Seat, FileState<JsonObject>>;
      SEATS.forEach((seat, index) => { reviews[seat] = reviewStates[index]; });
      setData({ loaded: true, evaluationId, goal, request, decision, reviews });
    })();
    return () => { cancelled = true; };
    // evaluationSignature captures pointer/round fields; status-only changes keep loaded data.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase, evaluationId, evaluationSignature]);
  return data;
}
