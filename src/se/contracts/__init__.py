"""C-domain contracts public API (spec-doc-contracts §7)."""

from __future__ import annotations

from ._internal.schema import check_schema
from ._internal.vocab import check_vocab

__all__ = ["check_schema", "check_vocab"]
