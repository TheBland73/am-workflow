#!/usr/bin/env python3
"""#93 真源纯投影与未知枚举 独立验收入口（verify-author-09，仅标准库）。

只从 src/ui/src/core/run/index.ts（barrel）导入公开符号；在系统临时目录生成
独立 Node 行为探针和独立 TypeScript 类型探针，覆盖枚举三态、state/graph/layout/
acceptance 投影的缺失/未知/畸形/不可变输入与 warnings。不依赖实现方测试名称。
随后回归 UI typecheck、全量 vitest、build。只写系统临时目录。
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
        tail = "\n".join(output.splitlines()[-40:])
        raise VerificationError(f"{label} 退出码 {code} != 0\n{tail}")


def run_node_probe(stage: Path, name: str, code: str, marker: str) -> None:
    probe = stage / name
    probe.write_text(code, encoding="utf-8", newline="\n")
    code_rc, out = run_cmd(
        name, [NODE, "--experimental-strip-types", str(probe)], cwd=REPO, timeout=120
    )
    require_ok(name, code_rc, out)
    m = re.search(rf"{re.escape(marker)}_OK checks=(\d+)", out)
    check(m is not None, f"{name} 未输出成功标记 {marker}_OK")
    check(int(m.group(1)) >= 80, f"{name} 断言数过少：{m.group(1)}")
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


PROBE_93 = r"""
import { pathToFileURL } from "node:url";
const api = await import(pathToFileURL(__RUN_INDEX__).href);
const checks = [];
function fail(msg) { console.error("FAIL: " + msg); process.exitCode = 1; throw new Error(msg); }
function check(cond, msg) { if (!cond) fail(msg); checks.push(msg); }
function eq(actual, expected, msg) { if (!Object.is(actual, expected)) fail(`${msg}: got=${String(actual)} expected=${String(expected)}`); checks.push(msg); }
function jsonEq(actual, expected, msg) { if (JSON.stringify(actual) !== JSON.stringify(expected)) fail(`${msg}: got=${JSON.stringify(actual)} expected=${JSON.stringify(expected)}`); checks.push(msg); }
function deepFreeze(v) {
  if (v && typeof v === "object" && !Object.isFrozen(v)) {
    Object.freeze(v);
    for (const k of Reflect.ownKeys(v)) deepFreeze(v[k]);
  }
  return v;
}
function warningsArray(view, label) {
  check(Array.isArray(view.warnings), `${label}.warnings 必须是数组`);
  check(view.warnings.every((w) => typeof w === "string"), `${label}.warnings 只能包含字符串`);
  return view.warnings;
}
function warningsMention(view, needles, label) {
  const text = warningsArray(view, label).join(" | ").toLowerCase();
  check(needles.some((n) => text.includes(n.toLowerCase())), `${label}: warnings 应提及 ${needles.join("/")}，实际=${JSON.stringify(view.warnings)}`);
}

// ===================== A. 枚举常量与三态 =====================
const ENUMS = {
  runStatus: ["running", "paused", "needs_human", "completed", "failed"],
  taskStatus: ["TODO", "READY", "RUNNING", "BLOCKED", "DONE", "FAILED", "NEEDS_HUMAN"],
  ticketStatus: ["QUEUED", "RUNNING", "DONE", "FAILED", "FAILED_DRIFT", "INTERRUPTED", "NEEDS_HUMAN"],
  docStatus: ["draft", "approved", "frozen"],
  evaluationStatus: ["pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"],
  decisionOutcome: ["pass", "revise", "needs_human"],
  humanDecision: ["accept", "request_revision", "terminate", "retry_evaluation"],
  acceptanceKind: ["auto", "human", "human_waiver"],
  role: ["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"],
  nodeType: ["start", "end", "verify", "execute", "discussion", "evaluation", "gate", "review", "decision", "rework", "merge", "human"],
};
const CONST = {
  runStatus: "RUN_STATUS_VALUES", taskStatus: "TASK_STATUS_VALUES", ticketStatus: "TICKET_STATUS_VALUES",
  docStatus: "DOC_STATUS_VALUES", evaluationStatus: "EVALUATION_STATUS_VALUES", decisionOutcome: "DECISION_OUTCOME_VALUES",
  humanDecision: "HUMAN_DECISION_VALUES", acceptanceKind: "ACCEPTANCE_KIND_VALUES", role: "ROLE_VALUES", nodeType: "NODE_TYPE_VALUES",
};
const KINDS = ["runStatus", "taskStatus", "ticketStatus", "docStatus", "evaluationStatus", "decisionOutcome", "humanDecision", "acceptanceKind"];
const { readEnum, projectState, projectGraph, projectLayout, projectAcceptance } = api;
for (const fn of [readEnum, projectState, projectGraph, projectLayout, projectAcceptance]) check(typeof fn === "function", "barrel 缺少投影/枚举函数");
for (const [key, constName] of Object.entries(CONST)) {
  const arr = api[constName];
  check(Array.isArray(arr), `${constName} 必须导出为数组`);
  jsonEq(arr, ENUMS[key], `${constName} 必须精确且顺序固定`);
}
for (const kind of KINDS) {
  const values = ENUMS[kind];
  for (const value of values) {
    const r = readEnum(kind, value);
    eq(r.state, "known", `${kind}:${value} known state`);
    eq(r.value, value, `${kind}:${value} value 原样`);
    eq(r.raw, value, `${kind}:${value} raw 原样`);
    check(typeof r.display === "string" && r.display.length > 0, `${kind}:${value} display 非空`);
    check(r.display !== "未识别" && r.display !== "—", `${kind}:${value} 已知显示不应是缺失/未识别占位`);
  }
  for (const missing of [null, undefined]) {
    const r = readEnum(kind, missing);
    eq(r.state, "missing", `${kind} 缺失 state`);
    eq(r.value, null, `${kind} 缺失 value=null`);
    eq(r.raw, null, `${kind} 缺失 raw=null`);
    eq(r.display, "—", `${kind} 缺失 display`);
  }
  for (const unknown of ["", "bogus", " running", "running ", "X_" + values[0], "中文", "__proto__", "toString", values[0] + " " + values[0]]) {
    const r = readEnum(kind, unknown);
    eq(r.state, "unrecognized", `${kind}:${JSON.stringify(unknown)} 未知 state`);
    eq(r.value, null, `${kind}:${JSON.stringify(unknown)} 未知 value=null`);
    eq(r.raw, unknown, `${kind}:${JSON.stringify(unknown)} 未知保留 raw`);
    eq(r.display, "未识别", `${kind}:${JSON.stringify(unknown)} 未知 display`);
  }
  for (const raw of [0, 42, false, true, [], {}, ["running"], new String(values[0]), Symbol("x"), 5n]) {
    const r = readEnum(kind, raw);
    eq(r.state, "unrecognized", `${kind} 非字符串必须 unrecognized`);
    eq(r.value, null, `${kind} 非字符串 value=null`);
    eq(r.raw, String(raw), `${kind} 非字符串 raw=String(raw)`);
    eq(r.display, "未识别", `${kind} 非字符串 display`);
  }
}
// 文档状态独立三态（不得把未知映射成 draft）
for (const v of ["draft", "approved", "frozen"]) eq(readEnum("docStatus", v).state, "known", `docStatus ${v}`);
for (const v of ["DRAFT", "unknown", ""]) {
  const r = readEnum("docStatus", v);
  eq(r.state, "unrecognized", `docStatus ${JSON.stringify(v)} unrecognized`);
  eq(r.raw, v, "docStatus 未知保留原文");
  eq(r.display, "未识别", "docStatus 未知 display");
}
jsonEq(readEnum("docStatus", null), { state: "missing", value: null, raw: null, display: "—" }, "docStatus 缺失三态");

