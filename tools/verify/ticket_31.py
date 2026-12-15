#!/usr/bin/env python3
"""#31 验收：合并回 project/main（提交、rebase、--no-ff 合并与 changelog）。

本脚本由不实现该票的一方编写（D-098）。全程离线，经公开入口
``uv run --project <worktree> se run --idea ...`` 在临时目录跑四个真实 git 仓库场景：

1. 正常路径：review 通过 → 提交 → ``git merge --no-ff`` → main 含合并提交与
   ``src/app.py`` → changelog 指向 merge commit → run completed / manifest sealed。
2. main 前进：fake claude 在编码期间向 project/main 提交非冲突改动；探针带计数，
   gate 通过后 rebase 到新 main 并重跑探针（计数 >= 2），再一次 ``--no-ff`` 合并，
   两个提交都在 main 历史中。
3. rebase 冲突：fake claude 同时在 worktree 与 main 写 ``src/app.py``；rebase
   冲突 → ``MERGE_CONFLICT`` / NEEDS_HUMAN，不增 attempt、无 retry_scheduled、
   无 quarantine_created、无 changelog、main 停在 advance 提交、现场 worktree 保留。
4. rebase 后探针失败：main 前进加入 README 的 ``BREAK_PROBE``；gate 通过、review
   通过，rebase 带入 ``BREAK_PROBE`` 后重跑探针失败 → 同样 ``MERGE_CONFLICT`` /
   NEEDS_HUMAN，现场保留。

当前 main 尚无合并回流程，场景 1 会在「main HEAD 不是合并提交」处报清晰的
AssertionError。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")
MARKER_1 = "merge-marker-31"
MARKER_2 = "rebase-marker-31"
MARKER_3 = "worktree-version"
MARKER_4 = "probe-marker-31"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （复用其七份规划文档与 reviewer PASSED 响应）

#: Fake claude template; placeholders are substituted without f-string brace escaping.
FAKE_CLAUDE_TEMPLATE = r"""
import json
import subprocess
import sys
from pathlib import Path

WORK = Path(__WORK__)


