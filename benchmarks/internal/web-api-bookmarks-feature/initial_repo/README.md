# Bookmarks HTTP API

In-memory REST API built with Python stdlib `http.server`.

Endpoints:
- `GET /bookmarks` -> `200 {"bookmarks": [...]}`
- `POST /bookmarks` with `{"url": ..., "title": ..., "tags": [...]}` -> `201`