// ===================== B. StateView =====================
const stateRaw = deepFreeze({
  run_id: "run-A", seq: 17, status: "paused", future_root: { keep: true },
  tasks: [
    { id: "T1", status: "TODO", hot: true },
    null, [], 5, "x",
    { id: 9, status: "DONE", extra: "e" },
    { id: "T3" },
  ],
  tickets: [
    { id: "ticket-1", task_id: "T1", attempt_no: 2, node_id: "N_x", role: "coder", executor: "direct", status: "RUNNING", extra: { a: 1 } },
    { id: 7, status: "BOGUS", attempt_no: "a2" },
    17, null,
    { id: "t2", attempt_no: true, status: "DONE" },
  ],
  running: [{ x: 1 }, "r"], queue: [1, { q: 2 }], quarantine: [{ z: 3 }],
  evaluation: {
    status: "waiting_human", cycle_id: "ecycle-0001", current_evaluation_id: "eval-0001",
    current_proposal_revision_id: "proposal-0001-r2", current_proposal_hash: "sha256:abc",
    last_decision_id: "evaldec-0002", current_acceptance_id: "acceptance-0001",
    current_round: 2, revisions_used: 1, max_revisions: 3,
    waiting_human: { id: "hd-1" }, human_decision_ids: ["hd-0001", 3, "hd-0002"],
    budget_adjustments: [{ delta: 1 }, 7], extra_eval: "x",
  },
});
const stateBefore = JSON.stringify(stateRaw);
const sv = projectState(stateRaw);
eq(sv.raw, stateRaw, "StateView.raw 保留原引用");
eq(sv.seq, 17, "StateView.seq");
eq(sv.runId, "run-A", "StateView.runId");
eq(sv.status.state, "known", "StateView.status known");
eq(sv.status.value, "paused", "StateView.status value");
check(!("future_root" in sv), "StateView 不得提升未知根字段");
check(!("hot" in (sv.tasks[0] || {})), "StateTaskView 不得提升未知字段");
check(Array.isArray(sv.tasks), "StateView.tasks 数组");
eq(sv.tasks.length, 3, "StateView.tasks 只保留 plain object 项");
jsonEq(sv.tasks.map((t) => t.index), [0, 5, 6], "StateTaskView.index 保留原数组下标");
eq(sv.tasks[0].id, "T1", "StateTaskView.id");
eq(sv.tasks[0].status.state, "known", "StateTaskView.status known");
eq(sv.tasks[0].status.value, "TODO", "StateTaskView.status.value");
eq(sv.tasks[0].raw, stateRaw.tasks[0], "StateTaskView.raw 原引用");
eq(sv.tasks[1].id, null, "StateTaskView 非法 id -> null");
eq(sv.tasks[1].status.value, "DONE", "StateTaskView 第二项 status");
eq(sv.tasks[2].status.state, "missing", "缺 task status -> missing");
check(Object.keys(sv.tasks[0]).sort().join(",") === "id,index,raw,status", "StateTaskView 形状只含契约字段");
check(Array.isArray(sv.tickets), "StateView.tickets 数组");
eq(sv.tickets.length, 3, "StateView.tickets 只保留 plain object 项");
jsonEq(sv.tickets.map((t) => t.index), [0, 1, 4], "StateTicketView.index 保留原下标");
const tk = sv.tickets[0];
eq(tk.id, "ticket-1", "ticket.id");
eq(tk.taskId, "T1", "ticket.taskId");
eq(tk.attemptNo, 2, "ticket.attemptNo number 原样");
eq(tk.nodeId, "N_x", "ticket.nodeId");
eq(tk.role, "coder", "ticket.role");
eq(tk.executor, "direct", "ticket.executor");
eq(tk.status.state, "known", "ticket.status known");
eq(tk.status.value, "RUNNING", "ticket.status.value");
eq(tk.raw, stateRaw.tickets[0], "ticket.raw 原引用");
eq(sv.tickets[1].id, null, "ticket 非法 id -> null");
eq(sv.tickets[1].taskId, null, "ticket 缺 taskId -> null");
eq(sv.tickets[1].attemptNo, "a2", "ticket.attemptNo string 原样");
eq(sv.tickets[1].status.state, "unrecognized", "未知 ticket status unrecognized");
eq(sv.tickets[1].status.raw, "BOGUS", "未知 ticket status 保留原文");
check("raw:ticket-status" && sv.tickets[1].status.value === null, "未知 ticket status 不映射近似值");
eq(sv.tickets[2].attemptNo, null, "ticket 非法 attemptNo -> null");
jsonEq(sv.running, [{ x: 1 }, "r"], "StateView.running 浅拷贝保留内容");
jsonEq(sv.queue, [1, { q: 2 }], "StateView.queue");
jsonEq(sv.quarantine, [{ z: 3 }], "StateView.quarantine");
check(sv.running !== stateRaw.running && sv.queue !== stateRaw.queue && sv.quarantine !== stateRaw.quarantine, "running/queue/quarantine 必须为数组拷贝");
check(sv.tasks !== stateRaw.tasks && sv.tickets !== stateRaw.tickets, "tasks/tickets 必须为新数组");
warningsMention(sv, ["BOGUS", "ticket"], "未知 ticket status 应入 warnings");
const ev = sv.evaluation;
check(ev !== null && typeof ev === "object", "StateView.evaluation 保留对象");
eq(ev.raw, stateRaw.evaluation, "evaluation.raw 原引用");
eq(ev.status.state, "known", "evaluation.status known");
eq(ev.status.value, "waiting_human", "evaluation.status.value");
eq(ev.cycleId, "ecycle-0001", "evaluation.cycleId");
eq(ev.currentEvaluationId, "eval-0001", "evaluation.currentEvaluationId");
eq(ev.currentProposalRevisionId, "proposal-0001-r2", "evaluation.currentProposalRevisionId");
eq(ev.currentProposalHash, "sha256:abc", "evaluation.currentProposalHash");
eq(ev.lastDecisionId, "evaldec-0002", "evaluation.lastDecisionId");
eq(ev.currentAcceptanceId, "acceptance-0001", "evaluation.currentAcceptanceId");
eq(ev.currentRound, 2, "evaluation.currentRound");
eq(ev.revisionsUsed, 1, "evaluation.revisionsUsed");
eq(ev.maxRevisions, 3, "evaluation.maxRevisions");
eq(ev.waitingHuman, stateRaw.evaluation.waiting_human, "evaluation.waitingHuman 原样");
jsonEq(ev.humanDecisionIds, ["hd-0001", "hd-0002"], "evaluation.humanDecisionIds 仅字符串");
jsonEq(ev.budgetAdjustments, [{ delta: 1 }, 7], "evaluation.budgetAdjustments 原样数组");
check(!("extra_eval" in ev), "evaluation 视图不得提升未知字段");
eq(stateBefore, JSON.stringify(stateRaw), "projectState 不得改输入");

