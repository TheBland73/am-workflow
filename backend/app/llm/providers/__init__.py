from app.llm.providers.anthropic_messages import AnthropicAdapter
from app.llm.providers.gemini_generate import GeminiAdapter
from app.llm.providers.openai_chat import OpenAIChatAdapter

ADAPTERS = {
    "openai_chat": OpenAIChatAdapter,
    "anthropic_messages": AnthropicAdapter,
    "gemini_generate": GeminiAdapter,
}

__all__ = ["ADAPTERS", "AnthropicAdapter", "GeminiAdapter", "OpenAIChatAdapter"]
