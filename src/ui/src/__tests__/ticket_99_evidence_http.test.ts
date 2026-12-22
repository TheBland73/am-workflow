// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";
import { RUN_PREVIEW_MAX_BYTES } from "../../../shared/app-contract.ts";
import { HttpRunDataPort } from "../core/run/index.ts";

const roots: string[] = [];
const services: AppServiceInstance[] = [];
afterEach(async () => {
  for (const service of services.splice(0)) await service.close();
  for (const root of roots.splice(0)) await rm(root, { recursive: true, force: true });
});

const RUN = "20261222T120000000000Z-evidence99";

async function startFixture() {
  const root = await mkdtemp(join(tmpdir(), "se-ticket99-http-"));
  roots.push(root);
  const runsDir = join(root, "runs");
  const assetsDir = join(root, "assets");
  const run = join(runsDir, RUN);
  await mkdir(join(run, "artifacts"), { recursive: true });
  await mkdir(join(run, "logs", "TCK-001"), { recursive: true });
  await mkdir(assetsDir, { recursive: true });
  await writeFile(join(run, "manifest.json"), JSON.stringify({ run_id: RUN }));
  await writeFile(join(run, "state.json"), JSON.stringify({ run_id: RUN, status: "running" }));
  const lines = [
    { event: "task_created", seq: 1, ts: "2026-12-22T12:00:00Z", task_id: "T-1" },
    { event: "ticket_selected", seq: 2, ts: "2026-12-22T12:00:01Z", ticket: "TCK-001" },
    { event: "future_event", seq: 3, ts: "2026-12-22T12:00:02Z", note: "保留原始事件" },
  ].map((entry) => JSON.stringify(entry));
  await writeFile(join(run, "events.jsonl"), lines.join("\n") + "\n", "utf8");
  await writeFile(join(run, "artifacts", "design.md"), "alpha beta gamma\n<script>window.__pwned=1</script>\n", "utf8");
  await writeFile(join(run, "artifacts", "task.md"), new Uint8Array([0x41, 0x00, 0x42]));
  await writeFile(join(run, "artifacts", "test.md"), new Uint8Array([0xff, 0xfe, 0x41]));
  await writeFile(join(run, "artifacts", "secret.md"), "not a published artifact name\n", "utf8");
  await writeFile(join(run, "logs", "TCK-001", "run.log"), "原始日志\n", "utf8");
  await writeFile(join(root, "outside-secret.txt"), "never exposed", "utf8");
  const service = createAppService({ appInfo: { name: "ticket99", version: "0.0.0", platform: "win32" }, runsDir, assetsDir, secureCookies: false });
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
  return { run, port: new HttpRunDataPort({ baseUrl: address.origin, fetchImpl: authedFetch }), lines };
}

describe("#99 real read-only evidence transport", () => {
  it("walks byte-addressed complete lines backwards through the real service without duplication", async () => {
    const { port, lines } = await startFixture();
    const collected: string[] = [];
    let before: number | null = null;
    for (let count = 0; count < 20; count += 1) {
      const page = await port.readEventPage!(RUN, { before, limitBytes: 125 });
      expect(page.ok).toBe(true);
      if (!page.ok) throw new Error("expected an event page");
      expect(page.data.kind).toBe("event-page");
      expect(page.data.text === "" || page.data.text.endsWith("\n")).toBe(true);
      collected.unshift(...page.data.text.split("\n").filter(Boolean));
      if (page.data.nextBefore === null) break;
      expect(page.data.nextBefore).toBeLessThan(page.data.endOffset);
      if (before !== null) expect(page.data.nextBefore).toBeLessThan(before);
      before = page.data.nextBefore;
    }
    expect(collected).toEqual(lines);
  });

  it("bounds preview reads and separates text, binary, undecodable and missing content", async () => {
    const { port } = await startFixture();
    const text = await port.readFilePreview!(RUN, "artifacts/design.md", { limitBytes: 10 });
    expect(text).toMatchObject({ ok: true, data: { state: "text", text: "alpha beta", bytesRead: 10, truncated: true } });
    const binary = await port.readFilePreview!(RUN, "artifacts/task.md");
    expect(binary).toMatchObject({ ok: true, data: { state: "binary", text: null, truncated: false } });
    const broken = await port.readFilePreview!(RUN, "artifacts/test.md");
    expect(broken).toMatchObject({ ok: true, data: { state: "undecodable", text: null, truncated: false } });
    const missing = await port.readFilePreview!(RUN, "artifacts/spec.md");
    expect(missing.ok).toBe(false);
    if (!missing.ok) expect(missing.error.kind).toBe("missing");
  });

  it("rejects unlisted paths, oversized limits and non-file previews without writing", async () => {
    const { port } = await startFixture();
    for (const path of ["artifacts/secret.md", "../outside-secret.txt", "artifacts/../manifest.json"]) {
      const denied = await port.readFilePreview!(RUN, path);
      expect(denied.ok).toBe(false);
      if (!denied.ok) expect(denied.error.kind).toBe("forbidden");
    }
    expect((await port.readFilePreview!(RUN, "artifacts/design.md", { limitBytes: RUN_PREVIEW_MAX_BYTES + 1 })).ok).toBe(false);
    expect((await port.readFilePreview!(RUN, "artifacts")).ok).toBe(false);
    const log = await port.readFilePreview!(RUN, "logs/TCK-001/run.log");
    expect(log).toMatchObject({ ok: true, data: { path: "logs/TCK-001/run.log", state: "text", text: "原始日志\n" } });
  });
});
