# 登录 API：POST /login（账号密码换 JWT）、GET /me、POST /change-password。
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    create_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.database import get_db
from app.models.user import User

router = APIRouter()


class LoginBody(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    token: str
    username: str


class MeOut(BaseModel):
    username: str


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str


@router.post("/login", response_model=TokenOut)
async def login(body: LoginBody, session: AsyncSession = Depends(get_db)) -> TokenOut:
    row = await session.execute(select(User).where(User.username == body.username.strip()))
    user = row.scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="账号或密码错误")
    return TokenOut(token=create_token(user.username), username=user.username)


@router.get("/me", response_model=MeOut)
async def me(user: User = Depends(get_current_user)) -> MeOut:
    return MeOut(username=user.username)


@router.post("/change-password", response_model=MeOut)
async def change_password(
    body: ChangePasswordBody,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> MeOut:
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码错误")
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="新密码至少 8 位")
    user.password_hash = hash_password(body.new_password)
    await session.commit()
    return MeOut(username=user.username)
