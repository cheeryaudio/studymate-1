# 异步 SQLAlchemy 引擎、AsyncSession 工厂与 get_db 依赖注入。

from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _set_sqlite_pragmas(dbapi_conn, _conn_record):
    """每条 sqlite 连接建立时设置 PRAGMA：
    - WAL 允许读写并发，避免短事务读把写阻塞掉
    - busy_timeout 让写锁拿不到时退避等待而不是立刻 OperationalError
    - synchronous=NORMAL 在 WAL 下安全且更快
    - foreign_keys=ON 让外键约束生效
    需要 fetchall() 才能让 PRAGMA journal_mode 真正落地（aiosqlite 异步游标的坑）。
    """
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        try:
            cur.fetchall()
        except Exception:
            pass
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA foreign_keys=ON")
    finally:
        cur.close()


def _make_engine():
    settings = get_settings()
    is_sqlite = settings.DATABASE_URL.startswith("sqlite")
    # SQLite 高并发 quirk：默认拿不到写锁就立刻报 "database is locked"。
    # 必须开 WAL + busy_timeout，否则 chat_stream 长事务一开就会让其它写请求 500。
    connect_args = {"timeout": 30.0} if is_sqlite else {}
    engine_ = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.APP_ENV == "development",
        connect_args=connect_args,
    )
    if is_sqlite:
        event.listen(engine_.sync_engine, "connect", _set_sqlite_pragmas)
    return engine_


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
