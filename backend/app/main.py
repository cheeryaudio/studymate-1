# FastAPI 应用入口：路由注册、CORS、中间件、生命周期与后台任务。

from pathlib import Path

from dotenv import load_dotenv

# 将 .env 中未在 Settings 声明的变量（如 NO_PROXY）写入 os.environ，供 httpx 等识别
_backend_env = Path(__file__).resolve().parent.parent / ".env"
if _backend_env.is_file():
    load_dotenv(_backend_env, override=False)

from contextlib import asynccontextmanager

from fastapi import FastAPI

from fastapi.middleware.cors import CORSMiddleware

from qdrant_client import AsyncQdrantClient



from app.api import chat, config_api, papers, research, tasks

from app.config import get_settings, llm_is_ready

from app.database import engine, init_db

from app.middleware import ErrorHandlingMiddleware, RequestLoggingMiddleware

from app.tasks.scheduler import start_scheduler, stop_scheduler

from app.utils.logger import get_logger



logger = get_logger(__name__)





def _ensure_storage_dirs() -> None:

    settings = get_settings()

    root = Path(settings.STORAGE_BASE_PATH).resolve()

    for sub in ("papers", "pending", "to_vectorize", "db"):

        (root / sub).mkdir(parents=True, exist_ok=True)

    logger.info("存储目录已检查: %s", root)





async def _startup_checks() -> None:

    s = get_settings()

    try:

        client = AsyncQdrantClient(url=s.QDRANT_URL, timeout=5.0)

        try:

            await client.get_collections()

            logger.info("Qdrant 连通性: 正常 (%s)", s.QDRANT_URL)

        finally:

            await client.close()

    except Exception as e:

        logger.warning("Qdrant 连通性检查失败（服务仍会启动）: %s", e)



    if llm_is_ready(s):

        logger.info("LLM 配置: 已就绪（含 API Key 或 Ollama Base URL）")

    else:

        logger.warning(

            "LLM 配置: 未就绪（云厂商需 API Key；Ollama 需 LLM_BASE_URL，Docker 下访问宿主机请用 host.docker.internal）"

        )





@asynccontextmanager

async def lifespan(app: FastAPI):

    import app.models  # noqa: F401 — 注册 ORM 元数据



    _ensure_storage_dirs()

    await _startup_checks()

    await init_db()



    start_scheduler()

    logger.info("ScholarMind 后端已启动（含向量化调度器）")



    yield



    await stop_scheduler()

    await engine.dispose()

    logger.info("ScholarMind 后端已关闭")





app = FastAPI(title="ScholarMind API", version="0.1.0", lifespan=lifespan)



app.add_middleware(ErrorHandlingMiddleware)

app.add_middleware(RequestLoggingMiddleware)



settings = get_settings()

if settings.APP_ENV == "development":

    app.add_middleware(

        CORSMiddleware,

        allow_origins=[

            "http://localhost:5173",

            "http://127.0.0.1:5173",

        ],

        allow_credentials=True,

        allow_methods=["*"],

        allow_headers=["*"],

    )



app.include_router(chat.router, prefix="/api/chat", tags=["chat"])

app.include_router(research.router, prefix="/api/research", tags=["research"])

app.include_router(papers.router, prefix="/api/papers", tags=["papers"])

app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks"])

app.include_router(config_api.router, prefix="/api/config", tags=["config"])





@app.get("/health")

async def health() -> dict[str, str]:

    return {"status": "ok"}


