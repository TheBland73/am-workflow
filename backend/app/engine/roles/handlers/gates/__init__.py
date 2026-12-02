"""判定类角色处理器：门禁 / 验收 / 护栏 / 审计 / 独立验证 / 预检 / 规格守卫 / 可追溯。

共同约定（与 ``spec.CRITERIA`` 的判据形态一一对应）：

- **只判定，不改工件**：工件由执行角色写，这里只产出结论与证据，避免"裁判顺手改卷子"；
- **判据形态不混用**：``exit_code`` 只看退出码，``ac`` 只看验收条目，``rules`` 只看边界，
  ``trace`` 只看链路。用"关键词命中"替代"命令跑过"，是这类节点最常见的退化；
- **配置缺失 = 不通过**：缺 ``config.command`` 之类的必需配置时返回
  ``RoleResult(verdict="fail", ...)``，由编排器按重试/升级处理。``RoleError`` 只留给编程
  错误，因此这里把它拦下来转成 ``fail``——一个字段笔误不该让整轮编排 fatal 崩掉；
- **证据键与目录对齐**：``evidences`` 的键取 ``catalog`` 里该角色 ``evidence`` 声明的名字，
  否则人工门与复盘读不到东西；
- **空校验按失败处理**：没有可校验对象（没挂 AC、目标工件为空）一律不通过。空校验比
  没校验更危险——下游会以为"这里已经验过了"。

全部检查都是确定性的：不调模型、不读环境变量、不开新的数据库会话（只走 ``support``），
模块导入期不碰库也不碰文件。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.roles.spec import RoleContext, RoleResult

from .audit import audit_handler
from .command_gate import gate_handler
from .guardrail import guardrail_handler
from .precheck import pre_qa_selfcheck_handler
from .traceability import spec_integrity_guard_handler, traceability_check_handler
from .verifier import verifier_handler
from .verify import verify_handler

Handler = Callable[[RoleContext], Awaitable[RoleResult]]


# ==================== 注册表 ====================

HANDLERS: dict[str, Handler] = {
    "gate": gate_handler,
    "verify": verify_handler,
    "guardrail": guardrail_handler,
    "audit": audit_handler,
    "verifier": verifier_handler,
    "pre_qa_selfcheck": pre_qa_selfcheck_handler,
    "spec_integrity_guard": spec_integrity_guard_handler,
    "traceability_check": traceability_check_handler,
}
