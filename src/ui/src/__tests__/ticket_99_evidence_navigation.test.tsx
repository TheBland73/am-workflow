import { useCallback, useState } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModuleContext, NavigationLocation } from "../core/registry";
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

  it("ignores another run and hands its own task, ticket and node locates to the mounted flow view", () => {
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    act(() => expect(requestRunLocate({ runId: "another-run", target: { kind: "evaluation", roundNo: 1 } })).toBe(false));
    expect(navigate).not.toHaveBeenCalled();
    expect(notify).not.toHaveBeenCalled();
    at("?tab=evidence&keep=1&focusKind=event&focusId=9&file=artifacts/a.md&view=tree&node=OLD&attempt=2");
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "task", taskId: "T-1" } })).toBe(true));
    expect(navigate).toHaveBeenLastCalledWith({ moduleId: "flow", viewId: "flow.flow", runId: RUN });
    let query = new URLSearchParams(window.location.search);
    expect(query.get("tab")).toBe("flow");
    expect(query.get("node")).toBe("T-1");
    expect(query.get("keep")).toBe("1");
    for (const stale of ["view", "attempt", "focusKind", "focusId", "file", "dir", "ticket"]) expect(query.has(stale)).toBe(false);
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.files", target: { kind: "ticket", ticketId: "TCK-001" } })).toBe(true));
    expect(navigate).toHaveBeenLastCalledWith({ moduleId: "flow", viewId: "flow.flow", runId: RUN });
    query = new URLSearchParams(window.location.search);
    expect(query.get("tab")).toBe("flow");
    expect(query.get("node")).toBe("ticket:TCK-001");
    expect(query.get("keep")).toBe("1");
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "node", nodeId: "node-1" } })).toBe(true));
    expect(navigate).toHaveBeenLastCalledWith({ moduleId: "flow", viewId: "flow.flow", runId: RUN });
    query = new URLSearchParams(window.location.search);
    expect(query.get("node")).toBe("node-1");
    expect(notify).not.toHaveBeenCalled();
  });

  it("takes its own log locate to evidence files and clears flow locator state", () => {
    at("?tab=flow&keep=1&view=tree&node=T-1&attempt=2&evidence=log&ref=x&focusKind=task&focusId=T-1");
    const { value, navigate, notify } = context();
    render(<EvidenceView context={value} />);
    act(() => expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "log", ticketId: "TCK-001", file: "result.json" } })).toBe(true));
    expect(navigate).toHaveBeenCalledWith({ moduleId: "evidence", viewId: "evidence.files", runId: RUN });
    expect(notify).not.toHaveBeenCalled();
    const query = new URLSearchParams(window.location.search);
    expect(query.get("keep")).toBe("1");
    expect(query.get("dir")).toBe("logs/TCK-001");
    expect(query.get("file")).toBe("logs/TCK-001/result.json");
    expect(query.get("focusKind")).toBe("log");
    expect(query.get("focusId")).toBe("TCK-001");
    expect(query.get("focusFile")).toBe("logs/TCK-001/result.json");
    for (const stale of ["view", "node", "attempt", "evidence", "ref", "task"]) expect(query.has(stale)).toBe(false);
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

  it("stays on the timeline after a ticket log locate opened the files view", () => {
    at("?tab=evidence&keep=1");
    const notify = vi.fn();
    const calls: NavigationLocation[] = [];
    function Harness(): JSX.Element {
      const [location, setLocation] = useState<NavigationLocation>({ moduleId: "evidence", viewId: "evidence.timeline", runId: RUN });
      const navigate = useCallback((next: NavigationLocation) => {
        calls.push(next);
        setLocation(next);
      }, []);
      const context = {
        capabilities: { active: ["run:read"], has: (capability: string) => capability === "run:read" },
        location, navigate, notify,
      } as ModuleContext;
      return <EvidenceView context={context} />;
    }
    const { container } = render(<Harness />);
    expect(container.querySelector(".evidence-page")?.getAttribute("data-view")).toBe("timeline");
    act(() => { expect(requestRunLocate({ runId: RUN, origin: "evidence.timeline", target: { kind: "log", ticketId: "TCK-001" } })).toBe(true); });
    expect(calls).toEqual([{ moduleId: "evidence", viewId: "evidence.files", runId: RUN }]);
    expect(container.querySelector(".evidence-page")?.getAttribute("data-view")).toBe("files");
    let query = new URLSearchParams(window.location.search);
    expect(query.get("focusKind")).toBe("log");
    expect(query.get("focusId")).toBe("TCK-001");
    expect(query.get("dir")).toBe("logs/TCK-001");
    expect(query.get("keep")).toBe("1");

    fireEvent.click(screen.getByTestId("evidence-tab-timeline"));

    expect(calls).toEqual([
      { moduleId: "evidence", viewId: "evidence.files", runId: RUN },
      { moduleId: "evidence", viewId: "evidence.timeline", runId: RUN },
    ]);
    expect(container.querySelector(".evidence-page")?.getAttribute("data-view")).toBe("timeline");
    expect(screen.getByRole("heading", { name: "事件时间线" })).toBeTruthy();
    expect(screen.getByTestId("evidence-tab-timeline")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("evidence-tab-files")).toHaveAttribute("aria-selected", "false");
    query = new URLSearchParams(window.location.search);
    for (const stale of ["focusKind", "focusId", "focusFile"]) expect(query.has(stale)).toBe(false);
    expect(query.get("dir")).toBe("logs/TCK-001");
    expect(query.get("keep")).toBe("1");
    expect(notify).not.toHaveBeenCalled();
  });

  it("clears only the log focus when the timeline tab is clicked from a focused log file", () => {
    at("?tab=evidence.files&keep=1&focusKind=log&focusId=TCK-001&focusFile=logs/TCK-001/result.json&file=logs/TCK-001/result.json&dir=logs/TCK-001");
    const notify = vi.fn();
    const navigate = vi.fn();
    const value = {
      capabilities: { active: ["run:read"], has: (capability: string) => capability === "run:read" },
      location: { moduleId: "evidence", viewId: "evidence.files", runId: RUN },
      navigate, notify,
    } as ModuleContext;
    render(<EvidenceView context={value} />);
    fireEvent.click(screen.getByTestId("evidence-tab-timeline"));
    expect(navigate).toHaveBeenCalledWith({ moduleId: "evidence", viewId: "evidence.timeline", runId: RUN });
    const query = new URLSearchParams(window.location.search);
    for (const stale of ["focusKind", "focusId", "focusFile"]) expect(query.has(stale)).toBe(false);
    expect(query.get("file")).toBe("logs/TCK-001/result.json");
    expect(query.get("dir")).toBe("logs/TCK-001");
    expect(query.get("keep")).toBe("1");
  });
});
