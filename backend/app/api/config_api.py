# 运行配置、供应商展示与连通性自检接口。



from __future__ import annotations



import time

from pathlib import Path

from typing import Optional



from fastapi import APIRouter, Depends, HTTPException

from pydantic import BaseModel, ValidationError

from sqlalchemy import func, select

from sqlalchemy.ext.asyncio import AsyncSession



from app.config import (
    OPENAI_COMPAT_DEFAULT_BASE,
    display_embed_api_base,
    display_llm_api_base,
    embed_is_ready,
    get_settings,
    llm_is_ready,
    provider_key_warnings,
    reload_settings,
    resolve_llm_api_base,
)

from app.database import get_db

from app.models.conversation import Conversation

from app.models.paper import Paper, PaperStatus

from app.models.task import AgentTask, TaskStatus

from app.providers import ProviderError, get_embed_provider, get_llm_provider, get_rerank_provider

from app.provider_table import EMBED_PROVIDERS, LLM_PROVIDERS
from app.providers.ollama_rerank import normalize_ollama_host
from app.providers.registry import clear_provider_caches

from app.providers.translation import translate_with_free_provider
from app.schemas.config import (

    ConfigTestBody,

    ConfigTestResponse,

    ProviderInfo,

    ProviderUpdateBody,

    ProviderUpdateResponse,

    ProvidersResponse,

    SystemStatsConversationsBlock,

    SystemStatsPaperBlock,

    SystemStatsResponse,

    SystemStatsTasksBlock,

    SystemStatsVectorBlock,

    RagRerankSettingsOut,

    RagRerankSettingsUpdateBody,

    RagSettingsOut,

    RagSettingsUpdateBody,

    AgentSettingsOut,

    AgentSettingsUpdateBody,

    MemorySettingsOut,

    MemorySettingsUpdateBody,

    WebSearchSettingsOut,

    WebSearchSettingsUpdateBody,

    LiteratureSearchSettingsOut,

    LiteratureSearchSettingsUpdateBody,

    TranslationSettingsOut,

    TranslationSettingsUpdateBody,

    TranslationTestBody,

    TranslationTestResponse,

    ReadinessCheckItem,

    ReadinessResponse,

)

from app.rag.rag_settings import RAG_TOP_K_MAX, RAG_TOP_K_MIN, clamp_rag_top_k
from app.utils.env_file import merge_env_updates

from app.utils.logger import get_logger



logger = get_logger(__name__)



router = APIRouter()



_BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent

_ENV_PATH = _BACKEND_ROOT / ".env"





class LegacyConfigResponse(BaseModel):

    """兼容旧版 GET /api/config 的聚合字段。"""



    app_env: str

    storage_base_path: str

    llm_provider: str

    llm_base_url: Optional[str] = None

    llm_model: str

    llm_api_key_set: bool

    embed_provider: str

    embed_base_url: Optional[str] = None

    embed_model: str

    embed_api_key_set: bool

    rerank_provider: str

    rerank_api_key_set: bool

    qdrant_url: str

    qdrant_collection: str

    database_url_host_masked: str





def _mask_key(key: Optional[str]) -> Optional[str]:

    if not key or not str(key).strip():

        return None

    k = str(key).strip()

    if len(k) <= 4:

        return "****"

    return k[:4] + "****"





def _default_rerank_model(provider: str) -> str:
    p = provider.strip().lower()
    if p == "none":
        return ""
    if p == "cohere":
        return "rerank-multilingual-v3.0"
    if p == "jina":
        return "jina-reranker-v2-base-multilingual"
    if p == "voyageai":
        return "rerank-2"
    if p == "siliconflow":
        return "BAAI/bge-reranker-v2-m3"
    if p == "ollama":
        return "llama3"
    if p == "custom":
        return ""
    return "rerank-multilingual-v3.0"


def _env_updates_for(body: ProviderUpdateBody) -> dict[str, str]:

    p = body.provider.strip().lower()

    if body.provider_type == "llm":

        out = {

            "LLM_PROVIDER": p,

            "LLM_CONNECTION_MODE": body.connection_mode,

            "LLM_MODEL": body.model.strip(),

            "LLM_BASE_URL": body.base_url.strip(),

        }

        if body.api_key.strip():

            out["LLM_API_KEY"] = body.api_key

        return out

    if body.provider_type == "embed":

        out = {

            "EMBED_PROVIDER": p,

            "EMBED_CONNECTION_MODE": body.connection_mode,

            "EMBED_MODEL": body.model.strip(),

            "EMBED_BASE_URL": body.base_url.strip(),

        }

        if body.api_key.strip():

            out["EMBED_API_KEY"] = body.api_key

        return out

    if body.provider_type == "rerank":

        m = body.model.strip()

        if p == "none":

            m_out = ""

        elif not m:

            m_out = _default_rerank_model(p)

        else:

            m_out = m

        out = {

            "RERANK_PROVIDER": p,

            "RERANK_MODEL": m_out,

            "RERANK_BASE_URL": body.base_url.strip(),

        }

        if body.api_key.strip():

            out["RERANK_API_KEY"] = body.api_key

        return out

    raise ValueError("未知 provider_type")





