from sqlalchemy import JSON, Boolean, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import BotStatus, LLMProviderType

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful assistant for this website. Answer questions using the "
    "provided knowledge base context when it's relevant. If the knowledge base "
    "doesn't contain the answer, say so honestly rather than making something up."
)


class Bot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "bots"

    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[BotStatus] = mapped_column(Enum(BotStatus), default=BotStatus.draft, nullable=False)

    llm_provider: Mapped[LLMProviderType] = mapped_column(
        Enum(LLMProviderType), default=LLMProviderType.groq, nullable=False
    )
    groq_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Bot-level Groq API key, Fernet-encrypted at rest. Optional - falls back
    # to the owner's default key, then the platform key if enabled.
    groq_api_key_encrypted: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Shape documented in app/llm/base.py CustomAPIConfig
    custom_api_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    system_prompt: Mapped[str] = mapped_column(Text, default=DEFAULT_SYSTEM_PROMPT, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1024, nullable=False)

    welcome_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    starter_questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    # Shape: {"enabled": bool, "trigger": "before_chat"|"after_n_messages"|"manual",
    #         "trigger_value": int|None, "fields": [{"key","label","type","required"}]}
    lead_capture_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Owner-defined fields the LLM should extract from free conversation (as
    # opposed to lead_capture_config's static pre-chat form). Shape:
    # [{"key","label","type":"text"|"select","options":[str]|None}]. Values
    # land in the same Contact.custom_fields bag as lead capture, and
    # can be referenced back in system_prompt via {{contact.<key>}}.
    contact_fields_config: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    # Shape: [{"name","branch","appointment_link"}]. Looked up by the backend
    # (never left for the LLM to guess) once a visitor's branch + preferred
    # doctor are both known, and injected as {{contact.doctor_link}}.
    doctors_config: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    # Shape: WidgetThemeConfig (colors, launcher, typing indicator, fonts, …).
    # Stored as JSON so new appearance keys can ship without a migration.
    widget_theme_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    allowed_domains: Mapped[list | None] = mapped_column(JSON, nullable=True)

    is_public: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Set when a Groq/custom-provider auth failure is detected (401) so the
    # owner can be surfaced a dashboard notification without exposing it to
    # anonymous visitors. Cleared on the next successful call.
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    owner: Mapped["User"] = relationship(back_populates="bots")
    channels: Mapped[list["Channel"]] = relationship(back_populates="bot", cascade="all, delete-orphan")
    knowledge_base_documents: Mapped[list["KnowledgeBaseDocument"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan"
    )
