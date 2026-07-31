# 用户账号（Phase 1：单用户正式登录；表结构已为将来多用户留好）。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    username: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # 账户级「当前模型」：指向 llm_presets.id；切换 LLM 即更新此列，记住上次选择。
    # 不加 FK 约束（预设删除时由 API 层负责把指向它的此列清空），保持迁移轻量。
    active_llm_preset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
