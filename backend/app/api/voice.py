# 语音 API：TTS 合成 + （未来）STT 转录。
# 当前 STT 默认走浏览器 Web Speech API（零延迟、零成本），后端只需 TTS。
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.config import get_settings
from app.providers.audio import TTSProvider
from app.providers.base import ProviderError


router = APIRouter()


_MD_LINK = re.compile(r"\[([^\]]+)\]\([^\)]+\)")
_MD_IMG = re.compile(r"!\[[^\]]*\]\([^\)]+\)")
_MD_CODE = re.compile(r"`+([^`]*)`+")
_MD_HEAD = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_MD_BOLD_ITAL = re.compile(r"(\*{1,3}|_{1,3})([^*_]+)\1")
_MD_HR = re.compile(r"^\s*[-*_]{3,}\s*$", re.MULTILINE)  # ---  ***  ___
_MD_FENCE = re.compile(r"^\s*```[^\n]*\n([\s\S]*?)^\s*```\s*$", re.MULTILINE)  # ```code block```
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# strip 后只剩这些字符（标点/空白/markdown 余烬）视为"空"
_PUNCT_ONLY = re.compile(r"^[\s\W_]*$")


def _clean_tts_text(raw: str) -> str:
    """剥掉 markdown 显式语法、控制字符；保留可读文本。"""
    if not raw:
        return ""
    s = _MD_FENCE.sub(r"\1", raw)  # 代码围栏先处理
    s = _MD_IMG.sub("", s)
    s = _MD_LINK.sub(r"\1", s)
    s = _MD_CODE.sub(r"\1", s)
    s = _MD_HEAD.sub("", s)
    s = _MD_BOLD_ITAL.sub(r"\2", s)
    s = _MD_HR.sub("", s)
    s = _CTRL.sub("", s)
    s = s.strip()
    # 剩下全是标点/分隔符视为"无朗读内容"，让上层 400 拦掉
    if _PUNCT_ONLY.match(s):
        return ""
    return s


class SynthesizeBody(BaseModel):
    # 上限 2000：mimo 实测 3500+ 字符就会 502 超时。前端拿到长综述要朗读时
    # 自己分段调多次，单次请求保持稳定。
    text: str = Field(..., min_length=1, max_length=2000)
    voice: Optional[str] = None  # 覆盖默认发音人
    format: str = Field(default="mp3", pattern=r"^(mp3|wav|opus|aac|flac|pcm)$")


@router.post("/synthesize")
async def synthesize(body: SynthesizeBody) -> Response:
    """文本→语音。返回音频字节流，Content-Type 按 format 决定。"""
    s = get_settings()
    prov = (s.TTS_PROVIDER or "none").strip().lower()
    if prov in ("", "none"):
        raise HTTPException(status_code=400, detail="TTS 未配置；请到设置页配 TTS provider")
    if not (s.TTS_API_KEY or "").strip():
        raise HTTPException(status_code=400, detail="TTS 缺少 API Key")
    if not (s.TTS_MODEL or "").strip():
        raise HTTPException(status_code=400, detail="TTS 缺少模型名")

    # 前置过滤：去除 markdown 显式语法、控制字符与纯空白，避免触发 provider 端的「文本为空」
    cleaned = _clean_tts_text(body.text)
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail="待合成文本为空（去掉空白与 markdown 后没有可朗读内容）",
        )
    try:
        provider = TTSProvider(
            provider=prov,
            base_url=(s.TTS_BASE_URL or "").strip() or None,
            api_key=s.TTS_API_KEY,
            model=s.TTS_MODEL,
            voice=s.TTS_VOICE,
        )
        audio_bytes = await provider.synthesize(
            text=cleaned,
            voice=body.voice,
            format=body.format,
        )
    except ProviderError as e:
        msg = str(e)
        # provider 反馈"文本为空"/4xx 类型属于用户输入问题，不是上游故障，应该 400
        if "文本为空" in msg or "TTS HTTP 4" in msg:
            raise HTTPException(status_code=400, detail=msg) from e
        raise HTTPException(status_code=502, detail=msg) from e

    # openai_compat（xiaomimimo 风）目前固定 WAV 输出
    actual_format = "wav" if prov == "openai_compat" else body.format
    mime_map = {
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "opus": "audio/ogg",
        "aac": "audio/aac",
        "flac": "audio/flac",
        "pcm": "application/octet-stream",
    }
    return Response(
        content=audio_bytes,
        media_type=mime_map.get(actual_format, "application/octet-stream"),
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'inline; filename="speech.{actual_format}"',
        },
    )