def _validate_provider_update(body: ProviderUpdateBody) -> None:

    if body.provider_type == "llm":

        p_llm = body.provider.strip().lower()

        if p_llm not in LLM_PROVIDERS:

            raise HTTPException(

                400,

                detail=f"LLM 供应商须为: {', '.join(sorted(LLM_PROVIDERS))}",

            )

        if body.connection_mode == "custom_gateway" and not body.base_url.strip():

            raise HTTPException(

                400,

                detail="「自定义网关 / Token 套餐」模式必须填写 Base URL（由服务商提供的完整根地址）",

            )

        if p_llm == "ollama" and not body.base_url.strip():

            raise HTTPException(

                400,

                detail="使用 Ollama 时必须填写 Base URL（Docker 访问宿主机请用 http://host.docker.internal:11434/v1）",

            )

        if p_llm == "custom" and not body.base_url.strip():

            raise HTTPException(400, detail="自定义 LLM 必须填写 Base URL")

        if p_llm == "azure_openai" and not body.base_url.strip():

            raise HTTPException(400, detail="Azure OpenAI 须填写资源部署的 Base URL（官方文档中的 endpoint）")

        return

    if body.provider_type == "embed":

        p_emb = body.provider.strip().lower()

        if p_emb not in EMBED_PROVIDERS:

            raise HTTPException(

                400,

                detail=f"Embedding 供应商须为: {', '.join(sorted(EMBED_PROVIDERS))}",

            )

        if body.connection_mode == "custom_gateway" and not body.base_url.strip():

            raise HTTPException(

                400,

                detail="「自定义网关 / Token 套餐」模式必须填写 Base URL",

            )

        if p_emb == "ollama" and not body.base_url.strip():

            raise HTTPException(

                400,

                detail="Ollama Embedding 必须填写 Base URL",

            )

        if p_emb == "custom" and not body.base_url.strip():

            raise HTTPException(400, detail="自定义 Embedding 必须填写 Base URL")

        if p_emb == "azure_openai" and not body.base_url.strip():

            raise HTTPException(400, detail="Azure OpenAI Embedding 须填写资源 Base URL")

        return

    if body.provider_type == "rerank":

        allowed = {

            "none",

            "cohere",

            "jina",

            "voyageai",

            "siliconflow",

            "ollama",

            "custom",

            "local",

        }

        pr = body.provider.strip().lower()

        if pr not in allowed:

            raise HTTPException(

                400, detail=f"Rerank 供应商须为: {', '.join(sorted(allowed))}"

            )

        if pr == "custom" and not body.base_url.strip():

            raise HTTPException(400, detail="Rerank 自定义供应商必须填写 Base URL")

        return





@router.get("", response_model=LegacyConfigResponse, deprecated=True)

async def get_public_config_legacy() -> LegacyConfigResponse:

    """遗留：聚合运行配置（不含明文密钥）。请使用 GET /api/config/providers。"""

    s = get_settings()

    return LegacyConfigResponse(

        app_env=s.APP_ENV,

        storage_base_path=s.STORAGE_BASE_PATH,

        llm_provider=s.LLM_PROVIDER,

        llm_base_url=s.LLM_BASE_URL,

        llm_model=s.LLM_MODEL,

        llm_api_key_set=llm_is_ready(s),

        embed_provider=s.EMBED_PROVIDER,

        embed_base_url=s.EMBED_BASE_URL,

        embed_model=s.EMBED_MODEL,

        embed_api_key_set=embed_is_ready(s),

        rerank_provider=s.RERANK_PROVIDER,

        rerank_api_key_set=bool(s.RERANK_API_KEY and str(s.RERANK_API_KEY).strip()),

        qdrant_url=s.QDRANT_URL,

        qdrant_collection=s.QDRANT_COLLECTION,

        database_url_host_masked=(

            "***" if "@" in s.DATABASE_URL else s.DATABASE_URL.split("/")[-1]

        ),

    )





@router.get("/provider-status")
async def get_provider_status() -> dict:
    """轻量「缺 API Key」状态：纯读配置、不做任何外网探测，供全站横幅每次进页面拉取。

    与 /readiness 区别：readiness 会实测连通性 + 延迟（重，按需点）；本端点零网络开销，适合常驻轮询。
    """
    warns = provider_key_warnings(get_settings())
    return {
        "ok": not any(w["required"] for w in warns),
        "all_configured": len(warns) == 0,
        "missing": warns,
        "missing_envs": [w["env"] for w in warns],
    }


@router.get("/providers", response_model=ProvidersResponse)