def _git(project, *args):
    return subprocess.run(
        [
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=se",
            "-c",
            "user.email=se@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _package():
    for arg in reversed(sys.argv[1:]):
        if arg.endswith(".json") and Path(arg).is_file():
            try:
                return json.loads(Path(arg).read_text(encoding="utf-8"))
            except ValueError:
                pass
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    start = raw.find("{")
    if start != -1:
        try:
            return json.loads(raw[start:])
        except ValueError:
            pass
    raise SystemExit("fake claude: missing input package")


package = _package()
calls = WORK / "claude-calls.log"
with calls.open("a", encoding="utf-8") as handle:
    handle.write("called\n")

ticket = package.get("ticket") or package.get("ticket_data") or {}
result_path = package.get("result_path")
app = Path("src/app.py")
app.parent.mkdir(parents=True, exist_ok=True)
app.write_text("def main():\n    print('__MARKER__')\n", encoding="utf-8")

__ACTION__

envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created app"}],
    "payload": {},
    "self_report": "31 fake CLI",
}
if not result_path:
    raise SystemExit("fake claude: missing result_path")
Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
print(f"fake claude ticket={ticket.get('id')} attempt={ticket.get('attempt_no')}", flush=True)
"""

ACTION_NONE = ""

ACTION_ADVANCE = """
project = next((WORK / "runs").glob("*/project"))
notes = project / "notes"
notes.mkdir(parents=True, exist_ok=True)
(notes / "advance.txt").write_text("advance-31\\n", encoding="utf-8")
_git(project, "add", "notes/advance.txt")
_git(project, "commit", "-m", "advance main 31")
sha = _git(project, "rev-parse", "HEAD").stdout.strip()
(WORK / "advance.txt").write_text(sha + "\\n", encoding="utf-8")
"""

ACTION_CONFLICT = """
project = next((WORK / "runs").glob("*/project"))
main_app = project / "src" / "app.py"
main_app.parent.mkdir(parents=True, exist_ok=True)
main_app.write_text("main-version\\n", encoding="utf-8")
_git(project, "add", "src/app.py")
_git(project, "commit", "-m", "main conflict 31")
sha = _git(project, "rev-parse", "HEAD").stdout.strip()
(WORK / "advance.txt").write_text(sha + "\\n", encoding="utf-8")
"""

ACTION_BREAK_PROBE = """
project = next((WORK / "runs").glob("*/project"))
readme = project / "README.md"
text = readme.read_text(encoding="utf-8") if readme.is_file() else ""
readme.write_text(text + "BREAK_PROBE\\n", encoding="utf-8")
_git(project, "add", "README.md")
_git(project, "commit", "-m", "break probe 31")
sha = _git(project, "rev-parse", "HEAD").stdout.strip()
(WORK / "advance.txt").write_text(sha + "\\n", encoding="utf-8")
"""


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _write_fake_claude(work: Path, marker: str, action: str) -> Path:
    source = (
        FAKE_CLAUDE_TEMPLATE.replace("__WORK__", repr(str(work)))
        .replace("__MARKER__", marker)
        .replace("__ACTION__", action.strip())
    )
    script = work / "fake_claude.py"
    script.write_text(source, encoding="utf-8")
    return script


def _write_config(work: Path, *, base_url: str, script: Path) -> None:
    (work / "se.toml").write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                'name = "offline-doc-model"',
                'api_key_env = "SE_FAKE_KEY"',
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        if name.upper().startswith("ANTHROPIC_") or name in {
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
        }:
            env.pop(name, None)
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    return env


def _run_se(work: Path, tag: str) -> subprocess.CompletedProcess[str]:
    _assert(UV is not None, "#31 找不到 uv，无法启动 se run")
    return subprocess.run(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", f"31：合并回 main {tag}"],
        cwd=work,
        env=_clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


def _run_id(proc: subprocess.CompletedProcess[str]) -> str | None:
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _git(project: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(project), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _git_text(project: Path, *args: str) -> str:
    return _git(project, *args).stdout.strip()


def _merge_parents(project: Path, commit: str) -> list[str]:
    line = _git_text(project, "rev-list", "--parents", "-n", "1", commit)
    return line.split()


def _is_ancestor(project: Path, sha: str, commit: str) -> bool:
    proc = _git(project, "merge-base", "--is-ancestor", sha, commit, check=False)
    return proc.returncode == 0


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"#31 缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"#31 {label} 顶层不是对象：{type(data).__name__}")
    return data


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"#31 缺少 events.jsonl：{path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    return [event for event in events if isinstance(event, dict)]


def _find_task(state: dict[str, Any], task_id: str) -> dict[str, Any]:
    tasks = state.get("tasks") or []
    task = next(
        (item for item in tasks if isinstance(item, dict) and item.get("id") == task_id),
        None,
    )
    _assert(task is not None, f"#31 state.tasks 缺少 {task_id}：{[t.get('id') for t in tasks]}")
    return task


def _changelog_lines(run_dir: Path) -> list[str]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(event.get("event") or "") for event in events]


def _work_text(work: Path, name: str) -> str:
    path = work / name
    _assert(path.is_file(), f"#31 缺少临时工作文件：{path}")
    return path.read_text(encoding="utf-8").strip()


def _claude_calls(work: Path) -> int:
    path = work / "claude-calls.log"
    if not path.is_file():
        return 0
    return len([line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()])


def _probe_count(work: Path) -> int:
    path = work / "probe-counter.txt"
    if not path.is_file():
        return 0
    return len(path.read_text(encoding="utf-8").strip())


def _preserved_worktree(result: RunResult) -> Path | None:
    candidates: list[Path] = []
    for ticket in result.state.get("tickets") or []:
        if not isinstance(ticket, dict) or ticket.get("task_id") != "T1.1":
            continue
        raw = ticket.get("worktree")
        if isinstance(raw, str) and raw.strip():
            path = Path(raw)
            if not path.is_absolute():
                path = result.work / path
            candidates.append(path)
    candidates.append(result.work / ".se" / "worktrees" / result.run_id / "T1.1-a1-N_code")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    _assert(
        False, f"#31 场景{result.tag} 保留的 worktree 不存在，候选：{[str(c) for c in candidates]}"
    )
    return None


def _test_body(probe_check: str) -> str:
    return "\n".join(
        [
            "### TC-01",
            "",
            "requirement: REQ-01",
            "preconditions: 临时目录",
            "input: se run",
            "expected: completed",
            'deploy_cmd: python -c "import sys; sys.exit(0)"',
            f'probe_cmd: python -c "{probe_check}"',
            "",
        ]
    )


#: Scenario 2 probe: count runs, verify src/app.py exists in the worktree.
PROBE_COUNT_APP = (
    "import pathlib, sys; "
    "p = pathlib.Path('../../../..') / 'probe-counter.txt'; "
    "p.open('a', encoding='utf-8').write('x'); "
    "sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)"
)

#: Scenario 4 probe: count runs, require src/app.py and no BREAK_PROBE on main's README.
PROBE_BREAK_CHECK = (
    "import pathlib, sys; "
    "p = pathlib.Path('../../../..') / 'probe-counter.txt'; "
    "p.open('a', encoding='utf-8').write('x'); "
    "ok = pathlib.Path('src/app.py').is_file() and 'BREAK_PROBE' not in "
    "pathlib.Path('README.md').read_text(encoding='utf-8'); "
    "sys.exit(0 if ok else 1)"
)


def _make_handler(test_body: str) -> type[BaseHTTPRequestHandler]:
    """Subclass the #15e handler so only P-TEST's test.md body is overridden."""

    class TestDocHandler(ticket_15e.Handler):
        def do_POST(self) -> None:
            original = ticket_15e.BODIES["test.md"]
            ticket_15e.BODIES["test.md"] = test_body
            try:
                super().do_POST()
            finally:
                ticket_15e.BODIES["test.md"] = original

    return TestDocHandler


@dataclass
class RunResult:
    tag: int
    run_id: str
    work: Path
    run_dir: Path
    project: Path
    state: dict[str, Any]
    events: list[dict[str, Any]]
    manifest: dict[str, Any]


def _check_scenario_1(result: RunResult) -> None:
    state = result.state
    _assert(
        state.get("status") == "completed",
        f"#31 场景1 run status={state.get('status')!r}，期望 'completed'",
    )
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(task.get("status") == "DONE", f"#31 场景1 T1.1 status={task.get('status')!r}")
    _assert(task.get("attempt") == 1, f"#31 场景1 T1.1 attempt={task.get('attempt')!r}，期望 1")
    _assert(
        len(attempts) == 1 and outcomes == ["PASS"],
        f"#31 场景1 T1.1 attempts outcomes={outcomes!r}，期望 ['PASS']",
    )
    _assert(
        bool(result.manifest.get("sealed_at")),
        f"#31 场景1 manifest.sealed_at 为空：{result.manifest!r}",
    )

    main_sha = _git_text(result.project, "rev-parse", "main")
    merges = _git_text(result.project, "log", "--merges", "--format=%H").splitlines()
    _assert(
        merges,
        f"#31 场景1 project main 没有合并提交（M={main_sha}）：git log --merges 为空",
    )
    parents = _merge_parents(result.project, main_sha)
    _assert(
        len(parents) == 3,
        f"#31 场景1 main HEAD {main_sha} 不是双亲合并提交："
        f"git rev-list --parents -n 1 -> {parents!r}",
    )
    _assert(
        main_sha in merges,
        f"#31 场景1 main HEAD {main_sha} 不在合并提交列表 {merges!r}",
    )
    shown = _git_text(result.project, "show", "main:src/app.py")
    _assert(
        MARKER_1 in shown,
        f"#31 场景1 main:src/app.py 缺少标记 {MARKER_1}：{shown!r}",
    )
    status = _git_text(result.project, "status", "--porcelain")
    _assert(status == "", f"#31 场景1 project 工作区不干净：{status!r}")

    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 1,
        f"#31 场景1 changelog.ndjson 期望恰好 1 行，实际 {len(lines)} 行：{lines!r}",
    )
    entry = json.loads(lines[0])
    _assert(isinstance(entry, dict), f"#31 场景1 changelog 行不是对象：{lines[0]!r}")
    _assert(
        entry.get("commit") == main_sha,
        f"#31 场景1 changelog.commit={entry.get('commit')!r}，期望 merge commit {main_sha}",
    )
    _assert(
        entry.get("task_id") == "T1.1",
        f"#31 场景1 changelog.task_id={entry.get('task_id')!r}，期望 'T1.1'",
    )
    files = entry.get("files_modified")
    _assert(isinstance(files, list), f"#31 场景1 files_modified 不是列表：{files!r}")
    _assert(
        all(isinstance(item, dict) for item in files),
        f"#31 场景1 files_modified 元素不是对象：{files!r}",
    )
    diff_names = sorted(
        path
        for path in _git_text(
            result.project, "diff", "--name-only", f"{main_sha}^1", main_sha
        ).splitlines()
        if path
    )
    actual_paths = sorted(str(item.get("path")) for item in files)
    _assert(
        actual_paths == diff_names,
        f"#31 场景1 files_modified paths={actual_paths!r}，期望合并 diff {diff_names!r}",
    )
    app_entry = next((item for item in files if item.get("path") == "src/app.py"), None)
    _assert(
        app_entry is not None and app_entry.get("change") == "created",
        f"#31 场景1 files_modified 缺少 src/app.py created：{files!r}",
    )
    changelog_md = result.run_dir / "artifacts" / "CHANGELOG.md"
    _assert(changelog_md.is_file(), f"#31 场景1 缺少派生物 CHANGELOG.md：{changelog_md}")


