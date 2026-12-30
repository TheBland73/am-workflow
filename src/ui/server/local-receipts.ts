/**
 * Bounded, application-local receipts for attempts to write control commands.
 * This store lives under the app data directory, never inside a run. Failure
 * to read or write a receipt must not alter command queuing or run evidence.
 */
import { randomUUID } from "node:crypto";
import * as fsp from "node:fs/promises";
import { join } from "node:path";
import {
  LOCAL_RECEIPT_LIMITS, LOCAL_RECEIPTS_SOURCE, LOCAL_RECEIPT_ACTIONS,
  isLocalReceiptLedger, type LocalReceipt, type LocalReceiptAction, type LocalReceiptClear,
  type LocalReceiptLedger, type LocalReceiptOutcome,
} from "../../shared/local-receipts.ts";
import type { ControlQueueResult } from "./control-store.ts";
import { errorCode } from "./run-access.ts";

const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const SAFE_CODE = /^[A-Z][A-Z0-9_]{0,63}$/;
const SAFE_DECISION = /^[a-z][a-z_-]{0,31}$/;
const CONTROL_TYPES = new Set(["pause", "resume", "rerun-ticket", "adjudicate", "evaluation-decision"]);

export class LocalReceiptInputError extends Error {}

export interface LocalReceiptsStore {
  readonly enabled: boolean;
  read(runId: string): Promise<LocalReceiptLedger>;
  clear(runId: string): Promise<LocalReceiptClear>;
  recordControl(runId: string, actionKey: unknown, command: unknown, result: ControlQueueResult): Promise<void>;
  recordClientFailure(runId: string, input: unknown): Promise<LocalReceipt>;
}

