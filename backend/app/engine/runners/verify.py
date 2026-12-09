"""校验类 Agent：跑命令并对工作区取指纹。"""

from __future__ import annotations

from pathlib import Path

from app.artifacts.store import (
    workspace_dir,
)
from app.engine.events import emit
from app.toolkit.registry import Toolbox

from .base import (
    NodeContext,
    NodeFailureError,
)
from .dev import (
    _is_dynamic_skip,
)


async def _run_verify(ctx: NodeContext) -> dict:
    command = (ctx.config or {}).get("command")
    if not command:
        raise NodeFailureError("VERIFY 节点缺少 config.command", fatal=True)
    workspace = workspace_dir(ctx.run_id)
    toolbox = Toolbox(workspace, allow_shell=True, run_id=ctx.run_id, node_id=ctx.node_id)
    outcome = await toolbox.execute(
        "run_command",
        {"command": command, "timeout_s": int((ctx.config or {}).get("timeout_s") or 180)},
    )
    await emit(ctx.run_id, "node_log", ctx.node_id,
               {"level": "info" if not outcome.is_error else "error",
                "message": outcome.output[-2000:]})
    if outcome.is_error:
        skip_reason = _is_dynamic_skip(outcome.output) if (ctx.config or {}).get("dynamic") else ""
        if not skip_reason:
            # 失败原因要能直接给人看：命令 + 退出码 + 输出末 20 行（含 stderr，_run 已合并）
            tail = "\n".join((outcome.output or "").strip().splitlines()[-20:])
            raise NodeFailureError(f"验证命令失败：{command}\n{tail or '（命令没有输出）'}")
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "warn", "message": f"{skip_reason}：{command}"})
        return {"summary": f"验证跳过：{skip_reason}", "command": command,
                "output": outcome.output[-1500:], "skipped": True}
    return {"summary": f"验证通过：{command}", "command": command,
            "output": outcome.output[-1500:]}


_TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg",
    ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".sql", ".sh", ".ps1",
}


_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".pytest_cache"}


def _workspace_digest(workspace: Path, *, max_files: int = 16,
                      per_file: int = 5000, total: int = 26000) -> tuple[str, list[str]]:
    """返回（文件清单 + 内容摘要，文件名列表）。跳过二进制/缓存/构建产物。"""
    entries: list[tuple[str, Path]] = []
    for path in sorted(workspace.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(workspace).as_posix()
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > 300_000:
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        entries.append((rel, path))
    names = [rel for rel, _ in entries]
    if not entries:
        return "（workspace 为空）", names
    # 代码优先、然后文档，避免把预算全花在 README 上。
    entries.sort(key=lambda item: (0 if item[0].endswith(".py") else 1, item[0]))
    chunks: list[str] = []
    used = 0
    for rel, path in entries[:max_files]:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        text = text[:per_file]
        remaining = total - used
        if remaining <= 0:
            break
        text = text[:remaining]
        used += len(text)
        chunks.append(f"### {rel}\n```\n{text}\n```")
    inventory = "\n".join(f"- {rel}" for rel in names[:120]) or "（空）"
    return inventory + "\n\n" + "\n\n".join(chunks), names
