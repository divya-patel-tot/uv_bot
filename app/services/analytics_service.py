from datetime import date, datetime

from sqlalchemy import String, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.schemas.analytics import AnalyticsResponse, DailyCount


async def get_bot_analytics(
    db: AsyncSession,
    bot_id: str,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> AnalyticsResponse:
    conv_filters = [Conversation.bot_id == bot_id]
    if date_from is not None:
        conv_filters.append(Conversation.started_at >= date_from)
    if date_to is not None:
        conv_filters.append(Conversation.started_at <= date_to)

    total_conversations = await db.scalar(
        select(func.count()).select_from(Conversation).where(*conv_filters)
    ) or 0

    status_rows = await db.execute(
        select(Conversation.status, func.count()).where(*conv_filters).group_by(Conversation.status)
    )
    conversations_by_status = {status.value: count for status, count in status_rows.all()}

    leads_captured = await db.scalar(
        select(func.count())
        .select_from(Conversation)
        .join(Contact, Contact.id == Conversation.contact_id)
        .where(*conv_filters, cast(Contact.custom_fields, String).notin_(["{}", "null"]))
    ) or 0

    total_messages = await db.scalar(
        select(func.count())
        .select_from(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(*conv_filters)
    ) or 0

    avg_latency = await db.scalar(
        select(func.avg(Message.latency_ms))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(*conv_filters, Message.latency_ms.is_not(None))
    )

    avg_messages_per_conversation = (total_messages / total_conversations) if total_conversations else 0.0

    # SQLite stores DateTime as ISO text, so substr() date-truncation works
    # here; this is the one query that's genuinely SQLite-flavored (Postgres
    # would use date_trunc/::date) - isolated to this single line, called out
    # for whoever does the Postgres migration.
    day_expr = func.substr(Conversation.started_at, 1, 10)
    daily_rows = await db.execute(
        select(day_expr.label("day"), func.count())
        .where(*conv_filters)
        .group_by(day_expr)
        .order_by(day_expr)
    )
    conversations_by_day = [DailyCount(date=day, count=count) for day, count in daily_rows.all() if day]

    return AnalyticsResponse(
        total_conversations=total_conversations,
        total_messages=total_messages,
        avg_messages_per_conversation=round(avg_messages_per_conversation, 2),
        conversations_by_status=conversations_by_status,
        avg_response_latency_ms=round(avg_latency, 2) if avg_latency is not None else None,
        leads_captured=leads_captured,
        conversations_by_day=conversations_by_day,
    )
