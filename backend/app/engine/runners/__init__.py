"""节点运行时：按节点类型执行（设计规格 §5.2、§5.6、§5.7）。

拆分后的分工（私有函数也全部再导出：`node_types/dispatch.py` 通过
`from app.engine import runners as runners_mod` 再取 `runners_mod._run_dev` 这类属性，
`backend/tests/test_dispatch.py:129/144/145` 也把补丁打在包属性上）：

- ``base.py``        ``NodeContext``/``NodeFailureError``/失败分类/教训/产物查询；
- ``task_io.py``     模板、产物正文、输入产物、任务行读写；
- ``dispatch.py``    ``execute_node`` 转给 ``node_types.dispatch``；
- ``docs_agent.py``  文档类 Agent；
- ``dev.py``         开发类 Agent 与 ``ROLE_INTENT``；
- ``verify.py``      校验类 Agent；
- ``review.py``      评审类 Agent；
- ``taskgraph.py``   扇出：任务图展开。
"""

from __future__ import annotations

from app.engine.agent_loop import run_agent as run_agent
from app.llm.pool import pool as pool

from .base import (
    DEFAULT_INPUTS,
    NodeContext,
    NodeFailure,
    NodeFailureError,
    classify_failure,
    latest_artifact_info,
    lesson_for,
)
from .dev import (
    _COMMAND_MISSING_MARKERS,
    _NO_TESTS_MARKERS,
    ROLE_INTENT,
    _is_dynamic_skip,
    _run_dev,
)
from .dispatch import execute_node
from .docs_agent import _run_doc_agent
from .review import _REVIEW_SYSTEM, _run_review
from .task_io import (
    _agent_template,
    _artifact_body,
    _input_artifacts,
    _mark_task,
    _task_row,
)
from .taskgraph import _run_taskgraph, _taskgraph_expand, _taskgraph_parse
from .verify import _SKIP_DIRS, _TEXT_SUFFIXES, _run_verify, _workspace_digest

__all__ = [
    "DEFAULT_INPUTS",
    "ROLE_INTENT",
    "_COMMAND_MISSING_MARKERS",
    "_NO_TESTS_MARKERS",
    "_REVIEW_SYSTEM",
    "_SKIP_DIRS",
    "_TEXT_SUFFIXES",
    "NodeContext",
    "NodeFailure",
    "NodeFailureError",
    "_agent_template",
    "_artifact_body",
    "_input_artifacts",
    "_is_dynamic_skip",
    "_mark_task",
    "_run_dev",
    "_run_doc_agent",
    "_run_review",
    "_run_taskgraph",
    "_run_verify",
    "_task_row",
    "_taskgraph_expand",
    "_taskgraph_parse",
    "_workspace_digest",
    "classify_failure",
    "execute_node",
    "latest_artifact_info",
    "lesson_for",
    "pool",
    "run_agent",
]
