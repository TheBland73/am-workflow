"""Pi 适配器：把一次 agent 任务交给本机 ``pi`` CLI 跑（P1-5 的缺省 provider）。

形状照 BASE 的先例（``AMWorkFlow/packages/engine/src/amflow/harness/pi.py``）：
起子进程、``--mode json`` 逐行读 NDJSON、把改动文件用目录快照比对出来。
差别只有一处：这里**没有** translator 的十几个回调——事件归一化在 ``base.translate_line``，
真正的事件词表交给调用方，适配器不解释语义（红线 5）。
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from am_contracts.harness import HarnessEvent, HarnessResult, TaskSpec
from am_harness.providers.base import (
    changed_between,
    kill_tree,
    new_log_path,
    snapshot_tree,
    translate_line,
)

__all__ = ["PiProvider", "build_argv", "resolve_exe"]

#: 事件回调签名：同步调，调用方自己决定要不要丢进队列。
OnEvent = Callable[[HarnessEvent], None]

#: 摘要上限：收据里不放大段正文（内核返回大文本等于把 checkpoint 当数据库）。
_SUMMARY_LIMIT = 2000


def build_argv(spec: TaskSpec, exe: str) -> list[str]:
    """拼 Pi 的命令行。

    ``--`` 之后才是提示词，避免提示词里以 ``-`` 开头的行被当成参数。
    ``--tools`` 只在 ``allowed_tools`` 非空时给，空表示用 CLI 自己的缺省。
    ``--offline`` 默认打开：Pi 启动时会刷新模型库并在 data 目录抢 ``*.lock``，
    多实例并存时实测会撞 ``EPERM`` 并把「没有可用模型」当成结论——适配器要的是干活，
    不是每次开局都联网对账。真要刷新时设 ``AM_HARNESS_PI_ONLINE=1``。
    """
    argv = [exe, "-p", "--mode", "json", "--approve", "--no-session"]
    if os.environ.get("AM_HARNESS_PI_ONLINE") != "1":
        argv.append("--offline")
    if spec.allowed_tools:
        argv += ["--tools", ",".join(spec.allowed_tools)]
    argv += ["--", spec.prompt]
    return argv


def resolve_exe(exe: str | None = None) -> str | None:
    """找到可执行文件，返回**可直接 exec 的命令头**；找不到返回 ``None``。

    ``pi`` 在 Windows 上装成 ``pi.ps1``，子进程不能直接 exec 脚本，
    因此这里把 ``.ps1/.cmd/.bat`` 换成对应的解释器 + 脚本路径。
    """
    candidate = exe or shutil.which("pi") or ""
    if not candidate:
        return None
    suffix = Path(candidate).suffix.lower()
    if suffix == ".ps1":
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        return f"{shell}\x1f-NoProfile\x1f-ExecutionPolicy\x1fBypass\x1f-File\x1f{candidate}"
    if suffix in {".cmd", ".bat"}:
        return f"cmd\x1f/c\x1f{candidate}"
    return candidate


def _split_head(head: str) -> list[str]:
    """``resolve_exe`` 用 ``\\x1f`` 把「命令 + 固定参数」串成一行，这里拆回 argv。"""
    return head.split("\x1f")


def _event_text(payload: Mapping[str, Any]) -> str:
    """从 Pi 的一行事件里抠出「人话」。

    Pi 的文本散在三个地方，缺一个就会得到空 summary（实测踩过）：
    ``text``（简单行）、``message.content[]``（整条消息）、
    ``assistantMessageEvent.delta``（流式增量）。只取增量会让 summary 变成最后一段。
    """
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return text
    message = payload.get("message")
    if isinstance(message, Mapping):
        content = message.get("content")
        if isinstance(content, list):
            parts = [
                str(item.get("text") or "")
                for item in content
                if isinstance(item, Mapping) and item.get("type") == "text"
            ]
            joined = "".join(parts).strip()
            if joined:
                return joined
        if isinstance(content, str) and content.strip():
            return content
    event = payload.get("assistantMessageEvent")
    if isinstance(event, Mapping):
        content = event.get("content")
        if isinstance(content, str) and content.strip():
            return content
        delta = event.get("delta")
        if isinstance(delta, str) and delta.strip():
            return delta
    return ""


def _event_usage(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Pi 把用量挂在 ``usage`` 或 ``message.usage``；两处都要看。"""
    usage = payload.get("usage")
    if isinstance(usage, Mapping) and usage:
        return dict(usage)
    message = payload.get("message")
    if isinstance(message, Mapping) and isinstance(message.get("usage"), Mapping):
        return dict(message["usage"])
    return {}


