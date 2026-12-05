"""验证门禁：有入口、能启动，才算「跑得起来」。

背景事故：流水线跑完只产出三个库文件、没有 main.py / __main__.py，
verify 只看单测退出码就发「验证通过、run finished」。这组用例锁住四条语义：

1. 声明了 ``entry`` 就必须真有这个文件，否则 ``NodeFailureError``；
2. 声明了 ``smoke`` 就必须真能启动，非零退出码即失败；
3. ``entry`` / ``smoke`` 都不声明时保持旧行为，但 summary 要标出
   「未配置入口/冒烟校验」——没有可运行性证据必须被下游看见；
4. 「0 测试」不再算跳过，只有「命令在当前环境不可用」才是环境性跳过。

建库方式与 ``tests/test_dispatch.py``、``tests/test_retry_budget.py`` 一致：
``init_db() + seed_defaults()`` 走 conftest 指向的临时 sqlite。
"""
from __future__ import annotations

import pytest

from app.artifacts.store import workspace_dir
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine.plan_commit import _infer_entry_point
from app.engine.runners import NodeContext, NodeFailureError, _run_verify
from app.engine.runners.dev import _is_dynamic_skip
from app.engine.templates import seed_defaults

#: 退出码 0 的「单元测试」（Toolbox 会把 python 前缀换成当前解释器）。
_PASS_CMD = 'python -c "print(1)"'
#: 退出码 3 的「冒烟启动」：代表产物能构建但起不来。
_FAIL_CMD = 'python -c "import sys; sys.exit(3)"'


@pytest.fixture()
def run_ctx() -> tuple[str, int]:
    """造一条真实的 run + verify 节点：events 表对 runs/nodes 都有外键。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text="verify 门禁")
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


@pytest.mark.asyncio
async def test_entry_missing_fails_verify(run_ctx):
    """单测全绿但入口文件不存在：不算完成，必须失败。"""
    run_id, node_id = run_ctx
    ctx = _ctx(run_id, node_id, command=_PASS_CMD, entry="todo_app/__main__.py")

    with pytest.raises(NodeFailureError) as exc:
        await _run_verify(ctx)

    message = str(exc.value)
    assert "缺少可运行入口" in message
    assert "todo_app/__main__.py" in message


@pytest.mark.asyncio
async def test_existing_entry_and_green_tests_pass(run_ctx):
    """入口真实存在 + 单测退出码 0：通过，且不带「未配置」后缀。"""
    run_id, node_id = run_ctx
    workspace = workspace_dir(run_id)
    (workspace / "todo_app").mkdir(parents=True, exist_ok=True)
    (workspace / "todo_app" / "__main__.py").write_text("print('hi')\n", encoding="utf-8")

    result = await _run_verify(
        _ctx(run_id, node_id, command=_PASS_CMD, entry="todo_app/__main__.py")
    )

    assert "验证通过" in result["summary"]
    assert "未配置" not in result["summary"]


@pytest.mark.asyncio
async def test_smoke_success_emits_and_passes(run_ctx):
    """冒烟能起来：记一条 info 日志后正常返回（emit 写库路径也要走通）。"""
    run_id, node_id = run_ctx
    result = await _run_verify(_ctx(run_id, node_id, command=_PASS_CMD, smoke=_PASS_CMD))

    assert "验证通过" in result["summary"]
    assert "未配置" not in result["summary"]


@pytest.mark.asyncio
async def test_smoke_failure_fails_verify(run_ctx):
    """冒烟启动非零退出：产物不可用，必须失败并带输出尾巴。"""
    run_id, node_id = run_ctx
    ctx = _ctx(run_id, node_id, command=_PASS_CMD, smoke=_FAIL_CMD)

    with pytest.raises(NodeFailureError) as exc:
        await _run_verify(ctx)

    message = str(exc.value)
    assert "冒烟启动失败" in message
    assert _FAIL_CMD in message


@pytest.mark.asyncio
async def test_no_entry_no_smoke_keeps_legacy_behaviour(run_ctx):
    """两个键都缺省：行为与改造前一致，只是 summary 要标出没有可运行性证据。"""
    run_id, node_id = run_ctx
    result = await _run_verify(_ctx(run_id, node_id, command=_PASS_CMD))

    assert "验证通过" in result["summary"]
    assert "（未配置入口/冒烟校验）" in result["summary"]


def test_dynamic_skip_no_longer_accepts_zero_tests():
    """「一个测试都没跑」是失败，不是跳过；环境缺命令仍然放行。"""
    assert _is_dynamic_skip("Ran 0 tests in 0.000s\n\nNO TESTS RAN") == ""
    assert _is_dynamic_skip("AssertionError: boom") == ""
    assert _is_dynamic_skip("'python' is not recognized as an internal command")
    assert _is_dynamic_skip("/bin/sh: 1: python: command not found")


def test_infer_entry_point_reads_paths_from_design_text():
    """plan_commit 的最低保障：只认 main.py / __main__.py 这类真实入口路径。"""
    assert _infer_entry_point("目录结构：\n```\ntodo_app/__main__.py\n```") == (
        "todo_app/__main__.py"
    )
    assert _infer_entry_point("启动方式：`main.py`") == "main.py"
    assert _infer_entry_point("先写 domain.py，再写 models.py") is None
    assert _infer_entry_point("") is None
