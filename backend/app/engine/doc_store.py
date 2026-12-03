"""task.md 的唯一写者内核（ADR 0003）：八个 patch 操作 + 逆操作。

纯函数层：进去 ``str`` 出来 ``str``，不碰数据库、文件系统与 run 目录，落盘全部交给
doc_store_file；先做纯函数是因为"文档只由 patch 生成"这条约束只能靠穷举单测守住，
而穷举要求每次只喂一段字符串。
文档形态与 :func:`app.engine.tasks.parse_tasks` 一致::

    - [ ] 实现接口 <!-- id: T1; deps: ; design-section: 2; test-cases: TC-01;
          assignee: dev; wave: 0; status: pending; node-key: dev -->

``SetStatus`` 是执行态写回的那一个：它把 ``running`` / ``failed`` 这类勾选框画不出来的状态
写进 meta 的 ``status:``，同时让勾选框跟 ``done`` 对齐；``AddTask`` 一次写全八列，新行不需要
后续补列。

任务行之外（标题、说明、空行、换行风格）都是不透明文本。无损靠三件事：行模型（行内容 + 主换行 +
末尾布尔，CRLF 进 CRLF 出）、切片免疫（只替换要改的切片，其余字符一个不变）、解析器复用（语义一律
取自 ``parse_tasks``，行定位只用一条单行正则，对不上即报 format_mismatch，绝不带病改写）。
行模型与行定位在 :mod:`app.engine.doc_lines`：本模块顶到 600 行门禁后按 P2 惯例把它拆了出去，
这里只剩操作与内容指纹。
已知边界：原文档没有 ``deps:`` / ``test-cases:`` 键时，加过再撤销只清空值、不删键；任务行须独占一行。
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import ClassVar, Protocol

from app.engine.doc_lines import (
    _TASK_LINE_RE,
    DocPatchError,
    Task,
    _insert_at,
    _Lines,
    _load,
    _meta_dict,
    _parse,
    _pick,
)
from app.engine.doc_lines import (
    parse as parse,
)
from app.engine.tasks import parse_tasks as parse_tasks

#: ``SetStatus`` / ``AddTask`` 允许写入的状态取值。不另造词表：``pending`` / ``done`` 是
#: ``tasks.parse_tasks`` 从勾选框与 meta 读出的两种，其余六种是引擎已经在写的执行态
#: （``doc_read`` 原先的"库值优先"分支列的就是它们，``runners`` / ``node_actions`` 落库也用这些）。
TASK_STATUSES = (
    "pending", "running", "done", "failed", "skipped",
    "waiting_human", "blocked", "cancelled",
)


def content_hash(data: str | bytes) -> str:
    """内容指纹：sha256 前 16 位，与 ``am_contracts.versions.content_hash`` 同算法（不 import 它）。"""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()[:16]


class DocOp(Protocol):
    """patch 操作的形状（与 ``am_contracts.documents.DocOp`` 同名，输入是文档正文）。

    ``inverse`` 给撤销这一步的操作；八个操作目前全部可逆，故恒不为 ``None``（"不可逆"只留状态位）。
    """

    name: str

    def validate(self, text: str) -> None: ...

    def apply(self, text: str) -> str: ...

    def inverse(self, text: str) -> DocOp | None: ...


# 标题里的序号前缀：``3 ``、``3.1 ``、``(3)``、``第三章``——改标题时保留。
_ORDINAL_PREFIX = re.compile(
    r"^([0-9]+(?:\.[0-9]+)*[.、)．]?[ \t\u3000]+"
    r"|[（(][0-9]+(?:\.[0-9]+)*[)）][ \t\u3000]*"
    r"|第[0-9一二三四五六七八九十百零〇]+[章节步][ \t\u3000]*)"
)


def _meta_span(meta: str, key: str) -> tuple[int, int] | None:
    """找到 meta 里 ``key: value`` 的 value 在**原字符串**中的区间；键不存在返回 ``None``。

    只替换 value 那一段，别的键（连同它们的空格、顺序、``;`` 间隔）一个字节都不动——这是
    "只有一个键变"和"逆操作逐字节还原"的前提。
    """
    offset = 0
    for part in meta.split(";"):
        start, offset = offset, offset + len(part) + 1
        head, hit, value = part.partition(":")
        if not hit or head.strip().lower() != key:
            continue
        begin = start + len(head) + 1
        core = value.strip()
        if not core:
            return begin + len(value), begin + len(value)
        lead = len(value) - len(value.lstrip())
        return begin + lead, begin + lead + len(core)
    return None


def _set_meta(meta: str, key: str, value: str) -> str:
    """改一个 meta 键的值；键本来不在就按原文的 ``;`` 间隔风格追加到末尾。"""
    span = _meta_span(meta, key)
    if span is not None:
        return meta[: span[0]] + value + meta[span[1] :]
    separator = "; " if "; " in meta else ";"
    return f"{meta}{separator if meta else ''}{key}: {value}"


def _rewrite_list(meta: str, key: str, items: Sequence[str]) -> str:
    """写回一个逗号列表键，并沿用原值的逗号风格（``a,b`` 就继续不留空格）。"""
    old = _meta_dict(meta).get(key, "")
    return _set_meta(meta, key, (", " if "," not in old or ", " in old else ",").join(items))


def _check_title(title: str) -> None:
    if not title.strip():
        raise DocPatchError("任务标题不能为空", reason="empty_title")
    if "\n" in title or "\r" in title:
        raise DocPatchError("任务标题不能换行（任务行必须独占一行）", reason="title_reserved")
    if "<!--" in title or "-->" in title:
        raise DocPatchError("任务标题不能包含注释定界符 <!-- 与 -->", reason="title_reserved")


def _check_meta(value: str, *, what: str, reason: str, forbid_comma: bool = False) -> None:
    if "\n" in value or "\r" in value:
        raise DocPatchError(f"{what}不能换行", reason=reason)
    if ";" in value or "<!--" in value or "-->" in value:
        raise DocPatchError(f"{what}不能包含 ; 或 <!-- 与 -->（会破坏任务行的 meta）", reason=reason)
    if forbid_comma and "," in value:
        raise DocPatchError(f"{what}不能包含逗号（meta 以逗号分隔条目）", reason=reason)


def _check_status(status: str, *, op: str) -> None:
    """状态必须是白名单里的一个；拼写错误在写盘之前就报，绝不写进一份读不懂的文档。"""
    if status not in TASK_STATUSES:
        raise DocPatchError(
            f"{op} 不接受状态 {status!r}：只允许 {', '.join(TASK_STATUSES)}",
            reason="status_not_allowed",
        )


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for raw in items:
        item = raw.strip()
        if item and item not in out:
            out.append(item)
    return out


def _with_ordinal(old_title: str, new_title: str) -> str:
    """新标题没带序号时，沿用旧标题的序号前缀（``3 接口实现`` -> ``3 数据层``）。"""
    match = _ORDINAL_PREFIX.match(old_title)
    if match is None or _ORDINAL_PREFIX.match(new_title) is not None:
        return new_title
    return match.group(0) + new_title


def _reaches(deps_map: dict[str, tuple[str, ...]], start: str, target: str) -> bool:
    """``start`` 的依赖闭包里有没有 ``target``（加边前的成环判定）。"""
    seen: set[str] = set()
    stack = list(deps_map.get(start, ()))
    while stack:
        uid = stack.pop()
        if uid == target:
            return True
        if uid not in seen:
            seen.add(uid)
            stack.extend(deps_map.get(uid, ()))
    return False


def _next_uid(tasks: Sequence[Task]) -> str:
    existing = {task.uid for task in tasks}
    number = 1
    while f"T{number}" in existing:
        number += 1
    return f"T{number}"


@dataclass(frozen=True, slots=True)
class AddTask:
    """在 ``index`` 位置插入一条任务；``index == 任务数`` 表示追加到末尾。

    一次写全八列：``wave`` / ``status`` / ``node-key`` 的默认值对应"计划刚生成、还没跑"，
    老调用方只传前四个参数也得到一份完整文档行（不再有"缺列靠读侧回落"的行）。
    """

    index: int
    title: str
    section: str = ""
    acceptance: Sequence[str] = ()
    wave: int = 0
    status: str = "pending"
    node_key: str = ""

    name: ClassVar[str] = "AddTask"

    def validate(self, text: str) -> None:
        _check_title(self.title)
        _check_meta(self.section, what="分组名", reason="section_reserved")
        _check_meta(self.node_key, what="节点键", reason="node_key_reserved")
        if isinstance(self.wave, bool) or not isinstance(self.wave, int):
            raise DocPatchError(f"AddTask 的 wave 必须是整数，收到 {self.wave!r}", reason="wave_not_int")
        _check_status(self.status, op="AddTask")
        for item in self.acceptance:
            _check_meta(item, what="验收条", reason="acceptance_reserved", forbid_comma=True)
        _, tasks = _load(text)
        if self.index < 0 or self.index > len(tasks):
            raise DocPatchError(
                f"AddTask 的插入位置 {self.index} 越界：当前共 {len(tasks)} 条任务，有效范围 0..{len(tasks)}",
                reason="index_out_of_range",
            )

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        meta = (
            f"id: {_next_uid(tasks)}; deps: ; design-section: {self.section.strip()}; "
            f"test-cases: {', '.join(_dedupe(self.acceptance))}; assignee: dev; "
            f"wave: {self.wave}; status: {self.status}; node-key: {self.node_key.strip()}"
        )
        mark = "x" if self.status == "done" else " "
        _insert_at(lines, tasks, self.index, f"- [{mark}] {self.title.strip()} <!-- {meta} -->")
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return DeleteTask(self.index)


@dataclass(frozen=True, slots=True)
class DeleteTask:
    """删掉一条任务。被依赖的任务不许删——否则留下悬空 deps，逆操作也无从复原。"""

    index: int

    name: ClassVar[str] = "DeleteTask"

    def validate(self, text: str) -> None:
        _, tasks = _load(text)
        task = _pick(tasks, self.index, op="DeleteTask")
        dependents = [t.uid for t in tasks if task.uid in t.deps and t.uid != task.uid]
        if dependents:
            raise DocPatchError(
                f"任务 {task.uid}（{task.title}）被 {', '.join(dependents)} 依赖，先删依赖再删它",
                reason="task_has_dependents",
            )

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        del lines.contents[_pick(tasks, self.index, op="DeleteTask").line_no]
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="DeleteTask")
        return _RestoreLine(self.index, lines.contents[task.line_no])


@dataclass(frozen=True, slots=True)
class RenameTask:
    """改标题；旧标题的序号前缀（``3 ``）保留。"""

    index: int
    title: str

    name: ClassVar[str] = "RenameTask"

    def validate(self, text: str) -> None:
        _check_title(self.title)
        _pick(_load(text)[1], self.index, op="RenameTask")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="RenameTask")
        lines.contents[task.line_no] = task.render(title=_with_ordinal(task.title, self.title.strip()))
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return RenameTask(self.index, _pick(_load(text)[1], self.index, op="RenameTask").title)


@dataclass(frozen=True, slots=True)
class SetAcceptance:
    """整体替换验收条（``test-cases``）。空列表表示清空。"""

    index: int
    acceptance: Sequence[str]

    name: ClassVar[str] = "SetAcceptance"

    def validate(self, text: str) -> None:
        for item in self.acceptance:
            _check_meta(item, what="验收条", reason="acceptance_reserved", forbid_comma=True)
        _pick(_load(text)[1], self.index, op="SetAcceptance")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="SetAcceptance")
        meta = _rewrite_list(task.meta, "test-cases", _dedupe(self.acceptance))
        lines.contents[task.line_no] = task.render(meta=meta)
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        task = _pick(_load(text)[1], self.index, op="SetAcceptance")
        return SetAcceptance(self.index, task.acceptance)


@dataclass(frozen=True, slots=True)
class SetStatus:
    """把第 ``index`` 条任务的状态写进 meta 的 ``status:``，并同步勾选框。

    勾选框是 ``status`` 的投影：``done`` → ``[x]``，其余（``running`` / ``failed`` / …）→ ``[ ]``。
    两处必须一起改，否则"人看勾选框、程序看 meta"会出现两份互相打脸的状态。``inverse`` 用
    改前切片整体还原，连"原文档没有 ``status:`` 键"这种 legacy 行也能逐字节回到原样。
    """

    index: int
    status: str

    name: ClassVar[str] = "SetStatus"

    def validate(self, text: str) -> None:
        _check_meta(self.status, what="状态", reason="status_reserved", forbid_comma=True)
        _check_status(self.status, op="SetStatus")
        _pick(_load(text)[1], self.index, op="SetStatus")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="SetStatus")
        lines.contents[task.line_no] = task.render(
            meta=_set_meta(task.meta, "status", self.status),
            checkbox="x" if self.status == "done" else " ",
        )
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        task = _pick(_load(text)[1], self.index, op="SetStatus")
        return _RestoreStatus(self.index, task.meta, task.checkbox)


@dataclass(frozen=True, slots=True)
class AddDep:
    """给第 ``index`` 条任务加一条依赖，指向第 ``dep_index`` 条任务。"""

    index: int
    dep_index: int

    name: ClassVar[str] = "AddDep"

    def validate(self, text: str) -> None:
        _, tasks = _load(text)
        task = _pick(tasks, self.index, op="AddDep")
        dep = _pick(tasks, self.dep_index, op="AddDep")
        if task.uid == dep.uid:
            raise DocPatchError(f"任务 {task.uid} 不能依赖自己", reason="self_dependency")
        if dep.uid in task.deps:
            raise DocPatchError(f"任务 {task.uid} 已经依赖 {dep.uid}，不要重复添加", reason="duplicate_dependency")
        if _reaches({t.uid: t.deps for t in tasks}, dep.uid, task.uid):
            raise DocPatchError(f"加这条依赖会成环：{dep.uid} 已经（间接）依赖 {task.uid}", reason="dependency_cycle")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="AddDep")
        dep = _pick(tasks, self.dep_index, op="AddDep")
        lines.contents[task.line_no] = task.render(meta=_rewrite_list(task.meta, "deps", [*task.deps, dep.uid]))
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return _SetDeps(self.index, _pick(_load(text)[1], self.index, op="AddDep").deps)


@dataclass(frozen=True, slots=True)
class RemoveDep:
    """删掉第 ``index`` 条任务对第 ``dep_index`` 条任务的依赖。"""

    index: int
    dep_index: int

    name: ClassVar[str] = "RemoveDep"

    def validate(self, text: str) -> None:
        _, tasks = _load(text)
        task = _pick(tasks, self.index, op="RemoveDep")
        dep = _pick(tasks, self.dep_index, op="RemoveDep")
        if task.uid == dep.uid:
            raise DocPatchError(f"任务 {task.uid} 不会依赖自己", reason="self_dependency")
        if dep.uid not in task.deps:
            raise DocPatchError(f"任务 {task.uid} 没有依赖 {dep.uid}，无法删除", reason="dependency_not_found")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="RemoveDep")
        dep = _pick(tasks, self.dep_index, op="RemoveDep")
        meta = _rewrite_list(task.meta, "deps", [uid for uid in task.deps if uid != dep.uid])
        lines.contents[task.line_no] = task.render(meta=meta)
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return _SetDeps(self.index, _pick(_load(text)[1], self.index, op="RemoveDep").deps)


@dataclass(frozen=True, slots=True)
class MoveTask:
    """把第 ``index`` 条任务挪到第 ``to_index`` 位（其余任务相对顺序不变）。"""

    index: int
    to_index: int

    name: ClassVar[str] = "MoveTask"

    def validate(self, text: str) -> None:
        _, tasks = _load(text)
        task = _pick(tasks, self.index, op="MoveTask")
        if isinstance(self.to_index, bool) or not isinstance(self.to_index, int):
            raise DocPatchError(f"MoveTask 的目标位置必须是整数，收到 {self.to_index!r}", reason="index_not_int")
        if not 0 <= self.to_index < len(tasks):
            raise DocPatchError(
                f"MoveTask 的目标位置 {self.to_index} 越界：当前共 {len(tasks)} 条任务，"
                f"有效范围 0..{len(tasks) - 1}",
                reason="index_out_of_range",
            )
        if task.index == self.to_index:
            raise DocPatchError(f"任务 {task.uid} 已在第 {self.to_index} 位，移到自身位置是空操作", reason="noop_move")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        slots = [task.line_no for task in tasks]
        paired = [(slot, lines.contents[slot]) for slot in slots]
        paired.insert(self.to_index, paired.pop(self.index))
        for slot, (_, content) in zip(slots, paired, strict=True):
            lines.contents[slot] = content
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return MoveTask(self.to_index, self.index)


@dataclass(frozen=True, slots=True)
class _RestoreLine:
    """``DeleteTask`` 的逆操作：把删掉那行的原字节插回第 ``index`` 条任务的位置。"""

    index: int
    line: str

    name: ClassVar[str] = "_RestoreLine"

    def validate(self, text: str) -> None:
        _, tasks = _load(text)
        if not 0 <= self.index <= len(tasks):
            raise DocPatchError(f"_RestoreLine 的插入位置 {self.index} 越界", reason="index_out_of_range")
        if _TASK_LINE_RE.match(self.line) is None:
            raise DocPatchError("要还原的不是一行任务行", reason="format_mismatch")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        _insert_at(lines, tasks, self.index, self.line)
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return DeleteTask(self.index)


@dataclass(frozen=True, slots=True)
class _RestoreStatus:
    """``SetStatus`` 的逆操作：把 meta 与勾选框整体写回改前的切片。

    比"再写一次旧状态"更强：原行没有 ``status:`` 键时，语义逆操作会补出一个键，逐字节
    往返就断了；整体还原切片不受键在不在的影响。
    """

    index: int
    meta: str
    checkbox: str

    name: ClassVar[str] = "_RestoreStatus"

    def validate(self, text: str) -> None:
        _pick(_load(text)[1], self.index, op="_RestoreStatus")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="_RestoreStatus")
        lines.contents[task.line_no] = task.render(meta=self.meta, checkbox=self.checkbox)
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        task = _pick(_load(text)[1], self.index, op="_RestoreStatus")
        return _RestoreStatus(self.index, task.meta, task.checkbox)


@dataclass(frozen=True, slots=True)
class _SetDeps:
    """``AddDep`` / ``RemoveDep`` 的逆操作：整体写回依赖列表，不受下标漂移影响。"""

    index: int
    deps: Sequence[str]

    name: ClassVar[str] = "_SetDeps"

    def validate(self, text: str) -> None:
        _pick(_load(text)[1], self.index, op="_SetDeps")

    def apply(self, text: str) -> str:
        lines, tasks = _load(text)
        task = _pick(tasks, self.index, op="_SetDeps")
        lines.contents[task.line_no] = task.render(meta=_rewrite_list(task.meta, "deps", list(self.deps)))
        return lines.render()

    def inverse(self, text: str) -> DocOp | None:
        return _SetDeps(self.index, _pick(_load(text)[1], self.index, op="_SetDeps").deps)


def apply_all(text: str, ops: Iterable[DocOp]) -> tuple[str, list[DocOp]]:
    """顺序应用一串操作，返回 ``(新正文, 逆操作列表)``；撤销请按 ``reversed`` 逐条来。"""
    current = text
    inverses: list[DocOp] = []
    for op in ops:
        op.validate(current)
        inverse = op.inverse(current)
        current = op.apply(current)
        if inverse is not None:
            inverses.append(inverse)
    return current, inverses


@dataclass(frozen=True, slots=True)
class Segment:
    """一个 ``design-section`` 的指纹。字段与 ``am_contracts.documents.Segment`` 对齐。"""

    key: str
    deps: tuple[str, ...] = ()
    inputs_hash: str = ""
    body_hash: str = ""


def segments(text: str) -> list[Segment]:
    """按 ``design-section`` 分段算指纹。

    ``body_hash`` 只覆盖本段任务行；``inputs_hash`` 只覆盖跨段依赖的段键。于是"只改某段文字"只会
    让那一段的 ``body_hash`` 变，"只加一条跨段依赖"只会让相关段的 ``inputs_hash`` 变——快照冻结
    判断"哪些段失效了"要的就是这个粒度。
    """
    lines = _Lines.from_text(text)
    tasks = _parse(lines)
    order: list[str] = []
    grouped: dict[str, list[Task]] = {}
    for task in tasks:
        if task.section_key not in grouped:
            grouped[task.section_key] = []
            order.append(task.section_key)
        grouped[task.section_key].append(task)
    section_of = {task.uid: task.section_key for task in tasks}
    out: list[Segment] = []
    for key in order:
        members = grouped[key]
        deps = sorted({section_of[dep] for task in members for dep in task.deps
                       if dep in section_of and section_of[dep] != key})
        out.append(Segment(
            key=key,
            deps=tuple(deps),
            inputs_hash=content_hash("\n".join(deps)),
            body_hash=content_hash("\n".join(lines.contents[task.line_no] for task in members)),
        ))
    return out
