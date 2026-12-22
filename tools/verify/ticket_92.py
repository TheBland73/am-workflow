#!/usr/bin/env python3
"""#92 RunDataPort 契约与白名单 独立验收入口（verify-author-09，仅标准库）。

冻结验收面：只从 src/ui/src/core/run/index.ts 导入公开符号。
独立行为探针在系统临时目录生成，不读取/不改写实现方单测，不写仓库源码；
随后回归 UI typecheck、全量 vitest、build。失败直接抛错并非零退出。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(os.environ.get("SE_VERIFY_REPO") or Path(__file__).resolve().parents[2]).resolve()
UI = REPO / "src" / "ui"
RUN_INDEX = UI / "src" / "core" / "run" / "index.ts"
NODE = shutil.which("node") or "node"
NPM = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


class VerificationError(AssertionError):
    pass


def check(condition: Any, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def run_cmd(
    label: str, command: list[str], *, cwd: Path = REPO, timeout: int = 300
) -> tuple[int, str]:
    env = os.environ.copy()
    env.setdefault("NO_COLOR", "1")
    env.setdefault("FORCE_COLOR", "0")
    print(f"\n$ [{label}] {' '.join(command)}", flush=True)
    started = time.monotonic()
    proc = subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    output = proc.stdout or ""
    if output:
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
    print(f"[exit={proc.returncode} elapsed={time.monotonic() - started:.1f}s] {label}", flush=True)
    return proc.returncode, output


def require_ok(label: str, code: int, output: str = "") -> None:
    if code != 0:
        tail = "\n".join(output.splitlines()[-35:])
        raise VerificationError(f"{label} 退出码 {code} != 0\n{tail}")


def run_node_probe(stage: Path, name: str, code: str, marker: str) -> None:
    probe = stage / name
    probe.write_text(code, encoding="utf-8", newline="\n")
    code_rc, out = run_cmd(
        f"independent {name}",
        [NODE, "--experimental-strip-types", str(probe)],
        cwd=REPO,
        timeout=120,
    )
    require_ok(name, code_rc, out)
    m = re.search(rf"{re.escape(marker)}_OK checks=(\d+)", out)
    check(m is not None, f"{name} 未输出成功标记 {marker}_OK")
    check(int(m.group(1)) >= 20, f"{name} 断言数过少：{m.group(1)}")
    check(f"{marker}_FAILED" not in out, f"{name} 输出失败标记")


def run_ts_probe(stage: Path, name: str, code: str) -> None:
    ts = UI / "node_modules" / "typescript" / "bin" / "tsc"
    check(ts.is_file(), f"缺少 UI 本地 TypeScript：{ts}")
    probe = stage / f"{name}.ts"
    probe.write_text(
        code.replace("__RUN_INDEX__", json.dumps(RUN_INDEX.as_posix())),
        encoding="utf-8",
        newline="\n",
    )
    config = stage / f"tsconfig.{name}.json"
    config.write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "strict": True,
                    "noEmit": True,
                    "target": "ES2022",
                    "module": "ESNext",
                    "moduleResolution": "Bundler",
                    "allowImportingTsExtensions": True,
                    "skipLibCheck": True,
                    "noUnusedLocals": False,
                    "noUnusedParameters": False,
                },
                "files": [probe.name],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    rc, out = run_cmd(
        f"type probe {name}", [NODE, str(ts), "-p", str(config)], cwd=stage, timeout=120
    )
    require_ok(f"type probe {name}", rc, out)


PROBE_92 = r"""
import { pathToFileURL } from "node:url";
const api = await import(pathToFileURL(__RUN_INDEX__).href);
const checks = [];
function check(cond, msg) { if (!cond) { console.error("FAIL: " + msg); process.exitCode = 1; throw new Error(msg); } checks.push(msg); }
function deepFreeze(v) {
  if (v && typeof v === "object" && !Object.isFrozen(v)) {
    Object.freeze(v);
    for (const k of Reflect.ownKeys(v)) deepFreeze(v[k]);
  }
  return v;
}

const { isAllowedRunDataPath, isValidRunId, stripRunDataBom, parseRunJson,
  RUN_DATA_TOP_FILES, RUN_DATA_DIRECTORIES } = api;
for (const [name, value] of Object.entries({ isAllowedRunDataPath, isValidRunId, stripRunDataBom, parseRunJson })) {
  check(typeof value === "function", `公开出口缺少函数 ${name}`);
}

