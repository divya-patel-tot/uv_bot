from pydantic import BaseModel


class DailyCount(BaseModel):
    date: str
    count: int


class AnalyticsResponse(BaseModel):
    total_conversations: int
    total_messages: int
    avg_messages_per_conversation: float
    conversations_by_status: dict[str, int]
    avg_response_latency_ms: float | None
    leads_captured: int
    conversations_by_day: list[DailyCount]
