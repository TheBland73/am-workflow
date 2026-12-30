/** Read-only loading of the append-only evaluation dossier through the shared RunDataPort. */
import type { RunDataPort } from "../../core/run/index.ts";
import { isEvalId, isRevisionId } from "../../domain";
import type { Seat } from "../../domain";

export type JsonObject = Record<string, unknown>;

export interface ResourceError {
  readonly kind: "missing" | "unreadable";
  readonly reason: string;
}

export type Resource<T> =
  | { readonly path: string; readonly state: "ok"; readonly data: T }
  | { readonly path: string; readonly state: "error"; readonly error: ResourceError };

export interface HumanDecisionBundle {
  readonly id: string;
  readonly record: Resource<JsonObject>;
  readonly report: Resource<string>;
}

export interface EvaluationBundle {
  readonly id: string;
  readonly request: Resource<JsonObject>;
  readonly plan: Resource<JsonObject>;
  readonly inputSnapshot: Resource<JsonObject>;
  readonly decision: Resource<JsonObject>;
  readonly report: Resource<string>;
  readonly revisionRequest: Resource<JsonObject>;
  readonly authorResponse: Resource<JsonObject>;
  readonly reviews: Readonly<Record<Seat, Resource<JsonObject>>>;
  readonly targetPath: string | null;
  readonly target: Resource<string> | null;
  readonly humanDecisions: readonly HumanDecisionBundle[];
}

export interface AcceptanceBundle {
  readonly id: string;
  readonly record: Resource<JsonObject>;
}

export interface EvaluationLedger {
  /** Read-only projection of `state.json.evaluation`, never the frozen manifest config. */
  readonly state: Resource<JsonObject>;
  readonly manifest: Resource<JsonObject>;
  readonly evaluations: readonly EvaluationBundle[];
  readonly acceptances: readonly AcceptanceBundle[];
  readonly notices: readonly string[];
}

const isRecord = (value: unknown): value is JsonObject =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const failure = (path: string, error: ResourceError): Resource<never> => ({ path, state: "error", error });
const messageOf = (error: unknown): string => error instanceof Error ? error.message : String(error);

function resourceFailure(error: { readonly kind: string; readonly message: string }): ResourceError {
  return error.kind === "missing"
    ? { kind: "missing", reason: "文件不存在" }
    : { kind: "unreadable", reason: `${error.kind}：${error.message}` };
}

async function readText(port: RunDataPort, runId: string, path: string, signal?: AbortSignal): Promise<Resource<string>> {
  try {
    const result = await port.readText(runId, path, { signal });
    return result.ok ? { path, state: "ok", data: result.data } : failure(path, resourceFailure(result.error));
  } catch (error) {
    return failure(path, { kind: "unreadable", reason: `读取异常：${messageOf(error)}` });
  }
}

async function readJson(port: RunDataPort, runId: string, path: string, signal?: AbortSignal): Promise<Resource<JsonObject>> {
  try {
    const result = await port.readJson(runId, path, { signal });
    if (!result.ok) return failure(path, resourceFailure(result.error));
    return isRecord(result.data)
      ? { path, state: "ok", data: result.data }
      : failure(path, { kind: "unreadable", reason: "顶层记录不是 JSON 对象" });
  } catch (error) {
    return failure(path, { kind: "unreadable", reason: `读取异常：${messageOf(error)}` });
  }
}

interface Listing {
  readonly names: readonly string[];
  readonly issue: string | null;
}

async function listEntries(
  port: RunDataPort,
  runId: string,
  path: string,
  kind: "file" | "dir",
  signal?: AbortSignal,
): Promise<Listing> {
  try {
    const result = await port.listDirectory(runId, path, { signal });
    if (!result.ok) return { names: [], issue: `${path}：${resourceFailure(result.error).reason}` };
    return { names: result.data.entries.filter((entry) => entry.type === kind).map((entry) => entry.name), issue: null };
  } catch (error) {
    return { names: [], issue: `${path}：目录读取异常：${messageOf(error)}` };
  }
}

const EVAL_DIR_RE = /^(eval-\d{4})$/;
const ACCEPTANCE_FILE_RE = /^(acceptance-\d{4})\.json$/;
const HUMAN_FILE_RE = /^(hd-\d{4})\.json$/;

function idsAndNotices(names: readonly string[], pattern: RegExp, dir: string): { ids: string[]; notices: string[] } {
  const ids: string[] = [];
  const rejected: string[] = [];
  for (const name of names) {
    const match = pattern.exec(name);
    if (match?.[1]) ids.push(match[1]);
    else rejected.push(name);
  }
  const notices = rejected.length > 0 ? [`${dir} 中忽略了不符合命名规则的文件：${rejected.join("、")}`] : [];
  return { ids: [...new Set(ids)].sort(), notices };
}

