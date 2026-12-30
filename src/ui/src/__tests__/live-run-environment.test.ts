import { describe, expect, it } from "vitest";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { liveRunEnvironment, prepareProjectFiles } from "../../server/runtime-adapter.ts";

describe("desktop real-provider launch", () => {
  it("enables the live provider by default for a new desktop run", async () => {
    const env = await liveRunEnvironment({ PATH: "x" }, process.cwd(), "linux");
    expect(env.SE_PROVIDER).toBe("1");
    expect(env.SE_AUTOPILOT).toBe("1");
  });

  it("preserves an explicit provider override", async () => {
    const env = await liveRunEnvironment(
      { SE_PROVIDER: "0", SE_AUTOPILOT: "0", DEEPSEEK_API_KEY: "test" },
      process.cwd(),
      "win32",
    );
    expect(env.SE_PROVIDER).toBe("0");
    expect(env.SE_AUTOPILOT).toBe("0");
    expect(env.DEEPSEEK_API_KEY).toBe("test");
  });

  it("seeds an empty project with defaults while preserving existing files", async () => {
    const root = await mkdtemp(join(tmpdir(), "se-launch-template-"));
    try {
      const template = join(root, "template");
      const project = join(root, "project");
      await mkdir(join(template, "roles", "pm"), { recursive: true });
      await mkdir(project, { recursive: true });
      await writeFile(join(template, "se.toml"), "[model]\nname = \"template\"\n", "utf8");
      await writeFile(join(template, "roles", "pm", "role.yaml"), "role: pm\n", "utf8");
      await writeFile(join(template, "roles", "pm", "prompt.md"), "template prompt\n", "utf8");
      await prepareProjectFiles(project, template);
      expect(await readFile(join(project, "se.toml"), "utf8")).toContain("template");
      expect(await readFile(join(project, "roles", "pm", "role.yaml"), "utf8")).toBe("role: pm\n");
      await writeFile(join(project, "roles", "pm", "prompt.md"), "custom prompt\n", "utf8");
      await writeFile(join(project, "se.toml"), "[model]\nname = \"custom\"\n", "utf8");
      await prepareProjectFiles(project, template);
      expect(await readFile(join(project, "roles", "pm", "prompt.md"), "utf8")).toBe("custom prompt\n");
      expect(await readFile(join(project, "se.toml"), "utf8")).toContain("custom");
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  });
});
