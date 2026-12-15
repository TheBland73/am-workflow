"""Role definitions package (G-12 / D-041): public API is ``load_roles``.

``roles/<role>/`` holds ``role.yaml`` / ``prompt.md`` / ``output.schema.json``;
the loader validates the whole set at startup. Information hiding follows
D-080: only this module exposes the package's symbols (CLAUDE.md #3).
"""

from ._internal.loader import InputSlice, Role, load_roles

__all__ = ["InputSlice", "Role", "load_roles"]
