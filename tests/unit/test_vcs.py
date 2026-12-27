"""Unit tests for the VCS port (``se.vcs``) against a real local git.

Only the package root is imported (D-080 / CLAUDE.md rule 4). Each test uses a
throwaway repository and an empty global/system git config, so host settings
such as ``init.defaultBranch`` or ``core.quotepath`` cannot mask a defect.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from se.vcs import CliGit, GitAdapter

pytestmark = pytest.mark.unit

GIT = shutil.which("git")

#: Tree object every empty commit points at (#25 acceptance).
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    assert GIT is not None, "git is required for the VCS layer tests"
    return subprocess.run(
        [GIT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _git_ok(cwd: Path, *args: str) -> str:
    proc = _git(cwd, *args)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _worktree_paths(project: Path) -> set[Path]:
    paths: set[Path] = set()
    for line in _git_ok(project, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            paths.add(Path(line.removeprefix("worktree ")).resolve())
    return paths


@pytest.fixture
def isolated_git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point git at an empty config so only the adapter's own flags matter."""
    empty = tmp_path / "gitconfig-empty"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(empty))
    return empty


@pytest.fixture
def repo(tmp_path: Path, isolated_git_config: Path) -> tuple[CliGit, Path]:
    assert GIT is not None, "git is required for the VCS layer tests"
    project = tmp_path / "project"
    git = CliGit(project)
    git.ensure_repo()
    return git, project


def test_cli_git_satisfies_the_port(repo: tuple[CliGit, Path]) -> None:
    git, _ = repo
    assert isinstance(git, GitAdapter)


