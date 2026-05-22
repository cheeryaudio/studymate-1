# 对话与 SSE 相关 Pydantic 模型。

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateConversationBody(BaseModel):
    title: Optional[str] = None


class CreateConversationResponse(BaseModel):
    conversation_id: str
    created_at: datetime


class UpdateConversationBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=512)


class ConversationListItem(BaseModel):
    id: str
    title: Optional[str] = None
    created_at: Optional[datetime] = None
    message_count: int = 0


class ConversationListResponse(BaseModel):
    items: list[ConversationListItem]


class ChatPaperCandidateOut(BaseModel):
    id: str
    paper_id: str
    status: str
    task_id: Optional[str] = None
    title: str
    authors: list[str] = Field(default_factory=list)
    abstract: Optional[str] = None
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    relevance_score: Optional[float] = None


class ChatPaperBatchOut(BaseModel):
    id: str
    conversation_id: str
    assistant_message_id: str
    query: str
    status: str
    candidates: list[ChatPaperCandidateOut] = Field(default_factory=list)


class AgentTodoItemOut(BaseModel):
    id: str
    title: str
    detail: Optional[str] = None
    status: str = "pending"
    tool_name: Optional[str] = None
    requires_confirmation: bool = False


class AgentPlanOut(BaseModel):
    id: str
    conversation_id: str
    assistant_message_id: str
    mode: str = "plan"
    goal: str
    status: str
    steps: list[AgentTodoItemOut] = Field(default_factory=list)


class AgentEventOut(BaseModel):
    id: str
    event_type: str
    title: str
    status: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    role: str
    content: str
    created_at: Optional[datetime] = None
    candidate_batch: Optional[ChatPaperBatchOut] = None
    agent_plan: Optional[AgentPlanOut] = None
    agent_events: list[AgentEventOut] = Field(default_factory=list)


class MessagesListResponse(BaseModel):
    items: list[MessageOut]


class ChatStreamBody(BaseModel):
    conversation_id: str
    message: str
    mode: Literal["ask", "plan", "agent", "chat", "search", "analyze"] = "ask"
    """文献检索模式使用的数据源，与 SearchAgent 一致；缺省为 arXiv + PubMed。"""
    sources: Optional[list[str]] = None

    @field_validator("sources")
    @classmethod
    def validate_sources(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if not v:
            return None
        allowed = {"arxiv", "semantic_scholar", "pubmed"}
        out = [s for s in v if s in allowed]
        return out or None
