#!/usr/bin/env python3
"""#157e 独立验收（D-098）：UI 用量/成本面板 + 页面服务 usage 白名单。

A. ``src/ui/server/index.ts``：DATA_FILES 白名单加入 usage.json / usage.jsonl；
   真实起 node 页面服务（临时 run 目录）验证：
     - GET /data/usage.json / /data/usage.jsonl → 200，内容与 run 目录一致，
       Cache-Control: no-store；
     - 缺失 → 404（不是 500）；既有穿越/点文件/project 拒绝规则不变。
B. ``src/ui/src/main.tsx`` 静态：/data/usage.json、tokens 五桶、cost_usd 与
   cost_complete、「未上报」「不完整」「无 usage 记录」、requests/tool_calls、
   records/reported/unavailable/degraded、retention/expires_at、by_executor/by_ticket；
   仍只读 state.json，不写 state.json / 不参与判定。
C. ``npm --prefix src/ui run build`` 通过；dist 产物含 usage 面板关键字符串，大小合理。
D. ``tests/e2e/ui`` 既有全绿，且测试文件新增 usage 路由用例。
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
MAIN = UI_DIR / "src" / "main.tsx"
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
    """Start the real page server on a free loopback port and wait until ready.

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
    """Create a minimal run directory served by the page server."""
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
# A. static source checks
# --------------------------------------------------------------------------- #


def scenario_source_static() -> None:
    H.check(MAIN.is_file() and SERVER.is_file(), "UI 源文件缺失")
    main_text = MAIN.read_text(encoding="utf-8")
    server_text = SERVER.read_text(encoding="utf-8")

    for needle in (
        "/data/usage.json",
        "input",
        "output",
        "cache_read",
        "cache_write",
        "total",
        "cost_usd",
        "cost_complete",
        "requests",
        "tool_calls",
        "records",
        "reported",
        "unavailable",
        "degraded",
        "retention",
        "expires_at",
        "未上报",
        "不完整",
        "无 usage 记录",
    ):
        H.check(needle in main_text, f"main.tsx 缺用量面板关键字段/文案：{needle!r}")
    H.check(
        "by_executor" in main_text or "by_ticket" in main_text,
        "main.tsx 未展示 by_executor / by_ticket 简表",
    )
    H.check(
        "by_executor" in main_text and "by_ticket" in main_text,
        "main.tsx 应展示 by_executor 与 by_ticket 简表",
    )
    H.check(
        'fetch("/data/usage.json")' in main_text or "fetch('/data/usage.json')" in main_text,
        "main.tsx 未从 /data/usage.json 读取",
    )
    # Usage panel stays read-only: it must not write state/control or use mutating methods.
    H.check(
        'fetch("/data/state.json")' in main_text or "fetch('/data/state.json')" in main_text,
        "main.tsx 不再读取 state.json（应保留 run 状态显示）",
    )
    H.check(
        "method:" not in main_text and "method :" not in main_text,
        "main.tsx 不应带写方法（用量面板只读）",
    )
    H.check("/control" not in main_text, "main.tsx 不应调用 /control 写端点")
    H.check("localStorage" not in main_text, "main.tsx 不应引入 localStorage（D-071）")

    head = server_text.split("const DATA_DIRS", 1)[0]
    H.check('"usage.json"' in head, "server DATA_FILES 白名单缺 usage.json")
    H.check('"usage.jsonl"' in head, "server DATA_FILES 白名单缺 usage.jsonl")
    H.check("no-store" in server_text, "server 不再设置 Cache-Control: no-store")


# --------------------------------------------------------------------------- #
# B. build + bundle
# --------------------------------------------------------------------------- #


def scenario_build_and_bundle() -> None:
    npm = shutil.which("npm")
    H.check(npm is not None, "需要 npm 构建 UI")
    assert npm is not None
    code, out, err = H.run_subprocess(["npm", "--prefix", "src/ui", "run", "build"], timeout=300)
    if code != 0:
        # One retry: a concurrent build by another agent can transiently collide.
        code, out, err = H.run_subprocess(
            ["npm", "--prefix", "src/ui", "run", "build"], timeout=300
        )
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
        size = asset.stat().st_size
        total += size
        bundle += asset.read_text(encoding="utf-8", errors="ignore")
    H.check(50_000 <= total <= 5_000_000, f"dist JS 产物大小异常：{total} bytes")
    H.check((UI_DIR / "dist" / "index.html").stat().st_size > 100, "dist/index.html 异常小")
    decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), bundle)
    for needle in (
        "/data/usage.json",
        "cost_complete",
        "cache_read",
        "无 usage 记录",
        "未上报",
        "不完整",
        "degraded",
        "by_executor",
        "by_ticket",
    ):
        H.check(
            needle in bundle or needle in decoded,
            f"构建产物缺用量面板字符串：{needle!r}（可能 build 未包含 157e 改动）",
        )
    print(f"  [157e] dist js total={total} bytes assets={[p.name for p in assets]}")


