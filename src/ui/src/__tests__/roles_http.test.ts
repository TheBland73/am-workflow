// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createAppService } from "../../server/app-service.ts";
import { ROLE_DEFINITIONS, ROLE_FILES, type RolesCatalog } from "../../shared/roles-contract.ts";

const cleanups: Array<() => Promise<void>> = [];

afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

describe("roles host endpoint", () => {
  it("returns the eight project roles and their three configuration files verbatim", async () => {
    const root = await mkdtemp(join(tmpdir(), "se-roles-"));
    const projectRoot = resolve(process.cwd(), "../..");
    cleanups.push(() => rm(root, { recursive: true, force: true }));
    const service = createAppService({
      appInfo: { name: "roles-test", version: "0.0.0", platform: "win32" },
      runsDir: join(root, "runs"),
      assetsDir: join(root, "assets"),
      projectRoot,
      userDataDir: join(root, "user-data"),
      secureCookies: false,
    });
    cleanups.push(() => service.close());
    const address = await service.start();
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    const cookie = boot.headers.get("set-cookie")?.split(";")[0];
    if (cookie === undefined) throw new Error("missing local session cookie");
    await boot.text();

    const response = await fetch(`${address.origin}/api/roles`, { headers: { Cookie: cookie } });
    expect(response.status).toBe(200);
    const envelope = await response.json() as { ok: boolean; data: RolesCatalog };
    expect(envelope.ok).toBe(true);
    expect(envelope.data.roles.map((role) => [role.code, role.name])).toEqual(
      ROLE_DEFINITIONS.map((role) => [role.code, role.name]),
    );
    for (const role of envelope.data.roles) {
      expect(role.files.map((file) => file.name)).toEqual([...ROLE_FILES]);
      for (const file of role.files) {
        const source = await readFile(join(projectRoot, "roles", role.code, file.name), "utf8");
        expect(file.content).toBe(source);
      }
    }
  });
});
