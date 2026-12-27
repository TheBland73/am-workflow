// @vitest-environment node
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createAppService } from "../../server/app-service";
import type { RunDetail, RunsList } from "../../../shared/app-contract";
import {
  RUNS_SOURCE_MAX_PATH_LENGTH,
  type RunsSourceSnapshot,
} from "../../../shared/runs-source-contract";

// Real loopback service, real run directories, real preference file. The
// renderer is not involved: these assertions cover the HTTP source of truth
// that lets the home page show runs from a directory other than its startup one.
const root = resolve(process.cwd(), "../..");
let scratch = "";
let service: ReturnType<typeof createAppService> | undefined;
let origin = "";
let cookie = "";
let defaultRuns = "";
let userData = "";
let atlasRuns = "";
let directRuns = "";
let emptyRuns = "";

async function seed(runsRoot: string, runId: string, idea: string): Promise<void> {
  const directory = join(runsRoot, runId);
  await mkdir(directory, { recursive: true });
  await writeFile(join(directory, "manifest.json"), JSON.stringify({
    run_id: runId,
    idea,
    created_at: "2026-12-27T03:00:00.000Z",
    project_path: `D:/sandbox/${runId}`,
  }), "utf8");
  await writeFile(join(directory, "state.json"), JSON.stringify({
    run_id: runId,
    status: "running",
    updated_at: "2026-12-27T03:30:00.000Z",
    tasks: [],
    tickets: [],
  }), "utf8");
}

async function startService(): Promise<void> {
  service = createAppService({
    appInfo: { name: "Software Engine", version: "0.1.0", platform: process.platform as any },
    runsDir: defaultRuns,
    assetsDir: join(root, "src/ui/dist"),
    userDataDir: userData,
    projectRoot: root,
    runtimeInfo: { node: process.versions.node },
    supervisor: { shutdown: async () => {} } as any,
  });
  const address = await service.start();
  origin = address.origin;
  const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
  expect(boot.status).toBe(303);
  cookie = (boot.headers.getSetCookie()[0] ?? "").split(";")[0];
  expect(cookie).toContain("se_session=");
}

async function stopService(): Promise<void> {
  await service?.close().catch(() => {});
  service = undefined;
}

async function getSource(): Promise<RunsSourceSnapshot> {
  const response = await fetch(`${origin}/api/runs-source`, { headers: { Cookie: cookie } });
  expect(response.status).toBe(200);
  const payload = await response.json();
  expect(payload.ok).toBe(true);
  return payload.data as RunsSourceSnapshot;
}

async function postSource(body: Record<string, unknown>, extraHeaders: Record<string, string> = {}): Promise<Response> {
  return fetch(`${origin}/api/runs-source`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: origin, Cookie: cookie, ...extraHeaders },
    body: JSON.stringify(body),
  });
}

async function selectSource(path: string): Promise<RunsSourceSnapshot> {
  const response = await postSource({ path });
  expect(response.status).toBe(200);
  const payload = await response.json();
  expect(payload.ok).toBe(true);
  return payload.data as RunsSourceSnapshot;
}

async function runIds(): Promise<string[]> {
  const response = await fetch(`${origin}/api/runs`, { headers: { Cookie: cookie } });
  expect(response.status).toBe(200);
  const payload = await response.json();
  return (payload.data as RunsList).runs.map((item) => item.runId).sort();
}

beforeEach(async () => {
  scratch = await mkdtemp(join(tmpdir(), "se-runs-source-service-"));
  defaultRuns = join(scratch, "default-runs");
  userData = join(scratch, "user-data");
  atlasRuns = join(scratch, "project", "atlas", "runs");
  directRuns = join(scratch, "direct-runs");
  emptyRuns = join(scratch, "empty");
  await mkdir(userData, { recursive: true });
  await mkdir(emptyRuns, { recursive: true });
  await seed(defaultRuns, "default-only", "默认目录记录");
  await seed(atlasRuns, "atlas-only", "项目目录记录");
  await seed(directRuns, "direct-only", "直接选择的记录");
  await startService();
}, 30000);

afterEach(async () => {
  await stopService();
  if (scratch !== "") await rm(scratch, { recursive: true, force: true });
});

