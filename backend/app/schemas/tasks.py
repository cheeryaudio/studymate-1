# 任务 API 的 Pydantic 模型。

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    task_type: str
    status: str
    input_data: dict[str, Any] | None = None
    output_data: dict[str, Any] | None = None
    error_message: str | None = None
    retry_count: int = 0
    next_retry_at: datetime | None = None
    related_paper_id: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskDetailOut(TaskOut):
    """与 TaskOut 相同字段，语义上表示含完整 payload 的详情。"""


class TaskListResponse(BaseModel):
    items: list[TaskOut]


class DeleteTaskResponse(BaseModel):
    success: bool = True


class SearchTaskCreateBody(BaseModel):
    query: str
    sources: list[str] = Field(default_factory=list)
    max_results: int = Field(10, ge=1, le=500)

    @field_validator("sources")
    @classmethod
    def validate_sources(cls, v: list[str]) -> list[str]:
        allowed = {"openalex", "arxiv", "semantic_scholar", "pubmed", "google_scholar"}
        for s in v:
            if s not in allowed:
                raise ValueError(f"非法 source: {s}，允许 {allowed}")
        return v


class SearchTaskQueuedResponse(BaseModel):
    task_id: str
    status: Literal["pending"] = "pending"


class VectorizeTaskQueuedResponse(BaseModel):
    task_id: str
    status: Literal["pending"] = "pending"


class PaperIdTaskBody(BaseModel):
    paper_id: str = Field(..., min_length=1)


class PaperTaskQueuedResponse(BaseModel):
    task_id: str
    status: Literal["pending"] = "pending"


class TaskRetryResponse(BaseModel):
    task_id: str
    status: Literal["pending"] = "pending"
    message: str = "任务已重新排队"
