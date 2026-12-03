"""把库里的计划行渲染成 task.md 正文——只在"文档还没出生"时用一次。

ADR 0003 把写权收给 DocStore 之后，task.md 的正文有两种来源：首次渲染（本模块）与后续
patch（:mod:`app.engine.doc_store`）。本模块是纯函数，不读库、不碰文件，渲染完交给
:class:`app.engine.doc_store_file.FileDocStore` 落盘，所以它必须和
:func:`app.engine.tasks.parse_tasks` 的元信息格式严格对齐：``- [ ] 标题 <!-- id: ...; ... -->``。

W4 第 3 步把执行态也搬进文档：一行里按固定顺序写 ``id; deps; design-section; test-cases;
assignee; wave; status; node-key``。前六列是计划期就定下的内容，后两列（``status`` /
``node-key``）原先只能留在库里，读路径因此没法整行交给文档；现在它们有位置了，
``app.engine.doc_read.task_rows`` 才有「文档有这行就整行信文档」的依据。

勾选框与 ``status`` 同步：``status: done`` 渲染成 ``- [x]``，其余一律 ``- [ ]``，于是
「人手动勾掉」与「meta 写 done」不会互相打脸。空值照写（``design-section: ``、
``test-cases: ``、``node-key: ``），列数固定，解析器读回空串再回落默认值。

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


def _role(row: Mapping[str, Any]) -> str:
    """角色键：``role_key``（PlanTask/旧行）优先，其次 ``assignee``（文档行），兜底 dev。"""
    return _flatten(row.get("role_key") or row.get("assignee")) or "dev"


def _acceptance(row: Mapping[str, Any]) -> list[str]:
    """验收条目：``acceptance``（PlanTask）与 ``test_cases``（解析出来的文档行）都认。"""
    raw = row.get("acceptance")
    if raw is None:
        raw = row.get("test_cases")
    items = [raw] if isinstance(raw, str) else list(raw or ())
    return [_attr(item) for item in items if _attr(item)]


def _int(value: Any) -> int:
    """``wave`` 只看整数；非数字/缺失一律 0（``parse_tasks`` 读回 0，读侧再回落库）。"""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def render_task_line(row: Mapping[str, Any]) -> str:
    """一行任务，八列固定顺序、缺值也留位。

    ``row`` 的键：task_uid / title / deps / design_section / acceptance（或 test_cases）/
    role_key（或 assignee）/ wave / status / node_key。
    """
    uid = _flatten(row.get("task_uid"))
    title = _flatten(row.get("title")) or uid or "未命名任务"
    section = _flatten(row.get("design_section"))
    role = _role(row)
    acceptance = _acceptance(row)
    status = _flatten(row.get("status")) or "pending"
    meta = [
        f"id: {uid or 'T?'}",
        f"deps: {_deps(row.get('deps') or ())}",
        f"design-section: {section}",
        f"test-cases: {', '.join(acceptance)}",
        f"assignee: {role}",
        f"wave: {_int(row.get('wave'))}",
        f"status: {status}",
        f"node-key: {_flatten(row.get('node_key'))}",
    ]
    mark = "x" if status == "done" else " "
    return f"- [{mark}] {title} <!-- {'; '.join(meta)} -->"


def render_task_doc(rows: Iterable[Mapping[str, Any]]) -> str:
    """整份 task.md：标题 + 每条任务一行 + 结尾换行，保证 DocStore 的 hash 稳定。"""
    lines = [DOC_HEADER, ""]
    lines.extend(render_task_line(row) for row in rows)
    return "\n".join(lines) + "\n"


__all__ = ["DOC_HEADER", "render_task_doc", "render_task_line"]
