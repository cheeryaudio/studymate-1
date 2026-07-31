# 文献 API 的 Pydantic 模型。

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.paper import PaperStatus


class PaperOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    authors: str | None = None
    abstract: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None
    source: str | None = None
    local_path: str | None = None
    status: str
    relevance_score: float | None = None
    analysis_summary: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PaperListResponse(BaseModel):
    items: list[PaperOut]
    total: int
    page: int
    page_size: int


class ImportPapersResponse(BaseModel):
    items: list[PaperOut]


class PaperTextOut(BaseModel):
    paper_id: str
    title: str
    content: str
    char_count: int
    has_references_truncated: bool = False


class TranslationSegment(BaseModel):
    """译文段落与原文 PDF 的映射单元，用于联动高亮。"""

    index: int
    page: int
    source: str
    translated: str


class PaperTranslationOut(BaseModel):
    paper_id: str
    status: str
    source_lang: str = "auto"
    target_lang: str = "zh"
    mode: str = "free"
    content: str | None = None
    char_count: int | None = None
    error_message: str | None = None
    updated_at: datetime | None = None
    # 段落映射（仅 status=done 且已生成时有值）；老译文/未生成为 None
    segments: list[TranslationSegment] | None = None


class PaperStatusPatchBody(BaseModel):
    status: PaperStatus
    reason: str | None = None


class DeletePaperResponse(BaseModel):
    success: bool = True