// state.seq 仅非负安全整数
for (const [seq, expected] of [
  [0, 0], [1, 1], [Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER],
  [-1, null], [1.5, null], [Infinity, null], [-Infinity, null], [NaN, null], ["17", null], [null, null], [undefined, null],
  [Number.MAX_SAFE_INTEGER + 1, null], [true, null], [{}, null],
]) {
  const r = projectState({ seq, status: "running" });
  eq(r.seq, expected, `StateView.seq 边界 ${String(seq)}`);
}
// runId / tasks / tickets / evaluation 缺省与非法
eq(projectState({ status: "running", run_id: 17 }).runId, null, "StateView.runId 非字符串 -> null");
eq(projectState({ status: "running", run_id: "" }).runId, null, "StateView.runId 空串 -> null");
const missingCollections = projectState({ status: "running" });
jsonEq(missingCollections.tasks, [], "缺 tasks -> []");
jsonEq(missingCollections.tickets, [], "缺 tickets -> []");
jsonEq(missingCollections.running, [], "缺 running -> []");
jsonEq(missingCollections.queue, [], "缺 queue -> []");
jsonEq(missingCollections.quarantine, [], "缺 quarantine -> []");
eq(missingCollections.evaluation, null, "缺 evaluation -> null");
const badCollections = projectState({ status: "running", tasks: {}, tickets: "x", running: 3, queue: {}, quarantine: null, evaluation: [] });
jsonEq(badCollections.tasks, [], "非数组 tasks -> []");
jsonEq(badCollections.tickets, [], "非数组 tickets -> []");
jsonEq(badCollections.running, [], "非数组 running -> []");
jsonEq(badCollections.queue, [], "非数组 queue -> []");
jsonEq(badCollections.quarantine, [], "非数组 quarantine -> []");
eq(badCollections.evaluation, null, "非对象 evaluation -> null");
check(warningsArray(badCollections, "badCollections").length > 0, "非法集合/evaluation 应有 warnings");
const evMissingFields = projectState({ status: "running", evaluation: { status: "pending", current_round: Infinity, revisions_used: "1", max_revisions: NaN, human_decision_ids: "hd", budget_adjustments: {} } });
eq(evMissingFields.evaluation.status.value, "pending", "evaluation.status pending");
eq(evMissingFields.evaluation.currentRound, null, "currentRound 非有限 number -> null");
eq(evMissingFields.evaluation.revisionsUsed, null, "revisionsUsed 非 number -> null");
eq(evMissingFields.evaluation.maxRevisions, null, "maxRevisions NaN -> null");
jsonEq(evMissingFields.evaluation.humanDecisionIds, [], "human_decision_ids 非数组 -> []");
jsonEq(evMissingFields.evaluation.budgetAdjustments, [], "budget_adjustments 非数组 -> []");
const evNoStatus = projectState({ evaluation: { cycle_id: "c" } });
eq(evNoStatus.status.state, "missing", "缺 state.status -> missing");
eq(evNoStatus.evaluation.status.state, "missing", "缺 evaluation.status -> missing");
const unknownRootStatus = projectState({ status: "teleported", seq: 3, run_id: "r" });
eq(unknownRootStatus.status.state, "unrecognized", "未知 state.status -> unrecognized");
eq(unknownRootStatus.status.value, null, "未知 state.status value null");
eq(unknownRootStatus.status.raw, "teleported", "未知 state.status raw 原文");
warningsMention(unknownRootStatus, ["status", "状态", "teleported"], "未知 state.status 必须 warnings 提及");
eq(unknownRootStatus.seq, 3, "未知 status 不影响其它真源字段");
// 非对象 state 安全 + raw 原样 + 空默认
for (const raw of [null, undefined, [], "x", 42, true, new Date(0), () => 1]) {
  const before = raw instanceof Date ? raw.getTime() : raw;
  const r = projectState(raw);
  eq(r.raw, raw, `非对象 state raw 原样 ${String(raw)}`);
  eq(r.seq, null, "非对象 state seq null");
  eq(r.runId, null, "非对象 state runId null");
  eq(r.status.state, "missing", "非对象 state status missing");
  jsonEq(r.tasks, [], "非对象 state tasks []");
  jsonEq(r.tickets, [], "非对象 state tickets []");
  jsonEq(r.running, [], "非对象 state running []");
  jsonEq(r.queue, [], "非对象 state queue []");
  jsonEq(r.quarantine, [], "非对象 state quarantine []");
  eq(r.evaluation, null, "非对象 state evaluation null");
  check(warningsArray(r, "nonobject state").length > 0, "非对象 state 必须有 warnings");
  if (raw instanceof Date) eq(raw.getTime(), before, "projectState 不得改输入 Date");
}

