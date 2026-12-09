"""模型路由白名单（S18 · 03 R8）。

route 键是「协议族:模型名」：`openai_chat` / `anthropic_messages` / `gemini_generate`
折叠成厂商族，`kind=cli` 的模型统一记作 `cli:<命令>`。三处拒绝点共用这里：

1. 建模型 `POST /models`（`app/api/model_entries.py`）；
2. 连通性测试 `POST /providers/{id}/test`（`app/api/providers.py` / `pool.test_connection`）；
3. 运行期 `ModelPool.adapter_for()` 之前。

`AM_MODEL_ALLOWLIST_STRICT=0`（默认）只登记不拦截，保证旧库里的模型照常可跑。
"""
from __future__ import annotations

from app.config import settings
from app.llm.types import ProviderError

# 供应商协议 → 白名单里的厂商族。
_PROTOCOL_FAMILY = {
    "openai_chat": "openai",
    "anthropic_messages": "anthropic",
    "gemini_generate": "gemini",
}


class RouteNotAllowedError(ProviderError):
    """route 不在白名单；API 层映射成 403，运行期按供应商错误处理。"""

    code = "E_ROUTE_NOT_ALLOWED"

    def __init__(self, route: str, allowed: list[str]) -> None:
        super().__init__(f"模型路由不在白名单：{route}")
        self.route = route
        self.allowed = allowed

    def detail(self) -> dict:
        return {
            "code": self.code,
            "route": self.route,
            "allowed": self.allowed,
        }


def route_key(protocol: str, model_name: str, *, kind: str = "http") -> str:
    """生成白名单比较键；cli 模型不看供应商协议。"""
    if kind == "cli":
        return f"cli:{model_name}"
    family = _PROTOCOL_FAMILY.get(protocol, protocol)
    return f"{family}:{model_name}"


def guard_route(protocol: str, model_name: str, *, kind: str = "http") -> str:
    """严格模式下校验 route；返回规范化后的键，未开启时也返回它供调用方记录。"""
    route = route_key(protocol, model_name, kind=kind)
    if not settings.model_allowlist_strict:
        return route
    if route not in settings.model_allowlist:
        raise RouteNotAllowedError(route, sorted(settings.model_allowlist))
    return route