async def get_providers() -> ProvidersResponse:

    """返回各供应商配置与脱敏后的密钥预览。"""

    s = get_settings()

    llm_key = llm_is_ready(s)

    emb_key = embed_is_ready(s)

    rr_key = bool(s.RERANK_API_KEY and str(s.RERANK_API_KEY).strip())

    rr_prov = (s.RERANK_PROVIDER or "none").strip().lower()

    rerank_model_display = (

        ""

        if rr_prov == "none"

        else (s.RERANK_MODEL or _default_rerank_model(rr_prov) or "—")

    )

    if rr_prov == "none":

        rr_base = None

    elif rr_prov == "cohere":

        rr_base = "https://api.cohere.ai/v1"

    elif rr_prov == "jina":

        rr_base = "https://api.jina.ai/v1"

    elif rr_prov == "voyageai":

        rr_base = "https://api.voyageai.com/v1"

    elif rr_prov == "siliconflow":

        rr_base = (s.RERANK_BASE_URL or "").strip() or "https://api.siliconflow.cn/v1"

    elif rr_prov == "ollama":

        rr_base = normalize_ollama_host(

            (s.RERANK_BASE_URL or "").strip() or "http://localhost:11434"

        )

    elif rr_prov == "custom":

        rr_base = (s.RERANK_BASE_URL or "").strip() or None

    elif rr_prov == "local":

        rr_base = (s.RERANK_BASE_URL or "").strip() or None

    else:

        rr_base = (s.RERANK_BASE_URL or "").strip() or None

    rr_key_display = rr_key or rr_prov in ("none", "ollama", "local")

    return ProvidersResponse(

        llm=ProviderInfo(

            provider=s.LLM_PROVIDER,

            model=s.LLM_MODEL,

            base_url=s.LLM_BASE_URL,

            key_configured=llm_key,

            api_key_preview=_mask_key(s.LLM_API_KEY),

            effective_api_base=display_llm_api_base(s),

            connection_mode=s.LLM_CONNECTION_MODE,

        ),

        embed=ProviderInfo(

            provider=s.EMBED_PROVIDER,

            model=s.EMBED_MODEL,

            base_url=s.EMBED_BASE_URL,

            key_configured=emb_key,

            api_key_preview=_mask_key(s.EMBED_API_KEY),

            effective_api_base=display_embed_api_base(s),

            connection_mode=s.EMBED_CONNECTION_MODE,

        ),

        rerank=ProviderInfo(

            provider=s.RERANK_PROVIDER,

            model=str(rerank_model_display),

            base_url=rr_base,

            key_configured=rr_key_display,

            api_key_preview=_mask_key(s.RERANK_API_KEY),

            effective_api_base=rr_base if rr_prov not in ("none", "local") else None,

            connection_mode="official_api",

        ),

    )





@router.post("/providers/update", response_model=ProviderUpdateResponse)

async def update_providers(body: ProviderUpdateBody) -> ProviderUpdateResponse:

    """将配置写入 .env 并重载 Settings 与 Provider 缓存。"""

    _validate_provider_update(body)

    updates = _env_updates_for(body)

    try:

        merge_env_updates(_ENV_PATH, updates)

    except OSError as e:

        logger.error("写入 .env 失败: %s", e)

        raise HTTPException(500, detail=f"写入 .env 失败: {e}") from e



    try:

        reload_settings()

    except ValidationError as e:

        logger.error("配置重载校验失败: %s", e)

        raise HTTPException(400, detail=f"配置格式无效: {e}") from e



    clear_provider_caches()

    return ProviderUpdateResponse()


def _rag_settings_out() -> RagSettingsOut:
    s = get_settings()
    return RagSettingsOut(
        use_rerank=bool(s.RAG_USE_RERANK),
        top_k=clamp_rag_top_k(),
        top_k_min=RAG_TOP_K_MIN,
        top_k_max=RAG_TOP_K_MAX,
        min_score=float(getattr(s, "RAG_MIN_SCORE", 0.3)),
    )


def _rag_rerank_settings_out() -> RagRerankSettingsOut:
    return RagRerankSettingsOut(use_rerank=bool(get_settings().RAG_USE_RERANK))


@router.get("/rag/settings", response_model=RagSettingsOut)
async def get_rag_settings() -> RagSettingsOut:
    """RAG 检索：Rerank 开关与默认 Top-K。"""
    return _rag_settings_out()


