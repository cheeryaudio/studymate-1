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
    reload_settings,
    resolve_llm_api_base,
)

from app.database import get_db

from app.models.conversation import Conversation

from app.models.paper import Paper, PaperStatus

from app.models.task import AgentTask, TaskStatus

from app.providers import ProviderError, get_embed_provider, get_llm_provider, get_rerank_provider

from app.provider_table import EMBED_PROVIDERS, LLM_PROVIDERS
from app.providers.registry import clear_provider_caches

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

)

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

        out = {

            "RERANK_PROVIDER": p,

            "RERANK_MODEL": body.model.strip() or "rerank-multilingual-v3.0",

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

        allowed = {"cohere", "none", "local"}

        if body.provider.strip().lower() not in allowed:

            raise HTTPException(

                400, detail=f"Rerank 供应商须为: {', '.join(sorted(allowed))}"

            )

        return





@router.get("", response_model=LegacyConfigResponse)

async def get_public_config_legacy() -> LegacyConfigResponse:

    """遗留：聚合运行配置（不含明文密钥）。"""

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





@router.get("/providers", response_model=ProvidersResponse)

async def get_providers() -> ProvidersResponse:

    """返回各供应商配置与脱敏后的密钥预览。"""

    s = get_settings()

    llm_key = llm_is_ready(s)

    emb_key = embed_is_ready(s)

    rr_key = bool(s.RERANK_API_KEY and str(s.RERANK_API_KEY).strip())

    rerank_model_display = (

        s.RERANK_MODEL

        if s.RERANK_PROVIDER == "cohere"

        else ("local" if s.RERANK_PROVIDER == "local" else "none")

    )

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

            base_url="https://api.cohere.ai" if s.RERANK_PROVIDER == "cohere" else None,

            key_configured=rr_key,

            api_key_preview=_mask_key(s.RERANK_API_KEY),

            effective_api_base=None,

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

    try:

        from qdrant_client import AsyncQdrantClient



        client = AsyncQdrantClient(url=s.QDRANT_URL, timeout=5.0)

        try:

            await client.get_collections()

            v_available = True

            try:

                col = await client.get_collection(collection_name=s.QDRANT_COLLECTION)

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

            collection=s.QDRANT_COLLECTION,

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