def _check_scenario_2(result: RunResult) -> None:
    state = result.state
    _assert(
        state.get("status") == "completed",
        f"#31 场景2 run status={state.get('status')!r}，期望 'completed'",
    )
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(task.get("status") == "DONE", f"#31 场景2 T1.1 status={task.get('status')!r}")
    _assert(task.get("attempt") == 1, f"#31 场景2 T1.1 attempt={task.get('attempt')!r}，期望 1")
    _assert(
        len(attempts) == 1 and outcomes == ["PASS"],
        f"#31 场景2 T1.1 attempts outcomes={outcomes!r}，期望 ['PASS']",
    )
    _assert(
        bool(result.manifest.get("sealed_at")),
        f"#31 场景2 manifest.sealed_at 为空：{result.manifest!r}",
    )

    advance = _work_text(result.work, "advance.txt")
    main_sha = _git_text(result.project, "rev-parse", "main")
    parents = _merge_parents(result.project, main_sha)
    _assert(
        len(parents) == 3,
        f"#31 场景2 main HEAD {main_sha} 不是双亲合并提交：parents={parents!r}",
    )
    _assert(
        _is_ancestor(result.project, advance, main_sha),
        f"#31 场景2 advance {advance} 不是合并提交 {main_sha} 的祖先",
    )
    branch_parents = [commit for commit in parents[1:] if commit != advance]
    _assert(
        branch_parents,
        f"#31 场景2 合并提交没有独立的 branch commit：parents={parents!r} advance={advance}",
    )
    branch_commit = branch_parents[0]
    _assert(
        _is_ancestor(result.project, branch_commit, main_sha),
        f"#31 场景2 branch commit {branch_commit} 不是合并提交 {main_sha} 的祖先",
    )
    _assert(
        _is_ancestor(result.project, advance, branch_commit),
        f"#31 场景2 advance {advance} 不是 rebase 后 branch commit {branch_commit} 的祖先",
    )

    app_content = _git_text(result.project, "show", "main:src/app.py")
    _assert(
        MARKER_2 in app_content,
        f"#31 场景2 main:src/app.py 缺少标记 {MARKER_2}：{app_content!r}",
    )
    advance_content = _git_text(result.project, "show", "main:notes/advance.txt")
    _assert(
        "advance-31" in advance_content,
        f"#31 场景2 main:notes/advance.txt 缺少前进内容：{advance_content!r}",
    )
    status = _git_text(result.project, "status", "--porcelain")
    _assert(status == "", f"#31 场景2 project 工作区不干净：{status!r}")

    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 1,
        f"#31 场景2 changelog.ndjson 期望恰好 1 行，实际 {len(lines)} 行：{lines!r}",
    )
    entry = json.loads(lines[0])
    _assert(isinstance(entry, dict), f"#31 场景2 changelog 行不是对象：{lines[0]!r}")
    _assert(
        entry.get("commit") == main_sha,
        f"#31 场景2 changelog.commit={entry.get('commit')!r}，期望 merge commit {main_sha}",
    )
    files = entry.get("files_modified")
    _assert(isinstance(files, list), f"#31 场景2 files_modified 不是列表：{files!r}")
    _assert(
        all(isinstance(item, dict) for item in files),
        f"#31 场景2 files_modified 元素不是对象：{files!r}",
    )
    diff_names = sorted(
        path
        for path in _git_text(
            result.project, "diff", "--name-only", f"{main_sha}^1", main_sha
        ).splitlines()
        if path
    )
    actual_paths = sorted(str(item.get("path")) for item in files)
    _assert(
        actual_paths == diff_names,
        f"#31 场景2 files_modified paths={actual_paths!r}，期望合并 diff {diff_names!r}",
    )
    _assert(
        (result.run_dir / "artifacts" / "CHANGELOG.md").is_file(),
        f"#31 场景2 缺少派生物 CHANGELOG.md：{result.run_dir / 'artifacts' / 'CHANGELOG.md'}",
    )
    probe_count = _probe_count(result.work)
    _assert(
        probe_count >= 2,
        f"#31 场景2 probe 计数 {probe_count}，期望 >= 2（gate + rebase 后重跑）",
    )


