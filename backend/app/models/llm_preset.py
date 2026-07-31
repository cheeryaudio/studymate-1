# 已保存的 LLM 模型预设：一条 = 一套可直接生效的 provider+model+key 配置。
# 按 provider 区分，所以不同供应商提供的同名 model 互不冲突。当前激活哪条记在
# users.active_llm_preset_id（账户级，记住上次选择）。api_key 明文存（单用户应用，
# 与 .env 同级别），出库时由 API 层脱敏。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin


class LLMPreset(Base, OwnedMixin):
    __tablename__ = "llm_presets"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    # 用户起的别名，用于在切换栏里辨认（如「DeepSeek 主力」「Mimo 便宜版」）。
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    api_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    connection_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="official_api"
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
