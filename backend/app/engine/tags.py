"""调用标识：提示末尾的「末位指令标记」。

会议与确认点都在最后一次调用的提示末尾写 `【调用类型：x】`，Mock 供应商据此
路由回复（`backend/scripts/mock_provider.py`、`backend/tests/meeting_fakes.py`），
真实模型只当它是无害的尾注。

这个标记只由 kind 决定，没有任何依赖，所以放在引擎最底层：会议层与引擎层都从
这里取，引擎就不必为了一个 f-string 反向依赖 `app.meeting`（`tools/import_direction_guard.py`
把这条方向锁住）。实现逐字冻结——改一个字，Mock 供应商就可能认不出调用类型。
"""
from __future__ import annotations


def call_tag(kind: str) -> str:
    """调用标识。Mock 供应商按它路由；对真实模型无害。"""
    return f"【调用类型：{kind}】"
