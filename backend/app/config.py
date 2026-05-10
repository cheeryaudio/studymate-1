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


def _default_database_url() -> str:
    """SQLite 文件使用 backend 目录下的绝对路径，避免 cwd 不同导致无法建库。"""
    db_path = (_BACKEND_ROOT / "storage" / "db" / "scholarmind.db").resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: Literal["development", "production"] = "development"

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

    RERANK_PROVIDER: Literal["cohere", "local", "none"] = "none"
    RERANK_API_KEY: Optional[str] = None
    RERANK_MODEL: str = "rerank-multilingual-v3.0"

    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_COLLECTION: str = "scholarmind_chunks"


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
