# FastAPI 应用入口：路由注册、CORS、中间件、生命周期与后台任务。

import os
from pathlib import Path

from dotenv import dotenv_values

# 仅将「未在 Settings 中声明」的 .env 变量写入 os.environ（如 NO_PROXY），供 httpx 等使用。
# 若对 LLM_* 等整文件 load_dotenv，这些键会留在 os.environ 中；pydantic-settings 优先读环境变量，
# 导致设置页保存 .env 后重载仍显示旧值。
_backend_env = Path(__file__).resolve().parent.parent / ".env"
if _backend_env.is_file():
    from app.config import Settings

    for _k, _v in dotenv_values(_backend_env).items():
        if not _k or _v is None:
            continue
        if _k not in Settings.model_fields:
            os.environ.setdefault(_k, str(_v))

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from qdrant_client import AsyncQdrantClient

from app.api import (
    analysis,
    annotations,
    artifacts,
    auth,
    chat,
    citation_graph,
    config_api,
    documents,
    experiments,
    extractions,
    llm_presets,
    media,
    memories,
    papers,
    podcasts,
    skills,
    tasks,
    topics,
    translate,
    voice,
    workspaces,
)
from app.api.graph import router as graph_router
from app.config import get_settings, llm_is_ready, provider_key_warnings
from app.database import engine, init_db
from app.middleware import (
    AuthMiddleware,
    ErrorHandlingMiddleware,
    RequestLoggingMiddleware,
)
from app.tasks.scheduler import start_scheduler, stop_scheduler
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _ensure_storage_dirs() -> None:

    settings = get_settings()
    root = Path(settings.STORAGE_BASE_PATH).resolve()
    for sub in (
        "papers",
        "pending",
        "to_vectorize",
        "db",
        "media",
        "conversation_uploads",
    ):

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

    # embed / rerank / 多模态 / TTS 一并自检，缺 key 全部列出来（别只盯 LLM，避免用户「完全无感」）。
    warns = [w for w in provider_key_warnings(s) if w["id"] != "llm"]
    for w in warns:

        level = "必需" if w["required"] else "可选"
        logger.warning(
            "[%s] %s — 缺 %s，请在「设置」页或 .env 配置", level, w["detail"], w["env"]
        )


@asynccontextmanager
async def lifespan(app: FastAPI):

    import app.models  # noqa: F401 — 注册 ORM 元数据

    _ensure_storage_dirs()
    await _startup_checks()
    await init_db()

    # owner 播种失败绝不拖垮启动（鉴权问题单独排查，不让 app crash-loop）
    try:
        from app.auth import seed_owner

        await seed_owner()
    except Exception as e:
        logger.warning("[auth] seed_owner 失败（不阻塞启动）：%s", e)

    # 载入账户级激活的 LLM 预设到进程内 holder（无激活则回落 .env）。容错内置。
    try:
        from app.providers.active_llm import load_active_llm_from_db

        await load_active_llm_from_db()
    except Exception as e:
        logger.warning("[active_llm] 启动载入激活预设失败（回落 .env）：%s", e)

    start_scheduler()

    # 工具分派表 vs TOOL_SPECS 对账：不一致以前只有 LLM 真去调那个工具时
    # 才暴露成一句「未知工具」，启动时先喊出来。
    try:
        from app.agents.agent_executor import verify_tool_registry

        drift = verify_tool_registry()
        if any(drift.values()):
            logger.warning(
                "工具注册不一致：声明未实现=%s；实现未声明=%s",
                drift["declared_not_implemented"],
                drift["implemented_not_declared"],
            )
    except Exception as e:  # 对账本身不该拖垮启动
        logger.warning("工具注册对账失败（已吞）：%s", e)

    # 数据归属过滤钩子（多租户地基）——必须在任何 ORM 查询之前装上
    try:
        from app.scope import install_scope_hooks

        install_scope_hooks()
    except Exception as e:
        logger.warning("数据归属钩子安装失败（已吞，退化为不过滤）：%s", e)

    # 工具分组对账：新增工具忘了归组会被 build_tools_schema 兜底全量下发，
    # 结果是"渐进披露省 token"悄悄失效。这里让漂移可见。
    try:
        from app.agents.agent_executor import TOOL_SPECS
        from app.agents.tool_groups import verify_tool_groups

        gdrift = verify_tool_groups(TOOL_SPECS)
        if any(gdrift.values()):
            logger.warning(
                "工具分组漂移：未归组=%s；组内但未声明=%s",
                gdrift["ungrouped"],
                gdrift["grouped_but_undeclared"],
            )
    except Exception as e:
        logger.warning("工具分组对账失败（已吞）：%s", e)

    # 启动 MCP 客户端：连接 mcp.json 配置的所有 MCP servers，把它们的工具
    # 合并到 agent_executor.TOOL_SPECS 让 Allen 可以原生 function-calling 调到。
    # 任何启动失败仅 warn，不阻塞 backend。
    try:
        from app.agents.agent_executor import TOOL_SPECS
        from app.agents.mcp_client import get_mcp_manager

        mcp_mgr = get_mcp_manager()
        await mcp_mgr.start()
        if mcp_mgr.tool_count():
            TOOL_SPECS.extend(mcp_mgr.tools_spec())
            logger.info(
                "MCP：已合并 %d 个外部工具到 agent（servers=%s）",
                mcp_mgr.tool_count(),
                mcp_mgr.server_names(),
            )
    except Exception as e:
        logger.warning("MCP 启动异常（已吞，主流程继续）：%s", e)

    logger.info("StudyMate 后端已启动（含向量化调度器）")
    yield
    await stop_scheduler()

    # 关 MCP 子进程
    try:
        from app.agents.mcp_client import get_mcp_manager

        await get_mcp_manager().stop()
    except Exception as e:
        logger.warning("MCP 关闭异常（已吞）：%s", e)

    await engine.dispose()
    logger.info("StudyMate 后端已关闭")