function object(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

function safeId(value: unknown): string | null {
  return typeof value === "string" && SAFE_ID.test(value) ? value : null;
}

function actionOf(command: unknown): LocalReceiptAction {
  const raw = object(command);
  const type = typeof raw?.type === "string" && CONTROL_TYPES.has(raw.type) ? raw.type : "unknown";
  if (type === "unknown") {
    return { type: "unknown", taskId: null, evaluationId: null, decision: null,
      killRunning: null, reason: null, requiredChanges: [] };
  }
  const changes = type === "evaluation-decision" && Array.isArray(raw?.required_changes)
    ? raw.required_changes.slice(0, 64)
      .map((item) => cleanMessage(item))
      .filter((item): item is string => item !== null)
    : [];
  return {
    type: type as LocalReceiptAction["type"],
    taskId: safeId(raw?.task_id),
    evaluationId: safeId(raw?.evaluation_id),
    decision: typeof raw?.decision === "string" && SAFE_DECISION.test(raw.decision) ? raw.decision : null,
    killRunning: type === "pause" && typeof raw?.kill_running === "boolean" ? raw.kill_running : null,
    reason: cleanMessage(raw?.reason),
    requiredChanges: changes,
  };
}

function codeOf(value: unknown): string | null {
  return typeof value === "string" && SAFE_CODE.test(value) ? value : null;
}

function cleanMessage(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  return cleaned.length === 0 ? null : cleaned.slice(0, 240);
}

function outcomeOf(status: number, code: string | null): { outcome: LocalReceiptOutcome; status: number | null } {
  if (status === 202) return { outcome: "submitted", status };
  if (status === 200) return { outcome: "processed", status };
  if (status === 409 && code === "DUPLICATE_PENDING") return { outcome: "duplicate_pending", status };
  if (status === 409 && code === "RUN_SEALED") return { outcome: "sealed", status };
  if (status === 400 || status === 403) return { outcome: "rejected_by_service", status };
  // 404, transport/auth failures and malformed responses are not accepted
  // commands. A missing HTTP response is recorded separately by the browser.
  return { outcome: "failed", status: typeof status === "number" && status >= 100 && status <= 599 ? status : null };
}

export function createLocalReceiptsStore(rootDir: string | null, now: () => number = Date.now): LocalReceiptsStore {
  const enabled = rootDir !== null;
  let tail: Promise<unknown> = Promise.resolve();

  function serial<T>(work: () => Promise<T>): Promise<T> {
    const current = tail.then(work, work);
    tail = current.catch(() => undefined);
    return current;
  }

  const fileOf = (runId: string): string => join(rootDir as string, `${runId}.json`);
  const emptyLedger = (runId: string, message: string | null = null): LocalReceiptLedger => ({
    runId, source: LOCAL_RECEIPTS_SOURCE, readable: true, receipts: [], droppedCount: 0,
    limits: LOCAL_RECEIPT_LIMITS, message,
  });
  const unreadableLedger = (runId: string): LocalReceiptLedger => ({
    ...emptyLedger(runId, "本机回执文件损坏或暂时不可读取；其他运行档案未受影响。"),
    readable: false,
  });

  async function writeLedger(ledger: LocalReceiptLedger): Promise<void> {
    const directory = rootDir as string;
    await fsp.mkdir(directory, { recursive: true });
    const target = fileOf(ledger.runId);
    const temporary = join(directory, `.${ledger.runId}.${randomUUID()}.tmp`);
    let handle: fsp.FileHandle | null = null;
    try {
      handle = await fsp.open(temporary, "wx", 0o600);
      await handle.writeFile(`${JSON.stringify(ledger)}\n`, "utf8");
      await handle.sync();
      await handle.close();
      handle = null;
      await fsp.rename(temporary, target);
    } finally {
      if (handle !== null) await handle.close().catch(() => undefined);
      await fsp.unlink(temporary).catch(() => undefined);
    }
  }

  type Load = { readonly state: "ok"; readonly ledger: LocalReceiptLedger }
    | { readonly state: "missing" } | { readonly state: "unreadable" };

  async function load(runId: string): Promise<Load> {
    let raw: string;
    try {
      raw = await fsp.readFile(fileOf(runId), "utf8");
    } catch (error) {
      return errorCode(error) === "ENOENT" ? { state: "missing" } : { state: "unreadable" };
    }
    let parsed: unknown;
    try { parsed = JSON.parse(raw); } catch { return { state: "unreadable" }; }
    if (!isLocalReceiptLedger(parsed) || parsed.runId !== runId || !parsed.readable
      || parsed.receipts.length > LOCAL_RECEIPT_LIMITS.perRun || parsed.message !== null) {
      return { state: "unreadable" };
    }
    return { state: "ok", ledger: parsed };
  }

  async function enforceTotal(): Promise<void> {
    let names: string[];
    try {
      const entries = await fsp.readdir(rootDir as string, { withFileTypes: true });
      names = entries.filter((entry) => entry.isFile()).map((entry) => entry.name);
    } catch { return; }
    const rows: { ledger: LocalReceiptLedger; receipt: LocalReceipt }[] = [];
    for (const name of names) {
      if (!name.endsWith(".json")) continue;
      const runId = name.slice(0, -5);
      if (!RUN_ID.test(runId)) continue;
      const loaded = await load(runId);
      if (loaded.state !== "ok") continue;
      for (const receipt of loaded.ledger.receipts) rows.push({ ledger: loaded.ledger, receipt });
    }
    const excess = rows.length - LOCAL_RECEIPT_LIMITS.total;
    if (excess <= 0) return;
    rows.sort((left, right) => left.receipt.recordedAt.localeCompare(right.receipt.recordedAt)
      || left.receipt.id.localeCompare(right.receipt.id));
    const removed = new Set(rows.slice(0, excess).map((row) => row.receipt.id));
    const changed = new Map<string, LocalReceiptLedger>();
    for (const row of rows) {
      if (!removed.has(row.receipt.id)) continue;
      const previous = changed.get(row.ledger.runId) ?? row.ledger;
      changed.set(row.ledger.runId, {
        ...previous, droppedCount: previous.droppedCount + 1,
        receipts: previous.receipts.filter((item) => item.id !== row.receipt.id),
      });
    }
    for (const ledger of changed.values()) await writeLedger(ledger);
  }

  async function append(runId: string, receipt: LocalReceipt): Promise<void> {
    if (!enabled || rootDir === null) return;
    await serial(async () => {
      const loaded = await load(runId);
      // A corrupt store is preserved as evidence of the read failure. New
      // attempts do not silently rotate it away; the user may explicitly clear.
      if (loaded.state === "unreadable") return;
      const existing = loaded.state === "ok" ? loaded.ledger : emptyLedger(runId);
      const all = [...existing.receipts, receipt];
      const overflow = Math.max(0, all.length - LOCAL_RECEIPT_LIMITS.perRun);
      const ledger: LocalReceiptLedger = {
        ...existing, readable: true, message: null, droppedCount: existing.droppedCount + overflow,
        receipts: all.slice(overflow),
      };
      await writeLedger(ledger);
      await enforceTotal();
    });
  }

  return {
    enabled,
    read(runId: string): Promise<LocalReceiptLedger> {
      if (!enabled || rootDir === null) {
        return Promise.resolve(emptyLedger(runId, "此服务实例未启用应用数据目录；本机回执存储尚未启用。"));
      }
      return serial(async () => {
        const loaded = await load(runId);
        if (loaded.state === "ok") return loaded.ledger;
        if (loaded.state === "missing") return emptyLedger(runId);
        return unreadableLedger(runId);
      });
    },
    clear(runId: string): Promise<LocalReceiptClear> {
      if (!enabled || rootDir === null) {
        return Promise.resolve({ cleared: 0, message: "本机回执存储未启用；没有可清除的本机记录。" });
      }
      return serial(async () => {
        const loaded = await load(runId);
        try {
          await fsp.unlink(fileOf(runId));
        } catch (error) {
          if (errorCode(error) !== "ENOENT") throw error;
        }
        if (loaded.state === "unreadable") return { cleared: 0, message: "已清除损坏的本机回执文件；正式记录未改变。" };
        if (loaded.state === "missing") return { cleared: 0, message: "没有本机回执可清除；正式记录未改变。" };
        return { cleared: loaded.ledger.receipts.length, message: `已清除 ${loaded.ledger.receipts.length} 条本机回执；正式记录未改变。` };
      });
    },
    async recordControl(runId: string, actionKey: unknown, command: unknown, result: ControlQueueResult): Promise<void> {
      if (!enabled) return;
      const error = "error" in result.body ? object(result.body.error) : null;
      const code = codeOf(error?.code);
      const { outcome, status } = outcomeOf(result.status, code);
      const key = typeof actionKey === "string" && UUID_V4.test(actionKey) ? actionKey.toLowerCase() : null;
      const receipt: LocalReceipt = {
        id: randomUUID(), runId, actionKey: key, action: actionOf(command), outcome, httpStatus: status, code,
        message: cleanMessage(error?.message), recordedAt: new Date(now()).toISOString(),
      };
      await append(runId, receipt).catch(() => undefined);
    },
    async recordClientFailure(runId: string, input: unknown): Promise<LocalReceipt> {
      const raw = object(input);
      if (raw === null || raw.outcome !== "network_failure") {
        throw new LocalReceiptInputError("仅接受浏览器观察到的网络失败回执");
      }
      if (!enabled || rootDir === null) throw new LocalReceiptInputError("本机回执存储未启用");
      const knownCodes = new Set(["NETWORK_ERROR", "INVALID_RESPONSE", "REQUEST_TIMEOUT", "REQUEST_ABORTED"]);
      const code = typeof raw.code === "string" && knownCodes.has(raw.code) ? raw.code : "NETWORK_ERROR";
      const key = typeof raw.actionKey === "string" && UUID_V4.test(raw.actionKey) ? raw.actionKey.toLowerCase() : null;
      const receipt: LocalReceipt = {
        id: randomUUID(), runId, actionKey: key, action: actionOf(raw.action), outcome: "network_failure",
        httpStatus: null, code, message: "浏览器未能取得响应；请求结果未知，不代表命令已生效。",
        recordedAt: new Date(now()).toISOString(),
      };
      await append(runId, receipt);
      return receipt;
    },
  };
}