def test_ensure_repo_initializes_main_with_one_non_empty_commit(
    tmp_path: Path, isolated_git_config: Path
) -> None:
    project = tmp_path / "project"
    git = CliGit(project)

    assert git.ensure_repo() == project.resolve()
    assert (project / ".git").is_dir()
    assert _git_ok(project, "symbolic-ref", "--short", "HEAD").strip() == "main"
    assert _git_ok(project, "rev-parse", "--verify", "HEAD").strip()
    assert _git_ok(project, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git_ok(project, "status", "--porcelain") == ""
    # #25: the initial tree must be non-empty and carry a README.
    assert _git_ok(project, "rev-parse", "HEAD^{tree}").strip() != EMPTY_TREE
    assert _git_ok(project, "ls-tree", "-r", "--name-only", "HEAD").splitlines() == ["README.md"]
    assert (project / "README.md").read_text(encoding="utf-8").strip()


def test_ensure_repo_is_idempotent(repo: tuple[CliGit, Path]) -> None:
    git, project = repo
    before = _git_ok(project, "rev-parse", "HEAD").strip()

    git.ensure_repo()

    assert _git_ok(project, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git_ok(project, "rev-parse", "HEAD").strip() == before


def test_ensure_repo_preserves_a_caller_supplied_readme(
    tmp_path: Path, isolated_git_config: Path
) -> None:
    """A pre-existing README is committed, not overwritten (#25)."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("# caller readme\n", encoding="utf-8")

    git = CliGit(project)
    git.ensure_repo()

    assert (project / "README.md").read_text(encoding="utf-8") == "# caller readme\n"
    assert _git_ok(project, "show", "HEAD:README.md") == "# caller readme\n"


def test_ensure_repo_leaves_an_existing_head_alone(
    tmp_path: Path, isolated_git_config: Path
) -> None:
    """A repository that already has a HEAD keeps its commit and files (#25)."""
    project = tmp_path / "project"
    project.mkdir()
    _git_ok(project, "init", "-b", "main")
    _git_ok(
        project,
        "-c",
        "user.name=legacy",
        "-c",
        "user.email=legacy@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "--no-verify",
        "-m",
        "legacy empty commit",
    )
    before = _git_ok(project, "rev-parse", "HEAD").strip()

    git = CliGit(project)
    git.ensure_repo()

    assert _git_ok(project, "rev-parse", "HEAD").strip() == before
    assert _git_ok(project, "rev-list", "--count", "HEAD").strip() == "1"
    assert not (project / "README.md").exists()
    assert _git_ok(project, "rev-parse", "HEAD^{tree}").strip() == EMPTY_TREE


def test_relative_paths_are_rejected(tmp_path: Path, isolated_git_config: Path) -> None:
    with pytest.raises(ValueError):
        CliGit("relative/project")

    git = CliGit(tmp_path / "project")
    git.ensure_repo()
    with pytest.raises(ValueError):
        git.add_worktree("relative/worktree")
    with pytest.raises(ValueError):
        git.remove_worktree("relative/worktree")
    with pytest.raises(ValueError):
        git.diff_names("relative/worktree")


def test_absolute_path_is_normalized_without_using_process_cwd(
    tmp_path: Path, isolated_git_config: Path
) -> None:
    git = CliGit(tmp_path / "nested" / ".." / "project")
    assert git.project_root == (tmp_path / "project").resolve()


def test_clean_recut_at_the_same_path_does_not_leak_the_previous_worktree(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """D-052 uses one fixed path per task; the second cut must discard the first."""
    git, _ = repo
    worktree = tmp_path / "attempt"
    assert git.add_worktree(worktree) == worktree.resolve()
    assert worktree.is_dir()
    (worktree / "leak.txt").write_text("1", encoding="utf-8")

    # Re-cut the same fixed path while it still exists and is registered.
    assert git.add_worktree(worktree) == worktree.resolve()

    assert worktree.is_dir()
    assert not (worktree / "leak.txt").exists()
    assert _git_ok(worktree, "rev-parse", "--abbrev-ref", "HEAD").strip() == "HEAD"


def test_add_worktree_discards_a_leftover_unregistered_directory(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """A leftover tree git no longer registers must not block the next attempt."""
    git, _ = repo
    leftover = tmp_path / "attempt"
    leftover.mkdir()
    (leftover / "leak.txt").write_text("1", encoding="utf-8")

    assert git.add_worktree(leftover) == leftover.resolve()

    assert leftover.is_dir()
    assert not (leftover / "leak.txt").exists()


def test_remove_worktree_prunes_the_registration(repo: tuple[CliGit, Path], tmp_path: Path) -> None:
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    assert worktree.resolve() in _worktree_paths(project)

    git.remove_worktree(worktree)

    assert not worktree.exists()
    assert worktree.resolve() not in _worktree_paths(project)


def test_diff_names_returns_repo_relative_paths_without_quoting(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    (worktree / "中文 文件.txt").write_text("x", encoding="utf-8")
    nested = worktree / "src"
    nested.mkdir()
    (nested / "app.py").write_text("print('ok')\n", encoding="utf-8")
    _git_ok(worktree, "add", "-A")

    assert set(git.diff_names(worktree)) == {"中文 文件.txt", "src/app.py"}


def test_diff_names_reports_both_sides_of_a_rename(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """A rename must not hide the deletion of an unauthorized path (D-017)."""
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    (worktree / "old.py").write_text("x", encoding="utf-8")
    _git_ok(worktree, "add", "-A")
    _git_ok(
        worktree,
        "-c",
        "user.name=agent",
        "-c",
        "user.email=agent@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-m",
        "base",
    )
    _git_ok(worktree, "mv", "old.py", "allowed.py")
    _git_ok(worktree, "add", "-A")

    # Compare against HEAD, which still has ``old.py``; default rename
    # detection would report only ``allowed.py`` and silently drop the removal.
    assert set(git.diff_names(worktree, base="HEAD")) == {"old.py", "allowed.py"}


def test_diff_names_defaults_to_the_cut_point_not_a_moving_main(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    # The detached worktree starts exactly at ``main``; a clean tree has no diff.
    assert git.diff_names(worktree) == []

    # ``main`` advances after the worktree was cut (D-020: parallel tickets
    # merge while this run is in flight). Diffing against ``main`` would now
    # report the other ticket's file as this run's change.
    (project / "merged-by-other-ticket.py").write_text("x", encoding="utf-8")
    _git_ok(project, "add", "-A")
    _git_ok(
        project,
        "-c",
        "user.name=other",
        "-c",
        "user.email=other@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-m",
        "other ticket",
    )
    assert git.diff_names(worktree) == []

    (worktree / "only-on-attempt.txt").write_text("x", encoding="utf-8")
    _git_ok(worktree, "add", "-A")
    assert git.diff_names(worktree) == ["only-on-attempt.txt"]


def test_add_worktree_recovers_from_a_stale_registration(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    # Simulate a crash / manual cleanup that deleted the directory but left
    # the registration behind: ``worktree add`` reports "is a missing but
    # already registered worktree" unless the record is pruned first.
    shutil.rmtree(worktree)
    assert not worktree.exists()

    assert git.add_worktree(worktree) == worktree.resolve()
    assert worktree.is_dir()
    assert _git_ok(worktree, "rev-parse", "--verify", "HEAD").strip()


def test_diff_names_includes_untracked_files_without_staging(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """A new file must be reported even when the caller never runs ``git add``.

    Drift checking (D-017) compares ``diff_names`` to ``allowed_files``; if an
    untracked file were invisible an agent could write outside the whitelist
    and never trip ``FAILED_DRIFT``.
    """
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    (worktree / "中文 文件.txt").write_text("x", encoding="utf-8")
    nested = worktree / "src"
    nested.mkdir()
    (nested / "app.py").write_text("print('ok')\n", encoding="utf-8")

    # Deliberately no ``git add``: the files stay untracked.
    assert set(git.diff_names(worktree)) == {"中文 文件.txt", "src/app.py"}


def test_diff_text_includes_tracked_diff_and_untracked_content(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#30: reviewers need the diff body, including untracked file contents."""
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    (worktree / "README.md").write_text("# changed readme\n", encoding="utf-8")
    nested = worktree / "src"
    nested.mkdir()
    (nested / "app.py").write_text("print('review-diff-marker')\n", encoding="utf-8")

    diff = git.diff_text(worktree)

    assert "diff --git a/README.md b/README.md" in diff
    assert "-" in diff and "+# changed readme" in diff
    assert "diff --git a/src/app.py b/src/app.py" in diff
    assert "--- /dev/null" in diff
    assert "+++ b/src/app.py" in diff
    assert "@@ -0,0 +1,1 @@" in diff
    assert "+print('review-diff-marker')" in diff


def test_diff_text_omits_binary_and_oversized_untracked_caches(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """Runtime caches must not turn a reviewer prompt into a huge binary dump."""
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    cache = worktree / "build" / "cache"
    cache.mkdir(parents=True)
    (cache / "compiled.bin").write_bytes(b"\x00\xff" * 2048)
    (cache / "large.txt").write_text("x" * (512 * 1024 + 1), encoding="utf-8")
    (worktree / "answer.dart").write_text("const answer = 42;\n", encoding="utf-8")

    diff = git.diff_text(worktree)

    assert "diff --git a/build/cache/compiled.bin b/build/cache/compiled.bin" in diff
    assert "Binary or oversized untracked file omitted (4096 bytes)." in diff
    assert "diff --git a/build/cache/large.txt b/build/cache/large.txt" in diff
    assert "Binary or oversized untracked file omitted (524289 bytes)." in diff
    assert "x" * 100 not in diff
    assert "+\x00" not in diff
    assert "+const answer = 42;" in diff


def test_diff_text_defaults_to_the_cut_point_not_a_moving_main(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    assert git.diff_text(worktree) == ""

    (project / "merged.py").write_text("other\n", encoding="utf-8")
    _git_ok(project, "add", "-A")
    _git_ok(
        project,
        "-c",
        "user.name=other",
        "-c",
        "user.email=other@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-m",
        "other ticket",
    )
    assert git.diff_text(worktree) == ""

    (worktree / "only.txt").write_text("attempt\n", encoding="utf-8")
    assert "+attempt" in git.diff_text(worktree)
    assert "other" not in git.diff_text(worktree)


def test_remove_worktree_refuses_the_project_repository(repo: tuple[CliGit, Path]) -> None:
    """Pointing ``remove_worktree`` at the project root must never delete it."""
    git, project = repo

    with pytest.raises(ValueError):
        git.remove_worktree(project)

    assert (project / ".git").is_dir()
    assert _git_ok(project, "rev-parse", "--verify", "HEAD").strip()


def test_remove_worktree_refuses_an_unregistered_directory(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, _ = repo
    stray = tmp_path / "stray"
    stray.mkdir()
    (stray / "keep.txt").write_text("x", encoding="utf-8")

    with pytest.raises(ValueError):
        git.remove_worktree(stray)

    assert (stray / "keep.txt").exists()


def test_remove_worktree_reclaims_a_locked_worktree(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    _git_ok(project, "worktree", "lock", str(worktree))

    git.remove_worktree(worktree)

    assert not worktree.exists()
    assert worktree.resolve() not in _worktree_paths(project)
    # The fixed path must be reusable after the locked worktree is gone.
    git.add_worktree(worktree)
    assert worktree.is_dir()


def test_add_worktree_recovers_from_a_locked_stale_registration(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    _git_ok(project, "worktree", "lock", str(worktree))
    shutil.rmtree(worktree)
    assert not worktree.exists()

    # ``git worktree prune`` skips locked records, so the stale lock has to be
    # cleared or every later attempt at this path fails.
    assert git.add_worktree(worktree) == worktree.resolve()
    assert worktree.is_dir()


def test_ensure_repo_ignores_host_commit_gpgsign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host ``commit.gpgsign=true`` must not break repository initialisation."""
    config = tmp_path / "gitconfig-gpgsign"
    config.write_text("[commit]\n\tgpgsign = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(config))

    project = tmp_path / "project"
    git = CliGit(project)
    git.ensure_repo()

    assert _git_ok(project, "rev-list", "--count", "HEAD").strip() == "1"


def _commit_main(project: Path, message: str) -> str:
    """Create a commit on the fixture project's ``main`` branch."""
    _git_ok(project, "add", "-A")
    _git_ok(
        project,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-m",
        message,
    )
    return _git_ok(project, "rev-parse", "HEAD").strip()


def test_commit_all_commits_untracked_files_and_returns_new_head(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#31: commit_all stages every untracked file and returns the new HEAD."""
    git, _ = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    before = git.head_commit(worktree)

    (worktree / "src").mkdir()
    (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")

    sha = git.commit_all(worktree, "feat(T1.1): attempt 1")

    assert sha == git.head_commit(worktree)
    assert sha != before
    assert _git_ok(worktree, "status", "--porcelain") == ""
    assert "print('ok')" in _git_ok(worktree, "show", "HEAD:src/app.py")
    assert _git_ok(worktree, "log", "-1", "--format=%s").strip() == "feat(T1.1): attempt 1"


def test_commit_scoped_keeps_only_selected_paths_and_untracks_legacy_caches(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """A scoped commit cannot leak caches; an older tracked cache is dropped."""
    git, project = repo
    for relative in ("build/test_cache/blob.dill", "android/.kotlin/session.bin"):
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"legacy-cache")
    git.commit_all(project, "legacy: tracked build caches")
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    (worktree / "src").mkdir()
    (worktree / "src" / "app.py").write_text("print('reviewed')\n", encoding="utf-8")
    (worktree / "build" / "new.cache").write_bytes(b"new-cache")
    (worktree / "android" / ".kotlin" / "session.bin").write_bytes(b"changed-cache")
    referenced = [
        path
        for path in git.tracked_paths(worktree)
        if path.startswith(("build/", "android/.kotlin/"))
    ]

    sha = git.commit_scoped(
        worktree,
        "feat(T1.5): scoped release",
        include=["src/app.py"],
        untrack=referenced,
    )

    assert sha == git.head_commit(worktree)
    committed = set(_git_ok(worktree, "ls-tree", "-r", "--name-only", sha).splitlines())
    assert "src/app.py" in committed
    assert not any(
        path.startswith(("build/", "android/.kotlin/")) for path in committed
    )
    assert (worktree / "build" / "test_cache" / "blob.dill").read_bytes() == b"legacy-cache"
    assert (worktree / "build" / "new.cache").read_bytes() == b"new-cache"
    # A second accept over generated leftovers is idempotent rather than an
    # empty-commit error.
    assert (
        git.commit_scoped(
            worktree,
            "feat(T1.5): duplicate accept",
            include=["src/app.py"],
            untrack=referenced,
        )
        == sha
    )


def test_base_commit_and_main_head_follow_cut_point_and_main(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#31: base_commit keeps the cut point while main_head follows the branch."""
    git, project = repo
    initial = _git_ok(project, "rev-parse", "HEAD").strip()
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)

    assert git.base_commit(worktree) == initial
    assert git.main_head() == initial

    (project / "notes.txt").write_text("advance\n", encoding="utf-8")
    advanced = _commit_main(project, "advance main")

    assert advanced != initial
    assert git.main_head() == advanced
    assert git.base_commit(worktree) == initial


def test_rebase_onto_main_replays_worktree_commit_after_main_advance(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#31: rebase_onto_main moves the branch commit on top of the new main."""
    git, project = repo
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    (worktree / "src").mkdir()
    (worktree / "src" / "app.py").write_text("print('branch')\n", encoding="utf-8")
    branch_commit = git.commit_all(worktree, "feat: branch")

    (project / "notes.txt").write_text("advance\n", encoding="utf-8")
    advanced = _commit_main(project, "advance main")

    rebased = git.rebase_onto_main(worktree)

    assert rebased == git.head_commit(worktree)
    assert rebased != branch_commit
    assert _git(project, "merge-base", "--is-ancestor", advanced, rebased).returncode == 0
    assert "print('branch')" in _git_ok(project, "show", f"{rebased}:src/app.py")


def test_merge_no_ff_creates_two_parent_merge_and_merged_changes(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#31: merge_no_ff keeps both parents; merged_changes maps real statuses."""
    git, project = repo
    (project / "old.txt").write_text("remove me\n", encoding="utf-8")
    base_main = _commit_main(project, "seed old")
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    (worktree / "old.txt").unlink()
    (worktree / "README.md").write_text("# changed\n", encoding="utf-8")
    (worktree / "src").mkdir()
    (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    head = git.commit_all(worktree, "feat: changes")

    merge_sha = git.merge_no_ff(head, "feat(T1.1): attempt 1")

    assert merge_sha == git.main_head()
    parents = _git_ok(project, "rev-list", "--parents", "-n", "1", merge_sha).split()
    assert len(parents) == 3
    assert parents[0] == merge_sha
    assert set(parents[1:]) == {base_main, head}
    assert _git_ok(project, "status", "--porcelain") == ""
    changes = {item["path"]: item["change"] for item in git.merged_changes(merge_sha)}
    assert changes == {
        "old.txt": "deleted",
        "README.md": "modified",
        "src/app.py": "created",
    }


def test_merge_no_ff_aborts_a_conflict_and_leaves_project_clean(
    repo: tuple[CliGit, Path], tmp_path: Path
) -> None:
    """#31: a merge conflict re-raises and aborts so project main stays clean."""
    git, project = repo
    base_main = _git_ok(project, "rev-parse", "HEAD").strip()
    worktree = tmp_path / "attempt"
    git.add_worktree(worktree)
    (worktree / "README.md").write_text("branch version\n", encoding="utf-8")
    head = git.commit_all(worktree, "feat: branch")

    (project / "README.md").write_text("main version\n", encoding="utf-8")
    main_commit = _commit_main(project, "main conflict")

    with pytest.raises(RuntimeError):
        git.merge_no_ff(head, "feat(T1.1): attempt 1")

    assert git.main_head() == main_commit != base_main
    assert _git_ok(project, "status", "--porcelain") == ""
