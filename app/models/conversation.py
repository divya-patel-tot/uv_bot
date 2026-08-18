from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import UUIDPrimaryKeyMixin, utcnow
from app.models.enums import ConversationStatus


class Conversation(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "conversations"

    bot_id: Mapped[str] = mapped_column(String(36), ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    channel_id: Mapped[str] = mapped_column(String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True)

    visitor_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    contact_id: Mapped[str] = mapped_column(String(36), ForeignKey("contacts.id", ondelete="CASCADE"), index=True)

    status: Mapped[ConversationStatus] = mapped_column(
        Enum(ConversationStatus), default=ConversationStatus.active, nullable=False, index=True
    )

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    page_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    bot: Mapped["Bot"] = relationship()
    channel: Mapped["Channel"] = relationship(back_populates="conversations")
    contact: Mapped["Contact"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", cascade="all, delete-orphan")

    @property
    def visitor_metadata(self) -> dict | None:
        """Back-compat accessor for API schemas/consumers still shaped around
        a per-conversation metadata bag. Source of truth is now `contact.
        custom_fields`, shared across every conversation this visitor has had
        with this bot. Callers must eager-load `contact` (selectinload) before
        touching this - it's a plain attribute access, not an awaitable, so a
        lazy load here would raise MissingGreenlet.
        """
        return self.contact.custom_fields if self.contact is not None else None
