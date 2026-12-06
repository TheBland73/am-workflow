"""状态契约的运行期强制（P0-3 S3）：四个错误码、三种开关、读侧观测。"""

from __future__ import annotations

import logging

import pytest

from app import state_guard
from app.engine import state_keys


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    """每个用例都从「缺省开关 + 空提示表」开始，避免全局状态串味。"""
    monkeypatch.delenv(state_guard.MODE_ENV, raising=False)
    state_guard._warned.clear()
    yield
    state_guard._warned.clear()


def test_default_mode_is_strict():
    assert state_guard.mode() == "strict"


@pytest.mark.parametrize("value", ["warn", "off", "WARN", " off "])
def test_mode_reads_env(monkeypatch, value):
    monkeypatch.setenv(state_guard.MODE_ENV, value)
    assert state_guard.mode() == value.strip().lower()


def test_unknown_mode_falls_back_to_strict(monkeypatch):
    monkeypatch.setenv(state_guard.MODE_ENV, "loose")
    assert state_guard.mode() == "strict"


def test_declared_writes_pass():
    state_guard.check(
        node_type="agent.review",
        result={"summary": "评审通过", "verdict": "pass", "issues": 0, "blocking": 0,
                "targets": [], "round": 1},
        reads=["proposal"],
        node_key="review",
    )


def test_undeclared_write_raises():
    with pytest.raises(state_keys.UndeclaredWrite) as exc:
        state_guard.check(
            node_type="agent.review",
            result={"summary": "x", "verdict": "pass", "magic": 1},
            reads=[],
            node_key="review",
        )
    assert "result:magic" in str(exc.value)


def test_undeclared_read_raises():
    with pytest.raises(state_keys.UndeclaredRead) as exc:
        state_guard.check(
            node_type="gate.human",
            result={},
            reads=["design"],
            node_key="gate",
        )
    assert "artifact:design" in str(exc.value)


def test_unrouted_branch_raises():
    with pytest.raises(state_keys.UnroutedBranch) as exc:
        state_guard.check(
            node_type="agent.review",
            result={"verdict": "maybe"},
            reads=[],
        )
    assert "maybe" in str(exc.value)


def test_exhausted_folds_to_route_name():
    state_guard.check(
        node_type="loop.until",
        result={"rounds": 4, "max_rounds": 3, "exhausted": True},
        reads=[],
    )
    with pytest.raises(state_keys.UnroutedBranch):
        state_guard.check(node_type="branch.condition", result={"route": "maybe"}, reads=[])


def test_internal_keys_are_exempt():
    state_guard.check(
        node_type="agent.task",
        result={
            "summary": "完成",
            "artifact": {"kind": "design", "version": 1},
            "artifact_kind": "design",
            "artifact_version": 1,
            "tokens": 12,
            "cost_usd": 0.01,
            "elapsed_s": 1.5,
            "task_uid": "T1",
            "steps": 3,
            "git_branch": "main",
            "git_sha": "abc",
            "workspace_digest": "d",
            "workspace_changed": True,
        },
        reads=["design"],
    )


def test_type_without_declaration_is_not_enforced():
    # core.pass 到 S3 还没有任何声明：写什么都不能报错（S5 补齐后才收紧）。
    state_guard.check(node_type="core.pass", result={"anything": 1}, reads=["design"])


def test_warn_mode_only_logs_once(monkeypatch, caplog):
    monkeypatch.setenv(state_guard.MODE_ENV, "warn")
    caplog.set_level(logging.WARNING, logger="app.engine.state_guard")
    for _ in range(2):
        state_guard.check(node_type="agent.review", result={"verdict": "pass", "magic": 1}, reads=[])
    assert len([r for r in caplog.records if "result:magic" in r.getMessage()]) == 1


def test_off_mode_skips_everything(monkeypatch):
    monkeypatch.setenv(state_guard.MODE_ENV, "off")
    state_guard.check(node_type="agent.review", result={"magic": 1}, reads=["design"])


def test_reads_window_collects_kinds():
    state_keys.begin_reads()
    state_keys.note_read("design")
    state_keys.note_read("design")
    state_keys.note_read("")
    state_keys.note_read("task")
    assert state_keys.end_reads() == ["design", "task"]


def test_note_read_without_window_is_noop():
    assert state_keys.end_reads() == []
    state_keys.note_read("design")  # 不抛错就够了
