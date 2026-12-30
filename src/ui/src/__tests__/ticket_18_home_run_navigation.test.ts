import { describe, expect, it } from "vitest";
import { runPathFromNavigation } from "../workbench/run-route";

describe("ticket 18 shell-to-run navigation", () => {
  it("hands run-bearing navigation to the full-page workbench route", () => {
    expect(runPathFromNavigation({ runId: "run-1" })).toBe("/runs/run-1");
    expect(runPathFromNavigation({ runId: "20261223T101010-abcd.e2e_1" }))
      .toBe("/runs/20261223T101010-abcd.e2e_1");
  });

  it("keeps app-scoped navigation inside the shell and rejects malformed run ids", () => {
    expect(runPathFromNavigation({})).toBeNull();
    expect(runPathFromNavigation({ runId: "" })).toBeNull();
    expect(runPathFromNavigation({ runId: "../api/runs" })).toBeNull();
  });
});