// ===================== C. GraphView =====================
const graphRaw = deepFreeze({
  workflow: {
    nodes: [
      { id: "N_exec", type: "execute", label: "执行节点", role: "coder", ticket_kind: "implementation", foo: 1 },
      { id: "N_gate", type: "gate", label: "", role: "hacker", ticket_kind: 7, extra: "x" },
      { id: "N_unknown", type: "quantum", label: "", role: "tester", ticket_kind: "review" },
      { id: "N_missing_type", role: "evaluator" },
      null, "x", [], 7,
    ],
    edges: [
      { from: "N_exec", to: "N_gate", condition: "pass", z: 1 },
      { from: "N_gate", to: "N_unknown", z: 2 },
      { from: "N_gate", to: "N_exec", condition: 7, z: 3 },
      null, 5,
    ],
    playbooks: { p1: { file: "x.md" }, n: 2 },
  },
  tasks: [
    { id: "T1", title: "Task One", phase: "build", kind: "code", deps: ["T0", 2, null, "T0b"], allowed_files: ["a.ts", 5, { x: 1 }], anchors: ["a1", "a2", 3], extra: "x" },
    { id: "T2", title: null, phase: 7, deps: "not-array", allowed_files: null },
    null, 5, [],
  ],
  template_frozen_at: "2026-01-01T00:00:00Z",
  task_graph_sealed_at: "2026-01-02T00:00:00Z",
  secret_root: "keep-in-raw",
});
const graphBefore = JSON.stringify(graphRaw);
const gv = projectGraph(graphRaw);
eq(gv.raw, graphRaw, "GraphView.raw 保留原引用");
check(Array.isArray(gv.nodes) && gv.nodes.length === 4, "GraphView.nodes 只保留 4 个对象节点");
check(Array.isArray(gv.edges) && gv.edges.length === 3, "GraphView.edges 只保留 3 个对象边");
check(Array.isArray(gv.tasks) && gv.tasks.length === 2, "GraphView.tasks 只保留 2 个对象任务");
const n0 = gv.nodes[0];
eq(n0.id, "N_exec", "node.id");
eq(n0.type, "execute", "node.type known");
eq(n0.typeRaw, "execute", "node.typeRaw known");
eq(n0.typeRecognized, true, "node.typeRecognized known=true");
eq(n0.label, "执行节点", "node.label 显式合法");
eq(n0.role, "coder", "node.role 合法角色");
eq(n0.ticketKind, "implementation", "node.ticketKind");
eq(n0.raw, graphRaw.workflow.nodes[0], "node.raw 原引用");
check(!("foo" in n0) && !("ticket_kind" in n0), "node 不得提升未知/原始蛇形字段");
const n1 = gv.nodes[1];
eq(n1.id, "N_gate", "节点2 id");
eq(n1.type, "gate", "节点2 type");
eq(n1.label, "gate", "空 label 已知 type 回退到 type");
eq(n1.role, null, "非八角色 -> null");
eq(n1.ticketKind, null, "非法 ticket_kind -> null");
eq(n1.raw, graphRaw.workflow.nodes[1], "节点2 raw 原引用");
const n2 = gv.nodes[2];
eq(n2.id, "N_unknown", "节点3 id");
eq(n2.type, "unknown", "未知 type 强制 unknown");
eq(n2.typeRaw, "quantum", "未知 type 保留 typeRaw");
eq(n2.typeRecognized, false, "未知 type typeRecognized=false");
eq(n2.label, "N_unknown", "未知 type 空 label 回退 id");
eq(n2.role, "tester", "节点3 合法 role 保留");
eq(n2.ticketKind, "review", "节点3 ticketKind");
const n3 = gv.nodes[3];
eq(n3.id, "N_missing_type", "节点4 id");
eq(n3.type, "unknown", "缺 type 强制 unknown");
eq(n3.typeRaw, null, "缺 type typeRaw=null");
eq(n3.typeRecognized, false, "缺 type typeRecognized=false");
eq(n3.label, "N_missing_type", "缺 type label 回退 id");
eq(n3.role, "evaluator", "节点4 role");
eq(n3.ticketKind, null, "缺 ticketKind -> null");
check(!("secret_root" in gv), "GraphView 不得提升未知根字段");
const e0 = gv.edges[0];
eq(e0.from, "N_exec", "edge.from");
eq(e0.to, "N_gate", "edge.to");
eq(e0.condition, "pass", "edge.condition 字符串保留");
eq(e0.raw, graphRaw.workflow.edges[0], "edge.raw 原引用");
eq(gv.edges[1].condition, null, "缺 edge.condition -> null");
eq(gv.edges[2].condition, null, "非法 edge.condition -> null");
check(!("z" in e0), "edge 不得提升未知字段");
jsonEq(gv.edges.map((e) => e.from + ">" + e.to), ["N_exec>N_gate", "N_gate>N_unknown", "N_gate>N_exec"], "edges 保持文件顺序不排序");
const t0 = gv.tasks[0];
eq(t0.id, "T1", "task.id");
eq(t0.title, "Task One", "task.title");
eq(t0.phase, "build", "task.phase");
eq(t0.kind, "code", "task.kind");
jsonEq(t0.deps, ["T0", "T0b"], "task.deps 仅字符串");
jsonEq(t0.allowedFiles, ["a.ts"], "task.allowedFiles 仅字符串");
jsonEq(t0.anchors, ["a1", "a2"], "task.anchors 仅字符串");
eq(t0.raw, graphRaw.tasks[0], "task.raw 原引用");
check(!("extra" in t0) && !("allowed_files" in t0), "task 不得提升未知/原始蛇形字段");
const t1 = gv.tasks[1];
eq(t1.id, "T2", "task2.id");
eq(t1.title, null, "task2.title null");
eq(t1.phase, null, "task2.phase 非字符串 null");
eq(t1.kind, null, "task2.kind 缺失 null");
jsonEq(t1.deps, [], "task2.deps 非数组 -> []");
jsonEq(t1.allowedFiles, [], "task2.allowedFiles 非数组 -> []");
jsonEq(t1.anchors, [], "task2.anchors 缺失 -> []");
check(gv.playbooks !== null && typeof gv.playbooks === "object", "GraphView.playbooks 对象");
jsonEq(gv.playbooks, { p1: { file: "x.md" }, n: 2 }, "GraphView.playbooks 原样记录");
eq(gv.templateFrozenAt, "2026-01-01T00:00:00Z", "GraphView.templateFrozenAt");
eq(gv.taskGraphSealedAt, "2026-01-02T00:00:00Z", "GraphView.taskGraphSealedAt");
check(warningsArray(gv, "gv").length > 0, "跳过非法 nodes/edges/tasks 应有 warnings");
eq(graphBefore, JSON.stringify(graphRaw), "projectGraph 不得改输入");

for (const raw of [null, undefined, [], "x", 42, true, new Date(0), () => 1]) {
  const r = projectGraph(raw);
  eq(r.raw, raw, `非对象 graph raw 原样 ${String(raw)}`);
  jsonEq(r.nodes, [], "非对象 graph nodes []");
  jsonEq(r.edges, [], "非对象 graph edges []");
  jsonEq(r.tasks, [], "非对象 graph tasks []");
  eq(r.playbooks, null, "非对象 graph playbooks null");
  eq(r.templateFrozenAt, null, "非对象 graph templateFrozenAt null");
  eq(r.taskGraphSealedAt, null, "非对象 graph taskGraphSealedAt null");
  check(warningsArray(r, "nonobject graph").length > 0, "非对象 graph 必须有 warnings");
}
for (const raw of [{}, { workflow: "bad", tasks: {} }, { workflow: { nodes: [], edges: [], playbooks: [] }, tasks: 7, template_frozen_at: 123, task_graph_sealed_at: false }]) {
  const before = JSON.stringify(raw);
  const r = projectGraph(raw);
  eq(r.raw, raw, "缺 sections raw 原样");
  check(Array.isArray(r.nodes) && Array.isArray(r.edges) && Array.isArray(r.tasks), "缺 sections 数组安全");
  check(warningsArray(r, "missing graph sections").length > 0, "缺/坏 sections 应有 warnings");
  eq(r.templateFrozenAt, null, "非字符串 templateFrozenAt -> null");
  eq(r.taskGraphSealedAt, null, "非字符串 taskGraphSealedAt -> null");
  eq(before, JSON.stringify(raw), "projectGraph 不改输入 sections");
}
const gNoPlaybooks = projectGraph({ workflow: { nodes: [], edges: [] }, tasks: [] });
eq(gNoPlaybooks.playbooks, null, "缺 playbooks -> null");
eq(gNoPlaybooks.templateFrozenAt, null, "缺 template_frozen_at -> null");
eq(gNoPlaybooks.taskGraphSealedAt, null, "缺 task_graph_sealed_at -> null");

