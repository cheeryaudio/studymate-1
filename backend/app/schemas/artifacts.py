from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ArtifactOut(BaseModel):
    paper_id: str
    kind: str  # mindmap | flashcards | quiz
    status: str
    content: Any | None = None  # 结构随 kind 不同（树 / 卡片数组 / 题目数组）
    error_message: str | None = None
    updated_at: datetime | None = None