def _check_merge_conflict(result: RunResult, expected_main: str) -> None:
    tag = result.tag
    state = result.state
    _assert(
        state.get("status") == "needs_human",
        f"#31 场景{tag} run status={state.get('status')!r}，期望 'needs_human'",
    )
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(
        task.get("status") == "NEEDS_HUMAN",
        f"#31 场景{tag} T1.1 status={task.get('status')!r}，期望 'NEEDS_HUMAN'",
    )
    _assert(
        task.get("attempt") == 1,
        f"#31 场景{tag} T1.1 attempt={task.get('attempt')!r}，期望 1",
    )
    _assert(
        len(attempts) == 1,
        f"#31 场景{tag} T1.1 attempts 长度 {len(attempts)}，期望 1",
    )
    _assert(
        outcomes == ["MERGE_CONFLICT"],
        f"#31 场景{tag} T1.1 attempts outcomes={outcomes!r}，期望 ['MERGE_CONFLICT']",
    )
    _assert(
        result.manifest.get("sealed_at") is None,
        f"#31 场景{tag} manifest.sealed_at 应为 None：{result.manifest!r}",
    )
    names = _event_names(result.events)
    _assert(
        names.count("retry_scheduled") == 0,
        f"#31 场景{tag} retry_scheduled={names.count('retry_scheduled')}，期望 0",
    )
    _assert(
        names.count("quarantine_created") == 0,
        f"#31 场景{tag} quarantine_created={names.count('quarantine_created')}，期望 0",
    )
    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 0,
        f"#31 场景{tag} 不得写 changelog，实际 {len(lines)} 行：{lines!r}",
    )

    main_sha = _git_text(result.project, "rev-parse", "main")
    _assert(
        main_sha == expected_main,
        f"#31 场景{tag} main HEAD={main_sha}，期望仍为 advance {expected_main}",
    )
    status = _git_text(result.project, "status", "--porcelain")
    _assert(status == "", f"#31 场景{tag} project 工作区不干净：{status!r}")

    worktree = _preserved_worktree(result)
    _assert(
        worktree is not None and worktree.is_dir(),
        f"#31 场景{tag} 保留 worktree 不存在：{worktree}",
    )
    calls = _claude_calls(result.work)
    _assert(
        calls == 1,
        f"#31 场景{tag} fake claude 调用次数 {calls}，期望恰好 1 次",
    )


