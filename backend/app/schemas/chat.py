# 对话与 SSE 相关 Pydantic 模型。

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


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


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    role: str
    content: str
    created_at: Optional[datetime] = None


class MessagesListResponse(BaseModel):
    items: list[MessageOut]


class ChatStreamBody(BaseModel):
    conversation_id: str
    message: str
    mode: Literal["chat", "search", "analyze"] = "chat"
