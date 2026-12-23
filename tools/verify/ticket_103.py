#!/usr/bin/env python3
"""Ticket #103 independent acceptance verifier for the Home page.

Run from anywhere with the worktree Python:
    .venv/Scripts/python.exe tools/verify/ticket_103.py

The verifier only writes generated harness files, isolated run fixtures, and raw
logs under ``.se/verify-author-103/``.  It never imports product unit tests or
implementation helpers.  The real built UI is served by the real app-service,
driven in Chromium through Playwright, and the supervisor port is a fixture.

Set ``SE_VERIFY_103_FAST=1`` to keep the UI/desktop gates and the independent
browser verification while skipping the repository-wide Python gates.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "src" / "ui"
DESKTOP = ROOT / "src" / "desktop"
OUT = ROOT / ".se" / "verify-author-103"
RUN_DIR = OUT / datetime.now().strftime("run-%Y%m%d-%H%M%S")
NODE = shutil.which("node") or "node"
NPM = shutil.which("npm.cmd") or "npm.cmd"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
PY = str(VENV_PY if VENV_PY.exists() else Path(sys.executable))
CHROME = Path(
    os.environ.get(
        "SE_VERIFY_103_CHROME",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    )
)
FAST = os.environ.get("SE_VERIFY_103_FAST") == "1"

RESULTS: list[dict[str, Any]] = []
FAILURES: list[str] = []


def say(message: str) -> None:
    print(message, flush=True)


def record_ok(condition: bool, message: str, detail: Any = None) -> bool:
    entry: dict[str, Any] = {"ok": bool(condition), "message": message}
    if detail is not None:
        entry["detail"] = detail
    RESULTS.append(entry)
    if condition:
        say(f"PASS: {message}" + (f" | {detail}" if detail is not None else ""))
    else:
        FAILURES.append(message)
        say(f"FAIL: {message}" + (f" | {detail}" if detail is not None else ""))
    return bool(condition)


def run_command(
    name: str,
    args: list[str],
    cwd: Path | None = None,
    timeout: int = 300,
    env_extra: dict[str, str] | None = None,
) -> bool:
    """Run a real command, retain complete raw streams, and report its exit."""
    log_path = RUN_DIR / "commands" / f"{name}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"PYTHONUTF8": "1", "NO_COLOR": "1", "CI": "1"})
    if env_extra:
        env.update(env_extra)
    started = time.monotonic()
    header = (
        f"$ {subprocess.list2cmdline(args)}\n"
        f"cwd={cwd or ROOT}\nstarted={datetime.now().isoformat(timespec='seconds')}\n\n"
    )
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(cwd or ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                proc.kill()
            stdout, stderr = proc.communicate(timeout=20)
            stderr += f"\n[ticket_103 verifier] timed out after {timeout}s"
            code = 124
        elapsed = time.monotonic() - started
        log_path.write_text(
            header + stdout + "\n--- STDERR ---\n" + stderr + f"\n[exit code: {code}]\n",
            encoding="utf-8",
        )
        combined = (stdout + "\n" + stderr).strip().splitlines()
        tail = "\n".join(combined[-12:])
        say(f"\n[{name}] exit={code} elapsed={elapsed:.1f}s log={log_path}")
        if tail:
            say(tail)
        record_ok(code == 0, f"command {name} exits 0", {"exit": code, "log": str(log_path)})
        return code == 0
    except OSError as exc:
        elapsed = time.monotonic() - started
        log_path.write_text(header + f"failed to launch: {exc!r}\n", encoding="utf-8")
        say(f"\n[{name}] launch failed: {exc!r} log={log_path}")
        record_ok(False, f"command {name} launches and exits 0", repr(exc))
        return False


EXPECTED_RUNS: list[dict[str, str]] = [
    {
        "id": "run-103-valid-new",
        "label": "验收·有效时间较新",
        "status": "running",
        "timeKind": "valid",
    },
    {
        "id": "run-103-valid-old",
        "label": "验收·有效时间较旧",
        "status": "completed",
        "timeKind": "valid",
    },
    {"id": "run-103-tie-b", "label": "验收·同时刻乙", "status": "completed", "timeKind": "valid"},
    {"id": "run-103-tie-a", "label": "验收·同时刻甲", "status": "running", "timeKind": "valid"},
    {
        "id": "run-103-wait-needs-human",
        "label": "验收·状态待人工",
        "status": "needs_human",
        "timeKind": "valid",
    },
    {
        "id": "run-103-wait-task",
        "label": "验收·任务待人工",
        "status": "running",
        "timeKind": "valid",
    },
    {
        "id": "run-103-wait-eval-status",
        "label": "验收·评估状态待人工",
        "status": "completed",
        "timeKind": "valid",
    },
    {
        "id": "run-103-wait-eval-flag",
        "label": "验收·评估标记待人工",
        "status": "completed",
        "timeKind": "valid",
    },
    {
        "id": "run-103-wait-ticket",
        "label": "验收·工单待人工",
        "status": "running",
        "timeKind": "valid",
    },
    {
        "id": "run-103-pending-false",
        "label": "验收·无待办",
        "status": "running",
        "timeKind": "valid",
    },
    {
        "id": "run-103-uncertain-unknown",
        "label": "验收·状态未知",
        "status": "unknown",
        "timeKind": "valid",
    },
    {
        "id": "run-103-miss-b",
        "label": "验收·缺失时间乙",
        "status": "running",
        "timeKind": "missing",
    },
    {
        "id": "run-103-miss-a",
        "label": "验收·缺失时间甲",
        "status": "completed",
        "timeKind": "missing",
    },
    {"id": "run-103-bad-z", "label": "验收·非法时间乙", "status": "running", "timeKind": "invalid"},
    {
        "id": "run-103-bad-a",
        "label": "验收·非法时间甲",
        "status": "completed",
        "timeKind": "invalid",
    },
]

MISSING_IDS = {"run-103-miss-b", "run-103-miss-a"}
INVALID_IDS = {"run-103-bad-z", "run-103-bad-a"}


def create_runs(runs_dir: Path, count: int = 15) -> None:
    """Create formal run snapshots that drive all summary/pending/ordering paths."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    times = {
        "run-103-valid-new": "2026-12-20T12:00:00.000Z",
        "run-103-valid-old": "2026-12-19T12:00:00.000Z",
        "run-103-tie-b": "2026-12-18T12:00:00.000Z",
        "run-103-tie-a": "2026-12-18T12:00:00.000Z",
        "run-103-wait-needs-human": "2026-12-17T12:00:00.000Z",
        "run-103-wait-task": "2026-12-16T12:00:00.000Z",
        "run-103-wait-eval-status": "2026-12-15T12:00:00.000Z",
        "run-103-wait-eval-flag": "2026-12-14T12:00:00.000Z",
        "run-103-wait-ticket": "2026-12-13T12:00:00.000Z",
        "run-103-pending-false": "2026-12-12T12:00:00.000Z",
        "run-103-uncertain-unknown": "2026-12-11T12:00:00.000Z",
        "run-103-miss-b": None,
        "run-103-miss-a": None,
        "run-103-bad-z": "independent-invalid-timestamp",
        "run-103-bad-a": "independent-invalid-timestamp",
    }
    extras: dict[str, dict[str, Any]] = {
        "run-103-wait-needs-human": {"status": "needs_human"},
        "run-103-wait-task": {
            "status": "running",
            "tasks": [{"id": "T-1", "status": "NEEDS_HUMAN"}],
        },
        "run-103-wait-eval-status": {
            "status": "completed",
            "evaluation": {"status": "waiting_human", "waiting_human": False},
        },
        "run-103-wait-eval-flag": {
            "status": "completed",
            "evaluation": {"status": "running", "waiting_human": True},
        },
        "run-103-wait-ticket": {
            "status": "running",
            "tickets": [{"id": "K-1", "status": "NEEDS_HUMAN"}],
        },
        "run-103-pending-false": {
            "status": "running",
            "tasks": [{"id": "T-2", "status": "DONE"}],
            "tickets": [{"id": "K-2", "status": "DONE"}],
            "evaluation": {"status": "running", "waiting_human": False},
        },
        "run-103-uncertain-unknown": {"status": "independent_unreadable_status"},
    }
    for entry in EXPECTED_RUNS[:count]:
        run_id = entry["id"]
        target = runs_dir / run_id
        target.mkdir(parents=True, exist_ok=True)
        manifest = {
            "run_id": run_id,
            "project_path": f"D:/independent-fixture/{run_id}",
            "created_at": "2026-12-01T00:00:00.000Z",
            "idea": entry["label"] + "\n独立验收夹具，不会执行。",
        }
        state: dict[str, Any] = {
            "run_id": run_id,
            "status": entry["status"],
            "created_at": "2026-12-01T00:00:00.000Z",
        }
        updated = times[run_id]
        if updated is not None:
            state["updated_at"] = updated
        state.update(extras.get(run_id, {}))
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (target / "state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def tree_fingerprint(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not root.exists():
        return result
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root)).replace("\\", "/")
        if path.is_dir():
            result[rel + "/"] = "dir"
        elif path.is_file():
            stat = path.stat()
            result[rel] = (
                f"{stat.st_size}:{stat.st_mtime_ns}:{hashlib.sha256(path.read_bytes()).hexdigest()}"
            )
    return result


