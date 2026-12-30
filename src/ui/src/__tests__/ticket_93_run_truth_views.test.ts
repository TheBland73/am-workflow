import { describe, expect, it } from "vitest";
import {
  ACCEPTANCE_KIND_VALUES,
  DOC_STATUS_VALUES,
  NODE_TYPE_VALUES,
  projectAcceptance,
  projectGraph,
  projectLayout,
  projectState,
  readEnum,
  ROLE_VALUES,
  RUN_STATUS_VALUES,
  TASK_STATUS_VALUES,
  TICKET_STATUS_VALUES,
} from "../core/run/index.ts";

describe("#93 closed vocabularies", () => {
  it("reads only registered values and distinguishes missing, unrecognized and empty", () => {
    expect(RUN_STATUS_VALUES).toEqual(["running", "paused", "needs_human", "completed", "failed"]);
    expect(TASK_STATUS_VALUES).toHaveLength(7);
    expect(TICKET_STATUS_VALUES).toContain("FAILED_DRIFT");
    expect(DOC_STATUS_VALUES).toEqual(["draft", "approved", "frozen"]);
    expect(ACCEPTANCE_KIND_VALUES).toEqual(["auto", "human", "human_waiver"]);
    expect(ROLE_VALUES).toHaveLength(8);
    expect(NODE_TYPE_VALUES).toContain("evaluation");
    expect(readEnum("runStatus", "needs_human")).toMatchObject({ state: "known", value: "needs_human", raw: "needs_human" });
    expect(readEnum("taskStatus", "RUNNING").display).toBe("运行中");
    expect(readEnum("docStatus", "draft").display).toBe("doc:draft");
    expect(readEnum("runStatus", "NEEDS_HUMAN")).toMatchObject({ state: "unrecognized", value: null, raw: "NEEDS_HUMAN", display: "未识别" });
    expect(readEnum("runStatus", "")).toMatchObject({ state: "unrecognized", value: null, raw: "", display: "未识别" });
    expect(readEnum("runStatus", 42)).toMatchObject({ state: "unrecognized", raw: "42" });
    expect(readEnum("runStatus", new String("running"))).toMatchObject({ state: "unrecognized", value: null, raw: "running", display: "未识别" });
    expect(readEnum("runStatus", null)).toMatchObject({ state: "missing", value: null, raw: null, display: "—" });
    expect(readEnum("runStatus", undefined)).toEqual({ state: "missing", value: null, raw: null, display: "—" });
    expect(readEnum("docStatus", "approved").display).not.toBe(readEnum("docStatus", "draft").display);
  });
});

describe("#93 state truth view", () => {
  it("projects only state.json facts while retaining raw values and warning on unknown status", () => {
    const running = ["T1-a1"];
    const raw = {
      run_id: "r-1", seq: 7, status: "running",
      tasks: [null, { id: "T1", status: "DONE", attempt: 0 }, { id: "T2", status: "done-ish" }],
      tickets: [{ id: "T1-a1", task_id: "T1", attempt_no: 0, node_id: "n1", role: "coder", executor: "direct", status: "INTERRUPTED" }],
      running, queue: ["T2"], quarantine: [42],
      evaluation: {
        status: "waiting_human", cycle_id: "ecycle-0001", current_round: 2, current_evaluation_id: "eval-0002",
        current_proposal_revision_id: "proposal-0001-r2", current_proposal_hash: "sha256:x", last_decision_id: "evaldec-0002",
        current_acceptance_id: null, revisions_used: 1, max_revisions: 2, waiting_human: { round_no: 2 },
        human_decision_ids: ["hd-0001", 7], budget_adjustments: [{ extra_revisions: 1 }],
      },
    };
    const view = projectState(raw);
    expect(view.raw).toBe(raw);
    expect(view).toMatchObject({ seq: 7, runId: "r-1", status: { value: "running" } });
    expect(view.tasks.map((task) => [task.index, task.id, task.status.state])).toEqual([[1, "T1", "known"], [2, "T2", "unrecognized"]]);
    expect(view.tasks[0].raw).toBe(raw.tasks[1]);
    expect(view.tasks[0].status.display).toBe("完成");
    expect(view.warnings.some((warning) => warning.includes("done-ish"))).toBe(true);
    expect(view.tickets[0]).toMatchObject({ index: 0, taskId: "T1", attemptNo: 0, nodeId: "n1", role: "coder", executor: "direct", status: { value: "INTERRUPTED" } });
    expect(view.running).toEqual(running);
    expect(view.running).not.toBe(running);
    expect(view.queue).toEqual(["T2"]);
    expect(view.quarantine).toEqual([42]);
    expect(view.evaluation).toMatchObject({
      raw: raw.evaluation, status: { value: "waiting_human" }, cycleId: "ecycle-0001", currentEvaluationId: "eval-0002",
      currentProposalRevisionId: "proposal-0001-r2", currentProposalHash: "sha256:x", lastDecisionId: "evaldec-0002",
      currentAcceptanceId: null, currentRound: 2, revisionsUsed: 1, maxRevisions: 2,
      waitingHuman: { round_no: 2 }, humanDecisionIds: ["hd-0001"], budgetAdjustments: [{ extra_revisions: 1 }],
    });
  });

  it("is total on malformed and partial inputs without inventing data", () => {
    for (const raw of [null, [], "state", 0]) {
      const view = projectState(raw);
      expect(view).toMatchObject({ raw, seq: null, runId: null, tasks: [], tickets: [], running: [], queue: [], quarantine: [], evaluation: null });
      expect(view.status.state).toBe("missing");
      expect(view.warnings.length).toBeGreaterThan(0);
    }
    const partial = projectState({ seq: -1, status: "unknown", evaluation: "bad", tasks: "bad" });
    expect(partial.seq).toBeNull();
    expect(partial.status.state).toBe("unrecognized");
    expect(partial.evaluation).toBeNull();
    expect(partial.warnings.length).toBeGreaterThanOrEqual(3);
  });
});

