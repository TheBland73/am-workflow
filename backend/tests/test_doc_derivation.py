"""文档是派生物：任务行只有一种格式、只有一次渲染（P2-3 取代漂移比对）。

P2-3 之前这里放的是 ``test_doc_drift.py``——它守的是「文档 / ``PlanTask`` / ``Task`` 三方比对，
差异要报出来」。那套比对把「两份状态必须对齐」当成运行前提，作业书 §5.5 T6 判它不成立：
文档只从真相派生一次，另一侧只生成不回写，所以**不需要**一致性维护器，差异也不该由工具盯着。

替换后的守卫只钉三件事，全部是单向的：

1. **一种格式**：``render_task_doc`` 写出来的行，``parse_tasks`` 读回来还是同一张表；
   ``doc_lines.parse``（patch 用的切片层）与 ``parse_tasks``（读路径层）对同一条任务行给
   同样的 uid/标题——两层解析不许各自解释。
2. **一次渲染**：同一批行渲染两次逐字节相同；``render → parse → render`` 不再变，
   说明"第二次渲染"不存在，谁也不会把文档改写成另一个样子。
3. **一个方向**：文档说了算的地方（标题改名夹具）不回写库；库里多出来的行不会在解析侧
   凭空变成文档行。旧比对器盯的那些"差异"，在这里就是**正常状态**。

夹具仍是 ``specs/fixtures/doc-drift/``（三份任务文档 + 一份 db.json）：它们当初就是为
比对器造的，现在改当"格式样本"用，不再需要另造一套。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.engine.doc_lines import parse as parse_lines
from app.engine.doc_render import DOC_HEADER, render_task_doc, render_task_line
from app.engine.tasks import parse_tasks

FIXTURES = Path(__file__).resolve().parents[2] / "specs" / "fixtures" / "doc-drift"

#: 一份计划行的最小样本：``materialize_task_doc`` 交给渲染器的就是这六列（+ 运行期三列）。
ROWS = [
    {
        "task_uid": "T1",
        "title": "实现登录",
        "deps": [],
        "design_section": "2.1",
        "acceptance": ["TC-01"],
        "role_key": "dev",
        "wave": 1,
        "status": "pending",
        "node_key": "N1",
    },
    {
        "task_uid": "T2",
        "title": "实现登出",
        "deps": ["T1"],
        "design_section": "2.2",
        "acceptance": ["TC-02", "TC-03"],
        "role_key": "dev",
        "wave": 2,
        "status": "done",
        "node_key": "N2",
    },
]


def _doc(name: str) -> str:
    return (FIXTURES / name / "task.md").read_text(encoding="utf-8")


def _db(name: str) -> dict:
    return json.loads((FIXTURES / name / "db.json").read_text(encoding="utf-8"))


def test_render_is_the_only_format_the_parser_reads() -> None:
    """八列逐个往返相等：渲染与解析是同一张表的两面，没有第二套写法。"""
    parsed = parse_tasks(render_task_doc(ROWS))

    assert [item["task_uid"] for item in parsed] == ["T1", "T2"]
    assert [item["title"] for item in parsed] == ["实现登录", "实现登出"]
    assert [item["deps"] for item in parsed] == [[], ["T1"]]
    assert [item["design_section"] for item in parsed] == ["2.1", "2.2"]
    assert [item["test_cases"] for item in parsed] == [["TC-01"], ["TC-02", "TC-03"]]
    assert [item["assignee"] for item in parsed] == ["dev", "dev"]
    assert [item["wave"] for item in parsed] == [1, 2]
    assert [item["status"] for item in parsed] == ["pending", "done"]
    assert [item["node_key"] for item in parsed] == ["N1", "N2"]


def test_render_is_deterministic_so_one_render_is_enough() -> None:
    """同一批行渲染两次逐字节相同；开头是固定标题、结尾只有单个换行（hash 才稳定）。"""
    first = render_task_doc(ROWS)

    assert first == render_task_doc(ROWS)
    assert first.startswith(DOC_HEADER + "\n\n")
    assert first.endswith("-->\n") and not first.endswith("\n\n\n")


def test_render_parse_render_is_byte_stable() -> None:
    """``render → parse → render`` 不变：解析出来的行再渲染一次，还是一个字节都不差。"""
    once = render_task_doc(ROWS)

    assert render_task_doc(parse_tasks(once)) == once


def test_line_model_and_task_parser_agree_on_every_fixture() -> None:
    """切片层（patch 用）与读路径层对同一条任务行给出同样的 uid 与标题。"""
    for name in ("consistent", "renamed", "db-extra"):
        text = _doc(name)
        sliced = [(task.uid, task.title) for task in parse_lines(text)]
        parsed = [(item["task_uid"], item["title"]) for item in parse_tasks(text)]
        assert sliced == parsed, name
        assert sliced, f"{name} 夹具里应当至少有一条任务行"


def test_document_title_wins_when_document_and_plan_disagree() -> None:
    """改名的夹具：文档说「实现账号登录」、库里说「实现登录」——文档说话，且不回写。"""
    document = _doc("renamed")
    plan_titles = {row["task_uid"]: row["title"] for row in _db("renamed")["plan_tasks"]}

    assert parse_tasks(document)[0]["title"] == "实现账号登录"
    assert plan_titles["T1"] == "实现登录"
    assert parse_tasks(document)[0]["title"] != plan_titles["T1"]
    # 再渲染一次也不会把文档"纠正"成库里的标题：派生只发生在生成那一刻。
    assert "实现账号登录" in render_task_doc(parse_tasks(document))
    assert "实现登录 <!-- id: T1;" not in render_task_doc(parse_tasks(document))


def test_plan_side_rows_never_appear_in_the_document_by_themselves() -> None:
    """库里多一条任务行，文档里不会凭空长出这一行；文档只说自己写了什么。"""
    document = _doc("db-extra")
    plan_rows = _db("db-extra")["plan_tasks"]

    assert [item["task_uid"] for item in parse_tasks(document)] == ["T1"]
    assert [row["task_uid"] for row in plan_rows] == ["T1", "T2"]
    # 反过来，用计划行渲染一次会得到两条——"生成"只在这一刻发生，之后谁也不补写。
    assert [item["task_uid"] for item in parse_tasks(render_task_doc(plan_rows))] == ["T1", "T2"]


def test_acceptance_commas_are_escaped_without_changing_item_count() -> None:
    """验收条目里的半角逗号换全角，条目数不变：`test-cases` 只按半角逗号切。"""
    row = {
        "task_uid": "T1",
        "title": "实现检索",
        "acceptance": ["TC-01, TC-02", "TC-03"],
    }

    line = render_task_line(row)

    assert "test-cases: TC-01，TC-02, TC-03;" in line
    assert parse_tasks(render_task_doc([row]))[0]["test_cases"] == ["TC-01，TC-02", "TC-03"]


def test_every_column_keeps_a_placeholder_when_empty() -> None:
    """空值照写、列数固定：解析器读回空串后按默认值回落，而不是"这一列不见了"。"""
    line = render_task_line({"task_uid": "T1", "title": "只有标题"})

    assert line.startswith("- [ ] 只有标题 <!-- id: T1; deps: ; design-section: ; test-cases: ")
    assert line.endswith("assignee: dev; wave: 0; status: pending; node-key:  -->")

    parsed = parse_tasks(render_task_doc([{"task_uid": "T1", "title": "只有标题"}]))[0]
    assert parsed["assignee"] == "dev"
    assert parsed["status"] == "pending"
    assert parsed["wave"] == 0
    assert parsed["node_key"] == ""
    assert parsed["test_cases"] == []
    assert parsed["design_section"] is None


def test_plan_order_decides_document_order_and_empty_plan_renders_header_only() -> None:
    """顺序只由调用方给的次决定（按 ``order_index`` 排）；没有任务就只写标题，不写空行正文。"""
    rows = [
        {"task_uid": "T3", "title": "第三", "deps": []},
        {"task_uid": "T1", "title": "第一", "deps": []},
    ]

    assert [item["task_uid"] for item in parse_tasks(render_task_doc(rows))] == ["T3", "T1"]
    assert render_task_doc([]) == DOC_HEADER + "\n\n"
    assert parse_tasks(render_task_doc([])) == []