// ---- 冻结白名单常量 ----
const TOPS = ["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"];
const DIRS = ["artifacts", "logs", "quarantine", "control/rejected", "targets", "evaluations", "acceptances"];
check(RUN_DATA_TOP_FILES instanceof Set, "RUN_DATA_TOP_FILES 必须是 Set 集合");
check(RUN_DATA_TOP_FILES.size === TOPS.length, "RUN_DATA_TOP_FILES 数量必须为 5");
for (const name of TOPS) check(RUN_DATA_TOP_FILES.has(name), `顶层白名单缺少 ${name}`);
for (const value of RUN_DATA_TOP_FILES) check(TOPS.includes(value), `顶层白名单含未知项 ${value}`);
check(Object.isFrozen(RUN_DATA_TOP_FILES), "RUN_DATA_TOP_FILES 必须冻结");
check(Array.isArray(RUN_DATA_DIRECTORIES), "RUN_DATA_DIRECTORIES 必须是数组");
check(JSON.stringify(RUN_DATA_DIRECTORIES) === JSON.stringify(DIRS), "RUN_DATA_DIRECTORIES 必须精确且顺序固定");
check(Object.isFrozen(RUN_DATA_DIRECTORIES), "RUN_DATA_DIRECTORIES 必须冻结");

// ---- 路径白名单：允许目录本身/任意安全后代 ----
const validPaths = [
  ...TOPS,
  ...DIRS,
  "artifacts/a", "artifacts/a.txt", "artifacts/review/review.md", "artifacts/nested/deep/file.bin",
  "logs/a", "logs/ticket-1/result.json", "logs/x/y/z.log",
  "quarantine/a", "quarantine/x/y.json",
  "control/rejected/x", "control/rejected/uuid.json", "control/rejected/uuid.reason.json",
  "targets/goal.json", "targets/proposal-0001-r1.md",
  "evaluations/eval-0001", "evaluations/eval-0001/request.json", "evaluations/eval-0001/reviews/requirement.json",
  "acceptances/acceptance-0001.json", "acceptances/a/b/c",
  "artifacts/space name.txt", "artifacts/a..b", "artifacts/中文.txt", "artifacts/.hidden-not-allowed",
];
validPaths.pop(); // artifacts/.hidden-not-allowed is intentionally excluded
for (const p of validPaths) check(isAllowedRunDataPath(p) === true, `应允许路径: ${JSON.stringify(p)}`);

const invalidPaths = [
  "", " ", " state.json", "state.json ", "state.json\n", "STATE.JSON", "State.json",
  "state.json/", "/state.json", "state.json/extra", "graph.json/x", "manifest.json/x",
  "unknown", "unknown/x", "runs", "control", "control/", "control/foo", "control/rejected/../x",
  ".", "..", "./state.json", "../state.json", "artifacts/", "artifacts//x", "/artifacts/x",
  "artifacts/./x", "artifacts/../state.json", "artifacts/..", "artifacts/.", "artifacts/.x",
  "artifacts/x/.git", "artifacts/x/.hidden/y", "artifacts\\x", "state.json\\", "C:\\state.json",
  "C:/state.json", "artifacts\\..\\state.json", "state.json\u0000", "artifacts/x\u0000y", "\u0000",
  "state.json//", "artifacts///x",
  "__proto__", "constructor", "toString", "hasOwnProperty", "valueOf",
];
for (const p of invalidPaths) check(isAllowedRunDataPath(p) === false, `应拒绝路径: ${JSON.stringify(p)}`);
const nonStrings = [null, undefined, 0, 1, true, false, {}, [], ["state.json"], new String("state.json"), Symbol("p"), () => "state.json", 10n];
for (const p of nonStrings) check(isAllowedRunDataPath(p) === false, `非字符串路径必须拒绝: ${String(p)}`);

// ---- run-id 与 shared isRunId 同规则 ----
const { isRunId: sharedIsRunId } = await import(pathToFileURL(__SHARED__).href);
const validIds = ["a", "A", "0", "run-1", "Run_01", "a.b-c_d9", "R".repeat(128), "a..b", "x--y", "-not-leading-but-here"];
validIds.pop(); // leading hyphen not allowed
for (const id of validIds) { check(isValidRunId(id) === true, `应接受 run id ${JSON.stringify(id)}`); check(sharedIsRunId(id) === true, `shared 也应接受 run id ${JSON.stringify(id)}`); }
const invalidIds = ["", " ", "-a", "_a", ".a", "a/b", "a\\b", "a b", "a:b", "a\nb", " a", "a ", "中文", "a@b", "R".repeat(129), "a/b/c"];
for (const id of invalidIds) { check(isValidRunId(id) === false, `应拒绝 run id ${JSON.stringify(id)}`); check(sharedIsRunId(id) === false, `shared 也应拒绝 run id ${JSON.stringify(id)}`); }
for (const id of [null, undefined, 0, 1, {}, [], ["run"], new String("run"), Symbol("id"), true]) {
  check(isValidRunId(id) === false, `非字符串 run id 必须拒绝: ${String(id)}`);
}

