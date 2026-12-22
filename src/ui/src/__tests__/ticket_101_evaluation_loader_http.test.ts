// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";
import { HttpRunDataPort } from "../core/run/index.ts";
import { contentHash } from "../domain";
import { loadEvaluationLedger } from "../modules/evaluation/loader";

const roots: string[] = [];
const services: AppServiceInstance[] = [];
afterEach(async () => {
  for (const service of services.splice(0)) await service.close();
  for (const root of roots.splice(0)) await rm(root, { recursive: true, force: true });
});

const RUN = "20261222T120000000000Z-eval101";

async function startFixture() {
  const root = await mkdtemp(join(tmpdir(), "se-ticket101-"));
  roots.push(root);
  const runsDir = join(root, "runs");
  const assetsDir = join(root, "assets");
  const run = join(runsDir, RUN);
  await mkdir(runsDir, { recursive: true });
  await mkdir(assetsDir, { recursive: true });
  await mkdir(run, { recursive: true });
  for (const path of [
    "targets", "acceptances", "evaluations/eval-0002/reviews", "evaluations/eval-0002/human-decisions",
  ]) await mkdir(join(run, path), { recursive: true });
  const frozen = "# 冻结方案\n\n正文保持原样。\n";
  const frozenHash = contentHash(frozen);
  const proposal = { revision_id: "proposal-0001-r2", revision_no: 2, content_hash: frozenHash, full_text: frozen };
  const files: Record<string, string> = {
    "manifest.json": JSON.stringify({ run_id: RUN, evaluation: { template_version: "se.evaluation.report.v1" } }),
    "state.json": "\ufeff" + JSON.stringify({
      run_id: RUN, status: "running",
      evaluation: {
        cycle_id: "ecycle-0001", status: "accepted", current_round: 2, current_evaluation_id: "eval-0002",
        current_proposal_revision_id: proposal.revision_id, current_proposal_hash: frozenHash,
        current_acceptance_id: "acceptance-0002", revisions_used: 0, max_revisions: 2, budget_adjustments: [],
      },
    }),
    "targets/proposal-0001-r2.md": frozen,
    "evaluations/eval-0002/request.json": JSON.stringify({ evaluation_id: "eval-0002", round_no: 2, cycle_id: "ecycle-0001", proposal }),
    "evaluations/eval-0002/plan.json": JSON.stringify({ plan_id: "evalplan-0001", max_revisions: 2, template_version: "se.evaluation.report.v1" }),
    "evaluations/eval-0002/input-snapshot.json": JSON.stringify({ round_no: 2, proposal_hash: frozenHash }),
    "evaluations/eval-0002/decision.json": JSON.stringify({
      decision_id: "evaldec-0002", outcome: "pass", next_action: { type: "accept" }, open_blocking_finding_ids: [],
      target: { proposal_revision_id: proposal.revision_id }, budget: { revisions_used: 0, revisions_remaining: 2, max_revisions: 2 },
    }),
    "evaluations/eval-0002/evaluation.md": "report_type: evaluation\nreport_version: se.evaluation.report.v1\nevaluation_id: eval-0002\n\n# 多智能体评价报告\n\n来源正文。\n",
    "evaluations/eval-0002/reviews/requirement.json": JSON.stringify({ seat: "requirement", status: "complete", findings: [] }),
    "evaluations/eval-0002/reviews/feasibility.json": JSON.stringify({ seat: "feasibility", status: "complete", findings: [] }),
    "evaluations/eval-0002/reviews/delivery.json": JSON.stringify({ seat: "delivery", status: "complete", findings: [] }),
    "evaluations/eval-0002/human-decisions/hd-0002.json": JSON.stringify({ human_decision_id: "hd-0002", evaluation_id: "eval-0002", decision: "request_revision" }),
    "evaluations/eval-0002/human-decisions/hd-0002.md": "# 人工决定报告\n\n正文。\n",
    "evaluations/eval-0002/human-decisions/odd.json": "{}",
    "acceptances/acceptance-0002.json": JSON.stringify({
      schema_version: "se.evaluation.acceptance_record.v1", acceptance_id: "acceptance-0002", cycle_id: "ecycle-0001",
      evaluation_id: "eval-0002", decision_id: "evaldec-0002", acceptance_kind: "auto", proposal_revision_id: proposal.revision_id,
      proposal_hash: frozenHash, proposal_path: "targets/proposal-0001-r2.md", accepted_at: "2026-12-22T12:00:00Z",
      human_decision_id: null, goal_ref: { goal_id: "goal-0001", version: "v1", content_hash: frozenHash, path: "targets/goal.json" },
      waived_blocking_findings: [], conditions: [], advisory_findings: [],
    }),
    "evaluations/not-an-eval.json": "{}",
    "acceptances/notes.txt": "ignored",
  };
  for (const [relative, body] of Object.entries(files)) await writeFile(join(run, relative), body, "utf8");
  await writeFile(join(run, "evaluations/eval-0002/request.json.bak"), "{}", "utf8");
  const service = createAppService({ appInfo: { name: "ticket101", version: "0.0.0", platform: "win32" }, runsDir, assetsDir, secureCookies: false });
  services.push(service);
  const address = await service.start();
  const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
  const cookie = boot.headers.get("set-cookie")?.split(";")[0];
  await boot.text();
  expect(cookie).toBeTruthy();
  const authedFetch: typeof fetch = (input, init) => {
    const headers = new Headers(init?.headers);
    headers.set("Cookie", cookie!);
    return fetch(input, { ...init, headers });
  };
  return { baseUrl: address.origin, authedFetch, frozenHash };
}

describe("#101 real read-only HTTP ledger fixture", () => {
  it("loads evaluation directories, root acceptance files and paired human decisions through the authenticated port", async () => {
    const { baseUrl, authedFetch, frozenHash } = await startFixture();
    const ledger = await loadEvaluationLedger(new HttpRunDataPort({ baseUrl, fetchImpl: authedFetch }), RUN);
    expect(ledger.state.state).toBe("ok");
    if (ledger.state.state === "ok") {
      expect(ledger.state.path).toBe("state.json#evaluation");
      expect(ledger.state.data.status).toBe("accepted");
    }
    expect(ledger.manifest.state).toBe("ok");
    expect(ledger.evaluations.map((entry) => entry.id)).toEqual(["eval-0002"]);
    expect(ledger.acceptances.map((entry) => entry.id)).toEqual(["acceptance-0002"]);
    const bundle = ledger.evaluations[0]!;
    expect(bundle.target?.state).toBe("ok");
    if (bundle.target?.state === "ok") expect(contentHash(bundle.target.data)).toBe(frozenHash);
    expect(bundle.humanDecisions.map((entry) => entry.id)).toEqual(["hd-0002"]);
    expect(bundle.humanDecisions[0]!.record.state).toBe("ok");
    expect(bundle.humanDecisions[0]!.report.state).toBe("ok");
    // The HTTP publication whitelist hides unknown fixture names before the UI loader can list them.
    expect(ledger.notices).toEqual([]);
    expect(ledger.notices.join(" ")).not.toContain("hd-0002.md");
  });
});
