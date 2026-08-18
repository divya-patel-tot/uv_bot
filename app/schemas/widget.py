from pydantic import BaseModel


class WidgetConfigResponse(BaseModel):
    bot_id: str
    name: str
    welcome_message: str | None
    starter_questions: list[str]
    widget_theme_config: dict
    lead_capture_config: dict | None
