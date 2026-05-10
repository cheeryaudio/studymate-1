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


