# OpenAI-Compatible 供应商预设（独立模块，避免 app.config ↔ app.providers 循环导入）。
# 计费方式见 Settings 中 LLM_CONNECTION_MODE / EMBED_CONNECTION_MODE。
#
# 关于「Token 套餐 / Coding 套餐」：
# - OpenAI Platform API（按量计费 API Key）与 ChatGPT/Codex 订阅是两套计费体系；
#   参考：https://openai.com/pricing/ 与 https://openai.com/api/pricing/
# - custom_gateway 模式用于：企业/第三方聚合网关、Token 套餐类中转 URL 等（由你填写 Base URL）。

from __future__ import annotations

from typing import Final, Literal

ConnectionMode = Literal["official_api", "custom_gateway"]

# 与 Settings / 前端下拉一致；新增项时须同步 config_api 校验与前端列表。
LLM_PROVIDER_IDS: Final[tuple[str, ...]] = (
    "openai",
    "azure_openai",
    "anthropic",
    "gemini",
    "deepseek",
    "moonshot",
    "zhipu",
    "qwen",
    "siliconflow",
    "minimax",
    "mistral",
    "groq",
    "xai",
    "together",
    "fireworks",
    "openrouter",
    "perplexity",
    "ollama",
    "custom",
)

EMBED_PROVIDER_IDS: Final[tuple[str, ...]] = LLM_PROVIDER_IDS

LLM_PROVIDERS: Final[frozenset[str]] = frozenset(LLM_PROVIDER_IDS)
EMBED_PROVIDERS: Final[frozenset[str]] = frozenset(EMBED_PROVIDER_IDS)

# official_api 下、用户未填 Base URL 时使用的 OpenAI 兼容根地址。
# None：交给 OpenAI SDK 默认（仅 provider=openai 时合法）。
# 文档参考（节选）：
# - DeepSeek: https://api-docs.deepseek.com/
# - Anthropic OpenAI SDK: https://docs.anthropic.com/en/api/openai-sdk
# - Gemini OpenAI: https://ai.google.dev/gemini-api/docs/openai
# - Moonshot: https://platform.moonshot.cn/docs
# - 智谱 OpenAI 兼容: https://docs.bigmodel.cn/cn/guide/develop/openai/introduction
# - 通义 DashScope 兼容: https://help.aliyun.com/zh/model-studio/developer-reference/use-qwen-by-calling-api
# - SiliconFlow: https://docs.siliconflow.cn/
# - MiniMax OpenAI 兼容: https://platform.minimax.io/docs/api-reference/text-openai-api
# - Mistral: https://docs.mistral.ai/
# - Groq: https://console.groq.com/docs/openai
# - xAI: https://docs.x.ai/docs
# - Together: https://docs.together.ai/docs/openai-api-compatibility
# - Fireworks: https://docs.fireworks.ai/tools-sdks/openai-compatibility
# - OpenRouter: https://openrouter.ai/docs
# - Perplexity: https://docs.perplexity.ai/guides/chat-completions-sdk

_OFFICIAL_OPENAI_COMPAT_BASE: dict[str, str | None] = {
    "openai": None,
    "azure_openai": None,
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "deepseek": "https://api.deepseek.com/v1",
    "moonshot": "https://api.moonshot.cn/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4/",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "minimax": "https://api.minimax.io/v1",
    "mistral": "https://api.mistral.ai/v1",
    "groq": "https://api.groq.com/openai/v1",
    "xai": "https://api.x.ai/v1",
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "perplexity": "https://api.perplexity.ai",
    "ollama": None,
    "custom": None,
}


def official_default_llm_base(provider: str) -> str | None:
    """official_api 且用户未填 LLM_BASE_URL 时的默认根。"""
    return _OFFICIAL_OPENAI_COMPAT_BASE.get(provider)


def official_default_embed_base(provider: str) -> str | None:
    """多数厂商与 Chat 共用兼容根。"""
    return _OFFICIAL_OPENAI_COMPAT_BASE.get(provider)


OPENAI_PLATFORM_V1: Final[str] = "https://api.openai.com/v1"
