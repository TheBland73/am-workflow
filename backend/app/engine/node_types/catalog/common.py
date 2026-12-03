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

# 尚未实现的执行原语：给调色板隐藏、给分发层明确报错，而不是静默通过。
# 类型仍是 enabled（历史流程要能解析），只是不该出现在"新建节点"的选项里。
PENDING_EXECUTORS: dict[str, str] = {
    "timer": "定时等待",
    "http": "外部调用",
    "subflow": "子流程",
}

# 上面三条是长期决定（P-01），不是待排期的空白：值只放给人看的短名，
# 理由和下一步记在这里，模板作者照这张表判断"能不能用"。
#   timer   —— 等整图接管（W5-03）之后做：需要调度器支持"到点唤醒"，否则只能轮询。
#   http    —— 长期不给：出网策略、超时与凭据三件事都没有归属，做了比没有更糟。
#   subflow —— 值得做，但要落在 `plan_compile` 的编译期展开，不在分派层。
# `loop` 已实现（见 `node_types/dispatch.py` 末尾），所以不在表里。

# loop 的终止判据：轮数预算。默认值与 `loop.until` 的 config 默认保持一致，
# 上限防住"模板作者把 max_rounds 写成极大值，把一张图钉死在一个节点上"。
LOOP_DEFAULT_MAX_ROUNDS = 3
LOOP_MAX_ROUNDS_CAP = 50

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
