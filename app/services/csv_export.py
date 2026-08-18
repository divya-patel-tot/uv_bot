import csv
import io

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contact import Contact


async def export_leads_csv(db: AsyncSession, bot_id: str) -> str:
    result = await db.execute(
        select(Contact)
        .where(Contact.bot_id == bot_id, cast(Contact.custom_fields, String).notin_(["{}", "null"]))
        .order_by(Contact.first_seen_at.desc())
    )
    contacts = list(result.scalars().all())

    field_keys: list[str] = []
    for contact in contacts:
        for key in contact.custom_fields or {}:
            if key not in field_keys:
                field_keys.append(key)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["contact_id", "visitor_id", "first_seen_at", "last_seen_at", *field_keys])

    for contact in contacts:
        fields = contact.custom_fields or {}
        writer.writerow(
            [
                contact.id,
                contact.visitor_id,
                contact.first_seen_at.isoformat(),
                contact.last_seen_at.isoformat(),
                *[fields.get(key, "") for key in field_keys],
            ]
        )

    return buffer.getvalue()