@router.post("/rag/settings/update", response_model=ProviderUpdateResponse)
async def update_rag_settings(body: RagSettingsUpdateBody) -> ProviderUpdateResponse:
    if body.use_rerank is None and body.top_k is None and body.min_score is None:
        raise HTTPException(status_code=400, detail="请至少提供 use_rerank、top_k 或 min_score")
    updates: dict[str, str] = {}
    if body.use_rerank is not None:
        updates["RAG_USE_RERANK"] = "true" if body.use_rerank else "false"
    if body.top_k is not None:
        updates["RAG_TOP_K"] = str(clamp_rag_top_k(body.top_k))
    min_score_clamped: float | None = None
    if body.min_score is not None:
        min_score_clamped = max(0.0, min(1.0, float(body.min_score)))
        updates["RAG_MIN_SCORE"] = f"{min_score_clamped:.2f}"
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    clear_provider_caches()
    parts: list[str] = []
    if body.use_rerank is not None:
        parts.append("已开启 RAG Rerank" if body.use_rerank else "已关闭 RAG Rerank")
    if body.top_k is not None:
        parts.append(f"默认 Top-K 已设为 {clamp_rag_top_k()}")
    if min_score_clamped is not None:
        parts.append(f"相关性门槛已设为 {min_score_clamped:.2f}")
    return ProviderUpdateResponse(message="；".join(parts) if parts else "RAG 设置已更新")


# ===== Agent 行为 =====
def _agent_settings_out() -> AgentSettingsOut:
    s = get_settings()
    return AgentSettingsOut(
        max_steps=int(s.CHAT_AGENT_MAX_STEPS),
        max_steps_deep=int(s.CHAT_AGENT_MAX_STEPS_DEEP),
        use_skills=bool(s.CHAT_USE_SKILLS),
        skill_playbook=bool(s.CHAT_SKILL_PLAYBOOK),
        search_relevance_gate=bool(s.CHAT_SEARCH_RELEVANCE_GATE),
        search_relevance_threshold=float(s.CHAT_SEARCH_RELEVANCE_THRESHOLD),
    )


@router.get("/agent", response_model=AgentSettingsOut)
async def get_agent_settings() -> AgentSettingsOut:
    """Agent 行为：工具步数上限、技能开关、外搜相关性门控。"""
    return _agent_settings_out()


@router.post("/agent/update", response_model=ProviderUpdateResponse)
async def update_agent_settings(body: AgentSettingsUpdateBody) -> ProviderUpdateResponse:
    updates: dict[str, str] = {}
    if body.max_steps is not None:
        updates["CHAT_AGENT_MAX_STEPS"] = str(max(1, min(50, int(body.max_steps))))
    if body.max_steps_deep is not None:
        updates["CHAT_AGENT_MAX_STEPS_DEEP"] = str(max(1, min(100, int(body.max_steps_deep))))
    if body.use_skills is not None:
        updates["CHAT_USE_SKILLS"] = "true" if body.use_skills else "false"
    if body.skill_playbook is not None:
        updates["CHAT_SKILL_PLAYBOOK"] = "true" if body.skill_playbook else "false"
    if body.search_relevance_gate is not None:
        updates["CHAT_SEARCH_RELEVANCE_GATE"] = "true" if body.search_relevance_gate else "false"
    if body.search_relevance_threshold is not None:
        v = max(0.0, min(1.0, float(body.search_relevance_threshold)))
        updates["CHAT_SEARCH_RELEVANCE_THRESHOLD"] = f"{v:.2f}"
    if not updates:
        raise HTTPException(status_code=400, detail="未提供任何待更新字段")
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    return ProviderUpdateResponse(message="Agent 设置已更新")


# ===== 长期记忆注入 =====
def _memory_settings_out() -> MemorySettingsOut:
    s = get_settings()
    return MemorySettingsOut(
        inject_top_k=int(s.AGENT_MEMORY_INJECT_TOP_K),
        inject_min_score=float(s.AGENT_MEMORY_INJECT_MIN_SCORE),
    )


@router.get("/memory", response_model=MemorySettingsOut)
async def get_memory_settings() -> MemorySettingsOut:
    """长期记忆注入：每轮检索条数 + 最小相似度阈值。"""
    return _memory_settings_out()


@router.post("/memory/update", response_model=ProviderUpdateResponse)
async def update_memory_settings(body: MemorySettingsUpdateBody) -> ProviderUpdateResponse:
    updates: dict[str, str] = {}
    if body.inject_top_k is not None:
        updates["AGENT_MEMORY_INJECT_TOP_K"] = str(max(0, min(20, int(body.inject_top_k))))
    if body.inject_min_score is not None:
        v = max(0.0, min(1.0, float(body.inject_min_score)))
        updates["AGENT_MEMORY_INJECT_MIN_SCORE"] = f"{v:.2f}"
    if not updates:
        raise HTTPException(status_code=400, detail="未提供任何待更新字段")
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    return ProviderUpdateResponse(message="记忆注入设置已更新")


# ===== 外搜配置 =====
def _mask_api_key(value: str) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if len(v) <= 8:
        return v[:2] + "****"
    return v[:4] + "****"


def _web_search_settings_out() -> WebSearchSettingsOut:
    s = get_settings()
    prov = (s.WEB_SEARCH_PROVIDER or "auto").strip().lower()
    if prov not in {"auto", "searxng", "ddg"}:
        prov = "auto"
    raw_key = (s.SEMANTIC_SCHOLAR_API_KEY or "").strip()
    return WebSearchSettingsOut(
        provider=prov,  # type: ignore[arg-type]
        searxng_url=(s.SEARXNG_URL or "").strip(),
        semantic_scholar_api_key_configured=bool(raw_key),
        semantic_scholar_api_key_preview=_mask_api_key(raw_key),
    )