SERVICE_HELPER = r"""
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const serviceModule = await import(pathToFileURL(path.join(cfg.worktree, "src/ui/server/app-service.ts")).href);
const { createAppService } = serviceModule;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const ready = (id) => async () => {
  if (cfg.delayProbeId === id) await sleep(cfg.delayMs ?? 1200);
  const status = (cfg.probeStatuses && cfg.probeStatuses[id]) || "ready";
  const summary = status === "ready"
    ? `独立验收探针 ${id} 就绪`
    : status === "warning"
      ? `独立验收探针 ${id} 提醒`
      : `独立验收探针 ${id} 阻断`;
  return { status, summary, detail: `由 ticket_103.py 注入的确定性环境探针：${id}` };
};
const probes = {};
for (const id of ["os-architecture", "python-runtime", "project-access", "loopback-port", "git", "uv", "model-credential"]) {
  probes[id] = ready(id);
}

function capabilitiesFor(mode) {
  return {
    startNewRun: true,
    resumeExistingRun: mode === "all" || mode === "resume_only",
    submitControlledCommand: false,
    terminateProcessTree: mode === "all" || mode === "stop_only",
  };
}

const startMs = Date.parse("2026-12-20T00:00:00.000Z");
const supervisionRecord = {
  version: 1,
  supervisionId: "sup-alive-103",
  projectPath: "D:/independent-fixture/project-alive",
  ideaSummary: "独立验收受管进程",
  argsSummary: ["--independent-verify"],
  pid: 10301,
  identity: {
    pid: 10301,
    createdAt: "2026-12-20T00:00:00.000Z",
    commandLine: "node independent-fixture.js --ticket-103",
    kind: "windows",
    processGroupId: null,
  },
  startedAt: "2026-12-20T00:00:00.000Z",
  runId: "run-103-valid-new",
  attribution: "confirmed",
  attributionNote: null,
  processState: "alive",
  exit: null,
  formalStatus: null,
  formalUpdatedAt: null,
  lastError: null,
};

const capabilities = capabilitiesFor(cfg.capsMode || "all");
const notices = [
  {
    kind: "prior_run_alive",
    supervisionId: "sup-alive-103",
    projectPath: "D:/independent-fixture/project-alive",
    runId: "run-103-valid-new",
    actionable: true,
    message: "独立验收：上次运行仍在后台运行。",
  },
  {
    kind: "prior_run_alive",
    supervisionId: "sup-inactive-103",
    projectPath: "D:/independent-fixture/project-inactive",
    runId: "run-103-valid-old",
    actionable: false,
    message: "独立验收：这条先前运行提醒仅作说明。",
  },
  {
    kind: "prior_run_alive",
    supervisionId: "sup-norun-103",
    projectPath: "D:/independent-fixture/project-norun",
    runId: null,
    actionable: true,
    message: "独立验收：缺少运行编号的提醒。",
  },
  {
    kind: "prior_run_interrupted",
    supervisionId: "sup-interrupted-103",
    projectPath: "D:/independent-fixture/project-interrupted",
    runId: "run-103-valid-old",
    actionable: true,
    message: "独立验收：上次运行被中断。",
  },
  {
    kind: "ownership_unconfirmed",
    supervisionId: "sup-owner-103",
    projectPath: "D:/independent-fixture/project-owner",
    runId: null,
    actionable: true,
    message: "独立验收：无法确认进程归属。",
  },
];

const supervisor = cfg.withSupervisor ? {
  capabilities,
  evidence: {
    adapter: "ticket-103-independent-fixture",
    probedAt: "2026-12-20T00:00:00.000Z",
    detail: "真实 app-service 的独立监督端口替身",
  },
  snapshot() {
    return {
      capabilities,
      evidence: {
        adapter: "ticket-103-independent-fixture",
        probedAt: "2026-12-20T00:00:00.000Z",
        detail: "真实 app-service 的独立监督端口替身",
      },
      records: cfg.emptySupervisor ? [] : [supervisionRecord],
      notices: cfg.emptySupervisor ? [] : notices,
    };
  },
  async startNewRun() {
    throw new Error("independent fixture does not implement startNewRun");
  },
  async stop(supervisionId, options) {
    fs.appendFileSync(cfg.callLogPath, JSON.stringify({ method: "stop", supervisionId, options }) + "\n");
    return { supervision: { ...supervisionRecord, supervisionId }, confirmed: false };
  },
  async pause() {
    throw new Error("independent fixture does not implement pause");
  },
  async resumeExistingRun(runId) {
    fs.appendFileSync(cfg.callLogPath, JSON.stringify({ method: "resume", runId }) + "\n");
    return { resumed: true, runId, adapter: "ticket-103-independent-fixture", detail: "独立验收：已恢复运行。" };
  },
  async shutdown() {},
} : undefined;

const options = {
  appInfo: { name: "Software Engine", version: "0.1.0", platform: process.platform },
  runsDir: cfg.runsDir,
  assetsDir: path.join(cfg.worktree, "src/ui/dist"),
  userDataDir: cfg.userDataDir,
  projectRoot: cfg.worktree,
  secureCookies: false,
  environmentProbes: probes,
  environmentTimeoutMs: 10000,
  ...(supervisor ? { supervisor } : {}),
  ...(typeof cfg.nowOffsetMs === "number" ? { now: () => Date.now() + cfg.nowOffsetMs } : {}),
};
const service = createAppService(options);
try {
  const address = await service.start();
  fs.writeFileSync(cfg.readyFile, JSON.stringify(address), "utf8");
  process.stdout.write(`READY ${JSON.stringify(address)}\n`);
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", async (chunk) => {
    if (chunk.includes("shutdown")) {
      try { await service.close(); } finally { process.exit(0); }
    }
  });
} catch (error) {
  process.stderr.write(`SERVICE_START_FAILED ${error && error.stack ? error.stack : String(error)}\n`);
  process.exit(1);
}
"""


