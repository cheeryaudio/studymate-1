from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class PodcastTurn(BaseModel):
    speaker: str
    text: str


class PodcastOut(BaseModel):
    paper_id: str
    status: str
    script: list[PodcastTurn] = []
    has_audio: bool = False
    error_message: Optional[str] = None
    updated_at: Optional[datetime] = None
