"""类型种类常量与多端口字段声明。"""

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
