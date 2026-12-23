/** Shape-only control queue boundary. The orchestrator, never this module, decides semantic validity. */
import * as fsp from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { join } from "node:path";
import { isRunId } from "../../shared/app-contract.ts";
import { validateControl } from "./control.ts";
import { errorCode, readSealState, statOrMissing } from "./run-access.ts";

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const locks = new Map<string, Promise<unknown>>();

export type ControlQueueResult =
  | { readonly status: 202; readonly body: { readonly ok: true; readonly file: string } }
  | { readonly status: 200; readonly body: { readonly ok: true; readonly status: "already_processed" } }
  | { readonly status: 400 | 403 | 404 | 409 | 500; readonly body: { readonly ok: false; readonly error: { readonly code: string; readonly message: string } } };

function fail(status: 400 | 403 | 404 | 409 | 500, code: string, message: string): ControlQueueResult {
  return { status, body: { ok: false, error: { code, message } } };
}

function serial<T>(key: string, task: () => Promise<T>): Promise<T> {
  const previous = locks.get(key) ?? Promise.resolve();
  const current = previous.then(task, task);
  locks.set(key, current);
  return current.finally(() => { if (locks.get(key) === current) locks.delete(key); });
}

/**
 * Validate and enqueue one command. Existing pending keys are never overwritten;
 * done keys are idempotent successes; rejected keys are free by contract.
 */
export async function submitControl(
  runsDir: string,
  runId: string,
  idempotencyKey: unknown,
  body: unknown,
): Promise<ControlQueueResult> {
  if (typeof idempotencyKey !== "string" || !UUID_V4.test(idempotencyKey)) {
    return fail(400, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key must be a UUIDv4");
  }
  const checked = validateControl(body);
  if (!checked.command) return fail(400, checked.code, "command shape is invalid");
  if (!isRunId(runId)) return fail(404, "NOT_FOUND", "run not found");
  const runDir = join(runsDir, runId);
  let seal;
  try { seal = await readSealState(runDir); }
  catch { return fail(500, "MANIFEST_UNREADABLE", "could not read manifest.json"); }
  if (seal.kind === "missing") return fail(404, "NOT_FOUND", "run directory or manifest.json not found");
  if (seal.kind === "invalid") return fail(500, "MANIFEST_UNREADABLE", "manifest.json is not a valid JSON object");
  if (seal.kind === "sealed") return fail(409, "RUN_SEALED", "run is sealed and read-only");

  const key = idempotencyKey.toLowerCase();
  const directory = join(runDir, "control");
  const pending = join(directory, `${key}.json`);
  const done = join(directory, "done", `${key}.json`);
  return serial(pending, async (): Promise<ControlQueueResult> => {
    const temporary = join(directory, `.${key}.${randomUUID()}.tmp`);
    try {
      if (await statOrMissing(done)) return { status: 200, body: { ok: true, status: "already_processed" } };
      await fsp.mkdir(directory, { recursive: true });
      // Write a private, non-queue-named file first. A polling orchestrator sees
      // either the complete command under its final .json name, or no command.
      const handle = await fsp.open(temporary, "wx");
      try {
        await handle.writeFile(`${JSON.stringify(checked.command)}\n`, "utf8");
        await handle.sync();
      } finally {
        await handle.close();
      }
      // A hard link publishes the already-synced inode atomically and, unlike a
      // replace-style rename on Windows, can never overwrite an existing pending key.
      await fsp.link(temporary, pending);
    } catch (error) {
      if (errorCode(error) === "EEXIST") {
        try {
          if (await statOrMissing(done)) return { status: 200, body: { ok: true, status: "already_processed" } };
        } catch { return fail(500, "WRITE_FAILED", "could not stat processed control command"); }
        return fail(409, "DUPLICATE_PENDING", "command with this key is still pending");
      }
      return fail(500, "WRITE_FAILED", "could not write control command");
    } finally {
      await fsp.unlink(temporary).catch(() => {});
    }
    return { status: 202, body: { ok: true, file: `${key}.json` } };
  });
}
