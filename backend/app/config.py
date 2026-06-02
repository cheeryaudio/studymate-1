# 全局配置：使用 pydantic-settings 从环境变量与 .env 加载，供全应用注入使用。

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.provider_table import (
    ConnectionMode,
    official_default_embed_base,
    official_default_llm_base,
)

_BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _resolve_sqlite_db_path() -> Path:
    """优先 studymate.db；若仅有重命名前的 scholarmind.db 则沿用，避免空库。"""
    db_dir = (_BACKEND_ROOT / "storage" / "db").resolve()
    db_dir.mkdir(parents=True, exist_ok=True)
    new_db = db_dir / "studymate.db"
    legacy_db = db_dir / "scholarmind.db"
    if new_db.exists():
        return new_db
    if legacy_db.exists():
        return legacy_db
    return new_db


def _default_database_url() -> str:
    """SQLite 文件使用 backend 目录下的绝对路径，避免 cwd 不同导致无法建库。"""
    db_path = _resolve_sqlite_db_path()
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: Literal["development", "production"] = "development"

    # SQL echo 独立开关（与 APP_ENV 解耦）：默认关，避免每条 SQL 刷屏。
    # 调试 SQL 时在 .env 设 DB_ECHO=true 即可，不必把整个 APP_ENV 切回 development。
    DB_ECHO: bool = False

    # arq 任务队列（翻译等阻塞任务移出请求路径）。默认指向 compose 内 redis 服务。
    REDIS_URL: str = "redis://redis:6379/0"

    # 应用级登录（Phase 1：单用户正式登录，JWT）。nginx Basic Auth 边界保留作外层。
    AUTH_SECRET: str = ""               # JWT 签名密钥，必填（来自 .env）；为空则鉴权关闭
    AUTH_TOKEN_TTL_HOURS: int = 168     # token 有效期，默认 7 天
    ADMIN_USERNAME: str = ""            # 首次启动播种 owner 账号（空则不播种）
    ADMIN_PASSWORD: str = ""

    DATABASE_URL: str = Field(
        default_factory=_default_database_url,
        description="异步 SQLite 连接串（默认指向 backend/storage/db）",
    )
    STORAGE_BASE_PATH: str = Field(
        default="./storage",
        description="本地文件存储根目录",
    )

    # 供应商 ID 为自由字符串，便于 .env 向前兼容；合法值由 API 与 provider_table 校验。
    LLM_PROVIDER: str = "openai"
    LLM_CONNECTION_MODE: ConnectionMode = Field(
        default="official_api",
        description="official_api=走各厂商文档中的官方兼容根；custom_gateway=仅使用你填的 Base URL（Token 套餐/聚合网关等）",
    )
    LLM_BASE_URL: Optional[str] = None
    LLM_API_KEY: Optional[str] = None
    LLM_MODEL: str = "gpt-4o-mini"

    EMBED_PROVIDER: str = "openai"
    EMBED_CONNECTION_MODE: ConnectionMode = Field(
        default="official_api",
        description="同 LLM_CONNECTION_MODE",
    )
    EMBED_BASE_URL: Optional[str] = None
    EMBED_API_KEY: Optional[str] = None
    EMBED_MODEL: str = "text-embedding-3-small"
    # 全进程并发 embedding 请求上限。批量向量化（多篇论文同时排队）会从
    # 多个后台任务同时打 embedding API，过高会被限流/拒绝。在 embedding
    # provider 单例上用信号量卡住，覆盖所有调用路径（scheduler / agent 工具 /
    # 单篇 API / RAG 查询）。
    EMBED_MAX_CONCURRENCY: int = 3

    RERANK_PROVIDER: str = "none"
    RERANK_API_KEY: Optional[str] = None
    RERANK_MODEL: str = "rerank-multilingual-v3.0"
    RERANK_BASE_URL: Optional[str] = None

    # 多模态（图像生成 / 分析）：未配置时多媒体区会提示用户在设置中配置。
    # 兼容 OpenAI 形态接口（gpt-image-1 / DALL-E / 兼容网关均可）。
    MULTIMODAL_PROVIDER: str = Field(
        default="none",
        description="多模态供应商：none=未配置；openai_compat=OpenAI 兼容图像接口",
    )
    MULTIMODAL_BASE_URL: Optional[str] = None
    MULTIMODAL_API_KEY: Optional[str] = None
    MULTIMODAL_IMAGE_MODEL: str = Field(
        default="gpt-image-1",
        description="图像生成模型 ID（OpenAI 兼容）",
    )
    MULTIMODAL_VISION_MODEL: str = Field(
        default="gpt-4o-mini",
        description="图像分析（vision）模型 ID；可与主 LLM 不同",
    )

    # TTS（文本转语音）：助手消息底部 🔊 播放按钮 → /api/voice/synthesize
    # 兼容 OpenAI audio.speech 接口（tts-1 / gpt-4o-mini-tts / 自有 mimo-v2-tts 等）
    TTS_PROVIDER: str = Field(
        default="none",
        description="TTS 供应商：none=未配置；openai=OpenAI；openai_compat=OpenAI 兼容自有网关",
    )
    TTS_BASE_URL: Optional[str] = None
    TTS_API_KEY: Optional[str] = None
    TTS_MODEL: str = Field(
        default="tts-1",
        description="TTS 模型 ID（OpenAI 兼容）",
    )
    TTS_VOICE: str = Field(
        default="alloy",
        description="发音人名称（OpenAI 兼容声学风格，如 alloy/echo/fable/nova/shimmer）",
    )
    RAG_USE_RERANK: bool = Field(
        default=True,
        description="RAG 检索是否调用 Rerank 重排；关闭则仅用向量相似度排序，可节省算力",
    )
    RAG_TOP_K: int = Field(
        default=5,
        ge=1,
        le=30,
        description="RAG 默认召回片段数（Top-K）；Agent 可在单次工具调用中覆盖",
    )

    FREE_TRANSLATE_PROVIDER: str = Field(
        default="bing",
        description="免费翻译默认引擎：google | bing | baidu | libretranslate",
    )
    FREE_TRANSLATE_BASE_URL: str = Field(
        default="https://libretranslate.com",
        description="LibreTranslate 兼容免费翻译接口根地址；可改为自建服务",
    )
    FREE_TRANSLATE_API_KEY: Optional[str] = None
    BAIDU_FANYI_APP_ID: Optional[str] = None
    BAIDU_FANYI_SECRET_KEY: Optional[str] = None

    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_COLLECTION: str = "studymate_chunks"
    QDRANT_MEMORY_COLLECTION: str = Field(
        default="studymate_memory",
        description="长期 agent memory 的独立 Qdrant 集合；与论文片段分开存放",
    )

    AGENT_MEMORY_INJECT_TOP_K: int = Field(
        default=5,
        description="每次 agent_loop 起手，按当前用户消息检索注入的长期记忆条数",
    )
    AGENT_MEMORY_INJECT_MIN_SCORE: float = Field(
        default=0.45,
        description="检索注入的最小相似度阈值（0-1），低于则不注入",
    )

    CHAT_TOOL_ROUTER: str = Field(
        default="hybrid",
        description="仅 Plan 模式拆步用：hybrid=LLM 选工具失败则关键词；Ask/Agent 走 agent_loop",
    )
    CHAT_USE_AGENT_LOOP: bool = Field(
        default=True,
        description="Ask/Agent 模式使用多步 Agent 循环（工具驱动整套系统）",
    )
    CHAT_AGENT_MAX_STEPS: int = Field(
        default=8,
        description="单次对话 Agent 最多工具调用轮数（ask 模式）",
    )
    CHAT_AGENT_MAX_STEPS_DEEP: int = Field(
        default=30,
        description="agent 模式（深度任务）的工具调用上限。用于多步研究/产出/排错等长链",
    )

    FETCH_URL_MAX_BYTES: int = Field(
        default=2_000_000,
        description="fetch_url 工具单次抓取最大字节数，超出截断",
    )
    WORKSPACE_MAX_FILE_BYTES: int = Field(
        default=1_000_000,
        description="agent workspace 单文件写入上限（字节）",
    )

    WEB_SEARCH_PROVIDER: str = Field(
        default="auto",
        description="auto（SEARXNG_URL 有就用，否则 DDG）| searxng | ddg",
    )
    SEARXNG_URL: str = Field(
        default="",
        description="SearXNG 实例根 URL（例 http://host.docker.internal:8081）。空则禁用此后端",
    )
    AGENT_DISPLAY_NAME: str = Field(
        default="Allen",
        description="对话 AI 显示名称；人格详见 app/agents/identity/identity.md",
    )
    CHAT_USE_SKILLS: bool = Field(
        default=True,
        description="启用 SKILL.md 预设技能（关键词匹配，减少 LLM 重复规划）",
    )
    CHAT_SKILL_PLAYBOOK: bool = Field(
        default=True,
        description="匹配到含 playbook 的技能时确定性执行工具链（不逐步问 LLM 选工具）",
    )
    CHAT_SKILL_MAX_PLAYBOOK_STEPS: int = Field(
        default=8,
        description="单条技能 playbook 最多执行的工具步数",
    )

    CHAT_SEARCH_RELEVANCE_GATE: bool = Field(
        default=True,
        description="对话检索时，下载入库前用 LLM 评估每篇候选与用户原始请求的相关性，剔除明显跑题的结果",
    )
    CHAT_SEARCH_RELEVANCE_THRESHOLD: float = Field(
        default=0.55,
        description=(
            "相关性评分阈值（0-1），低于该值的候选不会进入下载候选列表。"
            "0.4 太宽容，常把 arXiv NLP/CV 论文漏进来；0.55 严格剔除仅共享关键词的边缘项"
        ),
    )

    NOTIFY_DISCORD_WEBHOOK_URL: str = Field(
        default="",
        description=(
            "Discord webhook URL（在 channel 设置 → 整合 → Webhook 创建后复制）。"
            "非空时，符合「长任务」条件的对话完成后会推一条嵌入式消息（含用户问题、"
            "工具调用次数、耗时、最终回复摘要）。触发条件：调用过 update_task_plan / "
            "工具调用 ≥5 / 总耗时 ≥30s 之一即可。"
        ),
    )
    NOTIFY_PUBLIC_URL_BASE: str = Field(
        default="",
        description=(
            "对外可访问的 StudyMate 前端 URL base（如 https://studymate.example.com）。"
            "非空时，Discord 通知里会附对话页面的可点击链接。空则不附。"
        ),
    )
    NOTIFY_LONG_TASK_MIN_SECONDS: float = Field(
        default=30.0,
        description="长任务触发通知的最小耗时阈值（秒）；低于该值且工具调用 <5 且无 plan 时不推送",
    )
    NOTIFY_LONG_TASK_MIN_TOOLS: int = Field(
        default=5,
        description="长任务触发通知的最小工具调用次数阈值",
    )

    SEMANTIC_SCHOLAR_API_KEY: str = Field(
        default="",
        description="可选，提升 Semantic Scholar 配额；申请：https://www.semanticscholar.org/product/api",
    )