BROWSER_DRIVER = r"""
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const { chromium } = require(path.join(cfg.worktree, "src/desktop/node_modules/playwright-core"));
const checks = [];
const apiResponses = [];
const apiRequests = [];
const consoleErrors = [];
const pageErrors = [];
let browser;
let page;

function pass(message, detail) {
  checks.push(detail === undefined ? { ok: true, message } : { ok: true, message, detail });
  console.log("PASS " + message + (detail === undefined ? "" : " | " + JSON.stringify(detail)));
}
function ok(condition, message, detail) {
  if (!condition) throw new Error("ASSERT: " + message + (detail === undefined ? "" : " | " + JSON.stringify(detail)));
  pass(message, detail);
}
const text = async (id) => ((await page.getByTestId(id).innerText()) || "").trim();
const count = async (id) => page.getByTestId(id).count();
async function waitFn(fn, arg, timeout = 10000) {
  await page.waitForFunction(fn, arg, { timeout });
}
async function waitText(id, needle, timeout = 10000) {
  await waitFn(({ id, needle }) => {
    const el = document.querySelector('[data-testid="' + id + '"]');
    return !!el && ((el.innerText || "").includes(needle));
  }, { id, needle }, timeout);
}
async function waitFreshness(value, timeout = 15000) {
  await waitFn(({ value }) => {
    return document.querySelector('[data-testid="home-env-freshness"]')?.getAttribute("data-freshness") === value;
  }, { value }, timeout);
}
async function openHome() {
  await page.goto(cfg.bootstrapUrl, { waitUntil: "domcontentloaded" });
  await page.getByTestId("home-page").waitFor({ state: "visible" });
}
function navHome() {
  return page.locator('nav[aria-label="主导航"] button').filter({ hasText: "首页" }).first();
}
async function gotoWizardAndBack(label) {
  await waitFn(() => !!Array.from(document.querySelectorAll("h1,h2,h3")).find((el) => (el.innerText || "").includes("准备一次新的运行")));
  pass(label + "：真实 UI 到达新建运行向导");
  const home = navHome();
  ok(await home.count() === 1, "主导航存在「首页」注册入口");
  await home.click();
  await page.getByTestId("home-page").waitFor({ state: "visible" });
  pass("从新建运行向导点击主导航「首页」返回首页");
}

async function checkRuns() {
  const expected = cfg.expectedRuns;
  await waitFn(({ n }) => document.querySelectorAll('[data-testid="home-run-row"]').length === n, { n: expected.length });
  const rows = await page.locator('[data-testid="home-run-row"]').evaluateAll((els) => els.map((el) => ({
    id: el.getAttribute("data-run-id"),
    status: el.getAttribute("data-status"),
    text: el.innerText || "",
  })));
  const ids = rows.map((row) => row.id);
  ok(JSON.stringify(ids) === JSON.stringify(expected.map((row) => row.id)),
    "运行列表顺序：有效时间降序、同时刻/缺失/非法时间保持服务返回次序", ids);
  for (const entry of expected) {
    const row = rows.find((item) => item.id === entry.id);
    ok(!!row && row.status === entry.status && row.text.includes(entry.label),
      "运行行字段与摘要一致：" + entry.id, { status: row && row.status, label: entry.label });
    const timeKind = await page.locator('[data-testid="home-run-row"][data-run-id="' + entry.id + '"] [data-testid="home-run-time"]').getAttribute("data-time-kind");
    ok(timeKind === entry.timeKind, "运行时间语义：" + entry.id + " => " + entry.timeKind, timeKind);
    if (entry.timeKind === "missing") {
      ok(row.text.includes("最后活动时间缺失"), "缺失时间不伪造日期：" + entry.id);
    } else if (entry.timeKind === "invalid") {
      ok(row.text.includes("最后活动时间无法解析"), "非法时间不伪造日期：" + entry.id);
    }
  }
  for (const id of ["run-103-wait-task", "run-103-wait-eval-status", "run-103-wait-eval-flag", "run-103-wait-ticket"]) {
    const row = rows.find((item) => item.id === id);
    ok(!!row && row.text.includes("等待人工处理"), "非 needs_human 但待人工的摘要显示等待徽标：" + id);
  }
  const pendingFalse = rows.find((item) => item.id === "run-103-pending-false");
  ok(!!pendingFalse && !pendingFalse.text.includes("等待人工处理"), "无待办的运行不显示等待徽标");
  await waitFn(() => document.querySelectorAll('ul[aria-label="等待你处理的运行"] [data-testid="home-attention-row"]').length === 5);
  const waiting = await page.locator('ul[aria-label="等待你处理的运行"] [data-testid="home-attention-row"]').evaluateAll((els) => els.map((el) => el.getAttribute("data-run-id")));
  ok(JSON.stringify([...waiting].sort()) === JSON.stringify([
    "run-103-wait-needs-human", "run-103-wait-task", "run-103-wait-eval-status",
    "run-103-wait-eval-flag", "run-103-wait-ticket",
  ].sort()), "待人工汇总的集合恰为服务端 pending=true 的 5 条运行，不含无待办/未知项", waiting);
  const uncertain = await page.locator('ul[aria-label="状态待确认的运行"] [data-testid="home-attention-row"]').evaluateAll((els) => els.map((el) => ({
    id: el.getAttribute("data-run-id"), flag: el.getAttribute("data-uncertain"), text: el.innerText || "",
  })));
  ok(uncertain.length === 1 && uncertain[0].id === "run-103-uncertain-unknown" && uncertain[0].flag === "true" && uncertain[0].text.includes("状态未知"),
    "未知状态单列为待确认，不冒充待人工", uncertain);
  const attentionCount = (await text("home-attention-count")).replace(/\s+/g, " ");
  ok(attentionCount.includes("5 项待处理 · 1 项待确认"), "首页待处理计数与摘要一致", attentionCount);
  ok(await count("home-runs-error") === 0 && await count("home-attention-unknown") === 0, "正常加载时无运行错误/未知占位");
}

const CAPS = {
  all: { resume: true, stop: true, line: "继续已有运行：可用 · 停止进程：可用" },
  none: { resume: false, stop: false, line: "继续已有运行：未开放 · 停止进程：未开放" },
  resume_only: { resume: true, stop: false, line: "继续已有运行：可用 · 停止进程：未开放" },
  stop_only: { resume: false, stop: true, line: "继续已有运行：未开放 · 停止进程：可用" },
};
const NOTICE = {
  alive: "独立验收：上次运行仍在后台运行。",
  inactive: "独立验收：这条先前运行提醒仅作说明。",
  norun: "独立验收：缺少运行编号的提醒。",
  interrupted: "独立验收：上次运行被中断。",
  ownership: "独立验收：无法确认进程归属。",
};
function noticeBy(message) {
  return page.locator('[data-testid="home-notice"]').filter({ hasText: message });
}
async function noticeState(message) {
  const n = noticeBy(message);
  return {
    count: await n.count(),
    text: await n.innerText(),
    resume: await n.getByTestId("home-resume").count(),
    stop: await n.getByTestId("home-stop").count(),
    view: await n.getByTestId("home-view-run").count(),
    dismiss: await n.getByTestId("home-notice-dismiss").count(),
  };
}
async function checkSupervisor(mode) {
  const caps = CAPS[mode];
  await waitText("home-capabilities", caps.line);
  const capText = (await text("home-capabilities")).replace(/\s+/g, " ");
  ok(capText.includes(caps.line), "运行层能力开关真实反映到首页：" + mode, capText);
  await waitFn(() => document.querySelectorAll('[data-testid="home-notice"]').length === 5);
  ok(await count("home-supervisor-empty") === 0 && await count("home-supervisor-error") === 0, "监督器状态正常时无空/错占位");
  const alive = await noticeState(NOTICE.alive);
  ok(alive.count === 1 && alive.dismiss === 1 && alive.view === 1 && alive.resume === Number(caps.resume) && alive.stop === Number(caps.stop),
    "alive 且 actionable 的提醒按两个开关独立显示继续/停止：" + mode, alive);
  if (!caps.resume) ok(alive.text.includes("当前运行层未开放「继续已有运行」能力，这里只显示提醒。"), "关闭继续能力时说明原因：" + mode);
  if (!caps.stop) ok(alive.text.includes("当前运行层未开放停止进程能力。"), "关闭停止能力时说明原因：" + mode);
  const inactive = await noticeState(NOTICE.inactive);
  ok(inactive.count === 1 && inactive.resume === 0 && inactive.stop === 0 && inactive.view === 1 && inactive.dismiss === 1
    && inactive.text.includes("这条提醒不需要在这里处理。"), "capabilities 全开也不越过 actionable=false：" + mode, inactive);
  const norun = await noticeState(NOTICE.norun);
  ok(norun.count === 1 && norun.resume === 0 && norun.stop === Number(caps.stop) && norun.view === 0 && norun.dismiss === 1,
    "alive 缺少 runId 时不能继续，停止仍由能力单独决定：" + mode, norun);
  if (caps.resume) ok(norun.text.includes("提醒里缺少运行编号，暂时不能继续这次运行。"), "缺少运行编号的说明：" + mode);
  else ok(norun.text.includes("当前运行层未开放「继续已有运行」能力，这里只显示提醒。"), "无继续能力优先解释能力开关：" + mode);
  const interrupted = await noticeState(NOTICE.interrupted);
  ok(interrupted.count === 1 && interrupted.resume === 0 && interrupted.stop === 0 && interrupted.view === 1 && interrupted.dismiss === 1
    && interrupted.text.includes("这条提醒只作说明"), "中断提醒只读说明，不显示继续/停止：" + mode, interrupted);
  const ownership = await noticeState(NOTICE.ownership);
  ok(ownership.count === 1 && ownership.resume === 0 && ownership.stop === 0 && ownership.view === 0 && ownership.dismiss === 1
    && ownership.text.includes("无法确认这个进程属于 SE，首页不提供继续或停止操作。"), "归属未确认提醒不显示操作/查看运行：" + mode, ownership);
  return { alive };
}

async function rich() {
  await openHome();
  ok(new URL(page.url()).pathname === "/", "无路径默认进入首页", page.url());
  ok((await page.title()).includes("工作台"), "首页由生产工作台壳加载", await page.title());
  const homeNav = navHome();
  ok(await homeNav.count() === 1, "首页模块在主导航注册一个入口");
  await page.goto(new URL("/start", cfg.baseUrl).href, { waitUntil: "domcontentloaded" });
  await gotoWizardAndBack("直接访问 /start");
  // The shell keeps its location in React state, so returning in-app leaves /start in the URL.
  // Put the browser back on the canonical default URL before later asserting reload behaviour.
  await page.goto(new URL("/", cfg.baseUrl).href, { waitUntil: "domcontentloaded" });
  await page.getByTestId("home-page").waitFor({ state: "visible" });
  await page.getByTestId("home-new-run").click();
  await gotoWizardAndBack("点击首页新建运行");
  await checkRuns();
  await waitFreshness("unchecked");
  ok((await text("home-env-freshness")).includes("尚未检查"), "首次环境徽标为尚未检查");
  ok(await count("home-env-readiness") === 0, "未检查时不渲染 readiness 徽标");
  ok((await text("home-env-next-step")).includes("还没有检查过环境"), "未检查时说明尚不能判断启动条件");
  ok(await count("home-new-run-note") === 0, "未检查时没有伪造可开始/阻断提示");

  await page.getByTestId("home-env-check").click();
  await waitFreshness("checking");
  ok((await text("home-env-freshness")).includes("正在检查"), "点击检查后进入检查中");
  ok(await count("home-env-readiness") === 0, "检查中不提前冒充就绪/阻断结论");
  ok((await text("home-env-next-step")).includes("正在检查本机环境"), "检查中给出自动更新说明");
  await waitFreshness("fresh", 15000);
  ok((await text("home-env-freshness")).includes("结果有效"), "检查完成徽标为结果有效");
  ok((await text("home-env-readiness")).includes("被阻断"), "必备项失败的真实结果显示被阻断");
  ok((await text("home-env-stats")).replace(/\s+/g, " ") === "阻断项 1 · 提醒 2 · 待确认 0", "阻断/提醒/待确认统计来自真实探针状态");
  const envNext = await text("home-env-next-step");
  ok(envNext.includes("暂时不能开始") && envNext.includes("阻断项"), "被阻断时不声明满足启动条件", envNext);
  ok((await text("home-new-run-note")).includes("环境有 1 项阻断，建议先处理再开始。"), "首页提示被阻断数量");

  await checkSupervisor("all");
  // Dismissal is local view state only: reload restores the authoritative notice.
  await noticeBy(NOTICE.alive).getByTestId("home-notice-dismiss").click();
  await waitFn(() => document.querySelectorAll('[data-testid="home-notice"]').length === 4);
  ok(await noticeBy(NOTICE.alive).count() === 0, "关闭按钮只隐藏当前提醒");
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.getByTestId("home-page").waitFor({ state: "visible" });
  await waitFn(() => document.querySelectorAll('[data-testid="home-notice"]').length === 5);
  ok(await noticeBy(NOTICE.alive).count() === 1, "重新加载后服务器提醒重新出现，关闭未写后端");

  await noticeBy(NOTICE.alive).getByTestId("home-stop").click();
  const stopText = "已向进程 sup-alive-103 发送停止请求，但还没有确认它已退出；请稍后刷新查看。";
  await waitText("home-action-message", stopText);
  ok((await text("home-action-message")).includes(stopText), "停止进程真实请求未确认时不伪造已退出", await text("home-action-message"));
  await noticeBy(NOTICE.alive).getByTestId("home-resume").click();
  const resumeText = "已继续运行 run-103-valid-new。独立验收：已恢复运行。";
  await waitText("home-action-message", resumeText);
  ok((await text("home-action-message")).includes(resumeText), "继续运行真实请求成功并展示宿主结果", await text("home-action-message"));
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    const logged = fs.existsSync(cfg.callLogPath) ? fs.readFileSync(cfg.callLogPath, "utf8") : "";
    if (logged.includes('"method":"stop"') && logged.includes('"method":"resume"')) break;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  const calls = fs.existsSync(cfg.callLogPath)
    ? fs.readFileSync(cfg.callLogPath, "utf8").trim().split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line))
    : [];
  const stopCall = calls.find((item) => item.method === "stop" && item.supervisionId === "sup-alive-103");
  const resumeCall = calls.find((item) => item.method === "resume" && item.runId === "run-103-valid-new");
  ok(!!stopCall && stopCall.options && stopCall.options.force === false, "首页停止按钮命中真实 POST 并传 force=false", stopCall);
  ok(!!resumeCall, "首页继续按钮命中真实 POST 并传对应 runId", resumeCall);
  ok(apiResponses.some((r) => r.method === "POST" && r.path === "/api/supervisor/processes/sup-alive-103/stop" && r.status === 200),
    "停止进程 HTTP 200 原始响应已观测");
  ok(apiResponses.some((r) => r.method === "POST" && r.path === "/api/supervisor/runs/run-103-valid-new/resume" && r.status === 200),
    "继续运行 HTTP 200 原始响应已观测");
  ok(await count("home-runs-error") === 0 && await count("home-env-error") === 0 && await count("home-supervisor-error") === 0,
    "全部真实动作后首页三个区域均保持正常状态");
}

async function resilience() {
  let phase = "loading";
  const fail = { runs: false, env: false, supervisor: false };
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const p = url.pathname;
    const method = request.method();
    if (phase === "errors" && fail.runs && method === "GET" && p === "/api/runs") {
      return route.fulfill({
        status: 500, contentType: "application/json",
        body: JSON.stringify({ ok: false, error: { code: "INTERNAL_ERROR", message: "独立验收：运行列表读取失败" } }),
      });
    }
    if (phase === "errors" && fail.env && method === "GET" && p === "/api/environment") {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, data: { state: "ready" } }) });
    }
    if (phase === "errors" && fail.supervisor && method === "GET" && p === "/api/supervisor") {
      return route.fulfill({
        status: 500, contentType: "application/json",
        body: JSON.stringify({ ok: false, error: { code: "INTERNAL_ERROR", message: "独立验收：运行层读取失败" } }),
      });
    }
    if (phase === "loading" && method === "GET" && ["/api/runs", "/api/environment", "/api/supervisor"].includes(p)) {
      await new Promise((resolve) => setTimeout(resolve, 1800));
    }
    return route.continue();
  });

  await openHome();
  await waitText("home-runs", "正在读取运行记录…");
  await waitText("home-attention", "正在汇总需要你处理的事项…");
  await waitText("home-environment", "正在读取环境状态…");
  await waitText("home-supervisor", "正在读取后台进程状态…");
  pass("初始网络挂起时运行/待办/环境/监督器分别显示真实加载态");
  ok(await count("home-env-readiness") === 0 && await count("home-capabilities") === 0,
    "加载中不渲染结论徽标或能力结论");
  phase = "normal";
  await waitFn(({ n }) => document.querySelectorAll('[data-testid="home-run-row"]').length === n, { n: 15 });
  await waitText("home-capabilities", "继续已有运行：可用 · 停止进程：可用");
  ok(await count("home-runs-empty") === 0 && await count("home-supervisor-empty") === 0, "加载结束后真实数据替换加载态");

  phase = "errors";
  fail.runs = true;
  fail.env = true;
  fail.supervisor = true;
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.getByTestId("home-page").waitFor({ state: "visible" });
  await waitText("home-runs-error", "独立验收：运行列表读取失败");
  await waitText("home-environment", "服务返回的环境检查结果格式异常，请稍后重试或重新加载。");
  await waitText("home-supervisor-error", "独立验收：运行层读取失败");
  ok((await text("home-runs-error")).includes("运行记录没有取回"), "运行列表真实 500 显示独立错误面板");
  ok((await text("home-environment")).includes("环境检查没有完成"), "环境畸形 200 载荷显示契约错误，不回退假结果");
  ok((await text("home-supervisor-error")).includes("后台任务状态没有取回"), "监督器真实 500 显示独立错误面板");
  ok(await count("home-run-row") === 0 && await count("home-env-readiness") === 0 && await count("home-capabilities") === 0,
    "三处错误同时发生时无行/无结论徽标/无能力兜底");
  ok(await count("home-env-stats") === 0 && await count("home-supervisor-empty") === 0, "错误状态不冒充统计或空状态");
  ok(await count("home-env-freshness") === 0 && await count("home-env-readiness") === 0
    && (await text("home-env-error")).includes("格式异常"), "环境读取失败显示独立错误，不渲染虚假的新鲜度或结论徽标");

  fail.runs = false;
  await page.getByTestId("home-runs-error").getByRole("button", { name: "重试" }).click();
  await waitFn(({ n }) => document.querySelectorAll('[data-testid="home-run-row"]').length === n, { n: 15 });
  ok(await count("home-runs-error") === 0, "仅运行列表重试即可恢复真实列表");
  ok(await count("home-environment") > 0 && (await text("home-environment")).includes("服务返回的环境检查结果格式异常")
    && (await text("home-supervisor-error")).includes("独立验收：运行层读取失败"), "运行重试不误清环境/监督器错误");

  fail.env = false;
  await page.getByTestId("home-env-check").click();
  await waitFreshness("fresh", 15000);
  const recoveredReadiness = await text("home-env-readiness");
  ok(recoveredReadiness.includes("就绪") && await count("home-env-error") === 0, "环境错误后重新检查可恢复为真实就绪",
    { readiness: recoveredReadiness, envErrorCount: await count("home-env-error"), freshness: await text("home-env-freshness") });
  ok((await text("home-supervisor-error")).includes("独立验收：运行层读取失败"), "环境恢复不影响监督器错误区");
  await waitFn(({ n }) => document.querySelectorAll('[data-testid="home-run-row"]').length === n, { n: 15 });

  fail.supervisor = false;
  await page.getByTestId("home-supervisor-error").getByRole("button", { name: "重试" }).click();
  await waitText("home-capabilities", "继续已有运行：可用 · 停止进程：可用");
  ok(await count("home-supervisor-error") === 0, "监督器单独重试恢复真实能力与提醒");
  await checkSupervisor("all");
  ok((await text("home-env-readiness")).includes("就绪"), "监督器恢复保留环境就绪结果");
  ok(await page.locator('[data-testid="home-run-row"]').count() === 15, "监督器恢复保留运行列表");
}

async function empty() {
  await openHome();
  ok(new URL(page.url()).pathname === "/", "空数据场景也从默认首页进入");
  await page.getByTestId("home-runs-empty").waitFor({ state: "visible" });
  ok((await text("home-runs-empty")).includes("还没有运行记录"), "没有运行目录时显示真空状态");
  ok(await count("home-attention-none") === 1 && await count("home-attention-unknown") === 0, "空运行列表不算未知故障");
  await page.getByTestId("home-supervisor-empty").waitFor({ state: "visible" });
  ok(await count("home-capabilities") === 0, "无监督器时不伪造能力行");
  await waitFreshness("unchecked");
  ok((await text("home-env-freshness")).includes("尚未检查") && await count("home-env-readiness") === 0, "空场景首屏仍不冒充环境结论");
  await page.getByTestId("home-runs-empty").getByRole("button", { name: "前往新建运行" }).click();
  await gotoWizardAndBack("空状态按钮");
  await page.getByTestId("home-runs-empty").waitFor({ state: "visible" });
  await waitFreshness("unchecked");
  await page.getByTestId("home-env-check").click();
  await waitFreshness("fresh", 10000);
  ok((await text("home-env-readiness")).includes("就绪"), "全部真实探针就绪时显示就绪");
  ok((await text("home-env-stats")).replace(/\s+/g, " ") === "阻断项 0 · 提醒 0 · 待确认 0", "全就绪统计为 0/0/0");
  ok((await text("home-env-next-step")).includes("可以前往"), "全就绪给出可开始引导");
  ok(await count("home-new-run-note") === 0, "全就绪不误报阻断/过期提示");
  await page.getByTestId("home-new-run").click();
  await gotoWizardAndBack("就绪后的新建按钮");
  await waitText("home-env-readiness", "就绪");
  ok(await count("home-new-run-note") === 0, "宿主保存的检查结果在导航往返后仍为就绪");
  await page.getByTestId("home-supervisor-empty").waitFor({ state: "visible" });
}

async function stale() {
  await openHome();
  await waitFreshness("unchecked");
  ok(await count("home-env-readiness") === 0 && await count("home-new-run-note") === 0, "过期场景初始未检查不伪造结论");
  await page.getByTestId("home-env-check").click();
  await waitFreshness("stale", 15000);
  ok((await text("home-env-freshness")).includes("结果已过时"), "已完成但超过 30 分钟的结果显示已过时");
  ok(await count("home-env-readiness") === 0, "过期结果不渲染就绪徽标（即使原始 readiness 为 ready）");
  ok(await count("home-env-stats") === 0, "过期结果不冒充当前统计");
  const next = await text("home-env-next-step");
  ok(next === "请重新检查，获取最新结论。", "过期下一步要求重新检查", next);
  const note = await text("home-new-run-note");
  ok(note.includes("环境结果已过时，当前是否可开始待确认。") && note.includes("去检查环境"), "过期时首页 CTA 提示待确认", note);
  const raw = await page.evaluate(async () => (await (await fetch("/api/environment", { cache: "no-store" })).json()).data);
  const age = Date.now() - Date.parse(raw.checkedAt);
  ok(raw.state === "checked" && raw.readiness === "ready" && age >= 30 * 60 * 1000,
    "原始服务快照确为 ready 但 checkedAt 超龄，UI 仍不冒充绿", { state: raw.state, readiness: raw.readiness, ageMs: age });
}

async function caps(name, mode) {
  await openHome();
  await checkSupervisor(mode);
}

async function main() {
  browser = await chromium.launch({
    executablePath: cfg.chromePath,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  page.on("request", (request) => {
    if (request.url().includes("/api/")) apiRequests.push({ method: request.method(), path: new URL(request.url()).pathname });
  });
  page.on("response", (response) => {
    if (response.url().includes("/api/")) {
      apiResponses.push({ method: response.request().method(), path: new URL(response.url()).pathname, status: response.status() });
    }
  });
  if (cfg.mode === "rich") await rich();
  else if (cfg.mode === "resilience") await resilience();
  else if (cfg.mode === "empty") await empty();
  else if (cfg.mode === "stale") await stale();
  else if (cfg.mode === "caps_none") await caps(cfg.mode, "none");
  else if (cfg.mode === "caps_resume_only") await caps(cfg.mode, "resume_only");
  else if (cfg.mode === "caps_stop_only") await caps(cfg.mode, "stop_only");
  else throw new Error("unknown mode " + cfg.mode);
  fs.writeFileSync(cfg.resultPath, JSON.stringify({
    ok: true, mode: cfg.mode, checks, apiRequests, apiResponses, consoleErrors, pageErrors, finalUrl: page.url(),
  }, null, 2), "utf8");
  console.log("DRIVER_OK mode=" + cfg.mode + " checks=" + checks.length + " finalUrl=" + page.url());
}

(async () => {
  let exit = 0;
  try {
    await main();
  } catch (error) {
    exit = 1;
    console.error("DRIVER_FAIL mode=" + cfg.mode + "\n" + (error && error.stack ? error.stack : String(error)));
    try {
      if (page) {
        fs.writeFileSync(cfg.resultPath + ".dom.txt", await page.evaluate(() => document.body.innerText), "utf8");
        fs.writeFileSync(cfg.resultPath + ".html.txt", await page.content(), "utf8");
      }
    } catch (_) {}
    try {
      fs.writeFileSync(cfg.resultPath, JSON.stringify({
        ok: false, mode: cfg.mode, error: String(error && error.stack ? error.stack : error),
        checks, apiRequests, apiResponses, consoleErrors, pageErrors,
      }, null, 2), "utf8");
    } catch (_) {}
  } finally {
    try { if (browser) await browser.close(); } catch (_) {}
  }
  process.exit(exit);
})();
"""


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class FixtureService:
    def __init__(self, helper_path: Path, base: Path, name: str, service_cfg: dict[str, Any]):
        self.base = base / "scenarios" / name
        self.base.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.log_path = self.base / "service.log"
        self.config_path = self.base / "service-config.json"
        self.ready_path = self.base / "ready.json"
        self.proc: subprocess.Popen[str] | None = None
        self.log_file = None
        self.info: dict[str, Any] = {}
        self.cfg = service_cfg
        self.helper_path = helper_path

    def start(self) -> dict[str, Any]:
        self.ready_path.unlink(missing_ok=True)
        full = dict(self.cfg)
        full.update(
            {"readyFile": str(self.ready_path), "callLogPath": str(self.base / "actions.jsonl")}
        )
        write_text(self.config_path, json.dumps(full, ensure_ascii=False, indent=2))
        self.log_file = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [NODE, str(self.helper_path), str(self.config_path)],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self.ready_path.exists():
                self.info = json.loads(self.ready_path.read_text(encoding="utf-8"))
                return self.info
            if self.proc.poll() is not None:
                break
            time.sleep(0.05)
        try:
            self.log_file.flush()
            detail = self.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        except OSError:
            detail = ""
        self.stop()
        raise RuntimeError(f"fixture service {self.name} failed to start:\n{detail}")

    def stop(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                try:
                    if self.proc.stdin is not None:
                        self.proc.stdin.write("shutdown\n")
                        self.proc.stdin.flush()
                    self.proc.wait(timeout=5)
                except Exception:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                        )
                    else:
                        self.proc.kill()
            self.proc = None
        if self.log_file is not None:
            try:
                self.log_file.close()
            except OSError:
                pass
            self.log_file = None