@router.get("/web-search", response_model=WebSearchSettingsOut)
async def get_web_search_settings() -> WebSearchSettingsOut:
    """外网检索：provider + SearXNG URL + Semantic Scholar API Key。"""
    return _web_search_settings_out()


@router.post("/web-search/update", response_model=ProviderUpdateResponse)
async def update_web_search_settings(body: WebSearchSettingsUpdateBody) -> ProviderUpdateResponse:
    updates: dict[str, str] = {}
    if body.provider is not None:
        updates["WEB_SEARCH_PROVIDER"] = body.provider
    if body.searxng_url is not None:
        updates["SEARXNG_URL"] = body.searxng_url.strip()
    if body.semantic_scholar_api_key is not None:
        # 空字符串显式清空
        updates["SEMANTIC_SCHOLAR_API_KEY"] = body.semantic_scholar_api_key.strip()
    if not updates:
        raise HTTPException(status_code=400, detail="未提供任何待更新字段")
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    return ProviderUpdateResponse(message="外搜设置已更新")


def _literature_search_settings_out() -> LiteratureSearchSettingsOut:
    s = get_settings()
    raw_key = (s.SERPAPI_KEY or "").strip()
    return LiteratureSearchSettingsOut(
        google_scholar_enabled=bool(s.LITERATURE_GOOGLE_SCHOLAR_ENABLED),
        serpapi_key_configured=bool(raw_key),
        serpapi_key_preview=_mask_api_key(raw_key),
    )


@router.get("/literature-search", response_model=LiteratureSearchSettingsOut)
async def get_literature_search_settings() -> LiteratureSearchSettingsOut:
    """文献检索源：Google Scholar（经 SerpApi，用户自带 key）开关与 key。"""
    return _literature_search_settings_out()


@router.post("/literature-search/update", response_model=ProviderUpdateResponse)
async def update_literature_search_settings(
    body: LiteratureSearchSettingsUpdateBody,
) -> ProviderUpdateResponse:
    updates: dict[str, str] = {}
    if body.serpapi_key is not None:
        # 空字符串显式清空
        updates["SERPAPI_KEY"] = body.serpapi_key.strip()
    if body.google_scholar_enabled is not None:
        updates["LITERATURE_GOOGLE_SCHOLAR_ENABLED"] = (
            "true" if body.google_scholar_enabled else "false"
        )
    if not updates:
        raise HTTPException(status_code=400, detail="未提供任何待更新字段")
    # 启用 Google Scholar 但既没有现存 key、本次也没传 key → 拦截，避免空跑
    if body.google_scholar_enabled:
        will_have_key = bool(
            (body.serpapi_key.strip() if body.serpapi_key is not None else "")
            or (get_settings().SERPAPI_KEY or "").strip()
        )
        if not will_have_key:
            raise HTTPException(
                status_code=400,
                detail="启用 Google Scholar 需先配置 SerpApi key",
            )
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    return ProviderUpdateResponse(message="文献检索源设置已更新")


@router.get("/rag/rerank", response_model=RagRerankSettingsOut)
async def get_rag_rerank_settings() -> RagRerankSettingsOut:
    """RAG 是否启用 Rerank 重排（关闭则仅用向量检索分数）。"""
    return _rag_rerank_settings_out()


@router.post("/rag/rerank/update", response_model=ProviderUpdateResponse)
async def update_rag_rerank_settings(
    body: RagRerankSettingsUpdateBody,
) -> ProviderUpdateResponse:
    return await update_rag_settings(RagSettingsUpdateBody(use_rerank=body.use_rerank))


def _translation_settings_out() -> TranslationSettingsOut:
    s = get_settings()
    prov = (s.FREE_TRANSLATE_PROVIDER or "bing").strip().lower()
    if prov not in {"google", "bing", "baidu", "libretranslate"}:
        prov = "bing"
    return TranslationSettingsOut(
        provider=prov,  # type: ignore[arg-type]
        libretranslate_base_url=(s.FREE_TRANSLATE_BASE_URL or "").strip()
        or "https://libretranslate.com",
        libretranslate_api_key_configured=bool(
            (s.FREE_TRANSLATE_API_KEY or "").strip()
        ),
        libretranslate_api_key_preview=_mask_key(s.FREE_TRANSLATE_API_KEY),
        baidu_app_id_configured=bool((s.BAIDU_FANYI_APP_ID or "").strip()),
        baidu_app_id_preview=_mask_key(s.BAIDU_FANYI_APP_ID),
        baidu_secret_configured=bool((s.BAIDU_FANYI_SECRET_KEY or "").strip()),
    )


@router.get("/translation", response_model=TranslationSettingsOut)
async def get_translation_settings() -> TranslationSettingsOut:
    """返回免费翻译引擎与 LibreTranslate / 百度官方 API 配置。"""
    return _translation_settings_out()


