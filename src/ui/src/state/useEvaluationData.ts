/** Read fixed evaluation files for the current evaluation id (spec-ui §2.1, PLAN §6.7). */
import { useEffect, useState } from "react";
import { ApiError, getText } from "../api";
import { SEATS, type EvaluationData, type FileState, type JsonObject, type Seat } from "../domain";
import { isPlainObject } from "../domain/types";
import { useApiBase } from "./index";

const EVAL_ID = /^eval-\d{4}$/;
const MISSING: FileState<JsonObject> = { state: "missing" };

async function readJson(path: string, options: { baseUrl?: string }): Promise<FileState<JsonObject>> {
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

function emptyData(evaluationId: string | null): EvaluationData {
  return {
    loaded: false, evaluationId, goal: MISSING, request: MISSING, decision: MISSING,
    reviews: { requirement: MISSING, feasibility: MISSING, delivery: MISSING },
  };
}

export function useEvaluationData(
  evaluation: Record<string, unknown> | null,
  evaluationSignature: string,
): EvaluationData {
  const apiBase = useApiBase();
  const rawId = evaluation && typeof evaluation.current_evaluation_id === "string" ? evaluation.current_evaluation_id : null;
  const evaluationId = rawId && EVAL_ID.test(rawId) ? rawId : null;
  const [data, setData] = useState<EvaluationData>(() => emptyData(evaluationId));
  useEffect(() => {
    if (!evaluationId) {
      setData(emptyData(null));
      return;
    }
    let cancelled = false;
    setData(emptyData(evaluationId));
    const options = apiBase ? { baseUrl: apiBase } : {};
    void (async () => {
      const base = `evaluations/${evaluationId}`;
      const [goal, request, decision, ...reviewStates] = await Promise.all([
        readJson("targets/goal.json", options),
        readJson(`${base}/request.json`, options),
        readJson(`${base}/decision.json`, options),
        ...SEATS.map((seat) => readJson(`${base}/reviews/${seat}.json`, options)),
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