// ===================== D. LayoutView =====================
const layoutRaw = deepFreeze({ viewport: { x: 1.5, y: -2, zoom: 1 }, nodes: { N_a: { x: 10, y: 20 }, N_b: { x: -3.5, y: 0 } } });
const layoutBefore = JSON.stringify(layoutRaw);
const lv = projectLayout(layoutRaw);
eq(lv.valid, true, "合法 layout valid");
jsonEq(lv.viewport, { x: 1.5, y: -2, zoom: 1 }, "layout viewport");
jsonEq(lv.nodes, { N_a: { x: 10, y: 20 }, N_b: { x: -3.5, y: 0 } }, "layout nodes");
jsonEq(lv.ignoredNodeIds, [], "无 graph 过滤时 ignored []");
warningsArray(lv, "layout");
eq(layoutBefore, JSON.stringify(layoutRaw), "projectLayout 不改输入");
const lvNoViewport = projectLayout({ nodes: { N_a: { x: 0, y: 0 } } });
eq(lvNoViewport.valid, true, "缺 viewport 合法");
eq(lvNoViewport.viewport, null, "缺 viewport -> null");
jsonEq(lvNoViewport.nodes, { N_a: { x: 0, y: 0 } }, "缺 viewport 保留 nodes");
for (const zoom of [0.1, 4, 0.5, 2.25]) {
  const r = projectLayout({ viewport: { x: 0, y: 0, zoom }, nodes: {} });
  eq(r.valid, true, `zoom 边界 ${zoom} 合法`);
  eq(r.viewport.zoom, zoom, `zoom ${zoom} 原样`);
}
eq(projectLayout({ nodes: {} }).valid, true, "空 nodes + 缺 viewport 合法");
eq(projectLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: {} }).valid, true, "空 nodes + 合法 viewport 合法");

function expectInvalidLayout(raw, label) {
  const before = raw && typeof raw === "object" ? JSON.stringify(raw) : null;
  const r = projectLayout(raw);
  eq(r.valid, false, `${label}: valid=false`);
  eq(r.viewport, null, `${label}: viewport=null`);
  jsonEq(r.nodes, {}, `${label}: nodes={}`);
  check(Array.isArray(r.ignoredNodeIds), `${label}: ignoredNodeIds 数组`);
  check(warningsArray(r, label).length > 0, `${label}: warnings 非空`);
  if (before !== null) eq(JSON.stringify(raw), before, `${label}: 不改输入`);
}
for (const raw of [null, undefined, [], "x", 42, true, new Date(0)]) expectInvalidLayout(raw, "非对象 layout");
expectInvalidLayout({}, "缺 nodes");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 } }, "缺 nodes 仅 viewport");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: null }, "nodes null");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: [] }, "nodes 数组");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: "x" }, "nodes 字符串");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: {}, edges: [] }, "未知顶层键 edges");
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: {}, extra: true }, "未知顶层键 extra");
expectInvalidLayout(JSON.parse('{"viewport":{"x":0,"y":0,"zoom":1},"nodes":{},"__proto__":{"a":1}}'), "未知顶层键 __proto__");
for (const [badViewport, label] of [
  [null, "viewport null"], [[], "viewport 数组"], [{}, "viewport 缺字段"],
  [{ x: 0, y: 0 }, "viewport 缺 zoom"], [{ x: 0, y: 0, zoom: 0.099999 }, "zoom 下越界"],
  [{ x: 0, y: 0, zoom: 4.000001 }, "zoom 上越界"], [{ x: 0, y: 0, zoom: NaN }, "zoom NaN"],
  [{ x: 0, y: 0, zoom: Infinity }, "zoom Infinity"], [{ x: 0, y: 0, zoom: "1" }, "zoom 字符串"],
  [{ x: NaN, y: 0, zoom: 1 }, "viewport x NaN"], [{ x: 0, y: Infinity, zoom: 1 }, "viewport y Infinity"],
  [{ x: "0", y: 0, zoom: 1 }, "viewport x 字符串"], [{ x: 0, y: null, zoom: 1 }, "viewport y null"],
]) expectInvalidLayout({ viewport: badViewport, nodes: {} }, label);
for (const [badNode, label] of [
  [{ x: 1 }, "node 缺 y"], [{ x: 1, y: "2" }, "node y 字符串"], [{ x: NaN, y: 0 }, "node x NaN"],
  [{ x: 0, y: Infinity }, "node y Infinity"], [null, "node null"], [[], "node 数组"], [5, "node 数字"], ["x", "node 字符串"],
]) expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: { N_bad: badNode } }, label);
expectInvalidLayout({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: { N_ok: { x: 1, y: 2 }, N_bad: { x: "bad", y: 2 } } }, "任一节点非法整体无效");

const filterRaw = deepFreeze({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: { N_a: { x: 1, y: 2 }, N_ghost: { x: 3, y: 4 }, N_b: { x: 5, y: 6 }, N_future: { x: 7, y: 8 } } });
const filterSnapshot = JSON.stringify(filterRaw);
const lvFilter = projectLayout(filterRaw, ["N_b", "N_a"]);
eq(lvFilter.valid, true, "graphNodeIds 过滤仍 valid");
jsonEq(lvFilter.nodes, { N_a: { x: 1, y: 2 }, N_b: { x: 5, y: 6 } }, "只保留 graph 已知节点");
eq(lvFilter.ignoredNodeIds.length, 2, "未知节点计入 ignored");
check(lvFilter.ignoredNodeIds.includes("N_ghost") && lvFilter.ignoredNodeIds.includes("N_future"), "ignored 为 N_ghost/N_future");
const lvEmptyGraph = projectLayout(filterRaw, []);
eq(lvEmptyGraph.valid, true, "graphNodeIds=[] 仍 valid");
jsonEq(lvEmptyGraph.nodes, {}, "graphNodeIds=[] 过滤所有节点");
eq(lvEmptyGraph.ignoredNodeIds.length, 4, "graphNodeIds=[] ignored 四个");
const lvNullGraph = projectLayout(filterRaw, null);
jsonEq(lvNullGraph.nodes, filterRaw.nodes, "graphNodeIds=null 不过滤");
eq(lvNullGraph.ignoredNodeIds.length, 0, "graphNodeIds=null ignored 空");
jsonEq(projectLayout(filterRaw).nodes, filterRaw.nodes, "graphNodeIds 省略不过滤");
eq(JSON.stringify(filterRaw), filterSnapshot, "graphNodeIds 过滤不改输入");
// 合法边界：任何非法坐标都整体失效（即使节点 ID 不在传入 graphNodeIds 中）
const ghostBadRaw = deepFreeze({ nodes: { N_a: { x: 1, y: 2 }, N_ghost: { x: "bad", y: null } } });
expectInvalidLayout(ghostBadRaw, "未知 graph 节点的坏坐标仍属非法坐标，整体失效");

