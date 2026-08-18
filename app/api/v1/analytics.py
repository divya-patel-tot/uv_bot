from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import get_current_user
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.enums import ConversationStatus
from app.models.message import Message
from app.models.user import User
from app.schemas.analytics import AnalyticsResponse
from app.schemas.common import PaginatedResponse
from app.schemas.contact import ContactRead
from app.schemas.conversation import ConversationDetailRead, ConversationRead
from app.services.analytics_service import get_bot_analytics
from app.services.bot_service import get_owned_bot
from app.services.csv_export import export_leads_csv

router = APIRouter(prefix="/bots/{bot_id}", tags=["analytics"])


@router.get("/analytics", response_model=AnalyticsResponse)
async def bot_analytics(
    bot_id: str,
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_owned_bot(db, bot_id, current_user.id)
    return await get_bot_analytics(db, bot_id, date_from, date_to)


@router.get("/conversations", response_model=PaginatedResponse[ConversationRead])
async def list_conversations(
    bot_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: ConversationStatus | None = Query(default=None, alias="status"),
    has_lead: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_owned_bot(db, bot_id, current_user.id)

    filters = [Conversation.bot_id == bot_id]
    needs_contact_join = False
    if status_filter is not None:
        filters.append(Conversation.status == status_filter)
    if has_lead is True:
        needs_contact_join = True
        filters.append(cast(Contact.custom_fields, String).notin_(["{}", "null"]))
    if q and q.strip():
        needs_contact_join = True
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Conversation.visitor_id.ilike(term),
                Conversation.page_url.ilike(term),
                cast(Contact.custom_fields, String).ilike(term),
            )
        )

    count_query = select(func.count()).select_from(Conversation)
    list_query = select(Conversation, func.count(Message.id)).outerjoin(
        Message, Message.conversation_id == Conversation.id
    )
    if needs_contact_join:
        count_query = count_query.join(Contact, Contact.id == Conversation.contact_id)
        list_query = list_query.join(Contact, Contact.id == Conversation.contact_id)

    total = await db.scalar(count_query.where(*filters))
    result = await db.execute(
        list_query.options(selectinload(Conversation.contact))
        .where(*filters)
        .group_by(Conversation.id)
        .order_by(Conversation.last_message_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = result.all()
    items = []
    for conversation, message_count in rows:
        item = ConversationRead.model_validate(conversation)
        item.message_count = message_count
        items.append(item)

    return PaginatedResponse(items=items, total=total or 0, page=page, page_size=page_size)


@router.get("/contacts", response_model=PaginatedResponse[ContactRead])
async def list_contacts(
    bot_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    q: str | None = Query(default=None, max_length=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One row per distinct visitor for this bot - deduplicated across
    however many separate conversation sessions they've had, unlike
    /conversations?has_lead=true which is one row per conversation.
    """
    await get_owned_bot(db, bot_id, current_user.id)

    filters = [Contact.bot_id == bot_id, cast(Contact.custom_fields, String).notin_(["{}", "null"])]
    if q and q.strip():
        term = f"%{q.strip()}%"
        filters.append(or_(Contact.visitor_id.ilike(term), cast(Contact.custom_fields, String).ilike(term)))

    total = await db.scalar(select(func.count()).select_from(Contact).where(*filters))
    result = await db.execute(
        select(Contact, func.count(Conversation.id))
        .outerjoin(Conversation, Conversation.contact_id == Contact.id)
        .where(*filters)
        .group_by(Contact.id)
        .order_by(Contact.last_seen_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = []
    for contact, conversation_count in result.all():
        item = ContactRead.model_validate(contact)
        item.conversation_count = conversation_count
        items.append(item)

    return PaginatedResponse(items=items, total=total or 0, page=page, page_size=page_size)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailRead)
async def get_conversation(
    bot_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_owned_bot(db, bot_id, current_user.id)
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.contact))
        .where(Conversation.id == conversation_id, Conversation.bot_id == bot_id)
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")

    messages_result = await db.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at.asc())
    )
    messages = list(messages_result.scalars().all())

    # Built from ConversationRead (no `messages` field) rather than
    # model_validate()-ing straight into ConversationDetailRead: the latter
    # would make Pydantic touch conversation.messages itself, triggering a
    # lazy-load SQLAlchemy can't do outside an awaited context (MissingGreenlet).
    base = ConversationRead.model_validate(conversation)
    detail = ConversationDetailRead(**base.model_dump(), messages=messages)
    detail.message_count = len(messages)
    return detail


@router.get("/leads/export")
async def export_leads(
    bot_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await get_owned_bot(db, bot_id, current_user.id)
    csv_content = await export_leads_csv(db, bot_id)
    return StreamingResponse(
        iter([csv_content]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="leads_{bot_id}.csv"'},
    )
