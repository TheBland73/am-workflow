"""计划图的规范文档（P0-4 / `docs/adr/0007-图的唯一真相.md`）。

`plan_graphs.document` 是图的唯一真相，`plan_nodes` / `plan_edges` 是它的物化投影。
写入口只有 :func:`app.graph.document.save_document`。

放在 `app/graph/` 而不是 `app/engine/`：这是**持久化形状**，不是执行逻辑——`engine` 里
`type_key` 字面量那条漂移指标（P2 的收敛信号）不该被一个 schema 模块抬高；依赖方向也
更干净：`api` / `engine` 都往上依赖它，它只依赖 `am_contracts` 与 DB 模型。
"""
from app.graph.document import (
    EDGE_FIELDS,
    EDGE_KINDS,
    FORWARD_KINDS,
    GRAPH_DOC_VERSION,
    MODE_DOC,
    MODE_ENV,
    MODE_ROWS,
    MODES,
    NODE_FIELDS,
    GraphDocError,
    empty_document,
    fingerprint,
    from_rows,
    load_document,
    mode,
    mutate_document,
    normalize,
    save_document,
    to_rows,
    validate,
)

__all__ = [
    "EDGE_FIELDS",
    "EDGE_KINDS",
    "FORWARD_KINDS",
    "GRAPH_DOC_VERSION",
    "MODES",
    "MODE_DOC",
    "MODE_ENV",
    "MODE_ROWS",
    "NODE_FIELDS",
    "GraphDocError",
    "empty_document",
    "fingerprint",
    "from_rows",
    "load_document",
    "mode",
    "mutate_document",
    "normalize",
    "save_document",
    "to_rows",
    "validate",
]
