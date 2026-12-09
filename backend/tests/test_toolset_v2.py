"""工具面扩容（S15 · 03 R1）：15 个工具、R0–R3 分级与按角色过滤。

`AM_TOOLSET_V2=0` 时保持原 5 工具；开启后写/执行/交付类工具靠 `schemas()` 过滤，
不靠提示词约束（只读节点只挂 R0）。
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

import pytest

from app import storage
from app.artifacts.store import write_artifact
from app.db.base import init_db, session_scope
from app.db.models import Plan, PlanEdge, PlanNode, Run, Workflow, new_run_id
from app.engine.templates import seed_defaults
from app.toolkit.registry import LEGACY_TOOLS, TOOL_SCHEMAS_V2, Toolbox, ToolOutcome

GIT = shutil.which("git")


def _run(box: Toolbox, name: str, args: dict | None = None) -> ToolOutcome:
    return asyncio.run(box.execute(name, args or {}))


def _names(box: Toolbox) -> set[str]:
    return {schema["name"] for schema in box.schemas()}


def _make_run() -> str:
    init_db()
    seed_defaults()
    with session_scope() as session:
        workflow = session.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running", idea_text="演示")
        session.add(run)
        session.flush()
        run_id = run.id
    storage.run_dir(run_id).mkdir(parents=True, exist_ok=True)
    return run_id


def test_legacy_toolset_is_unchanged(tmp_path) -> None:
    box = Toolbox(tmp_path, v2=False)
    assert _names(box) == set(LEGACY_TOOLS)
    assert _names(Toolbox(tmp_path, v2=False, allow_shell=False)) == LEGACY_TOOLS - {"run_command"}


def test_v2_exposes_fifteen_tools(tmp_path) -> None:
    box = Toolbox(tmp_path, v2=True, allow_git_commit=True)
    assert len(TOOL_SCHEMAS_V2) == 15
    assert _names(box) == {schema["name"] for schema in TOOL_SCHEMAS_V2}


def test_v2_filters_by_permission_level(tmp_path) -> None:
    readonly = Toolbox(tmp_path, v2=True, writable=False, allow_shell=False, allow_finish=False)
    assert _names(readonly) == {
        "read_file", "list_files", "search_text", "git_status", "git_diff",
        "read_artifact", "plan_read",
    }
    assert "git_commit" not in _names(Toolbox(tmp_path, v2=True))


def test_v2_disabled_rejects_new_tools(tmp_path) -> None:
    outcome = _run(Toolbox(tmp_path, v2=False), "apply_patch",
                   {"path": "a.txt", "old": "a", "new": "b"})
    assert outcome.code == "E_TOOL_UNKNOWN"


def test_permission_denials_return_codes(tmp_path) -> None:
    writable = _run(Toolbox(tmp_path, v2=True, writable=False), "write_file",
                    {"path": "a.txt", "content": "x"})
    shell = _run(Toolbox(tmp_path, v2=True, allow_shell=False), "run_command",
                 {"command": "echo hi"})
    commit = _run(Toolbox(tmp_path, v2=True), "git_commit", {"message": "x"})
    assert writable.code == "E_READONLY_NODE"
    assert shell.code == "E_TOOL_PERM"
    assert commit.code == "E_GATE_REQUIRED"


def test_read_write_patch_move_delete(tmp_path) -> None:
    box = Toolbox(tmp_path, v2=True)
    assert _run(box, "write_file", {"path": "pkg/a.py", "content": "one\ntwo\nthree\n"}).is_error is False

    read = _run(box, "read_file", {"path": "pkg/a.py", "start": 2, "limit": 1})
    assert read.output.strip() == "two"

    patched = _run(box, "apply_patch",
                   {"path": "pkg/a.py", "old": "two", "new": "TWO"})
    assert patched.is_error is False
    assert "TWO" in (tmp_path / "pkg" / "a.py").read_text(encoding="utf-8")

    no_match = _run(box, "apply_patch", {"path": "pkg/a.py", "old": "absent", "new": "x"})
    assert no_match.code == "E_PATCH_NO_MATCH"

    moved = _run(box, "move_file", {"src": "pkg/a.py", "dst": "pkg/b.py"})
    assert moved.is_error is False
    assert (tmp_path / "pkg" / "b.py").exists()

    deleted = _run(box, "delete_file", {"path": "pkg/b.py"})
    assert deleted.is_error is False
    assert not (tmp_path / "pkg" / "b.py").exists()


def test_list_depth_and_search(tmp_path) -> None:
    (tmp_path / "top.py").write_text("needle at root\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mid.py").write_text("needle in pkg\n", encoding="utf-8")
    (tmp_path / "pkg" / "deep").mkdir()
    (tmp_path / "pkg" / "deep" / "leaf.py").write_text("leaf\n", encoding="utf-8")

    box = Toolbox(tmp_path, v2=True)
    shallow = _run(box, "list_files", {"depth": 2})
    assert "top.py" in shallow.output
    assert "pkg/mid.py" in shallow.output
    assert "pkg/deep/leaf.py" not in shallow.output

    hits = _run(box, "search_text", {"pattern": r"needle\s+\w+"})
    assert "top.py:1" in hits.output
    assert "pkg/mid.py:1" in hits.output

    bad_regex = _run(box, "search_text", {"pattern": "("})
    assert bad_regex.code == "E_BAD_REGEX"


@pytest.mark.skipif(GIT is None, reason="需要 git")
def test_git_status_diff_and_commit(tmp_path) -> None:
    subprocess.run([GIT, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([GIT, "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run([GIT, "config", "user.name", "T"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run([GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([GIT, "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    box = Toolbox(tmp_path, v2=True, allow_git_commit=True)
    (tmp_path / "a.txt").write_text("v2\n", encoding="utf-8")

    status = _run(box, "git_status")
    assert "a.txt" in status.output
    diff = _run(box, "git_diff")
    assert "-v1" in diff.output and "+v2" in diff.output

    committed = _run(box, "git_commit", {"message": "update a"})
    assert committed.is_error is False
    log = subprocess.run([GIT, "log", "--oneline"], cwd=tmp_path, capture_output=True,
                         text=True, check=True).stdout
    assert "update a" in log


def test_git_tools_without_repo(tmp_path) -> None:
    outcome = _run(Toolbox(tmp_path, v2=True), "git_status")
    assert outcome.code == "E_NO_GIT"


def test_read_artifact_and_plan_read(tmp_path) -> None:
    run_id = _make_run()
    write_artifact(run_id, "task", "# 任务清单\n\n- 一条任务\n", created_by="test")
    with session_scope() as session:
        plan = Plan(id=new_run_id(), run_id=run_id, product_name="演示产品", status="ready")
        session.add(plan)
        session.flush()
        session.add(PlanNode(plan_id=plan.id, node_uid="n1", name="需求", type_key="agent.task"))
        session.add(PlanEdge(plan_id=plan.id, from_node="n1", to_node="n1", kind="flow"))
        plan_id = plan.id

    box = Toolbox(tmp_path, v2=True, run_id=run_id)
    artifact = _run(box, "read_artifact", {"kind": "task"})
    assert "任务清单" in artifact.output

    plan_out = _run(box, "plan_read")
    payload = json.loads(plan_out.output)
    assert payload["plan_id"] == plan_id
    assert payload["product_name"] == "演示产品"
    assert payload["nodes"][0]["node_uid"] == "n1"


def test_read_artifact_errors(tmp_path) -> None:
    assert _run(Toolbox(tmp_path, v2=True), "read_artifact",
                {"kind": "task"}).code == "E_ARTIFACT_MISSING"
    run_id = _make_run()
    assert _run(Toolbox(tmp_path, v2=True, run_id=run_id), "read_artifact",
                {"kind": "task"}).code == "E_ARTIFACT_MISSING"
    assert _run(Toolbox(tmp_path, v2=True, run_id=run_id), "read_artifact",
                {"kind": "unknown"}).code == "E_BAD_ARGS"


def test_run_tests_rejects_injected_targets(tmp_path) -> None:
    box = Toolbox(tmp_path, v2=True)
    for target in ("../x.py", "a; rm -rf /", "tests/../../x.py"):
        outcome = _run(box, "run_tests", {"target": target})
        assert outcome.code == "E_BAD_ARGS", target


def test_run_tests_builds_fixed_pytest_command(tmp_path, monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_run(self, args, **kwargs):
        calls.append(kwargs)
        return ToolOutcome("ok")

    monkeypatch.setattr(Toolbox, "_run", fake_run)
    outcome = _run(Toolbox(tmp_path, v2=True), "run_tests", {"target": "test_x.py"})
    assert outcome.output == "ok"
    assert calls[0]["command"].endswith("-m pytest -q test_x.py")
    assert calls[0]["default_timeout"] == 300