OPENAI_COMPAT_DEFAULT_BASE = "https://api.openai.com/v1"


def resolve_llm_api_base(s: Settings) -> str | None:
    """OpenAI SDK 的 base_url：None 表示使用 SDK 对 OpenAI 官方的默认 host。"""
    explicit = (s.LLM_BASE_URL or "").strip()
    if s.LLM_CONNECTION_MODE == "custom_gateway":
        return explicit or None
    if explicit:
        return explicit
    return official_default_llm_base(s.LLM_PROVIDER)


def resolve_embed_api_base(s: Settings) -> str | None:
    explicit = (s.EMBED_BASE_URL or "").strip()
    if s.EMBED_CONNECTION_MODE == "custom_gateway":
        return explicit or None
    if explicit:
        return explicit
    return official_default_embed_base(s.EMBED_PROVIDER)


def display_llm_api_base(s: Settings) -> str | None:
    """界面展示：解析后的实际请求根（含官方默认值）。"""
    r = resolve_llm_api_base(s)
    if r:
        return r
    if s.LLM_PROVIDER == "openai" and s.LLM_CONNECTION_MODE == "official_api":
        return OPENAI_COMPAT_DEFAULT_BASE
    return None


def display_embed_api_base(s: Settings) -> str | None:
    r = resolve_embed_api_base(s)
    if r:
        return r
    if s.EMBED_PROVIDER == "openai" and s.EMBED_CONNECTION_MODE == "official_api":
        return OPENAI_COMPAT_DEFAULT_BASE
    return None


