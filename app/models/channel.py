from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import UUIDPrimaryKeyMixin, utcnow
from app.models.enums import ChannelType


class Channel(UUIDPrimaryKeyMixin, Base):
    """A Bot's presence on one delivery surface.

    Every Bot gets exactly one auto-created `website` Channel. Conversations
    and Messages reference channel_id rather than bot_id directly, so adding
    a new channel type (e.g. whatsapp) later is a new enum value + a new
    webhook route creating rows against a new Channel - not a rewrite of
    conversation storage, LLM routing, or KB retrieval.
    """

    __tablename__ = "channels"

    bot_id: Mapped[str] = mapped_column(String(36), ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    channel_type: Mapped[ChannelType] = mapped_column(Enum(ChannelType), nullable=False)

    # website: unused today, config lives on Bot. whatsapp (Phase 2, not
    # implemented): would hold phone_number_id / access_token reference etc.
    # Column exists now so no migration is needed when that lands.
    channel_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    bot: Mapped["Bot"] = relationship(back_populates="channels")
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="channel", cascade="all, delete-orphan")