def _check_scenario_3(result: RunResult) -> None:
    advance = _work_text(result.work, "advance.txt")
    _check_merge_conflict(result, advance)
    main_app = _git_text(result.project, "show", "main:src/app.py")
    _assert(
        "main-version" in main_app and MARKER_3 not in main_app,
        f"#31 场景3 main:src/app.py 应保持 main-version，实际：{main_app!r}",
    )


def _check_scenario_4(result: RunResult) -> None:
    advance = _work_text(result.work, "advance.txt")
    _check_merge_conflict(result, advance)
    probe_count = _probe_count(result.work)
    _assert(
        probe_count >= 2,
        f"#31 场景4 probe 计数 {probe_count}，期望 >= 2（gate + rebase 后失败重跑）",
    )


def _run_scenario(
    tag: int,
    *,
    marker: str,
    action: str,
    test_body: str | None,
    check: Any,
) -> str:
    ticket_15e.REQUESTS.clear()
    ticket_15e.REVIEW_REQUESTS.clear()
    handler = ticket_15e.Handler if test_body is None else _make_handler(test_body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-31-{tag}-") as raw_tmp:
            work = Path(raw_tmp)
            script = _write_fake_claude(work, marker, action)
            _write_config(work, base_url=base_url, script=script)
            proc = _run_se(work, str(tag))
            _assert(
                proc.returncode == 0,
                f"#31 场景{tag} se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            run_id = _run_id(proc)
            _assert(
                run_id is not None,
                f"#31 场景{tag} se run 没有打印 run-id；STDOUT：{proc.stdout!r}",
            )
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#31 场景{tag} run 目录不存在：{run_dir}")
            project = run_dir / "project"
            _assert(project.is_dir(), f"#31 场景{tag} project 仓库不存在：{project}")
            result = RunResult(
                tag=tag,
                run_id=run_id,
                work=work,
                run_dir=run_dir,
                project=project,
                state=_read_json(run_dir / "state.json", "state.json"),
                events=_read_events(run_dir),
                manifest=_read_json(run_dir / "manifest.json", "manifest.json"),
            )
            check(result)
            return run_id
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    run_1 = _run_scenario(
        1,
        marker=MARKER_1,
        action=ACTION_NONE,
        test_body=None,
        check=_check_scenario_1,
    )
    run_2 = _run_scenario(
        2,
        marker=MARKER_2,
        action=ACTION_ADVANCE,
        test_body=_test_body(PROBE_COUNT_APP),
        check=_check_scenario_2,
    )
    run_3 = _run_scenario(
        3,
        marker=MARKER_3,
        action=ACTION_CONFLICT,
        test_body=None,
        check=_check_scenario_3,
    )
    run_4 = _run_scenario(
        4,
        marker=MARKER_4,
        action=ACTION_BREAK_PROBE,
        test_body=_test_body(PROBE_BREAK_CHECK),
        check=_check_scenario_4,
    )
    print(f"OK #31 runs={run_1},{run_2},{run_3},{run_4} all=merge-back")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
