from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class Contact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per (bot, visitor) - the first-class identity that a bot's
    conversations, lead-capture answers, and LLM-extracted contact fields
    all accumulate onto, instead of each conversation carrying its own
    disconnected copy of the visitor's data.

    Scoped by bot_id (not globally unique per visitor_id) on purpose: the
    same browser-generated visitor_id embedding two different bots' widgets
    must never be treated as the same contact across tenants.
    """

    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("bot_id", "visitor_id", name="uq_contacts_bot_visitor"),)

    bot_id: Mapped[str] = mapped_column(String(36), ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    visitor_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)

    # Set when this contact turned out to be the same real person as another
    # (recognized later by a shared identity field, e.g. phone) and got
    # merged into it. Kept as a redirect rather than deleted outright -
    # deleting would break lookup-by-visitor_id for this browser/device on
    # its next message, silently re-creating a fresh empty contact and
    # undoing the merge.
    merged_into_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("contacts.id", ondelete="SET NULL"), index=True, nullable=True
    )

    # Merged (never destructively overwritten by an empty value) bag of
    # lead-capture-form answers and LLM-extracted contact fields.
    custom_fields: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    bot: Mapped["Bot"] = relationship()
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="contact")
