#!/usr/bin/env python3
"""#78 验收：test.md 的 deploy_cmd/probe_cmd Python 语法静态门禁（D-098 独立编写）。

仅经包根公开入口 ``se.contracts.check_schema`` / ``se.config.load_config`` /
``se.orchestrator.Orchestrator`` / ``se.runtime.PlanningExecutor`` 与仓库文件离线
校验 BACKLOG #78：

1. 经公开 ``check_schema(run_dir)`` 对最小合法 run 的临时 ``artifacts/test.md``
   做行为矩阵：``python -c "x=1; def post(): return 1"``（probe 与 deploy）被
   结构化 W2 issue 拒绝（file=artifacts/test.md，path=tc.TC-01.<field>，message
   指出 Python 语法错误）；括号/引号未闭合、非法缩进、``python3 -c`` 同样被拒；
   合法单行分号、合法多行续行（#77 风格）、无 ``-c`` 的 Python 命令、非 Python
   命令（``node -e``）均无 findings；带写文件副作用的探针代码只编译不执行，标记
   文件不得出现。
2. 经公开 CLI 入口 ``python -m se check <run-id>``（子进程，PYTHONPATH=src）
   验证干净 run 退出 0，非法 test.md 退出 1 且 stdout JSON 行含结构化 issue。
3. 经公开 ``Orchestrator`` + 离线 fake ``PlanningExecutor``（P-TEST 输出非法
   probe_cmd）+ ``PlanningExecutor.verify``，验证非法 test.md 在规划门禁被拒：
   P-TEST 未通过、无 P-TASK/coding 票或任务、无封存/完成事件、manifest 未封存。
4. 子进程运行 ``tools/verify/ticket_75.py`` 与 ``ticket_77.py`` 回归退出 0
   （多行探针、design-section 锚点与提示词基线由实现方保持通过）。

全部通过打印一行 ``OK #78 ...`` 并退出 0；失败抛带 ``#78`` 前缀的
AssertionError（退出码 1）。全程离线、不联网、不启动被测命令、不调用模型、
不读取或打印任何密钥值。
"""

from __future__ import annotations

import json
import os
import shutil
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

RUN_ID = "run-78"
VALID_EMPTY = 'python -c "import sys; sys.exit(0)"'
VALID_SINGLE = "python -c \"import sys; x = 1; assert x == 1, 'ok'; sys.exit(0)\""
INVALID_MINIMAL = 'python -c "x=1; def post(): return 1"'
INVALID_DEPLOY = 'python -c "x=1; def deploy(): return 1"'
INVALID_UNCLOSED_PAREN = 'python -c "print(1"'
INVALID_UNCLOSED_QUOTE = 'python -c "x = \'abc"'
INVALID_PYTHON3 = 'python3 -c "x=1; def post(): return 1"'
INVALID_BAD_INDENT = 'python -c "\nif True:\n    x = 1\n  y = 2\n"'
VALID_MULTILINE_DEPLOY = (
    'python -c "\n'
    "try:\n"
    "    value = 1\n"
    "except Exception:\n"
    "    value = 2\n"
    "else:\n"
    "    value = 3\n"
    "finally:\n"
    "    value += 1\n"
    "if value != 4:\n"
    "    raise SystemExit(1)\n"
    '"'
)
VALID_MULTILINE_PROBE = (
    'python -c "\n'
    "from pathlib import Path\n"
    "try:\n"
    "    value = 1\n"
    "except Exception:\n"
    "    value = 0\n"
    "if value != 1:\n"
    "    raise SystemExit(5)\n"
    '"'
)

VERIFY_TIMEOUT_S = 480
CLI_TIMEOUT_S = 90
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#78"):
            text = f"#78 {text}"
        raise AssertionError(text)


