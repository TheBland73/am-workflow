"""P1-3 验收标准 → 测试断言映射：解析、覆盖门禁与工件落盘。

建 run 的方式与 ``tests/test_verify_gates.py`` 一致：``init_db() + seed_defaults()``
走 conftest 指向的临时 sqlite / 临时 runs 目录，不碰仓库里的真实 runs。
"""
from __future__ import annotations

import json

import pytest

from app.artifacts import store
from app.db.base import init_db, session_scope
from app.db.models import Event, Node, Run, Workflow, new_run_id
from app.engine.acceptance import build_map, collect_test_names, parse_ac, run_map
from app.engine.runners import NodeContext, NodeFailureError
from app.engine.templates import seed_defaults


@pytest.fixture()
def run_ctx() -> tuple[str, int]:
    """造一条真实 run + verify 节点：events 表对 runs/nodes 都有外键。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text="验收映射")
        s.add(run)
        s.flush()
        node = Node(
            run_id=run.id,
            node_key="verify",
            type="VERIFY",
            name="验证测试",
            phase="execution",
            status="running",
        )
        s.add(node)
        s.flush()
        return run.id, node.id


def _ctx(run_id: str, node_id: int, **config) -> NodeContext:
    return NodeContext(
        run_id=run_id,
        node_id=node_id,
        node_key="verify",
        type="VERIFY",
        name="验证测试",
        phase="execution",
        config={"type_key": "verify.command", **config},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )


def _write_requirement(run_id: str, body: str) -> None:
    store.write_artifact(run_id, "requirement", body, status="approved")


def _write_tests(run_id: str, node_ids: list[str]) -> None:
    """把 pytest 节点 id 写成 test 工件正文（verify 结果里常见的形态）。"""
    lines = ["$ pytest", *[f"PASSED {node_id}" for node_id in node_ids]]
    store.write_artifact(run_id, "test", "\n".join(lines))


def test_parse_ac_recognises_ac_number_and_r_entry() -> None:
    """``AC-1`` / ``AC2`` 两种编号与 ``R1.1`` 编号条目都要认。"""
    text = (
        "## 验收标准\n"
        "- AC-1 登录成功返回 200\n"
        "- AC2 连续失败三次锁定\n"
        "- R1.1 列表分页每页 20 条\n"
    )

    entries = parse_ac(text)

    assert [item["id"] for item in entries] == ["AC-1", "AC-2", "R1.1"]
    assert all(item["gwt"] is False for item in entries)
    assert entries[0]["text"] == "AC-1 登录成功返回 200"


def test_parse_ac_attributes_gwt_to_r_section() -> None:
    """整数 R 标题只是容器：小节里的 GWT 各自成条，id 带小节前缀。"""
    text = (
        "### R3 搜索\n"
        "- 验收（Given/When/Then）\n"
        "  - Given 关键词，When 执行搜索，Then 返回匹配结果\n"
        "  - Given 无结果，When 执行搜索，Then 返回空列表\n"
    )

    entries = parse_ac(text)

    assert [item["id"] for item in entries] == ["R3.GWT-1", "R3.GWT-2"]
    assert all(item["gwt"] for item in entries)
    assert "返回空列表" in entries[1]["text"]


def test_parse_ac_falls_back_to_global_ac_ids_for_gwt() -> None:
    """没有 R 锚点的 GWT 退回全局 AC 编号，不与显式 AC 冲突。"""
    text = (
        "## 验收总览\n"
        "- AC-1 已登录\n"
        "- Given 已登录，When 访问 /me，Then 返回 200\n"
    )

    entries = parse_ac(text)

    assert [item["id"] for item in entries] == ["AC-1", "AC-2"]
    assert entries[1]["gwt"] is True


def test_parse_ac_without_criteria_fails_fatal() -> None:
    """一条都解析不到就硬失败，不返回空表当成功。"""
    with pytest.raises(NodeFailureError) as exc:
        parse_ac("# 需求\n这段文字没有编号条目，也没有验收结构。")

    assert "没有可解析的验收标准" in str(exc.value)
    assert exc.value.fatal is True


def test_collect_test_names_reads_events_and_unittest_output(run_ctx) -> None:
    """事件里的 pytest 节点、unittest verbose 与 cargo 风格都要收集。"""
    run_id, node_id = run_ctx
    with session_scope() as s:
        s.add(Event(
            run_id=run_id, seq=1, type="node_finished", node_id=node_id,
            payload_json={"command": "pytest", "output": "PASSED tests/test_ac1_a.py::test_ac1_a\n"},
        ))
        s.add(Event(
            run_id=run_id, seq=2, type="node_log", node_id=node_id,
            payload_json={
                "message": (
                    "test_login (tests.test_auth.TestLogin) ... ok\n"
                    "ok - test_cargo_case\n"
                    "Ran 2 tests in 0.010s\n"
                )
            },
        ))

    names = collect_test_names(run_id)

    assert names["tests/test_ac1_a.py::test_ac1_a"] == "event:node_finished#1"
    assert "tests.test_auth.TestLogin.test_login" in names
    assert "test_cargo_case" in names
    # 只有汇总行的 ``Ran 2 tests`` 不伪造条目。
    assert "Ran 2 tests in 0.010s" not in names


def test_build_map_finds_ac_id_in_test_file_docstring(run_ctx) -> None:
    """测试名不含 AC id 时，读文件正文里的 docstring/注释仍然能映射。"""
    run_id, _node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    (workspace / "tests").mkdir(parents=True, exist_ok=True)
    (workspace / "tests" / "test_login.py").write_text(
        '"""AC-7：登录失败三次锁定。"""\n\n\ndef test_lock():\n    assert True\n',
        encoding="utf-8",
    )

    mapping = build_map(
        run_id,
        "- AC-7 登录失败三次锁定\n",
        {"tests/test_login.py::test_lock": "tests/test_login.py"},
    )

    assert mapping["items"][0]["tests"] == ["tests/test_login.py::test_lock"]
    assert mapping["items"][0]["status"] == "covered"
    assert mapping["covered"] == 1 and mapping["missing"] == 0


@pytest.mark.asyncio
async def test_full_coverage_reports_ratio_and_writes_artifact(run_ctx) -> None:
    """全覆盖：summary 带 x/x，工件与 JSON 落盘都在。"""
    run_id, node_id = run_ctx
    _write_requirement(run_id, "- AC-1 登录\n- AC-2 退出\n")
    _write_tests(run_id, [
        "tests/test_ac1_login.py::test_ac1_login_ok",
        "tests/test_ac2_logout.py::test_ac2_logout_ok",
    ])

    result = await run_map(_ctx(run_id, node_id))

    assert "2/2 全覆盖" in result["summary"]
    assert "artifact acceptance_map v1" in result["summary"]
    assert result["map"]["covered"] == 2
    assert result["map"]["missing"] == 0
    assert result["artifact"]["kind"] == "acceptance_map"
    assert store.latest_artifact(run_id, "acceptance_map")["version"] == 1
    disk = store.artifacts_dir(run_id) / "acceptance_map.json"
    assert disk.is_file()
    data = json.loads(disk.read_text(encoding="utf-8"))
    assert [item["status"] for item in data["items"]] == ["covered", "covered"]


@pytest.mark.asyncio
async def test_missing_criteria_fail_and_artifact_stays_on_disk(run_ctx) -> None:
    """缺 2 条：抛 fatal，文案点名 AC id，工件先落盘便于排查。"""
    run_id, node_id = run_ctx
    _write_requirement(
        run_id,
        "- AC-1 登录\n- AC-2 退出\n- AC-3 改密\n- AC-4 删号\n",
    )
    _write_tests(run_id, [
        "tests/test_ac1_login.py::test_ac1_login_ok",
        "tests/test_ac2_logout.py::test_ac2_logout_ok",
    ])

    with pytest.raises(NodeFailureError) as exc:
        await run_map(_ctx(run_id, node_id))

    message = str(exc.value)
    assert "验收标准未映射到测试" in message
    assert "AC-3" in message and "AC-4" in message
    assert exc.value.fatal is True
    assert store.latest_artifact(run_id, "acceptance_map") is not None
    disk = store.artifacts_dir(run_id) / "acceptance_map.json"
    assert disk.is_file()
    data = json.loads(disk.read_text(encoding="utf-8"))
    missing = [item["ac_id"] for item in data["items"] if item["status"] == "missing"]
    assert missing == ["AC-3", "AC-4"]


@pytest.mark.asyncio
async def test_require_all_false_warns_instead_of_failing(run_ctx) -> None:
    """显式关闭 require_all：不抛错，但 summary 必须写「未强制全覆盖」。"""
    run_id, node_id = run_ctx
    _write_requirement(
        run_id,
        "- AC-1 登录\n- AC-2 退出\n- AC-3 改密\n- AC-4 删号\n",
    )
    _write_tests(run_id, [
        "tests/test_ac1_login.py::test_ac1_login_ok",
        "tests/test_ac2_logout.py::test_ac2_logout_ok",
    ])

    result = await run_map(_ctx(run_id, node_id, require_all=False))

    assert "未强制全覆盖" in result["summary"]
    assert "2/4" in result["summary"]
    assert result["map"]["missing"] == 2
    assert len(result["map"]["items"]) == 4


@pytest.mark.asyncio
async def test_run_map_without_requirement_fails_fatal(run_ctx) -> None:
    """没有 requirement 工件：先报缺工件，不进入解析。"""
    run_id, node_id = run_ctx

    with pytest.raises(NodeFailureError) as exc:
        await run_map(_ctx(run_id, node_id))

    assert "缺少 requirement 工件" in str(exc.value)
    assert exc.value.fatal is True
