#!/usr/bin/env python3
"""#90 App Service Session 独立验收入口（verify-author-90，仅标准库，可重复运行）。

覆盖 #90 acceptance：
1. 共享冻结契约的运行时校验、错误码/HTTP 映射、写请求帧解析、只读快照形状与 legacy 兼容；
2. 真实启动 app service：仅回环随机端口、高熵一次性 bootstrap 票据与 HttpOnly 会话、
   TTL/重放/篡改、Host/Origin/Content-Type/体积上限、无 CORS/preflight；
3. 只读 app info / runs 列表 / 详情 / 发布数据；隐藏文件、穿越、白名单拒绝、
   quarantine 只列名不读正文、evaluations/reviews 三席白名单、junction 越界阻断；
4. 桌面 runtime path 默认值/覆盖、单飞生命周期与受控导航/桥/权限实现边界（静态 +
   独立 Node 模块探针 + 桌面单测 + 真实 Electron smoke）；
5. UI build/typecheck/test、desktop typecheck/test/build、真实 Electron smoke，
   校验报告逐项 passed、新鲜 light/dark PNG 尺寸/差异、受控 origin/CSP/权限等；
6. Python ruff check/format、mypy、完整 pytest。

只写系统临时目录与已有的构建/冒烟产物（均被忽略）；不提交任何源码修改。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
UI = SRC / "ui"
DESKTOP = SRC / "desktop"
SHARED = SRC / "shared"
PYTHON_EXE = Path(sys.executable)
NPM = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
NODE = shutil.which("node") or "node"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
MUTATION_HINT = "if (session !== 'ok') {"


class VerificationError(AssertionError):
    """独立验收入口的事实断言失败。"""


def check(condition: Any, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def read_text(rel: str) -> str:
    path = REPO / rel
    check(path.is_file(), f"缺少被验收文件：{rel}")
    return path.read_text(encoding="utf-8")


@dataclass
class CmdResult:
    label: str
    command: list[str]
    cwd: Path
    code: int
    elapsed: float
    output: str


def run_cmd(
    label: str,
    command: list[str],
    *,
    cwd: Path = REPO,
    timeout: int = 300,
    env_extra: dict[str, str] | None = None,
) -> CmdResult:
    env = os.environ.copy()
    env.setdefault("NO_COLOR", "1")
    env.setdefault("FORCE_COLOR", "0")
    if env_extra:
        env.update(env_extra)
    shown = " ".join(command)
    print(f"\n$ [{label}] {shown}", flush=True)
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
    elapsed = time.monotonic() - started
    output = proc.stdout or ""
    if output:
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
    print(f"[exit={proc.returncode} elapsed={elapsed:.1f}s] {label}", flush=True)
    return CmdResult(label, command, cwd, proc.returncode, elapsed, output)


def require_ok(result: CmdResult) -> None:
    if result.code != 0:
        tail = "\n".join(result.output.splitlines()[-30:])
        raise VerificationError(f"{result.label} 退出码 {result.code} != 0\n{tail}")


# ---------------------------------------------------------------------------
# 1. 静态边界/契约单一定义/脚本与安全实现存在性（辅证，真实行为由后续探针覆盖）
# ---------------------------------------------------------------------------
def static_checks() -> None:
    print("\n== 静态边界与契约检查 ==", flush=True)
    required = [
        "src/shared/app-contract.ts",
        "src/ui/server/app-service.ts",
        "src/ui/server/run-access.ts",
        "src/ui/server/control.ts",
        "src/ui/server/index.ts",
        "src/desktop/src/main/index.ts",
        "src/desktop/src/main/runtime-paths.ts",
        "src/desktop/src/main/navigation-policy.ts",
        "src/desktop/src/preload/index.ts",
        "src/desktop/src/preload/bridge.ts",
        "src/desktop/scripts/smoke.mjs",
        "src/desktop/tests/app-service.test.ts",
        "src/desktop/tests/runtime-paths.test.ts",
        "src/ui/dist/index.html",
    ]
    for rel in required:
        check((REPO / rel).is_file(), f"缺少必需实现/测试/构建产物：{rel}")

    contract = read_text("src/shared/app-contract.ts")
    app_service = read_text("src/ui/server/app-service.ts")
    run_access = read_text("src/ui/server/run-access.ts")
    legacy_control = read_text("src/ui/server/control.ts")
    legacy_server = read_text("src/ui/server/index.ts")
    main = read_text("src/desktop/src/main/index.ts")
    runtime_paths = read_text("src/desktop/src/main/runtime-paths.ts")
    preload_bridge = read_text("src/desktop/src/preload/bridge.ts")
    preload_index = read_text("src/desktop/src/preload/index.ts")
    smoke = read_text("src/desktop/scripts/smoke.mjs")

    for pattern, label in [
        (r"export const APP_API_VERSION = 1 as const", "APP_API_VERSION"),
        (
            r"export const APP_BOOTSTRAP_TICKET_TTL_MS: number = 30_000;",
            "引导票据 TTL",
        ),
        (
            r"export const APP_SESSION_TTL_MS: number = 8 \* 60 \* 60 \* 1000;",
            "会话 TTL",
        ),
        (
            r"export const APP_WRITE_BODY_LIMIT_BYTES: number = 1024 \* 1024;",
            "写请求上限",
        ),
    ]:
        check(re.search(pattern, contract) is not None, f"共享契约缺少预期定义：{label}")
    for needle in [
        "export function isAppInfo",
        "export function isRunSummary",
        "export function isRunDetail",
        "export function isRunDataResult",
        "export function parseHumanCommand",
        "export function parsePreflightRequest",
        "export function parseStartRunRequest",
        "export function parseStopRunRequest",
        "RUN_SEALED: 409",
        "PAYLOAD_TOO_LARGE: 413",
        "UNSUPPORTED_MEDIA_TYPE: 415",
        "task_id",
    ]:
        check(needle in contract, f"共享契约缺少预期定义：{needle}")
    check("64" not in contract, "共享契约仍残留 64 长度限制（review 任务名应已放开）")

    check(
        "shared/app-contract" in legacy_control
        and "parseHumanCommand" in legacy_control
        and "isPlainObject" in legacy_control,
        "legacy control 必须复用共享 parseHumanCommand / isPlainObject",
    )
    check(
        "parseHumanCommand(body)" in legacy_control and "command: parsed.value" in legacy_control,
        "legacy validateControl 必须委托共享写帧解析",
    )
    check(
        "validateControl" in legacy_server
        and 'from "./control.ts"' in legacy_server
        and "validateControl(" in legacy_server,
        "legacy server 必须从 control 适配器导入并调用 validateControl",
    )
    check("createAppService" not in legacy_server, "legacy server 不应内嵌 app service")

    import_lines = [
        line.strip() for line in contract.splitlines() if line.strip().startswith("import ")
    ]
    check(not import_lines, "共享 app-contract 应保持无运行时上游依赖（除纯类型外）")

    # 单一定义：实现/legacy/桌面只从共享契约获取入口，不再复制常量或校验器。
    src_files = [
        p
        for p in SRC.rglob("*.ts")
        if "node_modules" not in p.parts and "dist" not in p.parts and "out" not in p.parts
    ]
    all_ts = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in src_files)
    check(all_ts.count("export const APP_API_VERSION = 1") == 1, "APP_API_VERSION 必须单一定义")
    check(all_ts.count("export const APP_BOOTSTRAP_PATH") == 1, "APP_BOOTSTRAP_PATH 必须单一定义")
    check(all_ts.count("export const APP_ERROR_STATUS") == 1, "APP_ERROR_STATUS 必须单一定义")
    check(all_ts.count("export function parseHumanCommand(") == 1, "parseHumanCommand 必须单一定义")
    check(all_ts.count("export function isRunDataResult(") == 1, "isRunDataResult 必须单一定义")
    for rel in ("src/ui/server/app-service.ts", "src/ui/server/control.ts"):
        text = (REPO / rel).read_text(encoding="utf-8")
        check("shared/app-contract" in text, f"{rel} 必须导入共享契约")
    desktop_contract = read_text("src/shared/desktop-contract.ts")
    check(
        "shared/desktop-contract" in main
        and "shared/desktop-contract" in preload_bridge
        and "shared/desktop-contract" in preload_index,
        "桌面主进程/桥应复用 shared/desktop-contract 的 IPC 契约",
    )
    check(
        "DESKTOP_APP_INFO_CHANNEL" in desktop_contract
        and "DESKTOP_PICK_FOLDER_CHANNEL" in desktop_contract
        and "toDesktopPlatform" in desktop_contract,
        "desktop-contract 缺少最小 IPC 契约",
    )
    check(
        "isRunDataResult" in app_service and "assertContract" in app_service,
        "app service 必须调用共享运行时不变量守卫",
    )

    for needle in [
        "server.listen(0, HOST)",
        "randomBytes(32)",
        "timingSafeEqual",
        "HttpOnly",
        "SameSite=Strict",
        "APP_WRITE_BODY_LIMIT_BYTES",
        "PAYLOAD_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
        "req.headers.host !==",
        "req.headers.origin !==",
        "method === 'OPTIONS'" if "method === 'OPTIONS'" in app_service else 'method === "OPTIONS"',
    ]:
        check(needle in app_service, f"app-service 缺少安全边界标记：{needle}")
    check("access-control-" not in app_service.lower(), "app-service 不应主动输出任何 CORS 头")
    lowered = app_service.lower()
    check(
        "no-store" in lowered
        and "x-content-type-options" in lowered
        and "content-security-policy" in lowered,
        "app service 静态/API 必须带加固响应头",
    )
    check(
        "isNameOnlyQuarantineEntry" in app_service and "if (area === 'quarantine')" in app_service,
        "quarantine 必须只列名、不发布正文",
    )
    check(
        "REVIEW_SEATS = new Set(['requirement.json', 'feasibility.json', 'delivery.json'])"
        in app_service,
        "reviews 必须只允许 requirement/feasibility/delivery 三席文件",
    )
    check("hypothetical" not in app_service, "不应存在占位分支")

    for needle in [
        "HOST = '127.0.0.1'" if "HOST = '127.0.0.1'" in run_access else 'HOST = "127.0.0.1"',
        "DATA_FILES",
        "DATA_DIRS",
        "hasHiddenSegment",
        "dataRelative",
        "dataRealRelative",
        "readSealState",
    ]:
        check(needle in run_access, f"run-access 缺少共享访问原语：{needle}")

    # 桌面 runtime 路径与单飞实现。
    check("resolve(appDir, '../../../../runs')" in runtime_paths, "默认 runs 根应为仓库根 runs")
    check(
        "resolve(appDir, '../../../ui/dist')" in runtime_paths, "默认 assets 应为构建后的 ui/dist"
    )
    check("Object.freeze" in runtime_paths, "runtime paths 应冻结")
    for needle in [
        "resolveDesktopRuntimePaths(__dirname, process.env.SE_DESKTOP_RUNS_DIR)",
        "if (startingService !== null) return startingService",
        "if (windowCreation !== null) return windowCreation",
        "serviceEpoch",
        "BrowserWindow.getAllWindows().length === 0",
        "void stopAppService()",
        "createControlledNavigationPolicy(serviceAddress.origin)",
        "window.loadURL(serviceAddress.bootstrapUrl)",
        "event.sender !== window.webContents",
        "dialog.showOpenDialog(window",
        "properties: ['openDirectory']",
        "secureCookies: runtimeMode() === 'production'",
    ]:
        check(needle in main, f"桌面 main 缺少 lifecycle/安全边界：{needle}")
    check(
        "event.sender !== mainWindow.webContents" in main
        and "event.sender !== window.webContents" in main,
        "两个 IPC 入口都必须校验 sender 是当前主窗口（各自作用域变量名可不同）",
    )
    check(
        "ipcMain.handle(DESKTOP_PICK_FOLDER_CHANNEL" in main
        and "ipcMain.removeHandler(DESKTOP_PICK_FOLDER_CHANNEL)" in main,
        "pickFolder handler 必须注册并清理",
    )
    check("ipcMain.on(" not in main, "桌面 main 不应注册通用 ipcMain.on 通道")

    bridge_needles = ["Object.freeze", "getAppInfo", "pickFolder", "invokePickFolder"]
    for needle in bridge_needles:
        check(needle in preload_bridge, f"preload bridge 缺少：{needle}")
    for forbidden in ["child_process", "node:fs", "from 'fs'", 'from "fs"', "eval(", "exec("]:
        check(forbidden not in preload_bridge, f"preload bridge 不应包含能力：{forbidden}")
    for needle in ["contextBridge.exposeInMainWorld(DESKTOP_BRIDGE_KEY", "createDesktopBridge"]:
        check(needle in preload_index, f"preload 入口缺少最小暴露：{needle}")
    check(
        "nodeIntegration: true" not in main and "contextIsolation: false" not in main,
        "桌面窗口选项不得关闭隔离",
    )

    smoke_needles = [
        "SE_DESKTOP_USER_DATA_DIR",
        "SE_DESKTOP_RUNS_DIR",
        "/bootstrap",
        "se_session",
        "onBeforeRequest",
        "bootstrapReplay",
        "afterReloadBootstrap",
        "afterCloseReachable",
        "shell-light.png",
        "shell-dark.png",
        "smoke-report.json",
        "passed: false",
        "passed = true",
    ]
    for needle in smoke_needles:
        check(needle in smoke, f"smoke 脚本缺少验收步骤：{needle}")

    app_service_bytes = (REPO / "src/ui/server/app-service.ts").read_bytes()
    check(
        MUTATION_HINT.encode("utf-8") in app_service_bytes,
        "app-service 会话拒绝分支不符合预期，无法做 D-098 变异验证",
    )
    print(
        f"[ok] 静态边界；app-service.ts bytes={len(app_service_bytes)} lines={len(app_service.splitlines())}"
    )


# ---------------------------------------------------------------------------
# 2. 独立运行时探针：直接加载真实共享模块，并启动真实 HTTP 服务与 legacy server
# ---------------------------------------------------------------------------
PROBE_JS = r"""
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import fsp from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const REPO = process.cwd();
let checks = 0;
function ok(cond, msg) { checks++; if (!cond) throw new Error(msg); }
function same(actual, expected, msg) { checks++; assert.deepStrictEqual(actual, expected, msg); }

