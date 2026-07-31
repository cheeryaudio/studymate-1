from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.ownership import OwnedMixin


class GraphEntity(Base, OwnedMixin):
    __tablename__ = "graph_entities"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(255), index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    aliases: Mapped[str] = mapped_column(Text, default="[]")
    importance_score: Mapped[float] = mapped_column(Float, default=0.6)
    paper_ids: Mapped[str] = mapped_column(Text, default="[]")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    outgoing_relations: Mapped[list[GraphRelation]] = relationship(
        "GraphRelation",
        foreign_keys="GraphRelation.source_id",
        cascade="all, delete-orphan",
    )
    incoming_relations: Mapped[list[GraphRelation]] = relationship(
        "GraphRelation",
        foreign_keys="GraphRelation.target_id",
        cascade="all, delete-orphan",
    )


class GraphRelation(Base):
    __tablename__ = "graph_relations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("graph_entities.id", ondelete="CASCADE"), index=True
    )
    target_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("graph_entities.id", ondelete="CASCADE"), index=True
    )
    relation_type: Mapped[str] = mapped_column(String(64), index=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    evidence: Mapped[str] = mapped_column(Text, default="[]")
    paper_ids: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # source/target 与 GraphEntity.outgoing_relations/incoming_relations 是同一对外键的
    # 两个方向。不声明 overlaps 时 SQLAlchemy 每次 configure_mappers() 都会警告「两个
    # relationship 会写同一列」（每条测试、每次启动都刷一遍）。这两侧是只读导航，
    # 写入只经 outgoing/incoming（带 cascade），故显式标注重叠而非改成 back_populates。
    source: Mapped[GraphEntity] = relationship(
        "GraphEntity",
        foreign_keys=[source_id],
        lazy="joined",
        overlaps="outgoing_relations",
    )
    target: Mapped[GraphEntity] = relationship(
        "GraphEntity",
        foreign_keys=[target_id],
        lazy="joined",
        overlaps="incoming_relations",
    )
