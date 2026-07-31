# 应用级登录：密码哈希（bcrypt）+ JWT 签发/校验 + owner 播种。
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select

from app.config import get_settings
from app.database import AsyncSessionLocal, get_db
from app.models.user import User
from app.utils.logger import get_logger

logger = get_logger(__name__)
_ALG = "HS256"

# HttpOnly cookie 名：仅用于浏览器原生加载的 PDF/媒体 GET（<img>/<iframe> 带不了自定义头）。
# 其余接口仍只认 X-Auth-Token 头，故 cookie 不构成 CSRF 面。
AUTH_COOKIE_NAME = "sm_auth"


def _b(raw: str) -> bytes:
    # bcrypt 上限 72 字节，超出显式截断（避免 bcrypt 4.x 直接抛 ValueError）
    return raw.encode("utf-8")[:72]


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(_b(raw), bcrypt.gensalt()).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_b(raw), hashed.encode("utf-8"))
    except Exception:
        return False


def auth_enabled() -> bool:
    return bool((get_settings().AUTH_SECRET or "").strip())


def create_token(username: str) -> str:
    s = get_settings()
    # 空 AUTH_SECRET 会用空 HS256 密钥签发 → 任何人可伪造同样能通过 decode 的 token。
    # 鉴权禁用时也不该有人走登录发 token，硬失败而非静默签发。
    if not (s.AUTH_SECRET or "").strip():
        raise RuntimeError("AUTH_SECRET 未配置，拒绝签发 token（鉴权已禁用）")
    now = datetime.now(UTC)
    payload = {
        "sub": username,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=s.AUTH_TOKEN_TTL_HOURS)).timestamp()),
    }
    return jwt.encode(payload, s.AUTH_SECRET, algorithm=_ALG)


def decode_token(token: str) -> str | None:
    """校验 token，返回 username；无效/过期返回 None。"""
    secret = (get_settings().AUTH_SECRET or "").strip()
    if not secret or not token:
        return None
    try:
        payload = jwt.decode(token, secret, algorithms=[_ALG])
        sub = payload.get("sub")
        return str(sub) if sub else None
    except Exception:
        return None


async def get_current_user(
    x_auth_token: str | None = Header(default=None, alias="X-Auth-Token"),
    session=Depends(get_db),
) -> User:
    """需要登录的端点依赖：从 X-Auth-Token 头解析 JWT → User。"""
    username = decode_token((x_auth_token or "").strip())
    if not username:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    row = await session.execute(select(User).where(User.username == username))
    user = row.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="账号不存在")
    # 喂给 scope 的 username→id 缓存，并确保本请求后续的查询已经带上归属过滤
    from app.scope import remember_user, set_current_user_id

    remember_user(username, user.id)
    set_current_user_id(user.id)
    return user


async def seed_owner() -> None:
    """首次启动播种 owner 账号（ADMIN_USERNAME/ADMIN_PASSWORD 均设置且 users 表为空时）。"""
    s = get_settings()
    uname = (s.ADMIN_USERNAME or "").strip()
    pw = s.ADMIN_PASSWORD or ""
    if not uname or not pw:
        if auth_enabled():
            logger.warning(
                "[auth] 已启用鉴权但未配置 ADMIN_USERNAME/PASSWORD，无法登录"
            )
        return
    async with AsyncSessionLocal() as session:
        existing = await session.execute(select(User).limit(1))
        if existing.scalar_one_or_none() is not None:
            return
        session.add(User(username=uname, password_hash=hash_password(pw)))
        await session.commit()
        logger.info("[auth] 已播种 owner 账号：%s", uname)
