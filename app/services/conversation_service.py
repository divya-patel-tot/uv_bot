from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings
from app.models.common import utcnow
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.enums import ConversationStatus

settings = get_settings()

# Convention, not configuration: whichever contact field (lead-capture or
# LLM-extracted) is keyed exactly "phone" is treated as the cross-session
# identity for returning-visitor detection.
IDENTITY_FIELD_KEY = "phone"


async def get_or_create_contact(db: AsyncSession, bot_id: str, visitor_id: str) -> Contact:
    """The identity a bot's conversations, lead-capture answers, and
    LLM-extracted fields all accumulate onto - one row per (bot, visitor),
    persisting across however many separate conversation sessions that
    visitor has over time.
    """
    result = await db.execute(select(Contact).where(Contact.bot_id == bot_id, Contact.visitor_id == visitor_id))
    contact = result.scalar_one_or_none()
    if contact is not None:
        return await _follow_merge(db, contact)

    contact = Contact(bot_id=bot_id, visitor_id=visitor_id, custom_fields={})
    db.add(contact)
    await db.commit()
    await db.refresh(contact)
    return contact


async def _follow_merge(db: AsyncSession, contact: Contact) -> Contact:
    """Resolves a contact that may have been merged into another one, in
    case this visitor_id's own row is now just a redirect."""
    seen = set()
    while contact.merged_into_id and contact.id not in seen:
        seen.add(contact.id)
        result = await db.execute(select(Contact).where(Contact.id == contact.merged_into_id))
        target = result.scalar_one_or_none()
        if target is None:
            break
        contact = target
    return contact


async def get_or_create_conversation(
    db: AsyncSession,
    bot_id: str,
    channel_id: str,
    visitor_id: str,
    page_url: str | None = None,
) -> Conversation:
    """Reuses an active conversation for this (bot, visitor) pair within the
    inactivity window, otherwise starts a new one under the same Contact.

    Deliberately channel-agnostic (takes channel_id rather than assuming
    "website") and unit-testable in isolation - this same function will be
    reused unchanged when WhatsApp is added, with visitor_id being a phone
    number instead of a browser-generated UUID.
    """
    contact = await get_or_create_contact(db, bot_id, visitor_id)

    cutoff = utcnow() - timedelta(minutes=settings.CONVERSATION_INACTIVITY_MINUTES)

    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.contact))
        .where(
            Conversation.bot_id == bot_id,
            Conversation.channel_id == channel_id,
            Conversation.visitor_id == visitor_id,
            Conversation.status == ConversationStatus.active,
            Conversation.last_message_at >= cutoff,
        )
        .order_by(Conversation.last_message_at.desc())
    )
    existing = result.scalars().first()
    if existing is not None:
        return existing

    conversation = Conversation(
        bot_id=bot_id,
        channel_id=channel_id,
        visitor_id=visitor_id,
        status=ConversationStatus.active,
        page_url=page_url,
        contact_id=contact.id,
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    conversation.contact = contact  # already loaded - avoids a lazy-load on first access
    return conversation


async def touch_conversation(db: AsyncSession, conversation: Conversation) -> None:
    conversation.last_message_at = utcnow()
    await db.commit()


async def end_conversation(db: AsyncSession, conversation: Conversation) -> None:
    conversation.status = ConversationStatus.ended
    conversation.ended_at = utcnow()
    await db.commit()


async def merge_contact_fields(db: AsyncSession, contact: Contact, fields: dict) -> Contact:
    merged = dict(contact.custom_fields or {})
    merged.update({k: v for k, v in fields.items() if v is not None and str(v).strip() != ""})
    contact.custom_fields = merged
    contact.last_seen_at = utcnow()
    flag_modified(contact, "custom_fields")
    await db.commit()
    await db.refresh(contact)
    return contact


async def resolve_returning_contact(db: AsyncSession, contact: Contact) -> Contact:
    """Called whenever `contact.custom_fields` gains a "phone" value. Looks
    for another contact on the same bot already holding that phone number -
    the same real person on a different browser/device - and if found,
    merges this session onto that older, canonical contact (moving its
    conversations over and marking them a returning patient) rather than
    leaving two disconnected contact records for one person. If no match
    exists, this is the first time this phone number has been seen, so it's
    marked as a new patient.

    Idempotent: once merged, this session's conversations already point at
    the canonical contact, so calling this again on a later turn just
    re-confirms patient_type without finding anything left to merge.
    """
    phone = (contact.custom_fields or {}).get(IDENTITY_FIELD_KEY)
    if not phone:
        return contact

    result = await db.execute(
        select(Contact).where(
            Contact.bot_id == contact.bot_id, Contact.id != contact.id, Contact.merged_into_id.is_(None)
        )
    )
    match = next(
        (c for c in result.scalars().all() if (c.custom_fields or {}).get(IDENTITY_FIELD_KEY) == phone), None
    )

    if match is None:
        if contact.custom_fields.get("patient_type") != "new":
            merged = {**contact.custom_fields, "patient_type": "new"}
            contact.custom_fields = merged
            flag_modified(contact, "custom_fields")
            await db.commit()
            await db.refresh(contact)
        return contact

    # match's own values win on conflict (it's the canonical, longer-lived
    # record); anything only this session collected before the merge fills
    # in whatever match doesn't already have.
    match.custom_fields = {**contact.custom_fields, **match.custom_fields, "patient_type": "existing"}
    match.last_seen_at = utcnow()
    flag_modified(match, "custom_fields")

    await db.execute(update(Conversation).where(Conversation.contact_id == contact.id).values(contact_id=match.id))
    # Redirect rather than delete: this visitor_id's row must keep resolving
    # to `match` the next time this browser/device sends a message, not
    # silently spawn a fresh empty contact once it's gone.
    contact.merged_into_id = match.id
    await db.commit()
    await db.refresh(match)
    return match


async def mark_stale_conversations_abandoned(db: AsyncSession) -> int:
    """Sweeps active conversations whose last message is older than the
    inactivity window and marks them abandoned. Run opportunistically (e.g.
    from a background task on writes) rather than as a dedicated scheduler
    process - acceptable at MVP scale, cheap to move to a real scheduled job
    later without touching the conversation model.
    """
    cutoff = utcnow() - timedelta(minutes=settings.CONVERSATION_INACTIVITY_MINUTES)
    result = await db.execute(
        select(Conversation).where(
            Conversation.status == ConversationStatus.active,
            Conversation.last_message_at < cutoff,
        )
    )
    stale = list(result.scalars().all())
    for conversation in stale:
        conversation.status = ConversationStatus.abandoned
    if stale:
        await db.commit()
    return len(stale)
