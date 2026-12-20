/** Pure evaluation cycle/report/acceptance helpers (spec-ui §3.3, spec-evaluation §4.12–4.13, §8). */
import type { JsonObject } from "./evaluation";
import { isPlainObject } from "./types";
export const REPORT_TEMPLATE_VERSION = "se.evaluation.report.v1";
const REVISION_RE = /^proposal-\d{4}-r[1-9]\d*$/;
const EVAL_RE = /^eval-\d{4}$/;
const SHA_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);
const rotr = (x: number, n: number): number => (x >>> n) | (x << (32 - n));
export function sha256Hex(text: string): string {
  const bytes = new TextEncoder().encode(text);
  const bitLen = bytes.length * 8;
  const total = ((bytes.length + 9 + 63) >> 6) << 6;
  const data = new Uint8Array(total);
  data.set(bytes);
  data[bytes.length] = 0x80;
  const view = new DataView(data.buffer);
  view.setUint32(total - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(total - 4, bitLen >>> 0, false);
  const h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const w = new Uint32Array(64);
  for (let offset = 0; offset < total; offset += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = view.getUint32(offset + i * 4, false);
    for (let i = 16; i < 64; i += 1) {
      const a = w[i - 15], b = w[i - 2];
      const s0 = rotr(a, 7) ^ rotr(a, 18) ^ (a >>> 3);
      const s1 = rotr(b, 17) ^ rotr(b, 19) ^ (b >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, hh] = h;
    for (let i = 0; i < 64; i += 1) {
      const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const t1 = (hh + s1 + ch + SHA_K[i] + w[i]) >>> 0;
      const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (s0 + maj) >>> 0;
      hh = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    h[0] = (h[0] + a) >>> 0; h[1] = (h[1] + b) >>> 0; h[2] = (h[2] + c) >>> 0; h[3] = (h[3] + d) >>> 0;
    h[4] = (h[4] + e) >>> 0; h[5] = (h[5] + f) >>> 0; h[6] = (h[6] + g) >>> 0; h[7] = (h[7] + hh) >>> 0;
  }
  return h.map((x) => x.toString(16).padStart(8, "0")).join("");
}
export function contentHash(text: string): string {
  return `sha256:${sha256Hex(text.replace(/\r\n/g, "\n").replace(/\r/g, "\n"))}`;
}
export function isEvalId(value: unknown): value is string { return typeof value === "string" && EVAL_RE.test(value); }
export function isRevisionId(value: unknown): value is string { return typeof value === "string" && REVISION_RE.test(value); }
export function revisionNoOf(id: string): number | null {
  const match = /-r(\d+)$/.exec(id);
  return match ? Number(match[1]) : null;
}
const isNonEmptyString = (value: unknown): value is string => typeof value === "string" && value !== "";
const FINDING_ID_RE = /^eval-\d{4}\/(requirement|feasibility|delivery)\/F\d{2,}$/;
const HASH_RE = /^sha256:[0-9a-f]{64}$/;
const isSeatValue = (value: unknown): value is string =>
  value === "requirement" || value === "feasibility" || value === "delivery";
const isStringArray = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");
export function acceptanceStructureErrors(record: JsonObject, expectedId: string | null = null): string[] {
  const errors: string[] = [];
  if (record.schema_version !== "se.evaluation.acceptance_record.v1") errors.push("invalid schema_version");
  for (const key of ["acceptance_id", "cycle_id", "evaluation_id", "decision_id", "acceptance_kind", "proposal_revision_id", "proposal_hash", "proposal_path", "accepted_at"]) {
    if (!isNonEmptyString(record[key])) errors.push(`missing ${key}`);
  }
  const evalId = record.evaluation_id;
  const decisionId = record.decision_id;
  if (isNonEmptyString(evalId)) {
    if (!EVAL_RE.test(evalId)) errors.push("invalid evaluation_id");
    else if (isNonEmptyString(decisionId) && decisionId !== `evaldec-${evalId.split("-")[1]}`) errors.push("decision_id mismatch");
  }
  if (isNonEmptyString(decisionId) && !/^evaldec-\d{4}$/.test(decisionId)) errors.push("invalid decision_id");
  if (isNonEmptyString(record.acceptance_id) && !/^acceptance-\d{4}$/.test(record.acceptance_id)) errors.push("invalid acceptance_id");
  if (expectedId !== null && record.acceptance_id !== expectedId) errors.push("acceptance_id mismatch");
  const kind = record.acceptance_kind;
  if (!["auto", "human", "human_waiver"].includes(String(kind))) errors.push("invalid acceptance_kind");
  const human = record.human_decision_id;
  if (!(human === null || (isNonEmptyString(human) && /^hd-\d{4}$/.test(human)))) errors.push("invalid human_decision_id");
  const revisionId = record.proposal_revision_id;
  if (isNonEmptyString(revisionId) && !isRevisionId(revisionId)) errors.push("invalid proposal_revision_id");
  if (isNonEmptyString(revisionId) && record.proposal_path !== `targets/${revisionId}.md`) errors.push("proposal_path mismatch");
  if (isNonEmptyString(record.proposal_hash) && !HASH_RE.test(record.proposal_hash)) errors.push("invalid proposal_hash");
  const goal = record.goal_ref;
  if (!isPlainObject(goal)) errors.push("missing goal_ref");
  else if (!isNonEmptyString(goal.goal_id) || !isNonEmptyString(goal.version) || !isNonEmptyString(goal.content_hash) || goal.path !== "targets/goal.json")
    errors.push("invalid goal_ref");
  else if (!HASH_RE.test(goal.content_hash)) errors.push("invalid goal_ref.content_hash");
  if (!Array.isArray(record.waived_blocking_findings)) errors.push("missing waived_blocking_findings");
  else {
    for (const item of record.waived_blocking_findings) {
      if (!isPlainObject(item) || !isNonEmptyString(item.finding_id) || !FINDING_ID_RE.test(item.finding_id)
        || !isSeatValue(item.seat) || item.seat !== item.finding_id.split("/")[1] || !isNonEmptyString(item.claim)
        || !isNonEmptyString(item.risk) || !isNonEmptyString(item.reason) || !isStringArray(item.conditions)) {
        errors.push("invalid waived_blocking_finding");
        break;
      }
    }
  }
  if (!Array.isArray(record.conditions)) errors.push("missing conditions");
  else if (!record.conditions.every((item) => typeof item === "string" && item !== "")) errors.push("invalid conditions");
  if (!Array.isArray(record.advisory_findings)) errors.push("missing advisory_findings");
  else {
    for (const item of record.advisory_findings) {
      if (!isPlainObject(item) || !isNonEmptyString(item.finding_id) || !FINDING_ID_RE.test(item.finding_id)
        || !isSeatValue(item.seat) || item.seat !== item.finding_id.split("/")[1]
        || !isNonEmptyString(item.claim) || !isNonEmptyString(item.required_change)) {
        errors.push("invalid advisory_finding");
        break;
      }
    }
  }
  const waived = Array.isArray(record.waived_blocking_findings) ? record.waived_blocking_findings : [];
  const conditions = Array.isArray(record.conditions) ? record.conditions : [];
  if (kind === "auto" && (human !== null || waived.length > 0 || conditions.length > 0)) errors.push("auto kind inconsistent");
  if (kind === "human" && (!isNonEmptyString(human) || waived.length > 0)) errors.push("human kind inconsistent");
  if (kind === "human_waiver" && (!isNonEmptyString(human) || waived.length === 0)) errors.push("human_waiver kind inconsistent");
  return errors;
}
export function acceptanceValidityErrors(
  record: JsonObject,
  snapshotText: string | null,
  currentRevisionId: string | null,
  requestRevisionNo: number | null,
  expectedId: string | null = null,
): string[] {
  const errors = acceptanceStructureErrors(record, expectedId);
  if (errors.length > 0) return errors;
  if (currentRevisionId === null && requestRevisionNo === null) errors.push("latest revision unknown");
  const revisionId = String(record.proposal_revision_id);
  if (snapshotText === null) errors.push("snapshot missing");
  else if (contentHash(snapshotText) !== record.proposal_hash) errors.push("proposal_hash mismatch");
  if (currentRevisionId !== null && revisionId !== currentRevisionId) errors.push("stale revision");
  const revisionNo = revisionNoOf(revisionId);
  if (requestRevisionNo !== null && revisionNo !== null && revisionNo < requestRevisionNo) errors.push("newer revision exists");
  return errors;
}
export function reportHeaderVersion(text: string): string | null {
  for (const line of text.replace(/\r\n/g, "\n").split("\n")) {
    if (line.trim() === "# 多智能体评价报告") break;
    const match = /^report_version:\s*(.+?)\s*$/.exec(line);
    if (match) return match[1].replace(/^["']|["']$/g, "");
  }
  return null;
}
export const HD_REPORT_HEADINGS = ["# 人工决定报告", "## 决定", "## 理由", "## 豁免的问题与接受的风险", "## 下游约束", "## 对应自动评价"];
export function hdReportMissing(text: string): string[] {
  const lines = text.replace(/\r\n/g, "\n").split("\n").map((line) => line.trim());
  return HD_REPORT_HEADINGS.filter((heading) => !lines.includes(heading));
}
