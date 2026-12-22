import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModuleContext } from "../core/registry";
import { requestRunLocate } from "../core/run";
import EvidenceView from "../modules/evidence/EvidenceView";

const RUN = "20261222T120000000000Z-evidence1";
function context(): { readonly value: ModuleContext; readonly navigate: ReturnType<typeof vi.fn>; readonly notify: ReturnType<typeof vi.fn> } {
  const navigate = vi.fn();
  const notify = vi.fn();
  const value = {
    capabilities: { active: ["run:read"], has: (capability: string) => capability === "run:read" },
    location: { moduleId: "evidence", viewId: "evidence.timeline", runId: RUN },
    navigate, notify,
  } as ModuleContext;
  return { value, navigate, notify };
}
function at(search: string): void {
  window.history.replaceState(null, "", `/runs/${RUN}${search}`);
}
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => { /* transport is intentionally pending */ })));
  at("?tab=evidence");
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("#99 evidence contribution locator", () => {
  it("accepts an evaluation intent and hands the run workbench to the real evaluation view with normalized round URL", () => {
    at("?tab=evidence&keep=1&task=T-1&focusKind=task&focusId=T-1&file=artifacts/a.md&dir=artifacts&evaluationId=eval-0001&round=9&q=old#section-evidence");
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    let accepted = false;
    act(() => { accepted = requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "evaluation", roundNo: 2 } }); });
    expect(accepted).toBe(true);
    expect(navigate).toHaveBeenCalledWith({ moduleId: "evaluation", viewId: "evaluation.dossier", runId: RUN });
    expect(notify).not.toHaveBeenCalled();
    const query = new URLSearchParams(window.location.search);
    expect(query.get("tab")).toBe("evaluation");
    expect(query.get("round")).toBe("2");
    expect(query.get("keep")).toBe("1");
    for (const stale of ["evaluationId", "task", "focusKind", "focusId", "file", "dir", "q"]) expect(query.has(stale)).toBe(false);
    expect(window.location.hash).toBe("#section-evidence");
  });

  it("rejects malformed evaluation identifiers without navigating or changing the address", () => {
    at("?tab=evidence&keep=1");
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    let accepted = true;
    act(() => { accepted = requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "evaluation", evaluationId: "eval-../../bad" } }); });
    expect(accepted).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith(expect.objectContaining({ tone: "error", title: "评价轮次定位无效" }));
    expect(window.location.search).toBe("?tab=evidence&keep=1");
  });

  it("ignores another run and its own workflow links, and explicitly reports that no node receiver is mounted", () => {
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    act(() => expect(requestRunLocate({ runId: "another-run", target: { kind: "evaluation", roundNo: 1 } })).toBe(false));
    expect(navigate).not.toHaveBeenCalled();
    expect(notify).not.toHaveBeenCalled();
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "task", taskId: "T-1" } })).toBe(false));
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.files", target: { kind: "ticket", ticketId: "TCK-001" } })).toBe(false));
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "log", ticketId: "TCK-001" } })).toBe(false));
    expect(navigate).not.toHaveBeenCalled();
    expect(notify).not.toHaveBeenCalled();
    // Reporting "not mounted yet" is an explicit fallback, not an accepted locate.
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "node", nodeId: "node-1" } })).toBe(false));
    expect(navigate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith(expect.objectContaining({ tone: "info", title: "工作流节点尚未接入" }));
  });

  it("accepts an external ticket receiver and clears stale evidence query state", () => {
    at("?tab=evidence&keep=1&task=STALE&focusKind=task&focusId=STALE&file=artifacts/a.md");
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    act(() => expect(requestRunLocate({ runId: RUN, origin: "workflow.verify", target: { kind: "ticket", ticketId: "TCK-002" } })).toBe(true));
    expect(navigate).toHaveBeenCalledWith({ moduleId: "evidence", viewId: "evidence.timeline", runId: RUN });
    expect(notify).not.toHaveBeenCalled();
    const query = new URLSearchParams(window.location.search);
    expect(query.get("keep")).toBe("1");
    expect(query.get("focusKind")).toBe("ticket");
    expect(query.get("focusId")).toBe("TCK-002");
    for (const stale of ["task", "q", "file", "dir"]) expect(query.has(stale)).toBe(false);
  });
});
