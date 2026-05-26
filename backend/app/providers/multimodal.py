# 多模态供应商：图像生成 + 图像分析（vision）。
# 第一版只覆盖 OpenAI 兼容接口（images.generate + chat.completions vision content）。
from __future__ import annotations

import base64
from typing import Optional

import httpx
from openai import APIError, AsyncOpenAI, OpenAIError

from app.providers.base import ProviderError


_DEFAULT_TIMEOUT = httpx.Timeout(180.0, connect=30.0)


class MultimodalProvider:
    """单一类承载 generate_image + analyze_image。
    image bytes 端到端使用 base64（与 OpenAI images API 一致）。
    """

    def __init__(
        self,
        *,
        base_url: Optional[str],
        api_key: Optional[str],
        image_model: str,
        vision_model: str,
    ) -> None:
        if not (api_key or base_url):
            raise ProviderError("多模态未配置：缺少 API Key 或 Base URL")
        self._image_model = image_model
        self._vision_model = vision_model
        key = api_key or "ollama"  # 兼容自托管网关
        self._client = AsyncOpenAI(
            base_url=base_url if base_url else None,
            api_key=key,
            timeout=_DEFAULT_TIMEOUT,
            max_retries=2,
        )

    async def generate_image(
        self,
        prompt: str,
        *,
        size: str = "1024x1024",
        n: int = 1,
    ) -> list[bytes]:
        try:
            resp = await self._client.images.generate(
                model=self._image_model,
                prompt=prompt,
                size=size,
                n=n,
                response_format="b64_json",
            )
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"图像生成失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"图像生成未知错误: {e}") from e

        results: list[bytes] = []
        for item in resp.data or []:
            b64 = getattr(item, "b64_json", None)
            if b64:
                results.append(base64.b64decode(b64))
        if not results:
            raise ProviderError("图像生成返回空数据")
        return results

    async def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/png",
    ) -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{b64}"
        try:
            resp = await self._client.chat.completions.create(
                model=self._vision_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
            )
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"图像分析失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"图像分析未知错误: {e}") from e

        choice = resp.choices[0].message if resp.choices else None
        text = choice.content if choice else ""
        if isinstance(text, list):
            # 多模态返回可能是 content parts
            text = " ".join(
                p.get("text", "") for p in text if isinstance(p, dict) and p.get("type") == "text"
            )
        return (text or "").strip()


def multimodal_is_ready(settings) -> bool:
    if (settings.MULTIMODAL_PROVIDER or "").strip().lower() in ("", "none"):
        return False
    has_key = bool((settings.MULTIMODAL_API_KEY or "").strip())
    has_base = bool((settings.MULTIMODAL_BASE_URL or "").strip())
    return has_key or has_base


def get_multimodal_provider(settings) -> MultimodalProvider:
    if not multimodal_is_ready(settings):
        raise ProviderError(
            "多模态未配置：请在设置 → 多模态 中填写 API Key（或 Base URL）与模型 ID"
        )
    return MultimodalProvider(
        base_url=(settings.MULTIMODAL_BASE_URL or "").strip() or None,
        api_key=(settings.MULTIMODAL_API_KEY or "").strip() or None,
        image_model=(settings.MULTIMODAL_IMAGE_MODEL or "gpt-image-1").strip(),
        vision_model=(settings.MULTIMODAL_VISION_MODEL or "gpt-4o-mini").strip(),
    )


def llm_fallback_provider(settings) -> MultimodalProvider | None:
    """LLM 配置作为多模态后备：复用 LLM_BASE_URL / LLM_API_KEY 调用 images.generate 与 chat vision。
    若 LLM 也没配 key/base，返回 None 表示无 fallback 可用。
    """
    api_key = (settings.LLM_API_KEY or "").strip()
    base_url = (settings.LLM_BASE_URL or "").strip()
    if not api_key and not base_url:
        return None
    # 图像模型用多模态字段里的默认值（gpt-image-1），vision 模型沿用 LLM_MODEL
    return MultimodalProvider(
        base_url=base_url or None,
        api_key=api_key or None,
        image_model=(settings.MULTIMODAL_IMAGE_MODEL or "gpt-image-1").strip(),
        vision_model=(settings.LLM_MODEL or "gpt-4o-mini").strip(),
    )


def resolve_multimodal_provider(settings) -> tuple[MultimodalProvider, bool]:
    """返回 (provider, is_fallback)。优先使用专用 MULTIMODAL_* 配置；
    若未配置，则尝试用 LLM_* 当 fallback；都没有抛 ProviderError。
    """
    if multimodal_is_ready(settings):
        return get_multimodal_provider(settings), False
    fallback = llm_fallback_provider(settings)
    if fallback is None:
        raise ProviderError(
            "未配置多模态 provider，且 LLM 也未配置；请在设置中至少填写一项"
        )
    return fallback, True
