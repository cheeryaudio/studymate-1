from __future__ import annotations

import hashlib
import random
import re
import time
from typing import Any, Literal

import httpx

from app.config import get_settings
from app.providers.base import ProviderError
from app.providers.registry import get_llm_provider

FreeTranslateProvider = Literal["google", "bing", "baidu", "libretranslate"]

GOOGLE_FREE_TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
BING_AUTH_URL = "https://edge.microsoft.com/translate/auth"
BING_TRANSLATE_URL = "https://api.cognitive.microsofttranslator.com/translate"
BAIDU_OFFICIAL_URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"

_BING_JWT: str | None = None
_BING_JWT_EXPIRES_AT: float = 0.0

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fanyi.baidu.com/",
    "Origin": "https://fanyi.baidu.com",
    "X-Requested-With": "XMLHttpRequest",
}


def _normalize_target_lang(lang: str, *, provider: str) -> str:
    v = (lang or "zh").strip()
    low = v.lower()
    if provider == "bing":
        if low in {"zh", "zh-cn", "zh_hans", "zh-hans", "chinese"}:
            return "zh-Hans"
        return v
    if low in {"zh-cn", "zh_hans", "zh-hans"}:
        return "zh"
    return v or "zh"


def _parse_google_translate_payload(data: Any) -> str:
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        return ""
    parts: list[str] = []
    for item in data[0]:
        if isinstance(item, list) and item and isinstance(item[0], str):
            parts.append(item[0])
    return "".join(parts).strip()


def _baidu_sign(string: str, gtk: str) -> str:
    if len(string) > 30:
        center = len(string) // 2
        string = string[:10] + string[center - 5 : center + 5] + string[-10:]
    p, q = map(int, gtk.split("."))
    g = p
    for b in string.encode("utf-8"):
        g += b
        g = (g + (g << 10)) & 0xFFFFFFFF
        g ^= g >> 6
    g = (g + (g << 3)) & 0xFFFFFFFF
    g ^= g >> 11
    g = ((g + (g << 15)) & 0xFFFFFFFF) ^ q
    if g <= 0:
        g = (0x7FFFFFFF & g) + 0x80000000
    g %= 1_000_000
    return f"{g}.{g ^ p}"


async def _get_bing_jwt(client: httpx.AsyncClient) -> str:
    global _BING_JWT, _BING_JWT_EXPIRES_AT
    now = time.time()
    if _BING_JWT and _BING_JWT_EXPIRES_AT - now > 60:
        return _BING_JWT
    res = await client.get(BING_AUTH_URL)
    res.raise_for_status()
    token = res.text.strip()
    if not token:
        raise ProviderError("Bing 翻译鉴权失败：未获取到 token")
    _BING_JWT = token
    _BING_JWT_EXPIRES_AT = now + 600
    return token


async def translate_with_google_free_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    params = {
        "client": "gtx",
        "sl": source_lang or "auto",
        "tl": _normalize_target_lang(target_lang, provider="google"),
        "dt": "t",
        "q": text,
    }
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            res = await client.get(GOOGLE_FREE_TRANSLATE_URL, params=params)
            res.raise_for_status()
            data = res.json()
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300] if e.response is not None else str(e)
        raise ProviderError(f"Google 免费翻译返回错误：{detail}") from e
    except Exception as e:
        raise ProviderError(f"Google 免费翻译调用失败：{e}") from e

    translated = _parse_google_translate_payload(data)
    if not translated:
        raise ProviderError("Google 免费翻译响应无法解析")
    return translated


async def translate_with_bing_free_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    from_lang = source_lang if source_lang and source_lang != "auto" else "en"
    to_lang = _normalize_target_lang(target_lang, provider="bing")
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            jwt = await _get_bing_jwt(client)
            res = await client.post(
                BING_TRANSLATE_URL,
                params={
                    "api-version": "3.0",
                    "from": from_lang,
                    "to": to_lang,
                },
                headers={"Authorization": f"Bearer {jwt}"},
                json=[{"Text": text}],
            )
            res.raise_for_status()
            data = res.json()
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300] if e.response is not None else str(e)
        raise ProviderError(f"Bing 免费翻译返回错误：{detail}") from e
    except Exception as e:
        raise ProviderError(f"Bing 免费翻译调用失败：{e}") from e

    if not isinstance(data, list) or not data:
        raise ProviderError("Bing 免费翻译响应为空")
    translations = data[0].get("translations") if isinstance(data[0], dict) else None
    if not translations or not isinstance(translations[0], dict):
        raise ProviderError("Bing 免费翻译响应无法解析")
    translated = translations[0].get("text")
    if not isinstance(translated, str) or not translated.strip():
        raise ProviderError("Bing 免费翻译结果为空")
    return translated


