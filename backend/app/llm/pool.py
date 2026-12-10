"""Provider → Model → Binding 与并发闸门（模型接入配置设计 §2、§5）。

注意：SQLAlchemy 连接池只有 1 个连接（§5.1 红线），因此本模块内绝不嵌套
session_scope()，每次读取都在一个 session 内取完所需行再退出。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from app.config import settings
from app.db.base import session_scope
from app.db.models import AgentTemplate, ModelEntry, ProviderConfig
from app.llm.crypto import decrypt_key
from app.llm.providers import ADAPTERS
from app.llm.providers.base import ProtocolAdapter
from app.llm.routing import guard_route
from app.llm.types import GenParams, Message, ProviderError

# 03 §3.8：执行面切 CLI，控制面留 HTTP。plane 由调用方按节点/角色声明，
# 不再只凭模型行的 kind 猜整条链路该用哪种执行面。
PLANE_EXEC = "exec"
PLANE_CONTROL = "control"


@dataclass
class ProviderInfo:
    id: int
    name: str
    protocol: str
    base_url: str
    api_key: str | None = None
    extra_headers: dict = field(default_factory=dict)
    timeout_s: int = 60
    max_concurrency: int = 4
    enabled: bool = True


@dataclass
class ModelInfo:
    id: int
    provider_id: int
    model_name: str
    display_name: str
    kind: str = "http"
    context_window: int = 32768
    max_output_tokens: int = 4096
    cap_tools: bool = True
    cap_json: bool = True
    cap_vision: bool = False
    price_in: float = 0.0
    price_out: float = 0.0
    provider: ProviderInfo | None = None


def _provider_info(row: ProviderConfig) -> ProviderInfo:
    return ProviderInfo(
        id=row.id, name=row.name, protocol=row.protocol, base_url=row.base_url,
        api_key=decrypt_key(row.api_key_enc), extra_headers=dict(row.extra_headers or {}),
        timeout_s=row.timeout_s, max_concurrency=row.max_concurrency, enabled=row.enabled,
    )


class ModelPool:
    def __init__(self) -> None:
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self._guard = asyncio.Lock()

    # ---------- 读取 ----------
    def load_provider(self, provider_id: int) -> ProviderInfo:
        with session_scope() as s:
            p = s.get(ProviderConfig, provider_id)
            if not p:
                raise ProviderError(f"供应商 #{provider_id} 不存在")
            return _provider_info(p)

    def load_model(self, model_id: int) -> ModelInfo:
        with session_scope() as s:
            m = s.get(ModelEntry, model_id)
            if not m or not m.enabled:
                raise ProviderError(f"模型 #{model_id} 不存在或已禁用")
            p = s.get(ProviderConfig, m.provider_id)
            if not p or not p.enabled:
                raise ProviderError("该模型所属供应商已禁用")
            provider = _provider_info(p)
            return ModelInfo(
                id=m.id, provider_id=m.provider_id, model_name=m.model_name,
                display_name=m.display_name or m.model_name, kind=m.kind or "http",
                context_window=m.context_window,
                max_output_tokens=m.max_output_tokens, cap_tools=m.cap_tools,
                cap_json=m.cap_json, cap_vision=m.cap_vision, price_in=m.price_in,
                price_out=m.price_out, provider=provider,
            )

    def adapter_for(self, model: ModelInfo, *, plane: str | None = None) -> ProtocolAdapter:
        """按执行面取适配器。

        ``plane`` 是调用方按节点/角色声明的意图（§3.8）：执行面传 ``PLANE_EXEC``，
        控制面传 ``PLANE_CONTROL``。控制面即使绑到了 ``kind=cli`` 的模型也走 HTTP，
        进程模型不能夺走控制流；``None`` 保留旧行为，按模型行 kind 分派（连通性测试等）。
        """
        provider = model.provider or self.load_provider(model.provider_id)
        # R8：运行期也要过白名单，防「库里已有、之后才收紧」的旧行绕过。
        guard_route(provider.protocol, model.model_name, kind=model.kind)
        use_cli = model.kind == "cli" and settings.cli_routes and plane != PLANE_CONTROL
        if use_cli:
            from app.llm.providers.cli import CliAdapter

            return CliAdapter(model=model, provider=provider)
        cls = ADAPTERS.get(provider.protocol)
        if not cls:
            raise ProviderError(f"不支持的协议：{provider.protocol}")
        return cls(
            base_url=provider.base_url, api_key=provider.api_key,
            headers=provider.extra_headers, timeout_s=provider.timeout_s,
        )

    # ---------- 绑定解析 ----------
    def role_default_model_id(self, role_key: str) -> int | None:
        """用户给这个角色显式绑定的模型；没绑过返回 None。"""
        with session_scope() as s:
            template = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).first()
            return template.default_model_id if template else None

    def role_model_candidates(self, role_key: str) -> list[ModelInfo]:
        """这个角色可用的模型，按优先级排好：显式绑定的在前，其后是启用的供应商下的启用模型。

        pick_role_model 取第一个；要在候选里另做选择的调用方（如裁决模型的异构优先）用它。
        """
        candidates: list[int] = []
        with session_scope() as s:
            template = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).first()
            if template and template.default_model_id:
                candidates.append(template.default_model_id)
            rows = (
                s.query(ModelEntry.id)
                .join(ProviderConfig, ProviderConfig.id == ModelEntry.provider_id)
                .filter(ModelEntry.enabled.is_(True), ProviderConfig.enabled.is_(True))
                .order_by(ModelEntry.id.asc())
                .all()
            )
            candidates += [row.id for row in rows]
        models: list[ModelInfo] = []
        for model_id in dict.fromkeys(candidates):      # 去重且保持顺序：绑定的模型可能也在可用列表里
            try:
                models.append(self.load_model(model_id))
            except ProviderError:
                continue
        return models

    def pick_role_model(self, role_key: str) -> ModelInfo | None:
        candidates = self.role_model_candidates(role_key)
        return candidates[0] if candidates else None

    def require_role_model(self, role_key: str) -> ModelInfo:
        model = self.pick_role_model(role_key)
        if model is None:
            raise ProviderError(
                "尚未配置可用模型：请先在「设置 → 供应商」添加供应商与模型，并测试连接"
            )
        return model

    def pick_node_model(self, config: dict, role_key: str) -> ModelInfo | None:
        """节点级模型绑定优先：团队配置写进 ``config.team.model_id`` 就按它跑。

        查找顺序：``config.model_id`` → ``config.team.model_id`` → 角色绑定兜底。
        模型被删/停用只当作「没配」，绝不抛错打断调度——否则一次手工改配置就能
        让整趟运行起不来。这条捷径与 ``engine/team.apply()`` 写进去的字段一致。
        """
        candidates: list[int] = []
        payload = config or {}
        team_payload = payload.get("team") if isinstance(payload.get("team"), dict) else {}
        for raw in (payload.get("model_id"), team_payload.get("model_id")):
            if raw is None:
                continue
            try:
                model_id = int(raw)
            except (TypeError, ValueError):
                continue
            if model_id not in candidates:
                candidates.append(model_id)
        for model_id in candidates:
            try:
                return self.load_model(model_id)
            except ProviderError:
                continue
        return self.pick_role_model(role_key)

    # ---------- 并发 ----------
    async def slot(self, provider: ProviderInfo):
        async with self._guard:
            sem = self._semaphores.get(provider.id)
            if sem is None:
                sem = asyncio.Semaphore(max(1, provider.max_concurrency))
                self._semaphores[provider.id] = sem
        return sem

    # ---------- 模型发现 ----------
    async def list_models(self, provider_id: int) -> list[dict]:
        provider = self.load_provider(provider_id)
        if provider.protocol == "openai_chat":
            from app.llm.providers.openai_chat import list_models

            return await list_models(provider.base_url, provider.api_key,
                                     provider.extra_headers, provider.timeout_s)
        raise ProviderError("该协议暂不支持自动拉取模型列表，请手动填写模型名")

    # ---------- 测试连接 ----------
    async def test_connection(self, provider_id: int, model_id: int | None = None) -> dict:
        provider = self.load_provider(provider_id)
        if model_id is not None:
            chosen = self.load_model(model_id)
            guard_route(provider.protocol, chosen.model_name, kind=chosen.kind)
            if chosen.kind == "cli":
                adapter = self.adapter_for(chosen)
                started = time.perf_counter()
                reply = await adapter.chat(
                    [Message(role="user", content="ping")], None,
                    GenParams(model=chosen.model_name, max_tokens=8, temperature=0),
                )
                elapsed = int((time.perf_counter() - started) * 1000)
                text = (reply.content or "").strip().replace("\n", " ")[:80]
                detail = f"：{text}" if text else ""
                return {"ok": True, "message": f"{chosen.model_name} 对话正常（{elapsed} ms）{detail}",
                        "latency_ms": elapsed, "reply": text, "models": []}
        if provider.protocol == "openai_chat":
            from app.llm.providers.openai_chat import test_connection

            model_name = None
            if model_id is not None:
                try:
                    model_name = self.load_model(model_id).model_name
                except ProviderError:
                    model_name = None
            return await test_connection(provider.base_url, provider.api_key,
                                         provider.extra_headers, provider.timeout_s,
                                         model_name=model_name)
        if model_id is None:
            with session_scope() as s:
                row = (
                    s.query(ModelEntry)
                    .filter(ModelEntry.provider_id == provider_id, ModelEntry.enabled.is_(True))
                    .first()
                )
                model_id = row.id if row else None
        if model_id is None:
            raise ProviderError("请先为该供应商添加至少一个模型，再测试连接")
        model = self.load_model(model_id)
        adapter = self.adapter_for(model)
        started = time.perf_counter()
        reply = await adapter.chat(
            [Message(role="user", content="ping")], None,
            GenParams(model=model.model_name, max_tokens=8, temperature=0),
        )
        elapsed = int((time.perf_counter() - started) * 1000)
        text = (reply.content or "").strip().replace("\n", " ")[:80]
        detail = f"：{text}" if text else ""
        return {"ok": True, "message": f"{model.model_name} 对话正常（{elapsed} ms）{detail}",
                "latency_ms": elapsed, "reply": text, "models": []}


pool = ModelPool()
