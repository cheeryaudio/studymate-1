# 多媒体资产：图像/视频/音频；同一资产保留多版本（generate / edit / upload）。
# v1 仅实现图像（image），其他类型预留 kind 字段。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MediaAsset(Base):
    """资产容器：一组版本的总线。版本通过 MediaAssetVersion 关联。"""

    __tablename__ = "media_assets"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
    )
    # image / video / audio（v1 只用 image）
    kind: Mapped[str] = mapped_column(String(16), default="image")
    title: Mapped[str] = mapped_column(String(200), default="")
    # 简短描述，记录用户当初的创建意图
    prompt: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MediaAssetVersion(Base):
    """资产的某一个版本：保留生成参数与文件路径。"""

    __tablename__ = "media_asset_versions"
    __table_args__ = (
        UniqueConstraint("asset_id", "version_index", name="uq_media_version_pair"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    asset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("media_assets.id", ondelete="CASCADE"),
        index=True,
    )
    version_index: Mapped[int] = mapped_column(Integer)
    # 文件相对路径（落到 STORAGE_BASE_PATH/media/<workspace_id>/<asset_id>/v<N>.<ext>）
    file_path: Mapped[str] = mapped_column(String(512))
    mime_type: Mapped[str] = mapped_column(String(64), default="image/png")
    # 产生方式：generated / edited / uploaded / analyzed
    source: Mapped[str] = mapped_column(String(16), default="generated")
    # 该版本的输入提示（生成时填 prompt；分析时填 question）
    prompt: Mapped[str] = mapped_column(Text, default="")
    # 分析类版本的输出文本（generated/edited 类为空）
    analysis_text: Mapped[str] = mapped_column(Text, default="")
    model_id: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