class PiProvider:
    """缺省 provider：``pi -p --mode json``。"""

    name = "pi"

    def __init__(
        self,
        exe: str | None = None,
        argv_builder: Callable[[TaskSpec], list[str]] | None = None,
    ) -> None:
        self._exe = exe
        self._argv_builder = argv_builder

    # -- 命令拼装 ---------------------------------------------------------
    def _argv(self, spec: TaskSpec) -> list[str] | None:
        if self._argv_builder is not None:
            return self._argv_builder(spec)
        head = resolve_exe(self._exe)
        if head is None:
            return None
        # head 可能是单段（``pi``）或多段（``pwsh … -File pi.ps1``）：
        # 末段才是「exe」，参数一律追加在它后面。
        parts = _split_head(head)
        return [*parts, *build_argv(spec, parts[-1])[1:]]

    # -- 主流程 -----------------------------------------------------------
    async def _consume(
        self,
        proc: asyncio.subprocess.Process,
        log: Any,
        on_event: OnEvent | None,
    ) -> tuple[str, dict[str, Any], list[str]]:
        """把子进程的 stdout 逐行吃干净，返回 ``(summary, usage, 纯文本尾巴)``。"""
        summary = ""
        usage: dict[str, Any] = {}
        tail: list[str] = []
        assert proc.stdout is not None
        async for bline in proc.stdout:
            line = bline.decode("utf-8", "replace")
            log.write(line)
            event = translate_line(line)
            if on_event is not None:
                on_event(event)
            if event.kind == "message":
                text = _event_text(event.payload)
                if text:
                    # 流式增量会一段段来：累加到上限为止，最后一次整条消息覆盖前面。
                    summary = (summary + text) if len(summary) < _SUMMARY_LIMIT else summary
                    if isinstance(event.payload.get("message"), Mapping):
                        summary = text
            elif event.kind in {"log", "error"} and event.raw.strip():
                # 失败原因常常只在纯文本行里（「No API key found…」），
                # 留着当兜底：失败收据不带原因等于没排障价值。
                tail = [*tail, event.raw.strip()][-5:]
            found = _event_usage(event.payload)
            if found:
                usage.update(found)
        await proc.wait()
        return summary, usage, tail

    async def run(self, spec: TaskSpec, on_event: OnEvent | None = None) -> HarnessResult:
        """跑一份任务。

        取消语义（P0-1 S3 的教训）：``CancelledError`` **不吞**——杀掉整棵进程树后原样上抛，
        由调用方决定收据怎么写；吞掉它会让上层「取消收据 + 节点回 pending」半途失效。
        """
        argv = self._argv(spec)
        if argv is None:
            return HarnessResult(
                ok=False,
                reason="missing_cli",
                summary="找不到外部 agent 可执行文件 pi；装好它或把 HARNESS_PROVIDER 换成 mock",
            )
        cwd = Path(spec.cwd)
        if not cwd.is_dir():
            return HarnessResult(ok=False, reason="failed", summary=f"工作目录不存在：{cwd}")

        log_path = new_log_path(self.name)
        before = snapshot_tree(cwd)
        summary = ""
        usage: dict[str, Any] = {}
        timed_out = False
        log = log_path.open("w", encoding="utf-8", newline="\n")
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env={**os.environ, **spec.env},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            async with asyncio.timeout(spec.timeout_s):
                summary, usage, tail = await self._consume(proc, log, on_event)
                if proc.returncode not in (0, None) and not summary and tail:
                    summary = " / ".join(tail)
        except TimeoutError:
            timed_out = True
            kill_tree(proc)
            await proc.wait()
            log.write(f'\n{{"type":"error","text":"timeout after {spec.timeout_s}s"}}\n')
        except asyncio.CancelledError:
            kill_tree(proc)
            await proc.wait()
            log.write('\n{"type":"error","text":"cancelled"}\n')
            raise
        finally:
            log.close()

        changed = changed_between(before, snapshot_tree(cwd))
        if timed_out:
            return HarnessResult(
                ok=False,
                changed_files=changed,
                summary=f"超时（{spec.timeout_s:g}s）已被杀进程组",
                raw_log_path=str(log_path),
                reason="timeout",
            )
        code = proc.returncode
        return HarnessResult(
            ok=code == 0,
            changed_files=changed,
            summary=summary[:_SUMMARY_LIMIT],
            usage=usage,
            raw_log_path=str(log_path),
            reason="" if code == 0 else "failed",
        )
