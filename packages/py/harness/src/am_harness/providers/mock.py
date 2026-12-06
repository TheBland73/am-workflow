"""Mock provider：门 A 用的确定性「外部 agent」。

它不是「假的 Pi」，而是**契约的另一端**：同一份 ``TaskSpec`` 进来，必须给出同样形状的
``HarnessResult``，且不依赖网络、不依赖本机装了谁。P1-5 判据 3 要求「换 provider 不改调用方」，
这个 provider 就是那条证据的一半。

行为由 ``TaskSpec.env["MOCK_BEHAVIOR"]`` 选：``ok``（缺省）/``write``/``fail``/``timeout``。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from am_contracts.harness import HarnessResult, TaskSpec
from am_harness.providers.base import changed_between, new_log_path, snapshot_tree, translate_line

__all__ = ["MockProvider"]

_OnEvent = Any


class MockProvider:
    """确定性 provider：不发网络请求、不读仓库内容。"""

    name = "mock"

    async def run(self, spec: TaskSpec, on_event: _OnEvent = None) -> HarnessResult:
        behavior = str(spec.env.get("MOCK_BEHAVIOR") or "ok")
        log_path = new_log_path(self.name)
        lines = [
            {"type": "session", "id": "mock-session"},
            {"type": "message", "text": f"mock: {spec.prompt.strip()[:120]}"},
        ]
        if behavior == "timeout":
            lines.append({"type": "error", "text": "timeout"})
        log_path.write_text(
            "\n".join(json.dumps(item, ensure_ascii=False) for item in lines) + "\n",
            encoding="utf-8",
        )
        if on_event is not None:
            for line in log_path.read_text(encoding="utf-8").splitlines():
                on_event(translate_line(line))
        if behavior == "timeout":
            return HarnessResult(
                ok=False, summary="超时（mock）", raw_log_path=str(log_path), reason="timeout"
            )

        before = snapshot_tree(Path(spec.cwd))
        changed: tuple[str, ...] = ()
        if behavior == "write":
            target = Path(spec.cwd) / "mock-output.md"
            await asyncio.sleep(0)
            target.write_text(f"# mock\n\n{spec.prompt}\n", encoding="utf-8")
            changed = changed_between(before, snapshot_tree(Path(spec.cwd)))
        return HarnessResult(
            ok=behavior != "fail",
            changed_files=changed,
            summary=f"mock: {spec.prompt.strip()[:120]}",
            usage={"input_tokens": 0, "output_tokens": 0},
            raw_log_path=str(log_path),
            reason="" if behavior != "fail" else "failed",
        )