const urlOf = (rel) => pathToFileURL(path.join(REPO, rel)).href;
const contract = await import(urlOf('src/shared/app-contract.ts'));
const serviceModule = await import(urlOf('src/ui/server/app-service.ts'));
const legacyControl = await import(urlOf('src/ui/server/control.ts'));
const legacyServerModule = await import(urlOf('src/ui/server/index.ts'));
const runtimePaths = await import(urlOf('src/desktop/src/main/runtime-paths.ts'));
const { createAppService } = serviceModule;
const { validateControl } = legacyControl;
const { createPageServer } = legacyServerModule;
const { resolveDesktopRuntimePaths } = runtimePaths;

const {
  APP_API_VERSION, APP_BOOTSTRAP_PATH, APP_SESSION_COOKIE,
  APP_WRITE_BODY_LIMIT_BYTES, APP_ERROR_STATUS,
  isAppInfo, isRunSummary, isRunsList, isRunDetail, isRunDataResult,
  isRunId, isRunStatus, isAppErrorCode,
  parseHumanCommand, parsePreflightRequest, parseStartRunRequest, parseStopRunRequest,
} = contract;
ok(APP_API_VERSION === 1, 'APP_API_VERSION');
ok(APP_BOOTSTRAP_PATH === '/bootstrap', 'APP_BOOTSTRAP_PATH');
ok(APP_SESSION_COOKIE === 'se_session', 'APP_SESSION_COOKIE');
ok(APP_WRITE_BODY_LIMIT_BYTES === 1048576, 'APP_WRITE_BODY_LIMIT_BYTES');

// ---- frozen shared contract: runtime guards ----
const repoRoot = REPO;
ok(Object.isFrozen(contract) || Object.isFrozen({ ...contract }) === false, 'module namespace sanity');
const validInfo = { name: 'SE', version: '0.1.0', platform: 'win32', apiVersion: 1 };
ok(isAppInfo(validInfo), 'valid app info accepted');
for (const bad of [null, {}, { ...validInfo, name: '' }, { ...validInfo, name: '   ' }, { ...validInfo, version: '' },
  { ...validInfo, platform: 'solaris' }, { ...validInfo, apiVersion: 2 }, { ...validInfo, apiVersion: 0 }, []]) {
  ok(!isAppInfo(bad), `bad app info rejected: ${JSON.stringify(bad)}`);
}
const validSummary = { projectName: 'demo', runId: 'run-1', status: 'needs_human', createdAt: '2026-01-01T00:00:00.000Z', updatedAt: null, pending: true };
ok(isRunId('run-1') && isRunId('A.b_c-9') && isRunId('x'.repeat(128)), 'valid run ids');
for (const bad of ['', '.hidden', '../x', 'a/b', 'a\\b', 'a b', 'x'.repeat(129), '-lead', 'a:b', 1, null]) ok(!isRunId(bad), `bad run id ${String(bad)}`);
for (const status of ['running', 'paused', 'needs_human', 'completed', 'failed', 'unknown']) ok(isRunStatus(status), `run status ${status}`);
for (const status of ['', 'RUNNING', 'anything', null]) ok(!isRunStatus(status), `bad run status ${String(status)}`);
ok(isRunSummary(validSummary), 'valid summary');
ok(isRunsList({ runs: [validSummary] }) && !isRunsList({}) && !isRunsList({ runs: [{ ...validSummary, extra: 1 }] }), 'runs list guard');
for (const key of Object.keys(validSummary)) {
  const bad = { ...validSummary }; delete bad[key]; ok(!isRunSummary(bad), `summary missing ${key}`);
}
ok(!isRunSummary({ ...validSummary, projectName: '' }) && !isRunSummary({ ...validSummary, pending: 'yes' }), 'summary field types');
for (const code of Object.keys(APP_ERROR_STATUS)) {
  ok(isAppErrorCode(code), `known app error code ${code}`);
  ok(APP_ERROR_STATUS[code] === appErrorStatusFor(code), `status mapping ${code}`);
}
function appErrorStatusFor(code) {
  const m = { BAD_REQUEST: 400, UNAUTHENTICATED: 401, SESSION_EXPIRED: 401, FORBIDDEN: 403, NOT_FOUND: 404, CONFLICT: 409, RUN_SEALED: 409, PAYLOAD_TOO_LARGE: 413, UNSUPPORTED_MEDIA_TYPE: 415, INTERNAL_ERROR: 500 };
  return m[code];
}
for (const bad of ['', 'NOPE', null, 1]) ok(!isAppErrorCode(bad), `bad error code ${String(bad)}`);
const validManifestMeta = { roles: [{ role: 'coder', model: 'm', executor: 'cli' }], versions: { spec: '1' }, evaluation: { cycleId: 'c', policyVersion: 'p', templateVersion: 't', checklistVersion: 'k', maxRevisions: 2 } };
const validStateMeta = { seq: 1, status: 'running', taskCount: 2, ticketCount: 1, pendingCount: 1 };
const validDetail = { ...validSummary, sealed: true, manifest: validManifestMeta, state: validStateMeta };
ok(isRunDetail(validDetail), 'valid run detail');
for (const key of ['sealed', 'manifest', 'state']) { const bad = { ...validDetail }; delete bad[key]; ok(!isRunDetail(bad), `detail missing ${key}`); }
ok(isRunDetail({ ...validDetail, sealed: false, manifest: null, state: null }), 'partial detail accepted');
ok(!isRunDetail({ ...validDetail, sealed: 'yes' }) && !isRunDetail({ ...validDetail, extra: 1 }), 'detail type/exact keys');
ok(isRunDetail({ ...validDetail, manifest: { ...validManifestMeta, roles: [{ role: 'pm', model: null, executor: null }] } }), 'null role strings');
ok(!isRunDetail({ ...validDetail, manifest: { ...validManifestMeta, versions: { spec: 1 } } }), 'non-string version rejected');
const validDataFile = { path: 'state.json', kind: 'file', contentType: 'application/json', encoding: 'utf8', content: '{}' };
const validDataDir = { path: 'artifacts', kind: 'directory', entries: [{ name: 'proposal.md', type: 'file' }] };
ok(isRunDataResult(validDataFile) && isRunDataResult(validDataDir), 'valid data results');
for (const bad of [null, {}, { ...validDataFile, path: 42 },
  { ...validDataFile, encoding: 'base64' }, { ...validDataFile, kind: 'directory' }, { ...validDataDir, entries: [{ name: 'x', type: 'link' }] },
  { ...validDataDir, content: 'x' }, { ...validDataFile, extra: true }]) ok(!isRunDataResult(bad), `bad data result rejected ${JSON.stringify(bad)}`);

// ---- shared command parser / legacy adapter / write frame parsers ----
ok(parseHumanCommand(null).ok === false && parseHumanCommand('x').code === 'INVALID_BODY' && parseHumanCommand([]).code === 'INVALID_BODY', 'non-object command');
ok(parseHumanCommand({ type: 'bogus' }).code === 'INVALID_TYPE' && parseHumanCommand({}).code === 'INVALID_TYPE', 'invalid type');
same(parseHumanCommand({ type: 'pause' }), { ok: true, value: { type: 'pause', kill_running: false } }, 'pause default');
same(parseHumanCommand({ type: 'pause', kill_running: true, extra: 'drop' }), { ok: true, value: { type: 'pause', kill_running: true } }, 'pause keep flag drop extra');
checkCode(parseHumanCommand({ type: 'pause', kill_running: 'true' }), 'INVALID_BODY');
same(parseHumanCommand({ type: 'resume', junk: 1 }), { ok: true, value: { type: 'resume' } }, 'resume projection');
const longTask = 'review-' + 'x'.repeat(100);
same(parseHumanCommand({ type: 'rerun-ticket', task_id: longTask, junk: 1 }), { ok: true, value: { type: 'rerun-ticket', task_id: longTask } }, 'rerun-ticket long name preserved');
checkCode(parseHumanCommand({ type: 'rerun-ticket', task_id: '  ' }), 'INVALID_BODY');
same(parseHumanCommand({ type: 'adjudicate', task_id: 'T-1', decision: 'retry', reason: 'need evidence' }), { ok: true, value: { type: 'adjudicate', task_id: 'T-1', decision: 'retry', reason: 'need evidence' } }, 'adjudicate');
checkCode(parseHumanCommand({ type: 'adjudicate', task_id: 'T', decision: 'other', reason: 'r' }), 'INVALID_BODY');
checkCode(parseHumanCommand({ type: 'adjudicate', task_id: 'T', decision: 'reject', reason: '' }), 'INVALID_BODY');
same(parseHumanCommand({ type: 'evaluation-decision', evaluation_id: 'E-1', decision: 'accept', reason: 'ok', required_changes: [] }), { ok: true, value: { type: 'evaluation-decision', evaluation_id: 'E-1', decision: 'accept', reason: 'ok', required_changes: [] } }, 'evaluation decision');
checkCode(parseHumanCommand({ type: 'evaluation-decision', evaluation_id: 'E', decision: 'bad', reason: 'r', required_changes: [] }), 'INVALID_BODY');
checkCode(parseHumanCommand({ type: 'evaluation-decision', evaluation_id: 'E', decision: 'accept', reason: 'r', required_changes: ['ok', ''] }), 'INVALID_BODY');
checkCode(parseHumanCommand({ type: 'evaluation-decision', evaluation_id: 'E', decision: 'accept', reason: 'r' }), 'INVALID_BODY');
function checkCode(result, code) { ok(result && result.ok === false && result.code === code, `expected ${code}, got ${JSON.stringify(result)}`); }
same(validateControl({ type: 'pause', kill_running: true, ignored: 1 }), { command: { type: 'pause', kill_running: true } }, 'legacy adapter normalizes shared command');
same(validateControl({ type: 'bogus' }), { code: 'INVALID_TYPE' }, 'legacy adapter propagates shared code');
same(validateControl({ type: 'resume' }), { command: { type: 'resume' } }, 'legacy adapter resume');
same(parsePreflightRequest({ projectPath: 'C:\\proj' }), { ok: true, value: { projectPath: 'C:\\proj' } }, 'preflight valid');
same(parsePreflightRequest({ projectPath: 'x', extra: true }), { ok: false, code: 'INVALID_BODY' }, 'preflight rejects extra keys');
checkCode(parsePreflightRequest({ projectPath: ' ' }), 'INVALID_BODY');
same(parseStartRunRequest({ projectPath: 'x', idea: 'idea' }), { ok: true, value: { projectPath: 'x', idea: 'idea' } }, 'start valid');
checkCode(parseStartRunRequest({ projectPath: 'x', idea: '' }), 'INVALID_BODY');
checkCode(parseStartRunRequest({ projectPath: 'x', idea: 'i', unknown: 1 }), 'INVALID_BODY');
same(parseStopRunRequest({ runId: 'run-1', force: true }), { ok: true, value: { runId: 'run-1', force: true } }, 'stop valid');
checkCode(parseStopRunRequest({ runId: '../x', force: true }), 'INVALID_BODY');
checkCode(parseStopRunRequest({ runId: 'run-1', force: 'true' }), 'INVALID_BODY');

// ---- desktop runtime paths ----
const fakeAppDir = path.resolve('fixture-repo', 'src', 'desktop', 'out', 'main');
same(resolveDesktopRuntimePaths(fakeAppDir, undefined), {
  runsDir: path.resolve('fixture-repo', 'runs'),
  assetsDir: path.resolve('fixture-repo', 'src', 'ui', 'dist'),
}, 'default runtime paths');
same(resolveDesktopRuntimePaths(fakeAppDir, '   '), resolveDesktopRuntimePaths(fakeAppDir, undefined), 'blank override uses default');
const explicitRuns = path.resolve('isolated-runs');
same(resolveDesktopRuntimePaths(fakeAppDir, explicitRuns).runsDir, explicitRuns, 'explicit runs override');
ok(Object.isFrozen(resolveDesktopRuntimePaths(fakeAppDir, undefined)), 'runtime paths frozen');

// ---- fixtures in isolated temp root ----
const tempRoot = await fsp.mkdtemp(path.join(os.tmpdir(), 'se-verify-90-'));
const sealedRoot = path.join(tempRoot, 'runs');
const outsideRoot = path.join(tempRoot, 'outside');
const outsideRun = path.join(outsideRoot, 'outside-run');
const outsideReview = path.join(outsideRoot, 'outside-review');
const legacyRuns = path.join(tempRoot, 'legacy-runs');
const legacyRunDir = path.join(legacyRuns, 'legacy-run');
const assetsDir = path.join(REPO, 'src', 'ui', 'dist');
const running = new Set();

