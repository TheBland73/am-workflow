// @vitest-environment node
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createAppService } from "../../server/app-service";
import type { RunsList } from "../../../shared/app-contract";
import { sortRuns } from "../modules/home/model";

// Exercises the real local app-service over a loopback HTTP port and real
// temporary run directories. Nothing here injects a mocked runs payload.
const root = resolve(process.cwd(), "../..");
let scratch = "";
let service: ReturnType<typeof createAppService> | undefined;
let origin = "";
let cookie = "";

async function seed(id: string, idea: string, projectPath: string, state: Record<string, unknown>): Promise<void> {
  const dir = join(scratch, "runs", id);
  await mkdir(dir, { recursive: true });
  await writeFile(join(dir, "manifest.json"), JSON.stringify({ run_id: id, idea, created_at: "2026-12-23T01:00:00.000Z", project_path: projectPath }), "utf8");
  await writeFile(join(dir, "state.json"), JSON.stringify({ run_id: id, ...state }), "utf8");
}

async function getJson(path: string): Promise<any> {
  const response = await fetch(`${origin}${path}`, { headers: { Cookie: cookie } });
  expect(response.status).toBe(200);
  return response.json();
}

describe("#103 home against the real app-service", () => {
  beforeAll(async () => {
    scratch = await mkdtemp(join(tmpdir(), "se103-home-service-"));
    await mkdir(join(scratch, "runs"), { recursive: true });
    await mkdir(join(scratch, "user-data"), { recursive: true });
    await seed("20261223T0918-notes", "整理评审纪要", "D:/sandbox/notes", {
      status: "needs_human",
      updated_at: "2026-12-23T04:12:00.000Z",
      tasks: [{ id: "t1", status: "NEEDS_HUMAN" }],
      tickets: [],
    });
    await seed("20261223T0835-atlas", "给知识库加标签", "D:/sandbox/atlas", {
      status: "running",
      updated_at: "2026-12-23T03:48:00.000Z",
      tasks: [],
      tickets: [],
    });
    await seed("20261223T0801-task-only", "等待任务的运行", "D:/sandbox/task-only", {
      status: "running",
      updated_at: "2026-12-23T03:30:00.000Z",
      tasks: [{ id: "t2", status: "NEEDS_HUMAN" }],
      tickets: [],
    });
    await seed("20261223T0710-guide", "值班手册", "D:/sandbox/guide", {
      status: "completed",
      updated_at: "2026-12-23T02:25:00.000Z",
      tasks: [],
      tickets: [],
    });
    // A stray file and a directory without manifest/state are not runs.
    await writeFile(join(scratch, "runs", "README.txt"), "not a run", "utf8");
    await mkdir(join(scratch, "runs", "not-a-run"), { recursive: true });
    const supervisor = {
      capabilities: { startNewRun: true, resumeExistingRun: false, submitControlledCommand: false, terminateProcessTree: true },
      evidence: { adapter: "integration-fixture", probedAt: "2026-12-23T04:15:00.000Z", detail: "read only verification" },
      snapshot: () => ({
        capabilities: { startNewRun: true, resumeExistingRun: false, submitControlledCommand: false, terminateProcessTree: true },
        evidence: { adapter: "integration-fixture", probedAt: "2026-12-23T04:15:00.000Z", detail: "read only verification" },
        records: [],
        notices: [],
      }),
      startNewRun: async () => { throw new Error("not used"); },
      stop: async () => { throw new Error("not used"); },
      pause: async () => { throw new Error("not used"); },
      resumeExistingRun: async () => { throw new Error("not used"); },
      shutdown: async () => {},
    };
    service = createAppService({
      appInfo: { name: "Software Engine", version: "0.1.0", platform: process.platform as any },
      runsDir: join(scratch, "runs"),
      assetsDir: join(root, "src/ui/dist"),
      userDataDir: join(scratch, "user-data"),
      projectRoot: root,
      runtimeInfo: { node: process.versions.node },
      supervisor: supervisor as any,
    });
    const address = await service.start();
    origin = address.origin;
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    expect(boot.status).toBe(303);
    cookie = (boot.headers.getSetCookie()[0] ?? "").split(";")[0];
    expect(cookie).toContain("se_session=");
  }, 30000);

  afterAll(async () => {
    await service?.close().catch(() => {});
    if (scratch !== "") await rm(scratch, { recursive: true, force: true });
  });

  it("returns only real run summaries read from the temporary run directory", async () => {
    const payload = await getJson("/api/runs");
    expect(payload.ok).toBe(true);
    const runs = (payload.data as RunsList).runs;
    expect(runs.map((run) => run.runId).sort()).toEqual([
      "20261223T0710-guide",
      "20261223T0801-task-only",
      "20261223T0835-atlas",
      "20261223T0918-notes",
    ]);
    const notes = runs.find((run) => run.runId === "20261223T0918-notes");
    expect(notes).toMatchObject({ projectName: "整理评审纪要", status: "needs_human", pending: true, updatedAt: "2026-12-23T04:12:00.000Z" });
    const taskOnly = runs.find((run) => run.runId === "20261223T0801-task-only");
    expect(taskOnly).toMatchObject({ projectName: "等待任务的运行", status: "running", pending: true });
    const atlas = runs.find((run) => run.runId === "20261223T0835-atlas");
    expect(atlas).toMatchObject({ projectName: "给知识库加标签", status: "running", pending: false });
    expect(sortRuns(runs).map((run) => run.runId)).toEqual([
      "20261223T0918-notes",
      "20261223T0835-atlas",
      "20261223T0801-task-only",
      "20261223T0710-guide",
    ]);
  });

  it("serves the real supervisor snapshot with resume disabled", async () => {
    const payload = await getJson("/api/supervisor");
    expect(payload.data.capabilities).toMatchObject({ resumeExistingRun: false, terminateProcessTree: true });
  });
});
