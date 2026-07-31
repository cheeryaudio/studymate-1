# 测试用内存 SQLite session + 整应用 ASGI 客户端。
from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 — 注册 ORM 表
from app.database import Base


@pytest_asyncio.fixture
async def db_session() -> AsyncSession:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


# ---------------------------------------------------------------------------
# API 集成测试装置
#
# 此前整个 backend 只有 provider/rag-settings 级单测——**没有一个测试真正打过 HTTP
# 端点**，路由改坏、schema 改坏、鉴权改坏都只能靠手动点。这里用 httpx 的
# ASGITransport 直接把请求喂给 FastAPI app（不起 uvicorn、不开端口），
# 数据库换成一次性内存 SQLite，跑一遍不到一秒。
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api_engine():
    """整个 app 共用的一次性内存库。

    `sqlite+aiosqlite:///:memory:` 每条连接是**独立**的库，所以必须用
    StaticPool 把所有连接钉到同一个内存库上，否则建了表的连接和请求用的
    连接不是同一个，测试会报 "no such table"。
    """
    from sqlalchemy.pool import StaticPool

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def api_session_factory(api_engine):
    return async_sessionmaker(api_engine, expire_on_commit=False, autoflush=False)


@pytest_asyncio.fixture
async def api_client(
    api_engine, api_session_factory, monkeypatch
) -> AsyncGenerator[Any, None]:
    """已登录的 httpx.AsyncClient，直连 FastAPI app。"""
    import httpx

    # 关掉启动期的外部依赖检查（Qdrant/MCP/调度器），只留路由本身
    os.environ.setdefault("AUTH_SECRET", "test-secret-for-integration-tests")

    from app.database import get_db
    from app.main import app

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with api_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db

    # 需要登录的端点走 Depends(get_current_user)，会真去库里查这个用户；
    # 不播种就是清一色 401「账号不存在」。
    from app.auth import create_token
    from app.models.user import User

    async with api_session_factory() as session:
        session.add(User(username="testuser", password_hash="x" * 60))
        await session.commit()

    token = create_token("testuser")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={"X-Auth-Token": token},
        timeout=30.0,
    ) as client:
        yield client

    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def anon_client(api_client):
    """同一个 app，但不带 token —— 用于验证鉴权真的在拦。"""
    api_client.headers.pop("X-Auth-Token", None)
    return api_client
