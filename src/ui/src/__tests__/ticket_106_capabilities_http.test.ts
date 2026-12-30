// @vitest-environment node
/**
 * #106 host capability endpoint: real loopback envelopes expose run read/control
 * and layout grants without pretending supervisor-only start/resume is present.
 */
import { afterEach, describe, expect, it } from "vitest";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";

const cleanups: Array<() => Promise<void>> = [];

afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

describe("#106 capabilities over HTTP", () => {
  it("projects active read/control/layout facts and inactive supervisor-dependent facts", async () => {
    const root = await mkdtemp(join(tmpdir(), "se-ticket106-"));
    cleanups.push(() => rm(root, { recursive: true, force: true }));
    const service: AppServiceInstance = createAppService({
      appInfo: { name: "ticket106", version: "0.0.0", platform: "win32" },
      runsDir: join(root, "runs"),
      assetsDir: join(root, "assets"),
      projectRoot: root,
      userDataDir: join(root, "user-data"),
      secureCookies: false,
    });
    cleanups.push(() => service.close());
    const address = await service.start();
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    const cookie = boot.headers.get("set-cookie")?.split(";")[0];
    if (cookie === undefined) throw new Error("missing local session cookie");
    await boot.text();
    const response = await fetch(`${address.origin}/api/capabilities`, { headers: { Cookie: cookie } });
    expect(response.status).toBe(200);
    const body = await response.json() as { ok: boolean; data: { items: Array<{ id: string; active: boolean; detail?: string }> } };
    expect(body.ok).toBe(true);
    const byId = new Map(body.data.items.map((item) => [item.id, item]));
    expect(byId.get("run:read")?.active).toBe(true);
    expect(byId.get("run:control")?.active).toBe(true);
    expect(byId.get("run:layout:write")?.active).toBe(true);
    expect(byId.get("run:start")?.active).toBe(false);
    expect(byId.get("run:resume")?.active).toBe(false);
    expect(byId.get("run:control")?.detail).toContain("排队或受理不代表已执行");
    expect(byId.get("run:layout:write")?.detail).toContain("仅未封存");
  });
});
