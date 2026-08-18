"""add contact entity, drop conversation visitor_metadata

Revision ID: 4fadf03d5e7d
Revises: 08a05a594f8b
Create Date: 2026-08-18 17:27:21.847898

"""
import json
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '4fadf03d5e7d'
down_revision: Union[str, Sequence[str], None] = '08a05a594f8b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()

    op.create_table('contacts',
    sa.Column('bot_id', sa.String(length=36), nullable=False),
    sa.Column('visitor_id', sa.String(length=255), nullable=False),
    sa.Column('custom_fields', sa.JSON(), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['bot_id'], ['bots.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('bot_id', 'visitor_id', name='uq_contacts_bot_visitor')
    )
    op.create_index(op.f('ix_contacts_bot_id'), 'contacts', ['bot_id'], unique=False)
    op.create_index(op.f('ix_contacts_visitor_id'), 'contacts', ['visitor_id'], unique=False)

    # Nullable for now - backfilled below, then locked to NOT NULL once every
    # existing row has a value.
    op.add_column('conversations', sa.Column('contact_id', sa.String(length=36), nullable=True))

    # --- data migration: fold each (bot_id, visitor_id)'s scattered
    # per-conversation visitor_metadata into one Contact row, oldest
    # conversation first so later (more complete) answers win on conflict -
    # same non-destructive-merge semantics the app already used.
    conversations_t = sa.table(
        'conversations',
        sa.column('id', sa.String),
        sa.column('bot_id', sa.String),
        sa.column('visitor_id', sa.String),
        sa.column('visitor_metadata', sa.JSON),
        sa.column('contact_id', sa.String),
        sa.column('started_at', sa.DateTime),
        sa.column('last_message_at', sa.DateTime),
    )
    contacts_t = sa.table(
        'contacts',
        sa.column('id', sa.String),
        sa.column('bot_id', sa.String),
        sa.column('visitor_id', sa.String),
        sa.column('custom_fields', sa.JSON),
        sa.column('first_seen_at', sa.DateTime),
        sa.column('last_seen_at', sa.DateTime),
        sa.column('created_at', sa.DateTime),
        sa.column('updated_at', sa.DateTime),
    )

    rows = bind.execute(
        sa.select(
            conversations_t.c.id,
            conversations_t.c.bot_id,
            conversations_t.c.visitor_id,
            conversations_t.c.visitor_metadata,
            conversations_t.c.started_at,
            conversations_t.c.last_message_at,
        ).order_by(conversations_t.c.started_at.asc())
    ).fetchall()

    contact_id_by_key: dict[tuple[str, str], str] = {}
    fields_by_key: dict[tuple[str, str], dict] = {}
    first_seen_by_key: dict[tuple[str, str], object] = {}
    last_seen_by_key: dict[tuple[str, str], object] = {}
    contact_id_by_conversation: dict[str, str] = {}

    for row in rows:
        key = (row.bot_id, row.visitor_id)
        if key not in contact_id_by_key:
            contact_id_by_key[key] = str(uuid4())
            fields_by_key[key] = {}
            first_seen_by_key[key] = row.started_at
            last_seen_by_key[key] = row.last_message_at
        elif row.last_message_at and (
            last_seen_by_key[key] is None or row.last_message_at > last_seen_by_key[key]
        ):
            last_seen_by_key[key] = row.last_message_at

        meta = row.visitor_metadata
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except (TypeError, ValueError):
                meta = None
        if isinstance(meta, dict):
            fields_by_key[key].update({k: v for k, v in meta.items() if v not in (None, "")})

        contact_id_by_conversation[row.id] = contact_id_by_key[key]

    now = sa.func.now()
    for key, contact_id in contact_id_by_key.items():
        bind.execute(
            contacts_t.insert().values(
                id=contact_id,
                bot_id=key[0],
                visitor_id=key[1],
                custom_fields=fields_by_key[key],
                first_seen_at=first_seen_by_key[key],
                last_seen_at=last_seen_by_key[key] or first_seen_by_key[key],
                created_at=now,
                updated_at=now,
            )
        )

    for conversation_id, contact_id in contact_id_by_conversation.items():
        bind.execute(
            conversations_t.update()
            .where(conversations_t.c.id == conversation_id)
            .values(contact_id=contact_id)
        )
    # --- end data migration ---

    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.alter_column('contact_id', existing_type=sa.String(length=36), nullable=False)
        batch_op.create_index(batch_op.f('ix_conversations_contact_id'), ['contact_id'], unique=False)
        batch_op.create_foreign_key(
            'fk_conversations_contact_id_contacts', 'contacts', ['contact_id'], ['id'], ondelete='CASCADE'
        )
        batch_op.drop_column('visitor_metadata')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('visitor_metadata', sa.JSON(), nullable=True))
        batch_op.drop_constraint('fk_conversations_contact_id_contacts', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_conversations_contact_id'))
        batch_op.drop_column('contact_id')
    op.drop_index(op.f('ix_contacts_visitor_id'), table_name='contacts')
    op.drop_index(op.f('ix_contacts_bot_id'), table_name='contacts')
    op.drop_table('contacts')