// ===================== E. AcceptanceView =====================
const autoRaw = deepFreeze({
  acceptance_id: "acceptance-0001", acceptance_kind: "auto", evaluation_id: "eval-0001",
  decision_id: "evaldec-0001", human_decision_id: null,
  proposal_revision_id: "proposal-0001-r1", proposal_hash: "sha256:abc",
  proposal_path: "targets/proposal-0001-r1.md",
  waived_blocking_findings: [], conditions: [], advisory_findings: [{ finding_id: "F9", seat: "delivery", claim: "advisory" }],
  accepted_at: "2026-08-01T00:00:00Z", goal_ref: { goal_id: "goal-0001" }, extra_acceptance: "not-promoted",
});
const autoBefore = JSON.stringify(autoRaw);
const av = projectAcceptance(autoRaw);
eq(av.valid, true, "auto acceptance valid");
eq(av.raw, autoRaw, "AcceptanceView.raw 原引用");
eq(av.acceptanceId, "acceptance-0001", "acceptance.acceptanceId");
eq(av.acceptanceKind.state, "known", "acceptance.acceptanceKind known");
eq(av.acceptanceKind.value, "auto", "acceptance.acceptanceKind auto");
eq(av.evaluationId, "eval-0001", "acceptance.evaluationId");
eq(av.decisionId, "evaldec-0001", "acceptance.decisionId");
eq(av.humanDecisionId, null, "acceptance.humanDecisionId null");
eq(av.proposalRevisionId, "proposal-0001-r1", "acceptance.proposalRevisionId");
eq(av.proposalHash, "sha256:abc", "acceptance.proposalHash");
eq(av.proposalPath, "targets/proposal-0001-r1.md", "acceptance.proposalPath");
eq(av.acceptedAt, "2026-08-01T00:00:00Z", "acceptance.acceptedAt");
jsonEq(av.waivedBlockingFindings, [], "auto waived []");
jsonEq(av.conditions, [], "auto conditions []");
jsonEq(av.advisoryFindings, autoRaw.advisory_findings, "auto advisoryFindings 保留");
warningsArray(av, "auto acceptance");
check(!("goal_ref" in av) && !("extra_acceptance" in av), "AcceptanceView 不提升未知/未列字段");
eq(autoBefore, JSON.stringify(autoRaw), "projectAcceptance 不改输入");

function variant(base, patch) { return deepFreeze({ ...JSON.parse(JSON.stringify(base)), ...patch }); }
const condition = { kind: "condition", text: "must do X" };
const waiver = { finding_id: "eval-0001/feasibility/F01", seat: "feasibility", claim: "c", risk: "r", reason: "why", conditions: [] };
const humanRaw = variant(autoRaw, { acceptance_kind: "human", human_decision_id: "hd-0001", waived_blocking_findings: [], conditions: [condition], advisory_findings: [] });
const hv = projectAcceptance(humanRaw);
eq(hv.valid, true, "human acceptance valid");
eq(hv.acceptanceKind.value, "human", "human kind");
eq(hv.humanDecisionId, "hd-0001", "human humanDecisionId");
jsonEq(hv.waivedBlockingFindings, [], "human waived 空");
jsonEq(hv.conditions, [condition], "human conditions 保留");
jsonEq(hv.advisoryFindings, [], "human advisory 保留");
const waivedRaw = variant(autoRaw, { acceptance_kind: "human_waiver", human_decision_id: "hd-0002", waived_blocking_findings: [waiver], conditions: [condition], advisory_findings: [autoRaw.advisory_findings[0]] });
const wv = projectAcceptance(waivedRaw);
eq(wv.valid, true, "human_waiver acceptance valid");
eq(wv.acceptanceKind.value, "human_waiver", "human_waiver kind");
eq(wv.humanDecisionId, "hd-0002", "human_waiver humanDecisionId");
jsonEq(wv.waivedBlockingFindings, [waiver], "human_waiver waived 保留");
jsonEq(wv.conditions, [condition], "human_waiver conditions 保留");
jsonEq(wv.advisoryFindings, [autoRaw.advisory_findings[0]], "human_waiver advisory 保留");

