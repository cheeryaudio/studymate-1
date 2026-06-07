from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ColumnSpec(BaseModel):
    # key 可省略（创建时按 name 自动生成）；增列时由后端补齐
    key: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=120)
    prompt: str = Field(..., min_length=1, max_length=2000)


class CreateExtractionBody(BaseModel):
    name: str = Field("未命名抽取表", max_length=200)
    paper_ids: list[str] = Field(..., min_length=1)
    columns: list[ColumnSpec] = Field(..., min_length=1)


class AddColumnBody(ColumnSpec):
    pass


class EvidenceOut(BaseModel):
    text: str
    paper_id: str
    score: float = 0.0


class CellOut(BaseModel):
    paper_id: str
    column_key: str
    value: Optional[str] = None
    evidence: Optional[list[EvidenceOut]] = None
    status: str
    error_message: Optional[str] = None
    updated_at: Optional[datetime] = None


class ExtractionTableListItem(BaseModel):
    id: str
    name: str
    paper_count: int
    column_count: int
    status: str
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ExtractionTableOut(BaseModel):
    id: str
    name: str
    paper_ids: list[str]
    columns: list[ColumnSpec]
    status: str
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    # 进度
    cells_total: int = 0
    cells_done: int = 0
    cells_failed: int = 0
    cells: list[CellOut] = []
