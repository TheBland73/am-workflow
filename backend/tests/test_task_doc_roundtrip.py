"""渲染 → 解析的往返：文档必须能独立承载库里那几列，否则读路径反转没有依据。

W4 第 3 步要"读走文档、DB 退化为索引"。前提是 `PlanTask` 里会被读到的每一列
（id、标题、依赖、设计分节、验收条、角色）都能写进 `task.md` 再原样读回来。
这条用例把这个前提钉死：往返一致 + 二次渲染逐字节相同（幂等）+ 含逗号的验收条
不会被拆成两条（逗号在文档里换全角，条目数守恒）。
"""

from __future__ import annotations

import pytest

from app.engine.doc_render import render_task_doc
from app.engine.doc_store import parse_tasks

ROWS = [
    {
        "task_uid": "T1",
        "title": "实现运行创建与快照接口",
        "deps": [],
        "design_section": "4",
        "acceptance": ["TC-01", "TC-02"],
        "role_key": "dev_implementer",
    },
    {
        "task_uid": "T2",
        "title": "事件总线与 SSE 推送",
        "deps": ["T1"],
        "design_section": "3.1",
        "acceptance": ["断线重连 3 次不丢事件"],
        "role_key": "dev_implementer",
    },
]


def _comparable(views: list[dict]) -> list[dict]:
    """只比"文档该承载"的那几列；wave/status 是运行期字段，不进首渲染。"""
    return [
        {
            "task_uid": view["task_uid"],
            "title": view["title"],
            "deps": list(view["deps"]),
            "design_section": view["design_section"],
            "test_cases": list(view["test_cases"]),
            "assignee": view["assignee"],
        }
        for view in views
    ]


def test_render_then_parse_keeps_every_documented_column() -> None:
    doc = render_task_doc(ROWS)
    parsed = parse_tasks(doc)
    expected = [
        {
            "task_uid": row["task_uid"],
            "title": row["title"],
            "deps": list(row["deps"]),
            "design_section": row["design_section"],
            "test_cases": list(row["acceptance"]),
            "assignee": row["role_key"],
        }
        for row in ROWS
    ]
    assert _comparable(parsed) == expected


def test_render_is_idempotent_after_parse() -> None:
    first = render_task_doc(ROWS)
    again = render_task_doc(
        [
            {
                "task_uid": view["task_uid"],
                "title": view["title"],
                "deps": view["deps"],
                "design_section": view["design_section"],
                "acceptance": view["test_cases"],
                "role_key": view["assignee"],
            }
            for view in parse_tasks(first)
        ]
    )
    assert again == first


@pytest.mark.parametrize(
    ("acceptance", "expected"),
    [
        (["a,b"], ["a，b"]),
        (["a, b"], ["a，b"]),
        (["两处，逗号"], ["两处，逗号"]),
    ],
    ids=["ascii-comma", "ascii-comma-space", "fullwidth"],
)
def test_comma_in_acceptance_does_not_split_into_two(acceptance: list[str], expected: list[str]) -> None:
    """半角逗号在文档里换成全角：条目数守恒，但正文不是逐字节往返（有意为之）。"""
    doc = render_task_doc([{"task_uid": "T1", "title": "t", "acceptance": acceptance}])
    assert parse_tasks(doc)[0]["test_cases"] == expected
