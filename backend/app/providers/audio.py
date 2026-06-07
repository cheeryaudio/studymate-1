# 语音供应商：TTS（文本→语音）。
# 支持两种协议：
#   1) "openai"：标准 OpenAI audio.speech.create（tts-1 / gpt-4o-mini-tts）
#   2) "openai_compat" / xiaomimimo 风：走 /chat/completions，把要合成的文本放 assistant role，
#      响应里 message.audio.data 是 base64 WAV。
from __future__ import annotations

import base64
from typing import Optional

import httpx
from openai import APIError, AsyncOpenAI, OpenAIError

from app.providers.base import ProviderError
from app.utils.retry import retry_async


_DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=20.0)


class TTSProvider:
    def __init__(
        self,
        *,
        provider: str,
        base_url: Optional[str],
        api_key: Optional[str],
        model: str,
        voice: str,
    ) -> None:
        if not api_key:
            raise ProviderError("TTS 未配置：缺少 API Key")
        if not model:
            raise ProviderError("TTS 未配置：缺少模型名")
        self._provider = (provider or "openai").strip().lower()
        self._model = model
        self._voice = voice or "alloy"
        self._base_url = base_url.rstrip("/") if base_url else None
        self._api_key = api_key
        # 主走 OpenAI SDK；openai_compat 路径需要直接打 HTTP（响应结构不一样）
        self._client = AsyncOpenAI(
            base_url=self._base_url if self._base_url else None,
            api_key=api_key,
            timeout=_DEFAULT_TIMEOUT,
            max_retries=2,
        )

    async def synthesize(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
        format: str = "mp3",
    ) -> bytes:
        """合成音频；返回 bytes。openai_compat 路径目前固定 WAV（xiaomimimo 协议）。"""
        if not text.strip():
            raise ProviderError("TTS 文本为空")
        use_voice = (voice or self._voice or "alloy").strip()

        if self._provider == "openai_compat":
            # xiaomimimo 风：/chat/completions + assistant role + audio.data base64
            return await self._synthesize_chat_completion_style(text, voice=use_voice)

        # 标准 OpenAI 协议
        try:
            resp = await self._client.audio.speech.create(
                model=self._model,
                voice=use_voice,
                input=text,
                response_format=format,
            )
            data = await resp.aread() if hasattr(resp, "aread") else resp.read()
            return bytes(data)
        except APIError as e:
            raise ProviderError(f"TTS 服务返回错误：{e}") from e
        except OpenAIError as e:
            raise ProviderError(f"TTS 客户端异常：{e}") from e
        except Exception as e:
            raise ProviderError(f"TTS 调用失败：{e}") from e

    async def _synthesize_chat_completion_style(
        self, text: str, *, voice: str
    ) -> bytes:
        """xiaomimimo 风格 TTS：POST {base}/chat/completions
        body: {model, messages:[{role:'assistant', content:text}], voice}
        resp: choices[0].message.audio.data = base64(WAV)
        """
        if not self._base_url:
            raise ProviderError("openai_compat TTS 需要 base_url")
        url = f"{self._base_url}/chat/completions"
        payload = {
            "model": self._model,
            "messages": [{"role": "assistant", "content": text}],
            "voice": voice,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        async def _call():
            async with httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT) as client:
                r = await client.post(url, json=payload, headers=headers)
                r.raise_for_status()  # 4xx 立即抛(不重试)，429/5xx 交给 retry_async
                return r.json()

        try:
            data = await retry_async(_call, attempts=3, base_delay=1.0, max_delay=8.0, label="tts")
        except httpx.HTTPError as e:
            raise ProviderError(f"TTS 网络错误：{e}") from e

        try:
            choice = (data.get("choices") or [{}])[0]
            audio = (choice.get("message") or {}).get("audio") or {}
            b64 = audio.get("data")
            if not b64:
                raise KeyError("choices[0].message.audio.data 缺失")
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(
                f"TTS 响应结构异常：{e}；原始：{str(data)[:300]}"
            ) from e
        try:
            return base64.b64decode(b64)
        except Exception as e:
            raise ProviderError(f"TTS base64 解码失败：{e}") from e