@router.post("/translation/update", response_model=ProviderUpdateResponse)
async def update_translation_settings(
    body: TranslationSettingsUpdateBody,
) -> ProviderUpdateResponse:
    prov = body.provider.strip().lower()
    if prov not in {"google", "bing", "baidu", "libretranslate"}:
        raise HTTPException(
            status_code=400,
            detail="provider 须为 google、bing、baidu 或 libretranslate",
        )
    updates: dict[str, str] = {
        "FREE_TRANSLATE_PROVIDER": prov,
        "FREE_TRANSLATE_BASE_URL": (body.libretranslate_base_url or "").strip()
        or "https://libretranslate.com",
    }
    if body.libretranslate_api_key.strip():
        updates["FREE_TRANSLATE_API_KEY"] = body.libretranslate_api_key.strip()
    if body.baidu_app_id.strip():
        updates["BAIDU_FANYI_APP_ID"] = body.baidu_app_id.strip()
    if body.baidu_secret_key.strip():
        updates["BAIDU_FANYI_SECRET_KEY"] = body.baidu_secret_key.strip()
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    return ProviderUpdateResponse(message="翻译配置已更新")


@router.post("/translation/test", response_model=TranslationTestResponse)
async def test_translation_settings(body: TranslationTestBody) -> TranslationTestResponse:
    text = (body.text or "Hello world").strip()
    if not text:
        raise HTTPException(status_code=400, detail="测试文本不能为空")
    try:
        translated = await translate_with_free_provider(
            text,
            target_lang="zh",
            provider=body.provider,  # type: ignore[arg-type]
        )
        return TranslationTestResponse(success=True, translated_text=translated)
    except Exception as e:
        return TranslationTestResponse(success=False, error=str(e))


@router.get("/stats", response_model=SystemStatsResponse)

async def get_stats(session: AsyncSession = Depends(get_db)) -> SystemStatsResponse:

    """系统统计（COUNT 聚合，不拉全表）。"""

    s = get_settings()



    total_papers = int(

        await session.scalar(select(func.count()).select_from(Paper)) or 0

    )

    by_status: dict[str, int] = {x.value: 0 for x in PaperStatus}

    pr = await session.execute(

        select(Paper.status, func.count(Paper.id)).group_by(Paper.status)

    )

    for st, cnt in pr.all():

        by_status[st.value] = int(cnt)



    total_tasks = int(

        await session.scalar(select(func.count()).select_from(AgentTask)) or 0

    )

    task_pending = int(

        await session.scalar(

            select(func.count())

            .select_from(AgentTask)

            .where(AgentTask.status == TaskStatus.pending)

        )

        or 0

    )

    task_running = int(

        await session.scalar(

            select(func.count())

            .select_from(AgentTask)

            .where(AgentTask.status == TaskStatus.running)

        )

        or 0

    )

    task_success = int(

        await session.scalar(

            select(func.count())

            .select_from(AgentTask)

            .where(AgentTask.status == TaskStatus.success)

        )

        or 0

    )

    task_failed = int(

        await session.scalar(

            select(func.count())

            .select_from(AgentTask)

            .where(AgentTask.status == TaskStatus.failed)

        )

        or 0

    )



    total_conv = int(

        await session.scalar(select(func.count()).select_from(Conversation)) or 0

    )



    v_available = False

    points_count = 0

    # 真实集合名带 (embed provider, model) 后缀；基名 s.QDRANT_COLLECTION 查不到。
    from app.rag.collection_names import current_chunks_collection

    chunks_collection = current_chunks_collection()

    try:

        from qdrant_client import AsyncQdrantClient



        client = AsyncQdrantClient(url=s.QDRANT_URL, timeout=5.0)

        try:

            await client.get_collections()

            v_available = True

            try:

                col = await client.get_collection(collection_name=chunks_collection)

                points_count = int(getattr(col, "points_count", 0) or 0)

            except Exception:

                points_count = 0

        finally:

            await client.close()

    except Exception as e:

        logger.debug("stats: Qdrant 不可用: %s", e)



    return SystemStatsResponse(

        papers=SystemStatsPaperBlock(total=total_papers, by_status=by_status),

        tasks=SystemStatsTasksBlock(

            total=total_tasks,

            pending=task_pending,

            running=task_running,

            success=task_success,

            failed=task_failed,

        ),

        vector_store=SystemStatsVectorBlock(

            available=v_available,

            collection=chunks_collection,

            points_count=points_count,

        ),

        conversations=SystemStatsConversationsBlock(total=total_conv),

    )





@router.post("/test", response_model=ConfigTestResponse)

