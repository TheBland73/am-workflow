"""直跑路径写出来的 `task.md`（html 注释式）在 DocStore 解析下的现状。

端到端实跑（mock 供应商、8 阶段 5 门、`POST /runs` 直跑）产出的
`runs/<id>/artifacts/task.md` 是 `tasks` 节点写的格式：

    - [ ] 实现运行创建与快照接口 <!-- id: T1; deps: ; design-section: 4; … -->

而 `materialize_task_doc()`（plan-commit 路径）写的是另一种格式（编号行 + 缩进明细）。
两种格式都在仓库里跑，这里钉住"注释式也能解析出同样的字段"——`task_uid` / `deps` /
`design_section` / `test_cases` / `assignee` / `wave` / `status` 一个不少，
否则直跑 run 的漂移比对和段级重算会没有稳定 id 可用。
"""

from __future__ import annotations

import pathlib

from app.engine.doc_render import render_task_doc
from app.engine.doc_store import parse_tasks

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "task-doc-html-comment.md"


def test_comment_style_task_doc_parses_all_fields() -> None:
    views = parse_tasks(FIXTURE.read_text(encoding="utf-8"))
    assert [view["task_uid"] for view in views] == ["T1", "T2"]
    assert [view["title"] for view in views] == [
        "实现运行创建与快照接口",
        "实现事件总线与 SSE 推送",
    ]
    assert [view["design_section"] for view in views] == ["4", "3"]
    assert [view["test_cases"] for view in views] == [["TC-01"], ["TC-02"]]
    assert {view["assignee"] for view in views} == {"dev"}
    assert {view["wave"] for view in views} == {1}
    assert {view["status"] for view in views} == {"pending"}
    assert all(view["deps"] == [] for view in views)


def test_rendered_and_comment_styles_agree_on_uids_and_titles() -> None:
    """DocStore 渲染出来的正文，解析结果必须与注释式那条直跑 run 同构。"""
    rows = [
        {"task_uid": "T1", "title": "实现运行创建与快照接口", "design_section": "4"},
        {"task_uid": "T2", "title": "实现事件总线与 SSE 推送", "design_section": "3"},
    ]
    rendered = parse_tasks(render_task_doc(rows))
    from_fixture = parse_tasks(FIXTURE.read_text(encoding="utf-8"))
    assert [v["task_uid"] for v in rendered] == [v["task_uid"] for v in from_fixture]
    assert [v["title"] for v in rendered] == [v["title"] for v in from_fixture]