// ---- BOM ----
check(stripRunDataBom("\uFEFF{\"a\":1}") === "{\"a\":1}", "去文本开头 BOM");
check(stripRunDataBom("{\"a\":1}") === "{\"a\":1}", "无 BOM 原样");
check(stripRunDataBom("  \uFEFF{}") === "  \uFEFF{}", "不修剪空白，仅去真正的开头 BOM");
check(stripRunDataBom("") === "", "空文本安全");
check(stripRunDataBom("a\uFEFFb") === "a\uFEFFb", "内部 BOM 不动");

// ---- parseRunJson ----
const good = [
  ["{}", {}], ["[]", []], ["null", null], ["true", true], ["42", 42], ["\"文本\"", "文本"],
  ["{\"a\":[1,{\"b\":\"值\"}]}", {a: [1, {b: "值"}]}],
  ["\uFEFF{\"bom\":true}", {bom: true}], ["\uFEFF[1,2]", [1, 2]], ["\n {\"ws\": 1}\r\n", {ws: 1}],
];
for (const [text, expected] of good) {
  const result = parseRunJson(text);
  check(result && result.ok === true, `合法 JSON 应 ok: ${JSON.stringify(text)}`);
  check(JSON.stringify(result.value) === JSON.stringify(expected), `解析值不符: ${JSON.stringify(text)}`);
  check(!("error" in result), "成功结果不应带 error");
}
const bad = ["", " ", "\uFEFF", "{", "{\"a\":}", "[1,]", "{a:1}", "{'a':1}", "NaN", "undefined", "{\"a\":1} trailing", "\uFEFF\uFEFF{}", "{\"a\":\"\u0000\"}"];
for (const text of bad) {
  let result;
  try { result = parseRunJson(text); } catch (e) { check(false, `坏 JSON 不得抛异常: ${JSON.stringify(text)} -> ${String(e)}`); }
  check(result && result.ok === false, `坏 JSON 应失败: ${JSON.stringify(text)}`);
  check(result.error && result.error.kind === "malformed", `坏 JSON kind 必须 malformed: ${JSON.stringify(text)}`);
  check(typeof result.error.message === "string" && result.error.message.length > 0, "malformed 错误需有非空 message");
  check(!("value" in result), "失败结果不应带 value");
}
console.log(`VERIFY_92_PROBE_OK checks=${checks.length}`);
"""


TYPE_92 = r"""
import type {
  DirectoryEntry, DirectoryListing, EventBatch, EventCursor, RunCapabilities, RunDataError,
  RunDataErrorKind, RunDataPort, RunDataRequestOptions, RunDataResult, RunDetail, RunSummary,
} from __RUN_INDEX__;
import {
  RUN_DATA_TOP_FILES, RUN_DATA_DIRECTORIES, isAllowedRunDataPath, isValidRunId, stripRunDataBom, parseRunJson,
} from __RUN_INDEX__;

