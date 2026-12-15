"""Unit: quarantine / circuit breaker (B1 / B2 / B8 / B11 / D-056).

Tests import only package-root public entries. The real ``CliGit`` is exercised
against a temporary repository for the registration and read-only promises;
``Orchestrator`` is driven with a filesystem-only port to prove the attempt loop
reaches the VCS port instead of copying a worktree itself.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor
from se.vcs import CliGit

pytestmark = pytest.mark.unit

GIT = shutil.which("git")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _config(tmp_path: Path) -> Any:
    return load_config(tmp_path / "missing.toml")


class _LeakExecutor:
    """Fail every attempt after writing the attempt number to ``leak.txt``."""

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        if (worktree / "leak.txt").exists():
            return {"returncode": 99, "result": None}
        (worktree / "leak.txt").write_text(str(ticket["attempt_no"]), encoding="utf-8")
        return {"returncode": 1, "result": None}


class _FakeGit:
    """Filesystem-only worktree port that records the quarantine call (B11)."""

    def __init__(self) -> None:
        self.cuts: list[Path] = []
        self.removals: list[Path] = []
        self.quarantines: list[tuple[Path, Path, str]] = []

    def ensure_repo(self) -> None:
        pass

    def add_worktree(self, path: str | Path) -> Path:
        worktree = Path(path)
        self.cuts.append(worktree)
        if worktree.exists():
            shutil.rmtree(worktree)
        worktree.mkdir(parents=True)
        return worktree

    def remove_worktree(self, path: str | Path) -> None:
        self.removals.append(Path(path))
        shutil.rmtree(path, ignore_errors=True)

    def quarantine_worktree(
        self, worktree: str | Path, quarantine_root: str | Path, task_id: str
    ) -> Path:
        source = Path(worktree)
        destination = Path(quarantine_root) / task_id
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.quarantines.append((source, Path(quarantine_root), task_id))
        shutil.move(str(source), str(destination))
        return destination

    def diff_names(self, worktree: str | Path) -> list[str]:
        del worktree
        return []


class _FailingQuarantineGit(_FakeGit):
    """The VCS port cannot isolate the exhausted worktree."""

    def quarantine_worktree(
        self, worktree: str | Path, quarantine_root: str | Path, task_id: str
    ) -> Path:
        del worktree, quarantine_root, task_id
        raise OSError("disk went away")


def _orchestrator(tmp_path: Path, git: Any) -> Orchestrator:
    return Orchestrator(
        tmp_path / "runs",
        config=_config(tmp_path),
        executor=_LeakExecutor(),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
        git=git,
    )


def _git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    assert GIT is not None
    return subprocess.run(
        [GIT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _make_junction(link: Path, target: Path) -> bool:
    """Create a Windows junction or a POSIX directory symlink (B2 fixture)."""
    if os.name == "nt":
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        return created.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        return False
    return True


def _restore_write(root: Path) -> None:
    """Undo the quarantine read-only pass so pytest can clean the temp tree."""
    if not root.exists():
        return
    for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            try:
                os.chmod(Path(dirpath) / name, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        try:
            # POSIX needs the search bit on directories to keep them walkable;
            # 0o600 alone would make the cleanup (and rmtree) fail with EACCES.
            os.chmod(dirpath, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass


def test_unsafe_task_ids_never_escape_the_quarantine_root(tmp_path: Path) -> None:
    """B1: ``..`` / separators / absolute ids are rejected before any path join."""
    run_dir = tmp_path / "run"
    quarantine = run_dir / "quarantine"
    quarantine.mkdir(parents=True)
    keep = run_dir / "keep.txt"
    keep.write_text("must survive", encoding="utf-8")
    git = CliGit(tmp_path / "project")

    for task_id in (
        "..",
        ".",
        "../keep.txt",
        "a/b",
        "a\\b",
        str(tmp_path / "abs"),
        "1bad",
        # B8: Windows resolves these before the move starts, so the move would
        # rename the tree and only then fail while writing ``.git``.
        "CON",
        "con",
        "NUL",
        "COM1",
        "LPT9",
        "CON.txt",
        "T1.",
        "T1.1.",
    ):
        with pytest.raises(ValueError):
            git.quarantine_worktree(tmp_path / "attempt", quarantine, task_id)
        assert keep.is_file(), task_id
        assert not (tmp_path / "abs").exists(), task_id


def test_quarantine_root_that_is_a_link_is_rejected(tmp_path: Path) -> None:
    """B1 / B2: a junction planted at ``quarantine/`` must not redirect the move.

    A failed agent can replace the empty ``quarantine/`` with a junction to an
    external directory. ``Path.resolve`` would follow it and freeze/move the
    attempt outside the run directory; the port must reject the root as a link
    before any filesystem operation follows it.
    """
    project = tmp_path / "project"
    git = CliGit(project)
    git.ensure_repo()
    worktree = project / "worktree"
    git.add_worktree(worktree)
    (worktree / "leak.txt").write_text("3", encoding="utf-8")

    external = tmp_path / "external"
    external.mkdir()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    root = run_dir / "quarantine"
    if not _make_junction(root, external):
        pytest.skip("cannot create a junction / directory symlink in this environment")
    try:
        with pytest.raises(ValueError):
            git.quarantine_worktree(worktree, root, "T1.1")
        assert worktree.is_dir(), "the attempt must not be moved through the link"
        assert (worktree / "leak.txt").read_text(encoding="utf-8") == "3"
        assert not list(external.iterdir()), "nothing may be written outside the run directory"
    finally:
        if root.is_symlink():
            root.unlink()
        else:
            os.rmdir(root)
        try:
            git.remove_worktree(worktree)
        except Exception:
            pass


@pytest.mark.skipif(GIT is None, reason="git is required")
def test_quarantine_moves_registered_worktree_readonly_without_following_links(
    tmp_path: Path,
) -> None:
    """B2 / B8 / D-056: move (not copy), keep registration, freeze only the tree."""
    project = tmp_path / "project"
    git = CliGit(project)
    git.ensure_repo()
    worktree = project / "worktree"
    git.add_worktree(worktree)
    leak = worktree / "leak.txt"
    leak.write_text("3", encoding="utf-8")

    external = tmp_path / "external"
    external.mkdir()
    secret = external / "secret.txt"
    secret.write_text("outside", encoding="utf-8")
    secret_mode = stat.S_IMODE(secret.stat().st_mode)
    if not _make_junction(worktree / "linked", external):
        pytest.skip("cannot create a junction / directory symlink in this environment")

    quarantine = tmp_path / "run" / "quarantine"
    destination = git.quarantine_worktree(worktree, quarantine, "T1.1")
    try:
        assert destination == quarantine / "T1.1"
        assert not worktree.exists(), "git worktree move must not leave the source behind"
        assert (destination / "leak.txt").read_text(encoding="utf-8").strip() == "3"
        mode = stat.S_IMODE((destination / "leak.txt").stat().st_mode)
        assert mode & 0o222 == 0, oct(mode)
        # B2: the junction target was never frozen by the read-only walk.
        assert stat.S_IMODE(secret.stat().st_mode) == secret_mode, oct(
            stat.S_IMODE(secret.stat().st_mode)
        )
        assert secret.read_text(encoding="utf-8") == "outside"

        # B8 / D-056: the quarantine is still a registered worktree.
        inside = _git("rev-parse", "--is-inside-work-tree", cwd=destination)
        assert inside.returncode == 0, inside.stderr
        assert inside.stdout.strip() == "true", inside.stdout
        listed = _git("worktree", "list", "--porcelain", cwd=project)
        assert listed.returncode == 0, listed.stderr
        wanted = str(destination.resolve()).replace("\\", "/").lower()
        assert wanted in listed.stdout.replace("\\", "/").lower(), listed.stdout
    finally:
        _restore_write(destination)
        try:
            git.remove_worktree(destination)
        except Exception:
            pass


@pytest.mark.skipif(GIT is None, reason="git is required")
def test_quarantine_clears_a_stale_registration_in_its_own_slot(tmp_path: Path) -> None:
    """D-056 / B8: crash residue in ``quarantine/<task-id>`` must not lose the retry.

    A previous isolation (or a crash between move and prune) can leave the
    destination registered. ``git worktree move`` then refuses "missing but
    already registered"; the stale record has to be cleared *before* the move so
    retry recovery isolates the new evidence instead of deleting the old one.
    """
    project = tmp_path / "project"
    git = CliGit(project)
    git.ensure_repo()
    source = project / "worktree"
    git.add_worktree(source)
    (source / "leak.txt").write_text("3", encoding="utf-8")

    quarantine = tmp_path / "run" / "quarantine"
    stale = quarantine / "T1.1"
    quarantine.mkdir(parents=True, exist_ok=True)
    git.add_worktree(stale)
    (stale / "old.txt").write_text("previous evidence", encoding="utf-8")

    destination = git.quarantine_worktree(source, quarantine, "T1.1")
    try:
        assert destination == stale
        assert not (destination / "old.txt").exists()
        assert (destination / "leak.txt").read_text(encoding="utf-8").strip() == "3"
        inside = _git("rev-parse", "--is-inside-work-tree", cwd=destination)
        assert inside.returncode == 0 and inside.stdout.strip() == "true", inside.stderr
        listed = _git("worktree", "list", "--porcelain", cwd=project)
        assert listed.returncode == 0, listed.stderr
        wanted = str(destination.resolve()).replace("\\", "/").lower()
        assert wanted in listed.stdout.replace("\\", "/").lower(), listed.stdout
    finally:
        _restore_write(destination)
        try:
            git.remove_worktree(destination)
        except Exception:
            pass


def test_exhausted_task_is_quarantined_once_and_run_stays_unsealed(tmp_path: Path) -> None:
    """D-053 / D-056 / B11: the loop calls the port once and leaves needs_human."""
    git = _FakeGit()
    orchestrator = _orchestrator(tmp_path, git)

    run_dir = orchestrator.run_to_completion("quarantine")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["attempt"] == 3
    assert len(task["attempts"]) == 3
    assert task["status"] == "NEEDS_HUMAN"
    assert state["status"] == "needs_human"
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None

    expected = "quarantine/T1.1"
    assert task["quarantine"] == expected
    assert task["attempts"][-1]["quarantine"] == expected
    assert state["quarantine"] == [{"task_id": "T1.1", "path": expected}]
    assert (run_dir / "quarantine" / "T1.1" / "leak.txt").read_text(encoding="utf-8").strip() == "3"
    # spec-orchestrator §4.1 / §4.5 / D-056: the execution ticket that owns the
    # isolated worktree is what a human adjudicates, so its status is
    # NEEDS_HUMAN and its path is the quarantine, not the now-empty dispatch path.
    tickets = [item for item in state["tickets"] if item["task_id"] == "T1.1"]
    assert [ticket["status"] for ticket in tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"], tickets
    assert tickets[-1]["id"] == "T1.1-a3-N_fix", tickets
    assert tickets[-1]["worktree"] == str(run_dir / "quarantine" / "T1.1"), tickets[-1]

    # B11: all three cuts were fresh; only the last one reached the VCS port.
    assert [path.name for path in git.cuts] == [
        "T1.1-a1-N_code",
        "T1.1-a2-N_fix",
        "T1.1-a3-N_fix",
    ], git.cuts
    assert git.removals == git.cuts[:2], git.removals
    assert git.quarantines == [(git.cuts[2], run_dir / "quarantine", "T1.1")], git.quarantines


def test_quarantine_failure_keeps_the_run_unsealed(tmp_path: Path) -> None:
    """Fail-closed: an isolation error must not bubble into ``_fail`` and seal."""
    orchestrator = _orchestrator(tmp_path, _FailingQuarantineGit())

    run_dir = orchestrator.run_to_completion("quarantine failure")

    state = _read_json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN"
    assert task["attempt"] == 3
    assert state["status"] == "needs_human"
    assert _read_json(run_dir / "manifest.json")["sealed_at"] is None
    # Isolation failure is an I/O error, not a configuration error (G-58), so
    # it must not masquerade as a ``config_error`` (spec-ui §1.2 event 16 only
    # allows ``startup`` / ``dispatch``). §4.1 defines ``error?`` on tickets,
    # not on tasks, so the record lives on the owning ticket.
    assert "error" not in task, task
    tickets = [item for item in state["tickets"] if item["task_id"] == "T1.1"]
    assert tickets[-1]["status"] == "NEEDS_HUMAN", tickets[-1]
    assert "quarantine failed" in str(tickets[-1].get("error")), tickets[-1]
    assert not [event for event in _events(run_dir) if event.get("code") == "quarantine_failed"]