def scenario_cfg(
    name: str,
    base: Path,
    with_runs: bool,
    with_supervisor: bool,
    caps: str = "all",
    probe_statuses: dict[str, str] | None = None,
    delay_probe: str | None = None,
    delay_ms: int = 0,
    now_offset_ms: int | None = None,
) -> tuple[dict[str, Any], Path]:
    runs_dir = base / "scenarios" / name / "runs"
    if with_runs:
        create_runs(runs_dir)
    else:
        runs_dir.mkdir(parents=True, exist_ok=True)
    user_dir = base / "scenarios" / name / "userdata"
    user_dir.mkdir(parents=True, exist_ok=True)
    statuses = probe_statuses or {
        "os-architecture": "ready",
        "python-runtime": "ready",
        "project-access": "ready",
        "loopback-port": "ready",
        "git": "ready",
        "uv": "ready",
        "model-credential": "ready",
    }
    cfg: dict[str, Any] = {
        "worktree": str(ROOT),
        "runsDir": str(runs_dir),
        "userDataDir": str(user_dir),
        "capsMode": caps,
        "withSupervisor": with_supervisor,
        "probeStatuses": statuses,
        "delayProbeId": delay_probe,
        "delayMs": delay_ms,
    }
    if now_offset_ms is not None:
        cfg["nowOffsetMs"] = now_offset_ms
    return cfg, runs_dir


