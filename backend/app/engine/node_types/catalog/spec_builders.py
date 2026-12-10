"""内置类型调色板的规格片段构造：种类常量、端口与字段。"""

from __future__ import annotations

from typing import Any

KINDS: dict[str, str] = {
    "exec": "执行（有 attempt，可重试、可超时、可取消）",
    "wait": "等待（人工或定时，挂起后可恢复，不占执行槽）",
    "fanout": "扇出（一个实例展开成多个子实例）",
    "subflow": "子流程（复用另一份工作流定义）",
    "control": "控制（决定走哪条边，不做业务）",
    "group": "分组（只聚合状态，不执行）",
}

# 尚未实现的执行原语：给调色板隐藏、给分发层明确报错，而不是静默通过。
# 类型本身仍是 enabled（历史流程要能解析），只是不该出现在"新建节点"的选项里。
# timer / http / subflow / loop 已由 `node_types/dispatch.py` 末尾的实现接通；
# 这张表保留为空，后续新增原语仍应先登记在这里，避免"选得到、跑不了"。
PENDING_EXECUTORS: dict[str, str] = {}

def port(key: str, label: str, type_: str = "any", required: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "type": type_, "required": required}

def field(
    key: str,
    label: str,
    type_: str = "text",
    default: Any = None,
    required: bool = False,
    help_: str = "",
    options: list[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "key": key,
        "label": label,
        "type": type_,
        "default": default,
        "required": required,
        "help": help_,
    }
    if options:
        item["options"] = options
    return item

WEBHOOK_HINT = "http.request 与 notify.webhook 共用 http 原语，区别只在默认配置与界面分组。"
