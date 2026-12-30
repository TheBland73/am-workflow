import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (relative: string): string => fs.readFileSync(path.join(root, relative), "utf8");

describe("ticket 106 legacy production entry boundary", () => {
  it("keeps the default shell and run workbench off the legacy App and stacked data hooks", () => {
    const appBarrel = read("app/index.ts");
    const shellMain = read("shell-main.tsx");
    const mount = read("workbench/mount.tsx");
    expect(appBarrel).toContain("archived component tests only");
    expect(shellMain).not.toMatch(/from\s+["']\.\/app["']/);
    expect(mount).not.toMatch(/from\s+["']\.\.\/app["']/);
    expect(shellMain).not.toMatch(/from\s+["']\.\.?\/(?:state|features)(?:\/|["'])/);
    expect(mount).not.toMatch(/from\s+["']\.\.?\/(?:state|features)(?:\/|["'])/);
  });

  it("uses the same redacted error summary for isolated view and inspector crashes", () => {
    const shell = read("shell/AppShell.tsx");
    expect(shell).toContain("safeErrorText(error)");
    expect(shell).not.toContain("return error.message.trim()");
  });
});