async def translate_with_baidu_official_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    settings = get_settings()
    app_id = (settings.BAIDU_FANYI_APP_ID or "").strip()
    secret = (settings.BAIDU_FANYI_SECRET_KEY or "").strip()
    if not app_id or not secret:
        raise ProviderError(
            "百度翻译需先在「设置」中填写百度翻译开放平台 App ID 与密钥；"
            "也可将默认引擎改为 Bing 或 Google"
        )

    from_lang = (
        "auto"
        if not source_lang or source_lang == "auto"
        else _normalize_target_lang(source_lang, provider="baidu")
    )
    to_lang = _normalize_target_lang(target_lang, provider="baidu")
    salt = str(random.randint(32768, 65536))
    sign = hashlib.md5(f"{app_id}{text}{salt}{secret}".encode()).hexdigest()
    params = {
        "q": text,
        "from": from_lang,
        "to": to_lang,
        "appid": app_id,
        "salt": salt,
        "sign": sign,
    }
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            res = await client.get(BAIDU_OFFICIAL_URL, params=params)
            res.raise_for_status()
            data = res.json()
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300] if e.response is not None else str(e)
        raise ProviderError(f"百度翻译 API 返回错误：{detail}") from e
    except Exception as e:
        raise ProviderError(f"百度翻译 API 调用失败：{e}") from e

    if not isinstance(data, dict):
        raise ProviderError("百度翻译 API 响应格式无效")
    if data.get("error_code"):
        raise ProviderError(
            f"百度翻译 API 错误 {data.get('error_code')}: {data.get('error_msg', '')}"
        )
    rows = data.get("trans_result")
    if not isinstance(rows, list) or not rows:
        raise ProviderError("百度翻译 API 未返回译文")
    dst = rows[0].get("dst") if isinstance(rows[0], dict) else None
    if not isinstance(dst, str) or not dst.strip():
        raise ProviderError("百度翻译 API 译文为空")
    return dst


async def translate_with_baidu_web_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    """尝试百度网页 transapi；新版 SPA 站点常不可用，失败时提示配置官方密钥。"""
    from_lang = (
        "en"
        if not source_lang or source_lang == "auto"
        else _normalize_target_lang(source_lang, provider="baidu")
    )
    to_lang = _normalize_target_lang(target_lang, provider="baidu")
    try:
        async with httpx.AsyncClient(
            timeout=45, headers=_BROWSER_HEADERS, follow_redirects=True
        ) as client:
            await client.get("https://www.baidu.com/")
            await client.get("https://hector.baidu.com/a.js")
            page = await client.get("https://fanyi.baidu.com/")
            gtk_m = re.search(r'window\.gtk *= *"(.+?)"', page.text)
            token_m = re.search(r"token: *'(.+?)',", page.text)
            if gtk_m and token_m:
                data = {
                    "from": from_lang,
                    "to": to_lang,
                    "query": text,
                    "transtype": "translang",
                    "simple_means_flag": "3",
                    "sign": _baidu_sign(text, gtk_m.group(1)),
                    "token": token_m.group(1),
                    "domain": "common",
                }
                res = await client.post(
                    "https://fanyi.baidu.com/v2transapi",
                    params={"from": from_lang, "to": to_lang},
                    data=data,
                )
                payload = res.json()
                if payload.get("trans_result", {}).get("data"):
                    return "\n".join(
                        row["dst"]
                        for row in payload["trans_result"]["data"]
                        if isinstance(row, dict) and row.get("dst")
                    )

            res = await client.post(
                "https://fanyi.baidu.com/transapi",
                data={
                    "from": from_lang,
                    "to": to_lang,
                    "query": text,
                    "source": "txt",
                },
            )
            payload = res.json()
            if payload.get("errno") == 0 and payload.get("data"):
                return "\n".join(
                    row["dst"]
                    for row in payload["data"]
                    if isinstance(row, dict) and row.get("dst")
                )
            errmsg = payload.get("errmsg") or payload.get("errShowMsg") or "未知错误"
            raise ProviderError(f"百度网页翻译不可用：{errmsg}")
    except ProviderError:
        raise
    except Exception as e:
        raise ProviderError(f"百度网页翻译调用失败：{e}") from e
    raise ProviderError(
        "百度网页翻译暂不可用，请在设置中填写百度翻译开放平台 App ID 与密钥"
    )


