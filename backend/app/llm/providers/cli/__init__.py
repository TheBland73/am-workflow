"""CLI 模型适配器（S18 · 03 R7）。

与 HTTP 适配器同构：实现 `chat` / `stream`，上层编排核不需要知道进程模型。
线协议刻意保持最简：

* 请求：向 stdin 写一行 JSON
  `{"model", "messages", "tools", "params"}`，写完关闭 stdin；
* 响应：stdout 逐行 JSON，支持三种对象（其余行按纯文本累加）：
  `{"type":"text_delta","text":"..."}`
  `{"type":"usage","usage":{...}}`
  `{"type":"done","message":{"role":"assistant","content":"...","tool_calls":[...]},
    "usage":{...},"stop_reason":"stop"}`
  没有 `done` 就 EOF 时，用已累加文本合成完成消息，usage 标 `estimated=True`。

进程落在自己的进程组里，超时/取消复用 `toolkit.procs.kill_tree()` 整树回收；
环境只透传 `PATH/HOME/AM_*` 等白名单键，`*_API_KEY`/`*_TOKEN` 一律不带。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shlex
from collections.abc import AsyncIterator
from pathlib import Path

from app.config import settings
from app.llm.types import (
    GenParams,
    Message,
    ProviderError,
    StreamEvent,
    ToolCall,
    Usage,
)
from app.toolkit import procs

_TAIL_LIMIT = 8000
_ENV_KEYS = {
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "TEMP", "TMP", "PATHEXT", "COMSPEC", "LANG", "LC_ALL", "TERM",
}


class CliError(ProviderError):
    """CLI 进程失败；`code` 给上层区分超时与普通退出。"""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class CliAdapter:
    """把 `ModelEntry(kind="cli")` 变成可调用的 chat/stream 适配器。"""

    kind = "cli"
    protocol = "cli"

    def __init__(self, model, provider=None) -> None:
        self.model = model
        self.provider = provider if provider is not None else getattr(model, "provider", None)

    # ---------- 对外接口 ----------
    async def chat(self, messages: list[Message], tools: list[dict] | None,
                   params: GenParams) -> Message:
        message: Message | None = None
        usage = Usage()
        async for event in self.stream(messages, tools, params):
            if event.kind == "usage" and event.usage is not None:
                usage = event.usage
            elif event.kind == "done" and event.message is not None:
                message = event.message
                if event.usage is not None:
                    usage = event.usage
        if message is None:
            raise CliError("CLI 未返回完成消息（E_CLI_NO_DONE）", code="E_CLI_NO_DONE")
        message.usage = usage
        return message

    def count_tokens_estimate(self, messages: list[Message]) -> int:
        """无原生工具能力时的 JSON 协议路径也要这个钩子（按字符粗估）。"""
        return sum(max(1, len(item.content or "") // 4) for item in messages)

    async def stream(self, messages: list[Message], tools: list[dict] | None,
                     params: GenParams) -> AsyncIterator[StreamEvent]:
        argv = self._argv()
        timeout_s = self._timeout_s()
        payload = self._payload(messages, tools, params)
        env = cli_env()
        cwd = self._cwd()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=str(cwd), env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **procs.spawn_kwargs(),
            )
        except (FileNotFoundError, OSError) as exc:
            raise CliError(f"CLI 启动失败（E_CLI_SPAWN）：{exc}", code="E_CLI_SPAWN") from exc

        stderr_task = asyncio.create_task(_read_tail(proc.stderr, _TAIL_LIMIT))
        accumulated: list[str] = []
        usage = Usage()
        finished = False
        try:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            assert proc.stdout is not None
            async with asyncio.timeout(timeout_s):
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        continue
                    event = self._parse_line(line, accumulated, usage)
                    if event is None:
                        continue
                    if event.kind == "done":
                        finished = True
                        if event.usage is not None:
                            usage = event.usage
                    yield event
                code = await proc.wait()
                stderr_text = await _tail_result(stderr_task, limit_in_bytes=_TAIL_LIMIT)
        except TimeoutError:
            await _kill(proc)
            stderr = await _tail_result(stderr_task)
            raise CliError(
                f"CLI 调用超时（E_CLI_TIMEOUT，{timeout_s:g}s）：{stderr[-800:]}",
                code="E_CLI_TIMEOUT",
            ) from None
        except asyncio.CancelledError:
            # 节点级超时/停止：把整棵进程树带走再让取消继续向上传。
            with contextlib.suppress(BaseException):
                await asyncio.shield(_kill(proc))
            stderr_task.cancel()
            with contextlib.suppress(BaseException):
                await stderr_task
            raise
        finally:
            if not stderr_task.done():
                stderr_task.cancel()
                with contextlib.suppress(BaseException):
                    await stderr_task

        if code != 0:
            raise CliError(
                f"CLI 退出码 {code}（E_CLI_EXIT）：{stderr_text[-800:]}", code="E_CLI_EXIT")
        if not finished:
            message = Message(
                role="assistant",
                content="".join(accumulated),
                usage=usage if usage.total else self._estimate(payload, accumulated),
            )
            yield StreamEvent(kind="done", message=message, usage=message.usage)

    # ---------- 命令行/环境 ----------
    def _argv(self) -> list[str]:
        raw = str(getattr(self.model, "model_name", "") or "").strip()
        if not raw:
            raise CliError("CLI 模型缺少命令行（E_CLI_SPAWN）", code="E_CLI_SPAWN")
        try:
            if raw.startswith("["):
                argv = [str(item) for item in json.loads(raw)]
            elif raw.startswith("{"):
                spec = json.loads(raw)
                argv = [str(spec.get("command") or "")] + [str(a) for a in spec.get("args") or []]
            else:
                argv = shlex.split(raw, posix=os.name != "nt")
                if os.name == "nt":
                    argv = [
                        item[1:-1] if len(item) >= 2 and item[0] == item[-1] == '"' else item
                        for item in argv
                    ]
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CliError(f"CLI 命令行解析失败（E_CLI_SPAWN）：{exc}",
                           code="E_CLI_SPAWN") from exc
        if not argv or not argv[0]:
            raise CliError("CLI 模型缺少命令行（E_CLI_SPAWN）", code="E_CLI_SPAWN")
        return argv

    def _timeout_s(self) -> float:
        raw = getattr(self.provider, "timeout_s", 60) or 60
        return max(1.0, float(raw))

    def _cwd(self) -> Path:
        base = str(getattr(self.provider, "base_url", "") or "").strip()
        # CLI 供应商复用 base_url 字段存工作目录；空或 http(s) 时回到仓库根。
        if base and "://" not in base:
            return Path(base).expanduser()
        return Path(settings.base_dir)

    def _payload(self, messages: list[Message], tools: list[dict] | None,
                 params: GenParams) -> dict:
        return {
            "model": str(getattr(self.model, "model_name", "") or ""),
            "messages": [
                {
                    "role": item.role,
                    "content": item.content,
                    "tool_calls": [
                        {"id": call.id, "name": call.name, "args": call.args}
                        for call in item.tool_calls
                    ],
                    "tool_call_id": item.tool_call_id,
                }
                for item in messages
            ],
            "tools": tools or [],
            "params": {
                "temperature": params.temperature,
                "max_tokens": params.max_tokens,
                "stop": params.stop or [],
                "json_mode": params.json_mode,
            },
        }

    # ---------- 线协议 ----------
    def _parse_line(self, line: str, accumulated: list[str],
                    usage: Usage) -> StreamEvent | None:
        if not line.lstrip().startswith("{"):
            accumulated.append(line + "\n")
            return StreamEvent(kind="text_delta", text=line + "\n")
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            accumulated.append(line + "\n")
            return StreamEvent(kind="text_delta", text=line + "\n")
        if not isinstance(item, dict):
            accumulated.append(line + "\n")
            return StreamEvent(kind="text_delta", text=line + "\n")
        kind = str(item.get("type") or "")
        if kind == "text_delta":
            text = str(item.get("text") or "")
            accumulated.append(text)
            return StreamEvent(kind="text_delta", text=text)
        if kind == "usage":
            parsed = parse_usage(item.get("usage"))
            if parsed is not None:
                usage.input_tokens = parsed.input_tokens
                usage.output_tokens = parsed.output_tokens
                usage.cached_tokens = parsed.cached_tokens
                usage.reasoning_tokens = parsed.reasoning_tokens
                usage.estimated = parsed.estimated
                return StreamEvent(kind="usage", usage=parsed)
            return None
        if kind == "done":
            parsed_usage = parse_usage(item.get("usage")) or (
                usage if usage.total else self._estimate({}, accumulated))
            message = self._message(item, accumulated, parsed_usage)
            return StreamEvent(kind="done", message=message, usage=parsed_usage,
                              finish_reason=message.stop_reason)
        text = str(item.get("text") or item.get("content") or "")
        if text:
            accumulated.append(text)
            return StreamEvent(kind="text_delta", text=text)
        return None

    def _message(self, item: dict, accumulated: list[str], usage: Usage) -> Message:
        raw = item.get("message")
        if not isinstance(raw, dict):
            raw = item
        content = str(raw.get("content") or "".join(accumulated))
        calls: list[ToolCall] = []
        for index, call in enumerate(raw.get("tool_calls") or []):
            if not isinstance(call, dict):
                continue
            name = str(call.get("name") or call.get("tool") or "")
            if not name:
                continue
            args = call.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            calls.append(ToolCall(id=str(call.get("id") or f"cli-{index}"),
                                  name=name, args=args if isinstance(args, dict) else {}))
        return Message(
            role="assistant",
            content=content,
            tool_calls=calls,
            reasoning=str(raw.get("reasoning") or ""),
            stop_reason=str(raw.get("stop_reason") or item.get("stop_reason") or "stop"),
            usage=usage,
        )

    def _estimate(self, payload: dict, accumulated: list[str]) -> Usage:
        prompt_chars = len(json.dumps(payload, ensure_ascii=False))
        return Usage(
            input_tokens=max(1, prompt_chars // 4),
            output_tokens=max(1, len("".join(accumulated)) // 4),
            estimated=True,
        )


def parse_usage(raw) -> Usage | None:
    """吃两种形状：本仓 `input_tokens/output_tokens` 与 OpenAI 的 prompt/completion。"""
    if not isinstance(raw, dict) or not raw:
        return None

    def pick(*keys: str) -> int:
        for key in keys:
            value = raw.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    continue
        return 0

    input_tokens = pick("input_tokens", "prompt_tokens")
    output_tokens = pick("output_tokens", "completion_tokens")
    if not input_tokens and not output_tokens:
        return None
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=pick("cached_tokens", "cache_read_input_tokens"),
        reasoning_tokens=pick("reasoning_tokens"),
        estimated=bool(raw.get("estimated")),
    )


def cli_env(source: dict[str, str] | None = None) -> dict[str, str]:
    """子进程环境白名单：只透传系统必需键与 `AM_*`，密钥类一律不带。"""
    src = os.environ if source is None else source
    env: dict[str, str] = {}
    for key, value in src.items():
        upper = key.upper()
        if upper not in _ENV_KEYS and not upper.startswith("AM_"):
            continue
        if "API_KEY" in upper or "TOKEN" in upper or upper.endswith("_SECRET"):
            continue
        env[key] = value
    return env


async def _read_tail(stream, limit: int) -> str:
    if stream is None:
        return ""
    data = bytearray()
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > limit:
            del data[: len(data) - limit]
    return data.decode("utf-8", errors="replace")


async def _tail_result(task: asyncio.Task, *, limit_in_bytes: int | None = None) -> str:
    text = ""
    with contextlib.suppress(BaseException):
        text = await asyncio.wait_for(task, 2.0)
    if limit_in_bytes and len(text) > limit_in_bytes:
        return text[-limit_in_bytes:]
    return text


async def _kill(proc) -> None:
    with contextlib.suppress(Exception):
        await procs.kill_tree(proc, enabled=settings.proc_kill_tree)
    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), 5)
