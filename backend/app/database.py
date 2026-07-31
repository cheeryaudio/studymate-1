# 异步 SQLAlchemy 引擎、AsyncSession 工厂与 get_db 依赖注入。

import asyncio
import os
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
    # Postgres：asyncpg 空闲连接会被 PG/反代按 idle timeout 掐断，池里留下死连接，
    # 下次 checkout 拿到它就在第一条 query 抛 ConnectionDoesNotExistError/InterfaceError。
    # pool_pre_ping 每次借出前探活自动重连；pool_recycle 定期回收超时前的连接。
    # sqlite 用文件/内存连接，这些无意义，保持原样。
    pool_kwargs: dict = {}
    if not is_sqlite:
        pool_kwargs = {
            "pool_pre_ping": True,
            "pool_recycle": 1800,
            "pool_size": 10,
            "max_overflow": 10,
        }
    engine_ = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DB_ECHO,
        connect_args=connect_args,
        **pool_kwargs,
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


def _alembic_sync_url(url: str) -> str:
    """Alembic 用同步驱动跑迁移：把 async 驱动名换成同步等价。"""
    return url.replace("sqlite+aiosqlite", "sqlite").replace(
        "postgresql+asyncpg", "postgresql+psycopg"
    )


def _run_migrations_sync() -> None:
    """用 Alembic 把 schema 推到 head，取代旧的 create_all。

    - 既有数据库（已有表但还没 alembic_version）→ stamp head：仅写入版本标记，
      **零 DDL、零数据改动**，安全用于当前已填充的 SQLite 库。
    - 全新空库 → upgrade head：按基线建表；后续也会应用新迁移。
    """
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine
    from sqlalchemy import inspect as sa_inspect

    from alembic import command

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # /app
    cfg = Config(os.path.join(base_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(base_dir, "alembic"))

    sync_engine = create_engine(_alembic_sync_url(get_settings().DATABASE_URL))
    try:
        with sync_engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
            has_core_table = sa_inspect(conn).has_table("papers")
    finally:
        sync_engine.dispose()

    if current is None and has_core_table:
        command.stamp(cfg, "head")
    else:
        command.upgrade(cfg, "head")


async def init_db() -> None:
    # Alembic command.* 是同步阻塞调用，放线程池里跑，避免卡住启动 event loop。
    await asyncio.to_thread(_run_migrations_sync)