async function loadHumanDecisions(
  port: RunDataPort,
  runId: string,
  evaluationId: string,
  signal?: AbortSignal,
): Promise<{ bundles: HumanDecisionBundle[]; notices: string[] }> {
  const dir = `evaluations/${evaluationId}/human-decisions`;
  const listing = await listEntries(port, runId, dir, "file", signal);
  // Markdown is the paired human-readable report, not a malformed decision record.
  const names = listing.names.filter((name) => !name.endsWith(".md"));
  const selected = idsAndNotices(names, HUMAN_FILE_RE, dir);
  const notices = [...(listing.issue ? [listing.issue] : []), ...selected.notices];
  const bundles = await Promise.all(selected.ids.map(async (id): Promise<HumanDecisionBundle> => {
    const [record, report] = await Promise.all([
      readJson(port, runId, `${dir}/${id}.json`, signal),
      readText(port, runId, `${dir}/${id}.md`, signal),
    ]);
    return { id, record, report };
  }));
  return { bundles, notices };
}

async function loadEvaluation(port: RunDataPort, runId: string, evaluationId: string, signal?: AbortSignal): Promise<{
  bundle: EvaluationBundle; notices: string[];
}> {
  const base = `evaluations/${evaluationId}`;
  const notices: string[] = [];
  const [request, plan, inputSnapshot, decision, report, revisionRequest, authorResponse, requirement, feasibility, delivery, human] = await Promise.all([
    readJson(port, runId, `${base}/request.json`, signal),
    readJson(port, runId, `${base}/plan.json`, signal),
    readJson(port, runId, `${base}/input-snapshot.json`, signal),
    readJson(port, runId, `${base}/decision.json`, signal),
    readText(port, runId, `${base}/evaluation.md`, signal),
    readJson(port, runId, `${base}/revision-request.json`, signal),
    readJson(port, runId, `${base}/author-response.json`, signal),
    readJson(port, runId, `${base}/reviews/requirement.json`, signal),
    readJson(port, runId, `${base}/reviews/feasibility.json`, signal),
    readJson(port, runId, `${base}/reviews/delivery.json`, signal),
    loadHumanDecisions(port, runId, evaluationId, signal),
  ]);
  notices.push(...human.notices);
  const proposal = request.state === "ok" && isRecord(request.data.proposal) ? request.data.proposal : null;
  const revisionId = proposal?.revision_id;
  let targetPath: string | null = null;
  let target: Resource<string> | null = null;
  if (isRevisionId(revisionId)) {
    targetPath = `targets/${revisionId}.md`;
    target = await readText(port, runId, targetPath, signal);
  } else if (request.state === "ok") {
    notices.push(`${base}/request.json 未提供有效的 proposal.revision_id，未猜测冻结方案路径。`);
  }
  return {
    bundle: {
      id: evaluationId, request, plan, inputSnapshot, decision, report, revisionRequest, authorResponse,
      reviews: { requirement, feasibility, delivery }, targetPath, target, humanDecisions: human.bundles,
    },
    notices,
  };
}

/** One immutable ledger snapshot; a failed file stays a failed file and never becomes an empty success. */
export async function loadEvaluationLedger(port: RunDataPort, runId: string, signal?: AbortSignal): Promise<EvaluationLedger> {
  const notices: string[] = [];
  const [evaluationsListing, acceptancesListing, manifest, stateDocument] = await Promise.all([
    listEntries(port, runId, "evaluations", "dir", signal),
    listEntries(port, runId, "acceptances", "file", signal),
    readJson(port, runId, "manifest.json", signal),
    readJson(port, runId, "state.json", signal),
  ]);
  if (evaluationsListing.issue) notices.push(evaluationsListing.issue);
  if (acceptancesListing.issue) notices.push(acceptancesListing.issue);
  const evalSelection = idsAndNotices(evaluationsListing.names, EVAL_DIR_RE, "evaluations");
  const acceptanceSelection = idsAndNotices(acceptancesListing.names, ACCEPTANCE_FILE_RE, "acceptances");
  notices.push(...evalSelection.notices, ...acceptanceSelection.notices);

  const loaded = await Promise.all(evalSelection.ids.map((id) => loadEvaluation(port, runId, id, signal)));
  for (const entry of loaded) notices.push(...entry.notices);
  const acceptances = await Promise.all(acceptanceSelection.ids.map(async (id): Promise<AcceptanceBundle> => ({
    id, record: await readJson(port, runId, `acceptances/${id}.json`, signal),
  })));
  return {
    state: stateDocument.state === "ok"
      ? (isRecord(stateDocument.data.evaluation)
          ? { path: "state.json#evaluation", state: "ok", data: stateDocument.data.evaluation }
          : failure("state.json#evaluation", { kind: "unreadable", reason: "state.json 缺少 evaluation 状态对象" }))
      : stateDocument,
    manifest,
    evaluations: loaded.map((entry) => entry.bundle),
    acceptances,
    notices: [...new Set(notices)],
  };
}
