# 异步 SQLAlchemy 引擎、AsyncSession 工厂与 get_db 依赖注入。

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _make_engine():
    settings = get_settings()
    return create_async_engine(
        settings.DATABASE_URL,
        echo=settings.APP_ENV == "development",
    )


engine = _make_engine()
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI Depends：每个请求一个 async session，退出时自动关闭。"""
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_apply_lightweight_migrations)


def _apply_lightweight_migrations(sync_conn) -> None:
    """SQLite 加列的兜底迁移：create_all 不会给已存在的表 ALTER。
    新增字段在此一次性补齐；已存在则跳过。"""
    from sqlalchemy import text as _sql

    # papers: embed_provider / embed_model（切换 embed 时跟踪老向量归属）
    rows = sync_conn.execute(_sql("PRAGMA table_info(papers)")).fetchall()
    existing = {r[1] for r in rows}
    if existing:  # 表存在
        if "embed_provider" not in existing:
            sync_conn.execute(_sql("ALTER TABLE papers ADD COLUMN embed_provider VARCHAR(64)"))
        if "embed_model" not in existing:
            sync_conn.execute(_sql("ALTER TABLE papers ADD COLUMN embed_model VARCHAR(128)"))
