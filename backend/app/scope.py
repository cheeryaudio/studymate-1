"""请求级数据归属作用域（多租户过滤的唯一入口）。

做法：用 SQLAlchemy 官方的 "Global WHERE criteria" 方案——在 Session 的
`do_orm_execute` 事件里织入 `with_loader_criteria(OwnedMixin, ...)`，
于是**所有**针对根实体的 ORM 查询（包括关系加载）自动带上 user_id 过滤。

这样做的价值：业务代码里 167 处查询一处都不用改，也不存在"漏加了一个 where 就越权"
——那正是手工加作用域最经典的翻车方式。

三种模式（settings.SCOPE_MODE）：
- ``off``    完全不过滤。等价于改动前的行为，出问题时一键回到原状。
- ``compat`` 【默认】只看得到「自己的 + 无主的(user_id IS NULL)」。
             worker 里创建的行没有请求上下文、user_id 为空，compat 保证它们不会
             凭空消失。单人使用时行为与 off 一致。
- ``strict`` 只看得到自己的。真正开多用户时切到这里，并让 worker 显式带上 owner。

写入侧：`before_insert` 时若当前有用户上下文且对象没显式设 user_id，自动补上。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

from sqlalchemy import event, or_
from sqlalchemy.orm import Session, with_loader_criteria

from app.models.ownership import OwnedMixin
from app.utils.logger import get_logger

logger = get_logger(__name__)

_current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)

#: username → user_id 的小缓存。中间件只能从 JWT 拿到用户名，而过滤要 id；
#: 用户表极小且几乎不变，缓存一份省掉每请求一次查询。
_username_to_id: dict[str, str] = {}


def set_current_user_id(user_id: str | None) -> Token:
    return _current_user_id.set(user_id)


def reset_current_user_id(token: Token) -> None:
    _current_user_id.reset(token)


def current_user_id() -> str | None:
    return _current_user_id.get()


def remember_user(username: str, user_id: str) -> None:
    """登录 / get_current_user 解析出用户后调用，喂给中间件用的缓存。"""
    if username and user_id:
        _username_to_id[username] = user_id


def user_id_for(username: str) -> str | None:
    return _username_to_id.get(username)


@contextmanager
def user_scope(user_id: str | None) -> Iterator[None]:
    """以某个用户的身份执行一段代码（后台任务里给行打上归属时用）。"""
    token = set_current_user_id(user_id)
    try:
        yield
    finally:
        reset_current_user_id(token)


def _scope_mode() -> str:
    from app.config import get_settings

    return str(getattr(get_settings(), "SCOPE_MODE", "compat") or "compat").lower()


def install_scope_hooks() -> None:
    """在 Session 类上装事件钩子。幂等，重复调用无副作用。"""
    if getattr(install_scope_hooks, "_installed", False):
        return

    @event.listens_for(Session, "do_orm_execute")
    def _add_owner_filter(orm_execute_state: Any) -> None:
        if not orm_execute_state.is_select:
            return
        # 显式声明「这一次要跨用户查」的路径（迁移脚本、系统自检）直接放行
        if orm_execute_state.execution_options.get("skip_owner_filter"):
            return
        mode = _scope_mode()
        if mode == "off":
            return
        uid = current_user_id()
        if uid is None:
            # 没有用户上下文 = worker / 启动期 / 脚本：不过滤，否则后台任务全瞎
            return
        if mode == "strict":
            crit = with_loader_criteria(
                OwnedMixin,
                lambda cls: cls.user_id == uid,
                include_aliases=True,
            )
        else:
            crit = with_loader_criteria(
                OwnedMixin,
                lambda cls: or_(cls.user_id == uid, cls.user_id.is_(None)),
                include_aliases=True,
            )
        orm_execute_state.statement = orm_execute_state.statement.options(crit)

    @event.listens_for(Session, "before_flush")
    def _stamp_owner(session: Session, _flush_context: Any, _instances: Any) -> None:
        uid = current_user_id()
        if uid is None:
            return
        for obj in session.new:
            if isinstance(obj, OwnedMixin) and getattr(obj, "user_id", None) is None:
                obj.user_id = uid

    install_scope_hooks._installed = True  # type: ignore[attr-defined]
    logger.info("[scope] 数据归属过滤钩子已安装（模式=%s）", _scope_mode())
