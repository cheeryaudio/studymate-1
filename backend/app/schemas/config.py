# 配置与供应商测试 API 的 Pydantic 模型。



from typing import Dict, Literal, Optional



from pydantic import BaseModel, ConfigDict, Field





class ProviderInfo(BaseModel):

    model_config = ConfigDict(protected_namespaces=())



    provider: str

    model: str

    base_url: Optional[str] = None

    key_configured: bool = False

    api_key_preview: Optional[str] = None

    effective_api_base: Optional[str] = Field(
        default=None,
        description="后端实际用于请求的 Base URL（含供应商默认值，便于排查走错域名）",
    )

    connection_mode: Literal["official_api", "custom_gateway"] = "official_api"





class ProvidersResponse(BaseModel):

    llm: ProviderInfo

    embed: ProviderInfo

    rerank: ProviderInfo





class ConfigTestBody(BaseModel):

    provider_type: Literal["llm", "embed", "rerank"]





class ConfigTestResponse(BaseModel):

    success: bool

    latency_ms: int

    error: Optional[str] = None





class ProviderUpdateBody(BaseModel):

    provider_type: Literal["llm", "embed", "rerank"]

    provider: str = ""

    api_key: str = ""

    model: str = ""

    base_url: str = ""

    connection_mode: Literal["official_api", "custom_gateway"] = "official_api"





class ProviderUpdateResponse(BaseModel):

    success: bool = True

    message: str = "配置已更新，重新加载供应商成功"





class SystemStatsPaperBlock(BaseModel):

    total: int

    by_status: Dict[str, int]





class SystemStatsTasksBlock(BaseModel):

    total: int

    pending: int

    running: int

    success: int

    failed: int





class SystemStatsVectorBlock(BaseModel):

    available: bool

    collection: str

    points_count: int





class SystemStatsConversationsBlock(BaseModel):

    total: int





class SystemStatsResponse(BaseModel):

    papers: SystemStatsPaperBlock

    tasks: SystemStatsTasksBlock

    vector_store: SystemStatsVectorBlock

    conversations: SystemStatsConversationsBlock


class RagRerankSettingsOut(BaseModel):
    use_rerank: bool = True


class RagRerankSettingsUpdateBody(BaseModel):
    use_rerank: bool


class RagSettingsOut(BaseModel):
    use_rerank: bool = True
    top_k: int = 5
    top_k_min: int = 1
    top_k_max: int = 30
    min_score: float = 0.3


class RagSettingsUpdateBody(BaseModel):
    use_rerank: bool | None = None
    top_k: int | None = None
    min_score: float | None = None


# ----- Agent 行为 -----
class AgentSettingsOut(BaseModel):
    max_steps: int
    max_steps_deep: int
    use_skills: bool
    skill_playbook: bool
    search_relevance_gate: bool
    search_relevance_threshold: float


class AgentSettingsUpdateBody(BaseModel):
    max_steps: Optional[int] = None
    max_steps_deep: Optional[int] = None
    use_skills: Optional[bool] = None
    skill_playbook: Optional[bool] = None
    search_relevance_gate: Optional[bool] = None
    search_relevance_threshold: Optional[float] = None


# ----- 长期记忆注入 -----
class MemorySettingsOut(BaseModel):
    inject_top_k: int
    inject_min_score: float


class MemorySettingsUpdateBody(BaseModel):
    inject_top_k: Optional[int] = None
    inject_min_score: Optional[float] = None


# ----- 外搜配置 -----
class WebSearchSettingsOut(BaseModel):
    provider: Literal["auto", "searxng", "ddg"] = "auto"
    searxng_url: str = ""
    semantic_scholar_api_key_configured: bool = False
    semantic_scholar_api_key_preview: Optional[str] = None


class WebSearchSettingsUpdateBody(BaseModel):
    provider: Optional[Literal["auto", "searxng", "ddg"]] = None
    searxng_url: Optional[str] = None
    semantic_scholar_api_key: Optional[str] = None


class LiteratureSearchSettingsOut(BaseModel):
    google_scholar_enabled: bool = False
    serpapi_key_configured: bool = False
    serpapi_key_preview: Optional[str] = None


class LiteratureSearchSettingsUpdateBody(BaseModel):
    google_scholar_enabled: Optional[bool] = None
    serpapi_key: Optional[str] = None


class TranslationSettingsOut(BaseModel):
    provider: Literal["google", "bing", "baidu", "libretranslate"] = "bing"
    libretranslate_base_url: str = "https://libretranslate.com"
    libretranslate_api_key_configured: bool = False
    libretranslate_api_key_preview: Optional[str] = None
    baidu_app_id_configured: bool = False
    baidu_app_id_preview: Optional[str] = None
    baidu_secret_configured: bool = False


class TranslationSettingsUpdateBody(BaseModel):
    provider: Literal["google", "bing", "baidu", "libretranslate"] = "bing"
    libretranslate_base_url: str = ""
    libretranslate_api_key: str = ""
    baidu_app_id: str = ""
    baidu_secret_key: str = ""


class TranslationTestBody(BaseModel):
    provider: Optional[Literal["google", "bing", "baidu", "libretranslate"]] = None
    text: str = "Hello world"


class TranslationTestResponse(BaseModel):
    success: bool
    translated_text: Optional[str] = None
    error: Optional[str] = None


# ----- 已保存的 LLM 模型预设 -----
class LLMPresetOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    name: str
    provider: str
    model: str
    base_url: Optional[str] = None
    connection_mode: Literal["official_api", "custom_gateway"] = "official_api"
    key_configured: bool = False
    api_key_preview: Optional[str] = None
    is_active: bool = False


class LLMPresetListResponse(BaseModel):
    items: list[LLMPresetOut]
    active_id: Optional[str] = None


class LLMPresetCreateBody(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: str
    provider: str
    model: str
    base_url: str = ""
    api_key: str = ""
    connection_mode: Literal["official_api", "custom_gateway"] = "official_api"
    activate: bool = False  # 创建后是否立即设为当前模型


class LLMPresetUpdateBody(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    # 全部可选；api_key 留空表示「不改动」（保留已存的密钥）。
    name: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    connection_mode: Optional[Literal["official_api", "custom_gateway"]] = None


class ReadinessCheckItem(BaseModel):
    id: str
    label: str
    ok: bool
    required: bool = True
    detail: Optional[str] = None
    latency_ms: Optional[int] = None


class ReadinessResponse(BaseModel):
    ready: bool
    checks: list[ReadinessCheckItem]

