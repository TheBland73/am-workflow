"""把库里的计划行渲染成 task.md 正文——只在"文档还没出生"时用一次。

ADR 0003 把写权收给 DocStore 之后，task.md 的正文有两种来源：首次渲染（本模块）与后续
patch（:mod:`app.engine.doc_store`）。本模块是纯函数，不读库、不碰文件，渲染完交给
:class:`app.engine.doc_store_file.FileDocStore` 落盘，所以它必须和
:func:`app.engine.tasks.parse_tasks` 的元信息格式严格对齐：``- [ ] 标题 <!-- id: ...; ... -->``。

只渲染文档能表达的东西：id、标题、依赖、设计分节、验收条目、角色（→ assignee）。
描述与画布坐标不进文档（ADR 0003 决定 4：不可表达的结构留在库里），渲染时不做取舍判断。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

#: 文档开头。漂移检测只认任务行，这行纯粹给人看。
DOC_HEADER = "# 任务清单"

#: 元信息里会被 `parse_tasks` 当分隔符/注释边界的字符，写进去会把整行解析歪。
_META_RESERVED = (";", "<!--", "-->")

#: ``test-cases`` 用逗号分隔，所以正文里的逗号（连同它后面的空格）统一换全角，条目数不变。
_COMMA = re.compile(r"\s*,\s*")


def _flatten(text: Any) -> str:
    """压成一行：换行、制表符、连续空白都变单个空格，并去掉元信息保留字。"""
    out = " ".join(str(text or "").split())
    for token in _META_RESERVED:
        out = out.replace(token, " ")
    return " ".join(out.split())


def _attr(text: Any) -> str:
    """属性值再多一条规矩：逗号是全角，否则 ``test-cases: a,b`` 会被拆成两条。"""
    return _COMMA.sub("，", _flatten(text))


def _deps(deps: Iterable[Any]) -> str:
    """依赖 uid 列表 → ``T1, T3``。空列表就是空串（``parse_tasks`` 认）。"""
    seen: list[str] = []
    for dep in deps:
        uid = _flatten(dep)
        if uid and uid not in seen:
            seen.append(uid)
    return ", ".join(seen)


def render_task_line(row: Mapping[str, Any]) -> str:
    """一行任务。``row`` 的键：task_uid / title / deps / design_section / acceptance / role_key。"""
    uid = _flatten(row.get("task_uid"))
    title = _flatten(row.get("title")) or uid or "未命名任务"
    section = _flatten(row.get("design_section"))
    role = _flatten(row.get("role_key")) or "dev"
    acceptance = [_attr(item) for item in row.get("acceptance") or () if _attr(item)]
    meta = [
        f"id: {uid or 'T?'}",
        f"deps: {_deps(row.get('deps') or ())}",
    ]
    if section:
        meta.append(f"design-section: {section}")
    if acceptance:
        meta.append(f"test-cases: {', '.join(acceptance)}")
    meta.append(f"assignee: {role}")
    return f"- [ ] {title} <!-- {'; '.join(meta)} -->"


def render_task_doc(rows: Iterable[Mapping[str, Any]]) -> str:
    """整份 task.md：标题 + 每条任务一行 + 结尾换行，保证 DocStore 的 hash 稳定。"""
    lines = [DOC_HEADER, ""]
    lines.extend(render_task_line(row) for row in rows)
    return "\n".join(lines) + "\n"


__all__ = ["DOC_HEADER", "render_task_doc", "render_task_line"]
