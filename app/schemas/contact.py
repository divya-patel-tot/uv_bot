from datetime import datetime

from pydantic import BaseModel


class ContactRead(BaseModel):
    id: str
    bot_id: str
    visitor_id: str
    custom_fields: dict
    first_seen_at: datetime
    last_seen_at: datetime
    conversation_count: int = 0

    model_config = {"from_attributes": True}
