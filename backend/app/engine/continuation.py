"""长文被长度上限截断时的续写：判定、指令、拼接。

会议的整篇方案、文档 Agent 的产出都可能比模型单次输出上限长。供应商不会把「被截断」
报成错误，只把 stop_reason 置成 length/max_tokens；不主动接上的话，半篇正文会被当成
全文落盘或送校验，接着就是「校验失败 → 重试同样失败 → 同因熔断」（缺陷 run df1209a8dff3）。

这里只放"怎么判断、怎么问、怎么拼"三件与业务无关的事：会议发言与文档产出共用一份，
各留一份实现在改了一边时会悄悄漂移。
"""

from __future__ import annotations

import re
from typing import NamedTuple

from app.llm.stop import is_length_stop

#: 一次生成最多续写几次。两段足够接上绝大多数被腰斩的长文，再多就是模型在原地打转。
MAX_CONTINUATIONS = 2

CONTINUE_INSTRUCTION = (
    "你的上一条输出在长度上限处被截断了。请从被截断的地方接着写，不要重复已经写过的内容，"
    "也不要重新开头；直接续写正文。")

#: 续写请求只回放断点前的尾巴：整份回灌会把输入预算吃光，下一轮反而更早截断。
TAIL_CHARS = 4000

#: 二级标题行；`### 小标题` 不算（`##` 后面必须跟空白）。
_HEADING = re.compile(r"^##[ \t]+\S")


def looks_truncated(stop_reason: object, output_tokens: int, cap: int) -> bool:
    """这次输出是不是被长度上限截断。

    供应商的 stop_reason 优先——它明确说是 length/max_tokens 就是截断，哪怕用量没顶满
    （思考 token 会稀释正文）。网关可能压根不回 stop_reason，此时退回「输出顶满单次上限」
    这条启发式：那是唯一还能看到的信号，宁可多续写一次也不少写半篇。
    """
    reason = str(stop_reason or "").strip()
    if reason:
        return is_length_stop(reason)
    return int(output_tokens or 0) >= max(1, int(cap or 0))


class _Block(NamedTuple):
    heading: str          # 空字符串表示第一个二级标题之前的前言
    text: str


def _blocks(text: str) -> list[_Block]:
    """按行首二级标题切块（围栏代码块里的标题不算）。"""
    lines = text.splitlines()
    starts: list[tuple[int, str]] = []
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced and _HEADING.match(line):
            starts.append((index, line.strip()))
    if not starts:
        return [_Block("", text.strip())] if text.strip() else []
    blocks: list[_Block] = []
    preamble = "\n".join(lines[:starts[0][0]]).strip()
    if preamble:
        blocks.append(_Block("", preamble))
    for position, (index, heading) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        blocks.append(_Block(heading, "\n".join(lines[index:end]).strip()))
    return blocks


def _headings(text: str) -> list[str]:
    return [block.heading for block in _blocks(text) if block.heading]


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def restarts_document(previous: str, candidate: str) -> bool:
    """这次「续写」其实是从头重写了一遍稿子，而不是接着写。

    被截断的模型经常不去接尾巴，而是照着同样的输入重新生成整篇：正文第一行又是
    ``## 修改说明`` / ``## 目标与成功标准`` 这类章节标题，且其中至少一节 previous 里就有
    （现场 7 次 author_revise 全都是从 ``## 修改说明`` 重新开头）。按字符后缀拼接会把整篇
    塞到半篇后面，得到一份每节都出现两次、却仍然"章节齐全"的稿子。

    真续写从正文中间接着写，第一行不会是标题；即便它以某个**新**小节开头（上一段正好断在
    标题前），那个标题也不在 previous 里，所以不会被误判成重写。
    """
    head = _first_line(candidate)
    if not _HEADING.match(head):
        return False
    return bool(set(_headings(candidate)) & set(_headings(previous)))


def merge_restart(previous: str, candidate: str) -> str:
    """整篇重写时以 candidate 为准，只把 previous 里它没写到的章节补在末尾。

    重写版通常更完整（它是在同一份输入上从头再生成一次）；被它覆盖掉的旧章节以新版
    为准，不要留下两套内容。反过来，重写版自己也常被截断，这时 previous 里那几节仍
    是有效内容，补回去比丢掉更好——章节顺序交给调用方的校验去兜。
    """
    fresh = _blocks(candidate)
    kept = {block.heading for block in fresh if block.heading}
    old = _blocks(previous)
    leftovers = [block for block in old if block.heading and block.heading not in kept]
    # 重写版常常直接从小节开头写，把稿子的一级标题丢了：这种前言以旧稿为准。
    if old and not old[0].heading and (not fresh or fresh[0].heading):
        fresh = [old[0], *fresh]
    body = "\n\n".join(block.text for block in fresh).strip()
    if not leftovers:
        return body
    return body + "\n\n" + "\n\n".join(block.text for block in leftovers).strip() + "\n"


def merge_continuation(previous: str, candidate: str) -> str:
    """把续写接在已有正文后面，并剥掉与尾部重叠的开头。

    模型经常先重写断点前的几句再接下去；直接拼会在接缝处留下重复段落。取
    「candidate 的最长前缀 == previous 的后缀」即可覆盖这种回退，又不用做全文比对。
    """
    if not candidate:
        return previous
    tail = previous[-TAIL_CHARS:]
    for size in range(min(len(tail), len(candidate)), 0, -1):
        if tail.endswith(candidate[:size]):
            rest = candidate[size:]
            if rest.startswith("## ") and not previous.endswith("\n"):
                rest = "\n\n" + rest      # 接的是整节，别和上一句粘成一行
            return previous + rest
    return previous + candidate


def stitch(previous: str, candidate: str) -> str:
    """把一次「续写」的结果并入已有正文：能接就接，是整篇重写就按章节合并。"""
    if not candidate:
        return previous
    if not previous:
        return candidate
    if restarts_document(previous, candidate):
        return merge_restart(previous, candidate)
    return merge_continuation(previous, candidate)


def continuation_messages(previous: str) -> list[tuple[str, str]]:
    """续写请求要追加的消息：(role, content)，即断点前的尾巴 + 续写指令。"""
    return [("assistant", previous[-TAIL_CHARS:]), ("user", CONTINUE_INSTRUCTION)]


__all__ = [
    "CONTINUE_INSTRUCTION",
    "MAX_CONTINUATIONS",
    "TAIL_CHARS",
    "continuation_messages",
    "looks_truncated",
    "merge_continuation",
    "merge_restart",
    "restarts_document",
    "stitch",
]
