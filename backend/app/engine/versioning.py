"""定义版本的指纹计算。

编排（plan）发布成运行时会把「任务集 + DAG」冻结进 `plan_snapshots`，并用 sha256 指纹绑定到
`runs.definition_hash`。冻结与回填必须用同一个算法，否则历史数据永远对不上，因此集中在这里。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def definition_hash(tasks: Any, dag: Any) -> str:
    """返回 (tasks, dag) 的稳定 sha256。

    - `sort_keys=True`：字典列顺序不影响指纹（JSON 列在不同版本 SQLite 里顺序可能不同）；
    - `separators=(",", ":")`：去空白，避免序列化风格差异；
    - `ensure_ascii=False`：中文标题按 UTF-8 编码，与文件里看到的一致。
    """
    payload = json.dumps(
        {"tasks": tasks, "dag": dag},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