describe("home run source over the real app service", () => {
  it("switches the runs read by the home API, remembers recents, and restores the default", async () => {
    expect(await getSource()).toMatchObject({
      currentPath: resolve(defaultRuns),
      defaultPath: resolve(defaultRuns),
      isDefault: true,
      notice: null,
    });
    expect(await runIds()).toEqual(["default-only"]);

    // Selecting a project finds its runs directory without asking the user to
    // understand SE's internal layout. The next GET /api/runs must follow it.
    const project = await selectSource(join(scratch, "project", "atlas"));
    expect(project).toMatchObject({
      currentPath: resolve(atlasRuns),
      defaultPath: resolve(defaultRuns),
      isDefault: false,
      notice: null,
    });
    expect(await getSource()).toMatchObject({ currentPath: resolve(atlasRuns), isDefault: false });
    expect(await runIds()).toEqual(["atlas-only"]);

    const direct = await selectSource(directRuns);
    expect(direct.currentPath).toBe(resolve(directRuns));
    expect(direct.recentPaths).toContain(resolve(atlasRuns));
    expect(direct.recentPaths).not.toContain(resolve(defaultRuns));
    expect(await runIds()).toEqual(["direct-only"]);

    const resetResponse = await postSource({ reset: true });
    expect(resetResponse.status).toBe(200);
    const reset = (await resetResponse.json()).data as RunsSourceSnapshot;
    expect(reset).toMatchObject({
      currentPath: resolve(defaultRuns),
      defaultPath: resolve(defaultRuns),
      isDefault: true,
      notice: null,
    });
    expect(reset.recentPaths).toContain(resolve(directRuns));
    expect(reset.recentPaths).toContain(resolve(atlasRuns));
    expect(reset.recentPaths).not.toContain(resolve(defaultRuns));
    expect(await runIds()).toEqual(["default-only"]);

    const empty = await selectSource(emptyRuns);
    expect(empty.currentPath).toBe(resolve(emptyRuns));
    expect(await runIds()).toEqual([]);

    const relative = await postSource({ path: "relative/runs" });
    expect(relative.status).toBe(400);
    expect((await relative.json()).ok).toBe(false);
    const tooLong = await postSource({ path: `D:${"\\".repeat(RUNS_SOURCE_MAX_PATH_LENGTH)}` });
    expect(tooLong.status).toBe(400);
    expect((await tooLong.json()).ok).toBe(false);
    // A rejected change leaves the working selection intact.
    expect(await getSource()).toMatchObject({ currentPath: resolve(emptyRuns), isDefault: false });
  });

  it("keeps the selected source across a restart and falls back on a damaged preference", async () => {
    expect((await selectSource(directRuns)).currentPath).toBe(resolve(directRuns));
    await stopService();

    await startService();
    expect(await getSource()).toMatchObject({
      currentPath: resolve(directRuns),
      defaultPath: resolve(defaultRuns),
      isDefault: false,
      notice: null,
    });
    expect(await runIds()).toEqual(["direct-only"]);
    await stopService();

    await writeFile(join(userData, "runs-source.json"), "{definitely not valid json", "utf8");
    await startService();
    const fallback = await getSource();
    expect(fallback).toMatchObject({
      currentPath: resolve(defaultRuns),
      defaultPath: resolve(defaultRuns),
      isDefault: true,
    });
    expect(fallback.notice).not.toBeNull();
    expect(await runIds()).toEqual(["default-only"]);
  });

  it("reads the status of a valid completed state larger than the small-file JSON limit", async () => {
    const runId = "large-completed";
    const directory = join(directRuns, runId);
    await mkdir(directory, { recursive: true });
    await writeFile(join(directory, "manifest.json"), JSON.stringify({
      run_id: runId,
      idea: "大型审查记录",
      created_at: "2026-12-27T02:00:00.000Z",
      sealed_at: "2026-12-27T04:30:00.000Z",
    }), "utf8");
    // Real states grow past 2 MiB with embedded review evidence. The status
    // and task/ticket counts must survive without changing the stored state.
    const largeState = JSON.stringify({
      run_id: runId,
      seq: 96,
      status: "completed",
      created_at: "2026-12-27T02:00:00.000Z",
      updated_at: "2026-12-27T04:20:00.000Z",
      tasks: [{ status: "DONE", output: "ok" }, { status: "DONE", output: "ok" }],
      tickets: [{ status: "DONE", review: "证据".repeat(700_000) }],
      evaluation: { status: "accepted", waiting_human: false },
    }, null, 2);
    expect(Buffer.byteLength(largeState, "utf8")).toBeGreaterThan(2 * 1024 * 1024);
    await writeFile(join(directory, "state.json"), largeState, "utf8");
    expect((await selectSource(directRuns)).currentPath).toBe(resolve(directRuns));

    const listResponse = await fetch(`${origin}/api/runs`, { headers: { Cookie: cookie } });
    expect(listResponse.status).toBe(200);
    const listed = (await listResponse.json()).data as RunsList;
    expect(listed.runs).toContainEqual({
      runId,
      projectName: "大型审查记录",
      status: "completed",
      createdAt: "2026-12-27T02:00:00.000Z",
      updatedAt: "2026-12-27T04:20:00.000Z",
      pending: false,
    });

    const detailResponse = await fetch(`${origin}/api/runs/${runId}`, { headers: { Cookie: cookie } });
    expect(detailResponse.status).toBe(200);
    const detail = (await detailResponse.json()).data as RunDetail;
    expect(detail).toMatchObject({
      runId,
      status: "completed",
      state: { seq: 96, status: "completed", taskCount: 2, ticketCount: 1, pendingCount: 0 },
    });

    // A damaged large snapshot is still identified as a run, but its status
    // is not guessed from a valid-looking prefix.
    await writeFile(join(directory, "state.json"), largeState.slice(0, -2), "utf8");
    const damagedResponse = await fetch(`${origin}/api/runs`, { headers: { Cookie: cookie } });
    const damaged = (await damagedResponse.json()).data as RunsList;
    expect(damaged.runs.find((run) => run.runId === runId)).toMatchObject({ status: "unknown", pending: false });
  });
});
