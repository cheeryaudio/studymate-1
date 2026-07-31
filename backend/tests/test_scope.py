"""数据归属过滤的行为测试。

这套机制的风险在于它是**隐式**的：过滤织在 SQLAlchemy 事件里，业务代码看不见。
所以它必须有测试钉死三件事：
1. strict 模式下，A 的数据 B 看不到；
2. compat 模式下，无主数据（worker 建的）仍然看得到——否则下载完的论文会凭空消失；
3. off 模式下行为跟改动前完全一致（回滚路径可用）。
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.topic import Topic
from app.models.user import User
from app.scope import install_scope_hooks, user_scope

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def scoped_factory(monkeypatch):
    install_scope_hooks()
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as s:
        alice = User(id=str(uuid.uuid4()), username="alice", password_hash="x" * 60)
        bob = User(id=str(uuid.uuid4()), username="bob", password_hash="x" * 60)
        s.add_all([alice, bob])
        # 无主数据：模拟 worker 在没有请求上下文时写进来的行
        s.add(Topic(name="无主主题", slug="orphan"))
        await s.commit()
        ids = (alice.id, bob.id)

    yield factory, ids
    await engine.dispose()


def _set_mode(monkeypatch, mode: str) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "SCOPE_MODE", mode, raising=False)


async def _titles(factory) -> list[str]:
    async with factory() as s:
        rows = await s.execute(select(Topic))
        return sorted(t.name for t in rows.scalars().all())


async def test_insert_is_stamped_with_current_user(scoped_factory, monkeypatch):
    factory, (alice_id, _bob_id) = scoped_factory
    _set_mode(monkeypatch, "compat")
    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="Alice 的主题", slug="alice-topic"))
            await s.commit()

    async with factory() as s:
        row = await s.execute(select(Topic).where(Topic.slug == "alice-topic"))
        topic = row.scalar_one()
    assert (
        topic.user_id == alice_id
    ), "写入时应自动打上归属，否则 strict 模式下自己都看不到"


async def test_strict_mode_isolates_users(scoped_factory, monkeypatch):
    factory, (alice_id, bob_id) = scoped_factory
    _set_mode(monkeypatch, "strict")

    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="Alice 私有", slug="a1"))
            await s.commit()
    with user_scope(bob_id):
        async with factory() as s:
            s.add(Topic(name="Bob 私有", slug="b1"))
            await s.commit()

    with user_scope(alice_id):
        assert await _titles(factory) == ["Alice 私有"]
    with user_scope(bob_id):
        assert await _titles(factory) == ["Bob 私有"]


async def test_compat_mode_keeps_orphan_rows_visible(scoped_factory, monkeypatch):
    """worker 建的行没有 owner；compat 下必须仍然可见，否则下载完的论文会消失。"""
    factory, (alice_id, _bob_id) = scoped_factory
    _set_mode(monkeypatch, "compat")
    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="Alice 的", slug="a2"))
            await s.commit()
        assert await _titles(factory) == ["Alice 的", "无主主题"]


async def test_off_mode_sees_everything(scoped_factory, monkeypatch):
    factory, (alice_id, bob_id) = scoped_factory
    _set_mode(monkeypatch, "off")
    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="A", slug="a3"))
            await s.commit()
    with user_scope(bob_id):
        async with factory() as s:
            s.add(Topic(name="B", slug="b3"))
            await s.commit()
        assert await _titles(factory) == ["A", "B", "无主主题"]


async def test_no_user_context_means_no_filtering(scoped_factory, monkeypatch):
    """后台任务没有用户上下文；这时过滤必须让路，否则 worker 什么都查不到。"""
    factory, (alice_id, _bob_id) = scoped_factory
    _set_mode(monkeypatch, "strict")
    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="Alice 的", slug="a4"))
            await s.commit()
    assert await _titles(factory) == ["Alice 的", "无主主题"]


async def test_uid_is_not_cached_across_users(scoped_factory, monkeypatch):
    """with_loader_criteria 用 lambda 闭包传 uid，SQLAlchemy 会缓存 lambda。
    如果闭包变量没被正确参数化，第二个用户会拿到第一个用户的结果——
    这是这套写法最容易踩的坑，专门钉一条。"""
    factory, (alice_id, bob_id) = scoped_factory
    _set_mode(monkeypatch, "strict")
    with user_scope(alice_id):
        async with factory() as s:
            s.add(Topic(name="only-alice", slug="a5"))
            await s.commit()
        first = await _titles(factory)
    with user_scope(bob_id):
        second = await _titles(factory)
    assert first == ["only-alice"]
    assert second == [], f"Bob 不该看到 Alice 的数据，实际拿到 {second}"
