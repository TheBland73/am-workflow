#!/usr/bin/env python3
"""#79 验收：P-TEST HTTP 探针契约（tester prompt + deploy_cmd 后台服务/固定端口 W5/W6 静态门禁）。

仅经包根公开入口 ``se.contracts.check_schema`` / ``se.config.load_config`` /
``se.orchestrator.Orchestrator`` / ``se.runtime.PlanningExecutor`` /
``se.runtime.planning_request`` 与公开 CLI ``python -m se check`` 离线校验：

1. check_schema：嵌入失败 run 样本的反例（deploy_cmd 中 subprocess.Popen 启服务 +
   8171 固定端口；不依赖历史 runs/）必须报 W5（deploy 路径）与 W6（deploy/probe 路径）；
   W5 覆盖 Popen 别名、multiprocessing.Process、asyncio.create_subprocess_exec/shell；
   W6 覆盖 --port 817i / port=817i / URL 形式且字段路径准确。
2. 正例：deploy_cmd 快速退出 + probe_cmd 运行时 socket 绑定 ('127.0.0.1', 0)
   取动态端口、启动/就绪/断言/finally 清理；port=0、--port 0、port=int(...) 均通过。
3. 回归：W1 必填、W2 语法错误、合法多行续行、合法分号语句与普通 probe 行为不变。
4. CLI `se check` 干净 run 退出 0；非法 run 非 0 且输出结构化 W5/W6 JSON 行。
5. 规划门禁：PlanningExecutor.verify 拒绝坏 test.md、接受动态端口正例；经公开
   Orchestrator + 离线 fake PlanningExecutor 确认 P-TEST 未通过、无 coding 任务、
   无封存/完成事件、manifest 未封存。
6. P-TEST 提示词（planning_request）含 deploy_cmd 快速退出/禁止后台服务、服务仅在
   probe_cmd 启停并 finally/atexit 清理、禁止固定端口与 ('127.0.0.1', 0) 动态端口示例，
   且保留既有 token；docs/spec-doc-contracts.md 同步 W5/W6。
7. 隔离环境回归：pytest（probe/schema/planning_prompts）与 ticket_77/78 verify 退出 0。

全部通过打印一行 ``OK #79 ...`` 并退出 0；失败抛带 ``#79`` 前缀的 AssertionError。
全程离线、不执行被测探针命令、不联网、不调用模型、不读取/打印密钥值。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        _reconfigure(encoding="utf-8", errors="replace")

RUN_ID = "run-79"
VALID_EMPTY = 'python -c "import sys; sys.exit(0)"'
VALID_SEMI = "python -c \"import sys; x = 1; assert x == 1, 'ok'; sys.exit(0)\""
SYNTAX_BAD = 'python -c "x=1; def post(): return 1"'
MULTILINE_DEPLOY = (
    'python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\nfinally:\n    pass\n"'
)
MULTILINE_PROBE = (
    'python -c "\nfrom pathlib import Path\ntry:\n    value = 1\nfinally:\n    value = 0\n"'
)
DYNAMIC_PROBE = (
    'python -c "\n'
    "import socket,subprocess,sys\n"
    "s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()\n"
    "p=subprocess.Popen([sys.executable,'app.py','--port',str(port)])\n"
    "try:\n"
    "    url=f'http://127.0.0.1:{port}/health'\n"
    "finally:\n"
    "    p.terminate(); p.wait()\n"
    '"'
)
SPAWN_DEPLOY = (
    'python -c "import subprocess as sp,sys,time; '
    "p=sp.Popen([sys.executable,'app.py','--port','8171']); time.sleep(1.5)\""
)
FIXED_PROBE = "python -c \"base='http://127.0.0.1:8171'\""

W5_DEPLOYS = (
    "python -c \"from subprocess import Popen as P; import sys; P([sys.executable,'app.py'])\"",
    'python -c "import multiprocessing; multiprocessing.Process(target=print)"',
    "python -c \"import asyncio; asyncio.create_subprocess_exec('app')\"",
    "python -c \"from asyncio import create_subprocess_shell; create_subprocess_shell('app')\"",
)
W6_CASES = (
    ("deploy_cmd", "app.py --port 8172", VALID_EMPTY),
    ("probe_cmd", VALID_EMPTY, "app.py --port '8173'"),
    ("probe_cmd", VALID_EMPTY, "python -c \"x='--port=8174'\""),
    ("probe_cmd", VALID_EMPTY, 'python -c "port=8175"'),
    ("deploy_cmd", "app.py --port=8176", VALID_EMPTY),
    ("probe_cmd", VALID_EMPTY, "python -c \"url='http://127.0.0.1:8177'\""),
    ("probe_cmd", VALID_EMPTY, "python -c \"url='http://localhost:8177'\""),
)
DYNAMIC_CASES = (
    (VALID_EMPTY, DYNAMIC_PROBE),
    ('python -c "port=0; print(port)"', VALID_EMPTY),
    (VALID_EMPTY, "python -c \"port=int('0'); url=f'http://127.0.0.1:{port}'\""),
    ("app.py --port 0", VALID_EMPTY),
)

VERIFY_TIMEOUT_S = 600
CLI_TIMEOUT_S = 120
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#79"):
            text = f"#79 {text}"
        raise AssertionError(text)


def _isolated_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if upper in _PROVIDER_SWITCHES or upper.startswith(_SENSITIVE_PREFIXES):
            continue
        if upper.endswith(_SENSITIVE_SUFFIXES):
            continue
        env[name] = value
    return env


def _doc(
    doc_id: str, doc_type: str, role: str, version: str, depends: str, body: str, extra: str = ""
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: {version}\ndepends_on: [{depends}]\nauthor_role: {role}\n"
        f"created_at: 2026-12-21T00:00:00Z\n{extra}---\n\n{body}"
    )


def _test_body(deploy: str, probe: str, tc_id: str = "TC-01") -> str:
    return (
        f"### {tc_id}\n\nrequirement: REQ-01\npreconditions: 临时目录\n"
        f"input: 本地离线输入\nexpected: 可观察结果\ndeploy_cmd: {deploy}\nprobe_cmd: {probe}\n"
    )


def _write_run(tmp_root: Path, test_body: str) -> Path:
    run = tmp_root / "runs" / RUN_ID
    art = run / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    files = {
        "discussion.md": _doc(
            "discussion",
            "discussion",
            "orchestrator",
            "11111111",
            "",
            "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: r\n  quote: q\n"
            "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n",
        ),
        "proposal.md": _doc(
            "proposal",
            "proposal",
            "pm",
            "22222222",
            "discussion@11111111",
            "## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        "requirement.md": _doc(
            "requirement",
            "requirement",
            "pm",
            "33333333",
            "proposal@22222222, discussion@11111111",
            "## 背景与目标\nx\n## 核心用户故事\nx\n## Out of Scope\nx\n## 验收标准\nx\n",
        ),
        "spec.md": _doc(
            "spec",
            "spec",
            "pm",
            "44444444",
            "requirement@33333333",
            "## 1. 接口定义\nx\n## 2. 业务状态机与规则\nx\n## 3. 边界条件与错误码\nx\n",
        ),
        "design.md": _doc(
            "design",
            "design",
            "architect",
            "55555555",
            "spec@44444444",
            "## 1. 架构总览\nx\n## 1.2 子模块\ny\n## 2. 模块划分与依赖\nx\n## 3. 核心数据结构\nx\n",
        ),
        "test.md": _doc("test", "test", "tester", "66666666", "spec@44444444", test_body),
        "task.md": _doc(
            "task",
            "task",
            "planner",
            "77777777",
            "design@55555555, test@66666666",
            "## Phase 1\n\n- [ ] T1.1 x <!-- id: T1.1; kind: coding; deps: -; "
            "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n",
        ),
    }
    for name, text in files.items():
        (art / name).write_text(text, encoding="utf-8")
    review = art / "review" / "T1.1.md"
    review.parent.mkdir(exist_ok=True)
    review.write_text(
        _doc(
            "review-t1-1",
            "review",
            "reviewer",
            "88888888",
            "task@77777777, test@66666666",
            "## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
            "task_id: T1.1\nattempt: 1\n",
        ),
        encoding="utf-8",
    )
    (run / "manifest.json").write_text('{"sealed_at": "2026-12-21T00:00:00Z"}\n', encoding="utf-8")
    return run


def _issue(findings: Any, rule: str, path: str, label: str, keyword: str = "") -> dict[str, Any]:
    _ok(isinstance(findings, list), f"{label} check_schema 必须返回 list，实际：{findings!r}")
    matches = [
        f
        for f in findings
        if isinstance(f, dict)
        and f.get("file") == "artifacts/test.md"
        and f.get("rule") == rule
        and f.get("path") == path
    ]
    _ok(matches, f"{label} 期望 file=artifacts/test.md rule={rule} path={path}，实际：{findings!r}")
    if keyword:
        _ok(
            any(keyword.lower() in str(f.get("message", "")).lower() for f in matches),
            f"{label} 的 {rule} message 缺少 {keyword!r}：{[f.get('message') for f in matches]!r}",
        )
    return matches[0]


def _schema_cases(root: Path) -> str:
    from se.contracts import check_schema

    root.mkdir(parents=True, exist_ok=True)
    clean = _write_run(root / "clean", _test_body(VALID_SEMI, VALID_EMPTY))
    baseline = check_schema(clean)
    _ok(baseline == [], f"合法基线 run 应无 findings，实际：{baseline!r}")

    # Anti-example embedded from failed run 20261220T191904348492Z-acf8c5dc (no runs/ dependency).
    anti = _write_run(root / "anti", _test_body(SPAWN_DEPLOY, FIXED_PROBE))
    findings = check_schema(anti)
    _issue(findings, "W5", "tc.TC-01.deploy_cmd", "反例 deploy Popen", "deploy_cmd")
    _issue(findings, "W6", "tc.TC-01.deploy_cmd", "反例 deploy 固定端口", "port")
    _issue(findings, "W6", "tc.TC-01.probe_cmd", "反例 probe 固定端口", "port")

    for index, deploy in enumerate(W5_DEPLOYS):
        run = _write_run(root / f"w5-{index}", _test_body(deploy, VALID_EMPTY))
        fs = check_schema(run)
        _issue(fs, "W5", "tc.TC-01.deploy_cmd", f"W5 场景 {index}", "deploy_cmd")
        _ok(
            {f["rule"] for f in fs} == {"W5"},
            f"W5 场景 {index} 不应产生其他规则，实际：{fs!r}",
        )

    for index, (field, deploy, probe) in enumerate(W6_CASES):
        run = _write_run(root / f"w6-{index}", _test_body(deploy, probe))
        fs = check_schema(run)
        expected = f"tc.TC-01.{field}"
        _issue(fs, "W6", expected, f"W6 场景 {index} ({deploy} / {probe})", "port")
        _ok(
            {f["rule"] for f in fs} == {"W6"} and {f["path"] for f in fs} == {expected},
            f"W6 场景 {index} 规则/路径不准：{fs!r}",
        )

    for index, (deploy, probe) in enumerate(DYNAMIC_CASES):
        run = _write_run(root / f"dynamic-{index}", _test_body(deploy, probe))
        fs = check_schema(run)
        _ok(fs == [], f"动态端口正例 {index} 不应误报，实际：{fs!r}")

    # Regression: W2 syntax / W1 missing / multiline / semicolon.
    bad_syntax = _write_run(root / "w2", _test_body(VALID_EMPTY, SYNTAX_BAD))
    _issue(check_schema(bad_syntax), "W2", "tc.TC-01.probe_cmd", "W2 语法回归")
    missing = _write_run(
        root / "w1",
        "### TC-01\n\nrequirement: REQ-01\npreconditions: p\n"
        "input: i\ndeploy_cmd: python -c 'pass'\nprobe_cmd: python -c 'pass'\n",
    )
    w1 = [
        f
        for f in check_schema(missing)
        if f.get("rule") == "W1" and f.get("path") == "tc.TC-01.expected"
    ]
    _ok(w1, "缺少 expected 应仍报 W1")
    for index, (deploy, probe) in enumerate(
        (
            (MULTILINE_DEPLOY, MULTILINE_PROBE),
            (VALID_SEMI, VALID_SEMI),
            (VALID_EMPTY, "python script.py --check"),
            ("node --version", "node -e \"console.log('ok')\""),
        )
    ):
        run = _write_run(root / f"reg-{index}", _test_body(deploy, probe))
        _ok(check_schema(run) == [], f"既有合法命令回归 {index} 误报：{check_schema(run)!r}")
    return f"anti=W5+W6,w5={len(W5_DEPLOYS)},w6={len(W6_CASES)},dynamic={len(DYNAMIC_CASES)}"


def _cli_case(root: Path) -> str:
    def run_cli(cwd: Path) -> subprocess.CompletedProcess[str]:
        env = _isolated_env()
        env["PYTHONPATH"] = str(REPO / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, "-m", "se", "check", RUN_ID],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CLI_TIMEOUT_S,
            check=False,
        )

    clean_root = root / "clean"
    _write_run(clean_root, _test_body(VALID_EMPTY, DYNAMIC_PROBE))
    clean = run_cli(clean_root)
    _ok(
        clean.returncode == 0,
        f"干净 run 的 se check 应退出 0，实际 {clean.returncode}\n"
        f"STDOUT:{(clean.stdout or '')[-800:]}\nSTDERR:{(clean.stderr or '')[-800:]}",
    )

    bad_root = root / "bad"
    _write_run(bad_root, _test_body(SPAWN_DEPLOY, FIXED_PROBE))
    bad = run_cli(bad_root)
    _ok(bad.returncode != 0, f"非法 test.md 的 se check 应退出非 0，实际 0\n{clean.stdout!r}")
    findings: list[dict[str, Any]] = []
    for line in (bad.stdout or "").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            findings.append(item)
    _issue(findings, "W5", "tc.TC-01.deploy_cmd", "se check 输出")
    _issue(findings, "W6", "tc.TC-01.probe_cmd", "se check 输出")
    return f"clean_exit={clean.returncode},bad_exit={bad.returncode}"


def _planning_gate_case(root: Path) -> str:
    from se.config import load_config
    from se.orchestrator import Orchestrator
    from se.runtime import PlanningExecutor

    # Direct PlanningExecutor.verify gate.
    verify_root = root / "verify"
    art = verify_root / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    path = art / "test.md"
    doc_front = (
        "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [spec@00000000]\nauthor_role: tester\n"
        "created_at: 2026-12-21T00:00:00Z\n---\n\n"
    )
    for label, deploy, probe in (
        ("W5+W6", SPAWN_DEPLOY, FIXED_PROBE),
        ("W6 only", VALID_EMPTY, FIXED_PROBE),
    ):
        path.write_text(doc_front + _test_body(deploy, probe), encoding="utf-8")
        _ok(
            PlanningExecutor.verify({"task_id": "P-TEST"}, verify_root) == 1,
            f"P-TEST 门禁应拒绝 {label} 的 test.md",
        )
    path.write_text(doc_front + _test_body(VALID_EMPTY, DYNAMIC_PROBE), encoding="utf-8")
    _ok(
        PlanningExecutor.verify({"task_id": "P-TEST"}, verify_root) == 0,
        "P-TEST 门禁应接受动态端口正例 test.md",
    )

    # Orchestrator gate with offline fake planning executor.
    class _BadPlanner(PlanningExecutor):
        def run(
            self,
            ticket: Mapping[str, Any],
            run_dir: Path,
            *,
            on_start: Callable[[int], None] | None = None,
        ) -> Mapping[str, Any]:
            outcome = super().run(ticket, run_dir, on_start=on_start)
            if ticket.get("task_id") != "P-TEST":
                return outcome
            result = dict(outcome["result"])
            payload = dict(result["payload"])
            lines = str(payload["document"]).splitlines()
            for index, line in enumerate(lines):
                if line.startswith("deploy_cmd:"):
                    lines[index] = f"deploy_cmd: {SPAWN_DEPLOY}"
                elif line.startswith("probe_cmd:"):
                    lines[index] = f"probe_cmd: {FIXED_PROBE}"
            payload["document"] = "\n".join(lines)
            result["payload"] = payload
            return dict(outcome, result=result)

    gate_root = root / "orchestrator"
    gate_root.mkdir(parents=True, exist_ok=True)
    orchestrator = Orchestrator(
        gate_root / "runs",
        config=load_config(gate_root / "missing.toml"),
        direct_executor=_BadPlanner(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion("invalid http probe contract")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tasks = {str(item.get("id")): item for item in state.get("tasks") or []}
    status = state.get("status")
    _ok(
        status in {"needs_human", "failed"},
        f"非法 test.md 应在规划门禁被拒并停在 needs_human/failed，实际 status={status!r}",
    )
    _ok(
        (tasks.get("P-TEST") or {}).get("status") not in {None, "DONE", "READY"},
        f"P-TEST 不应通过门禁，实际 {(tasks.get('P-TEST') or {}).get('status')!r}",
    )
    _ok(
        not any(item.get("kind") == "coding" for item in tasks.values()),
        f"门禁失败后不应生成 coding 任务：{sorted(tasks)}",
    )
    names = {str(item.get("event")) for item in events if isinstance(item, dict)}
    _ok(
        not ({"task_graph_sealed", "run_completed"} & names),
        f"门禁失败后不应有封存/完成事件：{sorted(names)}",
    )
    _ok(manifest.get("sealed_at") is None, f"manifest 不应封存，实际：{manifest!r}")
    return f"status={status},P-TEST={(tasks.get('P-TEST') or {}).get('status')},sealed=false"


def _prompt_case() -> str:
    from se.runtime import planning_request

    system = planning_request("P-TEST", idea="x")["system"]
    required = (
        "subprocess.Popen",
        "multiprocessing.Process",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
        "禁止留下任何后台进程",
        "deploy_cmd 只做轻量准备并快速退出",
        "服务只能在 probe_cmd 内启动",
        "finally",
        "atexit",
        "禁止写死任何本地端口",
        "('127.0.0.1', 0)",
        "getsockname()[1]",
        "### TC-01",
        "deploy_cmd:",
        "probe_cmd:",
        "在同一 TC 块内用续行写 Python 代码",
        "分号后禁止直接接",
    )
    missing = [token for token in required if token not in system]
    _ok(not missing, f"P-TEST 提示词缺少契约 token：{missing!r}")
    docs = (REPO / "docs" / "spec-doc-contracts.md").read_text(encoding="utf-8")
    for token in ("W5", "W6", "deploy_cmd", "固定端口", "subprocess.Popen"):
        _ok(token in docs, f"docs/spec-doc-contracts.md 缺少 {token!r}")
    tests = (REPO / "tests" / "unit" / "test_planning_prompts.py").read_text(encoding="utf-8")
    _ok("('127.0.0.1', 0)" in tests, "test_planning_prompts.py 未同步新提示词断言")
    return f"tokens={len(required)}"


def _run_isolated(cmd: list[str], label: str, timeout_s: int) -> subprocess.CompletedProcess[str]:
    env = _isolated_env()
    env["PYTHONPATH"] = str(REPO / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            cmd,
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"#79 `{label}` 超过 {timeout_s}s 未完成") from None
    if proc.returncode != 0:
        raise AssertionError(
            f"#79 `{label}` 退出码 {proc.returncode}，期望 0\n"
            f"STDOUT:{(proc.stdout or '')[-1200:]}\nSTDERR:{(proc.stderr or '')[-1200:]}"
        )
    return proc


def _regressions() -> str:
    pytest_cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/unit/test_probe.py",
        "tests/unit/test_contracts_schema.py",
        "tests/unit/test_planning_prompts.py",
    ]
    pytest_proc = _run_isolated(pytest_cmd, "pytest probe/schema/prompts", VERIFY_TIMEOUT_S)
    lines = [line.strip() for line in (pytest_proc.stdout or "").splitlines() if line.strip()]
    _ok(lines and "passed" in lines[-1], f"pytest 摘要异常：{lines[-1:]!r}")
    for script, prefix in (("ticket_78.py", "OK #78"), ("ticket_77.py", "OK #77")):
        _ok((REPO / "tools" / "verify" / script).is_file(), f"缺少 {script}")
        proc = _run_isolated(
            [sys.executable, str(REPO / "tools" / "verify" / script)],
            f"tools/verify/{script}",
            VERIFY_TIMEOUT_S,
        )
        out_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        _ok(
            any(line.startswith(prefix) for line in out_lines),
            f"{script} 未打印 {prefix} 通过行：STDOUT={(proc.stdout or '')[-600:]!r}",
        )
    return f"pytest=({lines[-1]}),ticket_77=ok,ticket_78=ok"


def _run() -> int:
    with tempfile.TemporaryDirectory(prefix="se-verify-79-") as raw_tmp:
        tmp = Path(raw_tmp)
        schema_summary = _schema_cases(tmp / "schema")
        cli_summary = _cli_case(tmp / "cli")
        gate_summary = _planning_gate_case(tmp / "gate")
    prompt_summary = _prompt_case()
    regression_summary = _regressions()
    print(
        f"OK #79 schema=({schema_summary}) cli=({cli_summary}) "
        f"planning_gate=({gate_summary}) prompt=({prompt_summary}) "
        f"regressions=({regression_summary})"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if not str(exc).startswith("#79"):
            exc = AssertionError(f"#79 {exc}")
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - surface clear red failure
        print(f"#79 未预期错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
