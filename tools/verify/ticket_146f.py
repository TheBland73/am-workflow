#!/usr/bin/env python3
"""#146f 验收：human 节点文档、真实模板示例与端到端集成。

独立 verify-author 编写（D-098），离线、确定性、可重复；只经包根公开 API
（``se.run``、``se.config.load_config``、``se.runtime.PlanningExecutor``）驱动
真实 run，不 import ``se.orchestrator._internal``，不依赖网络 / 真实模型 /
真实 claude。

覆盖 acceptance：
1. 文档与示例静态验收：docs/spec-human-nodes.md 覆盖 schema/配置/状态/事件/
   resolve-human/拒绝码/旧模板兼容/超时默认与升级/UI；docs/README、glossary
   G-102~G-106、DECISIONS D-111~D-114 与 spec-orchestrator/ui/runtime/infra
   同步；examples/human-approval 文件齐全、se.toml 可加载且 [human] 生效、
   control JSON 合法；tools/doc_check.py 退出 0 且 ERROR 计数为 0。
2. 真实模板场景端到端集成（``se.run`` + 离线 fake harness / loopback fake
   provider）：
   - 场景 1：waiting_human → 页面服务 GET /data/state.json → POST /control
     resolve-human approve → merge/changelog/completed/封存；
   - 场景 2：reject 终态（任务 FAILED、下游 BLOCKED、run_failed.phase=
     human_reject、无 merge/changelog、封存）；
   - 场景 3：supplement 带 input 进入 state/events 并 completed/封存；
   - 场景 4：短 timeout 的 default approve 与 escalate 二次超时收口；
   - 场景 5：默认无 [human] 旧模板 run 行为不变。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
_SRC = REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import se  # noqa: E402
from se.config import load_config  # noqa: E402
from se.runtime import PlanningExecutor  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

EXAMPLE_DIR = REPO / "examples" / "human-approval"
MARKER = "verify-146f-app"
PAGE_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

FAKE_HARNESS = r"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
marker = "verify-146f-app"
target = Path("src") / "app.py"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("# " + marker + "\nVALUE = " + repr(marker) + "\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created src/app.py"}],
    "payload": {},
    "self_report": "verify-146f fake harness",
}
Path(request["result_path"]).write_text(
    json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
)
"""

