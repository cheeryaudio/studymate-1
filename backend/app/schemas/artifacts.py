from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class ArtifactOut(BaseModel):
    paper_id: str
    kind: str  # mindmap | flashcards | quiz
    status: str
    content: Optional[Any] = None  # 结构随 kind 不同（树 / 卡片数组 / 题目数组）
    error_message: Optional[str] = None
    updated_at: Optional[datetime] = None