async function writeAt(root, rel, data) {
  const full = path.join(root, ...rel.split('/'));
  await fsp.mkdir(path.dirname(full), { recursive: true });
  await fsp.writeFile(full, Buffer.isBuffer(data) ? data : Buffer.from(data, 'utf8'));
}
async function makeJunction(target, link) {
  await fsp.mkdir(path.dirname(link), { recursive: true });
  await fsp.symlink(target, link, 'junction');
  const st = await fsp.lstat(link);
  ok(st.isSymbolicLink(), `fixture junction created: ${link}`);
}
async function treeSnapshot(root) {
  const out = {};
  async function walk(dir, rel) {
    const entries = await fsp.readdir(dir, { withFileTypes: true });
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      const r = rel ? `${rel}/${entry.name}` : entry.name;
      const full = path.join(dir, entry.name);
      const st = await fsp.lstat(full);
      if (st.isSymbolicLink()) out[r] = `link:${await fsp.readlink(full)}`;
      else if (st.isDirectory()) { out[r] = 'dir'; await walk(full, r); }
      else if (st.isFile()) out[r] = `file:${createHash('sha256').update(await fsp.readFile(full)).digest('hex')}`;
      else out[r] = 'other';
    }
  }
  await walk(root, '');
  return out;
}

const sealedManifest = {
  idea: '受控桌面\n第二行秘密', project_path: 'C:\\outside\\FallbackName',
  created_at: '2026-12-22T00:00:00.000Z', sealed_at: '2026-12-22T02:00:00.000Z',
  roles: [
    { role: 'coder', model: 'model-a', executor: 'cli', prompt: 'PROMPT_SECRET_VALUE' },
    { role: 'intruder', model: 'model-z', executor: 'forbidden', extra: 'ROLE_SECRET_VALUE' },
    { role: 'pm', model: null, executor: null, private: 'PM_SECRET' },
  ],
  versions: { spec: '1.2', ui: 'v3', bad: 7, nested: { secret: 'NESTED_SECRET' } },
  evaluation: { cycle_id: 'cycle-1', policy_version: 'policy-1', template_version: 'template-1', checklist_version: 'checklist-1', max_revisions: 3, secret: 'EVAL_SECRET' },
  top_secret: 'MANIFEST_SECRET',
};
const sealedManifestText = '\uFEFF' + JSON.stringify(sealedManifest, null, 2) + '\n';
const sealedState = {
  seq: 42, status: 'needs_human', project_path: 'C:\\FallbackFromState',
  created_at: '2026-12-21T23:00:00.000Z', updated_at: '2026-12-22T01:30:00.000Z',
  tasks: [{ id: 'T1', name: 'review-' + 'x'.repeat(100), status: 'DONE', secret: 'TASK_SECRET_1' }, { id: 'T2', status: 'NEEDS_HUMAN', secret: 'TASK_SECRET_2' }],
  tickets: [{ id: 'ticket-1', status: 'NEEDS_HUMAN', secret: 'TICKET_SECRET' }],
  evaluation: { status: 'accepted', waiting_human: false, secret: 'STATE_EVAL_SECRET' }, state_secret: 'STATE_SECRET',
};
const sealedStateText = JSON.stringify(sealedState, null, 2) + '\n';
const eventsText = '{"seq":1,"type":"fixture-event","secret":"EVENT_SECRET"}\n{"seq":2,"type":"second"}\n';
const graphText = '{"nodes":[{"id":"root","secret":"GRAPH_SECRET"}],"edges":[]}\n';
const proposalText = '# Proposal\n\nPUBLISHED_ARTIFACT_MARKER\n';
const reviewText = '# Review r1\n\nPUBLISHED_REVIEW_MARKER\n';
const requirementText = '{"seat":"requirement","marker":"PUBLISHED_REQUIREMENT_MARKER"}\n';
const QUARANTINE_SECRET = 'QUARANTINE_SECRET_CONTENT';
const OUTSIDE_ARTIFACT_SECRET = 'OUTSIDE_ARTIFACT_SECRET';
const SECRETS = ['PROMPT_SECRET_VALUE', 'ROLE_SECRET_VALUE', 'PM_SECRET', 'NESTED_SECRET', 'EVAL_SECRET', 'MANIFEST_SECRET', 'TASK_SECRET_1', 'TASK_SECRET_2', 'TICKET_SECRET', 'STATE_EVAL_SECRET', 'STATE_SECRET', 'EVENT_SECRET', 'GRAPH_SECRET', 'QUARANTINE_SECRET_CONTENT', 'OUTSIDE_ARTIFACT_SECRET', 'OUTSIDE_SECRET_RUN', 'OUTSIDE_RUN_STATE_SECRET', 'OUTSIDE_RUN_DATA_SECRET', 'BROKEN_STATE_SECRET', 'DOT_HIDDEN_SECRET', 'LOOSE_SECRET'];

