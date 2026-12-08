"""严重度档位：审计与护栏共用的高低判断，避免各处各写一套。"""

from __future__ import annotations

_SEVERITY_RANK = {"minor": 1, "major": 2, "blocker": 3}
