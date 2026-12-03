"""`render_task_doc` 写全八列：task.md 是任务表的唯一事实源（W4 第 3 步）。

读入口 `doc_read.task_rows()` 现在整行信文档，渲染器就必须把八列都写出来——少写一列，
那一列就只能靠库兜底，文档也就谈不上"事实源"。这组用例钉住四件事：

- 每行都是注释式单行，八列按固定顺序排开，空值也留位（`design-section: ` / `node-key: `）；
- 写出去的文档能被 `parse_tasks` 原样读回，再渲染一次字节不变（往返 stable）；
- 勾选框只是 `status` 的投影：`done` → `[x]`，其余 → `[ ]`；
- meta 里的 `status:` 比勾选框优先（勾选框画不出 running/failed）。
"""

from __future__ import annotations

from app.engine.doc_render import render_task_doc
from app.engine.tasks import parse_tasks

COLUMNS = (
    "id", "deps", "design-section", "test-cases", "assignee", "wave", "status", "node-key",
)

ROWS = [
    {
        "task_uid": "T1",
        "title": "搭出编排骨架",
        "deps": [],
        "design_section": "3.1",
        "test_cases": ["TC-01", "TC-02"],
        "role_key": "dev",
        "wave": 1,
        "status": "pending",
        "node_key": "dev",
    },
    {
        "task_uid": "T2",
        "title": "接上任务面板",
        "deps": ["T1"],
        "design_section": "3.2",
        "test_cases": ["TC-03"],
        "role_key": "qa",
        "wave": 2,
        "status": "running",
        "node_key": "",
    },
    {
        "task_uid": "T3",
        "title": "补验收清单",
        "deps": ["T1", "T2"],
        "design_section": "",
        "test_cases": [],
        "role_key": "dev",
        "wave": 3,
        "status": "done",
        "node_key": "dev",
    },
]

FIRST_LINE = (
    "- [ ] 搭出编排骨架 <!-- id: T1; deps: ; design-section: 3.1; test-cases: TC-01, TC-02; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->"
)
LAST_LINE = (
    "- [x] 补验收清单 <!-- id: T3; deps: T1, T2; design-section: ; test-cases: ; "
    "assignee: dev; wave: 3; status: done; node-key: dev -->"
)


def test_every_line_carries_all_eight_columns_in_order():
    body = render_task_doc(ROWS)
    lines = [line for line in body.splitlines() if line.startswith("- [")]

    assert lines[0] == FIRST_LINE
    assert lines[-1] == LAST_LINE
    for line in lines:
        positions = [line.index(f"{name}: ") for name in COLUMNS]
        assert positions == sorted(positions), f"列顺序被改动：{line}"
        assert line.count("<!--") == 1 and line.endswith("-->")


def test_empty_columns_still_hold_their_slot():
    body = render_task_doc([ROWS[2]])

    assert "design-section: ;" in body
    assert "test-cases: ;" in body
    assert "assignee: dev;" in body


def test_rendered_document_round_trips_through_parse_tasks():
    body = render_task_doc(ROWS)
    parsed = parse_tasks(body)

    assert len(parsed) == len(ROWS)
    for row, read in zip(ROWS, parsed, strict=True):
        assert read["task_uid"] == row["task_uid"]
        assert read["title"] == row["title"]
        assert read["deps"] == row["deps"]
        assert (read["design_section"] or "") == row["design_section"]
        assert read["test_cases"] == row["test_cases"]
        assert read["assignee"] == row["role_key"]
        assert read["wave"] == row["wave"]
        assert read["status"] == row["status"]
        # 文档没写 node-key 的行读回空串，由读入口回落库；这不是丢信息
        assert read["node_key"] == row["node_key"]

    again = [
        {
            "task_uid": read["task_uid"],
            "title": read["title"],
            "deps": read["deps"],
            "design_section": read["design_section"] or "",
            "acceptance": read["test_cases"],
            "role_key": read["assignee"],
            "wave": read["wave"],
            "status": read["status"],
            "node_key": read["node_key"],
        }
        for read in parsed
    ]
    assert render_task_doc(again) == body, "往返再渲染必须字节一致"


def test_checkbox_tracks_status_and_keeps_execution_states():
    body = render_task_doc(ROWS)
    lines = [
        line for line in body.splitlines()
        if line.startswith("- [")
    ]
    marks = [line[3] for line in lines]

    assert marks == [" ", " ", "x"], "只有 done 才勾上"
    assert "status: running" in lines[1], "running 没有勾选框可画，写在 meta 里"
    assert "status: pending" in lines[0]


def test_meta_status_beats_the_checkbox():
    """手改文档时，`status:` 才是那一列；`[x]` 只是渲染器画的投影。"""
    body = (
        "# 任务清单\n\n"
        "- [x] 界面上被勾了但状态还写着待办 <!-- id: T1; deps: ; design-section: ; "
        "test-cases: ; assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
        "- [ ] 没有勾选框的执行态 <!-- id: T2; deps: T1; design-section: ; "
        "test-cases: ; assignee: dev; wave: 2; status: running; node-key: dev -->\n"
        "- [x] 老格式没有 status <!-- id: T3; deps: T2; design-section: ; "
        "test-cases: ; assignee: dev; wave: 3 -->\n"
    )

    assert [task["status"] for task in parse_tasks(body)] == ["pending", "running", "done"]
