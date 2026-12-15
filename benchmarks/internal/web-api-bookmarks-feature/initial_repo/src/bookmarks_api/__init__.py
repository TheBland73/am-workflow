"""Bookmarks HTTP API package."""

from .server import BookmarkStore, create_server

__all__ = ["BookmarkStore", "create_server"]
