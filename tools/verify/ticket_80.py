#!/usr/bin/env python3
"""#80 验收：P-TEST 内联 Python 探针导入静态门禁 W7（D-098 独立编写）。

仅经包根公开入口 ``se.contracts.check_schema`` / ``se.config.load_config`` /
``se.orchestrator.Orchestrator`` / ``se.runtime.PlanningExecutor`` /
``se.runtime.planning_request`` 与公开 CLI ``python -m se check`` 离线校验：

1. 用失败 run 20261221T051240278199Z-65d12aca 的 9 条真实非法导入行合成自包含
   9-TC test.md（不依赖历史 runs/），每条 probe_cmd 均报 W7（file=artifacts/test.md，
   path=tc.TC-xx.probe_cmd，message 指出违规模块并可操作）；deploy_cmd 非法导入
   同样报 W7；把 9 条探针改为 ``from http import cookiejar`` 后全绿。
2. 通用导入矩阵：拒绝 ``import cookiejar``、多名称导入、``from cookiejar import ...``、
   别名、相对导入（含裸相对）、嵌套/惰性导入、非 cookiejar 的普通第三方模块、
   多行探针、续行拼接与 python3；放行 ``from http import cookiejar``、
   ``import http.cookiejar``、多名称标准库导入、``__future__``、字符串/注释中的
   ``cookiejar``、非 Python 命令与无 ``-c`` 的 Python 命令。语法错误只报 W2，
   不重复报 W7；带文件副作用的代码不得被执行。
3. 公开 CLI ``python -m se check <run>`` 对干净 run 退出 0，对非法 test.md 输出
   W7 JSON 行且退出非 0。
4. 规划门禁：``PlanningExecutor.verify({"task_id": "P-TEST"}, ...)`` 拒绝非法导入
   test.md、接受合法 HTTP cookiejar 导入；经公开 ``Orchestrator`` + 离线 fake
   ``PlanningExecutor`` 确认 P-TEST 未冻结/未 DONE、状态为 failed/needs_human、
   无 P-TASK/coding 票或任务、无封存/完成事件、manifest.sealed_at 为 None。
5. P-TEST 提示词（planning_request）明确内联探针只能使用标准库顶层模块并给出
   ``from http import cookiejar`` / ``import http.cookiejar`` 示例，保留 W5/W6/
   动态端口既有 token；docs/spec-doc-contracts.md 同步 W7 规则描述。
6. 隔离环境回归：pytest（schema/prompts/probe）与 ticket_77/78/79 verify 退出 0。

全部通过打印一行 ``OK #80 ...`` 并退出 0；失败抛带 ``#80`` 前缀的
AssertionError（退出码 1）。全程离线、不执行被测探针命令、不联网、不调用模型、
不读取或打印任何密钥值。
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

RUN_ID = "run-80"
VALID_EMPTY = 'python -c "import sys; sys.exit(0)"'
VALID_HTTP_FROM = 'python -c "from http import cookiejar; assert cookiejar.CookieJar() is not None"'
VALID_HTTP_IMPORT = (
    'python -c "import http.cookiejar; assert http.cookiejar.CookieJar() is not None"'
)
VALID_STDLIB_MULTI = (
    'python -c "import json,os,socket,subprocess,sys,urllib.request; '
    'assert sys.version_info[0] == 3"'
)
VALID_MULTILINE_HTTP = (
    'python -c "\n'
    "from http import cookiejar\n"
    "import http.cookiejar\n"
    "assert cookiejar.CookieJar() is not None and http.cookiejar.CookieJar() is not None\n"
    '"'
)
VALID_FUTURE_STDLIB = (
    'python -c "from __future__ import annotations; from pathlib import Path; '
    'assert Path is not None"'
)
VALID_ALIASED_HTTP = (
    'python -c "import http.cookiejar as cj; from http import cookiejar as cj2; assert cj and cj2"'
)
STRING_LITERAL_PROBE = "python -c \"print('import cookiejar')\""
COMMENT_LITERAL_PROBE = (
    "python -c \"\n# import cookiejar\nx = 'from cookiejar import CookieJar'\nassert x\n\""
)
NON_PYTHON_PROBE = "node -e \"console.log('import cookiejar')\""

# Real illegal import lines from runs/20261221T051240278199Z-65d12aca/artifacts/test.md
# lines 20, 62, 112, 172, 227, 283, 333, 380, 431 (embedded, no runs/ dependency).
_REAL_IMPORT = "import json,os,socket,subprocess,sys,time,urllib.request,urllib.error,cookiejar"
REAL_FAILURE_IMPORTS: tuple[tuple[str, str], ...] = (
    ("TC-01", _REAL_IMPORT),
    ("TC-02", f"{_REAL_IMPORT},datetime"),
    ("TC-03", _REAL_IMPORT),
    ("TC-04", _REAL_IMPORT),
    ("TC-05", _REAL_IMPORT),
    ("TC-06", _REAL_IMPORT),
    ("TC-07", _REAL_IMPORT),
    ("TC-08", _REAL_IMPORT),
    ("TC-09", f"{_REAL_IMPORT},re"),
)

BAD_COOKIEJAR = 'python -c "import cookiejar"'
BAD_MULTI = 'python -c "import json,os,socket,cookiejar"'
BAD_FROM = 'python -c "from cookiejar import CookieJar"'
BAD_ALIAS = 'python -c "import cookiejar as cj"'
BAD_GENERIC = 'python -c "import json,os,myproject"'
BAD_INSTALLED_THIRD_PARTY = 'python -c "import pytest"'
BAD_RELATIVE = 'python -c "from .foo import bar"'
BAD_RELATIVE_BARE = 'python -c "from . import foo"'
BAD_NESTED_LAZY = 'python -c "\ndef lazy():\n    import cookiejar\n"'
BAD_PYTHON3 = 'python3 -c "import cookiejar"'
MULTILINE_BAD_PROBE = 'python -c "\nimport json,os\nimport cookiejar\nassert True\n"'
CONTINUED_IMPORT_BAD_PROBE = 'python -c "\nimport json, \\\n    cookiejar\n"'
CONTINUATION_JOIN_BAD_PROBE = 'python -c "import json,os; \\\nimport cookiejar"'
SYNTAX_BAD_PROBE = 'python -c "import json,cookiejar,"'
SYNTAX_BAD_DEPLOY = 'python -c "from cookiejar import ("'

VERIFY_TIMEOUT_S = 600
PYTEST_TIMEOUT_S = 300
CLI_TIMEOUT_S = 120
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})
_GUIDANCE_TERMS = (
    "stdlib",
    "standard library",
    "标准库",
    "sys.stdlib_module_names",
    "sys.builtin_module_names",
    "http.cookiejar",
    "from http",
    "顶层",
    "top-level",
)


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#80"):
            text = f"#80 {text}"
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
        f"created_at: 2026-12-21T00:00:00Z\n{extra}---\n\n{body}"
    )


def _tc_block(tc_id: str, deploy: str, probe: str) -> str:
    return (
        f"### {tc_id}\n\nrequirement: REQ-01\npreconditions: 临时目录\n"
        f"input: 本地离线输入\nexpected: 可观察结果\ndeploy_cmd: {deploy}\n"
        f"probe_cmd: {probe}\n"
    )


def _test_body(deploy: str, probe: str, tc_id: str = "TC-01") -> str:
    return _tc_block(tc_id, deploy, probe)


def _write_run(tmp_root: Path, test_body: str) -> Path:
    """Create a self-contained schema-valid run fixture under ``tmp_root``."""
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


def _only_rule(
    findings: Any, rule: str, expected_paths: set[str], label: str
) -> list[dict[str, Any]]:
    _ok(isinstance(findings, list), f"{label} check_schema 必须返回 list，实际：{findings!r}")
    non_dict = [item for item in findings if not isinstance(item, dict)]
    _ok(not non_dict, f"{label} findings 必须均为 dict，实际：{findings!r}")
    rules = {str(item.get("rule")) for item in findings}
    paths = {str(item.get("path")) for item in findings}
    files = {str(item.get("file")) for item in findings}
    _ok(
        rules == {rule},
        f"{label} 期望仅规则 {rule}，实际 rules={sorted(rules)}，findings={findings!r}",
    )
    _ok(
        paths == expected_paths,
        f"{label} 期望路径 {sorted(expected_paths)}，实际 {sorted(paths)}，findings={findings!r}",
    )
    _ok(
        files == {"artifacts/test.md"},
        f"{label} 期望 file=artifacts/test.md，实际 {sorted(files)}，findings={findings!r}",
    )
    return findings


def _w7_issue(
    findings: Any,
    path: str,
    label: str,
    *,
    tokens: tuple[str, ...] = (),
) -> dict[str, Any]:
    _ok(isinstance(findings, list), f"{label} check_schema 必须返回 list，实际：{findings!r}")
    matches = [
        item
        for item in findings
        if isinstance(item, dict)
        and item.get("file") == "artifacts/test.md"
        and item.get("rule") == "W7"
        and item.get("path") == path
    ]
    _ok(
        matches,
        f"{label} 期望 file=artifacts/test.md rule=W7 path={path}，实际：{findings!r}",
    )
    messages = [str(item.get("message", "")) for item in matches]
    _ok(all(message.strip() for message in messages), f"{label} W7 message 不得为空：{matches!r}")
    if tokens:
        lowered = [message.lower() for message in messages]
        matched = [
            message
            for message, lower in zip(messages, lowered, strict=True)
            if any(token.lower() in lower for token in tokens)
        ]
        _ok(
            matched,
            f"{label} W7 message 未指出违规导入（期望含 {tokens!r} 任一）：{messages!r}",
        )
    actionable = [
        message for message in messages if any(term in message.lower() for term in _GUIDANCE_TERMS)
    ]
    _ok(
        actionable,
        f"{label} W7 message 缺少可操作修复提示（应指向标准库顶层模块/正确写法）：{messages!r}",
    )
    return matches[0]


def _w2_issue(findings: Any, path: str, label: str) -> dict[str, Any]:
    matches = [
        item
        for item in findings
        if isinstance(item, dict)
        and item.get("file") == "artifacts/test.md"
        and item.get("rule") == "W2"
        and item.get("path") == path
    ]
    _ok(matches, f"{label} 期望 file=artifacts/test.md rule=W2 path={path}，实际：{findings!r}")
    messages = [str(item.get("message", "")) for item in matches]
    matched = [
        message
        for message in messages
        if "syntax" in message.lower() or "语法" in message or "SyntaxError" in message
    ]
    _ok(matched, f"{label} 的 W2 message 未指出 Python 语法错误：{messages!r}")
    return matches[0]


def _schema_cases(root: Path) -> str:
    from se.contracts import check_schema

    root.mkdir(parents=True, exist_ok=True)

    baseline = check_schema(_write_run(root / "baseline", _test_body(VALID_EMPTY, VALID_HTTP_FROM)))
    _ok(baseline == [], f"合法基线 run 应无 findings，实际：{baseline!r}")

    nine_body = "\n".join(
        _tc_block(tc_id, VALID_EMPTY, f'python -c "\n{import_line}\nassert True\n"')
        for tc_id, import_line in REAL_FAILURE_IMPORTS
    )
    nine_findings = check_schema(_write_run(root / "real-nine", nine_body))
    expected_nine = {f"tc.{tc_id}.probe_cmd" for tc_id, _ in REAL_FAILURE_IMPORTS}
    _only_rule(nine_findings, "W7", expected_nine, "失败 run 9 个真实探针")
    for tc_id, _ in REAL_FAILURE_IMPORTS:
        _w7_issue(
            nine_findings,
            f"tc.{tc_id}.probe_cmd",
            f"失败 run {tc_id} probe_cmd",
            tokens=("cookiejar",),
        )

    fixed_body = "\n".join(
        _tc_block(
            tc_id,
            VALID_EMPTY,
            'python -c "\nfrom http import cookiejar\nassert cookiejar.CookieJar() is not None\n"',
        )
        for tc_id, _ in REAL_FAILURE_IMPORTS
    )
    fixed_findings = check_schema(_write_run(root / "real-nine-fixed", fixed_body))
    _ok(
        fixed_findings == [],
        f"9 个真实探针改为 from http import cookiejar 后应通过，实际：{fixed_findings!r}",
    )

    deploy_findings = check_schema(
        _write_run(
            root / "deploy-real",
            _test_body(f'python -c "{_REAL_IMPORT}"', VALID_HTTP_FROM),
        )
    )
    _only_rule(deploy_findings, "W7", {"tc.TC-01.deploy_cmd"}, "deploy_cmd 真实非法导入")
    _w7_issue(
        deploy_findings,
        "tc.TC-01.deploy_cmd",
        "deploy_cmd 真实非法导入",
        tokens=("cookiejar",),
    )

    both_findings = check_schema(
        _write_run(
            root / "both-fields",
            _test_body(f'python -c "{_REAL_IMPORT}"', BAD_COOKIEJAR),
        )
    )
    _only_rule(
        both_findings,
        "W7",
        {"tc.TC-01.deploy_cmd", "tc.TC-01.probe_cmd"},
        "deploy_cmd/probe_cmd 同时非法",
    )
    _w7_issue(both_findings, "tc.TC-01.deploy_cmd", "双字段 deploy_cmd", tokens=("cookiejar",))
    _w7_issue(both_findings, "tc.TC-01.probe_cmd", "双字段 probe_cmd", tokens=("cookiejar",))

    positive_cases: list[tuple[str, str, str]] = [
        ("deploy-http-from", VALID_HTTP_FROM, VALID_EMPTY),
        ("probe-http-from", VALID_EMPTY, VALID_HTTP_FROM),
        ("probe-http-import", VALID_EMPTY, VALID_HTTP_IMPORT),
        ("probe-stdlib-multi", VALID_EMPTY, VALID_STDLIB_MULTI),
        ("both-http", VALID_HTTP_FROM, VALID_HTTP_IMPORT),
        ("probe-multiline-http", VALID_EMPTY, VALID_MULTILINE_HTTP),
        ("probe-future-stdlib", VALID_EMPTY, VALID_FUTURE_STDLIB),
        ("probe-aliased-http", VALID_EMPTY, VALID_ALIASED_HTTP),
        ("probe-string-literal", VALID_EMPTY, STRING_LITERAL_PROBE),
        ("probe-comment-literal", VALID_EMPTY, COMMENT_LITERAL_PROBE),
        ("deploy-node", "node --version", VALID_EMPTY),
        ("probe-node-non-python", VALID_EMPTY, NON_PYTHON_PROBE),
        ("probe-python-script", VALID_EMPTY, "python script.py --check"),
        ("deploy-app-script", "app.py --check", VALID_EMPTY),
        ("python-module-no-c", "python -m http.server --help", "python -m unittest --help"),
    ]
    builtin_only = sorted(
        set(sys.builtin_module_names) - set(sys.stdlib_module_names) - {"__future__"}
    )
    if builtin_only:
        builtin_root = builtin_only[0]
        positive_cases.append(
            (
                f"builtin-only-{builtin_root}",
                VALID_EMPTY,
                f'python -c "import {builtin_root}; assert True"',
            )
        )
    for name, deploy, probe in positive_cases:
        findings = check_schema(_write_run(root / f"pos-{name}", _test_body(deploy, probe)))
        _ok(findings == [], f"W7 正例 {name} 误报：{findings!r}")

    bad_cases: list[tuple[str, str, str, str, tuple[str, ...]]] = [
        ("single", VALID_EMPTY, BAD_COOKIEJAR, "tc.TC-01.probe_cmd", ("cookiejar",)),
        ("multi-name", VALID_EMPTY, BAD_MULTI, "tc.TC-01.probe_cmd", ("cookiejar",)),
        ("from-import", VALID_EMPTY, BAD_FROM, "tc.TC-01.probe_cmd", ("cookiejar",)),
        ("alias", VALID_EMPTY, BAD_ALIAS, "tc.TC-01.probe_cmd", ("cookiejar",)),
        ("generic", VALID_EMPTY, BAD_GENERIC, "tc.TC-01.probe_cmd", ("myproject",)),
        (
            "installed-third-party",
            VALID_EMPTY,
            BAD_INSTALLED_THIRD_PARTY,
            "tc.TC-01.probe_cmd",
            ("pytest",),
        ),
        (
            "relative-from",
            VALID_EMPTY,
            BAD_RELATIVE,
            "tc.TC-01.probe_cmd",
            ("relative", "相对", ".foo", "foo"),
        ),
        (
            "relative-bare",
            VALID_EMPTY,
            BAD_RELATIVE_BARE,
            "tc.TC-01.probe_cmd",
            ("relative", "相对", "foo", "level"),
        ),
        ("nested-lazy", VALID_EMPTY, BAD_NESTED_LAZY, "tc.TC-01.probe_cmd", ("cookiejar",)),
        ("python3-inline", VALID_EMPTY, BAD_PYTHON3, "tc.TC-01.probe_cmd", ("cookiejar",)),
        (
            "multiline",
            VALID_EMPTY,
            MULTILINE_BAD_PROBE,
            "tc.TC-01.probe_cmd",
            ("cookiejar",),
        ),
        (
            "continued-import",
            VALID_EMPTY,
            CONTINUED_IMPORT_BAD_PROBE,
            "tc.TC-01.probe_cmd",
            ("cookiejar",),
        ),
        (
            "continuation-join",
            VALID_EMPTY,
            CONTINUATION_JOIN_BAD_PROBE,
            "tc.TC-01.probe_cmd",
            ("cookiejar",),
        ),
        ("deploy-cookiejar", BAD_COOKIEJAR, VALID_HTTP_FROM, "tc.TC-01.deploy_cmd", ("cookiejar",)),
        ("deploy-from-cookiejar", BAD_FROM, VALID_EMPTY, "tc.TC-01.deploy_cmd", ("cookiejar",)),
    ]
    for name, deploy, probe, path, tokens in bad_cases:
        findings = check_schema(_write_run(root / f"neg-{name}", _test_body(deploy, probe)))
        _only_rule(findings, "W7", {path}, f"W7 反例 {name}")
        _w7_issue(findings, path, f"W7 反例 {name}", tokens=tokens)

    for name, deploy, probe, path in (
        ("syntax-probe", VALID_EMPTY, SYNTAX_BAD_PROBE, "tc.TC-01.probe_cmd"),
        ("syntax-deploy", SYNTAX_BAD_DEPLOY, VALID_EMPTY, "tc.TC-01.deploy_cmd"),
    ):
        findings = check_schema(_write_run(root / f"w2-{name}", _test_body(deploy, probe)))
        _only_rule(findings, "W2", {path}, f"语法错误 {name}")
        _w2_issue(findings, path, f"语法错误 {name}")

    marker_bad = root / "w7-side-effect-bad.txt"
    code_bad = (
        'python -c "import cookiejar; from pathlib import Path; '
        f"Path('{marker_bad.as_posix()}').write_text('ran')\""
    )
    findings_bad = check_schema(_write_run(root / "static-bad", _test_body(VALID_EMPTY, code_bad)))
    _only_rule(findings_bad, "W7", {"tc.TC-01.probe_cmd"}, "W7 静态检查反例")
    _w7_issue(findings_bad, "tc.TC-01.probe_cmd", "W7 静态检查反例", tokens=("cookiejar",))
    _ok(not marker_bad.exists(), "W7 静态检查执行了探针代码（副作用标记文件出现）")

    marker_ok = root / "w7-side-effect-ok.txt"
    code_ok = (
        'python -c "from http import cookiejar; from pathlib import Path; '
        f"Path('{marker_ok.as_posix()}').write_text('ran')\""
    )
    findings_ok = check_schema(_write_run(root / "static-ok", _test_body(VALID_EMPTY, code_ok)))
    _ok(findings_ok == [], f"带副作用的合法导入不应误报：{findings_ok!r}")
    _ok(not marker_ok.exists(), "静态检查执行了合法探针代码（副作用标记文件出现）")

    return (
        f"real9=9,deploy=W7,pos={len(positive_cases)},neg={len(bad_cases)},"
        "syntax=W2-only,static=noexec"
    )


def _parse_json_lines(text: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            findings.append(item)
    return findings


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
            raise AssertionError(f"#80 `se check` 超过 {CLI_TIMEOUT_S}s 未完成") from None
        except OSError as exc:
            raise AssertionError(f"#80 无法启动 `se check`：{type(exc).__name__}: {exc}") from None

    clean_root = root / "clean"
    _write_run(clean_root, _test_body(VALID_EMPTY, VALID_HTTP_FROM))
    clean = run_cli(clean_root)
    _ok(
        clean.returncode == 0,
        f"干净 run 的 se check 应退出 0，实际 {clean.returncode}\n"
        f"STDOUT:{(clean.stdout or '')[-800:]}\nSTDERR:{(clean.stderr or '')[-800:]}",
    )
    if clean.stdout and "W7" in clean.stdout:
        raise AssertionError(f"#80 干净 run 的 se check 不应输出 W7：{clean.stdout[-800:]!r}")

    bad_root = root / "bad"
    _write_run(bad_root, _test_body(VALID_EMPTY, BAD_COOKIEJAR))
    bad = run_cli(bad_root)
    _ok(
        bad.returncode != 0,
        f"非法 test.md 的 se check 应退出非 0，实际 0\n"
        f"STDOUT:{(bad.stdout or '')[-800:]}\nSTDERR:{(bad.stderr or '')[-800:]}",
    )
    findings = _parse_json_lines(bad.stdout or "")
    _only_rule(findings, "W7", {"tc.TC-01.probe_cmd"}, "se check 输出")
    _w7_issue(findings, "tc.TC-01.probe_cmd", "se check 输出", tokens=("cookiejar",))
    return f"clean_exit={clean.returncode},bad_exit={bad.returncode},rule=W7"


def _planning_gate_case(root: Path) -> str:
    from se.config import load_config
    from se.orchestrator import Orchestrator
    from se.runtime import PlanningExecutor

    verify_root = root / "verify"
    art = verify_root / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    path = art / "test.md"
    doc_front = (
        "---\ndoc_id: test\ntype: test\ndoc_status: draft\nversion: 00000000\n"
        "depends_on: [spec@00000000]\nauthor_role: tester\n"
        "created_at: 2026-12-21T00:00:00Z\n---\n\n"
    )
    for label, deploy, probe, expected in (
        ("W7 probe", VALID_EMPTY, BAD_COOKIEJAR, 1),
        ("W7 deploy", BAD_COOKIEJAR, VALID_EMPTY, 1),
        ("valid from http", VALID_EMPTY, VALID_HTTP_FROM, 0),
        ("valid import http.cookiejar", VALID_EMPTY, VALID_HTTP_IMPORT, 0),
    ):
        path.write_text(doc_front + _test_body(deploy, probe), encoding="utf-8")
        actual = PlanningExecutor.verify({"task_id": "P-TEST"}, verify_root)
        _ok(
            actual == expected,
            f"P-TEST PlanningExecutor.verify {label} 期望 {expected}，实际 {actual}",
        )

    class _IllegalImportPlanner(PlanningExecutor):
        """Deterministic offline planner whose P-TEST probe imports non-stdlib cookiejar."""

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
                    lines[index] = f'probe_cmd: python -c "{_REAL_IMPORT}"'
                    replaced = True
            _ok(replaced, "PlanningExecutor 生成的 test.md 缺少 probe_cmd 行")
            payload["document"] = "\n".join(lines)
            result["payload"] = payload
            return dict(outcome, result=result)

    gate_root = root / "orchestrator"
    gate_root.mkdir(parents=True, exist_ok=True)
    orchestrator = Orchestrator(
        gate_root / "runs",
        config=load_config(gate_root / "missing.toml"),
        direct_executor=_IllegalImportPlanner(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _ticket, _run_dir: 0,
    )
    run_dir = orchestrator.run_to_completion("invalid inline import probe contract")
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
        f"非法 test.md 应在规划门禁被拒并停在 needs_human/failed，实际 status={status!r}",
    )
    p_test = tasks.get("P-TEST") or {}
    _ok(
        p_test.get("status") not in {None, "DONE", "READY"},
        f"P-TEST 不应通过门禁，实际 status={p_test.get('status')!r}",
    )
    attempts = p_test.get("attempts") or []
    _ok(
        attempts and attempts[-1].get("outcome") != "PASS",
        f"P-TEST 最后一次尝试不应为 PASS，实际 attempts={attempts!r}",
    )
    p_task_tickets = [item for item in tickets if item.get("task_id") == "P-TASK"]
    _ok(not p_task_tickets, f"P-TASK 不应派发任何票，实际：{p_task_tickets!r}")
    coding_tickets = [
        item
        for item in tickets
        if item.get("role") == "coder" or item.get("kind") in {"coding", "test-code"}
    ]
    _ok(not coding_tickets, f"不应派发 coding 票，实际：{coding_tickets!r}")
    coding_tasks = [
        item
        for item in state.get("tasks") or []
        if item.get("kind") in {"coding", "test-code"} or item.get("id") == "T1.1"
    ]
    _ok(not coding_tasks, f"不应生成 coding 任务，实际：{coding_tasks!r}")
    _ok(
        not any(
            event.get("event") in {"ticket_started", "ticket_finished"}
            and event.get("task_id") == "P-TASK"
            for event in events
        ),
        "事件流中不应出现 P-TASK 的派发/完成事件",
    )
    names = {str(item.get("event")) for item in events if isinstance(item, dict)}
    _ok(
        not ({"task_graph_sealed", "run_completed"} & names),
        f"非法 test.md 被拒时不应封存任务图或完成 run：{sorted(names)}",
    )
    _ok(manifest.get("sealed_at") is None, f"manifest 不应封存，实际：{manifest!r}")
    artifact = run_dir / "artifacts" / "test.md"
    if artifact.is_file():
        artifact_text = artifact.read_text(encoding="utf-8")
        _ok(
            "doc_status: draft" in artifact_text
            and "doc_status: frozen" not in artifact_text
            and "doc_status: approved" not in artifact_text,
            f"P-TEST 失败后 test.md 不应冻结/批准：{artifact_text[:400]!r}",
        )
    return f"status={status},P-TEST={p_test.get('status')},P-TASK=0,coding=0,sealed=false"


def _prompt_case() -> str:
    from se.runtime import planning_request

    system = planning_request("P-TEST", idea="x")["system"]
    required = (
        "from http import cookiejar",
        "import http.cookiejar",
        "标准库",
        "顶层",
        "subprocess.Popen",
        "('127.0.0.1', 0)",
        "finally",
        "### TC-01",
        "deploy_cmd:",
        "probe_cmd:",
        "禁止写死任何本地端口",
    )
    missing = [token for token in required if token not in system]
    _ok(not missing, f"P-TEST 提示词缺少 W7 导入规则/既有 token：{missing!r}")
    restrictions = ("只能", "仅允许", "只允许", "禁止", "不得", "仅限")
    _ok(
        any(token in system for token in restrictions),
        "P-TEST 提示词未明确限制内联探针只能使用标准库顶层模块",
    )
    boundaries = ("项目模块", "项目代码", "项目内", "相对导入", "非标准库", "第三方")
    _ok(
        any(token in system for token in boundaries),
        "P-TEST 提示词未明确禁止项目模块/相对导入/非标准库导入",
    )
    docs = (REPO / "docs" / "spec-doc-contracts.md").read_text(encoding="utf-8")
    docs_required = (
        "W7",
        "sys.stdlib_module_names",
        "sys.builtin_module_names",
        "__future__",
        "cookiejar",
        "deploy_cmd",
        "probe_cmd",
    )
    missing_docs = [token for token in docs_required if token not in docs]
    _ok(
        not missing_docs,
        f"docs/spec-doc-contracts.md 缺少 W7 规则描述 token：{missing_docs!r}",
    )
    _ok(
        any(token in docs for token in ("相对导入", "relative import", "relative")),
        "docs/spec-doc-contracts.md 未说明相对导入报 W7",
    )
    _ok(
        any(token in docs for token in ("from http import cookiejar", "import http.cookiejar")),
        "docs/spec-doc-contracts.md 未给出正确的 cookiejar 导入示例",
    )
    return f"tokens={len(required)},docs_w7=ok"


def _run_isolated(cmd: list[str], label: str, timeout_s: int) -> subprocess.CompletedProcess[str]:
    env = _isolated_env()
    env["PYTHONPATH"] = str(REPO / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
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
        raise AssertionError(f"#80 `{label}` 超过 {timeout_s}s 未完成") from None
    except OSError as exc:
        raise AssertionError(f"#80 无法启动 `{label}`：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        raise AssertionError(
            f"#80 `{label}` 退出码 {proc.returncode}，期望 0\n"
            f"STDOUT:\n{(proc.stdout or '')[-1500:]}\nSTDERR:\n{(proc.stderr or '')[-1500:]}"
        )
    return proc


def _regressions() -> str:
    pytest_cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/unit/test_contracts_schema.py",
        "tests/unit/test_planning_prompts.py",
        "tests/unit/test_probe.py",
    ]
    pytest_proc = _run_isolated(pytest_cmd, "pytest schema/prompts/probe", PYTEST_TIMEOUT_S)
    lines = [line.strip() for line in (pytest_proc.stdout or "").splitlines() if line.strip()]
    _ok(lines and "passed" in lines[-1], f"pytest 摘要异常：{lines[-1:]!r}")
    ok_scripts: list[str] = []
    for script, prefix in (
        ("ticket_77.py", "OK #77"),
        ("ticket_78.py", "OK #78"),
        ("ticket_79.py", "OK #79"),
    ):
        script_path = REPO / "tools" / "verify" / script
        _ok(script_path.is_file(), f"缺少 {script}")
        proc = _run_isolated(
            [sys.executable, str(script_path)],
            f"tools/verify/{script}",
            VERIFY_TIMEOUT_S,
        )
        out_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        _ok(
            any(line.startswith(prefix) for line in out_lines),
            f"{script} 未打印 {prefix} 通过行：STDOUT={(proc.stdout or '')[-800:]!r}",
        )
        ok_scripts.append(f"{script.removesuffix('.py')}=ok")
    return f"pytest=({lines[-1]}),{','.join(ok_scripts)}"


def _run() -> int:
    with tempfile.TemporaryDirectory(prefix="se-verify-80-") as raw_tmp:
        tmp = Path(raw_tmp)
        schema_summary = _schema_cases(tmp / "schema")
        cli_summary = _cli_case(tmp / "cli")
        gate_summary = _planning_gate_case(tmp / "gate")
    prompt_summary = _prompt_case()
    regression_summary = _regressions()
    print(
        f"OK #80 schema=({schema_summary}) cli=({cli_summary}) "
        f"planning_gate=({gate_summary}) prompt=({prompt_summary}) "
        f"regressions=({regression_summary})"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if not str(exc).startswith("#80"):
            exc = AssertionError(f"#80 {exc}")
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - surface clear red failure
        print(f"#80 未预期错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