function expectInvalidAcceptance(raw, label, { warnings = true } = {}) {
  const before = raw && typeof raw === "object" ? JSON.stringify(raw) : null;
  let r;
  try { r = projectAcceptance(raw); } catch (e) { fail(`${label}: projectAcceptance 抛异常 ${String(e)}`); }
  eq(r.valid, false, `${label}: valid=false`);
  check(Array.isArray(r.warnings) && r.warnings.every((w) => typeof w === "string"), `${label}: warnings 数组字符串`);
  if (warnings) check(r.warnings.length > 0, `${label}: 无效 acceptance 应有 warnings`);
  if (raw !== undefined) eq(r.raw, raw, `${label}: raw 原样`);
  if (before !== null) eq(JSON.stringify(raw), before, `${label}: 不改输入`);
  return r;
}
for (const raw of [null, undefined, [], "x", 42, true, new Date(0), () => 1]) {
  const r = expectInvalidAcceptance(raw, "非对象 acceptance");
  eq(r.acceptanceId, null, "非对象 acceptanceId null");
  eq(r.evaluationId, null, "非对象 evaluationId null");
  eq(r.acceptanceKind.state, "missing", "非对象 acceptanceKind missing");
  jsonEq(r.waivedBlockingFindings, [], "非对象 waived []");
  jsonEq(r.conditions, [], "非对象 conditions []");
  jsonEq(r.advisoryFindings, [], "非对象 advisory []");
}
for (const badKind of [undefined, null, "", "bogus", "AUTO", 7]) {
  const raw = variant(autoRaw, { acceptance_kind: badKind });
  const r = expectInvalidAcceptance(raw, `acceptance_kind=${String(badKind)}`);
  eq(r.acceptanceKind.state, badKind === undefined || badKind === null ? "missing" : "unrecognized", `acceptance_kind=${String(badKind)} 三态`);
  if (typeof badKind === "string") eq(r.acceptanceKind.raw, badKind, "未知 acceptanceKind 保留 raw");
  eq(r.acceptanceId, "acceptance-0001", "坏 kind 仍保留已识别 acceptanceId");
}
const requiredFields = { acceptance_id: "acceptanceId", evaluation_id: "evaluationId", decision_id: "decisionId", proposal_revision_id: "proposalRevisionId", proposal_hash: "proposalHash" };
for (const [rawField, viewField] of Object.entries(requiredFields)) {
  for (const bad of [undefined, "", 42, null, {}]) {
    const raw = { ...JSON.parse(autoBefore), [rawField]: bad };
    const r = expectInvalidAcceptance(deepFreeze(raw), `${rawField}=${JSON.stringify(bad)}`);
    eq(r.raw, raw, `${rawField} 失败仍 raw 原样`);
    // 其余已知字符串字段仍要提取，不得因一处失败而清空
    for (const [otherRaw, otherView] of Object.entries(requiredFields)) {
      if (otherRaw !== rawField) eq(r[otherView], autoRaw[otherRaw], `${rawField} 坏时仍保留 ${otherView}`);
    }
    if (bad === undefined) eq(r[viewField], null, `${rawField} 缺失 -> ${viewField} null`);
    if (typeof bad !== "string" || bad.length === 0) eq(r[viewField], null, `${rawField} 非法 -> ${viewField} null`);
  }
}
for (const field of ["waived_blocking_findings", "conditions", "advisory_findings"]) {
  for (const bad of [undefined, null, "x", {}, 3, true]) {
    const raw = variant(autoRaw, { [field]: bad });
    expectInvalidAcceptance(raw, `${field}=${JSON.stringify(bad)}`);
  }
}
// auto 一致性：无人工、无豁免、无条件
for (const [patch, label] of [
  [{ human_decision_id: "hd-0001" }, "auto 带 human_decision_id"],
  [{ waived_blocking_findings: [waiver] }, "auto 带 waived"],
  [{ conditions: [condition] }, "auto 带 conditions"],
  [{ waived_blocking_findings: [waiver], conditions: [condition], human_decision_id: "hd-0001" }, "auto 全部违反"],
]) {
  const raw = variant(autoRaw, patch);
  const r = expectInvalidAcceptance(raw, label);
  eq(r.acceptanceId, "acceptance-0001", `${label}: 保留 acceptanceId`);
  eq(r.acceptanceKind.value, "auto", `${label}: 保留 kind`);
  jsonEq(r.waivedBlockingFindings, raw.waived_blocking_findings, `${label}: 保留已知 waived 数组`);
  jsonEq(r.conditions, raw.conditions, `${label}: 保留已知 conditions 数组`);
  eq(r.humanDecisionId, raw.human_decision_id, `${label}: 保留已知 humanDecisionId`);
}
// human 一致性
for (const badHd of [undefined, null, "", 42]) {
  const raw = variant(autoRaw, { acceptance_kind: "human", human_decision_id: badHd, waived_blocking_findings: [], conditions: [] });
  const r = expectInvalidAcceptance(raw, `human human_decision_id=${JSON.stringify(badHd)}`);
  eq(r.acceptanceKind.value, "human", "坏 human_decision_id 仍保留 kind");
  eq(r.acceptanceId, "acceptance-0001", "坏 human_decision_id 仍保留 acceptanceId");
}
const humanWaivedBad = variant(autoRaw, { acceptance_kind: "human", human_decision_id: "hd-0001", waived_blocking_findings: [waiver], conditions: [] });
const hwb = expectInvalidAcceptance(humanWaivedBad, "human 带 waived");
jsonEq(hwb.waivedBlockingFindings, [waiver], "human 非法 waived 仍保留原值");
// human_waiver 一致性
for (const [patch, label] of [
  [{ waived_blocking_findings: [] }, "human_waiver waived 空"],
  [{ waived_blocking_findings: [], human_decision_id: "hd-0002" }, "human_waiver waived 空2"],
]) {
  const raw = variant(autoRaw, { acceptance_kind: "human_waiver", human_decision_id: "hd-0002", conditions: [condition], ...patch });
  expectInvalidAcceptance(raw, label);
}
for (const badHd of [undefined, null, "", 42]) {
  const raw = variant(autoRaw, { acceptance_kind: "human_waiver", human_decision_id: badHd, waived_blocking_findings: [waiver], conditions: [condition] });
  const r = expectInvalidAcceptance(raw, `human_waiver human_decision_id=${JSON.stringify(badHd)}`);
  eq(r.acceptanceId, "acceptance-0001", "human_waiver 坏 hd 仍保留 acceptanceId");
  jsonEq(r.waivedBlockingFindings, [waiver], "human_waiver 坏 hd 仍保留 waived");
}
// 可选字段提取；accepted_at 可选性不做二义断言
const noPath = { ...JSON.parse(autoBefore) };
delete noPath.proposal_path;
const np = projectAcceptance(deepFreeze(noPath));
eq(np.valid, true, "proposal_path 非 valid 必需字段");
eq(np.proposalPath, null, "缺 proposal_path -> null");
eq(projectAcceptance(variant(autoRaw, { proposal_path: 99 })).proposalPath, null, "非字符串 proposal_path -> null");
const noAt = { ...JSON.parse(autoBefore) };
delete noAt.accepted_at;
const na = projectAcceptance(deepFreeze(noAt));
eq(na.acceptedAt, null, "缺 accepted_at -> acceptedAt null（是否 valid 由实现合理选择）");
eq(projectAcceptance(variant(autoRaw, { accepted_at: 99 })).acceptedAt, null, "非字符串 accepted_at -> null");
eq(projectAcceptance(variant(autoRaw, { accepted_at: "" })).acceptedAt, null, "空 accepted_at -> null");

console.log(`VERIFY_93_PROBE_OK checks=${checks.length}`);
"""


TYPE_93 = r"""
import {
  RUN_STATUS_VALUES, TASK_STATUS_VALUES, TICKET_STATUS_VALUES, DOC_STATUS_VALUES, EVALUATION_STATUS_VALUES,
  DECISION_OUTCOME_VALUES, HUMAN_DECISION_VALUES, ACCEPTANCE_KIND_VALUES, ROLE_VALUES, NODE_TYPE_VALUES,
  readEnum, projectState, projectGraph, projectLayout, projectAcceptance,
} from __RUN_INDEX__;
import type {
  EnumKind, EnumResult, StateView, StateTaskView, StateTicketView, StateEvaluationView,
  GraphView, GraphNodeView, GraphEdgeView, GraphTaskView, LayoutView, AcceptanceView,
} from __RUN_INDEX__;

const kinds: readonly EnumKind[] = ["runStatus", "taskStatus", "ticketStatus", "docStatus", "evaluationStatus", "decisionOutcome", "humanDecision", "acceptanceKind"];
declare const rawEnum: EnumResult;
if (rawEnum.state === "known") {
  const value: string = rawEnum.value;
  const raw: string = rawEnum.raw;
  const display: string = rawEnum.display;
  void [value, raw, display];
} else if (rawEnum.state === "unrecognized") {
  const value: null = rawEnum.value;
  const raw: string = rawEnum.raw;
  const display: string = rawEnum.display;
  void [value, raw, display];
} else {
  const state: "missing" = rawEnum.state;
  const value: null = rawEnum.value;
  const raw: null = rawEnum.raw;
  const display: string = rawEnum.display;
  void [state, value, raw, display];
}
const e1: EnumResult = readEnum("docStatus", "draft");
const e2: EnumResult = readEnum("runStatus", null);
const enumArrays: readonly (readonly string[])[] = [RUN_STATUS_VALUES, TASK_STATUS_VALUES, TICKET_STATUS_VALUES, DOC_STATUS_VALUES, EVALUATION_STATUS_VALUES, DECISION_OUTCOME_VALUES, HUMAN_DECISION_VALUES, ACCEPTANCE_KIND_VALUES, ROLE_VALUES, NODE_TYPE_VALUES];

