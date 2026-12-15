"""VCS domain package (G-72): project repository and worktrees via git CLI.

Public API is this package root only (D-080). ``GitAdapter`` is the port
(D-012); ``CliGit`` is the v1 implementation that shells out to ``git``
(D-076).
"""

from ._internal.git import CliGit, GitAdapter

__all__ = ["CliGit", "GitAdapter"]
