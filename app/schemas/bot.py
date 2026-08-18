from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import BotStatus, LLMProviderType


class LeadCaptureField(BaseModel):
    key: str
    label: str
    type: Literal["email", "phone", "text"]
    required: bool = False


class LeadCaptureConfig(BaseModel):
    enabled: bool = False
    trigger: Literal["before_chat", "after_n_messages", "manual"] = "manual"
    trigger_value: int | None = None
    fields: list[LeadCaptureField] = Field(default_factory=list)
    title: str | None = None
    intro: str | None = None


class ContactFieldDef(BaseModel):
    key: str
    label: str
    type: Literal["text", "select", "phone"] = "text"
    options: list[str] | None = None


class DoctorDef(BaseModel):
    name: str
    branch: str
    appointment_link: str


class WidgetThemeConfig(BaseModel):
    """Per-bot widget look. Extra keys are stored so the dashboard can grow
    without another migration; the public widget ignores unknown fields.
    """

    model_config = ConfigDict(extra="allow")

    primary_color: str = "#4F46E5"
    accent_color: str | None = None
    header_bg: str | None = None
    header_text: str | None = None
    panel_bg: str = "#FFFFFF"
    messages_bg: str = "#F8FAFC"
    user_bubble_bg: str | None = None
    user_bubble_text: str | None = None
    bot_bubble_bg: str = "#FFFFFF"
    bot_bubble_text: str = "#0F172A"
    input_bg: str = "#FFFFFF"
    input_text: str = "#0F172A"
    border_color: str = "#E2E8F0"

    position: Literal["bottom-right", "bottom-left"] = "bottom-right"
    offset_x: int = Field(default=20, ge=0, le=80)
    offset_y: int = Field(default=20, ge=0, le=80)
    launcher_size: Literal["sm", "md", "lg"] = "md"
    launcher_shape: Literal["circle", "rounded", "square"] = "circle"
    panel_width: int = Field(default=380, ge=300, le=480)
    panel_height: int = Field(default=640, ge=360, le=860)
    panel_radius: int = Field(default=20, ge=0, le=32)
    bubble_radius: int = Field(default=16, ge=4, le=24)

    avatar_url: str | None = None
    launcher_icon: str = "chat"
    show_avatar_in_messages: bool = True
    header_title: str | None = None
    header_subtitle: str | None = None
    bubble_text: str | None = None
    show_launcher_label: bool = False

    typing_indicator: Literal["dots", "pulse", "wave", "none"] = "dots"
    font: str | None = "system"
    show_branding: bool = True


class CustomAPIConfig(BaseModel):
    endpoint_url: str
    auth_header_name: str | None = None
    auth_header_value: str | None = None  # write-only; encrypted server-side, never returned
    request_format: Literal["openai_compatible", "custom"] = "openai_compatible"
    response_path: str | None = None  # dot-notation, e.g. "data.choices.0.message.content"


class BotBase(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    llm_provider: LLMProviderType = LLMProviderType.groq
    groq_model: str | None = None
    groq_api_key: str | None = None  # write-only; encrypted server-side, never returned
    custom_api_config: CustomAPIConfig | None = None
    system_prompt: str | None = None
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    welcome_message: str | None = None
    starter_questions: list[str] = Field(default_factory=list, max_length=5)
    lead_capture_config: LeadCaptureConfig | None = None
    contact_fields_config: list[ContactFieldDef] = Field(default_factory=list)
    doctors_config: list[DoctorDef] = Field(default_factory=list)
    widget_theme_config: WidgetThemeConfig = Field(default_factory=WidgetThemeConfig)
    rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)
    allowed_domains: list[str] | None = None
    is_public: bool = True

    @field_validator("starter_questions")
    @classmethod
    def _limit_starter_questions(cls, v: list[str]) -> list[str]:
        if len(v) > 5:
            raise ValueError("at most 5 starter questions are allowed")
        return v


class BotCreate(BotBase):
    pass


class BotUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    status: BotStatus | None = None
    llm_provider: LLMProviderType | None = None
    groq_model: str | None = None
    groq_api_key: str | None = None
    custom_api_config: CustomAPIConfig | None = None
    system_prompt: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=8192)
    welcome_message: str | None = None
    starter_questions: list[str] | None = Field(default=None, max_length=5)
    lead_capture_config: LeadCaptureConfig | None = None
    contact_fields_config: list[ContactFieldDef] | None = None
    doctors_config: list[DoctorDef] | None = None
    widget_theme_config: WidgetThemeConfig | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=1000)
    allowed_domains: list[str] | None = None
    is_public: bool | None = None


class BotRead(BaseModel):
    id: str
    owner_id: str
    name: str
    description: str | None
    status: BotStatus
    llm_provider: LLMProviderType
    groq_model: str | None
    has_groq_api_key: bool
    custom_api_config: dict | None
    system_prompt: str
    temperature: float
    max_tokens: int
    welcome_message: str | None
    starter_questions: list[str]
    lead_capture_config: dict | None
    contact_fields_config: list
    doctors_config: list
    widget_theme_config: dict
    rate_limit_per_minute: int
    allowed_domains: list[str] | None
    is_public: bool
    last_error: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