def run_browser_mode(
    mode: str,
    helper_path: Path,
    driver_path: Path,
    base: Path,
    service_cfg: dict[str, Any],
    runs_dir: Path,
    extra_cfg: dict[str, Any] | None = None,
    verify_runs_unchanged: bool = False,
    assert_actions: bool = False,
) -> None:
    svc = FixtureService(helper_path, base, mode, service_cfg)
    before_tree = tree_fingerprint(runs_dir)
    try:
        info = svc.start()
        result_path = svc.base / "browser-result.json"
        cfg: dict[str, Any] = {
            "mode": mode,
            "worktree": str(ROOT),
            "baseUrl": info["origin"],
            "bootstrapUrl": info["bootstrapUrl"],
            "chromePath": str(CHROME),
            "resultPath": str(result_path),
            "callLogPath": str(svc.base / "actions.jsonl"),
        }
        if extra_cfg:
            cfg.update(extra_cfg)
        cfg_path = svc.base / "browser-config.json"
        write_text(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2))
        ok = run_command(f"browser-{mode}", [NODE, str(driver_path), str(cfg_path)], timeout=150)
        record_ok(
            svc.log_path.exists(),
            f"browser-{mode} real app-service log retained",
            str(svc.log_path),
        )
        if result_path.exists():
            try:
                evidence = json.loads(result_path.read_text(encoding="utf-8"))
                say(
                    f"[browser-{mode}] driver checks={len(evidence.get('checks', []))} ok={evidence.get('ok')} "
                    f"apiRequests={len(evidence.get('apiRequests', []))} result={result_path}"
                )
            except json.JSONDecodeError as exc:
                record_ok(False, f"browser-{mode} result JSON is readable", str(exc))
        if verify_runs_unchanged:
            after_tree = tree_fingerprint(runs_dir)
            record_ok(
                before_tree == after_tree,
                "首页读取、轮询、继续/停止动作均未写入运行夹具目录",
                {"filesBefore": len(before_tree), "filesAfter": len(after_tree)},
            )
            if assert_actions:
                calls_path = svc.base / "actions.jsonl"
                calls = []
                if calls_path.exists():
                    calls = [
                        json.loads(line)
                        for line in calls_path.read_text(encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                stop_calls = [c for c in calls if c.get("method") == "stop"]
                resume_calls = [c for c in calls if c.get("method") == "resume"]
                record_ok(
                    len(stop_calls) == 1
                    and stop_calls[0].get("supervisionId") == "sup-alive-103"
                    and stop_calls[0].get("options") == {"force": False},
                    "监督端口实际收到一次 force=false 的停止请求",
                    stop_calls,
                )
                record_ok(
                    len(resume_calls) == 1 and resume_calls[0].get("runId") == "run-103-valid-new",
                    "监督端口实际收到一次对应 runId 的继续请求",
                    resume_calls,
                )
        if not ok:
            say(f"[browser-{mode}] raw result directory: {svc.base}")
    finally:
        svc.stop()


def main() -> int:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    say(f"ticket #103 independent verify; root={ROOT}")
    say(f"raw logs and generated isolated harness: {RUN_DIR}")
    record_ok(CHROME.exists(), "Chromium executable exists", str(CHROME))
    record_ok(
        (UI / "node_modules" / "playwright-core").exists()
        or (DESKTOP / "node_modules" / "playwright-core").exists(),
        "playwright-core is already installed in the desktop dependencies",
    )

    ui_built = run_command("ui-build", [NPM, "--prefix", "src/ui", "run", "build"], timeout=240)
    run_command("ui-full-tests", [NPM, "--prefix", "src/ui", "test"], timeout=300)
    run_command(
        "ui-ticket-103-tests",
        [
            NPM,
            "--prefix",
            "src/ui",
            "test",
            "--",
            "src/__tests__/ticket_103_home.test.tsx",
            "src/__tests__/ticket_103_home_service.test.ts",
            "src/__tests__/ticket_102_start_wizard.test.tsx",
        ],
        timeout=180,
    )
    run_command(
        "ui-tsc",
        [NODE, "node_modules/typescript/bin/tsc", "--noEmit", "-p", "tsconfig.json"],
        cwd=UI,
        timeout=180,
    )
    run_command("desktop-build", [NPM, "--prefix", "src/desktop", "run", "build"], timeout=300)
    run_command("desktop-full-tests", [NPM, "--prefix", "src/desktop", "test"], timeout=300)
    run_command(
        "desktop-typecheck", [NPM, "--prefix", "src/desktop", "run", "typecheck"], timeout=240
    )
    if FAST:
        say("[fast] SE_VERIFY_103_FAST=1: repository-wide ruff/mypy/pytest skipped")
    else:
        run_command(
            "python-ruff",
            [PY, "-m", "ruff", "check", "src", "tests", "tools/verify/ticket_103.py"],
            timeout=180,
        )
        run_command("python-mypy", [PY, "-m", "mypy", "src"], timeout=300)
        run_command("python-pytest", [PY, "-m", "pytest"], timeout=900)

    if not ui_built:
        record_ok(False, "independent browser verification requires a fresh UI build")
    else:
        helper_path = RUN_DIR / "service_helper.mjs"
        driver_path = RUN_DIR / "browser_driver.cjs"
        write_text(helper_path, SERVICE_HELPER)
        write_text(driver_path, BROWSER_DRIVER)
        try:
            rich_cfg, rich_runs = scenario_cfg(
                "rich",
                RUN_DIR / "fixtures",
                with_runs=True,
                with_supervisor=True,
                caps="all",
                probe_statuses={
                    "os-architecture": "fail",
                    "python-runtime": "ready",
                    "project-access": "ready",
                    "loopback-port": "ready",
                    "git": "warning",
                    "uv": "ready",
                    "model-credential": "warning",
                },
                delay_probe="os-architecture",
                delay_ms=1400,
            )
            run_browser_mode(
                "rich",
                helper_path,
                driver_path,
                RUN_DIR / "fixtures",
                rich_cfg,
                rich_runs,
                {"expectedRuns": EXPECTED_RUNS},
                verify_runs_unchanged=True,
                assert_actions=True,
            )

            resilience_cfg, resilience_runs = scenario_cfg(
                "resilience",
                RUN_DIR / "fixtures",
                with_runs=True,
                with_supervisor=True,
                caps="all",
            )
            run_browser_mode(
                "resilience",
                helper_path,
                driver_path,
                RUN_DIR / "fixtures",
                resilience_cfg,
                resilience_runs,
                {"expectedRuns": EXPECTED_RUNS},
                verify_runs_unchanged=True,
            )

            empty_cfg, empty_runs = scenario_cfg(
                "empty",
                RUN_DIR / "fixtures",
                with_runs=False,
                with_supervisor=False,
                caps="all",
            )
            run_browser_mode(
                "empty", helper_path, driver_path, RUN_DIR / "fixtures", empty_cfg, empty_runs
            )

            stale_cfg, stale_runs = scenario_cfg(
                "stale",
                RUN_DIR / "fixtures",
                with_runs=False,
                with_supervisor=False,
                caps="all",
                now_offset_ms=-2 * 60 * 60 * 1000,
            )
            run_browser_mode(
                "stale", helper_path, driver_path, RUN_DIR / "fixtures", stale_cfg, stale_runs
            )

            for mode, caps_mode in [
                ("caps_none", "none"),
                ("caps_resume_only", "resume_only"),
                ("caps_stop_only", "stop_only"),
            ]:
                cap_cfg, cap_runs = scenario_cfg(
                    mode,
                    RUN_DIR / "fixtures",
                    with_runs=False,
                    with_supervisor=True,
                    caps=caps_mode,
                )
                run_browser_mode(
                    mode, helper_path, driver_path, RUN_DIR / "fixtures", cap_cfg, cap_runs
                )
        except Exception as exc:
            record_ok(False, "independent browser/service scenarios start and complete", repr(exc))

    summary = {
        "ok": not FAILURES,
        "checkedAt": datetime.now().isoformat(timespec="seconds"),
        "root": str(ROOT),
        "fast": FAST,
        "checks": len(RESULTS),
        "failures": FAILURES,
        "logDir": str(RUN_DIR),
        "results": RESULTS,
    }
    summary_path = RUN_DIR / "summary.json"
    write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))
    say("\n=== ticket #103 independent verification summary ===")
    say(f"checks={len(RESULTS)} failures={len(FAILURES)} summary={summary_path}")
    if FAILURES:
        for failure in FAILURES:
            say("FAILED: " + failure)
        return 1
    say("ALL GREEN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