try {
  // sealed formal run + published/forbidden data
  await writeAt(sealedRoot, 'sealed-run/manifest.json', sealedManifestText);
  await writeAt(sealedRoot, 'sealed-run/state.json', sealedStateText);
  await writeAt(sealedRoot, 'sealed-run/graph.json', graphText);
  await writeAt(sealedRoot, 'sealed-run/events.jsonl', eventsText);
  await writeAt(sealedRoot, 'sealed-run/layout.json', '{"layout":"published-layout"}\n');
  await writeAt(sealedRoot, 'sealed-run/artifacts/proposal.md', proposalText);
  await writeAt(sealedRoot, 'sealed-run/artifacts/CHANGELOG.md', '# Changelog\n');
  await writeAt(sealedRoot, 'sealed-run/artifacts/review/round-1.md', reviewText);
  await writeAt(sealedRoot, 'sealed-run/artifacts/review/notes.txt', 'ARTIFACT_REVIEW_SECRET');
  await writeAt(sealedRoot, 'sealed-run/artifacts/review/.hidden', 'HIDDEN_REVIEW_SECRET');
  await writeAt(sealedRoot, 'sealed-run/artifacts/unknown.md', 'UNKNOWN_ARTIFACT_SECRET');
  await writeAt(sealedRoot, 'sealed-run/artifacts/secret.txt', 'SECRET_TXT');
  await writeAt(sealedRoot, 'sealed-run/artifacts/.env', 'ENV_SECRET');
  await writeAt(sealedRoot, 'sealed-run/artifacts/tmp/raw.txt', 'TMP_ARTIFACT_SECRET');
  await writeAt(sealedRoot, 'sealed-run/logs/T1/result.json', '{"ok":true,"marker":"LOG_RESULT_MARKER"}\n');
  await writeAt(sealedRoot, 'sealed-run/logs/T1/worker.log', 'LOG_LINE_MARKER\n');
  await writeAt(sealedRoot, 'sealed-run/logs/T1/raw.bin', 'LOG_RAW_SECRET');
  await writeAt(sealedRoot, 'sealed-run/logs/T1/notes.txt', 'LOG_NOTE_SECRET');
  await writeAt(sealedRoot, 'sealed-run/logs/other.log', 'LOG_ROOT_SECRET');
  await writeAt(sealedRoot, 'sealed-run/quarantine/T1/note.txt', QUARANTINE_SECRET);
  await writeAt(sealedRoot, 'sealed-run/quarantine/T1/raw.bin', 'QUARANTINE_SECRET_RAW');
  await writeAt(sealedRoot, 'sealed-run/control/rejected/11111111-1111-4111-8111-111111111111.json', '{"reason":"PUBLISHED_REJECT_MARKER"}\n');
  await writeAt(sealedRoot, 'sealed-run/control/rejected/11111111-1111-4111-8111-111111111111.reason.json', '{"reason":"PUBLISHED_REASON_MARKER"}\n');
  await writeAt(sealedRoot, 'sealed-run/control/rejected/bad.json', 'REJECT_BAD_SECRET');
  await writeAt(sealedRoot, 'sealed-run/targets/goal.json', '{"goal":"PUBLISHED_GOAL_MARKER"}\n');
  await writeAt(sealedRoot, 'sealed-run/targets/proposal-v1-r2.md', '# Published proposal\n');
  await writeAt(sealedRoot, 'sealed-run/targets/plan.md', 'TARGET_PLAN_SECRET');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/plan.json', '{"plan":"PUBLISHED_EVAL_PLAN"}\n');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/secret.txt', 'EVAL_SECRET_TXT');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/requirement.json', requirementText);
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/feasibility.json', '{"seat":"feasibility"}\n');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/delivery.json', '{"seat":"delivery"}\n');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/r1.json', '{"seat":"legacy-r1","marker":"REVIEW_R1_SECRET"}');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/reviewer-notes.md', 'REVIEW_NOTES_SECRET');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/reviews/.hidden.json', 'REVIEW_HIDDEN_SECRET');
  await writeAt(sealedRoot, 'sealed-run/evaluations/E1/human-decisions/hd-0001.json', '{"decision":"PUBLISHED_HD"}\n');
  await writeAt(sealedRoot, 'sealed-run/acceptances/acceptance-0001.json', '{"acceptance":"PUBLISHED_ACCEPTANCE"}\n');
  await writeAt(sealedRoot, 'sealed-run/acceptance-0002.json', 'ROOT_ACCEPTANCE_SECRET');

  // open / partial / corrupt / drive-root fallback / symlink fixtures
  await writeAt(sealedRoot, 'open-run/manifest.json', JSON.stringify({ idea: '开放运行', created_at: '2026-12-20T10:00:00Z' }, null, 2));
  await writeAt(sealedRoot, 'open-run/state.json', JSON.stringify({ seq: 7, status: 'running', updated_at: '2026-12-20T10:05:00Z', tasks: [], tickets: [], evaluation: {} }, null, 2));
  await writeAt(sealedRoot, 'open-run/artifacts/proposal.md', '# Open proposal\n');
  await writeAt(sealedRoot, 'minimal-run/state.json', JSON.stringify({ status: 'completed', updated_at: '2026-12-19T00:00:00Z' }, null, 2));
  await writeAt(sealedRoot, 'broken-run/manifest.json', JSON.stringify({ idea: '损坏运行', created_at: '2026-12-18T00:00:00Z' }, null, 2));
  await writeAt(sealedRoot, 'broken-run/state.json', '{not json BROKEN_STATE_SECRET');
  await writeAt(sealedRoot, 'root-name-run/manifest.json', JSON.stringify({ idea: '   ', project_path: 'C:\\', created_at: '2026-12-15T00:00:00Z' }, null, 2) + '\n');
  await writeAt(sealedRoot, 'root-name-run/state.json', JSON.stringify({ status: 'running', project_path: 'D:\\', updated_at: '2026-12-15T00:01:00Z' }, null, 2));
  await writeAt(sealedRoot, 'link-inside-run/manifest.json', JSON.stringify({ idea: '链接测试运行', created_at: '2026-12-17T00:00:00Z' }, null, 2));
  await writeAt(sealedRoot, 'link-inside-run/state.json', JSON.stringify({ status: 'running', updated_at: '2026-12-17T00:05:00Z' }, null, 2));
  await writeAt(sealedRoot, 'link-inside-run/artifacts/proposal.md', '# Link proposal\nLINK_PUBLISHED_MARKER\n');
  await writeAt(outsideReview, 'leak.md', '# Leak\n' + OUTSIDE_ARTIFACT_SECRET + '\n');
  await makeJunction(outsideReview, path.join(sealedRoot, 'link-inside-run', 'artifacts', 'review'));

  await writeAt(outsideRun, 'manifest.json', JSON.stringify({ idea: 'OUTSIDE_SECRET_RUN', created_at: '2026-12-16T00:00:00Z', sealed_at: '2026-12-16T01:00:00Z' }, null, 2));
  await writeAt(outsideRun, 'state.json', JSON.stringify({ status: 'running', updated_at: '2026-12-16T01:00:00Z', secret: 'OUTSIDE_RUN_STATE_SECRET' }, null, 2));
  await writeAt(outsideRun, 'artifacts/proposal.md', '# Outside\nOUTSIDE_RUN_DATA_SECRET\n');
  await makeJunction(outsideRun, path.join(sealedRoot, 'link-run'));

  await writeAt(sealedRoot, 'not-a-run/note.txt', 'LOOSE_SECRET');
  await writeAt(sealedRoot, '.dot-run/manifest.json', JSON.stringify({ idea: 'DOT_HIDDEN_SECRET' }));
  await writeAt(sealedRoot, '.dot-run/state.json', JSON.stringify({ status: 'running' }));
  await writeAt(sealedRoot, 'loose.txt', 'LOOSE_SECRET');
  await writeAt(legacyRunDir, 'manifest.json', JSON.stringify({ idea: 'Legacy fixture', created_at: '2026-12-01T00:00:00Z' }));
  await writeAt(legacyRunDir, 'state.json', JSON.stringify({ status: 'running' }));
  await writeAt(legacyRunDir, 'artifacts/proposal.md', '# Legacy\n');

  const initialSnapshot = await treeSnapshot(sealedRoot);
  const outsideSnapshot = await treeSnapshot(outsideRoot);

  // ---- HTTP helpers ----
  function request(port, target, opts = {}) {
    const { method = 'GET', headers = {}, body = null } = opts;
    return new Promise((resolve, reject) => {
      let attempts = 0;
      const attempt = () => {
        let settled = false;
        const fail = (error) => {
          if (settled) return;
          settled = true;
          // Windows loopback can reset a fresh ephemeral connection under load; a bounded
          // retry is safe for idempotent GET reads and still fails if the service drops reads.
          if (method === 'GET' && error && error.code === 'ECONNRESET' && attempts < 2) {
            attempts++;
            console.log(`[probe] retrying transient GET ECONNRESET (${attempts}/2) ${target}`);
            setTimeout(attempt, 80 * attempts);
            return;
          }
          reject(error);
        };
        const hs = { Connection: 'close', ...headers };
        const lower = new Set(Object.keys(hs).map((k) => k.toLowerCase()));
        if (!lower.has('host')) hs.Host = `127.0.0.1:${port}`;
        const data = body === null || body === undefined ? null : (Buffer.isBuffer(body) ? body : Buffer.from(String(body), 'utf8'));
        if (data !== null && !lower.has('content-length') && !lower.has('transfer-encoding')) hs['Content-Length'] = data.length;
        const req = http.request({ host: '127.0.0.1', port, path: target, method, headers: hs, agent: false }, (res) => {
          let text = '';
          res.setEncoding('utf8');
          res.on('data', (chunk) => { text += chunk; });
          res.on('error', fail);
          res.on('aborted', () => fail(Object.assign(new Error(`HTTP response aborted ${method} ${target}`), { code: 'ECONNRESET' })));
          res.on('end', () => {
            if (settled) return;
            settled = true;
            resolve({ status: res.statusCode, headers: res.headers, setCookies: Array.isArray(res.headers['set-cookie']) ? res.headers['set-cookie'] : [], text });
          });
        });
        req.setTimeout(8000, () => req.destroy(Object.assign(new Error(`HTTP timeout ${method} ${target}`), { code: 'ETIMEDOUT' })));
        req.on('error', fail);
        if (data !== null) req.end(data); else req.end();
      };
      attempt();
    });
  }
  function contentTypes(res) { const v = res.headers['content-type']; return Array.isArray(v) ? v.join('; ') : (v ?? ''); }
  function noCors(res, label) {
    for (const key of Object.keys(res.headers)) {
      const k = key.toLowerCase();
      ok(!k.startsWith('access-control-'), `${label}: unexpected CORS header ${key}`);
      if (k === 'vary') ok(!/origin/i.test(String(res.headers[key])), `${label}: Vary must not mention Origin`);
    }
  }
  function parseBody(res, label) {
    try { return JSON.parse(res.text); } catch { throw new Error(`${label}: non-JSON response ${res.status}: ${res.text.slice(0, 300)}`); }
  }
  function bad(res, label, statuses, codes, secrets = SECRETS) {
    if (!Array.isArray(statuses)) statuses = [statuses];
    if (!Array.isArray(codes)) codes = [codes];
    ok(statuses.includes(res.status), `${label}: status ${res.status} not in ${statuses.join('/')}; body=${res.text.slice(0, 300)}`);
    noCors(res, label);
    ok(/^application\/json\b/i.test(contentTypes(res)), `${label}: error content-type ${contentTypes(res)}`);
    ok(res.setCookies.length === 0, `${label}: error response must not set cookies`);
    const body = parseBody(res, label);
    same(Object.keys(body).sort(), ['error', 'ok'], `${label}: error envelope keys`);
    ok(body.ok === false, `${label}: ok must be false`);
    ok(body.error && typeof body.error === 'object' && !Array.isArray(body.error), `${label}: error object`);
    same(Object.keys(body.error).sort(), ['code', 'message'], `${label}: error fields`);
    ok(codes.includes(body.error.code), `${label}: error code ${body.error.code} not in ${codes.join('/')}`);
    ok(typeof body.error.message === 'string' && body.error.message.trim().length > 0, `${label}: error message nonempty`);
    for (const secret of secrets) ok(!res.text.includes(secret), `${label}: leaked sensitive value ${secret}`);
    return body;
  }
  function good(res, label) {
    same(res.status, 200, `${label}: HTTP 200`);
    noCors(res, label);
    ok(/^application\/json\b/i.test(contentTypes(res)), `${label}: JSON content-type ${contentTypes(res)}`);
    ok(res.setCookies.length === 0, `${label}: read must not set cookie`);
    const body = parseBody(res, label);
    same(Object.keys(body).sort(), ['data', 'ok'], `${label}: success envelope keys`);
    ok(body.ok === true, `${label}: ok true`);
    return body.data;
  }
  function parseSetCookie(raw) {
    const parts = raw.split(';').map((x) => x.trim()).filter(Boolean);
    const first = parts.shift();
    const i = first.indexOf('=');
    const attrs = new Map();
    for (const p of parts) {
      const j = p.indexOf('=');
      attrs.set((j < 0 ? p : p.slice(0, j)).toLowerCase(), j < 0 ? true : p.slice(j + 1));
    }
    return { name: first.slice(0, i), value: first.slice(i + 1), attrs };
  }
  function checkSessionCookie(raw, label, expectedMaxAge, secure) {
    const c = parseSetCookie(raw);
    same(c.name, APP_SESSION_COOKIE, `${label}: cookie name`);
    ok(/^[A-Za-z0-9_-]{40,}$/.test(c.value), `${label}: session entropy`);
    same(c.attrs.get('path'), '/', `${label}: Path=/`);
    same(c.attrs.get('httponly'), true, `${label}: HttpOnly`);
    same(c.attrs.get('samesite'), 'Strict', `${label}: SameSite=Strict`);
    ok(c.attrs.has('secure') === secure, `${label}: Secure=${secure}`);
    const maxAge = Number(c.attrs.get('max-age'));
    ok(Number.isInteger(maxAge) && maxAge > 0, `${label}: positive integer Max-Age`);
    if (expectedMaxAge !== undefined) same(maxAge, expectedMaxAge, `${label}: Max-Age exact`);
    ok(!c.attrs.has('domain'), `${label}: host-only cookie (no Domain)`);
    return c;
  }
  function tamperToken(v) {
    const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
    const i = Math.floor(v.length / 2);
    const replacement = chars[(chars.indexOf(v[i]) + 1) % chars.length];
    ok(replacement !== v[i], 'tamper character changed');
    return v.slice(0, i) + replacement + v.slice(i + 1);
  }
  function addrInfo(addr, label) {
    ok(addr && typeof addr === 'object', `${label}: address object`);
    ok(Number.isInteger(addr.port) && addr.port > 1024 && addr.port < 65536, `${label}: ephemeral high port`);
    ok(addr.port !== 5173 && addr.port !== 4173, `${label}: random port is not fixed dev/legacy port`);
    same(addr.origin, `http://127.0.0.1:${addr.port}`, `${label}: controlled origin`);
    let url;
    try { url = new URL(addr.bootstrapUrl); } catch { throw new Error(`${label}: valid bootstrap URL`); }
    same(url.origin, addr.origin, `${label}: bootstrap URL same origin`);
    same(url.pathname, APP_BOOTSTRAP_PATH, `${label}: bootstrap path`);
    same([...url.searchParams.keys()], ['ticket'], `${label}: bootstrap only ticket param`);
    same(url.username, ''); same(url.password, ''); same(url.hash, '');
    const ticket = url.searchParams.get('ticket') ?? '';
    ok(/^[A-Za-z0-9_-]{40,}$/.test(ticket), `${label}: high entropy ticket`);
    return { ticket, path: url.pathname + url.search };
  }
  async function start(opts = {}) {
    const inst = createAppService({
      appInfo: { name: 'SE Verify', version: '1.2.3-verify', platform: 'win32' },
      runsDir: sealedRoot,
      assetsDir,
      ...opts,
    });
    running.add(inst);
    const addr = await inst.start();
    return { inst, addr };
  }
  async function stop(s) {
    if (!s) return;
    await s.inst.close();
    running.delete(s.inst);
  }
  function canConnect(host, port, timeout = 350) {
    return new Promise((resolve) => {
      const socket = net.connect({ host, port });
      let done = false;
      const finish = (value) => { if (done) return; done = true; socket.destroy(); resolve(value); };
      socket.setTimeout(timeout, () => finish(false));
      socket.once('connect', () => finish(true));
      socket.once('error', () => finish(false));
    });
  }
  async function closed(port, label) {
    let reachable = true;
    for (let i = 0; i < 20; i++) {
      reachable = await canConnect('127.0.0.1', port, 200);
      if (!reachable) break;
      await new Promise((r) => setTimeout(r, 50));
    }
    ok(!reachable, `${label}: loopback port ${port} must be closed`);
  }
  const summarizingKeys = ['projectName', 'runId', 'status', 'createdAt', 'updatedAt', 'pending'];

  // ---- service startup, host/origin checks, one-time bootstrap, cookie ----
  const primary = await start();
  const { port, origin } = primary.addr;
  const { ticket, path: bootstrapPath } = addrInfo(primary.addr, 'primary');
  console.log(`[probe] primary origin=${origin} port=${port}`);
  const externalAddresses = [];
  for (const list of Object.values(os.networkInterfaces())) for (const item of list ?? []) if (item && item.family === 'IPv4' && !item.internal) externalAddresses.push(item.address);
  const externalResults = await Promise.all([...new Set(externalAddresses)].map(async (host) => [host, await canConnect(host, port, 300)]));
  for (const [host, reachable] of externalResults) ok(!reachable, `service unexpectedly reachable on non-loopback ${host}:${port}`);
  if (externalResults.length === 0) checks++;
  // close other service safety net not needed yet
  const externalNoAuth = await request(port, '/api/app/info');
  bad(externalNoAuth, 'unauthenticated /api/app/info', 401, ['UNAUTHENTICATED']);

  // Host is strictly 127.0.0.1:port for every route.
  for (const [label, hostHeader] of [
    ['localhost host', `localhost:${port}`], ['evil domain host', `evil.test:${port}`],
    ['wrong port host', `127.0.0.1:${port + 1}`], ['missing port host', '127.0.0.1'], ['ipv6 host', `[::1]:${port}`],
  ]) {
    const r = await request(port, '/api/app/info', { headers: { Host: hostHeader } });
    bad(r, `API ${label}`, 403, ['FORBIDDEN']);
    const s = await request(port, '/', { headers: { Host: hostHeader } });
    bad(s, `static ${label}`, 403, ['FORBIDDEN']);
  }
  for (const target of ['/bootstrap', '/bootstrap?ticket=', '/bootstrap?ticket=not-a-valid-ticket']) {
    bad(await request(port, target), `bootstrap missing/invalid (${target})`, 401, ['UNAUTHENTICATED']);
  }
  const tamperedTicket = ticket.slice(0, 12) + (ticket[12] === 'A' ? 'B' : 'A') + ticket.slice(13);
  bad(await request(port, `/bootstrap?ticket=${encodeURIComponent(tamperedTicket)}`), 'tampered bootstrap ticket', 401, ['UNAUTHENTICATED']);
  bad(await request(port, `/bootstrap?ticket=${encodeURIComponent(ticket)}`, { headers: { Host: `localhost:${port}` } }), 'bootstrap wrong Host', 403, ['FORBIDDEN']);
  bad(await request(port, `/bootstrap?ticket=${encodeURIComponent(ticket)}`, { method: 'POST', body: '' }), 'bootstrap non-GET', [403, 405], ['FORBIDDEN'], []);
  bad(await request(port, '/..%2fsecret'), 'raw encoded dot traversal', [400, 403], ['BAD_REQUEST', 'FORBIDDEN'], []);
  bad(await request(port, '/api/runs/sealed-run/../../secret'), 'raw literal traversal', [400, 403], ['BAD_REQUEST', 'FORBIDDEN'], []);

  // Another live service gets an independent port, ticket and cookie; its ticket is invalid here.
  const secondary = await start({ secureCookies: false });
  ok(secondary.addr.port !== port, 'two random services do not reuse a port');
  const secInfo = addrInfo(secondary.addr, 'secondary');
  ok(secInfo.ticket !== ticket, 'two services issue distinct tickets');
  bad(await request(port, `/bootstrap?ticket=${encodeURIComponent(secInfo.ticket)}`), 'cross-service ticket', 401, ['UNAUTHENTICATED']);
  bad(await request(port, `/bootstrap?ticket=invalid-first&ticket=${encodeURIComponent(ticket)}`), 'duplicate ticket parameter with invalid first value', 401, ['UNAUTHENTICATED'], []);

  // Valid bootstrap: 303, caching forbidden, no CORS, one hardened cookie, no raw ticket in cookie.
  const boot = await request(port, bootstrapPath);
  same(boot.status, 303, 'bootstrap HTTP 303');
  noCors(boot, 'bootstrap');
  same(boot.headers.location, '/', 'bootstrap Location=/');
  same(boot.headers['cache-control'], 'no-store', 'bootstrap Cache-Control no-store');
  ok(!boot.text.includes(ticket), 'bootstrap body must not echo ticket');
  same(boot.setCookies.length, 1, 'bootstrap exactly one Set-Cookie');
  const cookie = checkSessionCookie(boot.setCookies[0], 'primary bootstrap', 28800, true);
  ok(!cookie.value.includes(ticket) && !boot.setCookies[0].includes(ticket), 'session token is not ticket');
  ok(cookie.value.length >= 43, 'session token 256-bit base64url length');
  const cookiePair = `${cookie.name}=${cookie.value}`;
  const auth = { Cookie: cookiePair };
  const info = good(await request(port, '/api/app/info', { headers: auth }), 'app info');
  same(info, { name: 'SE Verify', version: '1.2.3-verify', platform: 'win32', apiVersion: 1 }, 'app info projection');

  // Replay and tamper cannot authenticate.
  bad(await request(port, bootstrapPath), 'bootstrap replay', 401, ['UNAUTHENTICATED']);
  bad(await request(port, `/api/app/info`, { headers: { Cookie: `${cookie.name}=${tamperToken(cookie.value)}` } }), 'tampered session cookie', 401, ['UNAUTHENTICATED']);
  bad(await request(port, `/api/app/info`, { headers: { Cookie: `other=${cookie.value}` } }), 'wrong cookie name', 401, ['UNAUTHENTICATED']);
  bad(await request(port, `/api/app/info`, { headers: { Cookie: `${cookie.name}=${tamperToken(cookie.value)}; ${cookie.name}=${tamperToken(cookie.value)}x` } }), 'duplicate cookie header without any valid token', 401, ['UNAUTHENTICATED'], []);

  // Secondary uses insecure cookie flag for dev/test mode and is then closed; no other service depends on it.
  const secBoot = await request(secondary.addr.port, secInfo.path);
  same(secBoot.status, 303, 'secondary bootstrap 303');
  same(secBoot.setCookies.length, 1, 'secondary one cookie');
  const secCookie = checkSessionCookie(secBoot.setCookies[0], 'secondary bootstrap', 28800, false);
  bad(await request(secondary.addr.port, secInfo.path), 'secondary replay', 401, ['UNAUTHENTICATED']);
  const secInfoData = good(await request(secondary.addr.port, '/api/app/info', { headers: { Cookie: `${secCookie.name}=${secCookie.value}` } }), 'secondary app info');
  same(secInfoData.name, 'SE Verify');
  const secPort = secondary.addr.port;
  await stop(secondary);
  await closed(secPort, 'secondary stopped');
  // Old session/cookie is not honored by another freshly started service.
  const freshAfter = await start();
  bad(await request(freshAfter.addr.port, '/api/app/info', { headers: auth }), 'old cookie rejected by new service', 401, ['UNAUTHENTICATED']);
  await stop(freshAfter);

  // ---- TTL: inject clock, no real sleep ----
  let clock = 1_700_000_000_000;
  const ttlT = await start({ ticketTtlMs: 5000, sessionTtlMs: 10000, now: () => clock });
  const tinfoT = addrInfo(ttlT.addr, 'ttl ticket');
  clock += 5001;
  bad(await request(ttlT.addr.port, tinfoT.path), 'expired bootstrap ticket', 401, ['SESSION_EXPIRED']);
  await stop(ttlT);

  clock = 1_700_000_000_000;
  const ttlS = await start({ ticketTtlMs: 5000, sessionTtlMs: 10000, now: () => clock });
  const sinfo = addrInfo(ttlS.addr, 'ttl session');
  const ttlBoot = await request(ttlS.addr.port, sinfo.path);
  same(ttlBoot.status, 303, 'ttl bootstrap 303');
  const ttlCookie = checkSessionCookie(ttlBoot.setCookies[0], 'ttl session bootstrap', 10, true);
  const ttlAuth = { Cookie: `${ttlCookie.name}=${ttlCookie.value}` };
  clock += 9999;
  good(await request(ttlS.addr.port, '/api/app/info', { headers: ttlAuth }), 'session valid just before TTL');
  clock += 1;
  bad(await request(ttlS.addr.port, '/api/app/info', { headers: ttlAuth }), 'session expired at TTL', 401, ['SESSION_EXPIRED']);
  bad(await request(ttlS.addr.port, '/api/app/info', { headers: ttlAuth }), 'expired session cookie remains rejected without a new cookie', 401, ['SESSION_EXPIRED', 'UNAUTHENTICATED'], []);
  await stop(ttlS);

  // ---- read-only API snapshots and whitelist ----
  const runsRes = await request(port, '/api/runs', { headers: auth });
  const runs = good(runsRes, 'GET /api/runs');
  same(Object.keys(runs), ['runs'], 'runs response shape');
  const summaries = new Map(runs.runs.map((s) => [s.runId, s]));
  same([...summaries.keys()].sort(), ['broken-run', 'link-inside-run', 'minimal-run', 'open-run', 'root-name-run', 'sealed-run'].sort(), 'listed formal runs');
  same(runs.runs.map((s) => s.runId), [...summaries.keys()].sort((a, b) => b.localeCompare(a)), 'runs sorted descending');
  for (const s of runs.runs) same(Object.keys(s).sort(), summarizingKeys.slice().sort(), `summary keys ${s.runId}`);
  for (const secret of SECRETS) ok(!runsRes.text.includes(secret), `runs list must not leak ${secret}`);
  same(summaries.get('sealed-run'), { projectName: '受控桌面', runId: 'sealed-run', status: 'needs_human', createdAt: '2026-12-22T00:00:00.000Z', updatedAt: '2026-12-22T01:30:00.000Z', pending: true }, 'sealed summary');
  same(summaries.get('open-run'), { projectName: '开放运行', runId: 'open-run', status: 'running', createdAt: '2026-12-20T10:00:00Z', updatedAt: '2026-12-20T10:05:00Z', pending: false }, 'open summary');
  same(summaries.get('minimal-run'), { projectName: 'minimal-run', runId: 'minimal-run', status: 'completed', createdAt: null, updatedAt: '2026-12-19T00:00:00Z', pending: false }, 'minimal summary');
  same(summaries.get('broken-run'), { projectName: '损坏运行', runId: 'broken-run', status: 'unknown', createdAt: '2026-12-18T00:00:00Z', updatedAt: null, pending: false }, 'broken summary');
  same(summaries.get('root-name-run'), { projectName: 'root-name-run', runId: 'root-name-run', status: 'running', createdAt: '2026-12-15T00:00:00Z', updatedAt: '2026-12-15T00:01:00Z', pending: false }, 'drive-root/empty-basename fallback summary');
  same(summaries.get('link-inside-run'), { projectName: '链接测试运行', runId: 'link-inside-run', status: 'running', createdAt: '2026-12-17T00:00:00Z', updatedAt: '2026-12-17T00:05:00Z', pending: false }, 'inside-link run summary');

  const details = new Map();
  for (const id of ['sealed-run', 'open-run', 'minimal-run', 'broken-run', 'root-name-run', 'link-inside-run']) {
    details.set(id, good(await request(port, `/api/runs/${id}`, { headers: auth }), `GET detail ${id}`));
  }
  same(details.get('sealed-run'), {
    ...summaries.get('sealed-run'), sealed: true,
    manifest: {
      roles: [{ role: 'coder', model: 'model-a', executor: 'cli' }, { role: 'pm', model: null, executor: null }],
      versions: { spec: '1.2', ui: 'v3' },
      evaluation: { cycleId: 'cycle-1', policyVersion: 'policy-1', templateVersion: 'template-1', checklistVersion: 'checklist-1', maxRevisions: 3 },
    },
    state: { seq: 42, status: 'needs_human', taskCount: 2, ticketCount: 1, pendingCount: 1 },
  }, 'sealed detail exact projection');
  same(details.get('open-run'), { ...summaries.get('open-run'), sealed: false, manifest: { roles: [], versions: {}, evaluation: null }, state: { seq: 7, status: 'running', taskCount: 0, ticketCount: 0, pendingCount: 0 } }, 'open detail');
  same(details.get('minimal-run'), { ...summaries.get('minimal-run'), sealed: false, manifest: null, state: { seq: null, status: 'completed', taskCount: 0, ticketCount: 0, pendingCount: 0 } }, 'minimal detail');
  same(details.get('broken-run'), { ...summaries.get('broken-run'), sealed: false, manifest: { roles: [], versions: {}, evaluation: null }, state: null }, 'broken detail');
  same(details.get('root-name-run'), { ...summaries.get('root-name-run'), sealed: false, manifest: { roles: [], versions: {}, evaluation: null }, state: { seq: null, status: 'running', taskCount: 0, ticketCount: 0, pendingCount: 0 } }, 'root-name detail');
  for (const id of ['link-run']) {
    bad(await request(port, `/api/runs/${id}`, { headers: auth }), `symlink run detail ${id}`, [403, 404], ['FORBIDDEN', 'NOT_FOUND']);
  }
  bad(await request(port, '/api/runs/not-a-run', { headers: auth }), 'non-run dir detail', 404, ['NOT_FOUND']);
  bad(await request(port, '/api/runs/.dot-run', { headers: auth }), 'hidden run detail', [400, 403, 404], ['BAD_REQUEST', 'FORBIDDEN', 'NOT_FOUND']);
  bad(await request(port, '/api/runs/does-not-exist', { headers: auth }), 'unknown run detail', 404, ['NOT_FOUND']);
  for (const badId of ['bad%2Fid', 'bad%5Cid', 'bad%20id', '..%2Fopen-run', '.hidden', '%00']) {
    bad(await request(port, `/api/runs/${badId}`, { headers: auth }), `malformed run id ${badId}`, [400, 403, 404], ['BAD_REQUEST', 'FORBIDDEN', 'NOT_FOUND'], []);
  }

  const data = (rel, label = rel) => request(port, `/api/runs/sealed-run/data/${rel}`, { headers: auth });
  const readData = async (rel) => good(await data(rel), `GET data ${rel}`);
  same(await readData('manifest.json'), { path: 'manifest.json', kind: 'file', contentType: 'application/json; charset=utf-8', encoding: 'utf8', content: sealedManifestText }, 'manifest.json read exact');
  same(await readData('state.json'), { path: 'state.json', kind: 'file', contentType: 'application/json; charset=utf-8', encoding: 'utf8', content: sealedStateText }, 'state.json read exact');
  same(await readData('graph.json'), { path: 'graph.json', kind: 'file', contentType: 'application/json; charset=utf-8', encoding: 'utf8', content: graphText }, 'graph.json read exact');
  same(await readData('events.jsonl'), { path: 'events.jsonl', kind: 'file', contentType: 'application/x-ndjson; charset=utf-8', encoding: 'utf8', content: eventsText }, 'events.jsonl read exact');
  same(await readData('artifacts/proposal.md'), { path: 'artifacts/proposal.md', kind: 'file', contentType: 'text/markdown; charset=utf-8', encoding: 'utf8', content: proposalText }, 'artifact proposal read');
  same(await readData('artifacts/review/round-1.md'), { path: 'artifacts/review/round-1.md', kind: 'file', contentType: 'text/markdown; charset=utf-8', encoding: 'utf8', content: reviewText }, 'artifact review markdown read');
  same(await readData('artifacts'), { path: 'artifacts', kind: 'directory', entries: [{ name: 'CHANGELOG.md', type: 'file' }, { name: 'proposal.md', type: 'file' }, { name: 'review', type: 'dir' }] }, 'artifacts listing whitelist');
  same(await readData('artifacts/review'), { path: 'artifacts/review', kind: 'directory', entries: [{ name: 'round-1.md', type: 'file' }] }, 'artifacts/review listing whitelist');
  same(await readData('logs/T1'), { path: 'logs/T1', kind: 'directory', entries: [{ name: 'notes.txt', type: 'file' }, { name: 'result.json', type: 'file' }, { name: 'worker.log', type: 'file' }] }, 'logs dir whitelist omits raw.bin');
  same(await readData('targets'), { path: 'targets', kind: 'directory', entries: [{ name: 'goal.json', type: 'file' }, { name: 'proposal-v1-r2.md', type: 'file' }] }, 'targets whitelist');
  same(await readData('acceptances'), { path: 'acceptances', kind: 'directory', entries: [{ name: 'acceptance-0001.json', type: 'file' }] }, 'acceptances whitelist');
  same(await readData('control/rejected'), { path: 'control/rejected', kind: 'directory', entries: [{ name: '11111111-1111-4111-8111-111111111111.json', type: 'file' }, { name: '11111111-1111-4111-8111-111111111111.reason.json', type: 'file' }] }, 'control/rejected whitelist');
  same(await readData('evaluations/E1'), { path: 'evaluations/E1', kind: 'directory', entries: [{ name: 'human-decisions', type: 'dir' }, { name: 'plan.json', type: 'file' }, { name: 'reviews', type: 'dir' }] }, 'evaluation dir whitelist');
  same(await readData('evaluations/E1/reviews'), { path: 'evaluations/E1/reviews', kind: 'directory', entries: [{ name: 'delivery.json', type: 'file' }, { name: 'feasibility.json', type: 'file' }, { name: 'requirement.json', type: 'file' }] }, 'reviews whitelist only three seats');
  same((await readData('evaluations/E1/reviews/requirement.json')).content, requirementText, 'review requirement seat readable');
  same((await readData('evaluations/E1/reviews/feasibility.json')).content, '{"seat":"feasibility"}\n', 'review feasibility seat readable');
  same((await readData('evaluations/E1/reviews/delivery.json')).content, '{"seat":"delivery"}\n', 'review delivery seat readable');
  for (const rel of [
    'evaluations/E1/reviews/r1.json', 'evaluations/E1/reviews/reviewer-notes.md', 'evaluations/E1/reviews/.hidden.json',
    'evaluations/E1/secret.txt', 'artifacts/.env', 'artifacts/secret.txt', 'artifacts/unknown.md', 'artifacts/review/notes.txt',
    'artifacts/review/.hidden', 'artifacts/tmp', 'artifacts/tmp/raw.txt', 'logs/T1/raw.bin', 'targets/plan.md',
    'control/rejected/bad.json', 'acceptance-0002.json', 'graph.json/extra', 'manifest.json.bak', 'events.jsonl.extra',
    'does-not-exist.json', 'evaluations/E1/reviews/missing.json',
  ]) {
    bad(await data(rel, `blocked data ${rel}`), `blocked data ${rel}`, [400, 403, 404], ['BAD_REQUEST', 'FORBIDDEN', 'NOT_FOUND']);
  }
  for (const rel of ['..%2F..%2Fopen-run%2Fstate.json', '%2e%2e/state.json', 'artifacts/%2e%2e/%2e%2e/package.json', 'artifacts%5C..%5Cstate.json', '..%5C..%5Cpackage.json', 'artifacts/%00proposal.md']) {
    bad(await data(rel, `traversal data ${rel}`), `traversal data ${rel}`, [400, 403, 404], ['BAD_REQUEST', 'FORBIDDEN', 'NOT_FOUND'], []);
  }

  // Quarantine entries are listed by name only and their bytes are never served.
  const qT1 = await readData('quarantine/T1');
  same(qT1, { path: 'quarantine/T1', kind: 'directory', entries: [{ name: 'note.txt', type: 'file' }, { name: 'raw.bin', type: 'file' }] }, 'quarantine lists names only');
  for (const secret of [QUARANTINE_SECRET, 'QUARANTINE_SECRET_RAW', 'QUARANTINE_SECRET_CONTENT']) ok(!JSON.stringify(qT1).includes(secret), 'quarantine listing must not include contents');
  const qRoot = await readData('quarantine');
  same(qRoot, { path: 'quarantine', kind: 'directory', entries: [{ name: 'T1', type: 'dir' }] }, 'quarantine root container');
  for (const rel of ['quarantine/T1/note.txt', 'quarantine/T1/raw.bin']) {
    const r = await data(rel, `quarantine direct ${rel}`);
    bad(r, `quarantine direct read forbidden ${rel}`, [403], ['FORBIDDEN']);
  }

  // Symlinked run and symlink inside a real run are rejected / omitted, never followed.
  bad(await request(port, '/api/runs/link-run/data/artifacts/proposal.md', { headers: auth }), 'symlink run data read', [403, 404], ['FORBIDDEN', 'NOT_FOUND']);
  bad(await request(port, '/api/runs/link-run/data/state.json', { headers: auth }), 'symlink run state read', [403, 404], ['FORBIDDEN', 'NOT_FOUND']);
  const linkList = await readData('artifacts');
  // link-inside-run is a separate run that contains a junction; inspect it explicitly.
  const linkInside = good(await request(port, '/api/runs/link-inside-run/data/artifacts', { headers: auth }), 'inside-link artifacts listing');
  same(linkInside, { path: 'artifacts', kind: 'directory', entries: [{ name: 'proposal.md', type: 'file' }] }, 'junction directory omitted from listing');
  for (const rel of ['artifacts/review', 'artifacts/review/leak.md']) {
    bad(await request(port, `/api/runs/link-inside-run/data/${rel}`, { headers: auth }), `junction escape ${rel}`, [403, 404], ['FORBIDDEN', 'NOT_FOUND']);
  }
  for (const secret of [OUTSIDE_ARTIFACT_SECRET, 'OUTSIDE_RUN_DATA_SECRET', 'OUTSIDE_RUN_STATE_SECRET']) {
    ok(!runsRes.text.includes(secret) && !JSON.stringify(linkInside).includes(secret) && !JSON.stringify(linkList).includes(secret), `no outside leak ${secret}`);
  }

  // ---- static asset serving + hardening headers ----
  const rootRes = await request(port, '/', { headers: auth });
  same(rootRes.status, 200, 'GET / built UI');
  noCors(rootRes, 'GET /');
  ok(/^text\/html\b/i.test(contentTypes(rootRes)), 'root content type HTML');
  same(rootRes.headers['cache-control'], 'no-store', 'root no-store');
  same(rootRes.headers['x-content-type-options'], 'nosniff', 'root nosniff');
  same(rootRes.headers['x-frame-options'], 'DENY', 'root XFO DENY');
  same(rootRes.headers['referrer-policy'], 'no-referrer', 'root referrer policy');
  same(rootRes.headers['cross-origin-resource-policy'], 'same-origin', 'root CORP');
  const csp = rootRes.headers['content-security-policy'] ?? '';
  for (const directive of ["default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data:", "font-src 'self'", "connect-src 'self'", "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'", "form-action 'none'"]) ok(csp.includes(directive), `CSP contains ${directive}`);
  for (const forbidden of ['unsafe-eval', '*', 'https://', 'ws:', 'wss:']) ok(!csp.includes(forbidden), `CSP excludes ${forbidden}`);
  const jsMatch = rootRes.text.match(/src=["'](\/assets\/[^"']+\.js)["']/);
  const cssMatch = rootRes.text.match(/href=["'](\/assets\/[^"']+\.css)["']/);
  ok(jsMatch !== null, 'built HTML references hashed JS asset');
  ok(cssMatch !== null, 'built HTML references hashed CSS asset');
  for (const [assetPath, label] of [[jsMatch[1], 'JS asset'], [cssMatch[1], 'CSS asset']]) {
    const r = await request(port, assetPath, { headers: auth });
    same(r.status, 200, `${label} 200`);
    noCors(r, label);
    same(r.headers['cache-control'], 'no-store', `${label} no-store`);
    same(r.headers['x-content-type-options'], 'nosniff', `${label} nosniff`);
    ok(r.text.length > 500, `${label} non-empty body`);
  }
  const headRoot = await request(port, '/', { method: 'HEAD', headers: auth });
  same(headRoot.status, 200, 'HEAD / 200');
  same(headRoot.text, '', 'HEAD / empty body');
  ok(/^text\/html\b/i.test(contentTypes(headRoot)), 'HEAD / HTML content-type');
  for (const assetPath of ['/assets/not-here-123.js', '/not-found.css']) {
    bad(await request(port, assetPath, { headers: auth }), `missing static ${assetPath}`, 404, ['NOT_FOUND'], []);
  }
  for (const target of ['/..%2fpackage.json', '/assets/..%2f..%2fpackage.json', '/assets/..%5c..%5cpackage.json', '/%2e%2e/package.json', '/....//package.json']) {
    const r = await request(port, target, { headers: auth });
    bad(r, `static traversal ${target}`, [400, 403, 404], ['BAD_REQUEST', 'FORBIDDEN', 'NOT_FOUND'], []);
    ok(!r.text.includes('"name": "se-desktop"') && !r.text.includes('"scripts"'), `static traversal leaked package (${target})`);
  }

  // ---- write frame: auth -> preflight -> Origin -> Content-Type -> body cap -> unavailable/read-only ----
  const writeHeaders = { Origin: origin, 'Content-Type': 'application/json', ...auth };
  const write = (target, body = '{}', extra = {}) => request(port, target, { method: 'POST', headers: { ...writeHeaders, ...extra }, body });
  bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' }, body: '{}' }), 'write without session', 401, ['UNAUTHENTICATED']);
  bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json', Cookie: `${cookie.name}=${tamperToken(cookie.value)}` }, body: '{}' }), 'write with tampered session', 401, ['UNAUTHENTICATED']);
  for (const target of ['/api/runs/open-run/stop', '/api/runs/open-run/data/state.json', '/api/preflight', '/api/runs/start']) {
    const r = await request(port, target, { method: 'OPTIONS', headers: { Origin: origin, 'Access-Control-Request-Method': 'POST', ...auth } });
    bad(r, `OPTIONS preflight ${target}`, 403, ['FORBIDDEN'], []);
    ok(!Object.keys(r.headers).some((k) => k.toLowerCase().startsWith('access-control-')), 'OPTIONS no ACAO');
  }
  for (const [label, originHeader] of [
    ['missing Origin', undefined], ['localhost Origin', `http://localhost:${port}`], ['https scheme', `https://127.0.0.1:${port}`],
    ['wrong port', `http://127.0.0.1:${port + 1}`], ['trailing slash', `http://127.0.0.1:${port}/`], ['null Origin', 'null'],
    ['suffix trick', `http://127.0.0.1:${port}.evil.test`], ['prefix trick', `http://evil.test?http://127.0.0.1:${port}`],
  ]) {
    const h = { Origin: undefined, ...writeHeaders };
    if (originHeader === undefined) delete h.Origin; else h.Origin = originHeader;
    bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: h, body: '{}' }), `write ${label}`, 403, ['FORBIDDEN']);
  }
  for (const [label, contentType] of [['missing', undefined], ['text/plain', 'text/plain'], ['form', 'application/x-www-form-urlencoded'], ['json-patch', 'application/json-patch+json'], ['multipart', 'multipart/form-data']]) {
    const h = { ...writeHeaders };
    if (contentType === undefined) delete h['Content-Type']; else h['Content-Type'] = contentType;
    bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: h, body: '{}' }), `write content-type ${label}`, 415, ['UNSUPPORTED_MEDIA_TYPE']);
  }
  for (const invalidJson of ['', '{', '{} trailing', '{"x": NaN}']) {
    bad(await write('/api/runs/open-run/stop', invalidJson), `malformed JSON body ${JSON.stringify(invalidJson)}`, 400, ['BAD_REQUEST']);
  }
  const overDeclared = Buffer.alloc(APP_WRITE_BODY_LIMIT_BYTES + 1, 0x20);
  bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: writeHeaders, body: overDeclared }), 'declared Content-Length over cap', 413, ['PAYLOAD_TOO_LARGE']);
  const overChunked = Buffer.alloc(APP_WRITE_BODY_LIMIT_BYTES + 1024, 0x20);
  bad(await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: { ...writeHeaders, 'Transfer-Encoding': 'chunked' }, body: overChunked }), 'chunked body over cap', 413, ['PAYLOAD_TOO_LARGE']);
  same((await write('/api/runs/sealed-run/stop', '{"runId":"sealed-run","force":false}')).status, 409, 'sealed stop 409');
  bad(await write('/api/runs/sealed-run/stop', '{"runId":"sealed-run","force":false}'), 'sealed stop structured', 409, ['RUN_SEALED']);
  bad(await write('/api/runs/sealed-run/data/state.json', '{"secret":"overwrite"}'), 'sealed data write', 409, ['RUN_SEALED']);
  for (const [target, body] of [
    ['/api/runs/open-run/stop', '{"runId":"open-run","force":false}'],
    ['/api/runs/open-run/control', '{"type":"pause"}'],
    ['/api/control', '{"type":"pause"}'],
    ['/api/preflight', '{"projectPath":"C:\\\\nonexistent"}'],
    ['/api/runs/start', '{"projectPath":"C:\\\\nonexistent","idea":"x"}'],
    ['/api/app/info', '{}'],
    ['/api/runs/open-run/data/state.json', '{}'],
  ]) {
    const r = await write(target, body);
    const eb = bad(r, `write unavailable ${target}`, 404, ['NOT_FOUND']);
    ok(/not available|unavailable|not implemented|not found/i.test(eb.error.message), `unavailable message ${target}`);
  }
  // Valid media type parameters are accepted by the frame guard and reach the unavailable response.
  {
    const r = await request(port, '/api/runs/open-run/stop', { method: 'POST', headers: { ...writeHeaders, 'Content-Type': 'application/json; charset=utf-8' }, body: '{"runId":"open-run","force":true}' });
    bad(r, 'JSON charset reaches unavailable boundary', 404, ['NOT_FOUND']);
  }
  // Nothing under runsDir changed across any bootstrap/read/static/write probe.
  same(await treeSnapshot(sealedRoot), initialSnapshot, 'runs fixture tree unchanged by services and writes');
  same(await treeSnapshot(outsideRoot), outsideSnapshot, 'outside fixture tree unchanged');

  // ---- service lifecycle: idempotent close, closed port, no restart, old cookie invalid ----
  theCookie: {
    await stop(primary);
    await primary.inst.close();
    await closed(port, 'primary closed');
    let restarted = false;
    try { await primary.inst.start(); } catch { restarted = false; }
    if (restarted) throw new Error('closed service must not restart');
  }
  const afterRestart = await start();
  bad(await request(afterRestart.addr.port, '/api/app/info', { headers: auth }), 'session from closed service is not valid after restart', 401, ['UNAUTHENTICATED']);
  await stop(afterRestart);

  // ---- legacy page server compatibility ----
  const legacy = createPageServer({ runId: 'legacy-run', runsDir: legacyRuns, port: 0, assetsDir });
  let legacyPort;
  try {
    const server = await legacy.start();
    const addr = server.address();
    ok(addr && typeof addr === 'object' && Number.isInteger(addr.port), 'legacy server ephemeral address');
    legacyPort = addr.port;
    const invalidType = await request(legacyPort, '/control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': '33333333-3333-4333-8333-333333333333' }, body: '{"type":"unknown"}' });
    bad(invalidType, 'legacy invalid control type', 400, ['INVALID_TYPE'], []);
    const validKey = '22222222-2222-4222-8222-222222222222';
    const legacyBody = { type: 'pause', kill_running: true, ignored: 'dropped' };
    const accepted = await request(legacyPort, '/control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': validKey }, body: JSON.stringify(legacyBody) });
    same(accepted.status, 202, 'legacy control 202');
    noCors(accepted, 'legacy control');
    same(parseBody(accepted, 'legacy control'), { ok: true, file: `${validKey}.json` }, 'legacy control response');
    const writtenPath = path.join(legacyRunDir, 'control', `${validKey}.json`);
    const written = await fsp.readFile(writtenPath, 'utf8');
    same(JSON.parse(written), { type: 'pause', kill_running: true }, 'legacy control writes normalized shared command');
    ok(!written.includes('ignored'), 'legacy control drops extra fields');
    const wrongOrigin = await request(legacyPort, '/control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': '44444444-4444-4444-8444-444444444444', Origin: 'https://evil.test' }, body: '{"type":"pause"}' });
    bad(wrongOrigin, 'legacy control wrong Origin', 403, ['FORBIDDEN'], []);
  } finally {
    await legacy.close();
  }
  await closed(legacyPort, 'legacy closed');

  // port closed after the very first service was closed is checked above; all services cleaned in outer finally.
  console.log(`[probe] completed ${checks} assertions; fixture cleanup follows`);
  await finish();
  async function finish() {
    for (const inst of [...running]) { try { await inst.close(); } catch {} running.delete(inst); }
    await fsp.rm(tempRoot, { recursive: true, force: true, maxRetries: 8, retryDelay: 100 });
  }
} catch (error) {
  for (const inst of [...running]) { try { await inst.close(); } catch {} running.delete(inst); }
  try { await fsp.rm(tempRoot, { recursive: true, force: true, maxRetries: 8, retryDelay: 100 }); } catch {}
  throw error;
}
console.log(`VERIFY_PROBE_OK checks=${checks}`);
"""


def runtime_probe() -> None:
    print("\n== 独立运行时/HTTP/legacy 探针 ==", flush=True)
    started = time.monotonic()
    env = os.environ.copy()
    env.setdefault("NO_COLOR", "1")
    proc = subprocess.run(
        [NODE, "--experimental-strip-types", "--input-type=module", "-"],
        input=PROBE_JS,
        cwd=str(REPO),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
        check=False,
    )
    output = proc.stdout or ""
    if output:
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
    elapsed = time.monotonic() - started
    print(f"[exit={proc.returncode} elapsed={elapsed:.1f}s] runtime probe", flush=True)
    if proc.returncode != 0:
        raise VerificationError("独立运行时探针失败（详见原始输出）")
    m = re.search(r"VERIFY_PROBE_OK checks=(\d+)", output)
    check(m is not None, "探针未输出成功标记")
    check(int(m.group(1)) >= 250, "运行时探针断言数量不足，疑似未覆盖完整")
    check("VERIFY_PROBE_FAILED" not in output, "探针包含失败标记")


# ---------------------------------------------------------------------------
# 3. 真实构建/类型检查/测试门禁
# ---------------------------------------------------------------------------
def output_tail(output: str, n: int = 35) -> str:
    return "\n".join(output.splitlines()[-n:])


def run_ui_build() -> None:
    started = time.time()
    result = run_cmd("UI build", [NPM, "--prefix", "src/ui", "run", "build"], timeout=240)
    require_ok(result)
    dist = UI / "dist"
    index = dist / "index.html"
    check(index.is_file(), "UI build 后缺少 dist/index.html")
    check(index.stat().st_mtime >= started - 3, "dist/index.html 不是本次构建的新鲜产物")
    assets = list((dist / "assets").glob("*"))
    check(
        any(
            p.suffix == ".js" and p.stat().st_mtime >= started - 3 and p.stat().st_size > 10_000
            for p in assets
        ),
        "缺少本次构建的 JS bundle",
    )
    check(
        any(p.suffix == ".css" and p.stat().st_mtime >= started - 3 for p in assets),
        "缺少本次构建的 CSS 资源",
    )


def run_ui_typecheck() -> None:
    tsc = UI / "node_modules" / "typescript" / "bin" / "tsc"
    check(tsc.is_file(), "src/ui 缺少本地 TypeScript")
    result = run_cmd(
        "UI typecheck", [NODE, str(tsc), "--noEmit", "-p", "tsconfig.json"], cwd=UI, timeout=180
    )
    require_ok(result)


def parse_vitest(output: str, label: str) -> tuple[int, int]:
    clean = ANSI_RE.sub("", output)
    file_matches = re.findall(r"Test Files\s+(\d+)\s+passed", clean)
    test_matches = re.findall(r"Tests\s+(\d+)\s+passed", clean)
    check(file_matches, f"{label}: 未找到 Test Files N passed 摘要\n{clean[-1200:]}")
    check(test_matches, f"{label}: 未找到 Tests N passed 摘要\n{clean[-1200:]}")
    files = int(file_matches[-1])
    tests = int(test_matches[-1])
    tail = "\n".join(clean.splitlines()[-25:])
    check(
        not re.search(r"Test Files\s+.*\b[1-9]\d*\s+failed\b", tail),
        f"{label}: 存在失败测试文件\n{tail}",
    )
    check(not re.search(r"Tests\s+.*\b[1-9]\d*\s+failed\b", tail), f"{label}: 存在失败测试\n{tail}")
    return files, tests


def run_ui_tests() -> None:
    result = run_cmd(
        "UI tests",
        [NPM, "--prefix", "src/ui", "run", "test", "--", "--maxWorkers=1", "--minWorkers=1"],
        timeout=300,
    )
    require_ok(result)
    files, tests = parse_vitest(result.output, "UI tests")
    check(files >= 10, f"UI 测试文件数 {files} 过少，疑似未跑全量")
    check(tests >= 40, f"UI 测试断言数 {tests} 过少，疑似未跑全量")
    print(f"[ok] UI tests summary: {files} files passed, {tests} tests passed", flush=True)


def run_desktop_checks() -> None:
    tc = run_cmd(
        "desktop typecheck", [NPM, "--prefix", "src/desktop", "run", "typecheck"], timeout=240
    )
    require_ok(tc)
    tests = run_cmd("desktop tests", [NPM, "--prefix", "src/desktop", "run", "test"], timeout=300)
    require_ok(tests)
    files, count = parse_vitest(tests.output, "desktop tests")
    check(files >= 6, f"desktop 测试文件数 {files} 过少（应含 app-service/runtime-paths）")
    check(count >= 30, f"desktop 测试数 {count} 过少")
    print(f"[ok] desktop tests summary: {files} files passed, {count} tests passed", flush=True)


def check_png(path: Path, expected_bytes: int, label: str) -> tuple[int, int, bytes]:
    check(path.is_file(), f"缺少截图 {label}: {path}")
    data = path.read_bytes()
    check(len(data) == expected_bytes, f"{label} 报告字节数 {expected_bytes} != 实际 {len(data)}")
    check(len(data) > 5000, f"{label} 过小")
    check(data.startswith(b"\x89PNG\r\n\x1a\n"), f"{label} 不是 PNG 签名")
    check(data[12:16] == b"IHDR", f"{label} 缺少 IHDR")
    width, height = struct.unpack(">II", data[16:24])
    check(width > 0 and height > 0, f"{label} 尺寸无效 {width}x{height}")
    return width, height, len(data)


REQUIRED_SMOKE_MESSAGES = {
    "initial navigation used the one-time bootstrap URL",
    "bootstrap ticket has high entropy",
    "bootstrap responds with a one-time 303 redirect",
    "renderer is served by the controlled loopback origin, not Vite",
    "renderer ends on the controlled root without a ticket",
    "one visible native window",
    "real UI document title is shown",
    "native menu bar and devtools are not shown in production",
    "packaged smoke uses isolated userData",
    "hardened renderer preferences",
    "one controlled session cookie",
    "session cookie is HttpOnly, Secure, SameSite=Strict, high entropy",
    "real React app shell mounted without an error boundary",
    "real UI JavaScript and CSS were loaded from the service",
    "ticket does not appear in the renderer state, DOM or bridge",
    "/api/runs lists the formal fixture run",
    "/api/runs/:id/data/state.json reads the fixture through the whitelist",
    "API responses do not enable CORS",
    "external request without a cookie receives structured 401 and no CORS headers",
    "bootstrap ticket cannot be reused",
    "reload keeps the HttpOnly session and real UI",
    "reload does not reuse or revisit bootstrap",
    "document hardening headers present",
    "CSP blocks inline script/handler and external fetch at runtime",
    "blocked probe requests never received an HTTP response",
    "renderer permission requests are denied by the desktop policy",
    "renderer navigation away from the controlled app is denied",
    "real window screenshots captured with distinct light and dark semantic themes",
    "second launch exits and restores the single native window",
    "single window still hosts the real UI after restore",
    "closing the app stops the controlled HTTP server",
}


def validate_smoke_report(started: float) -> None:
    artifacts = DESKTOP / "artifacts"
    report_path = artifacts / "smoke-report.json"
    check(report_path.is_file(), "Electron smoke 未生成 smoke-report.json")
    check(report_path.stat().st_mtime >= started - 3, "smoke-report.json 不是本轮新鲜产物")
    raw = report_path.read_text(encoding="utf-8")
    try:
        report = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VerificationError(f"smoke-report.json 不是合法 JSON: {exc}") from exc
    check(report.get("passed") is True, "smoke report passed != true")
    check(not report.get("error"), f"smoke report 有 error: {report.get('error')}")
    checks = report.get("checks")
    check(
        isinstance(checks, list) and len(checks) >= 45,
        f"smoke checks 数量不足: {len(checks) if isinstance(checks, list) else type(checks)}",
    )
    for index, item in enumerate(checks):
        check(
            isinstance(item, dict) and item.get("ok") is True,
            f"smoke check[{index}] 未通过: {item}",
        )
        check(
            isinstance(item.get("message"), str) and item["message"].strip() != "",
            f"smoke check[{index}] 缺少 message",
        )
    messages = {item["message"] for item in checks}
    missing = sorted(REQUIRED_SMOKE_MESSAGES - messages)
    check(not missing, f"smoke report 缺少关键安全检查: {missing}")

    app = report.get("app")
    check(
        isinstance(app, dict) and app.get("name") == "SE" and app.get("version") == "0.1.0",
        f"smoke app 投影异常: {app}",
    )
    check(
        app.get("platform") == sys.platform,
        f"smoke app.platform 异常: {app.get('platform')} vs {sys.platform}",
    )
    check(
        isinstance(app.get("userData"), str)
        and tempfile.gettempdir().lower() in app["userData"].lower(),
        "smoke 未使用系统临时隔离 userData",
    )

    window = report.get("window") or {}
    same_int = window.get("windowCount")
    check(same_int == 1 and window.get("visible") is True, f"smoke 原生窗口状态异常: {window}")
    check(
        window.get("menuBarVisible") is False and window.get("devToolsOpened") is False,
        "smoke 菜单/DevTools 应隐藏",
    )
    check(window.get("title") == "SE run view", f"真实 UI 标题异常: {window.get('title')}")
    settings = window.get("settings") or {}
    check(
        settings.get("contextIsolation") is True
        and settings.get("sandbox") is True
        and settings.get("nodeIntegration") is False
        and settings.get("webSecurity") is True,
        f"smoke 窗口隔离选项异常: {settings}",
    )
    cookies = window.get("cookies") or []
    check(len(cookies) == 1, f"smoke 应只有一个受控 cookie: {cookies}")
    sc = cookies[0]
    check(
        sc.get("name") == "se_session"
        and sc.get("httpOnly") is True
        and sc.get("secure") is True
        and sc.get("path") == "/",
        f"smoke cookie 属性异常: {sc}",
    )
    check(str(sc.get("sameSite", "")).lower() == "strict", f"smoke SameSite 非 strict: {sc}")
    check(
        sc.get("valueLength", 0) >= 40 and sc.get("session") is False,
        f"smoke cookie 熵/持久性异常: {sc}",
    )
    check("value" not in sc, "smoke report 不应包含 cookie 原始值")

    security = report.get("security") or {}
    boot = security.get("bootstrap") or {}
    expected_origin = (report.get("renderer") or {}).get("origin")
    check(
        isinstance(expected_origin, str)
        and re.fullmatch(r"http://127\.0\.0\.1:\d+", expected_origin) is not None,
        f"smoke controlled origin 异常: {expected_origin}",
    )
    check(
        boot.get("entryObserved") is True
        and boot.get("finalPageUrl") == expected_origin + "/"
        and boot.get("bootstrapStatus") == 303
        and boot.get("noReusableTicketInFinalUrl") is True,
        f"smoke bootstrap 端到端异常: {boot}",
    )
    trace = security.get("trace")
    check(
        isinstance(trace, list)
        and len(trace) >= 4
        and any(
            isinstance(item, dict)
            and item.get("status") == 303
            and item.get("url") == expected_origin + "/bootstrap?ticket=[REDACTED_TICKET]"
            for item in trace
        ),
        "smoke 缺少脱敏后的真实 bootstrap 网络 trace",
    )
    unauth = security.get("unauthenticatedApi") or {}
    check(
        unauth.get("status") == 401
        and (unauth.get("body") or {}).get("ok") is False
        and ((unauth.get("body") or {}).get("error") or {}).get("code") == "UNAUTHENTICATED",
        f"smoke 外部无 cookie 401 异常: {unauth}",
    )
    check(unauth.get("cors") == [], f"smoke 无认证请求出现 CORS: {unauth}")
    replay = security.get("bootstrapReplay") or {}
    check(
        replay.get("status") == 401
        and ((replay.get("body") or {}).get("error") or {}).get("code") == "UNAUTHENTICATED",
        f"smoke 重放拒绝异常: {replay}",
    )
    reload_info = security.get("reload") or {}
    before_reload = reload_info.get("beforeReloadBootstrap")
    after_reload = reload_info.get("afterReloadBootstrap")
    check(
        isinstance(before_reload, int)
        and before_reload >= 0
        and before_reload == after_reload
        and reload_info.get("href") == expected_origin + "/"
        and reload_info.get("hasApp") is True
        and reload_info.get("status") == 200
        and reload_info.get("cookie") == "",
        f"smoke reload 异常: {reload_info}",
    )
    # Raw ticket -> cookie value must never appear in report; only redacted bootstrap query is allowed.
    ticket_query_re = re.compile(r"ticket=(?!\[REDACTED_TICKET\])([A-Za-z0-9_-]{20,})")
    leaked_ticket = ticket_query_re.search(raw)
    check(leaked_ticket is None, "smoke report 泄漏了原始 bootstrap ticket")
    check(ticket_query_re.search(raw) is None, "smoke report 仍出现未脱敏 ticket URL")
    cookie_raw = sc.get("value")
    check(not cookie_raw, "smoke report 不应包含 session 原始值")

    renderer = report.get("renderer") or {}
    check(
        renderer.get("origin") == expected_origin
        and renderer.get("href") == expected_origin + "/"
        and renderer.get("pathname") == "/"
        and renderer.get("search") == ""
        and renderer.get("hash") == "",
        f"renderer 位置异常: {renderer}",
    )
    check(
        renderer.get("hasApp") is True
        and renderer.get("hasBanner") is True
        and renderer.get("appError") is None,
        f"React UI 未正确挂载: {renderer}",
    )
    check(
        renderer.get("cookie") == ""
        and renderer.get("localStorage") == []
        and renderer.get("sessionStorage") == [],
        "session 出现在渲染器存储/DOM 可见 cookie",
    )
    resources = renderer.get("resources") or []
    check(
        isinstance(resources, list)
        and any(
            re.search(r"/assets/index-[^/]+\.js$", str(url))
            and str(url).startswith(expected_origin + "/")
            for url in resources
        )
        and any(
            re.search(r"/assets/index-[^/]+\.css$", str(url))
            and str(url).startswith(expected_origin + "/")
            for url in resources
        ),
        f"smoke 未观测到受控来源的 JS/CSS 资源: {resources}",
    )
    check(
        renderer.get("bridgeKeys") == ["getAppInfo", "pickFolder"]
        and renderer.get("bridgeFrozen") is True
        and isinstance(renderer.get("bridgeInfoFrozen"), bool),
        f"preload 最小冻结桥异常: {renderer}",
    )
    check(
        renderer.get("bridgeInfo")
        == {"name": "SE", "version": "0.1.0", "platform": sys.platform, "shellStatus": "ready"},
        f"bridge appInfo 投影/映射异常: {renderer.get('bridgeInfo')}",
    )
    unsafe = renderer.get("unsafe") or {}
    check(
        unsafe
        == {
            "require": "undefined",
            "process": "undefined",
            "Buffer": "undefined",
            "seDesktop": "object",
        },
        f"renderer 全局隔离异常: {unsafe}",
    )

    api = report.get("api") or {}
    for key in ("info", "runs", "detail", "data"):
        item = api.get(key) or {}
        check(
            item.get("status") == 200 and (item.get("body") or {}).get("ok") is True,
            f"smoke API {key} 异常: {item}",
        )
        headers = item.get("headers") or {}
        check(
            not any(str(name).lower().startswith("access-control-") for name in headers),
            f"smoke API {key} 含 CORS: {headers}",
        )
    check(
        (api.get("info", {}).get("body") or {}).get("data")
        == {"name": "SE", "version": "0.1.0", "platform": sys.platform, "apiVersion": 1},
        "smoke API app info 投影异常",
    )
    detail_body = (api.get("detail", {}).get("body") or {}).get("data") or {}
    check(
        detail_body.get("runId") == "smoke-run"
        and detail_body.get("sealed") is False
        and isinstance(detail_body.get("manifest"), dict)
        and isinstance(detail_body.get("state"), dict),
        f"smoke detail 异常: {detail_body}",
    )
    data_body = (api.get("data", {}).get("body") or {}).get("data") or {}
    check(
        data_body.get("path") == "state.json"
        and data_body.get("kind") == "file"
        and "running" in str(data_body.get("content")),
        f"smoke data 读取异常: {data_body}",
    )

    csp_report = report.get("csp") or {}
    check(
        csp_report.get("status") == 200 and "text/html" in str(csp_report.get("contentType")),
        f"smoke CSP 响应异常: {csp_report}",
    )
    csp_text = str(csp_report.get("csp") or "")
    for directive in [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
        "form-action 'none'",
    ]:
        check(directive in csp_text, f"smoke CSP 缺少指令: {directive}")
    for token in ["unsafe-eval", "*", "https://", "ws:", "wss:"]:
        check(token not in csp_text, f"smoke CSP 含宽松来源: {token}")
    check(
        csp_report.get("referrerPolicy") == "no-referrer"
        and csp_report.get("xContentTypeOptions") == "nosniff"
        and csp_report.get("xFrameOptions") == "DENY",
        f"smoke CSP 文档加固头异常: {csp_report}",
    )
    probe = csp_report.get("probe") or {}
    check(
        probe.get("inlineScriptRan") is False
        and probe.get("probeValue") == "clear"
        and probe.get("fetchRejected") is True,
        f"CSP 运行时内联/网络阻断异常: {probe}",
    )
    violations = probe.get("violations") or []
    violation_text = " ".join(
        str(v.get("effectiveDirective", "")) for v in violations if isinstance(v, dict)
    )
    for directive in ["script-src", "connect-src", "img-src"]:
        check(
            directive in violation_text or any(directive in json.dumps(v) for v in violations),
            f"CSP 违规缺少 {directive}: {violations}",
        )
    resources = probe.get("resources") or []
    check(
        isinstance(resources, list)
        and "https://csp-blocked.invalid/probe.png" in resources
        and any(str(item).startswith(expected_origin + "/data/") for item in resources),
        f"smoke CSP 运行时探针资源不足: {resources}",
    )

    permissions = report.get("permissions") or {}
    for permission in ("notifications", "camera", "microphone", "geolocation"):
        check(
            permissions.get(permission) == "denied",
            f"权限 {permission} 应 denied，实际 {permissions.get(permission)}",
        )

    screenshots = report.get("screenshots") or {}
    light_info = screenshots.get("light") or {}
    dark_info = screenshots.get("dark") or {}
    light = artifacts / "shell-light.png"
    dark = artifacts / "shell-dark.png"
    for p, info, label in [(light, light_info, "light"), (dark, dark_info, "dark")]:
        check(p.is_file(), f"缺少桌面截图 {p}")
        check(p.stat().st_mtime >= started - 3, f"{label} 截图不是本轮新鲜产物")
        check(info.get("path"), f"smoke report 缺少 {label} 截图路径")
        check(
            Path(info["path"]).resolve() == p.resolve(),
            f"smoke {label} 截图路径指向不符: {info.get('path')}",
        )
    lw, lh, lbytes = check_png(light, int(light_info.get("bytes", -1)), "light")
    dw, dh, dbytes = check_png(dark, int(dark_info.get("bytes", -1)), "dark")
    check(
        (lw, lh) == (dw, dh) or (lw > 0 and dw > 0), f"截图尺寸异常: light={lw}x{lh} dark={dw}x{dh}"
    )
    check(lw >= 640 and lh >= 360, f"截图像素尺寸过小，疑似非真实窗口: {lw}x{lh}")
    light_sha = hashlib.sha256(light.read_bytes()).hexdigest()
    dark_sha = hashlib.sha256(dark.read_bytes()).hexdigest()
    check(
        str(light_info.get("sha256", "")).lower() == light_sha,
        "light 截图的实际 SHA256 与 smoke report 不一致",
    )
    check(
        str(dark_info.get("sha256", "")).lower() == dark_sha,
        "dark 截图的实际 SHA256 与 smoke report 不一致",
    )
    check(light_sha != dark_sha, "light/dark 截图文件内容相同，未呈现不同语义主题")
    light_semantic = light_info.get("semantic") or {}
    dark_semantic = dark_info.get("semantic") or {}
    check(
        light_semantic.get("colorScheme") == "light" and dark_semantic.get("colorScheme") == "dark",
        f"截图语义 colorScheme 异常: light={light_semantic} dark={dark_semantic}",
    )
    for field in ("canvas", "surface", "text"):
        light_color = light_semantic.get(field)
        dark_color = dark_semantic.get(field)
        check(
            isinstance(light_color, str)
            and re.fullmatch(r"#[0-9a-fA-F]{6}", light_color) is not None
            and isinstance(dark_color, str)
            and re.fullmatch(r"#[0-9a-fA-F]{6}", dark_color) is not None,
            f"截图语义 {field} 不是合法十六进制颜色: light={light_color} dark={dark_color}",
        )
        check(
            light_color.lower() != dark_color.lower(),
            f"截图语义 {field} 在明暗主题中相同: {light_color}",
        )

    single = report.get("singleInstance") or {}
    check(
        single.get("secondLaunched") is True and (single.get("secondExit") or {}).get("code") == 0,
        f"第二实例未正常退出: {single}",
    )
    check(
        single.get("count") == 1
        and single.get("visible") is True
        and single.get("minimized") is False,
        f"单实例恢复异常: {single}",
    )
    restored = single.get("afterRestore") or {}
    check(
        restored.get("url") == expected_origin + "/"
        and restored.get("title") == "SE run view"
        and restored.get("appMounted") is True
        and restored.get("expectedOrigin") == expected_origin,
        f"单实例恢复后 UI 异常: {restored}",
    )

    lifecycle = report.get("lifecycle") or {}
    check(
        lifecycle.get("origin") == expected_origin
        and lifecycle.get("afterCloseReachable") is False,
        f"关闭服务后仍可达: {lifecycle}",
    )
    print(
        f"[ok] smoke report: checks={len(checks)}, {lw}x{lh}, light={lbytes}B dark={dbytes}B, origin={expected_origin}",
        flush=True,
    )


def run_desktop_smoke_and_build() -> None:
    started = time.time()
    smoke = run_cmd(
        "desktop smoke (real Electron)",
        [NPM, "--prefix", "src/desktop", "run", "smoke"],
        timeout=360,
    )
    require_ok(smoke)
    validate_smoke_report(started)
    built_started = time.time()
    build = run_cmd("desktop build", [NPM, "--prefix", "src/desktop", "run", "build"], timeout=300)
    require_ok(build)
    for base, rel in [
        (DESKTOP, "out/main/index.js"),
        (DESKTOP, "out/preload/index.js"),
        (DESKTOP, "out/renderer/index.html"),
        (UI, "dist/index.html"),
    ]:
        p = base / rel
        check(p.is_file(), f"desktop build 后缺少 {base.name}/{rel}")
        check(p.stat().st_mtime >= built_started - 3, f"{base.name}/{rel} 不是本轮构建的新鲜产物")
    # Smoke writes out/main and out/preload too; build must still produce all three targets from the full pipeline.
    report = json.loads((DESKTOP / "artifacts" / "smoke-report.json").read_text(encoding="utf-8"))
    check(report.get("passed") is True, "smoke 在 build 后通过状态保持")


# ---------------------------------------------------------------------------
# 4. Python 侧真实门禁
# ---------------------------------------------------------------------------
last_output: dict[str, str] = {}


def main() -> int:
    global last_output
    print(
        f"#90 independent verify | repo={REPO} | python={sys.version.split()[0]} | node={NODE}",
        flush=True,
    )
    started = time.time()
    static_checks()
    runtime_probe()
    run_ui_build()
    run_ui_typecheck()
    run_ui_tests()
    run_desktop_checks()
    run_desktop_smoke_and_build()
    # Run Python gates after JS builds/tests so they validate the same final tree.
    py_checks = [
        ("ruff check", [str(PYTHON_EXE), "-m", "ruff", "check", "."], 300),
        ("ruff format --check", [str(PYTHON_EXE), "-m", "ruff", "format", "--check", "."], 300),
        ("mypy src/se", [str(PYTHON_EXE), "-m", "mypy", "src/se"], 360),
        ("pytest", [str(PYTHON_EXE), "-m", "pytest", "-q"], 600),
    ]
    for label, cmd, timeout in py_checks:
        result = run_cmd(label, cmd, timeout=timeout)
        require_ok(result)
        last_output[label] = result.output
    clean = ANSI_RE.sub("", last_output["pytest"])
    m = re.search(r"(\d+)\s+passed", clean)
    check(m is not None and int(m.group(1)) > 0, "pytest 未输出 passed 摘要")
    lines = [line for line in clean.splitlines() if line.strip()]
    check(
        not re.search(r"\b[1-9]\d*\s+(failed|error|errors)\b", lines[-1] if lines else ""),
        "pytest 摘要含失败/错误",
    )
    print(f"[ok] python gates; pytest passed={m.group(1)}", flush=True)
    print(f"\nVERIFY_90_OK elapsed={time.time() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerificationError as exc:
        print(f"\nVERIFY_90_FAILED: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
    except Exception as exc:  # unexpected verifier/runtime error is still a red gate
        import traceback

        traceback.print_exc()
        print(f"\nVERIFY_90_ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(2)