# --------------------------------------------------------------------------- #
# C. page server behavior
# --------------------------------------------------------------------------- #


def scenario_usage_routes() -> None:
    with H.temp_work("157e-server") as work:
        run_root = work / "runs"
        run_dir = _make_ui_run(run_root, RUN_ID, with_usage=True)
        H.check((UI_DIR / "dist" / "index.html").is_file(), "缺少 dist：先跑 build")
        server = _start_server(run_root, RUN_ID, work)
        try:
            # usage.json: 200, byte-identical to the run file, no-store.
            status, body, headers = server.get("/data/usage.json")
            H.check(status == 200, f"GET /data/usage.json 状态 {status}（应 200）")
            H.check(
                body == (run_dir / "usage.json").read_bytes(),
                "GET /data/usage.json 内容与 run 目录 usage.json 不一致",
            )
            H.check(
                "no-store" in headers.get("cache-control", ""),
                f"usage.json 响应缺 Cache-Control: no-store：{headers}",
            )
            parsed = json.loads(body)
            H.check(
                parsed["schema_version"] == "usage-summary/1", "响应 usage.json schema_version 错"
            )
            H.check(parsed["totals"]["tokens"]["total"] == 13125, "响应 usage.json 内容异常")

            # usage.jsonl: 200, byte-identical, no-store.
            status, body, headers = server.get("/data/usage.jsonl")
            H.check(status == 200, f"GET /data/usage.jsonl 状态 {status}（应 200）")
            H.check(
                body == (run_dir / "usage.jsonl").read_bytes(),
                "GET /data/usage.jsonl 内容与 run 目录 usage.jsonl 不一致",
            )
            H.check(
                "no-store" in headers.get("cache-control", ""),
                f"usage.jsonl 响应缺 Cache-Control: no-store：{headers}",
            )
            lines = [json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()]
            H.check(
                len(lines) == 2 and lines[0]["seq"] == 1 and lines[1]["seq"] == 2,
                "响应 usage.jsonl 行内容异常",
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

        # Missing usage files → 404 (not 500), other data still served.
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
            status, _body, _headers = server2.get("/data/usage.json?x=1")
            H.check(status in (200, 404), f"usage.json 查询串请求状态异常：{status}")
        finally:
            server2.stop()


# --------------------------------------------------------------------------- #
# D. existing UI tests
# --------------------------------------------------------------------------- #


def scenario_ui_tests() -> None:
    test_file = H.REPO / "tests" / "e2e" / "ui" / "test_page_server.py"
    H.check(test_file.is_file(), "tests/e2e/ui/test_page_server.py 缺失")
    text = test_file.read_text(encoding="utf-8")
    H.check(
        "usage.json" in text and "usage.jsonl" in text,
        "test_page_server.py 未新增 usage 路由用例（缺 usage.json/usage.jsonl）",
    )
    H.check(
        re.search(r"def test_[a-z0-9_]*usage[a-z0-9_]*\(", text) is not None,
        "test_page_server.py 未新增名为 usage 的测试函数",
    )
    code, out, err = H.run_pytest(["tests/e2e/ui"], timeout=600)
    if code != 0:
        # Retry once for transient port/CPU contention with concurrent runs.
        code, out, err = H.run_pytest(["tests/e2e/ui"], timeout=600)
    if code != 0:
        raise AssertionError(f"tests/e2e/ui 回归失败 rc={code}：\n{(out + err)[-2500:]}")
    tail = [line.strip() for line in (out + err).splitlines() if line.strip()][-3:]
    print(f"  [157e] tests/e2e/ui: {' | '.join(tail)}")


SCENARIOS = [
    ("A1 UI 源码静态：main.tsx 面板字段/文案 + server DATA_FILES", scenario_source_static),
    ("B1 npm build 通过，dist 含 usage 面板字符串且大小合理", scenario_build_and_bundle),
    (
        "C1 页面服务 /data/usage.json|.jsonl 200/no-store/内容一致、缺失 404、拒绝规则不变",
        scenario_usage_routes,
    ),
    ("D1 tests/e2e/ui 全绿且新增 usage 路由用例", scenario_ui_tests),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157e",
        SCENARIOS,
        "UI 用量/成本面板 + /data/usage.* 白名单 + build/e2e 全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