def _isolated_env() -> dict[str, str]:
    """Copy host env without provider switches or secret-like variables (names only)."""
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
    doc_id: str,
    doc_type: str,
    role: str,
    version: str,
    depends: str,
    body: str,
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: {version}\ndepends_on: [{depends}]\nauthor_role: {role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _test_body(deploy: str, probe: str, tc_id: str = "TC-01") -> str:
    return (
        f"### {tc_id}\n\n"
        "requirement: REQ-01\n"
        "preconditions: 临时目录\n"
        "input: 本地离线输入\n"
        "expected: 可观察结果\n"
        f"deploy_cmd: {deploy}\n"
        f"probe_cmd: {probe}\n"
    )


def _write_run(tmp_root: Path, test_body: str) -> Path:
    """Create a clean, schema-valid run fixture under ``tmp_root/runs/run-78``."""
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
        "test.md": _doc(
            "test",
            "test",
            "tester",
            "66666666",
            "spec@44444444",
            test_body,
        ),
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
    (run / "manifest.json").write_text('{"sealed_at": "2026-12-20T00:00:00Z"}\n', encoding="utf-8")
    return run


def _syntax_issue(findings: Any, path: str, label: str) -> str:
    _ok(isinstance(findings, list), f"{label} check_schema 必须返回 list，实际：{findings!r}")
    candidates = [
        item
        for item in findings
        if isinstance(item, dict)
        and item.get("file") == "artifacts/test.md"
        and item.get("rule") == "W2"
        and item.get("path") == path
    ]
    _ok(
        candidates,
        f"{label} 期望结构化 issue（file=artifacts/test.md, rule=W2, path={path}），"
        f"实际：{findings!r}",
    )
    messages = [str(item.get("message", "")) for item in candidates]
    matched = [
        message
        for message in messages
        if "syntax" in message.lower() or "语法" in message or "SyntaxError" in message
    ]
    _ok(matched, f"{label} 的 issue message 未指出 Python 语法错误：{messages!r}")
    return matched[0]


def _load_check_schema() -> Callable[[str | Path], list[dict[str, Any]]]:
    try:
        from se.contracts import check_schema
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#78 公开入口 se.contracts.check_schema 不可用：{exc}") from None
    return check_schema


def _schema_cases(root: Path) -> str:
    check_schema = _load_check_schema()
    root.mkdir(parents=True, exist_ok=True)

    valid = _write_run(root / "valid", _test_body(VALID_SINGLE, VALID_SINGLE))
    baseline = check_schema(valid)
    _ok(baseline == [], f"合法基线 run 应无 findings，实际：{baseline!r}")

    # (a) exact minimal invalid sample in probe_cmd.
    minimal = _write_run(root / "minimal", _test_body(VALID_EMPTY, INVALID_MINIMAL))
    _syntax_issue(check_schema(minimal), "tc.TC-01.probe_cmd", "(a) 最小非法 probe")

    # (b) both fields, unclosed paren/quote, bad indent, python3.
    invalid_matrix = (
        ("(b) 非法 deploy", INVALID_DEPLOY, VALID_EMPTY, "tc.TC-01.deploy_cmd"),
        (
            "(b) deploy 括号未闭合",
            INVALID_UNCLOSED_PAREN,
            VALID_EMPTY,
            "tc.TC-01.deploy_cmd",
        ),
        (
            "(b) probe 引号未闭合",
            VALID_EMPTY,
            INVALID_UNCLOSED_QUOTE,
            "tc.TC-01.probe_cmd",
        ),
        (
            "(b) deploy 非法缩进",
            INVALID_BAD_INDENT,
            VALID_EMPTY,
            "tc.TC-01.deploy_cmd",
        ),
        (
            "(b) probe python3 分号后 def",
            VALID_EMPTY,
            INVALID_PYTHON3,
            "tc.TC-01.probe_cmd",
        ),
    )
    for index, (label, deploy, probe, expected_path) in enumerate(invalid_matrix):
        run = _write_run(root / f"invalid-{index}", _test_body(deploy, probe))
        _syntax_issue(check_schema(run), expected_path, label)

    # (c) no false positives.
    valid_matrix = (
        ("(c) 合法单行分号", VALID_SINGLE, VALID_SINGLE),
        ("(c) 合法多行续行", VALID_MULTILINE_DEPLOY, VALID_MULTILINE_PROBE),
        ("(c) 无 -c 的 Python 命令", VALID_EMPTY, "python script.py --check"),
        ("(c) 非 Python 命令 node -e", "node --version", "node -e \"console.log('ok')\""),
    )
    for index, (label, deploy, probe) in enumerate(valid_matrix):
        run = _write_run(root / f"valid-{index}", _test_body(deploy, probe))
        findings = check_schema(run)
        _ok(findings == [], f"{label} 不应被误报，实际：{findings!r}")

    # Static-only proof: code with file-write side effects must be compiled, never run.
    marker_valid = root / "static-valid-marker.txt"
    marker_invalid = root / "static-invalid-marker.txt"
    side_effect_ok = (
        f'python -c "from pathlib import Path; '
        f"Path('{marker_valid.as_posix()}').write_text('ran')\""
    )
    run_ok = _write_run(root / "static-valid", _test_body(VALID_EMPTY, side_effect_ok))
    findings = check_schema(run_ok)
    _ok(findings == [], f"(c) 带副作用合法代码不应被误报，实际：{findings!r}")
    _ok(not marker_valid.exists(), "(c) 静态检查执行了合法探针代码（副作用标记文件出现）")

    side_effect_bad = (
        f'python -c "from pathlib import Path; '
        f"Path('{marker_invalid.as_posix()}').write_text('ran'); "
        f'x=1; def post(): return 1"'
    )
    run_bad = _write_run(root / "static-invalid", _test_body(VALID_EMPTY, side_effect_bad))
    _syntax_issue(check_schema(run_bad), "tc.TC-01.probe_cmd", "(c) 带副作用非法探针")
    _ok(not marker_invalid.exists(), "(c) 静态检查执行了非法探针代码（副作用标记文件出现）")
    return "minimal=W2,b_fields=5,c_valid=4,static=noexec"


def _cli_case(root: Path) -> str:
    def run_cli(cwd: Path) -> subprocess.CompletedProcess[str]:
        env = _isolated_env()
        env["PYTHONPATH"] = str(REPO / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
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
        except subprocess.TimeoutExpired:
            raise AssertionError(f"#78 `se check` 超过 {CLI_TIMEOUT_S}s 未完成") from None
        except OSError as exc:
            raise AssertionError(f"#78 无法启动 `se check`：{type(exc).__name__}: {exc}") from None

    clean_root = root / "clean"
    _write_run(clean_root, _test_body(VALID_SINGLE, VALID_EMPTY))
    clean = run_cli(clean_root)
    _ok(
        clean.returncode == 0,
        f"(d) 干净 run 的 se check 应退出 0，实际 {clean.returncode}\n"
        f"STDOUT:{(clean.stdout or '')[-800:]}\nSTDERR:{(clean.stderr or '')[-800:]}",
    )

    bad_root = root / "bad"
    _write_run(bad_root, _test_body(VALID_EMPTY, INVALID_MINIMAL))
    bad = run_cli(bad_root)
    _ok(
        bad.returncode != 0,
        f"(d) 非法 test.md 的 se check 应退出非 0，实际 0\nSTDOUT:{(bad.stdout or '')[-800:]}",
    )
    output = bad.stdout or ""
    _ok(
        "artifacts/test.md" in output, f"(d) CLI 输出缺少 file=artifacts/test.md：{output[-800:]!r}"
    )
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    findings: list[dict[str, Any]] = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            findings.append(item)
    _syntax_issue(findings, "tc.TC-01.probe_cmd", "(d) se check 输出")
    return f"clean_exit={clean.returncode},bad_exit={bad.returncode},issue=W2"


def _planning_gate_case(root: Path) -> str:
    try:
        from se.config import load_config
        from se.orchestrator import Orchestrator
        from se.runtime import PlanningExecutor
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#78 公开编排入口不可用：{exc}") from None

    class _InvalidTestPlanner(PlanningExecutor):
        """Deterministic offline planner whose P-TEST document has invalid probe syntax."""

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
            replaced = False
            for index, line in enumerate(lines):
                if line.startswith("probe_cmd:"):
                    lines[index] = f"probe_cmd: {INVALID_MINIMAL}"
                    replaced = True
            _ok(replaced, "(e) PlanningExecutor 生成的 test.md 缺少 probe_cmd 行")
            payload["document"] = "\n".join(lines)
            result["payload"] = payload
            return dict(outcome, result=result)

    root.mkdir(parents=True, exist_ok=True)
    orchestrator = Orchestrator(
        root / "runs",
        config=load_config(root / "missing.toml"),
        direct_executor=_InvalidTestPlanner(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion("invalid test.md planning gate")

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tasks = {str(item.get("id")): item for item in state.get("tasks") or []}
    tickets = list(state.get("tickets") or [])

    status = state.get("status")
    _ok(
        status in {"needs_human", "failed"},
        f"(e) 非法 test.md 应在规划门禁被拒并停在 needs_human/failed，实际 status={status!r}",
    )
    test_task = tasks.get("P-TEST") or {}
    _ok(
        test_task.get("status") not in {None, "DONE", "READY"},
        f"(e) P-TEST 不应通过门禁，实际 status={test_task.get('status')!r}",
    )
    attempts = test_task.get("attempts") or []
    _ok(
        attempts and attempts[-1].get("outcome") != "PASS",
        f"(e) P-TEST 最后一次尝试不应为 PASS，实际 attempts={attempts!r}",
    )
    p_task_tickets = [item for item in tickets if item.get("task_id") == "P-TASK"]
    _ok(p_task_tickets == [], f"(e) P-TASK 不应派发任何票，实际：{p_task_tickets!r}")
    coding_tickets = [
        item
        for item in tickets
        if item.get("role") == "coder" or item.get("kind") in {"coding", "test-code"}
    ]
    _ok(coding_tickets == [], f"(e) 不应派发 coding 票，实际：{coding_tickets!r}")
    coding_tasks = [
        item
        for item in state.get("tasks") or []
        if item.get("kind") in {"coding", "test-code"} or item.get("id") == "T1.1"
    ]
    _ok(coding_tasks == [], f"(e) 不应生成 coding 任务，实际：{coding_tasks!r}")
    _ok(
        not any(
            event.get("event") in {"ticket_started", "ticket_finished"}
            and event.get("task_id") == "P-TASK"
            for event in events
        ),
        "(e) 事件流中不应出现 P-TASK 的派发/完成事件",
    )
    _ok(
        not any(event.get("event") in {"task_graph_sealed", "run_completed"} for event in events),
        "(e) 非法 test.md 被拒时不应封存任务图或完成 run",
    )
    _ok(
        not manifest.get("sealed_at"),
        f"(e) 非法 test.md 被拒时 run 不应封存，实际 sealed_at={manifest.get('sealed_at')!r}",
    )
    return f"status={status},P-TEST={test_task.get('status')},P-TASK=0,coding=0,sealed=false"


def _run_verify(script_name: str, ok_prefix: str) -> str:
    script = REPO / "tools" / "verify" / script_name
    _ok(script.is_file(), f"缺少既有 verify 脚本：tools/verify/{script_name}")
    uv = shutil.which("uv")
    if uv is not None:
        argv = [uv, "run", "python", f"tools/verify/{script_name}"]
        label = f"uv run python tools/verify/{script_name}"
    else:
        argv = [sys.executable, f"tools/verify/{script_name}"]
        label = f"python tools/verify/{script_name}"
    try:
        proc = subprocess.run(
            argv,
            cwd=REPO,
            env=_isolated_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=VERIFY_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"#78 回归 `{label}` 超过 {VERIFY_TIMEOUT_S}s 未完成") from None
    except OSError as exc:
        raise AssertionError(f"#78 无法启动回归 `{label}`：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        out_tail = (proc.stdout or "").strip()[-1500:]
        err_tail = (proc.stderr or "").strip()[-1500:]
        raise AssertionError(
            f"#78 回归 `{label}` 退出码 {proc.returncode}，期望 0\n"
            f"STDOUT:\n{out_tail}\nSTDERR:\n{err_tail}"
        )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    ok_line = next((line for line in reversed(lines) if line.startswith(ok_prefix)), None)
    _ok(
        ok_line is not None,
        f"tools/verify/{script_name} 未打印 {ok_prefix} 通过行；"
        f"STDOUT={(proc.stdout or '')[-800:]!r}",
    )
    return ok_line


def _run() -> int:
    with tempfile.TemporaryDirectory(prefix="se-verify-78-") as raw_tmp:
        tmp = Path(raw_tmp)
        schema_summary = _schema_cases(tmp / "schema")
        cli_summary = _cli_case(tmp / "cli")
        gate_summary = _planning_gate_case(tmp / "gate")
    reg75 = _run_verify("ticket_75.py", "OK #75")
    reg77 = _run_verify("ticket_77.py", "OK #77")
    _ok(bool(reg75) and bool(reg77), "#78 既有 verify 回归未通过")
    print(
        f"OK #78 schema=({schema_summary}) cli=({cli_summary}) "
        f"planning_gate=({gate_summary}) regressions=(ticket_75=ok,ticket_77=ok)"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if str(exc).startswith("#78"):
            raise
        raise AssertionError(f"#78 {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#78 未预期异常 {type(exc).__name__}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