_SUPPLEMENT_TC02 = (
    "\n### TC-02\n\n"
    "requirement: REQ-01\n"
    "preconditions: 临时目录\n"
    "input: T2.1\n"
    "expected: src/lib.py 存在\n"
    'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
    'probe_cmd: python -c "import pathlib, sys; '
    "sys.exit(0 if pathlib.Path('src/lib.py').is_file() else 1)\"\n"
)
_T1_LINE = (
    "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
    "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
    "retry-limit: 3; scope: app -->"
)
_TWO_TASKS = (
    _T1_LINE + "\n" + "- [ ] T2.1 下游任务 <!-- id: T2.1; kind: coding; deps: T1.1; "
    "design-section: 2; test-cases: TC-02; allowed-files: src/lib.py; "
    "retry-limit: 3; scope: lib -->"
)
_ARTIFACT_TASKS = {
    "discussion.md": "P-DISCUSSION",
    "proposal.md": "P-PROPOSAL",
    "requirement.md": "P-REQUIREMENT",
    "spec.md": "P-SPEC",
    "design.md": "P-DESIGN",
    "test.md": "P-TEST",
    "task.md": "P-TASK",
}


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _force_rmtree(path: Path) -> None:
    if not path.exists():
        return
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files:
            try:
                os.chmod(Path(root) / name, 0o666)
            except OSError:
                pass
        for name in dirs:
            try:
                os.chmod(Path(root) / name, 0o777)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _json_or_none(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _load_json(path: Path) -> dict[str, Any]:
    _assert(path.is_file(), f"期望文件不存在：{path}")
    data = _json_or_none(path)
    _assert(data is not None, f"文件不是合法 JSON 对象：{path}")
    assert data is not None
    return data


def _soft_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


@contextlib.contextmanager
def _env_overrides(updates: Mapping[str, str | None]) -> Iterator[None]:
    saved: dict[str, str | None] = {}
    for key, value in updates.items():
        saved[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _require_tokens(path: Path, tokens: list[str]) -> str:
    _assert(path.is_file(), f"期望文档不存在：{path}")
    text = path.read_text(encoding="utf-8")
    missing = [token for token in tokens if token not in text]
    _assert(not missing, f"{path.name} 缺少关键同步内容：{missing!r}")
    return text


def check_docs_and_example() -> None:
    spec = REPO / "docs" / "spec-human-nodes.md"
    _assert(spec.is_file(), f"缺少 docs/spec-human-nodes.md：{spec}")
    spec_text = spec.read_text(encoding="utf-8")
    required_topics = [
        "approval_type",
        "materials",
        "actions",
        "allowed_roles",
        "timeout",
        "default_action",
        "escalate_roles",
        "waiting_human",
        "WAITING_HUMAN",
        "resolve-human",
        "human_node_waiting",
        "human_node_resolved",
        "human_node_timeout",
        "NOT_WAITING_HUMAN",
        "ACTION_NOT_ALLOWED",
        "ROLE_NOT_ALLOWED",
        "旧 run 模板兼容",
        "超时策略、默认与升级路径",
        "UI",
    ]
    missing_spec = [token for token in required_topics if token not in spec_text]
    _assert(
        not missing_spec,
        f"docs/spec-human-nodes.md 未覆盖关键主题/字段：{missing_spec!r}",
    )
    _assert(
        "显式节点" in spec_text and "[human]" in spec_text,
        "docs/spec-human-nodes.md 未覆盖 [human] 配置与显式 human_nodes",
    )
    _assert(
        "控制文件" in spec_text and "并发" in spec_text and "允许角色" in spec_text,
        "docs/spec-human-nodes.md 未覆盖控制文件/并发/允许角色",
    )
    _assert(
        ("Testing Decisions" in spec_text or "测试" in spec_text)
        and ("Out of Scope" in spec_text or "范围外" in spec_text),
        "docs/spec-human-nodes.md 缺少测试/范围外章节",
    )

    docs_readme = _require_tokens(REPO / "docs" / "README.md", ["spec-human-nodes.md"])
    _assert("spec-human-nodes.md" in docs_readme, "docs/README.md 未引用 spec-human-nodes.md")

    glossary = _require_tokens(
        REPO / "docs" / "glossary.md",
        ["| G-102 |", "| G-103 |", "| G-104 |", "| G-105 |", "| G-106 |"],
    )
    _assert(
        "人工节点" in glossary and "WAITING_HUMAN" in glossary, "glossary 缺少 G-102~G-106 定义内容"
    )

    _require_tokens(
        REPO / "docs" / "DECISIONS.md",
        ["## D-111", "## D-112", "## D-113", "## D-114", "resolve-human", "waiting_human"],
    )

    _require_tokens(
        REPO / "docs" / "spec-orchestrator.md",
        [
            "waiting_human",
            "WAITING_HUMAN",
            "resolve-human",
            "human_node_waiting",
            "human_node_resolved",
            "human_node_timeout",
            "human.requests",
            "[human]",
        ],
    )
    _require_tokens(
        REPO / "docs" / "spec-ui.md",
        [
            "waiting_human",
            "WAITING_HUMAN",
            "resolve-human",
            "human_node_waiting",
            "human_node_resolved",
            "human_node_timeout",
            "human.requests",
            "NOT_WAITING_HUMAN",
            "ACTION_NOT_ALLOWED",
            "ROLE_NOT_ALLOWED",
        ],
    )
    _require_tokens(
        REPO / "docs" / "spec-runtime.md",
        [
            "waiting_human",
            "WAITING_HUMAN",
            "resolve-human",
            "human_node_waiting",
            "human_node_resolved",
            "human_node_timeout",
            "[human]",
        ],
    )
    _require_tokens(
        REPO / "docs" / "spec-infra.md",
        [
            "human.enabled",
            "human.playbooks",
            "human.approval_type",
            "human.materials",
            "human.actions",
            "human.allowed_roles",
            "human.timeout_s",
            "human.on_timeout",
            "human.default_action",
            "human.escalate_roles",
            "[human]",
            "resolve-human",
            "waiting_human",
        ],
    )

    for name in (
        "README.md",
        "se.toml",
        "control-approve.json",
        "control-reject.json",
        "control-supplement.json",
    ):
        path = EXAMPLE_DIR / name
        _assert(path.is_file() and path.stat().st_size > 0, f"示例文件缺失或为空：{path}")
    readme = (EXAMPLE_DIR / "README.md").read_text(encoding="utf-8")
    for token in ("resolve-human", "approve", "reject", "supplement", "timeout", "control/", "UI"):
        _assert(token in readme, f"examples/human-approval/README.md 未说明 {token!r}")

    try:
        config = load_config(EXAMPLE_DIR / "se.toml")
    except Exception as exc:
        raise AssertionError(
            f"load_config(examples/human-approval/se.toml) 失败：{type(exc).__name__}: {exc}"
        ) from exc
    human = getattr(config, "human", None)
    _assert(human is not None, "示例配置未产出 human 配置对象")
    _assert(
        getattr(human, "enabled", None) is True,
        f"示例配置 human.enabled 应为 True，实际 {getattr(human, 'enabled', None)!r}",
    )
    playbooks = list(getattr(human, "playbooks", ()) or ())
    _assert(
        {"coding.v1", "test-code.v1"} <= set(playbooks),
        f"示例配置 playbooks 应含 coding.v1/test-code.v1：{playbooks!r}",
    )
    timeout_s = getattr(human, "timeout_s", None)
    _assert(
        isinstance(timeout_s, (int, float))
        and not isinstance(timeout_s, bool)
        and float(timeout_s) > 0,
        f"示例配置 timeout_s 应为正数：{timeout_s!r}",
    )
    approval_type = getattr(human, "approval_type", None)
    _assert(
        approval_type in {"approval", "information", "decision"},
        f"示例配置 approval_type 非法：{approval_type!r}",
    )
    on_timeout = getattr(human, "on_timeout", None)
    _assert(
        on_timeout in {"default", "escalate"},
        f"示例配置 on_timeout 非法：{on_timeout!r}",
    )
    default_action = getattr(human, "default_action", None)
    _assert(
        default_action in {"approve", "reject"},
        f"示例配置 default_action 非法：{default_action!r}",
    )
    actions = list(getattr(human, "actions", ()) or ())
    _assert(
        actions
        and set(actions) <= {"approve", "reject", "supplement"}
        and "approve" in actions
        and "reject" in actions,
        f"示例配置 actions 不合法：{actions!r}",
    )
    allowed_roles = list(getattr(human, "allowed_roles", ()) or ())
    _assert(allowed_roles, f"示例配置 allowed_roles 不应为空：{allowed_roles!r}")
    escalate_roles = list(getattr(human, "escalate_roles", ()) or ())
    _assert(
        on_timeout != "escalate" or escalate_roles,
        "示例配置 on_timeout=escalate 时必须配置 escalate_roles",
    )
    materials = list(getattr(human, "materials", ()) or ())
    _assert(materials, f"示例配置 materials 不应为空：{materials!r}")

    expected_controls = {
        "control-approve.json": "approve",
        "control-reject.json": "reject",
        "control-supplement.json": "supplement",
    }
    for name, action in expected_controls.items():
        data = _load_json(EXAMPLE_DIR / name)
        _validate_control_shape(data, action, allowed_roles, name)

    _check_doc_check()


def _validate_control_shape(
    data: Mapping[str, Any], expected_action: str, allowed_roles: list[str], label: str
) -> None:
    _assert(
        data.get("type") == "resolve-human",
        f"{label}: type 应为 resolve-human：{data!r}",
    )
    for field in ("task_id", "node_id", "reason", "role"):
        value = data.get(field)
        _assert(
            isinstance(value, str) and bool(value.strip()),
            f"{label}: {field} 应为非空字符串：{data!r}",
        )
    _assert(
        data.get("action") == expected_action,
        f"{label}: action 应为 {expected_action!r}：{data!r}",
    )
    _assert(
        data.get("node_id") == "N_human_merge",
        f"{label}: node_id 应为 N_human_merge：{data!r}",
    )
    role = str(data.get("role"))
    _assert(
        role in allowed_roles,
        f"{label}: role={role!r} 不在示例 allowed_roles={allowed_roles!r}",
    )
    if expected_action == "supplement":
        text = data.get("input")
        _assert(
            isinstance(text, str) and bool(text.strip()),
            f"{label}: supplement 必须带非空 input：{data!r}",
        )
    elif "input" in data:
        _assert(
            isinstance(data.get("input"), str),
            f"{label}: input 若给出必须是字符串：{data!r}",
        )
    if "actor" in data:
        actor = data.get("actor")
        _assert(
            isinstance(actor, str) and bool(actor.strip()),
            f"{label}: actor 应为非空字符串：{data!r}",
        )


def _check_doc_check() -> None:
    uv = shutil.which("uv") or "uv"
    try:
        proc = subprocess.run(
            [uv, "run", "python", "tools/doc_check.py"],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=120,
        )
    except FileNotFoundError as exc:
        raise AssertionError(f"无法运行 uv 执行 tools/doc_check.py：{exc}") from exc
    output = f"{proc.stdout}\n{proc.stderr}".strip()
    _assert(
        proc.returncode == 0,
        f"uv run python tools/doc_check.py 退出码 {proc.returncode}（期望 0）\n{output}",
    )
    match = re.search(r"结论：\s*(\d+)\s*个 ERROR", proc.stdout)
    _assert(
        match is not None and int(match.group(1)) == 0,
        f"doc_check 存在 ERROR 计数或输出无法解析\n{output}",
    )
    _assert(
        "ERROR · 必须修" not in proc.stdout,
        f"doc_check stdout 含 ERROR 章节\n{output}",
    )


# ---------------------------------------------------------------- run helpers


def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"缺少 events.jsonl：{path}")
    result: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"events.jsonl 第 {line_no} 行不是合法 JSON：{exc}") from exc
        _assert(isinstance(item, dict), f"events.jsonl 第 {line_no} 行不是对象")
        result.append(item)
    return result


def _events_soft(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    result: list[dict[str, Any]] = []
    for line in _soft_text(path).splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            result.append(item)
    return result


def _matching_events(
    events: list[dict[str, Any]], name: str, **fields: Any
) -> list[dict[str, Any]]:
    return [
        event
        for event in events
        if event.get("event") == name
        and all(event.get(key) == value for key, value in fields.items())
    ]


def _require_event(events: list[dict[str, Any]], name: str, **fields: Any) -> dict[str, Any]:
    found = _matching_events(events, name, **fields)
    _assert(
        bool(found),
        f"缺少事件 {name} {fields!r}；现有事件："
        f"{[(e.get('event'), e.get('action'), e.get('role'), e.get('task_id')) for e in events]!r}",
    )
    return found[0]


def _task_map(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("id")): item for item in state.get("tasks") or [] if isinstance(item, Mapping)
    }


def _requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    human = state.get("human")
    entries = human.get("requests") if isinstance(human, Mapping) else None
    return [item for item in entries or [] if isinstance(item, dict)]


def _pending_requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _requests(state) if item.get("status") == "waiting"]


def _active_requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _requests(state) if item.get("status") in {"waiting", "escalated"}]


def _changelog_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    result: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"changelog.ndjson 第 {line_no} 行不是合法 JSON：{exc}") from exc
        _assert(isinstance(item, dict), f"changelog.ndjson 第 {line_no} 行不是对象")
        result.append(item)
    return result


def _changelog_empty(run_dir: Path) -> bool:
    path = run_dir / "artifacts" / "changelog.ndjson"
    return not path.is_file() or not path.read_text(encoding="utf-8").strip()


