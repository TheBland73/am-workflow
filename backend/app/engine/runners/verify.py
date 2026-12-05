"""校验类 Agent：跑命令并对工作区取指纹。"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

from app.artifacts.store import (
    latest_artifact,
    parse_front_matter,
    read_record,
    workspace_dir,
)
from app.engine.events import emit
from app.engine.verify_adapters import (
    artifact_check,
    command_for,
    detect_adapter,
)
from app.toolkit.registry import Toolbox

from .base import (
    NodeContext,
    NodeFailureError,
)
from .dev import (
    _is_dynamic_skip,
)

#: ``config.mode`` → (模块路径, 入口函数)。专用实现由并行代理维护，这里只做分派。
_MODE_TARGETS: dict[str, tuple[str, str]] = {
    "release_package": ("app.engine.release", "run_package"),
    "build_android": ("app.engine.android", "run_build"),
    "acceptance_map": ("app.engine.acceptance", "run_map"),
}


async def _run_mode(ctx: NodeContext, mode: str) -> dict:
    """按 ``config.mode`` 分派到专用实现；模块或入口缺失一律硬失败。

    延迟 import：这三个模块与 runners 之间没有静态依赖，缺失时也不能把整个 runner
    包拖垮——只有真正被调度到该模式时才报错。
    """
    target = _MODE_TARGETS.get(mode)
    if target is None:
        raise NodeFailureError(f"未知节点模式：{mode}", fatal=True)
    module_name, func_name = target
    try:
        module = importlib.import_module(module_name)
        runner = getattr(module, func_name)
    except Exception as exc:
        raise NodeFailureError(f"节点模式 {mode} 的实现不可用：{exc}", fatal=True) from exc
    return await runner(ctx)


def _resolve_command(config: dict, workspace: Path) -> tuple[str, dict | None]:
    """显式 ``command`` 优先；否则按工作区探测。返回（命令, 探测依据）。

    ``detect`` 只在探测路径上有值：显式命令是节点自己的声明，不该再冒充「探测结果」。
    """
    explicit = str(config.get("command") or "").strip()
    if explicit:
        return explicit, None
    hit = detect_adapter(workspace)
    if hit is None:
        raise NodeFailureError("无法探测验证命令：没有注册任何命中的验证适配器", fatal=True)
    kind, reason = hit
    try:
        command = command_for(kind, workspace)
    except (KeyError, ValueError) as exc:
        raise NodeFailureError(f"验证命令生成失败（适配器 {kind}）：{exc}", fatal=True) from exc
    return command, {"kind": kind, "reason": reason}


def _pass_summary(command: str, detected: dict | None, entry: str, smoke: str) -> str:
    """通过时的 summary。探测路径要写明命令依据，显式命令保持改造前文案。"""
    if detected is None:
        summary = f"验证通过：{command}"
    else:
        summary = f"验证通过；验证命令：{command}（探测：{detected['reason']}）"
    if not entry and not smoke:
        summary += "（未配置入口/冒烟校验）"
    return summary


async def _run_verify(ctx: NodeContext) -> dict:
    """跑验证命令；没配 ``command`` 时按工作区探测项目类型。

    ``config.mode`` 一旦给出，本函数只做分派：发布打包 / 安卓构建 / 验收映射各走自己的
    实现，不在这里堆分支。
    """
    config = ctx.config or {}
    mode = str(config.get("mode") or "").strip()
    if mode:
        return await _run_mode(ctx, mode)
    workspace = workspace_dir(ctx.run_id)
    command, detected = _resolve_command(config, workspace)
    toolbox = Toolbox(workspace, allow_shell=True)
    outcome = await toolbox.execute(
        "run_command",
        {"command": command, "timeout_s": int(config.get("timeout_s") or 180)},
    )
    await emit(ctx.run_id, "node_log", ctx.node_id,
               {"level": "info" if not outcome.is_error else "error",
                "message": outcome.output[-2000:]})
    if outcome.is_error:
        skip_reason = _is_dynamic_skip(outcome.output) if config.get("dynamic") else ""
        if not skip_reason:
            # 失败原因要能直接给人看：命令 + 退出码 + 输出末 20 行（含 stderr，_run 已合并）
            tail = "\n".join((outcome.output or "").strip().splitlines()[-20:])
            raise NodeFailureError(f"验证命令失败：{command}\n{tail or '（命令没有输出）'}")
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "warn", "message": f"{skip_reason}：{command}"})
        return {"summary": f"验证跳过：{skip_reason}", "command": command, "detect": detected,
                "output": outcome.output[-1500:], "skipped": True}
    # 退出码 0 只说明「测试命令跑通了」，不说明「交付物能跑起来」。
    # 老流程跑完只剩几个库文件、没有任何入口也能判通过，根因就在这一层缺校验。
    # 向后兼容：entry 缺省不查入口、smoke 缺省不跑冒烟；两者都缺省时行为与改造前一致，
    # 但 summary 会带上「未配置入口/冒烟校验」后缀，让下游交付文档看得见「没有可运行性证据」。
    entry = str(config.get("entry") or "")
    if entry and not (workspace / entry).is_file():
        raise NodeFailureError(
            f"缺少可运行入口：{entry}（单元测试通过但没有交付入口，不算完成）"
        )
    smoke = str(config.get("smoke") or "")
    if smoke:
        timeout_s = int(config.get("timeout_s") or 180)
        probe = await toolbox.execute("run_command", {"command": smoke, "timeout_s": timeout_s})
        if probe.is_error:
            tail = "\n".join((probe.output or "").strip().splitlines()[-20:])
            raise NodeFailureError(f"冒烟启动失败，产物不可用：{smoke}\n{tail or '（无输出）'}")
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "info",
                    "message": f"冒烟启动成功：{smoke}\n"
                               f"{(probe.output or '').strip()[-800:] or '（无输出）'}"})
    summary = _pass_summary(command, detected, entry, smoke)
    artifact_result, artifact_note = _check_delivery(ctx, workspace)
    summary += artifact_note
    # 产物校验「跳过」只落在 artifact_check 子结果里：节点本身确实跑过验证，
    # 顶层 skipped 会被下游误读成「整个验证节点没跑」，所以这里固定 False。
    return {"summary": summary, "command": command, "detect": detected, "skipped": False,
            "output": outcome.output[-1500:], "artifact_check": artifact_result}


# ---------------- delivery_manifest 产物校验 ----------------

#: delivery_manifest 正文里可能出现的围栏代码块。
_FENCE_BLOCK = re.compile(r"```[a-zA-Z0-9_-]*\s*\n(.*?)\n```", re.S)

#: Markdown 表格的分隔行：只有 |、-、: 和空白。
_TABLE_SEPARATOR = re.compile(r"^[\s:|-]+$")


def _check_delivery(ctx: NodeContext, workspace: Path) -> tuple[dict, str]:
    """校验本 run 声明的交付物；没有 delivery_manifest 工件时显式 skipped。

    工件存在但正文缺失/解析不出声明都算硬失败：清单坏了不能退化成「没声明」放行。
    """
    record = latest_artifact(ctx.run_id, "delivery_manifest")
    if record is None:
        reason = "未声明 delivery_manifest，artifact_check 跳过"
        return ({"skipped": True, "skip_reason": reason, "checked": [], "missing": []},
                f"；{reason}")
    text = read_record(record)
    if text is None:
        raise NodeFailureError(
            f"delivery_manifest 工件正文不存在：{record.get('path') or '（无路径）'}", fatal=True
        )
    try:
        declarations = _declarations_from_manifest(text)
    except ValueError as exc:
        raise NodeFailureError(f"delivery_manifest 无法解析：{exc}", fatal=True) from exc
    result = artifact_check(_resolve_declarations(declarations, workspace))
    if not result["ok"]:
        raise NodeFailureError(
            f"产物声明未落地：{'；'.join(result['missing'])}", fatal=True
        )
    return result, f"；{result['summary']}"


def _resolve_declarations(declarations: list[dict], workspace: Path) -> list[dict]:
    """把声明里的相对路径补全成工作区路径，交给纯校验函数 ``artifact_check``。

    ``dir`` 的 ``entry`` 相对目录本身（目录就是归档根）；其余类型的 ``entry`` 按工作区
    解析——与 ``config.entry`` 的语义保持一致。
    """
    resolved: list[dict] = []
    for raw in declarations:
        if not isinstance(raw, dict):
            resolved.append(raw)
            continue
        item = dict(raw)
        path_text = str(item.get("path") or "").strip()
        if path_text:
            path = Path(path_text)
            item["path"] = str(path if path.is_absolute() else workspace / path)
        entry = str(item.get("entry") or "").strip()
        if entry and str(item.get("type") or "").strip().lower() != "dir":
            entry_path = Path(entry)
            item["entry"] = str(entry_path if entry_path.is_absolute() else workspace / entry_path)
        resolved.append(item)
    return resolved


def _declarations_from_manifest(text: str) -> list[dict]:
    """从 delivery_manifest 正文取产物声明。

    兼容交接期常见的三种写法：``json`` 围栏、整篇 JSON / YAML、Markdown 表格。
    工件存在却一条声明都解析不出来时抛 ``ValueError``——那说明清单本身坏了，不能当成
    「没有声明」静默放行。
    """
    body = parse_front_matter(text)[1] if text.lstrip().startswith("---") else text
    candidates = [body, *[match.group(1) for match in _FENCE_BLOCK.finditer(body)]]
    for candidate in candidates:
        parsed = _load_declarations(candidate)
        if parsed is not None:
            return parsed
    table = _table_declarations(body)
    if table:
        return table
    raise ValueError("没有可解析的产物声明（支持 JSON 围栏 / JSON / YAML / Markdown 表格）")


def _load_declarations(text: str) -> list | None:
    """把一段文本按 JSON、YAML 依次解析成声明列表；都不成返回 None。"""
    text = text.strip()
    if not text:
        return None
    for loader in (json.loads, yaml.safe_load):
        try:
            data = loader(text)
        except (ValueError, yaml.YAMLError):
            continue
        parsed = _as_declarations(data)
        if parsed is not None:
            return parsed
    return None


def _as_declarations(value: Any) -> list | None:
    """顶层是列表就用它；顶层是对象时从常见键里取列表。"""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("declarations", "artifacts", "deliverables", "items", "files"):
            nested = value.get(key)
            if isinstance(nested, list):
                return nested
    return None


def _table_declarations(text: str) -> list[dict]:
    """把 Markdown 表格解析成声明；没有 path/type 表头返回空列表。"""
    rows: list[dict] = []
    header: list[str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            header = None
            continue
        cells = [cell.strip().strip("`").strip() for cell in stripped.strip("|").split("|")]
        if _TABLE_SEPARATOR.match(stripped.replace("|", "")):
            continue
        lowered = [cell.lower() for cell in cells]
        if "path" in lowered and "type" in lowered:
            header = lowered
            continue
        if header is None or len(cells) < 2:
            continue
        row = dict(zip(header, cells, strict=False))
        if str(row.get("path") or "").strip():
            rows.append(row)
    return rows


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
