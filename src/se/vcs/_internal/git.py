"""Git CLI adapter (D-076): worktree / diff primitives for the VCS port.

Every git operation goes through the local ``git`` CLI as a subprocess; no git
library is imported (D-076). Worktree paths are caller supplied and must be
absolute: resolving a relative path against the process cwd would silently
bind the adapter to wherever the orchestrator happened to be started (B3).
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

__all__ = ["CliGit", "GitAdapter", "GitCommandError"]

#: The branch a run's project repository starts on and re-cuts from (D-016).
BASE_BRANCH = "main"

#: A quarantine directory is ``quarantine/<task-id>`` (spec-infra §2). The id
#: becomes one path component, so it must start with a letter and never carry a
#: separator or ``..`` (B1 / spec-doc-contracts §3).
QUARANTINE_TASK_ID = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")

#: Windows reserves these device names in every directory. Naming a worktree
#: ``CON`` lets ``git worktree move`` rename the tree and only then fail while
#: writing the destination ``.git``, leaving a half-moved registration (B8).
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }
)

#: Identity injected into the initial commit. The commit must not depend on the
#: developer's global/system git config (verify points those at an empty file),
#: so the identity travels on the command line.
_COMMIT_NAME = "se"
_COMMIT_EMAIL = "se@example.invalid"
_INITIAL_COMMIT_MESSAGE = "chore: initialize project repository"

#: The initial commit must have a non-empty tree (#25). Without a file, every
#: ticket worktree cut from ``main`` starts empty and a coding agent has nothing
#: to read. The README is only written when the caller has not supplied one.
_README_NAME = "README.md"
_README_TEXT = "# Subject project\n\nThis repository is the subject project for one `se` run.\n"

#: Reviewer diffs must stay textual.  Untracked compiler/plugin caches can be
#: hundreds of megabytes of binary data; decoding them with ``errors='replace'``
#: inflated a 0.5 MB Flutter cache to a 68 MB prompt and made the provider reject
#: the review with HTTP 413.  Omit binary and oversized untracked artefacts while
#: keeping their paths visible in the review context.
_MAX_UNTRACKED_TEXT_BYTES = 512 * 1024
_BINARY_PROBE_BYTES = 8192


class GitCommandError(RuntimeError):
    """A git invocation exited non-zero while the caller required success."""

    def __init__(self, argv: list[str], returncode: int, stdout: str, stderr: str) -> None:
        self.argv = argv
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        detail = (stderr or stdout).strip()
        super().__init__(f"git exited {returncode}: {' '.join(argv)}: {detail}")


@runtime_checkable
class GitAdapter(Protocol):
    """VCS port (D-012): project repository, worktrees and name-only diffs."""

    def ensure_repo(self) -> Path: ...

    def add_worktree(self, path: str | Path) -> Path: ...

    def remove_worktree(self, path: str | Path) -> None: ...

    def quarantine_worktree(
        self, worktree: str | Path, quarantine_root: str | Path, task_id: str
    ) -> Path: ...

    def diff_names(self, worktree: str | Path, base: str | None = None) -> list[str]: ...

    def diff_text(self, worktree: str | Path, base: str | None = None) -> str: ...

    def head_commit(self, worktree: str | Path) -> str: ...

    def has_pending_changes(self, worktree: str | Path) -> bool: ...

    def commit_all(self, worktree: str | Path, message: str) -> str: ...

    def changed_paths(self, worktree: str | Path) -> list[str]: ...

    def tracked_paths(self, worktree: str | Path) -> list[str]: ...

    def commit_scoped(
        self,
        worktree: str | Path,
        message: str,
        *,
        include: Sequence[str],
        untrack: Sequence[str] = (),
    ) -> str: ...

    def base_commit(self, worktree: str | Path) -> str: ...

    def main_head(self) -> str: ...

    def rebase_onto_main(self, worktree: str | Path) -> str: ...

    def merge_no_ff(self, commit: str, message: str) -> str: ...

    def merged_changes(self, merge_commit: str) -> list[dict[str, str]]: ...


def _absolute_path(value: str | Path, *, what: str, resolve: bool = True) -> Path:
    """Return ``value`` as an absolute path; reject anything cwd-relative (B3).

    ``resolve=False`` keeps the lexical path (dot segments normalised, links
    *not* followed). Quarantine callers use it to inspect the path they were
    given: ``Path.resolve`` would silently turn a junction into its target and
    make the link check below always false (B1 / B2).
    """
    path = Path(value)
    if not path.is_absolute():
        raise ValueError(f"{what} must be an absolute path, got {value!r}")
    if not resolve:
        return Path(os.path.abspath(path))
    # ``resolve`` is only safe here because the input is already absolute: it
    # can no longer fall back to the process cwd.
    return path.resolve()


def _validate_quarantine_task_id(task_id: object) -> str:
    """Return *task_id* if it is safe as a quarantine path component (B1 / B8).

    Besides the spec character set, reject Windows reserved device names and
    trailing dots. Windows interprets ``CON.txt`` as the ``CON`` device and
    strips a trailing dot before the move starts, so such an id makes
    ``git worktree move`` rename the tree and only then fail while writing
    ``.git`` — a half-moved, unregistered worktree. The rejection is applied on
    every platform so the rule (and its tests) are deterministic.
    """
    if not isinstance(task_id, str) or QUARANTINE_TASK_ID.fullmatch(task_id) is None:
        raise ValueError(f"不安全的隔离区 id：{task_id!r}（只允许 [A-Za-z][A-Za-z0-9._-]*）")
    if task_id.endswith("."):
        raise ValueError(f"不安全的隔离区 id：{task_id!r}（不得以点结尾）")
    if task_id.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"不安全的隔离区 id：{task_id!r}（Windows 保留设备名）")
    return task_id


def _force_rmtree(path: Path) -> None:
    """Remove a directory tree even when files were made read-only."""

    def _on_error(_func: Callable[..., Any], failed: str, _exc: BaseException) -> None:
        failed_path = Path(failed)
        parent = failed_path.parent
        if parent.exists() and not parent.is_symlink():
            os.chmod(parent, stat.S_IRWXU)
        if failed_path.is_symlink():
            os.unlink(failed_path)
            return
        os.chmod(failed_path, stat.S_IRWXU)
        if failed_path.is_dir():
            os.rmdir(failed_path)
        else:
            os.unlink(failed_path)

    # ``onexc`` is the Python 3.12+ replacement for the deprecated ``onerror``.
    shutil.rmtree(path, onexc=_on_error)


def _is_link_like(path: Path) -> bool:
    """Return True for a POSIX symlink *or* a Windows junction (B2).

    ``Path.is_symlink`` is false for a junction, and ``os.walk`` follows one
    even with ``followlinks=False`` because Windows exposes it as a directory.
    The reparse-point file attribute is the portable junction signal.
    """
    try:
        if path.is_symlink():
            return True
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _clear_write_bits(path: Path) -> None:
    """Clear only the write bits of *path*, preserving execute/search (D-056).

    Forcing ``stat.S_IREAD`` would strip the execute bit from files and the
    search bit from directories. On POSIX a directory without ``+x`` cannot be
    traversed, so the quarantine itself would become unreadable and
    ``git -C <quarantine> rev-parse`` would fail; a ``100755`` script would
    also show up as a mode change in ``git status``/``git diff``. Windows only
    honours the write bit, so the same call still clears the read-only
    attribute there.
    """
    mode = stat.S_IMODE(os.stat(path, follow_symlinks=False).st_mode)
    os.chmod(path, mode & ~0o222)


def _make_tree_read_only(root: Path) -> None:
    """Clear every write bit under *root* without following links (B2 / D-056).

    The walk is top-down and prunes link-like entries from ``dirnames`` before
    ``os.walk`` descends, so a junction planted inside the failed worktree can
    never turn a task-owned file into a read-only external target. Directories
    are changed deepest-first, after their contents.
    """
    directories: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        directories.append(current)
        dirnames[:] = [name for name in dirnames if not _is_link_like(current / name)]
        for name in filenames:
            path = current / name
            if _is_link_like(path):
                continue
            _clear_write_bits(path)
    for directory in sorted(directories, key=lambda item: len(item.parts), reverse=True):
        _clear_write_bits(directory)


class CliGit:
    """``GitAdapter`` implemented with one ``git`` subprocess per operation."""

    def __init__(self, project_root: str | Path, *, git_bin: str = "git") -> None:
        self._project = _absolute_path(project_root, what="project root")
        self._git = git_bin
        #: Commit each worktree was cut from, keyed by resolved path. ``main``
        #: advances while a run is in flight (D-020), so a diff taken against
        #: it would attribute other tickets' merged files to this run.
        self._cut_points: dict[Path, str] = {}

    @property
    def project_root(self) -> Path:
        return self._project

    def _run(
        self,
        *args: str,
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        argv = [self._git, *args]
        proc = subprocess.run(
            argv,
            cwd=self._project if cwd is None else cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if check and proc.returncode != 0:
            raise GitCommandError(argv, proc.returncode, proc.stdout, proc.stderr)
        return proc

    def ensure_repo(self) -> Path:
        """Initialise the project repository on ``main`` with a non-empty commit.

        The initial commit carries ``README.md`` (#25): a commit with the empty
        tree gives every ticket worktree cut from ``main`` nothing to read. A
        README the caller already provided is committed verbatim, never
        overwritten.

        Idempotent: an existing repository (or an existing ``HEAD``) is left
        alone. ``main`` is named at ``git init`` time, so the first commit does
        not depend on the host's ``init.defaultBranch`` (D-016).
        """
        self._project.mkdir(parents=True, exist_ok=True)
        if not (self._project / ".git").exists():
            self._run("init", "-b", BASE_BRANCH)
        head = self._run("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        if head.returncode != 0:
            readme = self._project / _README_NAME
            if not readme.exists():
                readme.write_text(_README_TEXT, encoding="utf-8")
            self._run("add", "--", _README_NAME)
            # ``commit.gpgsign=false`` overrides a host setting that would make
            # the commit fail without a signing key; ``--no-verify`` bypasses
            # commit hooks pulled in from the host's template dir.
            self._run(
                "-c",
                f"user.name={_COMMIT_NAME}",
                "-c",
                f"user.email={_COMMIT_EMAIL}",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--no-verify",
                "-m",
                _INITIAL_COMMIT_MESSAGE,
            )
        return self._project

    def _worktree_records(self) -> list[tuple[Path, bool]]:
        """Return ``(path, locked)`` for every registered worktree.

        The first record is the project's main working tree; the rest are the
        linked worktrees this adapter creates.
        """
        proc = self._run("worktree", "list", "--porcelain", check=False)
        if proc.returncode != 0:
            return []
        records: list[tuple[Path, bool]] = []
        current: Path | None = None
        locked = False
        for line in proc.stdout.splitlines():
            if line.startswith("worktree "):
                if current is not None:
                    records.append((current, locked))
                current = Path(line.removeprefix("worktree ")).resolve()
                locked = False
            elif line.startswith("locked"):
                locked = True
        if current is not None:
            records.append((current, locked))
        return records

    def _worktree_registration(self, target: Path) -> tuple[bool, bool] | None:
        """Return ``(is_linked, is_locked)``, or ``None`` when unregistered.

        ``is_linked`` is false for the project's main working tree, which this
        adapter must never delete even when the caller points it here.
        """
        for index, (recorded, locked) in enumerate(self._worktree_records()):
            if recorded == target:
                return index != 0, locked
        return None

    def _clear_registration(self, target: Path) -> None:
        """Drop ``target``'s registration, unlocking a stale lock first.

        ``git worktree prune`` skips locked records, so a lock left behind by a
        crashed attempt would otherwise strand the fixed path forever.
        """
        registration = self._worktree_registration(target)
        if registration is not None and registration[1]:
            self._run("worktree", "unlock", str(target), check=False)
        self._run("worktree", "prune", check=False)

    def add_worktree(self, path: str | Path) -> Path:
        """Cut a fresh detached worktree from ``main`` (D-052).

        A leftover path (a failed attempt) is removed first, so the new attempt
        never sees the previous attempt's working tree. ``--detach`` is required
        because the project's own working tree already has ``main`` checked out.

        A stale registration whose directory vanished (crash, manual cleanup,
        or a silently failed ``worktree remove``) would otherwise make every
        later attempt fail with "is a missing but already registered worktree"
        at this ticket's fixed path, so registrations are pruned first.
        """
        target = _absolute_path(path, what="worktree path")
        if target == self._project:
            raise ValueError("worktree path must not be the project repository")
        if target.exists() and self._worktree_registration(target) is None:
            # A leftover directory git no longer tracks. It is not a worktree,
            # so ``remove_worktree`` would (rightly) refuse; the caller asked
            # for this exact path, so discard the tree outright.
            _force_rmtree(target)
        else:
            self.remove_worktree(target)
        self._run("worktree", "prune")
        self._run("worktree", "add", "--detach", str(target), BASE_BRANCH)
        # Record the cut commit now: ``main`` may advance before diff_names is
        # called (D-020), and diffing against it would misattribute changes.
        cut = self._run("rev-parse", "HEAD", cwd=target).stdout.strip()
        self._cut_points[target] = cut
        return target

    def remove_worktree(self, path: str | Path) -> None:
        """Delete a worktree (including untracked files) and prune its record.

        Only a worktree git actually registers under ``target`` is deleted. A
        ``git worktree remove`` failure on anything else (the project's own
        repository, a caller-supplied directory that is not a worktree) raises
        ``ValueError`` instead of falling back to ``rmtree``: an unconditional
        remove would wipe ``.git`` when the caller passes the project root, and
        would leave a locked registration behind when git refused to remove a
        locked worktree.
        """
        target = _absolute_path(path, what="worktree path")
        if target == self._project:
            raise ValueError("refusing to remove the project repository itself")
        if target.exists():
            registration = self._worktree_registration(target)
            # ``--force`` is what lets a failed attempt that left untracked
            # files (the leak in D-052 verification) be discarded.
            removal = self._run("worktree", "remove", "--force", str(target), check=False)
            if removal.returncode != 0 and registration is not None:
                # A second ``--force`` is the documented way to remove a locked
                # worktree (git-worktree(1)); never delete the tree while the
                # registration is still there and locked.
                if registration[1]:
                    self._run("worktree", "unlock", str(target), check=False)
                removal = self._run(
                    "worktree", "remove", "--force", "--force", str(target), check=False
                )
                if removal.returncode != 0 and registration[0]:
                    # Registered linked worktree that git still refuses to
                    # remove: discard its tree, then prune the record below.
                    _force_rmtree(target)
            if removal.returncode != 0 and (registration is None or not registration[0]):
                detail = (removal.stderr or removal.stdout).strip()
                raise ValueError(f"{target} is not a registered worktree: {detail}")
        self._clear_registration(target)
        self._cut_points.pop(target, None)

    def quarantine_worktree(
        self, worktree: str | Path, quarantine_root: str | Path, task_id: str
    ) -> Path:
        """Move the exhausted attempt's worktree to ``quarantine/<task-id>`` (D-056).

        The move goes through ``git worktree move``, never copy-then-remove: the
        registration and the worktree's ``.git`` pointer stay in sync, so
        ``git -C <quarantine> rev-parse`` and ``git worktree list`` keep working
        after isolation (B8). The tree is made read-only only after the move
        succeeded, and only inside the quarantine destination.

        ``task_id`` is validated before it is joined into a path; an id such as
        ``..`` can therefore never make the leftover cleanup remove anything
        outside ``quarantine_root`` (B1).
        """
        # Keep the paths lexical: ``_absolute_path(resolve=True)`` would follow
        # a junction planted at ``quarantine/`` and make the link check below
        # permanently false, redirecting the move and the read-only walk to an
        # external directory (B1 / B2).
        source = _absolute_path(worktree, what="worktree path", resolve=False)
        root = _absolute_path(quarantine_root, what="quarantine root", resolve=False)
        task_id = _validate_quarantine_task_id(task_id)
        destination = root / task_id
        # The id rules out separators; this keeps the containment invariant
        # explicit and survives a future regex edit.
        if destination.parent != root:
            raise ValueError(f"隔离区路径越界：{destination}")
        if _is_link_like(root) or _is_link_like(source):
            raise ValueError("quarantine root and worktree must not be links")
        registration = self._worktree_registration(source)
        if registration is None or not registration[0]:
            raise ValueError(f"{source} is not a registered linked worktree")
        root.mkdir(parents=True, exist_ok=True)
        # Re-check after creation: the directory may now exist as a link even
        # though it did not at validation time.
        if _is_link_like(root):
            raise ValueError("quarantine root must not be a link")
        if _is_link_like(destination):
            # Remove the link itself; never follow it or its target (B2).
            if destination.is_symlink():
                destination.unlink()
            else:
                os.rmdir(destination)
        elif destination.exists():
            # A leftover under this task's own quarantine slot, never elsewhere.
            _force_rmtree(destination)
        # A crash (or an earlier isolation whose move failed) can leave this
        # slot registered while its tree is gone, and the cleanup above has just
        # discarded the tree of a still-registered leftover. ``git worktree
        # move`` refuses a destination that is "missing but already registered",
        # which would abort retry / crash recovery right after the old evidence
        # was deleted. Drop the stale registration before moving (D-056).
        leftover = self._worktree_registration(destination)
        if leftover is not None:
            if leftover[1]:
                self._run("worktree", "unlock", str(destination), check=False)
            self._run("worktree", "prune", check=False)
        # Prove the destination name is usable *before* git starts the move.
        # A reserved device name (``CON``) or a trailing dot only fails once
        # git has already renamed the tree, leaving a half-moved registration
        # (B8); creating and removing the empty directory here fails earlier
        # and deterministically.
        try:
            destination.mkdir()
            destination.rmdir()
        except OSError as error:
            raise ValueError(f"隔离区目标不可用：{destination}：{error}") from error
        try:
            self._run("worktree", "move", str(source), str(destination))
        except GitCommandError:
            # The move can still fail after renaming the tree (for example a
            # filesystem error while writing ``.git``). Repair the registration
            # best-effort, then re-raise: the orchestrator records the failure
            # and leaves the run unsealed (D-056).
            self._repair_move_registration(source, destination)
            raise
        _make_tree_read_only(destination)
        cut = self._cut_points.pop(source, None)
        if cut is not None:
            self._cut_points[destination] = cut
        return destination

    def _repair_move_registration(self, source: Path, destination: Path) -> None:
        """Best effort: keep a partially moved worktree usable (B8).

        ``git worktree move`` may rename the tree and then fail while writing
        the destination's ``.git``. If the source is gone and the destination
        carries the tree but no registration, ask git to repair that path so a
        human can still ``git -C <quarantine>`` inspect it. Never raises: the
        original failure is the one the caller must see, and a failed repair
        must not mask it.
        """
        if source.exists() or not destination.exists():
            return
        registration = self._worktree_registration(destination)
        if registration is None or not registration[0]:
            self._run("worktree", "repair", str(destination), check=False)

    def _default_base(self, target: Path) -> str:
        """Return the commit a worktree was cut from, without trusting ``main``.

        A worktree cut by ``add_worktree`` is diffed against its recorded cut
        point. For a worktree this instance did not create (e.g. after a
        restart) fall back to the merge base of ``main`` and the worktree's
        ``HEAD``; ``main`` itself may have advanced since the cut (D-020).
        """
        cut = self._cut_points.get(target)
        if cut is not None:
            return cut
        merge_base = self._run("merge-base", BASE_BRANCH, "HEAD", cwd=target, check=False)
        if merge_base.returncode == 0 and merge_base.stdout.strip():
            return merge_base.stdout.strip()
        return "HEAD"

    def diff_names(self, worktree: str | Path, base: str | None = None) -> list[str]:
        """Return repository-relative names changed between ``base`` and the tree.

        Untracked files are included: ``git diff --name-only`` only reports
        tracked content, so a file an agent creates without ``git add`` would be
        invisible to the ``allowed_files`` drift check (D-017). Callers must not
        have to stage their work first.

        ``base`` defaults to the commit the worktree was cut from, never to the
        moving ``main`` branch (D-020): otherwise files merged by a parallel
        ticket would be reported as this run's changes (D-017).

        ``core.quotepath=false`` keeps non-ASCII and space-containing paths
        literal instead of octal-escaped (B5), so the result can be compared to
        ``allowed_files`` verbatim (D-017). ``--no-renames`` reports a rename as
        delete + add, so ``git mv`` cannot hide the removal of an unauthorized
        path from the drift check (D-017).
        """
        target = _absolute_path(worktree, what="worktree path")
        if base is None:
            base = self._default_base(target)
        proc = self._run(
            "-c",
            "core.quotepath=false",
            "diff",
            "--name-only",
            "--no-renames",
            base,
            cwd=target,
        )
        names = [line for line in proc.stdout.splitlines() if line]
        # ``--exclude-standard`` matches ``git status``: ignored build output
        # (``__pycache__`` etc.) is not reported as a change, but every file a
        # caller could add to the tree is.
        untracked = self._run(
            "-c",
            "core.quotepath=false",
            "ls-files",
            "--others",
            "--exclude-standard",
            cwd=target,
        )
        seen = set(names)
        for line in untracked.stdout.splitlines():
            if line and line not in seen:
                names.append(line)
                seen.add(line)
        return names

    def diff_text(self, worktree: str | Path, base: str | None = None) -> str:
        """Return the full unified diff, including the content of untracked files.

        Reviewer tickets need the actual change, not just names: untracked
        files are rendered as ``--- /dev/null`` / ``+++ b/<path>`` hunks with
        every content line prefixed by ``+``. ``base`` defaults to the cut
        point, matching :meth:`diff_names` (D-020).
        """
        target = _absolute_path(worktree, what="worktree path")
        if base is None:
            base = self._default_base(target)
        tracked = self._run(
            "-c",
            "core.quotepath=false",
            "diff",
            "--no-renames",
            base,
            cwd=target,
        ).stdout
        untracked = self._run(
            "-c",
            "core.quotepath=false",
            "ls-files",
            "--others",
            "--exclude-standard",
            cwd=target,
        ).stdout
        parts: list[str] = []
        if tracked:
            parts.append(tracked if tracked.endswith("\n") else tracked + "\n")
        for name in untracked.splitlines():
            if not name:
                continue
            try:
                path = target / name
                raw = path.read_bytes()
            except OSError:
                continue
            if (
                len(raw) > _MAX_UNTRACKED_TEXT_BYTES
                or b"\x00" in raw[:_BINARY_PROBE_BYTES]
            ):
                parts.append(
                    f"diff --git a/{name} b/{name}\n"
                    f"Binary or oversized untracked file omitted ({len(raw)} bytes).\n"
                )
                continue
            content = raw.decode("utf-8", errors="replace")
            lines = content.splitlines()
            chunk = [
                f"diff --git a/{name} b/{name}",
                "--- /dev/null",
                f"+++ b/{name}",
                f"@@ -0,0 +1,{len(lines)} @@",
                *(f"+{line}" for line in lines),
            ]
            parts.append("\n".join(chunk) + "\n")
        return "".join(parts)

    def head_commit(self, worktree: str | Path) -> str:
        """Return the worktree's ``HEAD`` commit (D-068 changelog ``commit``)."""
        target = _absolute_path(worktree, what="worktree path")
        return self._run("rev-parse", "HEAD", cwd=target).stdout.strip()

    def _identity_args(self) -> tuple[str, ...]:
        """Return ``-c`` flags that isolate a commit from host git config."""
        return (
            "-c",
            f"user.name={_COMMIT_NAME}",
            "-c",
            f"user.email={_COMMIT_EMAIL}",
            "-c",
            "commit.gpgsign=false",
        )

    def has_pending_changes(self, worktree: str | Path) -> bool:
        """Return whether *worktree* has staged, unstaged or untracked changes."""
        target = _absolute_path(worktree, what="worktree path")
        proc = self._run("-c", "core.quotepath=false", "status", "--porcelain", cwd=target)
        return bool(proc.stdout.strip())

    def commit_all(self, worktree: str | Path, message: str) -> str:
        """Stage every change (including untracked files) and commit it (#31)."""
        target = _absolute_path(worktree, what="worktree path")
        self._run("add", "-A", cwd=target)
        self._run(
            *self._identity_args(),
            "commit",
            "--no-verify",
            "-m",
            message,
            cwd=target,
        )
        return self.head_commit(target)

    def changed_paths(self, worktree: str | Path) -> list[str]:
        """Return every pending path, including individual untracked files.

        ``status --porcelain -z`` is used instead of parsing the human diff:
        paths are raw UTF-8 and may contain spaces or non-ASCII characters.
        Renames and copies carry their source path in the following NUL field;
        only the destination is needed for scoped staging.
        """
        target = _absolute_path(worktree, what="worktree path")
        proc = self._run(
            "-c",
            "core.quotepath=false",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            cwd=target,
        )
        fields = proc.stdout.split("\0")
        paths: list[str] = []
        index = 0
        while index < len(fields):
            record = fields[index]
            index += 1
            if len(record) < 4:
                continue
            status = record[:2]
            paths.append(record[3:])
            if status[0] in {"R", "C"} or status[1] in {"R", "C"}:
                index += 1
        return list(dict.fromkeys(paths))

    def tracked_paths(self, worktree: str | Path) -> list[str]:
        """Return index paths from every tracked tree in *worktree*."""
        target = _absolute_path(worktree, what="worktree path")
        proc = self._run(
            "-c", "core.quotepath=false", "ls-files", "-z", "--cached", cwd=target
        )
        return [path for path in proc.stdout.split("\0") if path]

    def commit_scoped(
        self,
        worktree: str | Path,
        message: str,
        *,
        include: Sequence[str],
        untrack: Sequence[str] = (),
    ) -> str:
        """Commit only reviewed ticket paths and drop tracked build caches.

        A coding attempt runs Flutter/Gradle/CMake in its worktree.  Those
        commands leave multi-hundred-megabyte, machine-specific caches outside
        the ticket.  ``commit_all`` staged them, which both polluted history and
        made Windows reject the merge with ``Filename too long``.  The
        orchestrator decides which paths are reviewable and which tracked
        artifacts are disposable; this method only executes that decision.

        ``:(top,literal)`` prevents a product filename from being interpreted
        as git pathspec glob or magic.  Arguments are batched to stay below the
        Windows process command-line limit on Android trees with many files.
        """
        target = _absolute_path(worktree, what="worktree path")
        selected = list(dict.fromkeys(path for path in include if path))
        disposable = list(dict.fromkeys(path for path in untrack if path))
        batch_size = 80
        for offset in range(0, len(selected), batch_size):
            pathspecs = [
                f":(top,literal){path}"
                for path in selected[offset : offset + batch_size]
            ]
            self._run("add", "-A", "--", *pathspecs, cwd=target)
        for offset in range(0, len(disposable), batch_size):
            pathspecs = [
                f":(top,literal){path}"
                for path in disposable[offset : offset + batch_size]
            ]
            self._run(
                "rm",
                "--cached",
                "-r",
                "-q",
                "--ignore-unmatch",
                "--",
                *pathspecs,
                cwd=target,
            )
        staged = self._run("diff", "--cached", "--quiet", cwd=target, check=False)
        if staged.returncode == 0:
            # The quarantine may already hold the scoped commit from an earlier
            # accept; generated leftovers must not turn that into a second,
            # empty commit or an error.
            return self.head_commit(target)
        if staged.returncode != 1:
            raise GitCommandError(
                [self._git, "diff", "--cached", "--quiet"],
                staged.returncode,
                staged.stdout,
                staged.stderr,
            )
        self._run(
            *self._identity_args(),
            "commit",
            "--no-verify",
            "-m",
            message,
            cwd=target,
        )
        return self.head_commit(target)

    def base_commit(self, worktree: str | Path) -> str:
        """Return the commit the worktree was cut from (never a moving main)."""
        target = _absolute_path(worktree, what="worktree path")
        return self._default_base(target)

    def main_head(self) -> str:
        """Return the project repository's current ``main`` commit."""
        return self._run("rev-parse", BASE_BRANCH).stdout.strip()

    def rebase_onto_main(self, worktree: str | Path) -> str:
        """Rebase the worktree onto ``main``; leave a conflicted tree in place (#31)."""
        target = _absolute_path(worktree, what="worktree path")
        self._run(*self._identity_args(), "rebase", BASE_BRANCH, cwd=target)
        return self.head_commit(target)

    def merge_no_ff(self, commit: str, message: str) -> str:
        """Merge ``commit`` into project ``main`` with a two-parent commit (#31)."""
        try:
            self._run(
                *self._identity_args(),
                "merge",
                "--no-ff",
                "--no-edit",
                "--no-verify",
                "-m",
                message,
                commit,
            )
        except GitCommandError:
            # Keep the project's main working tree clean for the next human
            # action; the stale conflict state is not needed there.
            self._run("merge", "--abort", check=False)
            raise
        return self._run("rev-parse", "HEAD").stdout.strip()

    def merged_changes(self, merge_commit: str) -> list[dict[str, str]]:
        """Return the real merge diff as ``[{path, change}]`` entries (#31)."""
        proc = self._run(
            "-c",
            "core.quotepath=false",
            "diff",
            "--name-status",
            "--no-renames",
            f"{merge_commit}^1",
            merge_commit,
        )
        changes: list[dict[str, str]] = []
        for line in proc.stdout.splitlines():
            if not line.strip():
                continue
            status, _, path = line.partition("\t")
            if not path:
                continue
            code = status[:1]
            change = "created" if code == "A" else "deleted" if code == "D" else "modified"
            changes.append({"path": path, "change": change})
        return changes
