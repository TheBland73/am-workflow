#!/usr/bin/env python3
"""#157e 独立验收（D-098）：只读用量面板 + 当前 UI 模块/服务接线。

PR #178 集成后，用量面板不再是 ``src/ui/src/main.tsx`` 的单文件页；它是
``modules/usage`` 注册到 ``workbenchRunModules`` 的独立 run 模块。本脚本保留
原验收的用户可观察目标，并检查最终接线：

A. 源代码：usage 模块含契约字段/文案、形状守卫、ErrorBoundary、只读约束；
   模块注册于当前 workbenchRunModules；页面服务与浏览器共享只读白名单。
B. ``npm --prefix src/ui run build`` 成功，lazy build 的 dist 资产含面板文案。
C. 旧 ``/data/usage.json|.jsonl`` 只读兼容路由：真实页面服务返回 200/no-store、
   字节一致，缺失 404，穿越/点文件/project/control 拒绝规则不变。
D. 新 run-data 端口：真实 ``createAppService`` 启动并要求本地 session；无 cookie
   为 401，持有 cookie 才读到 file 信封；usage.json/jsonl 白名单、缺失、隐藏文件
   与 project 拒绝均通过真实 HTTP 观察，不直调内部读取函数。
E. 真实组件/服务测试（jsdom）验证面板显示、只读请求、空态、坏形状/网络隔离与
   重试；运行 tests/e2e/test_usage_ui.py 和既有 tests/e2e/ui 回归。
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

UI_DIR = H.REPO / "src" / "ui"
SERVER = UI_DIR / "server" / "index.ts"
RUN_ACCESS = UI_DIR / "server" / "run-access.ts"
RUN_PATHS = UI_DIR / "src" / "core" / "run" / "paths.ts"
MODULES_INDEX = UI_DIR / "src" / "modules" / "index.ts"
USAGE_JS = UI_DIR / "src" / "usage.js"
USAGE_MODULE = UI_DIR / "src" / "modules" / "usage"
USAGE_SOURCES = (
    USAGE_MODULE / "manifest.ts",
    USAGE_MODULE / "model.ts",
    USAGE_MODULE / "UsageView.tsx",
    USAGE_MODULE / "usage.css",
)
RUN_ID = "20260101T000000000000Z-157e0001"
RUN_ID_NOUSAGE = "20260101T000000000000Z-157enousage"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _node_command() -> list[str]:
    node = shutil.which("node")
    H.check(node is not None, "需要 node（页面服务 e2e 不得跳过）")
    assert node is not None
    version = subprocess.run(
        [node, "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.\d+", version)
    H.check(match is not None, f"无法识别 node 版本：{version}")
    assert match is not None
    major, minor = int(match.group(1)), int(match.group(2))
    H.check(
        major > 22 or (major == 22 and minor >= 6),
        f"node >= 22.6 才能跑 TS 页面服务，当前 {version}",
    )
    command = [node]
    if (major == 22 and minor < 18) or (major == 23 and minor < 6):
        command.append("--experimental-strip-types")
    return command


def _http_get(base: str, path: str) -> tuple[int, bytes, dict[str, str]]:
    request = urllib.request.Request(base + path, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            headers = {key.lower(): value for key, value in response.headers.items()}
            return response.status, response.read(), headers
    except urllib.error.HTTPError as error:
        headers = {key.lower(): value for key, value in error.headers.items()}
        return error.code, error.read(), headers


class _PageServer:
    def __init__(self, process: subprocess.Popen[str], base: str) -> None:
        self.process = process
        self.base = base

    def get(self, path: str) -> tuple[int, bytes, dict[str, str]]:
        return _http_get(self.base, path)

    def stop(self) -> None:
        process = self.process
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()


def _start_server(run_root: Path, run_id: str, work: Path) -> _PageServer:
    """Start the real legacy page server on a free loopback port and wait until ready.

    Retries on a lost port race / transient startup contention (the Lead and
    the verify suite may run page-server tests at the same time).
    """
    process: subprocess.Popen[str] | None = None
    base = ""
    last_err = ""
    for attempt in range(5):
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(
            _node_command()
            + [str(SERVER), "--run", run_id, "--runs-dir", str(run_root), "--port", str(port)],
            cwd=str(UI_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                status, _body, _headers = _http_get(base, "/data/state.json")
                if status == 200:
                    return _PageServer(process, base)
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            time.sleep(0.1)
        if process.poll() is None:
            process.kill()
        last_err = process.communicate()[1]
        if "EADDRINUSE" not in last_err and attempt >= 1:
            break
        time.sleep(0.25)
    raise AssertionError(f"页面服务启动失败：{last_err[-800:]}")


def _fixture_records() -> list[dict[str, Any]]:
    return [
        {
            "schema_version": "usage-record/1",
            "run_id": RUN_ID,
            "seq": 1,
            "recorded_at": "2026-05-01T00:00:00Z",
            "ticket": "T1.1-a1-N_code",
            "task_id": "T1.1",
            "attempt": 1,
            "node": "N_code",
            "kind": "coding",
            "role": "coder",
            "executor": "cli",
            "harness": "claude",
            "status": "reported",
            "reporter": "claude",
            "model": "claude-157e-model",
            "tokens": {
                "input": 12345,
                "output": 678,
                "cache_read": 90,
                "cache_write": 12,
                "total": 13125,
            },
            "cost": {"usd": 0.012345, "source": "reported"},
            "requests": 7,
            "tool_calls": {
                "total": 21,
                "errors": 2,
                "by_name": {"bash": 17, "read": 3, "write": 1},
            },
            "duration_ms": 1000,
            "error_code": None,
        },
        {
            "schema_version": "usage-record/1",
            "run_id": RUN_ID,
            "seq": 2,
            "recorded_at": "2026-05-02T00:00:00Z",
            "ticket": "P-PROPOSAL-a1-N_doc",
            "task_id": "P-PROPOSAL",
            "attempt": 1,
            "node": "N_doc",
            "kind": "doc",
            "role": "pm",
            "executor": "direct",
            "harness": None,
            "status": "unavailable",
            "reporter": "none",
            "model": None,
            "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0},
            "cost": {"usd": None, "source": "none"},
            "requests": None,
            "tool_calls": None,
            "duration_ms": 10,
            "error_code": "executor_error",
        },
    ]


def _make_ui_run(root: Path, run_id: str, *, with_usage: bool) -> Path:
    """Create a minimal run directory served by both read-only services."""
    usage = H.require_usage()
    run_dir = root / run_id
    (run_dir / "artifacts").mkdir(parents=True)
    (run_dir / "project").mkdir()
    (run_dir / "control" / "done").mkdir(parents=True)
    H.write_json(run_dir / "manifest.json", {"run_id": run_id, "sealed_at": "2026-05-03T00:00:00Z"})
    H.write_json(
        run_dir / "state.json",
        {"run_id": run_id, "seq": 2, "status": "completed", "tasks": [], "tickets": []},
    )
    (run_dir / "events.jsonl").write_text(
        json.dumps(
            {"seq": 1, "ts": "2026-05-01T00:00:00Z", "run_id": run_id, "event": "run_started"}
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "artifacts" / "spec.md").write_text("# spec 157e\n", encoding="utf-8")
    (run_dir / "artifacts" / ".secret").write_text("dot secret 157e\n", encoding="utf-8")
    (run_dir / "project" / "secret.txt").write_text("top secret 157e\n", encoding="utf-8")
    (run_dir / "control" / "done" / "x.json").write_text('{"type":"resume"}\n', encoding="utf-8")
    if with_usage:
        records = _fixture_records()
        summary = usage.summarize_usage(records, run_id=run_id, generated_at="2026-05-03T00:00:00Z")
        H.write_json(run_dir / "usage.json", summary)
        (run_dir / "usage.jsonl").write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
            encoding="utf-8",
        )
    return run_dir


# --------------------------------------------------------------------------- #
# A. static source checks for the final modular wiring
# --------------------------------------------------------------------------- #


def scenario_source_static() -> None:
    H.check(SERVER.is_file() and RUN_ACCESS.is_file() and RUN_PATHS.is_file(), "UI 源文件缺失")
    missing = [
        str(path) for path in (*USAGE_SOURCES, USAGE_JS, MODULES_INDEX) if not path.is_file()
    ]
    H.check(not missing, f"模块化 UI 用量面板缺少当前文件：{missing}")
    module_text = "\n".join(path.read_text(encoding="utf-8") for path in USAGE_SOURCES)
    guard_text = USAGE_JS.read_text(encoding="utf-8")
    server_text = SERVER.read_text(encoding="utf-8")
    access_text = RUN_ACCESS.read_text(encoding="utf-8")
    paths_text = RUN_PATHS.read_text(encoding="utf-8")
    modules_text = MODULES_INDEX.read_text(encoding="utf-8")

    for needle in (
        "usage.json",
        "readJson",
        "tokens",
        "cost",
        "cost_complete",
        "requests",
        "tool_calls",
        "records",
        "reported",
        "unavailable",
        "degraded",
        "retention",
        "expires_at",
        "by_executor",
        "by_ticket",
        "未上报",
        "不完整",
        "无 usage 记录",
    ):
        H.check(needle in module_text, f"当前 usage 模块缺关键字段/文案：{needle!r}")
    H.check(
        "HttpRunDataPort" in module_text and '"usage.json"' in module_text,
        "新模块必须经 HttpRunDataPort 读取 usage.json，而不是旧单文件页接口",
    )
    H.check(
        '"/data/usage.json"' not in module_text and "'/data/usage.json'" not in module_text,
        "新 usage 模块不应直读旧 /data/usage.json 路由",
    )
    H.check(
        "fetch(" not in module_text, "usage 模块应复用已验证的 HttpRunDataPort，不应自行裸 fetch"
    )
    H.check("UsageBoundary" in module_text, "usage 模块缺局部 ErrorBoundary")
    H.check(
        "usageLoadState" in module_text and "isUsageSummary" in module_text,
        "usage 模块缺形状守卫调用",
    )
    for needle in ("isUsageSummary", "usageLoadState"):
        H.check(needle in guard_text, f"usage.js 缺 {needle}")
    # Read-only panel: no HTTP write verbs, control endpoints or browser storage.
    H.check(
        re.search(r"\bmethod\s*:\s*['\"](?:POST|PUT|PATCH|DELETE)['\"]", module_text, re.I) is None,
        "只读用量模块不应带写方法",
    )
    for needle in ("/api/control", '"/control"', "localStorage", "sessionStorage"):
        H.check(needle not in module_text, f"用量模块不应依赖 {needle}")

    H.check('from "./usage/manifest"' in modules_text, "modules/index.ts 未引入 usageModule")
    run_line = re.search(r"export const runModules[^=]*=\s*\[([^\]]*)\]", modules_text, re.S)
    workbench_line = re.search(
        r"export const workbenchRunModules[^=]*=\s*\[([^\]]*)\]", modules_text, re.S
    )
    H.check(
        run_line is not None and workbench_line is not None,
        "modules/index.ts 缺当前 run 模块注册表",
    )
    assert run_line is not None and workbench_line is not None
    H.check("usageModule" not in run_line.group(1), "usage 不应塞入既有三模块 runModules")
    H.check("usageModule" in workbench_line.group(1), "workbenchRunModules 未注册 usageModule")
    H.check("flowModule" in workbench_line.group(1), "workbenchRunModules 丢失既有 flowModule")

    # Shared server whitelist; the legacy page server must not drift to a private copy.
    files_block = re.search(r"const DATA_FILES\b(.*?)(?:const DATA_DIRS\b)", access_text, re.S)
    H.check(files_block is not None, "run-access.ts 缺共享 DATA_FILES 白名单")
    assert files_block is not None
    for name in ("usage.json", "usage.jsonl"):
        H.check(name in files_block.group(1), f"共享 DATA_FILES 白名单缺 {name}")
    H.check('from "./run-access.ts"' in server_text, "旧页面服务未从 run-access.ts 共享白名单")
    H.check("const DATA_FILES" not in server_text, "旧页面服务不应保留私有 DATA_FILES 副本")
    H.check("no-store" in server_text, "旧页面服务不再设置 Cache-Control: no-store")
    paths_block = re.search(r"RUN_DATA_TOP_FILES[^=]*=\s*.*?new Set\(\[(.*?)\]\)", paths_text, re.S)
    H.check(paths_block is not None, "前端 paths.ts 缺 RUN_DATA_TOP_FILES")
    assert paths_block is not None
    for name in ("usage.json", "usage.jsonl"):
        H.check(f'"{name}"' in paths_block.group(1), f"前端只读白名单缺 {name}")


# --------------------------------------------------------------------------- #
# B. build + lazy bundle
# --------------------------------------------------------------------------- #


def scenario_build_and_bundle() -> None:
    npm = shutil.which("npm")
    H.check(npm is not None, "需要 npm 构建 UI")
    assert npm is not None
    code, out, err = H.run_subprocess([npm, "--prefix", "src/ui", "run", "build"], timeout=300)
    if code != 0:
        # One retry: a concurrent build by another agent can transiently collide.
        code, out, err = H.run_subprocess([npm, "--prefix", "src/ui", "run", "build"], timeout=300)
    if code != 0:
        raise AssertionError(
            f"npm --prefix src/ui run build 失败 rc={code}：\n{(out + err)[-2000:]}"
        )
    H.check("built" in (out + err).lower(), f"build 输出异常：{(out + err)[-400:]}")
    dist = UI_DIR / "dist"
    index = dist / "index.html"
    H.check(index.is_file(), "build 后缺 src/ui/dist/index.html")
    assets = sorted(path for path in dist.rglob("*.js") if path.is_file())
    H.check(assets, "build 后 dist 缺 JS 产物")
    total = 0
    bundle = ""
    for asset in assets:
        total += asset.stat().st_size
        bundle += asset.read_text(encoding="utf-8", errors="ignore")
    H.check(50_000 <= total <= 20_000_000, f"dist JS 产物大小异常：{total} bytes")
    H.check(index.stat().st_size > 100, "dist/index.html 异常小")
    decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), bundle)
    for needle in (
        "用量与成本",
        "usage.json",
        "cost_complete",
        "cache_read",
        "无 usage 记录",
        "未上报",
        "不完整",
    ):
        H.check(
            needle in bundle or needle in decoded,
            f"构建产物缺用量面板字符串：{needle!r}（可能 build 未包含 final lazy usage 模块）",
        )
    print(f"  [157e] dist js total={total} bytes assets={[p.name for p in assets]}")


# --------------------------------------------------------------------------- #
# C. legacy page server compatibility routes
# --------------------------------------------------------------------------- #


def scenario_legacy_usage_routes() -> None:
    with H.temp_work("157e-server") as work:
        run_root = work / "runs"
        run_dir = _make_ui_run(run_root, RUN_ID, with_usage=True)
        H.check((UI_DIR / "dist" / "index.html").is_file(), "缺少 dist：先跑 build")
        server = _start_server(run_root, RUN_ID, work)
        try:
            for name in ("usage.json", "usage.jsonl"):
                status, body, headers = server.get(f"/data/{name}")
                H.check(status == 200, f"GET /data/{name} 状态 {status}（应 200）")
                H.check(
                    body == (run_dir / name).read_bytes(), f"/data/{name} 内容与 run 文件不一致"
                )
                H.check(
                    "no-store" in headers.get("cache-control", ""),
                    f"{name} 响应缺 Cache-Control: no-store：{headers}",
                )
            parsed = json.loads((run_dir / "usage.json").read_text(encoding="utf-8"))
            H.check(parsed["schema_version"] == "usage-summary/1", "fixture summary 版本错")
            H.check(parsed["totals"]["tokens"]["total"] == 13125, "fixture summary token 合计错")
            H.check(
                parsed["totals"]["reported"] == 1 and parsed["totals"]["unavailable"] == 1,
                "fixture 未包含一条不可用记录",
            )
            # Existing read endpoints still work; run state visible.
            status, body, _headers = server.get("/data/state.json")
            H.check(status == 200 and json.loads(body)["run_id"] == RUN_ID, "state.json 读取回归")
            status, body, _headers = server.get("/data/artifacts/spec.md")
            H.check(status == 200 and b"spec 157e" in body, "artifacts 读取回归")
            # Existing deny rules unchanged (traversal / dotfiles / project / control).
            for path, expected in (
                ("/data/project/secret.txt", 403),
                ("/data/artifacts/.secret", 403),
                ("/data/%2e%2e%2fmanifest.json", 403),
                ("/data/control/done/x.json", 403),
                ("/data/usage%2ejson%2f..%2fstate.json", 403),
            ):
                status, body, _headers = server.get(path)
                H.check(status == expected, f"{path} 应 {expected}，实际 {status}")
                H.check(
                    b"top secret 157e" not in body and b"dot secret 157e" not in body,
                    f"{path} 泄漏哨兵",
                )
        finally:
            server.stop()

        # Missing usage files -> 404 (not 500), other data still served.
        H.check(
            _make_ui_run(run_root, RUN_ID_NOUSAGE, with_usage=False).is_dir(),
            "无 usage 的 run 目录创建失败",
        )
        server2 = _start_server(run_root, RUN_ID_NOUSAGE, work)
        try:
            for path in ("/data/usage.json", "/data/usage.jsonl"):
                status, body, headers = server2.get(path)
                H.check(status == 404, f"缺失 {path} 应 404，实际 {status}：{body[:120]!r}")
                H.check(
                    "no-store" in headers.get("cache-control", ""), f"{path} 404 响应应 no-store"
                )
            status, body, _headers = server2.get("/data/state.json")
            H.check(
                status == 200 and json.loads(body)["run_id"] == RUN_ID_NOUSAGE,
                "缺 usage 时 state.json 读取受影响",
            )
        finally:
            server2.stop()


# --------------------------------------------------------------------------- #
# D. current session-gated run-data API, including the file envelope
# --------------------------------------------------------------------------- #


def _run_app_service_probe(
    run_root: Path, run_id: str, missing_id: str, work: Path
) -> dict[str, Any]:
    """Drive the public app service through real HTTP, not its internal readers."""
    output = work / "app_service_probe.json"
    script = work / "app_service_probe.mjs"
    service_url = (UI_DIR / "server" / "app-service.ts").resolve().as_uri()
    assets = (UI_DIR / "dist").resolve()
    source = (
        "\n".join(
            [
                "import { writeFileSync } from 'node:fs';",
                "import { pathToFileURL } from 'node:url';",
                f"const {{ createAppService }} = await import({json.dumps(service_url)});",
                "const [runsDir, assetsDir, runId, missingId, outFile] = process.argv.slice(2);",
                "const service = createAppService({",
                "  appInfo: { name: 'usage-verify', version: '0.0.0', platform: 'win32' },",
                "  runsDir, assetsDir, secureCookies: false,",
                "});",
                "let started = false;",
                "try {",
                "  const address = await service.start(); started = true;",
                "  const boot = await fetch(address.bootstrapUrl, { redirect: 'manual' });",
                "  const cookie = boot.headers.get('set-cookie')?.split(';')[0] ?? null;",
                "  await boot.arrayBuffer();",
                "  const get = async (path, withCookie = true) => {",
                "    const response = await fetch(address.origin + path, { redirect: 'manual', headers: withCookie && cookie ? { Cookie: cookie } : {} });",
                "    return { status: response.status, text: await response.text(), headers: Object.fromEntries(response.headers.entries()) };",
                "  };",
                "  const enc = encodeURIComponent(runId); const encMissing = encodeURIComponent(missingId);",
                "  const result = {",
                "    bootstrapStatus: boot.status, hadCookie: cookie !== null,",
                "    json: await get(`/api/runs/${enc}/data/usage.json`),",
                "    jsonl: await get(`/api/runs/${enc}/data/usage.jsonl`),",
                "    state: await get(`/api/runs/${enc}/data/state.json`),",
                "    missingJson: await get(`/api/runs/${encMissing}/data/usage.json`),",
                "    missingJsonl: await get(`/api/runs/${encMissing}/data/usage.jsonl`),",
                "    missingState: await get(`/api/runs/${encMissing}/data/state.json`),",
                "    unauthenticated: await get(`/api/runs/${enc}/data/usage.json`, false),",
                "    project: await get(`/api/runs/${enc}/data/project/secret.txt`),",
                "    dotfile: await get(`/api/runs/${enc}/data/artifacts/.secret`),",
                "    rawTraversal: await get(`/api/runs/${enc}/data/usage%2ejson%2f..%2fstate.json`),",
                "  };",
                "  writeFileSync(outFile, JSON.stringify(result), 'utf8');",
                "} finally {",
                "  if (started) await service.close();",
                "}",
            ]
        )
        + "\n"
    )
    script.write_text(source, encoding="utf-8")
    code, out, err = H.run_subprocess(
        [
            *_node_command(),
            str(script),
            str(run_root),
            str(assets),
            run_id,
            missing_id,
            str(output),
        ],
        timeout=90,
    )
    H.check(code == 0, f"app-service 真 HTTP 探针失败 rc={code}：{(out + err)[-2500:]}")
    H.check(output.is_file(), "app-service 探针未产出结果")
    return H.read_json(output)


def scenario_current_run_data_api() -> None:
    with H.temp_work("157e-app-service") as work:
        run_root = work / "runs"
        run_dir = _make_ui_run(run_root, RUN_ID, with_usage=True)
        _make_ui_run(run_root, RUN_ID_NOUSAGE, with_usage=False)
        probe = _run_app_service_probe(run_root, RUN_ID, RUN_ID_NOUSAGE, work)
        H.check(
            probe["bootstrapStatus"] == 303 and probe["hadCookie"] is True,
            "真实 app service 未签发本地 session",
        )

        def envelope(key: str) -> dict[str, Any]:
            response = probe[key]
            H.check(
                response["status"] == 200,
                f"{key}: 应 HTTP 200，实际 {response['status']} / {response['text'][:180]}",
            )
            headers = response["headers"]
            H.check(
                "no-store" in headers.get("cache-control", ""),
                f"{key}: 响应缺 Cache-Control: no-store",
            )
            H.check(
                headers.get("content-type", "").startswith("application/json"),
                f"{key}: 应 JSON 信封",
            )
            body = json.loads(response["text"])
            H.check(
                body.get("ok") is True and isinstance(body.get("data"), dict),
                f"{key}: 非成功 run-data 信封",
            )
            return body["data"]

        summary_data = envelope("json")
        H.check(
            summary_data.get("kind") == "file"
            and summary_data.get("encoding") == "utf8"
            and summary_data.get("path") == "usage.json",
            f"usage.json run-data 形状错：{ {k: summary_data.get(k) for k in ('kind', 'encoding', 'path')} }",
        )
        summary = json.loads(summary_data["content"])
        H.check(summary["schema_version"] == "usage-summary/1", "file 信封内 usage summary 版本错")
        H.check(summary["totals"]["tokens"]["total"] == 13125, "file 信封内 token 合计错")
        H.check(
            summary["totals"]["reported"] == 1 and summary["totals"]["unavailable"] == 1,
            "file 信封内记录分类错",
        )
        # Compare decoded bytes: Path.read_text() universal-newline mode would rewrite
        # CRLF to LF on Windows even though the HTTP payload is byte-faithful UTF-8.
        H.check(
            summary_data["content"] == (run_dir / "usage.json").read_bytes().decode("utf-8"),
            "usage.json 经 API 后内容被改写",
        )

        ledger_data = envelope("jsonl")
        H.check(
            ledger_data.get("kind") == "file"
            and ledger_data.get("path") == "usage.jsonl"
            and ledger_data.get("encoding") == "utf8",
            "usage.jsonl run-data 形状错",
        )
        H.check(
            ledger_data["content"] == (run_dir / "usage.jsonl").read_bytes().decode("utf-8"),
            "usage.jsonl 经 API 后内容被改写",
        )
        H.check(
            len([line for line in ledger_data["content"].splitlines() if line.strip()]) == 2,
            "usage.jsonl 行数错",
        )

        state_data = envelope("state")
        H.check(
            json.loads(state_data["content"])["run_id"] == RUN_ID, "新端点既有 state.json 读取回归"
        )

        for key in ("missingJson", "missingJsonl"):
            response = probe[key]
            H.check(
                response["status"] == 404,
                f"{key}: 缺 usage 时新端点应 404，实际 {response['status']}",
            )
        envelope("missingState")
        for key in ("unauthenticated",):
            response = probe[key]
            H.check(
                response["status"] == 401, f"{key}: 无 session 应 401，实际 {response['status']}"
            )
            error = json.loads(response["text"])
            H.check(
                error.get("ok") is False
                and error.get("error", {}).get("code") == "UNAUTHENTICATED",
                f"{key}: 错误信封异常",
            )
            H.check(
                "13125" not in response["text"] and "claude-157e-model" not in response["text"],
                f"{key}: 未授权响应泄漏 usage 内容",
            )
        for key in ("project", "dotfile", "rawTraversal"):
            response = probe[key]
            H.check(
                response["status"] in (400, 403),
                f"{key}: 非白名单/穿越请求应 4xx 拒绝，实际 {response['status']}",
            )
            H.check(
                "top secret 157e" not in response["text"]
                and "dot secret 157e" not in response["text"]
                and "13125" not in response["text"],
                f"{key}: 拒绝响应泄漏数据",
            )
        print("  [157e] app-service session gate + file envelope + deny/404 probes passed")


# --------------------------------------------------------------------------- #
# E. real jsdom workbench / server tests and existing UI regressions
# --------------------------------------------------------------------------- #


def scenario_ui_tests() -> None:
    panel_test = UI_DIR / "src" / "__tests__" / "ticket_157_usage_panel.test.tsx"
    H.check(panel_test.is_file(), "缺真实 workbench 面板集成测试 ticket_157_usage_panel.test.tsx")
    npm = shutil.which("npm")
    H.check(npm is not None, "需要 npm 运行真实面板测试")
    assert npm is not None
    # Use the package script: it sets the package cwd so vitest.config.ts selects jsdom.
    code, out, err = H.run_subprocess(
        [
            npm,
            "--prefix",
            "src/ui",
            "test",
            "--",
            "--run",
            "src/__tests__/ticket_157_usage_panel.test.tsx",
            "--reporter=verbose",
        ],
        timeout=300,
    )
    combined = out + err
    if code != 0:
        code, out, err = H.run_subprocess(
            [
                npm,
                "--prefix",
                "src/ui",
                "test",
                "--",
                "--run",
                "src/__tests__/ticket_157_usage_panel.test.tsx",
                "--reporter=verbose",
            ],
            timeout=300,
        )
        combined = out + err
    H.check(code == 0, f"真实 workbench 面板集成测试失败 rc={code}：\n{combined[-3500:]}")
    H.check(
        re.search(r"Tests\s+\d+ passed", combined) is not None,
        f"未观察到通过的组件测试：{combined[-1000:]}",
    )
    H.check(re.search(r"Tests\s+[1-9]\d*\s+skipped", combined) is None, "真实面板测试存在 skipped")
    h_test = H.REPO / "tests" / "e2e" / "test_usage_ui.py"
    H.check(h_test.is_file(), "tests/e2e/test_usage_ui.py 缺失")
    code, out, err = H.run_pytest(["tests/e2e/test_usage_ui.py"], timeout=300)
    if code != 0:
        code, out, err = H.run_pytest(["tests/e2e/test_usage_ui.py"], timeout=300)
    combined = out + err
    H.check(code == 0, f"tests/e2e/test_usage_ui.py 失败 rc={code}：\n{combined[-2500:]}")
    H.check(
        re.search(r"\d+ passed", combined) is not None,
        f"usage UI 源码/guard 测试未运行：{combined[-800:]}",
    )
    tail = [line.strip() for line in combined.splitlines() if line.strip()][-2:]
    print(f"  [157e] tests/e2e/test_usage_ui.py: {' | '.join(tail)}")

    code, out, err = H.run_pytest(["tests/e2e/ui"], timeout=600)
    if code != 0:
        # Retry once for transient port/CPU contention with concurrent runs.
        code, out, err = H.run_pytest(["tests/e2e/ui"], timeout=600)
    combined = out + err
    if code != 0:
        raise AssertionError(f"tests/e2e/ui 回归失败 rc={code}：\n{combined[-2500:]}")
    tail = [line.strip() for line in combined.splitlines() if line.strip()][-2:]
    print(f"  [157e] tests/e2e/ui: {' | '.join(tail)}")


SCENARIOS = [
    ("A1 当前 usage 模块/注册表/共享只读白名单/ErrorBoundary", scenario_source_static),
    ("B1 npm build 通过，lazy dist 含 usage 面板字段与文案", scenario_build_and_bundle),
    (
        "C1 旧 /data/usage.* 兼容：200/no-store/字节一致、缺失 404、拒绝规则不变",
        scenario_legacy_usage_routes,
    ),
    (
        "D1 当前 app-service：session 门、file 信封、usage 白名单、缺失 404、隐藏/穿越拒绝",
        scenario_current_run_data_api,
    ),
    ("E1 真实 jsdom workbench 用例、usage UI guard 与既有 e2e/ui 全绿", scenario_ui_tests),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157e",
        SCENARIOS,
        "当前只读用量 UI 模块 + 共享白名单 + session-gated run-data 文件信封 + 降级/重试 + 全量 UI 回归",
    )


if __name__ == "__main__":
    raise SystemExit(main())