describe("#93 graph truth view", () => {
  it("projects the real workflow/tasks shape, fallback labels and closed node/role classification", () => {
    const raw = {
      workflow: {
        nodes: [
          { id: "n1", type: "execute", label: "实现", role: "coder", ticket_kind: "coding" },
          { id: "n2", type: "evaluation" }, { id: "n3", type: "teleport", label: "X" }, { id: "n4", type: "verify", role: "wizard" },
          { id: "n5", type: "not-real" }, { id: "n6", type: "gate", label: "" },
        ],
        edges: [{ from: "n1", to: "n2", condition: "pass" }, { from: "n2", to: "n3" }, { from: "n1" }],
        playbooks: { "coding.v1": { entry: "n1" } },
      },
      tasks: [{ id: "T1", title: "做", phase: "coding", kind: "coding", deps: ["T0", 7], allowed_files: ["a.py", null], anchors: ["A1"] }, { title: "bad" }],
      template_frozen_at: "2026-12-22T00:00:00Z", task_graph_sealed_at: null,
    };
    const view = projectGraph(raw);
    expect(view.raw).toBe(raw);
    expect(view.nodes[0]).toMatchObject({ id: "n1", type: "execute", typeRaw: "execute", typeRecognized: true, label: "实现", role: "coder", ticketKind: "coding" });
    expect(view.nodes[1]).toMatchObject({ id: "n2", type: "evaluation", label: "evaluation", role: null });
    expect(view.nodes[2]).toMatchObject({ id: "n3", type: "unknown", typeRaw: "teleport", typeRecognized: false, label: "X", role: null });
    expect(view.nodes[3]).toMatchObject({ id: "n4", label: "verify", role: null });
    expect(view.nodes[4]).toMatchObject({ id: "n5", type: "unknown", label: "n5" });
    expect(view.nodes[5].label).toBe("gate");
    expect(view.edges).toHaveLength(2);
    expect(view.edges[0]).toMatchObject({ from: "n1", to: "n2", condition: "pass", raw: raw.workflow.edges[0] });
    expect(view.edges[1].condition).toBeNull();
    expect(view.tasks).toHaveLength(1);
    expect(view.tasks[0]).toMatchObject({ id: "T1", title: "做", phase: "coding", kind: "coding", deps: ["T0"], allowedFiles: ["a.py"], anchors: ["A1"] });
    expect(view.playbooks).toEqual({ "coding.v1": { entry: "n1" } });
    expect(view.templateFrozenAt).toBe("2026-12-22T00:00:00Z");
    expect(view.taskGraphSealedAt).toBeNull();
    expect(view.warnings.length).toBeGreaterThan(0);
  });

  it("returns safe absent sections for non-objects and partial drafts", () => {
    for (const raw of [null, [], "x"]) {
      const view = projectGraph(raw);
      expect(view).toMatchObject({ raw, nodes: [], edges: [], tasks: [], playbooks: null, templateFrozenAt: null, taskGraphSealedAt: null });
      expect(view.warnings.length).toBeGreaterThan(0);
    }
    expect(projectGraph({}).nodes).toEqual([]);
    expect(projectGraph({ workflow: { nodes: "bad" } }).warnings.length).toBeGreaterThanOrEqual(3);
  });
});