def _git(project: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} 失败 rc={proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


def _main_has_path(project: Path, rel_path: str) -> bool:
    return _git(project, "cat-file", "-e", f"main:{rel_path}", check=False).returncode == 0


def _main_merges(project: Path) -> list[str]:
    return _git(project, "rev-list", "--merges", "main").stdout.split()


def _assert_merge_commit(project: Path, sha: str, rel_path: str, marker: str) -> None:
    _assert(isinstance(sha, str) and bool(sha.strip()), f"merge commit sha 为空：{sha!r}")
    parents = _git(project, "rev-list", "--parents", "-n", "1", sha).stdout.split()
    _assert(len(parents) - 1 >= 2, f"提交 {sha} 不是 --no-ff 两父 merge 提交：{parents!r}")
    ancestor = _git(project, "merge-base", "--is-ancestor", sha, "main", check=False)
    _assert(ancestor.returncode == 0, f"merge 提交 {sha} 不在 project/main 历史中")
    _assert(
        sha in _main_merges(project),
        f"merge 提交 {sha} 未出现在 project/main 的 --merges 列表：{_main_merges(project)!r}",
    )
    content = _git(project, "show", f"{sha}:{rel_path}").stdout
    _assert(marker in content, f"merge 提交 {sha} 的 {rel_path} 缺少标记 {marker!r}")


def _assert_merged_completed(run_dir: Path, state: Mapping[str, Any]) -> None:
    _assert(
        state.get("status") == "completed",
        f"run 应 completed，实际 {state.get('status')!r}",
    )
    manifest = _load_json(run_dir / "manifest.json")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"manifest.sealed_at 应非空：{manifest!r}",
    )
    tasks = _task_map(state)
    _assert(
        (tasks.get("T1.1") or {}).get("status") == "DONE",
        f"T1.1 应为 DONE：{tasks.get('T1.1')!r}",
    )
    events = _events(run_dir)
    merges = _matching_events(events, "merge_completed", task_id="T1.1")
    _assert(bool(merges), f"缺少 T1.1 merge_completed 事件：{events[-10:]!r}")
    sha = str(merges[0].get("commit") or "")
    project = run_dir / "project"
    _assert_merge_commit(project, sha, "src/app.py", MARKER)
    _assert(_main_has_path(project, "src/app.py"), "project/main 应包含 src/app.py")
    entries = _changelog_entries(run_dir)
    _assert(
        len(entries) == 1,
        f"changelog.ndjson 应恰有 1 行，实际 {len(entries)}：{entries!r}",
    )
    _assert(
        entries[0].get("task_id") == "T1.1" and entries[0].get("commit") == sha,
        f"changelog 条目与 T1.1 合并提交不一致：{entries!r}",
    )


def _assert_rejected_terminal(run_dir: Path, state: Mapping[str, Any]) -> None:
    _assert(state.get("status") == "failed", f"reject 后 run 应 failed：{state.get('status')!r}")
    manifest = _load_json(run_dir / "manifest.json")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"reject 后 manifest.sealed_at 应非空：{manifest!r}",
    )
    tasks = _task_map(state)
    _assert(
        (tasks.get("T1.1") or {}).get("status") == "FAILED",
        f"reject 后 T1.1 应 FAILED：{tasks.get('T1.1')!r}",
    )
    events = _events(run_dir)
    failed = _require_event(events, "run_failed", phase="human_reject", task_id="T1.1")
    _assert(
        isinstance(failed.get("reason"), str) and bool(failed["reason"].strip()),
        f"run_failed.reason 为空：{failed!r}",
    )
    _assert(
        not _matching_events(events, "merge_completed", task_id="T1.1"),
        "reject 不应产生 T1.1 merge_completed",
    )
    _assert(_changelog_empty(run_dir), "reject 时 changelog 应不存在或为空")
    project = run_dir / "project"
    _assert(not _main_has_path(project, "src/app.py"), "reject 不应把 src/app.py 合入 main")
    _assert(
        not _main_merges(project), f"reject 时 main 不应有 merge 提交：{_main_merges(project)!r}"
    )


def _find_run_dir(runs_dir: Path) -> Path | None:
    if not runs_dir.is_dir():
        return None
    dirs = sorted(
        item for item in runs_dir.iterdir() if item.is_dir() and (item / "state.json").is_file()
    )
    return dirs[0] if dirs else None


def _snapshot(run_dir: Path | None) -> str:
    if run_dir is None:
        return "(run_dir=None)"
    state = _json_or_none(run_dir / "state.json") or {}
    manifest = _json_or_none(run_dir / "manifest.json") or {}
    tasks = {
        str(task.get("id")): task.get("status")
        for task in state.get("tasks") or []
        if isinstance(task, Mapping)
    }
    requests = [
        {
            "task_id": req.get("task_id"),
            "status": req.get("status"),
            "escalations": req.get("escalations"),
            "allowed_roles": req.get("allowed_roles"),
        }
        for req in _requests(state)
    ]
    events = _events_soft(run_dir)
    tail = [(event.get("event"), event.get("action"), event.get("role")) for event in events[-8:]]
    control = run_dir / "control"
    listing: dict[str, list[str]] = {}
    for label, path in (
        ("pending", control),
        ("done", control / "done"),
        ("rejected", control / "rejected"),
    ):
        if path.is_dir():
            try:
                listing[label] = sorted(item.name for item in path.iterdir() if item.is_file())
            except OSError:
                listing[label] = []
    return (
        f"STATE status={state.get('status')!r} tasks={tasks!r} "
        f"human.requests={requests!r} manifest.sealed_at={manifest.get('sealed_at')!r} "
        f"events_tail={tail!r} control={listing!r}"
    )


def _wait_for(
    predicate: Callable[[], Any],
    timeout: float,
    message: str,
    run_dir: Path | None = None,
    interval: float = 0.02,
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = predicate()
        except AssertionError:
            raise
        except Exception:
            value = None
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"{message}\n{_snapshot(run_dir)}")
        time.sleep(interval)


def _wait_state(
    run_dir: Path,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float,
    message: str,
) -> dict[str, Any]:
    def ready() -> dict[str, Any] | None:
        state = _json_or_none(run_dir / "state.json")
        if isinstance(state, dict) and predicate(state):
            return state
        return None

    return _wait_for(ready, timeout, message, run_dir)


