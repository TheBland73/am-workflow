"""task.md 的行模型：把正文切成行，把任务行解析成可改写的位置与原始切片。

本来长在 :mod:`app.engine.doc_store` 里。W4 加第八个操作 ``SetStatus`` 时 doc_store
顶到了 600 行的门禁上限（``[tool.amworkflow.structure] max_file_lines``），按 P2 那轮
"超 600 行就拆"的惯例把最底下这层搬出来：这里只认"行内容 + 主换行 + 末尾布尔"和
``parse_tasks`` 的语义，不含任何 patch 操作，因此不依赖 doc_store——依赖方向只有
doc_store → doc_lines，不会成环。

``DocPatchError`` 也跟着落在这里：解析失败（任务行跨行、与 ``parse_tasks`` 对不上）
和所有操作的报错共用一个类型，调用方 ``except DocPatchError`` 不必知道是哪一层抛的。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.engine.tasks import parse_tasks


class DocPatchError(ValueError):
    """patch 不合法。``message`` 给人看，``reason`` 给程序判定。"""

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


#: 没有 ``design-section`` 的任务归到这个段键下。
UNSECTIONED = "（未分节）"

# 单行定位：语义同 tasks.TASK_LINE，但不允许跨行（跨行在 _parse 里报 format_mismatch）。
_TASK_LINE_RE = re.compile(
    r"^\s*-\s*\[(?P<mark>[ xX])\]\s+(?P<title>.+?)\s*<!--\s*(?P<meta>.+?)\s*-->\s*$"
)
_EOL_RE = re.compile(r"(\r\n|\n|\r)")  # 带捕获组：re.split 才会把分隔符留在结果里
_CHECKBOX_RE = re.compile(r"\[[ xX]\]")  # 任务行前缀里的勾选框（prefix 只覆盖标题之前，只会命中一次）


@dataclass(frozen=True, slots=True)
class Task:
    """一条任务行的只读视图。prefix/body/meta/tail 是原始切片。"""

    index: int
    line_no: int
    uid: str
    title: str
    section: str | None
    deps: tuple[str, ...]
    acceptance: tuple[str, ...]
    checkbox: str
    prefix: str
    body: str
    meta: str
    tail: str

    @property
    def section_key(self) -> str:
        return self.section or UNSECTIONED

    def render(
        self, *, title: str | None = None, meta: str | None = None, checkbox: str | None = None
    ) -> str:
        """按切片重新拼出这一行；不传参就是原样（逐字节等于原行）。"""
        prefix = self.prefix
        if checkbox is not None:
            prefix = _CHECKBOX_RE.sub(f"[{checkbox}]", prefix, count=1)
        head = prefix + (self.title if title is None else title) + self.body
        return head + (self.meta if meta is None else meta) + self.tail


@dataclass(slots=True)
class _Lines:
    """行模型：只存行内容，换行由 ``eol`` 统一给，末尾换行单独记一个布尔。"""

    contents: list[str]
    eol: str
    trailing: bool

    @classmethod
    def from_text(cls, text: str) -> _Lines:
        if not text:
            return cls([], "\n", False)
        contents = _EOL_RE.split(text)[0::2]
        trailing = text.endswith(("\n", "\r"))
        crlf = text.count("\r\n")
        counts = (("\r\n", crlf), ("\n", text.count("\n") - crlf), ("\r", text.count("\r") - crlf))
        best = max(count for _, count in counts)
        eol = next((item for item, count in counts if count and count == best), "\n")
        return cls(contents[:-1] if trailing else contents, eol, trailing)

    def render(self) -> str:
        if not self.contents:
            return ""
        body = self.eol.join(self.contents)
        return body + self.eol if self.trailing else body


def _meta_dict(raw: str) -> dict[str, str]:
    """与 ``parse_tasks`` 内部的 meta 解析完全一致（``;`` 分隔、每段 ``key: value``）。"""
    meta: dict[str, str] = {}
    for part in raw.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        meta[key.strip().lower()] = value.strip()
    return meta


def _parse(lines: _Lines) -> list[Task]:
    rows: list[tuple[int, re.Match[str]]] = []
    for line_no, content in enumerate(lines.contents):
        match = _TASK_LINE_RE.match(content)
        if match is not None:
            rows.append((line_no, match))
    if not rows:
        return []
    canonical = parse_tasks(lines.render())
    if len(canonical) != len(rows):
        raise DocPatchError("task.md 里有跨行的任务行（必须独占一行），无法定位改写位置", reason="format_mismatch")
    tasks: list[Task] = []
    for position, (line_no, match) in enumerate(rows):
        item = canonical[position]
        uid = _meta_dict(match.group("meta")).get("id") or f"T{position + 1}"
        title = match.group("title").strip()
        if item["task_uid"] != uid or item["title"] != title:
            raise DocPatchError(
                f"第 {line_no + 1} 行的任务（{title}）解析结果与 parse_tasks 不一致", reason="format_mismatch"
            )
        tasks.append(Task(
            index=position, line_no=line_no, uid=uid, title=title,
            section=item["design_section"], deps=tuple(item["deps"]),
            acceptance=tuple(item["test_cases"]), checkbox=match.group("mark"),
            prefix=match.string[: match.start("title")],
            body=match.string[match.end("title") : match.start("meta")],
            meta=match.group("meta"), tail=match.string[match.end("meta") :],
        ))
    return tasks


def parse(text: str) -> list[Task]:
    """解析出所有任务行（语义来自 ``parse_tasks``，另带行号与原始切片）。"""
    return _parse(_Lines.from_text(text))


def _load(text: str) -> tuple[_Lines, list[Task]]:
    lines = _Lines.from_text(text)
    return lines, _parse(lines)


def _pick(tasks: Sequence[Task], index: object, *, op: str) -> Task:
    if isinstance(index, bool) or not isinstance(index, int):
        raise DocPatchError(f"{op} 的任务序号必须是整数，收到 {index!r}", reason="index_not_int")
    if 0 <= index < len(tasks):
        return tasks[index]
    span = f"0..{len(tasks) - 1}" if tasks else "（文档里还没有任务行）"
    raise DocPatchError(
        f"{op} 的任务序号 {index} 越界：当前共 {len(tasks)} 条任务，有效范围 {span}", reason="index_out_of_range"
    )


def _insert_at(lines: _Lines, tasks: Sequence[Task], index: int, content: str) -> None:
    """把一行插到"第 index 条任务"的位置；``index == len(tasks)`` 时接在最后一条任务后面。"""
    if index < len(tasks):
        lines.contents.insert(tasks[index].line_no, content)
    elif tasks:
        lines.contents.insert(tasks[-1].line_no + 1, content)
    else:
        lines.contents.append(content)