def _has_api_key(val: Optional[str]) -> bool:
    return bool(val and str(val).strip())


def llm_is_ready(s: Settings) -> bool:
    key = _has_api_key(s.LLM_API_KEY)
    base = bool((s.LLM_BASE_URL or "").strip())
    mode = s.LLM_CONNECTION_MODE
    prov = (s.LLM_PROVIDER or "").strip().lower() or "openai"

    if mode == "custom_gateway":
        if not base:
            return False
        if prov == "ollama":
            return True
        return key

    if prov == "ollama":
        return base
    if prov == "custom":
        return base
    if prov == "azure_openai":
        return key and base
    if not key:
        return False
    preset = official_default_llm_base(prov)
    if preset is None and prov != "openai":
        return base
    return True


def embed_is_ready(s: Settings) -> bool:
    key = _has_api_key(s.EMBED_API_KEY)
    base = bool((s.EMBED_BASE_URL or "").strip())
    mode = s.EMBED_CONNECTION_MODE
    prov = (s.EMBED_PROVIDER or "").strip().lower() or "openai"

    if mode == "custom_gateway":
        if not base:
            return False
        if prov == "ollama":
            return True
        return key

    if prov == "ollama":
        return base
    if prov == "custom":
        return base
    if prov == "azure_openai":
        return key and base
    if not key:
        return False
    preset = official_default_embed_base(prov)
    if preset is None and prov != "openai":
        return base
    return True


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    """清除缓存并从环境变量 /.env 重新加载配置。"""
    get_settings.cache_clear()
    return get_settings()