declare const state: StateView;
const stateRaw: unknown = state.raw;
const stateSeq: number | null = state.seq;
const stateRunId: string | null = state.runId;
const stateStatus: EnumResult = state.status;
const stateTasks: readonly StateTaskView[] = state.tasks;
const stateTickets: readonly StateTicketView[] = state.tickets;
const stateRunning: readonly unknown[] = state.running;
const stateQueue: readonly unknown[] = state.queue;
const stateQuarantine: readonly unknown[] = state.quarantine;
const stateEvaluation: StateEvaluationView | null = state.evaluation;
const stateWarnings: readonly string[] = state.warnings;
declare const task: StateTaskView;
const taskIndex: number = task.index;
const taskId: string | null = task.id;
const taskStatus: EnumResult = task.status;
declare const ticket: StateTicketView;
const ticketIndex: number = ticket.index;
const ticketId: string | null = ticket.id;
const ticketTaskId: string | null = ticket.taskId;
const ticketAttempt: string | number | null = ticket.attemptNo;
const ticketNodeId: string | null = ticket.nodeId;
const ticketRole: string | null = ticket.role;
const ticketExecutor: string | null = ticket.executor;
const ticketStatus: EnumResult = ticket.status;
declare const evaluation: StateEvaluationView;
const evalCycle: string | null = evaluation.cycleId;
const evalCurrent: string | null = evaluation.currentEvaluationId;
const evalRevision: string | null = evaluation.currentProposalRevisionId;
const evalHash: string | null = evaluation.currentProposalHash;
const evalLastDecision: string | null = evaluation.lastDecisionId;
const evalAcceptance: string | null = evaluation.currentAcceptanceId;
const evalRound: number | null = evaluation.currentRound;
const evalRevisions: number | null = evaluation.revisionsUsed;
const evalMax: number | null = evaluation.maxRevisions;
const evalWaiting: unknown = evaluation.waitingHuman;
const evalHds: readonly string[] = evaluation.humanDecisionIds;
const evalBudget: readonly unknown[] = evaluation.budgetAdjustments;
const stateOut: StateView = projectState(null);

declare const graph: GraphView;
const graphNodes: readonly GraphNodeView[] = graph.nodes;
const graphEdges: readonly GraphEdgeView[] = graph.edges;
const graphTasks: readonly GraphTaskView[] = graph.tasks;
const graphPlaybooks: Readonly<Record<string, unknown>> | null = graph.playbooks;
const graphFrozen: string | null = graph.templateFrozenAt;
const graphSealed: string | null = graph.taskGraphSealedAt;
declare const gn: GraphNodeView;
const gnId: string = gn.id;
const gnType: string = gn.type;
const gnTypeRaw: string | null = gn.typeRaw;
const gnTypeRecognized: boolean = gn.typeRecognized;
const gnLabel: string = gn.label;
const gnRole: string | null = gn.role;
const gnTicketKind: string | null = gn.ticketKind;
declare const ge: GraphEdgeView;
const geFrom: string = ge.from;
const geTo: string = ge.to;
const geCondition: string | null = ge.condition;
declare const gt: GraphTaskView;
const gtId: string = gt.id;
const gtTitle: string | null = gt.title;
const gtPhase: string | null = gt.phase;
const gtKind: string | null = gt.kind;
const gtDeps: readonly string[] = gt.deps;
const gtAllowed: readonly string[] = gt.allowedFiles;
const gtAnchors: readonly string[] = gt.anchors;
const graphOut: GraphView = projectGraph({});

declare const layout: LayoutView;
const layoutValid: boolean = layout.valid;
const layoutViewport: { x: number; y: number; zoom: number } | null = layout.viewport;
const layoutNodes: Readonly<Record<string, { readonly x: number; readonly y: number }>> = layout.nodes;
const layoutIgnored: readonly string[] = layout.ignoredNodeIds;
const layoutWarnings: readonly string[] = layout.warnings;
const layoutP1: LayoutView = projectLayout({});
const layoutP2: LayoutView = projectLayout({}, ["N1"]);
const layoutP3: LayoutView = projectLayout({}, null);

declare const acceptance: AcceptanceView;
const aValid: boolean = acceptance.valid;
const aRaw: unknown = acceptance.raw;
const aId: string | null = acceptance.acceptanceId;
const aKind: EnumResult = acceptance.acceptanceKind;
const aEval: string | null = acceptance.evaluationId;
const aDecision: string | null = acceptance.decisionId;
const aHuman: string | null = acceptance.humanDecisionId;
const aRevision: string | null = acceptance.proposalRevisionId;
const aHash: string | null = acceptance.proposalHash;
const aPath: string | null = acceptance.proposalPath;
const aAt: string | null = acceptance.acceptedAt;
const aWaived: readonly unknown[] = acceptance.waivedBlockingFindings;
const aConditions: readonly unknown[] = acceptance.conditions;
const aAdvisory: readonly unknown[] = acceptance.advisoryFindings;
const aWarnings: readonly string[] = acceptance.warnings;
const aOut: AcceptanceView = projectAcceptance(null);
// @ts-expect-error EnumKind 是封闭集合
const badEnumKind: EnumKind = "role";
// @ts-expect-error Layout valid 必须是 boolean
const badLayout: LayoutView = { valid: "yes", viewport: null, nodes: {}, ignoredNodeIds: [], warnings: [] };
void [kinds, e1, e2, enumArrays, stateRaw, stateSeq, stateRunId, stateStatus, stateTasks, stateTickets, stateRunning, stateQueue, stateQuarantine, stateEvaluation, stateWarnings, taskIndex, taskId, taskStatus, ticketIndex, ticketId, ticketTaskId, ticketAttempt, ticketNodeId, ticketRole, ticketExecutor, ticketStatus, evalCycle, evalCurrent, evalRevision, evalHash, evalLastDecision, evalAcceptance, evalRound, evalRevisions, evalMax, evalWaiting, evalHds, evalBudget, stateOut, graphNodes, graphEdges, graphTasks, graphPlaybooks, graphFrozen, graphSealed, gnId, gnType, gnTypeRaw, gnTypeRecognized, gnLabel, gnRole, gnTicketKind, geFrom, geTo, geCondition, gtId, gtTitle, gtPhase, gtKind, gtDeps, gtAllowed, gtAnchors, graphOut, layoutValid, layoutViewport, layoutNodes, layoutIgnored, layoutWarnings, layoutP1, layoutP2, layoutP3, aValid, aRaw, aId, aKind, aEval, aDecision, aHuman, aRevision, aHash, aPath, aAt, aWaived, aConditions, aAdvisory, aWarnings, aOut, badEnumKind, badLayout];
"""


def main() -> int:
    started = time.time()
    print(f"#93 independent verify | repo={REPO} | node={NODE}", flush=True)
    check(RUN_INDEX.is_file(), f"缺少公开 barrel：{RUN_INDEX}")
    with tempfile.TemporaryDirectory(prefix="se-verify-93-") as td:
        stage = Path(td)
        probe = PROBE_93.replace("__RUN_INDEX__", json.dumps(RUN_INDEX.as_posix()))
        run_node_probe(stage, "probe93.mjs", probe, "VERIFY_93_PROBE")
        run_ts_probe(stage, "typeprobe93", TYPE_93)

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
    print(f"\nVERIFY_93_OK elapsed={time.time() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"\nVERIFY_93_FAILED: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