async def translate_with_baidu_free_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    settings = get_settings()
    if (settings.BAIDU_FANYI_APP_ID or "").strip() and (
        settings.BAIDU_FANYI_SECRET_KEY or ""
    ).strip():
        return await translate_with_baidu_official_provider(
            text, source_lang, target_lang
        )
    return await translate_with_baidu_web_provider(text, source_lang, target_lang)


async def translate_with_libretranslate_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    settings = get_settings()
    base = (settings.FREE_TRANSLATE_BASE_URL or "").strip().rstrip("/")
    if not base:
        raise ProviderError("未配置 LibreTranslate 服务地址")

    payload: dict[str, object] = {
        "q": text,
        "source": source_lang or "auto",
        "target": _normalize_target_lang(target_lang, provider="google"),
        "format": "text",
    }
    api_key = (settings.FREE_TRANSLATE_API_KEY or "").strip()
    if not api_key:
        raise ProviderError(
            "LibreTranslate 需要 API Key，请在「设置 → 翻译」中填写，或改用 Google/Bing/百度"
        )
    payload["api_key"] = api_key

    try:
        async with httpx.AsyncClient(timeout=45) as client:
            res = await client.post(f"{base}/translate", json=payload)
            res.raise_for_status()
            data = res.json()
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300] if e.response is not None else str(e)
        raise ProviderError(f"LibreTranslate 返回错误：{detail}") from e
    except Exception as e:
        raise ProviderError(f"LibreTranslate 调用失败：{e}") from e

    translated = data.get("translatedText")
    if not isinstance(translated, str):
        raise ProviderError("LibreTranslate 响应缺少 translatedText")
    return translated


async def translate_with_llm_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    llm = get_llm_provider()
    target = _normalize_target_lang(target_lang, provider="google")
    return await llm.chat(
        [
            {
                "role": "system",
                "content": (
                    "你是学术论文翻译助手。将用户提供的论文正文翻译为目标语言。"
                    "保留作者姓名、机构名、数据集名、模型名、公式、引用编号和专业术语；"
                    "不要补充原文不存在的信息；只输出译文。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"源语言：{source_lang or 'auto'}\n"
                    f"目标语言：{target}\n\n"
                    f"{text}"
                ),
            },
        ],
        temperature=0.2,
    )


def get_free_translate_provider() -> FreeTranslateProvider:
    raw = (get_settings().FREE_TRANSLATE_PROVIDER or "bing").strip().lower()
    if raw in {"google", "bing", "baidu", "libretranslate"}:
        return raw  # type: ignore[return-value]
    return "bing"


async def translate_with_free_provider(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
    *,
    provider: FreeTranslateProvider | None = None,
) -> str:
    engine = provider or get_free_translate_provider()
    if engine == "google":
        return await translate_with_google_free_provider(text, source_lang, target_lang)
    if engine == "bing":
        return await translate_with_bing_free_provider(text, source_lang, target_lang)
    if engine == "baidu":
        return await translate_with_baidu_free_provider(text, source_lang, target_lang)
    if engine == "libretranslate":
        return await translate_with_libretranslate_provider(
            text, source_lang, target_lang
        )
    raise ProviderError(f"未知免费翻译引擎：{engine}")


async def translate_text(
    text: str,
    mode: str = "free",
    source_lang: str = "auto",
    target_lang: str = "zh",
) -> str:
    if mode == "llm":
        return await translate_with_llm_provider(text, source_lang, target_lang)
    return await translate_with_free_provider(text, source_lang, target_lang)
