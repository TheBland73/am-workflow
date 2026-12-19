import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { getDir, getText, type DirEntry } from "../api";
import { consumeEventsText, createEventStream, type EventStream } from "../domain/events";
import { isPlainObject, type GraphDocument, type RunState } from "../domain/types";
export const ApiContext = createContext<string>("");
export function useApiBase(): string { return useContext(ApiContext); }
export function useSelection(): [string | null, (id: string) => void] {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  return [selectedId, setSelectedId];
}
export interface RunSnapshot {
  stateStatus: "ok" | "unavailable";
  state: RunState | null;
  graphLoaded: boolean;
  graph: GraphDocument | null;
  manifestSealed: boolean;
  stream: EventStream;
  rejected: DirEntry[];
  quarantine: DirEntry[];
}
function parseJson(text: string): unknown {
  try { return JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text); } catch { return undefined; }
}
/**
 * Poll every `pollIntervalMs` (default 1000): state.json first, then new
 * events.jsonl bytes, then rejected/quarantine directories and manifest/graph.
 */
export function useRunData(pollIntervalMs?: number): RunSnapshot | null {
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
    const readDir = async (path: string): Promise<DirEntry[]> => {
      try { return await getDir(path, options); } catch { return []; }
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
      if (stateOk && state) {
        let eventsText = "";
        try { eventsText = await getText("events.jsonl", options); } catch { eventsText = ""; }
        const runId = typeof state.run_id === "string" ? state.run_id : null;
        if (runId !== lastRunId) { lastRunId = runId; stream = createEventStream(); lastEventsText = null; }
        if (eventsText !== lastEventsText) {
          lastEventsText = eventsText;
          stream = consumeEventsText(stream, eventsText, runId);
        }
      }
      const rejected = await readDir("control/rejected");
      const quarantine = await readDir("quarantine");
      let manifestSealed = false;
      try {
        const manifest = parseJson(await getText("manifest.json", options));
        manifestSealed = isPlainObject(manifest) && typeof manifest.sealed_at === "string" && manifest.sealed_at.trim() !== "";
      } catch { manifestSealed = false; }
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
        stateOk, stateText, lastEventsText, graphLoaded, graphText, manifestSealed,
        rejected, quarantine, stream.offsetBytes, stream.events.length,
        stream.bad, stream.unknown, stream.runMismatch, stream.duplicate,
      ]);
      if (signature === lastSignature) return;
      lastSignature = signature;
      setSnapshot({
        stateStatus: stateOk ? "ok" : "unavailable", state, graphLoaded, graph, manifestSealed,
        stream, rejected, quarantine,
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
  }, [apiBase, pollIntervalMs]);
  return snapshot;
}
export function ApiProvider({ value, children }: { value: string; children: ReactNode }) {
  return <ApiContext.Provider value={value}>{children}</ApiContext.Provider>;
}
