# 全局配置：使用 pydantic-settings 从环境变量与 .env 加载，供全应用注入使用。

from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    AUTH_SECRET: str = ""  # JWT 签名密钥，必填（来自 .env）；为空则鉴权关闭
    AUTH_TOKEN_TTL_HOURS: int = 168  # token 有效期，默认 7 天
    ADMIN_USERNAME: str = ""  # 首次启动播种 owner 账号（空则不播种）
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
    LLM_BASE_URL: str | None = None
    LLM_API_KEY: str | None = None
    LLM_MODEL: str = "gpt-4o-mini"

    EMBED_PROVIDER: str = "openai"
    EMBED_CONNECTION_MODE: ConnectionMode = Field(
        default="official_api",
        description="同 LLM_CONNECTION_MODE",
    )
    EMBED_BASE_URL: str | None = None
    EMBED_API_KEY: str | None = None
    EMBED_MODEL: str = "text-embedding-3-small"
    # 全进程并发 embedding 请求上限。批量向量化（多篇论文同时排队）会从
    # 多个后台任务同时打 embedding API，过高会被限流/拒绝。在 embedding
    # provider 单例上用信号量卡住，覆盖所有调用路径（scheduler / agent 工具 /
    # 单篇 API / RAG 查询）。
    EMBED_MAX_CONCURRENCY: int = 3

    RERANK_PROVIDER: str = "none"
    RERANK_API_KEY: str | None = None
    RERANK_MODEL: str = "rerank-multilingual-v3.0"
    RERANK_BASE_URL: str | None = None

    # 多模态（图像生成 / 分析）：未配置时多媒体区会提示用户在设置中配置。
    # 兼容 OpenAI 形态接口（gpt-image-1 / DALL-E / 兼容网关均可）。
    MULTIMODAL_PROVIDER: str = Field(
        default="none",
        description="多模态供应商：none=未配置；openai_compat=OpenAI 兼容图像接口",
    )
    MULTIMODAL_BASE_URL: str | None = None
    MULTIMODAL_API_KEY: str | None = None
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
    TTS_BASE_URL: str | None = None
    TTS_API_KEY: str | None = None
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
    RAG_RECALL_MULTIPLIER: int = Field(
        default=3,
        ge=1,
        le=20,
        description=(
            "rerank 前的候选池倍数：向量召回 top_k * 该值 条再交给 reranker 精排。"
            "调大让 reranker 有更丰富的候选可选（尤其配合单篇配额提升覆盖率），代价是 rerank 略增耗时。"
        ),
    )
    RAG_MAX_CHUNKS_PER_PAPER: int = Field(
        default=3,
        ge=0,
        description=(
            "单篇论文在最终结果里的 chunk 上限（0=不限）。>0 时避免某一篇的多个 chunk 挤占 "
            "top_k、挤掉其它相关论文，提升「一对多」查询的论文覆盖率（多样性约束）。"
            "评测：cap=3 让 recall@10 0.84→0.92、nDCG 0.865→0.917，MRR/hit@1 不变；"
            "cap=2 召回更高(0.94)但小 top_k 下可能稀释聚焦答案。"
        ),
    )
    RAG_MIN_SCORE: float = Field(
        default=0.35,
        ge=0.0,
        le=1.0,
        description=(
            "库检索片段的最低分数门槛：低于此分的片段视为不相关、不喂给 LLM，"
            "避免域外问题召回垃圾上下文导致幻觉。对 rerank 分与向量余弦分通用"
            "（实测相关片段 ≥0.6、域外 <0.27；0.35 可挡掉偶发 0.31 假阳性）。"
            "设 0 关闭过滤。可在设置页调。"
        ),
    )

    RAG_CONTEXTUAL_CHUNKS: bool = Field(
        default=False,
        description=(
            "上下文化分块：嵌入每个 chunk 前前置论文标题，让孤立片段带上文档语境，"
            "提升覆盖率/缩写召回（Anthropic contextual retrieval 思路）。开启后集合名加 "
            "_ctx 后缀，与非上下文化向量隔离，需重嵌入。query 端不加前缀（仅文档侧）。"
        ),
    )

    FREE_TRANSLATE_PROVIDER: str = Field(
        default="bing",
        description="免费翻译默认引擎：google | bing | baidu | libretranslate",
    )
    FREE_TRANSLATE_BASE_URL: str = Field(
        default="https://libretranslate.com",
        description="LibreTranslate 兼容免费翻译接口根地址；可改为自建服务",
    )
    FREE_TRANSLATE_API_KEY: str | None = None
    BAIDU_FANYI_APP_ID: str | None = None
    BAIDU_FANYI_SECRET_KEY: str | None = None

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
    SCOPE_MODE: Literal["off", "compat", "strict"] = Field(
        default="compat",
        description=(
            "数据归属过滤（多租户）。off=不过滤（改动前行为）；"
            "compat=自己的+无主的（默认，单人使用与 off 等价）；"
            "strict=只看自己的（真正开多用户时用，需先让 worker 带上 owner）"
        ),
    )
    CHAT_AGENT_TOOL_DISCLOSURE: Literal["progressive", "full"] = Field(
        default="progressive",
        description=(
            "工具 schema 下发策略。progressive=只发基础工具+已加载组（省 85% schema token，"
            "并提高工具选择准确率）；full=每步全量下发 83 个工具（旧行为，出问题时回退用）"
        ),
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

    OPENALEX_API_KEY: str = Field(
        default="",
        description="可选，OpenAlex API key（2026.02 起建议带 key，每 key 含 $1/天免费额度）；"
        "申请：https://openalex.org/ 。留空则走 polite pool（带 mailto）。",
    )
    OPENALEX_MAILTO: str = Field(
        default="studymate@research.tool",
        description="OpenAlex polite pool 联系邮箱，随请求一起发送以获得更稳定的限速。",
    )

    SERPAPI_KEY: str = Field(
        default="",
        description="可选，SerpApi key（用于通过 SerpApi 转售接口检索 Google Scholar）；"
        "按查询计费，由用户自带。申请：https://serpapi.com/",
    )
    LITERATURE_GOOGLE_SCHOLAR_ENABLED: bool = Field(
        default=False,
        description="是否启用 Google Scholar（经 SerpApi）作为文献检索源。"
        "仅在启用且已配置 SERPAPI_KEY 时才会加入默认检索源。",
    )
    SEARCH_SOURCE_DEADLINE: float = Field(
        default=12.0,
        ge=2.0,
        description=(
            "多源文献检索合并的软截止秒数：到点未返回的源（如本机 IP 被 arXiv "
            "持续 429 卡到超时）直接放弃，先用已完成源的结果，避免整次搜索被最慢"
            "的源拖到 30s+。"
        ),
    )
    ARXIV_API_BASE: str = Field(
        default="http://export.arxiv.org/api/query",
        description=(
            "arXiv Atom API 根地址。本机 IP 被官方持续 429 时，可改指向自建镜像/"
            "反代（任何转发到 export.arxiv.org 的 URL 都行）。"
        ),
    )
    ARXIV_PROXY: str = Field(
        default="",
        description=(
            "仅 arXiv 请求走的 HTTP(S) 代理（如 http://host:port）。本机无全局代理时，"
            "给 arXiv 单独挂一个能绕开 IP 限速的出口即可恢复该源；留空则直连。"
        ),
    )
    ARXIV_MIN_INTERVAL_SECONDS: float = Field(
        default=3.0,
        ge=0.0,
        description=(
            "进程内对 arXiv 的最小请求间隔（官方建议 ≥3s）。礼貌限速，显著降低 429。"
        ),
    )

    # ===== 外部调用统一重试（见 utils/retry.py）=====
    EXTERNAL_RETRY_ATTEMPTS: int = Field(
        default=4,
        description="出网调用（rerank/翻译/检索源/抓取等）默认总尝试次数（含首次）。",
    )
    EXTERNAL_RETRY_BASE_DELAY: float = Field(
        default=1.0, description="重试基础退避秒数（指数退避起点）。"
    )
    EXTERNAL_RETRY_MAX_DELAY: float = Field(
        default=30.0, description="重试单次退避上限秒数。"
    )
    EMBED_RETRY_ATTEMPTS: int = Field(
        default=5,
        description="Embedding 调用总尝试次数（含首次）。后台向量化遇供应商限额时需更长重试。",
    )
    EMBED_RETRY_MAX_DELAY: float = Field(
        default=60.0, description="Embedding 重试单次退避上限秒数（限额窗口可能较长）。"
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


def _has_api_key(val: str | None) -> bool:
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


def provider_key_warnings(s: Settings) -> list[dict]:
    """未就绪 / 缺 API Key 的供应商清单，供启动日志、状态端点、前端横幅复用。

    每项：{id, label, env, detail, required}。required=True 的（LLM/embed）会拦核心功能，
    应当醒目提示；optional 的（rerank/多模态/TTS）仅当用户启用了该供应商但没配 key 才列出。
    """
    out: list[dict] = []

    if not llm_is_ready(s):
        out.append(
            {
                "id": "llm",
                "label": "LLM",
                "env": "LLM_API_KEY",
                "detail": "LLM 未配置，对话无法进行",
                "required": True,
            }
        )
    if not embed_is_ready(s):
        out.append(
            {
                "id": "embed",
                "label": "Embedding",
                "env": "EMBED_API_KEY",
                "detail": "Embedding 未配置，RAG 检索 / 向量化无法使用",
                "required": True,
            }
        )

    rprov = (s.RERANK_PROVIDER or "none").strip().lower()
    if rprov not in ("none", "local", "ollama", "custom") and not _has_api_key(
        s.RERANK_API_KEY
    ):
        out.append(
            {
                "id": "rerank",
                "label": f"Rerank（{rprov}）",
                "env": "RERANK_API_KEY",
                "detail": f"Rerank（{rprov}）已启用但缺 API Key，检索精排不可用",
                "required": False,
            }
        )

    mprov = (s.MULTIMODAL_PROVIDER or "none").strip().lower()
    if mprov not in ("", "none") and not _has_api_key(s.MULTIMODAL_API_KEY):
        out.append(
            {
                "id": "multimodal",
                "label": "多模态",
                "env": "MULTIMODAL_API_KEY",
                "detail": "多模态已启用但缺 API Key，图像理解 / 生成不可用",
                "required": False,
            }
        )

    tprov = (s.TTS_PROVIDER or "none").strip().lower()
    if tprov not in ("", "none") and not _has_api_key(s.TTS_API_KEY):
        out.append(
            {
                "id": "tts",
                "label": "TTS",
                "env": "TTS_API_KEY",
                "detail": "TTS 已启用但缺 API Key，语音 / 播客不可用",
                "required": False,
            }
        )

    return out


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    """清除缓存并从环境变量 /.env 重新加载配置。"""
    get_settings.cache_clear()
    return get_settings()
