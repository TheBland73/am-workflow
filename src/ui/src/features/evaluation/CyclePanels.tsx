/** Evaluation cycle, decision package, reports and acceptances (spec-ui §3.3, PLAN §4). */
import { useEffect, useState } from "react";
import { ApiError, getDir, getText } from "../../api";
import {
  acceptanceValidityErrors,
  asArray,
  asObject,
  type FileState,
  hdReportMissing,
  isPlainObject,
  isRevisionId,
  outcomeLabel,
  REPORT_TEMPLATE_VERSION,
  reportHeaderVersion,
  text,
  type JsonObject,
} from "../../domain";
import { useApiBase } from "../../state";
type TextState = { state: "ok"; text: string } | { state: "missing" } | { state: "unreadable" };
type CycleKind = "proposal" | "evaluation" | "revision-request" | "author-response" | "human-decision" | "acceptance";
interface CycleItem { kind: CycleKind; ref: string; preview: string; }
interface HdFile { json: FileState<JsonObject>; md: TextState; evalId: string; rawJson: string; }
interface AcceptanceRow { id: string; kind: string; valid: boolean; record: JsonObject; }
interface RoundData { evalId: string; target: TextState; md: TextState; revReq: TextState; author: TextState; }
const EVAL_RE = /^eval-\d{4}$/;
const PROPOSAL_RE = /^proposal-\d{4}$/;
const HD_RE = /^hd-\d{4}$/;
function optionsFor(apiBase: string): { baseUrl?: string } {
  return apiBase ? { baseUrl: apiBase } : {};
}
async function readText(path: string, options: { baseUrl?: string }): Promise<TextState> {
  try {
    return { state: "ok", text: await getText(path, options) };
  } catch (error) {
    const missing = error instanceof ApiError && error.kind === "http" && error.status === 404;
    return missing ? { state: "missing" } : { state: "unreadable" };
  }
}
function parseObject(raw: string): JsonObject | null {
  try {
    const value: unknown = JSON.parse(raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw);
    return isPlainObject(value) ? value : null;
  } catch {
    return null;
  }
}
function listText(value: unknown): string {
  return asArray(value).map(String).join("、") || "无";
}
export interface CyclePanelsProps {
  evaluation: JsonObject;
  evaluationId: string;
  request: JsonObject | null;
  decision: FileState<JsonObject>;
  manifest: Record<string, unknown> | null;
}
export function CyclePanels({ evaluation, evaluationId, request, decision, manifest }: CyclePanelsProps) {
  const apiBase = useApiBase();
  const [selected, setSelected] = useState<number | null>(null);
  const [ready, setReady] = useState(false);
  const [cycle, setCycle] = useState<CycleItem[]>([]);
  const [hds, setHds] = useState<Record<string, HdFile>>({});
  const [acceptances, setAcceptances] = useState<AcceptanceRow[]>([]);
  const [evaluationMd, setEvaluationMd] = useState<TextState>({ state: "missing" });
  const hdIds = asArray(evaluation.human_decision_ids).filter((id): id is string => typeof id === "string" && HD_RE.test(id));
  const currentRound = typeof evaluation.current_round === "number" && evaluation.current_round >= 1 ? evaluation.current_round : 0;
  const proposal = asObject(request?.proposal);
  const rawProposalId = proposal?.proposal_id;
  const proposalId = typeof rawProposalId === "string" && PROPOSAL_RE.test(rawProposalId) ? rawProposalId : "proposal-0001";
  const safeEvalId = typeof evaluationId === "string" && EVAL_RE.test(evaluationId) ? evaluationId : null;
  const roundEvalIds = Array.from({ length: currentRound }, (_, i) => `eval-${String(i + 1).padStart(4, "0")}`);
  const candidateEvals = safeEvalId && !roundEvalIds.includes(safeEvalId) ? [...roundEvalIds, safeEvalId] : roundEvalIds;
  const signature = JSON.stringify([
    currentRound, evaluationId, proposalId, hdIds.join("\u0000"),
    evaluation.status, evaluation.last_decision_id, evaluation.current_acceptance_id,
    evaluation.current_proposal_revision_id, evaluation.current_proposal_hash,
    typeof proposal?.revision_no === "number" ? proposal.revision_no : null,
  ]);
  useEffect(() => {
    let cancelled = false;
    const options = optionsFor(apiBase);
    setReady(false);
    void (async () => {
      const roundData: RoundData[] = [];
      const targetTexts: Record<string, TextState> = {};
      const mdStates: Record<string, TextState> = {};
      for (let round = 1; round <= currentRound; round += 1) {
        if (cancelled) return;
        const rev = `${proposalId}-r${round}`;
        const target = await readText(`targets/${rev}.md`, options);
        if (cancelled) return;
        targetTexts[rev] = target;
        const evalId = `eval-${String(round).padStart(4, "0")}`;
        const md = await readText(`evaluations/${evalId}/evaluation.md`, options);
        if (cancelled) return;
        mdStates[evalId] = md;
        const revReq = await readText(`evaluations/${evalId}/revision-request.json`, options);
        if (cancelled) return;
        const author = await readText(`evaluations/${evalId}/author-response.json`, options);
        if (cancelled) return;
        roundData.push({ evalId, target, md, revReq, author });
      }
      const hdFiles: Record<string, HdFile> = {};
      for (const id of hdIds) {
        if (cancelled) return;
        for (const candidate of candidateEvals) {
          if (cancelled) return;
          const base = `evaluations/${candidate}/human-decisions/${id}`;
          const jsonText = await readText(`${base}.json`, options);
          if (cancelled) return;
          const md = await readText(`${base}.md`, options);
          if (cancelled) return;
          if (jsonText.state === "missing" && md.state === "missing") continue;
          let json: FileState<JsonObject>;
          if (jsonText.state !== "ok") json = jsonText;
          else {
            const data = parseObject(jsonText.text);
            json = data ? { state: "ok", data } : { state: "unreadable" };
          }
          hdFiles[id] = { json, md, evalId: candidate, rawJson: jsonText.state === "ok" ? jsonText.text : "" };
          break;
        }
      }
      const items: CycleItem[] = [];
      const roundEvalSet = new Set(roundData.map((round) => round.evalId));
      const pushHdItems = (evalId: string | null) => {
        for (const id of hdIds) {
          const file = hdFiles[id];
          if (!file || evalId === null || file.evalId !== evalId) continue;
          if (file.md.state === "ok" || file.json.state === "ok") {
            items.push({ kind: "human-decision", ref: id, preview: file.md.state === "ok" ? file.md.text : file.rawJson });
          }
        }
      };
      for (const round of roundData) {
        if (round.target.state === "ok") items.push({ kind: "proposal", ref: `${proposalId}-r${roundData.indexOf(round) + 1}`, preview: round.target.text });
        if (round.md.state === "ok") items.push({ kind: "evaluation", ref: round.evalId, preview: round.md.text });
        if (round.revReq.state === "ok") {
          items.push({ kind: "revision-request", ref: `evaluations/${round.evalId}/revision-request.json`, preview: round.revReq.text });
        }
        pushHdItems(round.evalId);
        if (round.author.state === "ok") {
          items.push({ kind: "author-response", ref: `evaluations/${round.evalId}/author-response.json`, preview: round.author.text });
        }
      }
      for (const id of hdIds) {
        const file = hdFiles[id];
        if (!file || roundEvalSet.has(file.evalId)) continue;
        if (file.md.state === "ok" || file.json.state === "ok") {
          items.push({ kind: "human-decision", ref: id, preview: file.md.state === "ok" ? file.md.text : file.rawJson });
        }
      }
      let accEntries: Array<{ name: string; type: "dir" | "file" }> = [];
      try {
        accEntries = await getDir("acceptances", options);
      } catch {
        accEntries = [];
      }
      if (cancelled) return;
      const accFiles = accEntries
        .filter((entry) => entry.type === "file" && /^acceptance-\d{4}\.json$/.test(entry.name))
        .map((entry) => entry.name)
        .sort();
      const currentRevisionId = typeof evaluation.current_proposal_revision_id === "string" ? evaluation.current_proposal_revision_id : null;
      const requestRevisionNo = typeof proposal?.revision_no === "number" ? proposal.revision_no : null;
      const accRows: AcceptanceRow[] = [];
      for (const filename of accFiles) {
        if (cancelled) return;
        const expectedId = filename.slice(0, -".json".length);
        const fileState = await readText(`acceptances/${filename}`, options);
        if (cancelled) return;
        const parsed = fileState.state === "ok" ? parseObject(fileState.text) : null;
        const record = parsed ?? {};
        const id = typeof record.acceptance_id === "string" && record.acceptance_id !== "" ? record.acceptance_id : expectedId;
        const revId = typeof record.proposal_revision_id === "string" && isRevisionId(record.proposal_revision_id)
          ? record.proposal_revision_id : null;
        let snapshotText: string | null = null;
        if (revId) {
          if (!(revId in targetTexts)) {
            targetTexts[revId] = await readText(`targets/${revId}.md`, options);
            if (cancelled) return;
          }
          const target = targetTexts[revId];
          snapshotText = target.state === "ok" ? target.text : null;
        }
        const errors = fileState.state === "ok"
          ? acceptanceValidityErrors(record, snapshotText, currentRevisionId, requestRevisionNo, expectedId) : ["unreadable"];
        accRows.push({
          id, valid: errors.length === 0,
          kind: typeof record.acceptance_kind === "string" ? record.acceptance_kind : "unknown", record,
        });
        items.push({ kind: "acceptance", ref: id, preview: fileState.state === "ok" ? fileState.text : JSON.stringify(record) });
      }
      if (cancelled) return;
      setCycle(items);
      setHds(hdFiles);
      setAcceptances(accRows);
      setEvaluationMd((safeEvalId ? mdStates[safeEvalId] : undefined) ?? { state: "missing" });
      setSelected((prev) => (prev !== null && prev < items.length ? prev : null));
      setReady(true);
    })();
    return () => { cancelled = true; };
    // signature captures the cycle-relevant state pointers and status.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase, signature]);
  if (!ready) return null;
  const decisionData = decision.state === "ok" ? decision.data : null;
  const decisionLabel = decisionData ? outcomeLabel(decisionData.outcome) : null;
  const autoOutcome = decisionData ? (decisionLabel ? String(decisionData.outcome) : "unknown") : decision.state;
  const autoRule = decisionData ? text(decisionData.rule_id) : "—";
  const autoCodes = decisionData ? (asArray(decisionData.reason_codes).map(String).join("、") || "—") : "—";
  const hdRows = hdIds
    .map((id) => ({ id, file: hds[id] }))
    .filter((row): row is { id: string; file: HdFile } => row.file !== undefined && row.file.json.state === "ok");
  const downstream: string[] = [];
  for (const { file } of hdRows) {
    if (file.json.state !== "ok") continue;
    const data = file.json.data;
    for (const item of [...asArray(data.required_changes), ...asArray(data.conditions)]) {
      if (typeof item === "string" && item !== "") downstream.push(item);
    }
    for (const waiver of asArray(data.waivers)) {
      if (!isPlainObject(waiver)) continue;
      for (const cond of asArray(waiver.conditions)) if (typeof cond === "string" && cond !== "") downstream.push(cond);
    }
  }
  const downstreamText = [...new Set(downstream)].join("；") || "无";
  const manifestEval = manifest && isPlainObject(manifest.evaluation) ? manifest.evaluation : null;
  const frozenTemplate = manifestEval && typeof manifestEval.template_version === "string" && manifestEval.template_version !== ""
    ? manifestEval.template_version : REPORT_TEMPLATE_VERSION;
  const reportVersion = evaluationMd.state === "ok" ? reportHeaderVersion(evaluationMd.text) : null;
  const versionError = evaluationMd.state === "ok" && reportVersion !== frozenTemplate;
  return (
    <div className="se-evaluation-cycle">
      <section data-testid="evaluation-cycle" className="se-panel">
        <h3 className="se-panel-title">评价周期</h3>
        <div className="se-cycle-items">
          {cycle.map((item, index) => (
            <button
              key={index}
              type="button"
              data-testid={`cycle-item-${index}`}
              data-kind={item.kind}
              data-ref={item.ref}
              data-selected={selected === index ? "true" : "false"}
              onClick={() => setSelected(index)}
            >
              {item.kind} · {item.ref}
            </button>
          ))}
        </div>
        <pre data-testid="cycle-preview" className="se-pre">
          {selected !== null && cycle[selected] ? cycle[selected].preview : ""}
        </pre>
      </section>
      <section data-testid="decision-package" className="se-panel">
        <h3 className="se-panel-title">决策包</h3>
        <div data-outcome={autoOutcome} data-rule-id={autoRule}>
          自动决定：{decisionLabel ?? "—"} · 规则 {autoRule} · 原因 {autoCodes}
        </div>
        {hdRows.map(({ id, file }) => {
          if (file.json.state !== "ok") return null;
          const data = file.json.data;
          const waivers = asArray(data.waivers).filter(isPlainObject);
          return (
            <div key={id} data-testid={`human-decision-${id}`} data-decision={text(data.decision)}>
              <div>人工决定 {id} · 选择 {text(data.decision)} · 理由 {text(data.reason)}</div>
              <div>要求修改：{listText(data.required_changes)}</div>
              <div>条件：{listText(data.conditions)}</div>
              <div>extra_revisions：{text(data.extra_revisions, "0")}</div>
              <div>自动决定：{text(data.automation_decision_id)} · 命令文件：{text(data.command_file)}</div>
              {waivers.map((waiver) => {
                const findingId = text(waiver.finding_id);
                return (
                  <div key={findingId} data-testid={`waiver-${findingId}`}>
                    豁免 {findingId} · 理由 {text(waiver.reason)} · 接受风险 {text(waiver.accepted_risk)} · 条件 {listText(waiver.conditions)}
                  </div>
                );
              })}
            </div>
          );
        })}
        <div data-testid="downstream-constraints">下游约束：{downstreamText}</div>
      </section>
      {hdIds.map((id) => {
        const md = hds[id]?.md;
        if (!md) return null;
        if (md.state === "unreadable") return <div key={`err-${id}`} data-testid={`hd-report-error-${id}`}>报告不可读</div>;
        if (md.state !== "ok") return null;
        const missing = hdReportMissing(md.text);
        return (
          <div key={`hd-${id}`}>
            <pre data-testid={`hd-report-${id}`} className="se-pre">{md.text}</pre>
            {missing.length > 0 ? <div data-testid={`hd-report-error-${id}`}>缺少标题或章节：{missing.join("、")}</div> : null}
          </div>
        );
      })}
      <section data-testid="evaluation-report" data-state={evaluationMd.state} className="se-panel">
        <h3 className="se-panel-title">评价报告</h3>
        {versionError ? <div data-testid="report-version-error">报告模板版本与冻结版本不一致或缺失</div> : null}
        {evaluationMd.state === "ok" ? (
          <pre data-testid="evaluation-report-text" className="se-pre">{evaluationMd.text}</pre>
        ) : (
          <div>{evaluationMd.state}</div>
        )}
      </section>
      <section data-testid="acceptances-panel" className="se-panel">
        <h3 className="se-panel-title">接受记录</h3>
        {acceptances.length === 0 ? (
          <div>尚无接受记录</div>
        ) : acceptances.map((row) => (
          <div key={row.id} data-testid={`acceptance-${row.id}`} data-kind={row.kind} data-valid={row.valid ? "true" : "false"}>
            <div>{row.id} · {row.kind} · {row.valid ? "有效：可进入 requirement" : "已失效/不可消费"}</div>
            <div>方案修订：{text(row.record.proposal_revision_id)} · 条件：{listText(row.record.conditions)}</div>
            {asArray(row.record.waived_blocking_findings).filter(isPlainObject).map((waiver) => {
              const findingId = text(waiver.finding_id);
              return (
                <div key={`aw-${findingId}`} data-testid={`acceptance-waiver-${findingId}`}>
                  豁免 {findingId} · 问题 {text(waiver.claim)} · 风险 {text(waiver.risk)} · 理由 {text(waiver.reason)} · 条件 {listText(waiver.conditions)}
                </div>
              );
            })}
          </div>
        ))}
      </section>
    </div>
  );
}
