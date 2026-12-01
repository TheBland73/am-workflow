"""文档即事实源的契约。

决策（ADR-0001）：**文档是唯一事实源，DB 只是索引。**

由此产生的硬约束，全部体现在这里的类型上：
1. 任何变更必须表达为 ``DocOp``，经 ``DocStore`` 施加；
2. ``DocOp`` 必须可逆（撤销栈、审计、失败回滚都靠它）；
3. ``Document`` 带 ``version``，写入必须带 expected_version（乐观锁）；
4. ``Segment`` 让结构性工件可以段级重算，而不必整篇重生成。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

__all__ = ["DocOp", "DocPatchError", "Document", "Segment"]


class DocPatchError(ValueError):
    """文档编辑不合法（版本冲突、op 前置条件不满足、结构破坏）。"""


@dataclass(frozen=True, slots=True)
class Segment:
    """工件的一个可独立重算的段（design 的 §章节、task 的 task 行）。

    ``inputs_hash`` 未变即证明「这段的上游没动」，据此才能安全继承旧文本。
    这是「前半部分没问题」从假设变成结论的唯一依据。
    """

    key: str
    deps: tuple[str, ...] = ()
    inputs_hash: str = ""
    body_hash: str = ""


@dataclass(frozen=True, slots=True)
class Document:
    """一份工件。

    ``raw`` 保存解析器不认识的部分，写回时原样还原——人手工加的一行注释
    如果在程序改写后消失，事实源这件事就失去信任了。
    """

    kind: str
    version: int
    body: str
    meta: Mapping[str, Any] = field(default_factory=dict)
    segments: tuple[Segment, ...] = ()
    status: str = "active"  # active | superseded | approved


@runtime_checkable
class DocOp(Protocol):
    """文档编辑指令。UI 拖拽、审批卡编辑、程序生成，三条路径都翻译成它。"""

    name: str

    def validate(self, doc: Document) -> None:
        """前置条件；不满足抛 DocPatchError。成环检测等校验在这里。"""
        ...

    def apply(self, doc: Document) -> Document:
        """返回新文档（不原地修改）。"""
        ...

    def inverse(self) -> DocOp:
        """逆操作，用于撤销与失败回滚。"""
        ...