def _place_control(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: Mapping[str, Any]) -> None:
    _place_control(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _wait_done(run_dir: Path, name: str, timeout: float = 30) -> dict[str, Any]:
    control = run_dir / "control"
    done = control / "done"
    _wait_for(
        lambda: not (control / name).exists() and (done / name).is_file(),
        timeout,
        f"命令 {name} 未进入 control/done/",
        run_dir,
    )
    return _load_json(done / name)


def _parse_iso(value: Any, label: str) -> datetime:
    _assert(
        isinstance(value, str) and bool(value.strip()),
        f"{label} 应为非空 ISO 时间字符串：{value!r}",
    )
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AssertionError(f"{label} 不是合法 ISO 时间：{value!r}") from exc
    return moment


def _validate_waiting_request(req: Mapping[str, Any], *, timeout_s: float | None = 3600.0) -> None:
    for field in (
        "request_id",
        "task_id",
        "node_id",
        "attempt_no",
        "ticket_id",
        "approval_type",
        "label",
        "materials",
        "actions",
        "allowed_roles",
        "timeout",
        "status",
        "requested_at",
        "deadline_at",
        "escalations",
    ):
        _assert(field in req, f"pending human 请求缺少字段 {field!r}：{req!r}")
    _assert(
        isinstance(req.get("request_id"), str) and bool(req["request_id"].strip()),
        f"request_id 非空字符串非法：{req!r}",
    )
    _assert(req.get("task_id") == "T1.1", f"请求 task_id 应为 T1.1：{req!r}")
    _assert(req.get("node_id") == "N_human_merge", f"请求 node_id 应为 N_human_merge：{req!r}")
    attempt_no = req.get("attempt_no")
    _assert(
        isinstance(attempt_no, int) and not isinstance(attempt_no, bool) and attempt_no >= 1,
        f"attempt_no 应为 >=1 整数：{req!r}",
    )
    _assert(
        isinstance(req.get("ticket_id"), str) and bool(req["ticket_id"].strip()),
        f"ticket_id 应为非空字符串：{req!r}",
    )
    _assert(
        req.get("approval_type") == "approval",
        f"approval_type 应为 approval：{req!r}",
    )
    _assert(
        isinstance(req.get("label"), str) and bool(req["label"].strip()),
        f"label 应为非空字符串：{req!r}",
    )
    materials = req.get("materials")
    _assert(isinstance(materials, list) and bool(materials), f"materials 应为非空 list：{req!r}")
    material_types: set[str] = set()
    for material in materials:
        _assert(isinstance(material, Mapping), f"materials 项不是对象：{material!r}")
        for key in ("type", "ref", "content"):
            _assert(key in material, f"material 缺少 {key}：{material!r}")
        _assert(
            isinstance(material.get("type"), str)
            and isinstance(material.get("ref"), str)
            and isinstance(material.get("content"), str),
            f"material 字段类型不符：{material!r}",
        )
        material_types.add(str(material.get("type")))
    _assert(
        {"diff", "design_section", "review"} <= material_types,
        f"materials 未覆盖 diff/design_section/review：{material_types!r}",
    )
    _assert(
        req.get("actions") == ["approve", "reject", "supplement"],
        f"actions 与示例配置不符：{req.get('actions')!r}",
    )
    _assert(
        req.get("allowed_roles") == ["operator", "reviewer"],
        f"allowed_roles 与示例配置不符：{req.get('allowed_roles')!r}",
    )
    timeout = req.get("timeout")
    _assert(isinstance(timeout, Mapping), f"timeout 应为对象：{req!r}")
    if timeout_s is not None:
        seconds = timeout.get("seconds")
        _assert(
            isinstance(seconds, (int, float))
            and not isinstance(seconds, bool)
            and abs(float(seconds) - timeout_s) <= 0.01,
            f"请求 timeout.seconds 应为 {timeout_s}：{timeout!r}",
        )
        delta = (
            _parse_iso(req.get("deadline_at"), "deadline_at")
            - _parse_iso(req.get("requested_at"), "requested_at")
        ).total_seconds()
        _assert(
            abs(delta - timeout_s) <= 2,
            f"deadline_at - requested_at={delta}s，应与 timeout_s={timeout_s} 一致：{req!r}",
        )
    _assert(req.get("status") == "waiting", f"pending 请求 status 应为 waiting：{req!r}")
    _assert(
        isinstance(req.get("escalations"), int) and req.get("escalations") == 0,
        f"初始请求 escalations 应为 0：{req!r}",
    )
    _assert(
        timeout.get("on_timeout") in {"default", "escalate"},
        f"timeout.on_timeout 非法：{timeout!r}",
    )
    _assert(
        timeout.get("default_action") in {"approve", "reject"},
        f"timeout.default_action 非法：{timeout!r}",
    )


def _validate_waiting_state(run_dir: Path, state: Mapping[str, Any]) -> dict[str, Any]:
    _assert(
        state.get("status") == "waiting_human",
        f"state.status 应为 waiting_human，实际 {state.get('status')!r}",
    )
    tasks = _task_map(state)
    t1 = tasks.get("T1.1") or {}
    _assert(
        t1.get("status") == "WAITING_HUMAN",
        f"coding 任务 T1.1 应为 WAITING_HUMAN：{t1!r}",
    )
    pending = _pending_requests(state)
    _assert(len(pending) == 1, f"应恰有 1 个 pending human 请求：{_requests(state)!r}")
    req = pending[0]
    _validate_waiting_request(req)
    events = _events(run_dir)
    waiting = _require_event(
        events,
        "human_node_waiting",
        request_id=req["request_id"],
        task_id="T1.1",
        node_id="N_human_merge",
    )
    _assert(
        waiting.get("approval_type") == "approval"
        and waiting.get("actions") == ["approve", "reject", "supplement"]
        and waiting.get("allowed_roles") == ["operator", "reviewer"],
        f"human_node_waiting 字段异常：{waiting!r}",
    )
    _assert(
        not _matching_events(events, "human_node_resolved"),
        f"尚未决定前不应出现 human_node_resolved：{events[-5:]!r}",
    )
    manifest = _load_json(run_dir / "manifest.json")
    _assert(not manifest.get("sealed_at"), f"等待 human 时 manifest 不应封存：{manifest!r}")
    project = run_dir / "project"
    _assert(not _main_has_path(project, "src/app.py"), "等待 human 时不应已合入 src/app.py")
    _assert(
        not _main_merges(project), f"等待 human 时 main 不应有 merge：{_main_merges(project)!r}"
    )
    _assert(_changelog_empty(run_dir), "等待 human 时 changelog 应不存在或为空")
    return req


class _Resident:
    """Run ``se.run(..., wait_for_control=True)`` on a background thread."""

    def __init__(self, idea: str, config: Any, runs_dir: Path) -> None:
        self.idea = idea
        self.config = config
        self.runs_dir = runs_dir
        self.result: dict[str, Any] = {}
        self.thread = threading.Thread(target=self._drive, name=f"verify-146f-{idea}", daemon=True)

    def _drive(self) -> None:
        try:
            self.result["run_dir"] = se.run(
                self.idea,
                config=self.config,
                runs_dir=self.runs_dir,
                wait_for_control=True,
            )
        except BaseException as exc:
            self.result["error"] = exc
            self.result["traceback"] = traceback.format_exc()

    def start(self) -> None:
        self.thread.start()

    def wait_run_dir(self, timeout: float = 60) -> Path:
        run_dir = _wait_for(
            lambda: _find_run_dir(self.runs_dir),
            timeout,
            f"se.run 未创建 run 目录（runs_dir={self.runs_dir}）",
        )
        _assert(isinstance(run_dir, Path), f"未找到 run 目录：{run_dir!r}")
        return run_dir

    def join(self, timeout: float = 60) -> Path:
        self.thread.join(timeout)
        _assert(
            not self.thread.is_alive(),
            f"常驻 se.run(..., wait_for_control=True) 未在 {timeout}s 内结束",
        )
        if "error" in self.result:
            raise AssertionError(
                f"常驻 se.run 抛出异常：{self.result['error']}\n{self.result.get('traceback', '')}"
            )
        run_dir = self.result.get("run_dir")
        _assert(isinstance(run_dir, Path), f"se.run 未返回 run_dir：{run_dir!r}")
        return run_dir


def _shutdown(resident: _Resident | None, run_dir: Path | None) -> None:
    if resident is None or not resident.thread.is_alive():
        return
    for attempt in range(15):
        if not resident.thread.is_alive():
            return
        if run_dir is not None and run_dir.is_dir():
            try:
                state = _json_or_none(run_dir / "state.json") or {}
                status = state.get("status")
                if status == "paused":
                    _place_json(run_dir, f"9999-abort-resume-{attempt}.json", {"type": "resume"})
                elif status == "waiting_human":
                    for index, req in enumerate(_active_requests(state)):
                        roles = req.get("allowed_roles") or ["operator"]
                        role = roles[0] if isinstance(roles, list) and roles else "operator"
                        _place_json(
                            run_dir,
                            f"9998-abort-reject-{attempt}-{index}.json",
                            {
                                "type": "resolve-human",
                                "task_id": req.get("task_id"),
                                "node_id": req.get("node_id") or "N_human_merge",
                                "action": "reject",
                                "reason": "verify abort",
                                "role": role,
                            },
                        )
            except Exception:
                pass
        resident.thread.join(0.2)


def _write_harness_section(script_path: Path) -> str:
    return "\n".join(
        [
            "[harness]",
            'default = "claude"',
            f"claude_bin = {json.dumps(sys.executable)}",
            f"claude_args = [{json.dumps(str(script_path))}]",
            "",
        ]
    )


def _write_example_config(work: Path, script_path: Path, *, extra_sections: str = "") -> Path:
    text = (EXAMPLE_DIR / "se.toml").read_text(encoding="utf-8")
    text = text.replace("tick_interval_ms = 50", "tick_interval_ms = 20")
    parts = [text.rstrip()]
    if extra_sections.strip():
        parts.append(extra_sections.strip())
    parts.append(_write_harness_section(script_path).strip())
    config_path = work / "se.toml"
    config_path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return config_path


def _write_timeout_config(
    work: Path,
    script_path: Path,
    *,
    timeout_s: float,
    on_timeout: str,
    default_action: str,
    allowed_roles: tuple[str, ...] = ("operator",),
    escalate_roles: tuple[str, ...] = ("lead",),
) -> Path:
    path = work / "se.toml"
    path.write_text(
        "\n".join(
            [
                "[run]",
                "tick_interval_ms = 20",
                "",
                "[human]",
                "enabled = true",
                'playbooks = ["coding.v1", "test-code.v1"]',
                'approval_type = "approval"',
                'materials = ["diff", "design_section", "review"]',
                'actions = ["approve", "reject", "supplement"]',
                f"allowed_roles = {json.dumps(list(allowed_roles))}",
                f"timeout_s = {float(timeout_s)!r}",
                f'on_timeout = "{on_timeout}"',
                f'default_action = "{default_action}"',
                f"escalate_roles = {json.dumps(list(escalate_roles))}",
                "",
                _write_harness_section(script_path),
            ]
        ),
        encoding="utf-8",
    )
    return path


def _write_default_config(work: Path, script_path: Path) -> Path:
    path = work / "se.toml"
    path.write_text(
        "\n".join(
            [
                "[run]",
                "tick_interval_ms = 20",
                "",
                _write_harness_section(script_path),
            ]
        ),
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------- page server


class _PageServer:
    def __init__(self, base: str, process: subprocess.Popen[bytes], run_dir: Path) -> None:
        self.base = base
        self.process = process
        self.run_dir = run_dir

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(
            self.base + path, data=body, method=method, headers=dict(headers or {})
        )
        try:
            with PAGE_OPENER.open(request, timeout=5) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as error:
            return int(error.code), error.read()

    def get(self, path: str) -> tuple[int, bytes]:
        return self.request("GET", path)

    def post_control(self, payload: Mapping[str, Any], key: str) -> tuple[int, bytes]:
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": key,
            "Origin": self.base,
        }
        return self.request(
            "POST",
            "/control",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers,
        )

    def close(self) -> None:
        process = self.process
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _node_command() -> list[str]:
    node = shutil.which("node")
    if node is None:
        raise AssertionError("页面服务端到端验收需要 node 可执行文件（node >= 22.6）")
    version = subprocess.run(
        [node, "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    ).stdout.strip()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.\d+", version)
    if match is None:
        raise AssertionError(f"无法识别 node 版本：{version!r}")
    major, minor = int(match.group(1)), int(match.group(2))
    if major < 22 or (major == 22 and minor < 6):
        raise AssertionError(
            f"页面服务需要 node >= 22.6 支持 TypeScript type stripping，当前 {version}"
        )
    command = [node]
    if (major == 22 and minor < 18) or (major == 23 and minor < 6):
        command.append("--experimental-strip-types")
    return command


def _start_page_server(run_id: str, runs_dir: Path, work: Path) -> _PageServer:
    ui_dir = REPO / "src" / "ui"
    server = ui_dir / "server" / "index.ts"
    _assert(server.is_file(), f"页面服务入口不存在：{server}")
    last_error = ""
    for attempt in range(3):
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        out_path = work / f".page-server-{attempt}.out.log"
        err_path = work / f".page-server-{attempt}.err.log"
        with out_path.open("wb") as out_handle, err_path.open("wb") as err_handle:
            process = subprocess.Popen(
                _node_command()
                + [
                    str(server),
                    "--run",
                    run_id,
                    "--runs-dir",
                    str(runs_dir),
                    "--port",
                    str(port),
                ],
                cwd=str(ui_dir),
                stdin=subprocess.DEVNULL,
                stdout=out_handle,
                stderr=err_handle,
            )
        page = _PageServer(base, process, runs_dir / run_id)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                status, _ = page.get("/data/state.json")
                if status == 200:
                    return page
            except OSError:
                pass
            time.sleep(0.05)
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        stderr = _soft_text(err_path)
        last_error = f"attempt={attempt} port={port} stderr={stderr.strip()[-1200:]}"
        if "EADDRINUSE" not in stderr:
            raise AssertionError(f"页面服务启动失败或 /data/state.json 不可读：{last_error}")
    raise AssertionError(f"页面服务无法绑定空闲 loopback 端口：{last_error}")


# ---------------------------------------------------------------- provider


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [
            item if isinstance(item, str) else item.get("text", "")
            for item in value
            if isinstance(item, str) or isinstance(item, dict)
        ]
        return "\n".join(part for part in parts if isinstance(part, str))
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return value["text"]
    return ""


def _planning_document(task_id: str) -> str:
    with tempfile.TemporaryDirectory(prefix="verify-146f-doc-") as raw:
        outcome = PlanningExecutor().run({"task_id": task_id}, Path(raw))
    result = outcome.get("result")
    _assert(isinstance(result, Mapping), f"PlanningExecutor 未返回 result 对象：{outcome!r}")
    assert isinstance(result, Mapping)
    payload = result.get("payload")
    _assert(isinstance(payload, Mapping), f"PlanningExecutor 未返回 payload：{outcome!r}")
    assert isinstance(payload, Mapping)
    document = payload.get("document")
    _assert(isinstance(document, str), f"PlanningExecutor 未返回 document 文本：{outcome!r}")
    assert isinstance(document, str)
    if task_id == "P-TASK":
        _assert(_T1_LINE in document, f"PlanningExecutor task.md 缺少预期 T1.1 行：{document!r}")
        return document.replace(_T1_LINE, _TWO_TASKS)
    if task_id == "P-TEST":
        return document.rstrip() + "\n" + _SUPPLEMENT_TC02
    return document


class _OfflineDocProvider:
    """Loopback OpenAI-compatible fake provider: planning docs + review PASSED."""

    def __init__(self) -> None:
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.requests: list[str] = []

    def start(self) -> str:
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    body = {}
                content = provider.respond(body)
                reply = {
                    "id": "chatcmpl-146f",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": body.get("model") or "offline-doc-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="verify-146f-provider", daemon=True
        )
        self._thread.start()
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def respond(self, body: Mapping[str, Any]) -> str:
        messages = body.get("messages") or []
        system_parts: list[str] = []
        user_parts: list[str] = []
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, Mapping):
                    continue
                text = _message_text(message.get("content"))
                if message.get("role") == "system":
                    system_parts.append(text)
                elif message.get("role") == "user":
                    user_parts.append(text)
        system = "\n".join(system_parts)
        user = "\n".join(user_parts)
        combined = f"{system}\n{user}"
        if "身份提交第" in user and "发言" in user:
            role_match = re.search(r"- role:\s*(\w+)", user)
            round_match = re.search(r"- round:\s*(\d+)", user)
            role = role_match.group(1) if role_match else "pm"
            round_no = int(round_match.group(1)) if round_match else 1
            payload = {
                "claim": f"{role} 主张：第 {round_no} 轮按最小闭环推进。",
                "evidence": [
                    {
                        "ref": "docs/spec-execution.md#4.6",
                        "quote": "一次发言 = 一次 discussion 票派发",
                    }
                ],
                "risk": "",
                "response_to": None,
                "stop": False,
            }
            with self._lock:
                self.requests.append(f"discussion-{role}-R{round_no}")
            return json.dumps(payload, ensure_ascii=False)
        if "请产出目标快照 goal.json" in user:
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            idea = (
                idea_match.group(1).strip()
                if idea_match and idea_match.group(1).strip()
                else "离线默认目标"
            )
            goal = {
                "schema_version": "se.evaluation.goal.v1",
                "goal_id": "goal-0001",
                "idea": idea,
                "confirmed_goals": [{"id": "G-01", "statement": "验证离线规划与评价闭环。"}],
                "scope": {"in": ["规划任务链与评价门"], "out": ["真实模型联调"]},
                "constraints": [{"id": "CON-01", "statement": "全部验证离线、确定性执行。"}],
                "decision_criteria": [{"id": "DC-01", "statement": "记录可追溯且封存不可变。"}],
                "acceptance_expectations": [{"id": "AE-01", "statement": "有效接受记录解锁需求。"}],
                "clarifications": [],
                "open_questions": [],
            }
            with self._lock:
                self.requests.append("P-GOAL")
            return json.dumps(goal, ensure_ascii=False)
        if "REVIEW_OUTPUT_SCHEMA" in combined or "【输出绑定" in user:
            head = re.search(r"(eval-\d{4})/(ecycle-\d+) 第(\d+)轮；席位：(\w+)", user)
            if head:
                eid, cycle, round_text, seat = head.groups()
            else:
                eid, cycle, round_text, seat = "eval-0001", "ecycle-0001", "1", "requirement"
            round_no = int(round_text)
            target_match = re.search(r"- target=(\{.*?\})\n", user)
            plan_match = re.search(r"- plan_ref=(\{.*?\})\n", user)
            target = (
                json.loads(target_match.group(1))
                if target_match
                else {
                    "proposal_revision_id": "proposal-0001-r1",
                    "content_hash": "sha256:" + "0" * 64,
                }
            )
            plan_ref = (
                json.loads(plan_match.group(1))
                if plan_match
                else {
                    "plan_id": "plan-0001",
                    "content_hash": "sha256:" + "0" * 64,
                }
            )
            prior_match = re.search(r"旧阻断项 id：(\[.*?\])", user)
            prior_ids = json.loads(prior_match.group(1)) if prior_match else []
            evidence = [
                {
                    "source": "proposal",
                    "ref": f"{target['proposal_revision_id']}#Solution",
                    "quote": "已按修改要求修订",
                }
            ]
            prior_reviews = [
                {
                    "finding_id": str(fid),
                    "resolution": "resolved",
                    "reason": "离线确定性复核：新修订已解决。",
                    "evidence": evidence,
                }
                for fid in prior_ids
            ]
            review = {
                "schema_version": "se.evaluation.review.v1",
                "status": "complete",
                "evaluation_id": eid,
                "cycle_id": cycle,
                "round_no": round_no,
                "seat": seat,
                "review_id": f"{eid}/{seat}/R{round_no}",
                "target": target,
                "plan_ref": plan_ref,
                "findings": [],
                "prior_finding_reviews": prior_reviews,
                "notes": [],
            }
            with self._lock:
                self.requests.append(f"evaluation-review-{seat}")
            return json.dumps(review, ensure_ascii=False)

        if (
            '"verdict"' in combined
            or "reviewer 票" in user
            or "reviewer（审查者）" in system
            or ("verdict" in system and "rubric" in system)
        ):
            payload = {
                "verdict": "PASSED",
                "rubric": [
                    {
                        "item": "verify-146f offline review",
                        "status": "PASSED",
                        "evidence": "offline fake provider",
                    }
                ],
            }
            with self._lock:
                self.requests.append("review")
            return json.dumps(payload, ensure_ascii=False)
        match = re.search(r"请产出\s*([a-z-]+\.md)", user)
        artifact = match.group(1) if match else None
        if artifact not in _ARTIFACT_TASKS:
            inferred = [name for name in _ARTIFACT_TASKS if name in combined]
            artifact = inferred[0] if len(inferred) == 1 else "discussion.md"
        task_id = _ARTIFACT_TASKS[artifact]
        document = _planning_document(task_id)
        with self._lock:
            self.requests.append(task_id)
        return json.dumps({"artifact": artifact, "content": document}, ensure_ascii=False)

    def stop(self) -> None:
        server = self._server
        if server is not None:
            try:
                server.shutdown()
            finally:
                server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _model_section(base_url: str) -> str:
    return "\n".join(
        [
            "[model]",
            'provider = "openai"',
            f"base_url = {json.dumps(base_url)}",
            'name = "offline-doc-model"',
            'api_key_env = "SE_FAKE_KEY"',
            "request_timeout_s = 60",
        ]
    )


# ---------------------------------------------------------------- scenarios


def check_scenario_1_approve_via_ui(root: Path) -> None:
    work = root / "scenario-1-approve-ui"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    config = load_config(_write_example_config(work, script))
    runs_dir = work / "runs"
    page: _PageServer | None = None
    resident: _Resident | None = None
    run_dir: Path | None = None
    with _env_overrides({"SE_PROVIDER": None, "SE_MODEL_PROVIDER": None}):
        resident = _Resident("146f scenario 1 approve via UI", config, runs_dir)
        resident.start()
        try:
            run_dir = resident.wait_run_dir(60)
            waiting = _wait_state(
                run_dir,
                lambda state: (
                    state.get("status") == "waiting_human" and len(_pending_requests(state)) == 1
                ),
                60,
                "场景 1 未进入 waiting_human",
            )
            req = _validate_waiting_state(run_dir, waiting)
            request_id = str(req["request_id"])
            _assert(
                resident.thread.is_alive(),
                "常驻 se.run 到达 waiting_human 后应保持线程存活等待控制命令",
            )

            page = _start_page_server(run_dir.name, runs_dir, work)
            status, body = page.get("/data/state.json")
            _assert(
                status == 200,
                f"GET /data/state.json 应 200，实际 {status}: {body[:300]!r}",
            )
            served = json.loads(body.decode("utf-8"))
            _assert(
                served.get("status") == "waiting_human",
                f"页面服务 /data/state.json status 应为 waiting_human：{served.get('status')!r}",
            )
            served_pending = _pending_requests(served)
            _assert(
                len(served_pending) == 1 and served_pending[0].get("request_id") == request_id,
                f"页面服务 /data/state.json 未展示 pending 人工请求：{served.get('human')!r}",
            )

            key = str(uuid.uuid4())
            payload = {
                "type": "resolve-human",
                "task_id": "T1.1",
                "node_id": "N_human_merge",
                "action": "approve",
                "reason": "approved via verify-146f page server",
                "role": "operator",
                "actor": "verify-146f",
            }
            status, body = page.post_control(payload, key)
            _assert(
                status == 202,
                f"POST /control resolve-human 应 202，实际 {status}: {body[:400]!r}",
            )
            reply = json.loads(body.decode("utf-8"))
            _assert(reply.get("ok") is True, f"POST /control 响应异常：{reply!r}")
            _assert(
                reply.get("file") == f"{key}.json",
                f"POST /control 返回文件名不符：{reply!r}",
            )

            done_path = run_dir / "control" / "done" / f"{key}.json"
            _wait_for(
                lambda: done_path.is_file() and not (run_dir / "control" / f"{key}.json").exists(),
                30,
                f"UI 提交的命令 {key}.json 未进入 control/done/",
                run_dir,
            )
            done = _load_json(done_path)
            _assert(
                done.get("type") == "resolve-human"
                and done.get("action") == "approve"
                and done.get("role") == "operator"
                and done.get("reason") == payload["reason"]
                and done.get("task_id") == "T1.1"
                and done.get("node_id") == "N_human_merge",
                f"control/done/{key}.json 内容不符：{done!r}",
            )

            returned = resident.join(60)
            _assert(
                returned.resolve() == run_dir.resolve(),
                f"se.run 返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
            )
            final_state = _load_json(run_dir / "state.json")
            _assert_merged_completed(run_dir, final_state)
            events = _events(run_dir)
            resolved = _require_event(
                events,
                "human_node_resolved",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="approve",
                role="operator",
                reason=payload["reason"],
            )
            _assert(
                resolved.get("via") == "human",
                f"人工 approve 的 human_node_resolved.via 应为 human：{resolved!r}",
            )
            final_req = next(
                item for item in _requests(final_state) if item.get("request_id") == request_id
            )
            _assert(
                final_req.get("status") == "approved"
                and final_req.get("action") == "approve"
                and final_req.get("role") == "operator"
                and final_req.get("reason") == payload["reason"]
                and final_req.get("via") == "human"
                and isinstance(final_req.get("decided_at"), str)
                and bool(str(final_req["decided_at"]).strip()),
                f"approve 后 state 请求记录异常：{final_req!r}",
            )
            _assert(
                not (run_dir / "control" / f"{key}.json").exists(),
                "control/ 仍滞留已处理命令",
            )
        finally:
            if page is not None:
                page.close()
            _shutdown(resident, run_dir)


def check_scenario_2_reject(root: Path) -> None:
    work = root / "scenario-2-reject"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    provider = _OfflineDocProvider()
    resident: _Resident | None = None
    run_dir: Path | None = None
    try:
        with _env_overrides(
            {
                "SE_PROVIDER": "1",
                "SE_MODEL_PROVIDER": "openai",
                "SE_FAKE_KEY": "offline-test-key",
            }
        ):
            base_url = provider.start()
            config = load_config(
                _write_example_config(work, script, extra_sections=_model_section(base_url))
            )
            runs_dir = work / "runs"
            resident = _Resident("146f scenario 2 reject", config, runs_dir)
            resident.start()
            try:
                run_dir = resident.wait_run_dir(60)
                waiting = _wait_state(
                    run_dir,
                    lambda state: (
                        state.get("status") == "waiting_human"
                        and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                        and (_task_map(state).get("T2.1") or {}).get("status") == "BLOCKED"
                        and len(_pending_requests(state)) == 1
                    ),
                    60,
                    "场景 2 未进入 waiting_human 或下游 T2.1 未 BLOCKED",
                )
                req = _validate_waiting_state(run_dir, waiting)
                request_id = str(req["request_id"])
                reject_payload = _load_json(EXAMPLE_DIR / "control-reject.json")
                _place_json(run_dir, "0001-reject.json", reject_payload)
                done = _wait_done(run_dir, "0001-reject.json", 30)
                _assert(
                    done.get("action") == "reject",
                    f"control/done 中 reject 命令内容异常：{done!r}",
                )
                returned = resident.join(60)
                _assert(
                    returned.resolve() == run_dir.resolve(),
                    f"se.run 返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
                )
                final_state = _load_json(run_dir / "state.json")
                _assert_rejected_terminal(run_dir, final_state)
                tasks = _task_map(final_state)
                _assert(
                    (tasks.get("T2.1") or {}).get("status") == "BLOCKED",
                    f"reject 后下游 T2.1 应 BLOCKED：{tasks.get('T2.1')!r}",
                )
                events = _events(run_dir)
                _require_event(
                    events,
                    "human_node_resolved",
                    request_id=request_id,
                    task_id="T1.1",
                    node_id="N_human_merge",
                    action="reject",
                    role=str(reject_payload["role"]),
                    reason=str(reject_payload["reason"]),
                )
                final_req = next(
                    item for item in _requests(final_state) if item.get("request_id") == request_id
                )
                _assert(
                    final_req.get("status") == "rejected"
                    and final_req.get("action") == "reject"
                    and final_req.get("role") == reject_payload["role"]
                    and final_req.get("reason") == reject_payload["reason"],
                    f"reject 后 state 请求记录异常：{final_req!r}",
                )
                _assert(
                    (run_dir / "control" / "done" / "0001-reject.json").is_file(),
                    "reject 命令未保留在 control/done/",
                )
            finally:
                _shutdown(resident, run_dir)
    finally:
        provider.stop()


def check_scenario_3_supplement(root: Path) -> None:
    work = root / "scenario-3-supplement"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    config = load_config(_write_example_config(work, script))
    runs_dir = work / "runs"
    resident: _Resident | None = None
    run_dir: Path | None = None
    with _env_overrides({"SE_PROVIDER": None, "SE_MODEL_PROVIDER": None}):
        resident = _Resident("146f scenario 3 supplement", config, runs_dir)
        resident.start()
        try:
            run_dir = resident.wait_run_dir(60)
            waiting = _wait_state(
                run_dir,
                lambda state: (
                    state.get("status") == "waiting_human" and len(_pending_requests(state)) == 1
                ),
                60,
                "场景 3 未进入 waiting_human",
            )
            req = _validate_waiting_state(run_dir, waiting)
            request_id = str(req["request_id"])
            supplement_payload = _load_json(EXAMPLE_DIR / "control-supplement.json")
            input_text = str(supplement_payload.get("input"))
            _assert(bool(input_text.strip()), "示例 supplement 命令 input 为空")
            _place_json(run_dir, "0001-supplement.json", supplement_payload)
            done = _wait_done(run_dir, "0001-supplement.json", 30)
            _assert(
                done.get("action") == "supplement" and done.get("input") == input_text,
                f"control/done 中 supplement 命令内容异常：{done!r}",
            )
            returned = resident.join(60)
            _assert(
                returned.resolve() == run_dir.resolve(),
                f"se.run 返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
            )
            final_state = _load_json(run_dir / "state.json")
            _assert_merged_completed(run_dir, final_state)
            events = _events(run_dir)
            resolved = _require_event(
                events,
                "human_node_resolved",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="supplement",
                role=str(supplement_payload["role"]),
                reason=str(supplement_payload["reason"]),
                input=input_text,
            )
            _assert(
                resolved.get("input") == input_text,
                f"human_node_resolved.input 不符：{resolved!r}",
            )
            final_req = next(
                item for item in _requests(final_state) if item.get("request_id") == request_id
            )
            _assert(
                final_req.get("status") == "supplemented"
                and final_req.get("action") == "supplement"
                and final_req.get("input") == input_text,
                f"supplement 后 state 请求记录异常：{final_req!r}",
            )
        finally:
            _shutdown(resident, run_dir)


def check_scenario_4_timeout(root: Path) -> None:
    _timeout_default_approve(root)
    _timeout_escalate_second_timeout(root)


def _timeout_default_approve(root: Path) -> None:
    work = root / "scenario-4-timeout-default-approve"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    timeout_s = 0.3
    config = load_config(
        _write_timeout_config(
            work,
            script,
            timeout_s=timeout_s,
            on_timeout="default",
            default_action="approve",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    runs_dir = work / "runs"
    resident: _Resident | None = None
    run_dir: Path | None = None
    with _env_overrides({"SE_PROVIDER": None, "SE_MODEL_PROVIDER": None}):
        resident = _Resident("146f scenario 4 timeout default approve", config, runs_dir)
        resident.start()
        try:
            run_dir = resident.wait_run_dir(60)
            returned = resident.join(60)
            _assert(
                returned.resolve() == run_dir.resolve(),
                f"se.run 返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
            )
            final_state = _load_json(run_dir / "state.json")
            _assert_merged_completed(run_dir, final_state)
            requests = _requests(final_state)
            _assert(len(requests) == 1, f"应恰有 1 个 human 请求：{requests!r}")
            req = requests[0]
            request_id = str(req.get("request_id"))
            events = _events(run_dir)
            timeout_event = _require_event(
                events,
                "human_node_timeout",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="default",
                default_action="approve",
            )
            seconds = timeout_event.get("seconds")
            _assert(
                isinstance(seconds, (int, float))
                and not isinstance(seconds, bool)
                and abs(float(seconds) - timeout_s) <= 0.01,
                f"human_node_timeout.seconds 应为 {timeout_s}：{timeout_event!r}",
            )
            _require_event(
                events,
                "human_node_resolved",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="approve",
                role="timeout",
                via="timeout",
            )
            _assert(
                req.get("status") == "approved"
                and req.get("role") == "timeout"
                and req.get("via") == "timeout"
                and req.get("timed_out") is True,
                f"default approve 超时后 state 请求记录异常：{req!r}",
            )
        finally:
            _shutdown(resident, run_dir)


def _timeout_escalate_second_timeout(root: Path) -> None:
    work = root / "scenario-4-timeout-escalate"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    timeout_s = 0.3
    config = load_config(
        _write_timeout_config(
            work,
            script,
            timeout_s=timeout_s,
            on_timeout="escalate",
            default_action="reject",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    runs_dir = work / "runs"
    resident: _Resident | None = None
    run_dir: Path | None = None
    with _env_overrides({"SE_PROVIDER": None, "SE_MODEL_PROVIDER": None}):
        resident = _Resident("146f scenario 4 timeout escalate", config, runs_dir)
        resident.start()
        try:
            run_dir = resident.wait_run_dir(60)
            waiting = _wait_state(
                run_dir,
                lambda state: (
                    state.get("status") == "waiting_human" and len(_active_requests(state)) == 1
                ),
                30,
                "escalate 场景未进入 waiting_human",
            )
            initial_req = _active_requests(waiting)[0]
            request_id = str(initial_req.get("request_id"))
            initial_deadline = _parse_iso(initial_req.get("deadline_at"), "初始 deadline_at")
            escalated_state = _wait_state(
                run_dir,
                lambda state: any(
                    item.get("request_id") == request_id and item.get("status") == "escalated"
                    for item in _requests(state)
                ),
                30,
                "首次超时后请求未进入 escalated 状态",
            )
            esc_req = next(
                item for item in _requests(escalated_state) if item.get("request_id") == request_id
            )
            roles = esc_req.get("allowed_roles")
            _assert(
                isinstance(roles, list) and "operator" in roles and "lead" in roles,
                f"升级后 allowed_roles 应保留 operator 并加入 lead：{esc_req!r}",
            )
            escalations = esc_req.get("escalations")
            _assert(
                isinstance(escalations, int)
                and not isinstance(escalations, bool)
                and escalations >= 1,
                f"升级后 escalations 应 >=1：{esc_req!r}",
            )
            new_deadline = _parse_iso(esc_req.get("deadline_at"), "升级后 deadline_at")
            _assert(
                new_deadline > initial_deadline,
                f"升级后 deadline_at 应晚于初始 deadline：{new_deadline} <= {initial_deadline}",
            )
            _assert(
                (_task_map(escalated_state).get("T1.1") or {}).get("status") == "WAITING_HUMAN",
                f"升级后 T1.1 应仍 WAITING_HUMAN：{_task_map(escalated_state).get('T1.1')!r}",
            )
            escalation_events = _events_soft(run_dir)
            esc_event = _require_event(
                escalation_events,
                "human_node_timeout",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="escalate",
            )
            esc_roles = esc_event.get("allowed_roles") or []
            _assert(
                isinstance(esc_roles, list) and "operator" in esc_roles and "lead" in esc_roles,
                f"human_node_timeout(escalate).allowed_roles 应含 operator/lead：{esc_event!r}",
            )
            _assert(
                not _matching_events(
                    escalation_events,
                    "human_node_resolved",
                    request_id=request_id,
                ),
                "首次升级超时不应产生 human_node_resolved",
            )

            returned = resident.join(60)
            _assert(
                returned.resolve() == run_dir.resolve(),
                f"se.run 返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
            )
            final_state = _load_json(run_dir / "state.json")
            _assert_rejected_terminal(run_dir, final_state)
            events = _events(run_dir)
            timeout_events = _matching_events(
                events,
                "human_node_timeout",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
            )
            _assert(
                [event.get("action") for event in timeout_events] == ["escalate", "default"],
                f"应有两次超时事件 escalate→default，实际 {timeout_events!r}",
            )
            second = timeout_events[1]
            _assert(
                second.get("default_action") == "reject",
                f"二次超时 default_action 应为 reject：{second!r}",
            )
            second_escalations = second.get("escalations")
            _assert(
                isinstance(second_escalations, int)
                and not isinstance(second_escalations, bool)
                and second_escalations >= 1,
                f"二次超时事件应记录 escalations>=1：{second!r}",
            )
            _require_event(
                events,
                "human_node_resolved",
                request_id=request_id,
                task_id="T1.1",
                node_id="N_human_merge",
                action="reject",
                role="timeout",
                via="timeout",
            )
            final_req = next(
                item for item in _requests(final_state) if item.get("request_id") == request_id
            )
            final_roles = final_req.get("allowed_roles") or []
            _assert(
                final_req.get("status") == "rejected"
                and final_req.get("role") == "timeout"
                and final_req.get("via") == "timeout"
                and final_req.get("timed_out") is True
                and isinstance(final_roles, list)
                and "operator" in final_roles
                and "lead" in final_roles,
                f"escalate 二次超时收口后 state 请求记录异常：{final_req!r}",
            )
        finally:
            _shutdown(resident, run_dir)


def check_scenario_5_default_template(root: Path) -> None:
    work = root / "scenario-5-default-template"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "fake_harness.py"
    script.write_text(FAKE_HARNESS, encoding="utf-8")
    missing = load_config(work / "missing-se.toml")
    missing_human = getattr(missing, "human", None)
    _assert(
        missing_human is None or getattr(missing_human, "enabled", False) is False,
        f"缺失 se.toml 默认配置 human.enabled 应为 false：{missing_human!r}",
    )
    config = load_config(_write_default_config(work, script))
    human = getattr(config, "human", None)
    _assert(
        human is None or getattr(human, "enabled", False) is False,
        f"无 [human] 节的配置 human.enabled 应为 false：{human!r}",
    )
    runs_dir = work / "runs"
    with _env_overrides({"SE_PROVIDER": None, "SE_MODEL_PROVIDER": None}):
        try:
            run_dir = se.run(
                "146f default template unchanged",
                config=config,
                runs_dir=runs_dir,
                wait_for_control=False,
            )
        except Exception as exc:
            raise AssertionError(
                f"默认无 [human] 旧模板 run 异常：{type(exc).__name__}: {exc}"
            ) from exc
    state = _load_json(run_dir / "state.json")
    _assert_merged_completed(run_dir, state)
    manifest = _load_json(run_dir / "manifest.json")
    _assert(bool(manifest.get("sealed_at")), f"旧模板 run 未封存：{manifest!r}")
    _assert(
        not state.get("human"),
        f"旧模板 run 不应出现 state.human：{state.get('human')!r}",
    )
    _assert(
        state.get("status") != "waiting_human"
        and not any(
            isinstance(task, Mapping) and task.get("status") == "WAITING_HUMAN"
            for task in state.get("tasks") or []
        ),
        "旧模板 run state 不应出现 waiting_human/WAITING_HUMAN 状态",
    )
    tasks = _task_map(state)
    _assert(
        (tasks.get("T1.1") or {}).get("status") == "DONE",
        f"旧模板 run T1.1 应 DONE：{tasks.get('T1.1')!r}",
    )
    events = _events(run_dir)
    human_events = [
        event
        for event in events
        if isinstance(event.get("event"), str) and event["event"].startswith("human_node_")
    ]
    _assert(not human_events, f"旧模板 run 不应出现 human_node_* 事件：{human_events!r}")
    graph = _load_json(run_dir / "graph.json")
    workflow = graph.get("workflow")
    _assert(isinstance(workflow, Mapping), f"graph.workflow 不是对象：{graph!r}")
    assert isinstance(workflow, Mapping)
    nodes = [node for node in workflow.get("nodes") or [] if isinstance(node, Mapping)]
    human_nodes = [node for node in nodes if node.get("type") == "human"]
    _assert(not human_nodes, f"默认旧模板 graph 不应含 human 节点：{human_nodes!r}")
    _assert(
        all(node.get("id") != "N_human_merge" for node in nodes),
        "默认旧模板 graph 不应含 N_human_merge",
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-146f-"))
    try:
        checks: tuple[tuple[str, Callable[[Path], None]], ...] = (
            ("文档与示例静态验收", lambda _root: check_docs_and_example()),
            ("场景 1 waiting_human→页面服务 approve", check_scenario_1_approve_via_ui),
            ("场景 2 reject 终态", check_scenario_2_reject),
            ("场景 3 supplement 继续", check_scenario_3_supplement),
            ("场景 4 超时 default/escalate", check_scenario_4_timeout),
            ("场景 5 旧模板不变", check_scenario_5_default_template),
        )
        for label, check in checks:
            try:
                check(root)
            except AssertionError as exc:
                raise AssertionError(f"[{label}] {exc}") from exc
            except Exception as exc:
                raise AssertionError(f"[{label}] 非断言异常 {type(exc).__name__}: {exc}") from exc
        print(
            "OK #146f human 节点文档、真实模板示例与端到端集成验收通过"
            "（waiting_human/approve UI/reject/supplement/timeout/旧模板）",
            flush=True,
        )
        return 0
    finally:
        _force_rmtree(root)


if __name__ == "__main__":
    raise SystemExit(main())
