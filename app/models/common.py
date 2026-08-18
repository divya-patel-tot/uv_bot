from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column


def new_uuid() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UUIDPrimaryKeyMixin:
    """UUID (string) primary keys instead of autoincrement integers.

    Sequential integer PKs leak tenant/bot counts across a multi-tenant
    platform and behave inconsistently across SQLite/Postgres. UUIDs are
    generated in Python (not DB-side) so the same code path works
    identically regardless of the underlying engine.
    """

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)


class TimestampMixin:
    """UTC timestamps generated in Python, never via engine-specific SQL
    defaults (SQLite and Postgres format CURRENT_TIMESTAMP differently).
    """

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
