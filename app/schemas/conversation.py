from datetime import datetime

from pydantic import BaseModel

from app.models.enums import ConversationStatus, MessageRole


class MessageRead(BaseModel):
    id: str
    role: MessageRole
    content: str
    tokens_used: int | None
    latency_ms: int | None
    retrieved_chunks: list | None
    is_error: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationRead(BaseModel):
    id: str
    bot_id: str
    channel_id: str
    visitor_id: str
    visitor_metadata: dict | None
    status: ConversationStatus
    started_at: datetime
    last_message_at: datetime
    ended_at: datetime | None
    page_url: str | None
    message_count: int = 0

    model_config = {"from_attributes": True}


class ConversationDetailRead(ConversationRead):
    messages: list[MessageRead] = []


class PublicChatRequest(BaseModel):
    bot_id: str
    visitor_id: str
    message: str
    page_url: str | None = None


class StartConversationRequest(BaseModel):
    visitor_id: str
    page_url: str | None = None


class StartConversationResponse(BaseModel):
    conversation_id: str
    visitor_metadata: dict | None
    lead_capture_required_fields: list[str] = []


class LeadSubmitRequest(BaseModel):
    fields: dict[str, str]
