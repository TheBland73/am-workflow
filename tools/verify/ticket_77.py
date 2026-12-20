#!/usr/bin/env python3
"""#77 验收：test.md 多行续行探针执行与 schema 续行容忍（D-098 非实现方独立编写）。

仅经包根公开入口 ``se.probe.ProbeRunner`` / ``se.contracts.check_schema`` /
``se.runtime.planning_request`` / ``se.roles.load_roles`` 与仓库文件离线校验
BACKLOG #77：

1. 经公开 ``ProbeRunner(timeout_s=30).run(ticket, run_dir)`` 执行临时
   ``artifacts/test.md``：多行 deploy_cmd 与多行 probe_cmd（含 try/except/if
   缩进 Python）均执行并退出 0；多行 probe 的 ``raise SystemExit(5)`` 分支返回
   非 0（5）；续行后 ``### TC-02`` 块可独立解析，按 anchors 只选 TC-02 时只执行
   TC-02；``### `` 其它标题会刷新当前字段而不污染 TC-01。
2. 经公开 ``check_schema(run_dir)`` 对最小合法 run 验证：多行 deploy/probe 续行
   含 ``try:``/``else:``/``finally:``/``if`` 时无 findings（不报 unknown TC
   field、不误判必需字段缺失）；字段前插入未知 ``foo: bar`` 仍报 W3
   ``unknown TC field: foo``；删除必需 ``expected`` 仍报 W1 missing。
3. 经公开 ``planning_request('P-TEST')`` 断言新续行规则 token（含
   ``在同一 TC 块内用续行写 Python 代码``、最终引号闭合、续行不得以 ``### ``
   开头等）与 #69/#75 既有 token 保留；解析 ticket_23/44a/72/73 的冻结哈希字典，
   核对当前六个提示词一致、P-TEST=aa04642d...、P-TASK=c36aec86... 且
   P-PROPOSAL/P-REQUIREMENT 保持迁移前基线。
4. 隔离环境（按变量名去掉 provider 开关与密钥类变量，不读取/打印值）运行
   ``uv run pytest -q tests/unit/test_probe.py tests/unit/test_contracts_schema.py
   tests/unit/test_planning_prompts.py`` 退出 0，并运行 ticket_23/44a/69/75
   verify 回归退出 0。

全部通过打印一行 ``OK #77 ...`` 并退出 0；失败抛带 ``#77`` 前缀的
AssertionError（退出码 1）。不联网、不调用真实模型、不读取或打印任何密钥值。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        _reconfigure(encoding="utf-8", errors="replace")

ALL_PROMPT_IDS = (
    "P-PROPOSAL",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
)
EXPECTED_P_TEST_SHA256 = "aa04642d5b33afd53800151755c660da979c82fa8ad684e4a920a25ffb94ed7a"
EXPECTED_P_TASK_SHA256 = "c36aec86f4b884fc989fa90dd3f8d9247d3bf514c95a7aff30d5be3e0f9d4fb8"
PRE_MIGRATION_UNCHANGED = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
}
HASH_DICT_FILES = (
    ("ticket_23.py", "BASELINE_SHA256"),
    ("ticket_44a.py", "BASELINE_SHA256"),
    ("ticket_72.py", "PLANNING_PROMPT_HASHES"),
    ("ticket_73.py", "FROZEN_PLANNING_SHA256"),
)

#: #77 在 P-TEST 规则 9 中新增的多行续行规则关键文本。
P_TEST_NEW_CONTINUATION_TOKENS = (
    "在同一 TC 块内用续行写 Python 代码",
    "续行直到下一个已知字段行或下一个 `### TC-...` 标题",
    "最终引号必须闭合且整段代码语法合法",
    "续行不得以 `### ` 开头",
    "包含另一个 TC 字段名行",
    "如果单行过长",
    '优先写成单行 `python -c "..."` 分号语句',
)

#: #69/#75 既有 P-TEST 契约 token（#77 不得删弱）。
P_TEST_EXISTING_TOKENS = (
    "### TC-01",
    "test.md",
    "requirement:",
    "preconditions:",
    "input:",
    "expected:",
    "deploy_cmd:",
    "probe_cmd:",
    '能直接由 `python -c "<代码>"` 执行',
    "统一写 `python`（不要写 `python3`",
    "Python 代码必须语法合法",
    "`assert` 语句逗号后只能是已定义的错误消息表达式",
    "禁止在 assert 逗号后写赋值或另一条语句",
    "assert cond, x=y",
    "需要变量时用分号写成独立语句",
    "r=run(...);assert r.returncode==0,r.stdout",
    "带引号的错误消息用单引号或 f-string",
    "确保引号、括号与转义配对",
    "避免在 lambda 或推导式内做赋值",
    "任何语法错误、未定义变量或未捕获异常都会使探针失败",
    "禁止空转、占位、永真断言或只检查文件是否存在",
    "spec.md 中对应接口/规则标注的 REQ 编号",
    "不得编造 spec.md 未出现的 requirement 编号",
    "无缩进、无列表符号、无加粗、无代码围栏",
    "不依赖 state.json",
    "直接 argv",
    "退出码 0 表示通过",
    "可写多条",
    "所有 <...> 占位必须替换为真实内容",
    "真实可执行命令",
)

PYTEST_TIMEOUT_S = 240
VERIFY_TIMEOUT_S = 360
_SENSITIVE_PREFIXES = ("ANTHROPIC_", "OPENAI_", "DEEPSEEK_", "API_")
_SENSITIVE_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_PROVIDER_SWITCHES = frozenset({"SE_PROVIDER", "SE_MODEL_PROVIDER", "SE_FAKE_KEY", "SE_LIVE"})


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        if not text.startswith("#77"):
            text = f"#77 {text}"
        raise AssertionError(text)


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_prompt(text: str) -> str:
    """与 ticket_23 / ticket_44a 相同的规划提示词归一化。"""
    return "\n".join(line.rstrip() for line in _lf(text).split("\n")).strip("\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_text(path: Path, label: str) -> str:
    _ok(path.is_file(), f"缺少文件：{label}（{path}）")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssertionError(f"#77 读取 {label} 失败：{type(exc).__name__}: {exc}") from None


def _require_all(text: str, tokens: tuple[str, ...], label: str) -> None:
    missing = [token for token in tokens if token not in text]
    _ok(not missing, f"{label} 缺少必需 token：{missing!r}")


def _multiline_command(lines: list[str]) -> str:
    body = "\n".join(lines)
    return f'"{sys.executable}" -c "\n{body}\n"'


def _single_command(code: str) -> str:
    return f'"{sys.executable}" -c "{code}"'


def _tc_block(tc_id: str, *, deploy: str, probe: str, req: str = "REQ-01") -> str:
    return (
        f"### {tc_id}\n\n"
        f"requirement: {req}\n"
        "preconditions: none\n"
        "input: none\n"
        "expected: observable\n"
        f"deploy_cmd: {deploy}\n"
        f"probe_cmd: {probe}\n"
    )


def _cross_tc_test_text() -> str:
    deploy_pass = _multiline_command(
        [
            "from pathlib import Path",
            "try:",
            "    Path('deploy-ran.txt').write_text('deployed', encoding='utf-8')",
            "except OSError:",
            "    raise SystemExit(9)",
            "if Path('deploy-ran.txt').read_text(encoding='utf-8') != 'deployed':",
            "    raise SystemExit(8)",
        ]
    )
    probe_pass = _multiline_command(
        [
            "from pathlib import Path",
            "try:",
            "    data = Path('deploy-ran.txt').read_text(encoding='utf-8')",
            "except OSError:",
            "    raise SystemExit(4)",
            "if data.strip() != 'deployed':",
            "    raise SystemExit(5)",
            "Path('probe-ran.txt').write_text(data.strip(), encoding='utf-8')",
        ]
    )
    deploy_tc02 = _single_command(
        "from pathlib import Path; Path('tc02-deploy.txt').write_text('two', encoding='utf-8')"
    )
    probe_tc02 = _single_command(
        "from pathlib import Path; "
        "data=Path('tc02-deploy.txt').read_text(encoding='utf-8'); "
        "assert data=='two', data; "
        "Path('tc02-probe.txt').write_text('ok', encoding='utf-8')"
    )
    notes = '### Notes\n\n说明文字不得并入 TC-01 的命令 "。\n\n'
    return (
        _tc_block("TC-01", deploy=deploy_pass, probe=probe_pass)
        + "\n"
        + notes
        + _tc_block("TC-02", deploy=deploy_tc02, probe=probe_tc02, req="REQ-02")
    )


def _failing_probe_test_text() -> str:
    deploy = _multiline_command(
        [
            "from pathlib import Path",
            "try:",
            "    Path('deploy-ran.txt').write_text('wrong', encoding='utf-8')",
            "except OSError:",
            "    raise SystemExit(9)",
        ]
    )
    probe = _multiline_command(
        [
            "from pathlib import Path",
            "try:",
            "    data = Path('deploy-ran.txt').read_text(encoding='utf-8')",
            "except OSError:",
            "    raise SystemExit(4)",
            "if data.strip() != 'deployed':",
            "    raise SystemExit(5)",
            "Path('probe-ran.txt').write_text('unreachable', encoding='utf-8')",
        ]
    )
    return _tc_block("TC-01", deploy=deploy, probe=probe)


def _gate(run_dir: Path, text: str, anchors: list[str]) -> int:
    try:
        from se.probe import ProbeRunner
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#77 未实现：se.probe.ProbeRunner 不可用：{exc}") from None
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "test.md").write_text(text, encoding="utf-8")
    ticket = {"id": "T1.1-a1-77_gate", "task_id": "T1.1", "anchors": {"test_cases": anchors}}
    return ProbeRunner(timeout_s=30).run(ticket, run_dir)


def _probe_cases(root: Path) -> str:
    text = _cross_tc_test_text()
    pass_dir = root / "probe-pass"
    code = _gate(pass_dir, text, ["TC-01"])
    _ok(code == 0, f"多行 deploy/probe 的 TC-01 应退出 0，实际 {code}")
    deploy_marker = pass_dir / "deploy-ran.txt"
    probe_marker = pass_dir / "probe-ran.txt"
    _ok(
        deploy_marker.is_file() and deploy_marker.read_text(encoding="utf-8") == "deployed",
        "多行 deploy_cmd 未执行或未写入 deploy-ran.txt",
    )
    _ok(
        probe_marker.is_file() and probe_marker.read_text(encoding="utf-8") == "deployed",
        "多行 probe_cmd 未执行或未写入 probe-ran.txt",
    )
    _ok(
        not (pass_dir / "tc02-deploy.txt").exists() and not (pass_dir / "tc02-probe.txt").exists(),
        "只选 TC-01 时不应执行 TC-02",
    )

    tc02_dir = root / "probe-tc02"
    code = _gate(tc02_dir, text, ["TC-02"])
    _ok(code == 0, f"续行后独立 TC-02 应退出 0，实际 {code}")
    tc02_deploy = tc02_dir / "tc02-deploy.txt"
    tc02_probe = tc02_dir / "tc02-probe.txt"
    _ok(
        tc02_deploy.is_file() and tc02_deploy.read_text(encoding="utf-8") == "two",
        "TC-02 deploy_cmd 未独立执行",
    )
    _ok(
        tc02_probe.is_file() and tc02_probe.read_text(encoding="utf-8") == "ok",
        "TC-02 probe_cmd 未独立执行",
    )
    _ok(
        not (tc02_dir / "deploy-ran.txt").exists() and not (tc02_dir / "probe-ran.txt").exists(),
        "只选 TC-02 时不应执行 TC-01",
    )

    fail_dir = root / "probe-fail"
    code = _gate(fail_dir, _failing_probe_test_text(), ["TC-01"])
    _ok(code != 0, f"多行 probe 命中 raise SystemExit(5) 应返回非 0，实际 {code}")
    _ok(code == 5, f"多行 probe 的 SystemExit(5) 应返回退出码 5，实际 {code}")
    _ok(
        (fail_dir / "deploy-ran.txt").is_file(),
        "失败用例的 deploy_cmd 应已执行并留下 deploy-ran.txt",
    )
    _ok(
        not (fail_dir / "probe-ran.txt").exists(),
        "probe 在 SystemExit(5) 分支后不应继续写入 probe-ran.txt",
    )
    return "tc01=0,tc02=0,systemexit5=5,notes_flush=ok"


def _doc(
    *,
    doc_id: str,
    doc_type: str,
    author_role: str,
    body: str,
    depends: str = "[]",
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: 12345678\ndepends_on: {depends}\nauthor_role: {author_role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _write_schema_run(root: Path, test_body: str) -> Path:
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "proposal.md").write_text(
        _doc(
            doc_id="proposal",
            doc_type="proposal",
            author_role="pm",
            depends="[discussion@12345678]",
            body="## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "discussion.md").write_text(
        _doc(
            doc_id="discussion",
            doc_type="discussion",
            author_role="orchestrator",
            body=(
                "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: x\n  quote: q\n"
                "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n"
            ),
        ),
        encoding="utf-8",
    )
    (artifacts / "test.md").write_text(
        _doc(
            doc_id="test",
            doc_type="test",
            author_role="tester",
            depends="[spec@12345678]",
            body=test_body,
        ),
        encoding="utf-8",
    )
    (artifacts / "task.md").write_text(
        _doc(
            doc_id="task",
            doc_type="task",
            author_role="planner",
            depends="[design@12345678, test@12345678]",
            body=(
                "## Phase 1\n\n- [ ] t1-1 x <!-- id: t1-1; kind: coding; deps: ; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n"
            ),
        ),
        encoding="utf-8",
    )
    review = artifacts / "review" / "T1.1.md"
    review.parent.mkdir()
    review.write_text(
        _doc(
            doc_id="review-t1-1",
            doc_type="review",
            author_role="reviewer",
            depends="[task@12345678, test@12345678]",
            extra="task_id: T1.1\nattempt: 1\n",
            body="## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
        ),
        encoding="utf-8",
    )
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "T1.1",
        "ticket_id": "T1.1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "HUMAN_ACCEPT",
        "human_accept": True,
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "reason": "design §1; TC-01",
        "commit": "abc123",
        "source": "code",
    }
    (artifacts / "changelog.ndjson").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return root


BASE_SCHEMA_TEST_BODY = (
    "### TC-01\n\nrequirement: REQ-01\npreconditions: p\ninput: i\n"
    "expected: e\ndeploy_cmd: python -c 'pass'\nprobe_cmd: python -c 'pass'\n"
)

MULTILINE_SCHEMA_TEST_BODY = (
    "### TC-01\n\n"
    "requirement: REQ-01\n"
    "preconditions: p\n"
    "input: i\n"
    "expected: e\n"
    'deploy_cmd: python -c "\n'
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
    '"\n'
    'probe_cmd: python -c "\n'
    "from pathlib import Path\n"
    "try:\n"
    "    value = 1\n"
    "except Exception:\n"
    "    value = 0\n"
    "if value != 1:\n"
    "    raise SystemExit(5)\n"
    '"\n'
)


def _schema_cases(root: Path) -> str:
    try:
        from se.contracts import check_schema
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#77 未实现：se.contracts.check_schema 不可用：{exc}") from None

    base = _write_schema_run(root / "base", BASE_SCHEMA_TEST_BODY)
    baseline_findings = check_schema(base)
    _ok(baseline_findings == [], f"基线合法 run 应无 findings，实际：{baseline_findings!r}")

    multiline = _write_schema_run(root / "multiline", MULTILINE_SCHEMA_TEST_BODY)
    findings = check_schema(multiline)
    unknown_codes = [f for f in findings if "unknown TC field" in str(f.get("message", ""))]
    _ok(not unknown_codes, f"多行 deploy/probe 续行被误报 unknown TC field：{unknown_codes!r}")
    _ok(findings == [], f"多行 deploy/probe 的合法 run 应无 findings，实际：{findings!r}")

    unknown_body = (
        "### TC-01\n\nfoo: bar\nrequirement: REQ-01\npreconditions: p\ninput: i\n"
        "expected: e\ndeploy_cmd: python -c 'pass'\nprobe_cmd: python -c 'pass'\n"
    )
    unknown_run = _write_schema_run(root / "unknown", unknown_body)
    findings = check_schema(unknown_run)
    matches = [
        f
        for f in findings
        if f.get("rule") == "W3"
        and f.get("path") == "tc.TC-01.foo"
        and "unknown TC field: foo" in str(f.get("message", ""))
    ]
    _ok(matches, f"字段前未知 foo: bar 应仍报 W3 unknown TC field，实际：{findings!r}")

    missing_body = MULTILINE_SCHEMA_TEST_BODY.replace("expected: e\n", "", 1)
    _ok(missing_body != MULTILINE_SCHEMA_TEST_BODY, "未能从多行用例删除 expected 字段")
    missing_run = _write_schema_run(root / "missing", missing_body)
    findings = check_schema(missing_run)
    matches = [
        f
        for f in findings
        if f.get("rule") == "W1"
        and f.get("path") == "tc.TC-01.expected"
        and "missing TC field: expected" in str(f.get("message", ""))
    ]
    _ok(matches, f"缺少 expected 应仍报 W1 missing，实际：{findings!r}")
    return "multiline=clean,unknown=W3,missing=W1"


def _load_prompts() -> dict[str, str]:
    try:
        from se.runtime import planning_request
    except (ImportError, ModuleNotFoundError) as exc:
        raise AssertionError(f"#77 未实现：se.runtime.planning_request 不可用：{exc}") from None
    systems: dict[str, str] = {}
    for task_id in ALL_PROMPT_IDS:
        try:
            request = planning_request(task_id)
        except Exception as exc:  # noqa: BLE001 - surface as clear red assertion
            raise AssertionError(
                f"#77 planning_request({task_id!r}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        _ok(isinstance(request, dict), f"planning_request({task_id!r}) 必须返回 dict")
        system = request.get("system")
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"planning_request({task_id!r})['system'] 必须是非空字符串",
        )
        systems[task_id] = system
    return systems


def _parse_hash_dict(path: Path, name: str) -> dict[str, str]:
    text = _read_text(path, str(path.relative_to(REPO)))
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        raise AssertionError(f"#77 解析 {path.name} 失败：{exc}") from None
    value: Any = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            rhs = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
            rhs = node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id == name:
                try:
                    value = ast.literal_eval(rhs)
                except (ValueError, SyntaxError) as exc:
                    raise AssertionError(
                        f"#77 {path.name} 的 {name} 不是字面量字典：{exc}"
                    ) from None
    _ok(isinstance(value, dict), f"#77 {path.name} 缺少字面量字典 {name}")
    _ok(
        all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
        f"#77 {path.name} 的 {name} 必须是 str -> str 映射",
    )
    return {str(k): str(v) for k, v in value.items()}


def _check_prompts_and_baselines(systems: dict[str, str]) -> str:
    test_prompt = systems["P-TEST"]
    _require_all(test_prompt, P_TEST_NEW_CONTINUATION_TOKENS, "P-TEST 多行续行新规则")
    _require_all(test_prompt, P_TEST_EXISTING_TOKENS, "P-TEST 既有 #69/#75 规则")

    current = {task_id: _sha256(_normalize_prompt(systems[task_id])) for task_id in ALL_PROMPT_IDS}
    _ok(
        current["P-TEST"] == EXPECTED_P_TEST_SHA256,
        f"P-TEST 当前归一化哈希异常：{current['P-TEST']} != {EXPECTED_P_TEST_SHA256}",
    )
    _ok(
        current["P-TASK"] == EXPECTED_P_TASK_SHA256,
        f"P-TASK 当前归一化哈希异常：{current['P-TASK']} != {EXPECTED_P_TASK_SHA256}",
    )
    checked: list[str] = []
    for filename, name in HASH_DICT_FILES:
        path = REPO / "tools" / "verify" / filename
        baseline = _parse_hash_dict(path, name)
        _ok(
            set(baseline) == set(ALL_PROMPT_IDS),
            f"{filename} 的 {name} 键必须恰为六个规划票；实际：{sorted(baseline)}",
        )
        for task_id in ALL_PROMPT_IDS:
            _ok(
                baseline[task_id] == current[task_id],
                f"{filename} 的 {task_id} 冻结哈希与当前提示词不一致："
                f"{baseline[task_id]} != {current[task_id]}",
            )
        for task_id, frozen in PRE_MIGRATION_UNCHANGED.items():
            _ok(
                baseline[task_id] == frozen,
                f"{filename} 的 {task_id} 偏离迁移前基线：{baseline[task_id]} != {frozen}",
            )
        _ok(
            baseline["P-TEST"] == EXPECTED_P_TEST_SHA256,
            f"{filename} 的 P-TEST 基线不是 {EXPECTED_P_TEST_SHA256}：{baseline['P-TEST']}",
        )
        _ok(
            baseline["P-TASK"] == EXPECTED_P_TASK_SHA256,
            f"{filename} 的 P-TASK 基线不是 {EXPECTED_P_TASK_SHA256}：{baseline['P-TASK']}",
        )
        checked.append(filename)
    return f"prompts=6,baselines={len(checked)}/4,P-TEST={EXPECTED_P_TEST_SHA256}"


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


def _run_isolated(cmd: list[str], label: str, timeout_s: int) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    _ok(uv is not None, "PATH 中找不到 uv，无法在隔离环境运行回归命令")
    try:
        proc = subprocess.run(
            [uv, *cmd],
            cwd=REPO,
            env=_isolated_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"#77 `{label}` 超过 {timeout_s}s 未完成") from None
    except OSError as exc:
        raise AssertionError(f"#77 无法启动 `{label}`：{type(exc).__name__}: {exc}") from None
    if proc.returncode != 0:
        out_tail = (proc.stdout or "").strip()[-1200:]
        err_tail = (proc.stderr or "").strip()[-1200:]
        raise AssertionError(
            f"#77 `{label}` 退出码 {proc.returncode}，期望 0\n"
            f"STDOUT:\n{out_tail}\nSTDERR:\n{err_tail}"
        )
    return proc


def _run_pytest() -> str:
    proc = _run_isolated(
        [
            "run",
            "pytest",
            "-q",
            "tests/unit/test_probe.py",
            "tests/unit/test_contracts_schema.py",
            "tests/unit/test_planning_prompts.py",
        ],
        "env -u SE_PROVIDER uv run pytest -q test_probe/test_contracts_schema/"
        "test_planning_prompts",
        PYTEST_TIMEOUT_S,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    _ok(bool(lines), "pytest -q 未输出摘要")
    summary = lines[-1]
    _ok("passed" in summary, f"pytest 摘要异常：{summary!r}")
    return summary


def _run_verify(script_name: str, ok_prefix: str) -> str:
    script = REPO / "tools" / "verify" / script_name
    _ok(script.is_file(), f"缺少既有 verify 脚本：tools/verify/{script_name}")
    proc = _run_isolated(
        ["run", "python", f"tools/verify/{script_name}"],
        f"uv run python tools/verify/{script_name}",
        VERIFY_TIMEOUT_S,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    ok_line = next((line for line in reversed(lines) if line.startswith(ok_prefix)), None)
    _ok(
        ok_line is not None,
        f"tools/verify/{script_name} 未打印 {ok_prefix} 通过行；"
        f"STDOUT={(proc.stdout or '')[-600:]!r}",
    )
    return ok_line


def _run() -> int:
    with tempfile.TemporaryDirectory(prefix="se-verify-77-") as raw_tmp:
        tmp = Path(raw_tmp)
        probe_summary = _probe_cases(tmp / "probe")
        schema_summary = _schema_cases(tmp / "schema")
    systems = _load_prompts()
    prompt_summary = _check_prompts_and_baselines(systems)
    pytest_summary = _run_pytest()
    regressions: list[str] = []
    for script_name, ok_prefix in (
        ("ticket_23.py", "OK #23"),
        ("ticket_44a.py", "OK #44a"),
        ("ticket_69.py", "OK #69"),
        ("ticket_75.py", "OK #75"),
    ):
        _run_verify(script_name, ok_prefix)
        regressions.append(f"{script_name.removesuffix('.py')}=ok")

    print(
        f"OK #77 probe=({probe_summary}) schema=({schema_summary}) "
        f"prompt=({prompt_summary}) pytest=({pytest_summary}) "
        f"regressions=({','.join(regressions)})"
    )
    return 0


def main() -> int:
    try:
        return _run()
    except AssertionError as exc:
        if str(exc).startswith("#77"):
            raise
        raise AssertionError(f"#77 {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"#77 未预期异常 {type(exc).__name__}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