app = FastAPI(title="StudyMate API", version="0.1.0", lifespan=lifespan)


app.add_middleware(AuthMiddleware)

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


app.include_router(auth.router, prefix="/api/auth", tags=["auth"])

app.include_router(chat.router, prefix="/api/chat", tags=["chat"])

app.include_router(papers.router, prefix="/api/papers", tags=["papers"])

app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks"])

app.include_router(translate.router, prefix="/api/translate", tags=["translate"])

app.include_router(extractions.router, prefix="/api/extractions", tags=["extractions"])

app.include_router(
    citation_graph.router, prefix="/api/citation-graph", tags=["citation-graph"]
)

app.include_router(podcasts.router, prefix="/api/podcasts", tags=["podcasts"])

app.include_router(artifacts.router, prefix="/api/artifacts", tags=["artifacts"])

app.include_router(analysis.router, prefix="/api/analysis", tags=["analysis"])

app.include_router(config_api.router, prefix="/api/config", tags=["config"])

app.include_router(
    llm_presets.router, prefix="/api/config/llm-presets", tags=["llm-presets"]
)

app.include_router(graph_router, prefix="/api/graph", tags=["graph"])

app.include_router(memories.router, prefix="/api/memories", tags=["memories"])

app.include_router(skills.router, prefix="/api/skills", tags=["skills"])

app.include_router(topics.router, prefix="/api/topics", tags=["topics"])

app.include_router(workspaces.router, prefix="/api/workspaces", tags=["workspaces"])

app.include_router(voice.router, prefix="/api/voice", tags=["voice"])

app.include_router(annotations.router, prefix="/api/annotations", tags=["annotations"])

app.include_router(documents.router, prefix="/api/documents", tags=["documents"])

app.include_router(media.router, prefix="/api/media", tags=["media"])

app.include_router(experiments.router, prefix="/api/experiments", tags=["experiments"])


# 把 conversation_uploads 目录挂成 /static/uploads，让前端能在用户消息气泡里
# 直接 <img src="/static/uploads/<conv_id>/<file>"> 加载用户当时附的图。
# 这条路径不需要鉴权——会话本就是单机单用户，文件名是 uuid 不可猜。
_upload_root = Path(get_settings().STORAGE_BASE_PATH).resolve() / "conversation_uploads"
_upload_root.mkdir(parents=True, exist_ok=True)
app.mount(
    "/static/uploads",
    StaticFiles(directory=str(_upload_root)),
    name="chat_uploads",
)


@app.get("/health")
async def health() -> dict[str, str]:

    return {"status": "ok"}
