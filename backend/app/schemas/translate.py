from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


TranslateMode = Literal["free", "llm"]


class TranslateSelectionBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)
    source_lang: str = "auto"
    target_lang: str = "zh"
    mode: TranslateMode = "free"


class TranslateSelectionOut(BaseModel):
    source_text: str
    translated_text: str
    source_lang: str = "auto"
    target_lang: str = "zh"
    mode: TranslateMode = "free"


class TranslateFullBody(BaseModel):
    paper_id: str
    source_lang: str = "auto"
    target_lang: str = "zh"
    mode: TranslateMode = "free"
    force: bool = False