describe("#93 strict layout projection", () => {
  it("maps valid locations and ignores only foreign node ids when membership is supplied", () => {
    const raw = { viewport: { x: -10, y: 20.5, zoom: 0.1 }, nodes: { n1: { x: 0, y: -3 }, ghost: { x: 1, y: 2 } } };
    const before = JSON.stringify(raw);
    const view = projectLayout(raw, ["n1"]);
    expect(view).toMatchObject({ valid: true, viewport: { x: -10, y: 20.5, zoom: 0.1 }, nodes: { n1: { x: 0, y: -3 } }, ignoredNodeIds: ["ghost"], warnings: [] });
    expect(JSON.stringify(raw)).toBe(before);
    expect(projectLayout({ nodes: {} })).toMatchObject({ valid: true, viewport: null, nodes: {} });
    expect(projectLayout({ nodes: {} }, null)).toMatchObject({ valid: true, nodes: {} });
    expect(projectLayout({ nodes: {}, viewport: { x: 0, y: 0, zoom: 4 } }).viewport).toEqual({ x: 0, y: 0, zoom: 4 });
  });

  it.each([
    null, [], "layout", {}, { nodes: {}, viewport: null }, { schema_version: 1, nodes: {} }, { viewport: { x: 0, y: 0, zoom: 1 } },
    { nodes: {}, viewport: { x: 0, y: 0, zoom: 0.099 } },
    { viewport: { x: 0, y: 0, zoom: 4.01 } }, { viewport: { x: Number.NaN, y: 0, zoom: 1 } },
    { viewport: { x: 0, y: 0 } }, { viewport: "fit" }, { nodes: [] },
    { nodes: { n1: { x: "1", y: 2 } } }, { nodes: { n1: { x: 1, y: null } } }, { nodes: { n1: { x: 1 } } },
  ])("rejects the whole layout without throwing: %j", (raw) => {
    expect(projectLayout(raw)).toMatchObject({ valid: false, viewport: null, nodes: {}, ignoredNodeIds: [] });
    expect(projectLayout(raw).warnings.length).toBeGreaterThan(0);
  });
});

describe("#93 acceptance record classification", () => {
  const base = {
    acceptance_id: "acceptance-0001", evaluation_id: "eval-0002", decision_id: "evaldec-0002",
    proposal_revision_id: "proposal-0001-r2", proposal_hash: "sha256:abc", proposal_path: "targets/proposal-0001-r2.md",
    accepted_at: "2026-12-22T00:00:00Z", acceptance_kind: "auto", human_decision_id: null,
    waived_blocking_findings: [], conditions: [], advisory_findings: [{ id: "f1" }],
  };
  it("accepts auto, human and human_waiver records under their distinct evidence rules", () => {
    const auto = projectAcceptance(base);
    expect(auto).toMatchObject({ valid: true, raw: base, acceptanceId: "acceptance-0001", evaluationId: "eval-0002", decisionId: "evaldec-0002", humanDecisionId: null, warnings: [] });
    expect(auto.acceptanceKind).toMatchObject({ state: "known", value: "auto", display: "自动接受" });
    expect(auto.advisoryFindings).toEqual([{ id: "f1" }]);
    expect(projectAcceptance({ ...base, acceptance_kind: "human", human_decision_id: "hd-0001", conditions: ["先补测试"] }))
      .toMatchObject({ valid: true, humanDecisionId: "hd-0001", acceptanceKind: { display: "人工接受" } });
    expect(projectAcceptance({ ...base, acceptance_kind: "human_waiver", human_decision_id: "hd-0001", waived_blocking_findings: [{ id: "f2" }] }))
      .toMatchObject({ valid: true, waivedBlockingFindings: [{ id: "f2" }], acceptanceKind: { display: "人工豁免接受" } });
  });
  it("rejects inconsistent or incomplete records while retaining known fields and raw", () => {
    const cases = [
      { ...base, acceptance_kind: "automatic" }, { ...base, human_decision_id: "hd-0001" },
      { ...base, waived_blocking_findings: [1] }, { ...base, conditions: [1] }, { ...base, accepted_at: "" },
      { ...base, acceptance_kind: "human", human_decision_id: null },
      { ...base, acceptance_kind: "human", human_decision_id: "hd-0001", waived_blocking_findings: [1] },
      { ...base, acceptance_kind: "human_waiver", human_decision_id: "hd-0001", waived_blocking_findings: [] },
      { ...base, proposal_hash: "" }, { ...base, waived_blocking_findings: null },
    ];
    for (const raw of cases) {
      const view = projectAcceptance(raw);
      expect(view.valid).toBe(false);
      expect(view.raw).toBe(raw);
      expect(view.acceptanceId).toBe("acceptance-0001");
      expect(view.warnings.length).toBeGreaterThan(0);
    }
    for (const raw of [null, [], "acceptance"]) expect(projectAcceptance(raw)).toMatchObject({ valid: false, raw, acceptanceId: null });
  });
});
