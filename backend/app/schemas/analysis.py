from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AnalysisCreateBody(BaseModel):
    kind: str  # consensus | gap
    query: str = Field("", max_length=2000)  # consensus 的问题 / gap 的可选主题
    topic_id: str | None = None


class AnalysisOut(BaseModel):
    id: str
    kind: str
    query: str
    status: str
    result: Any | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
