from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class AnalysisCreateBody(BaseModel):
    kind: str  # consensus | gap
    query: str = Field("", max_length=2000)  # consensus 的问题 / gap 的可选主题
    topic_id: Optional[str] = None


class AnalysisOut(BaseModel):
    id: str
    kind: str
    query: str
    status: str
    result: Optional[Any] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