async def test_provider(body: ConfigTestBody) -> ConfigTestResponse:

    """对 LLM / Embed / Rerank 发起最小探测请求并测量耗时。"""

    t0 = time.perf_counter()



    def _latency() -> int:

        return int((time.perf_counter() - t0) * 1000)



    try:

        reload_settings()

        clear_provider_caches()



        if body.provider_type == "llm":

            cfg = get_settings()

            if not llm_is_ready(cfg):

                return ConfigTestResponse(

                    success=False,

                    latency_ms=_latency(),

                    error=(

                        "LLM 未就绪：若选「自定义网关」须填 Base URL；官方 API 下须 API Key"

                        "（Ollama 可无 Key 但须 Base；Azure 须 Key+资源 URL）。保存后再测。"

                    ),

                )

            llm = get_llm_provider()

            await llm.chat(

                [{"role": "user", "content": "hi"}],

            )

            return ConfigTestResponse(success=True, latency_ms=_latency())



        if body.provider_type == "embed":

            cfg = get_settings()

            if not embed_is_ready(cfg):

                return ConfigTestResponse(

                    success=False,

                    latency_ms=_latency(),

                    error=(

                        "Embedding 未就绪：规则同 LLM（自定义网关须 Base URL；"

                        "官方 API 须 Key；Ollama 须 Base）。"

                    ),

                )

            emb = get_embed_provider()

            await emb.embed(["test"])

            return ConfigTestResponse(success=True, latency_ms=_latency())



        if body.provider_type == "rerank":

            try:

                rr = get_rerank_provider()

            except ValueError as e:

                return ConfigTestResponse(

                    success=False,

                    latency_ms=_latency(),

                    error=str(e),

                )

            await rr.rerank("test query", ["doc a", "doc b"], top_n=2)

            return ConfigTestResponse(success=True, latency_ms=_latency())



        return ConfigTestResponse(success=False, latency_ms=_latency(), error="未知类型")

    except ProviderError as e:

        cfg = get_settings()

        if body.provider_type == "llm":

            rb = resolve_llm_api_base(cfg) or (

                OPENAI_COMPAT_DEFAULT_BASE

                if cfg.LLM_PROVIDER == "openai"

                else ""

            )

            logger.warning(

                "LLM 探测 ProviderError provider=%s model=%s resolved_base=%s detail=%s",

                cfg.LLM_PROVIDER,

                cfg.LLM_MODEL,

                rb or "(none)",

                e,

            )

        return ConfigTestResponse(success=False, latency_ms=_latency(), error=str(e))

    except Exception as e:

        cfg = get_settings()

        if body.provider_type == "llm":

            rb = resolve_llm_api_base(cfg) or (

                OPENAI_COMPAT_DEFAULT_BASE

                if cfg.LLM_PROVIDER == "openai"

                else ""

            )

            logger.exception(

                "LLM 探测未预期异常 provider=%s model=%s resolved_base=%s",

                cfg.LLM_PROVIDER,

                cfg.LLM_MODEL,

                rb or "(none)",

            )

        return ConfigTestResponse(success=False, latency_ms=_latency(), error=str(e))