declare const port: RunDataPort;
declare const summary: RunSummary;
declare const detail: RunDetail;
const entries: readonly DirectoryEntry[] = [{ name: "x", type: "file" }, { name: "d", type: "dir" }];
const listing: DirectoryListing = { path: "artifacts", entries };
const cursor: EventCursor = { offset: 0 };
const capabilities: RunCapabilities = { flags: { streaming: false } };
const req0: RunDataRequestOptions = {};
const controller = new AbortController();
const req1: RunDataRequestOptions = { signal: controller.signal, timeoutMs: 1200 };
const runList: Promise<RunDataResult<readonly RunSummary[]>> = port.listRuns();
const runList2: Promise<RunDataResult<readonly RunSummary[]>> = port.listRuns(req1);
const runDetail: Promise<RunDataResult<RunDetail>> = port.getRun("r1", req0);
const caps: Promise<RunDataResult<RunCapabilities>> = port.getCapabilities("r1");
const text: Promise<RunDataResult<string>> = port.readText("r1", "state.json", req1);
const json: Promise<RunDataResult<unknown>> = port.readJson("r1", "state.json");
const dir: Promise<RunDataResult<DirectoryListing>> = port.listDirectory("r1", "artifacts");
const batch: Promise<RunDataResult<EventBatch>> = port.readEvents("r1", cursor);
const batch2: Promise<RunDataResult<EventBatch>> = port.readEvents("r1", null, req1);
const batchResult: EventBatch = { text: "", nextCursor: cursor, reset: false };
const ok: RunDataResult<number> = { ok: true, data: 1 };
const bad: RunDataResult<number> = { ok: false, error: { kind: "missing", message: "not found", status: 404, code: "NOT_FOUND" } };
function consume<T>(r: RunDataResult<T>): T | RunDataError { return r.ok ? r.data : r.error; }
const n: number | RunDataError = consume(ok);
const kinds: RunDataErrorKind[] = ["missing", "forbidden", "network", "timeout", "aborted", "http", "invalid-response", "malformed"];
// @ts-expect-error RunDataErrorKind 封闭
const badKind: RunDataErrorKind = "bogus";
// @ts-expect-error RunDataResult 成功分支不应带 error
const wrongOk: RunDataResult<number> = { ok: true, data: 1, error: { kind: "missing", message: "x" } };
// @ts-expect-error RunDataResult 失败分支不应带 data
const wrongBad: RunDataResult<number> = { ok: false, data: 1, error: { kind: "missing", message: "x" } };
// @ts-expect-error DirectoryEntry.type 仅 file|dir
const badEntry: DirectoryEntry = { name: "x", type: "symlink" };
const topSet: ReadonlySet<string> = RUN_DATA_TOP_FILES;
const dirs: readonly string[] = RUN_DATA_DIRECTORIES;
// @ts-expect-error 顶层白名单不得暴露 add
RUN_DATA_TOP_FILES.add("x.json");
// @ts-expect-error 目录白名单不得 push
RUN_DATA_DIRECTORIES.push("x");
const allow1: boolean = isAllowedRunDataPath("state.json");
const allow2: boolean = isAllowedRunDataPath(null);
const idOk: boolean = isValidRunId("r1");
const bom: string = stripRunDataBom("\uFEFF{}");
const parsed = parseRunJson("{}");
if (parsed.ok) { const v: unknown = parsed.value; } else { const e: RunDataError = parsed.error; const k: RunDataErrorKind = parsed.error.kind; }
const detailCheck: RunDetail = detail;
void [summary, entries, listing, capabilities, req0, runList, runList2, runDetail, caps, text, json, dir, batch, batch2, batchResult, bad, n, kinds, badKind, wrongOk, wrongBad, badEntry, topSet, dirs, allow1, allow2, idOk, bom, detailCheck];
"""


def main() -> int:
    started = time.time()
    print(f"#92 independent verify | repo={REPO} | node={NODE}", flush=True)
    check(RUN_INDEX.is_file(), f"缺少公开 barrel：{RUN_INDEX}")
    with tempfile.TemporaryDirectory(prefix="se-verify-92-") as td:
        stage = Path(td)
        probe = PROBE_92.replace("__RUN_INDEX__", json.dumps(RUN_INDEX.as_posix())).replace(
            "__SHARED__", json.dumps((REPO / "src" / "shared" / "app-contract.ts").as_posix())
        )
        run_node_probe(stage, "probe92.mjs", probe, "VERIFY_92_PROBE")
        run_ts_probe(stage, "typeprobe92", TYPE_92)

    # 回归：本票不得破坏既有 UI 类型、全量测试、构建；不运行/不依赖实现方测试名。
    tsc = UI / "node_modules" / "typescript" / "bin" / "tsc"
    rc, out = run_cmd(
        "UI typecheck", [NODE, str(tsc), "--noEmit", "-p", "tsconfig.json"], cwd=UI, timeout=180
    )
    require_ok("UI typecheck", rc, out)
    rc, out = run_cmd(
        "UI tests",
        [NPM, "--prefix", "src/ui", "run", "test", "--", "--maxWorkers=1", "--minWorkers=1"],
        timeout=420,
    )
    require_ok("UI tests", rc, out)
    clean = ANSI_RE.sub("", out)
    m = re.search(r"Tests\s+(\d+)\s+passed", clean)
    check(m is not None and int(m.group(1)) > 0, "UI tests 未输出通过摘要")
    check(
        not re.search(r"\b[1-9]\d*\s+failed\b", "\n".join(clean.splitlines()[-12:])),
        "UI tests 有失败项",
    )
    rc, out = run_cmd("UI build", [NPM, "--prefix", "src/ui", "run", "build"], timeout=300)
    require_ok("UI build", rc, out)
    check((UI / "dist" / "index.html").is_file(), "UI build 后缺少 dist/index.html")
    print(f"\nVERIFY_92_OK elapsed={time.time() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"\nVERIFY_92_FAILED: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
