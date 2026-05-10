# Research 助手 API 请求体。

from typing import Optional

from pydantic import BaseModel


class SuggestAnglesBody(BaseModel):
    topic: str
    context: Optional[str] = None


class SummarizeLibraryBody(BaseModel):
    focus: Optional[str] = None


class DesignExperimentBody(BaseModel):
    hypothesis: str
    constraints: Optional[str] = None