@router.get("/readiness", response_model=ReadinessResponse)
async def get_readiness(session: AsyncSession = Depends(get_db)) -> ReadinessResponse:
    """一键检测数据库、Qdrant、LLM、Embedding 及可选 Rerank/翻译。"""
    checks: list[ReadinessCheckItem] = []

    t0 = time.perf_counter()
    try:
        n = int(await session.scalar(select(func.count()).select_from(Paper)) or 0)
        checks.append(
            ReadinessCheckItem(
                id="database",
                label="数据库",
                ok=True,
                detail=f"可读写，当前文献 {n} 篇",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        )
    except Exception as e:
        checks.append(
            ReadinessCheckItem(
                id="database",
                label="数据库",
                ok=False,
                detail=str(e),
            )
        )

    s = get_settings()
    v_ok = False
    v_detail = ""
    t1 = time.perf_counter()
    try:
        from qdrant_client import AsyncQdrantClient

        client = AsyncQdrantClient(url=s.QDRANT_URL, timeout=5.0)
        try:
            await client.get_collections()
            v_ok = True
            v_detail = f"已连接 {s.QDRANT_URL}，集合 {s.QDRANT_COLLECTION}"
        finally:
            await client.close()
    except Exception as e:
        v_detail = str(e)
    checks.append(
        ReadinessCheckItem(
            id="qdrant",
            label="向量库 Qdrant",
            ok=v_ok,
            detail=v_detail,
            latency_ms=int((time.perf_counter() - t1) * 1000),
        )
    )

    for ptype, label in (("llm", "LLM"), ("embed", "Embedding")):
        r = await test_provider(ConfigTestBody(provider_type=ptype))  # type: ignore[arg-type]
        checks.append(
            ReadinessCheckItem(
                id=ptype,
                label=label,
                ok=r.success,
                detail=r.error,
                latency_ms=r.latency_ms,
            )
        )

    rr_provider = (s.RERANK_PROVIDER or "none").strip().lower()
    if rr_provider and rr_provider != "none":
        r = await test_provider(ConfigTestBody(provider_type="rerank"))
        checks.append(
            ReadinessCheckItem(
                id="rerank",
                label="Rerank",
                ok=r.success,
                required=False,
                detail=r.error,
                latency_ms=r.latency_ms,
            )
        )

    t2 = time.perf_counter()
    try:
        translated = await translate_with_free_provider("Hello", target_lang="zh")
        checks.append(
            ReadinessCheckItem(
                id="translation",
                label="划词/免费翻译",
                ok=bool(translated.strip()),
                required=False,
                detail=f"引擎 {s.FREE_TRANSLATE_PROVIDER}",
                latency_ms=int((time.perf_counter() - t2) * 1000),
            )
        )
    except Exception as e:
        checks.append(
            ReadinessCheckItem(
                id="translation",
                label="划词/免费翻译",
                ok=False,
                required=False,
                detail=str(e),
            )
        )

    ready = all(c.ok for c in checks if c.required)
    return ReadinessResponse(ready=ready, checks=checks)



@router.get("/multimodal")
async def get_multimodal() -> dict:
    s = get_settings()
    return {
        "provider": s.MULTIMODAL_PROVIDER or "none",
        "image_model": s.MULTIMODAL_IMAGE_MODEL,
        "vision_model": s.MULTIMODAL_VISION_MODEL,
        "base_url": s.MULTIMODAL_BASE_URL or "",
        "key_configured": bool((s.MULTIMODAL_API_KEY or "").strip()),
        "api_key_preview": _mask_key(s.MULTIMODAL_API_KEY),
        "ready": (s.MULTIMODAL_PROVIDER or "none").lower() not in ("", "none")
                 and bool((s.MULTIMODAL_API_KEY or "").strip() or (s.MULTIMODAL_BASE_URL or "").strip()),
    }


class MultimodalUpdateBody(BaseModel):
    provider: str = "openai_compat"
    base_url: str = ""
    api_key: str = ""
    image_model: str = ""
    vision_model: str = ""


@router.post("/multimodal/update", response_model=ProviderUpdateResponse)
async def update_multimodal(body: MultimodalUpdateBody) -> ProviderUpdateResponse:
    prov = (body.provider or "none").strip().lower() or "none"
    if prov not in {"none", "openai_compat"}:
        raise HTTPException(status_code=400, detail="provider 仅支持 none 或 openai_compat")
    updates: dict[str, str] = {"MULTIMODAL_PROVIDER": prov}
    if body.base_url:
        updates["MULTIMODAL_BASE_URL"] = body.base_url.strip()
    if body.api_key:
        updates["MULTIMODAL_API_KEY"] = body.api_key.strip()
    if body.image_model:
        updates["MULTIMODAL_IMAGE_MODEL"] = body.image_model.strip()
    if body.vision_model:
        updates["MULTIMODAL_VISION_MODEL"] = body.vision_model.strip()
    if prov == "none":
        # 清掉敏感字段，便于切换
        updates["MULTIMODAL_API_KEY"] = ""
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    clear_provider_caches()
    msg = "已关闭多模态" if prov == "none" else "多模态配置已更新"
    return ProviderUpdateResponse(message=msg)


@router.get("/tts")
async def get_tts() -> dict:
    s = get_settings()
    prov = (s.TTS_PROVIDER or "none").strip().lower()
    return {
        "provider": prov,
        "base_url": s.TTS_BASE_URL or "",
        "model": s.TTS_MODEL,
        "voice": s.TTS_VOICE,
        "key_configured": bool((s.TTS_API_KEY or "").strip()),
        "api_key_preview": _mask_key(s.TTS_API_KEY),
        "ready": prov not in ("", "none")
                 and bool((s.TTS_API_KEY or "").strip()),
    }


class TtsUpdateBody(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    voice: str = ""


@router.post("/tts/update", response_model=ProviderUpdateResponse)
async def update_tts(body: TtsUpdateBody) -> ProviderUpdateResponse:
    prov = (body.provider or "none").strip().lower() or "none"
    if prov not in {"none", "openai", "openai_compat"}:
        raise HTTPException(status_code=400, detail="provider 仅支持 none / openai / openai_compat")
    updates: dict[str, str] = {"TTS_PROVIDER": prov}
    if body.base_url:
        updates["TTS_BASE_URL"] = body.base_url.strip()
    if body.api_key:
        updates["TTS_API_KEY"] = body.api_key.strip()
    if body.model:
        updates["TTS_MODEL"] = body.model.strip()
    if body.voice:
        updates["TTS_VOICE"] = body.voice.strip()
    if prov == "none":
        updates["TTS_API_KEY"] = ""
    try:
        merge_env_updates(_ENV_PATH, updates)
        reload_settings()
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {e}") from e
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"配置格式无效: {e}") from e
    clear_provider_caches()
    msg = "已关闭 TTS" if prov == "none" else "TTS 配置已更新"
    return ProviderUpdateResponse(message=msg)

