import shutil
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.bot import Bot
from app.models.channel import Channel
from app.models.enums import ChannelType
from app.schemas.bot import BotCreate, BotUpdate, WidgetThemeConfig
from app.services.chroma_service import delete_bot_collection
from app.services.encryption import encrypt_secret

settings = get_settings()


def _encrypt_custom_api_config(config: dict | None) -> dict | None:
    if config is None:
        return None
    config = dict(config)
    auth_value = config.get("auth_header_value")
    if auth_value:
        config["auth_header_value"] = encrypt_secret(auth_value)
    return config


async def get_owned_bot(db: AsyncSession, bot_id: str, owner_id: str) -> Bot:
    """Fetches a bot scoped to its owner at the query layer - never just via
    a route decorator - so one owner can never read/edit/delete a bot they
    don't own, even if they guess another tenant's bot_id.
    """
    result = await db.execute(select(Bot).where(Bot.id == bot_id, Bot.owner_id == owner_id))
    bot = result.scalar_one_or_none()
    if bot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bot not found")
    return bot


async def list_bots(db: AsyncSession, owner_id: str, page: int, page_size: int) -> tuple[list[Bot], int]:
    total = await db.scalar(select(func.count()).select_from(Bot).where(Bot.owner_id == owner_id))
    result = await db.execute(
        select(Bot)
        .where(Bot.owner_id == owner_id)
        .order_by(Bot.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result.scalars().all()), total or 0


async def create_bot(db: AsyncSession, owner_id: str, payload: BotCreate) -> Bot:
    data = payload.model_dump(exclude={"groq_api_key", "custom_api_config"})
    theme = data.get("widget_theme_config")
    if isinstance(theme, dict) and not theme:
        data["widget_theme_config"] = WidgetThemeConfig().model_dump()
    bot = Bot(owner_id=owner_id, **data)

    if payload.groq_api_key:
        bot.groq_api_key_encrypted = encrypt_secret(payload.groq_api_key)
    if payload.custom_api_config:
        bot.custom_api_config = _encrypt_custom_api_config(payload.custom_api_config.model_dump())

    db.add(bot)
    await db.flush()  # assign bot.id before creating the channel

    # Every bot gets exactly one auto-created `website` channel (Section 3).
    # Conversations/messages reference channel_id, not bot_id, so future
    # channels (whatsapp) slot in without touching this table's consumers.
    channel = Channel(bot_id=bot.id, channel_type=ChannelType.website, is_active=True)
    db.add(channel)

    await db.commit()
    await db.refresh(bot)
    return bot


_LLM_CONFIG_FIELDS = {"groq_api_key", "custom_api_config", "llm_provider", "groq_model"}


async def update_bot(db: AsyncSession, bot: Bot, payload: BotUpdate) -> Bot:
    data = payload.model_dump(exclude_unset=True, exclude={"groq_api_key", "custom_api_config"})
    for field, value in data.items():
        setattr(bot, field, value)

    if "groq_api_key" in payload.model_fields_set:
        bot.groq_api_key_encrypted = encrypt_secret(payload.groq_api_key) if payload.groq_api_key else None
    if "custom_api_config" in payload.model_fields_set:
        bot.custom_api_config = (
            _encrypt_custom_api_config(payload.custom_api_config.model_dump())
            if payload.custom_api_config
            else None
        )

    # A stale last_error (e.g. "no API key configured") would otherwise sit
    # on the dashboard until the next successful chat turn clears it, even
    # right after the owner has just fixed the underlying config - re-saving
    # any LLM-relevant field is a reasonable signal they've taken corrective
    # action, so drop it eagerly instead of leaving a misleading banner up.
    if bot.last_error is not None and payload.model_fields_set & _LLM_CONFIG_FIELDS:
        bot.last_error = None

    await db.commit()
    await db.refresh(bot)
    return bot


async def duplicate_bot(db: AsyncSession, bot: Bot) -> Bot:
    """Clones a bot's config (not its conversations/KB) as a starting point
    for a new bot.
    """
    clone = Bot(
        owner_id=bot.owner_id,
        name=f"{bot.name} (copy)",
        description=bot.description,
        llm_provider=bot.llm_provider,
        groq_model=bot.groq_model,
        groq_api_key_encrypted=bot.groq_api_key_encrypted,
        custom_api_config=bot.custom_api_config,
        system_prompt=bot.system_prompt,
        temperature=bot.temperature,
        max_tokens=bot.max_tokens,
        welcome_message=bot.welcome_message,
        starter_questions=list(bot.starter_questions or []),
        lead_capture_config=bot.lead_capture_config,
        contact_fields_config=list(bot.contact_fields_config or []),
        doctors_config=list(bot.doctors_config or []),
        widget_theme_config=dict(bot.widget_theme_config or {}),
        rate_limit_per_minute=bot.rate_limit_per_minute,
        allowed_domains=list(bot.allowed_domains) if bot.allowed_domains else None,
        is_public=bot.is_public,
    )
    db.add(clone)
    await db.flush()

    channel = Channel(bot_id=clone.id, channel_type=ChannelType.website, is_active=True)
    db.add(channel)

    await db.commit()
    await db.refresh(clone)
    return clone


async def delete_bot(db: AsyncSession, bot: Bot) -> None:
    """Cascade delete. SQLAlchemy/FK cascade handles the SQL side
    (channels/conversations/messages/KB rows); ChromaDB and uploaded files
    live outside the ORM's knowledge and must be cleaned up explicitly.
    """
    delete_bot_collection(bot.id)

    upload_dir = Path(settings.UPLOAD_DIR) / bot.id
    if upload_dir.exists():
        shutil.rmtree(upload_dir, ignore_errors=True)

    await db.delete(bot)
    await db.commit()


def bot_to_read_dict(bot: Bot) -> dict:
    """Builds the API-facing view of a Bot, redacting secrets that must
    never round-trip back to the client (encrypted key ciphertext, encrypted
    custom-endpoint auth header value).
    """
    custom_api_config = None
    if bot.custom_api_config:
        custom_api_config = dict(bot.custom_api_config)
        if custom_api_config.get("auth_header_value"):
            custom_api_config["auth_header_value"] = "********"

    return {
        "id": bot.id,
        "owner_id": bot.owner_id,
        "name": bot.name,
        "description": bot.description,
        "status": bot.status,
        "llm_provider": bot.llm_provider,
        "groq_model": bot.groq_model,
        "has_groq_api_key": bool(bot.groq_api_key_encrypted),
        "custom_api_config": custom_api_config,
        "system_prompt": bot.system_prompt,
        "temperature": bot.temperature,
        "max_tokens": bot.max_tokens,
        "welcome_message": bot.welcome_message,
        "starter_questions": bot.starter_questions,
        "lead_capture_config": bot.lead_capture_config,
        "contact_fields_config": bot.contact_fields_config,
        "doctors_config": bot.doctors_config,
        "widget_theme_config": bot.widget_theme_config,
        "rate_limit_per_minute": bot.rate_limit_per_minute,
        "allowed_domains": bot.allowed_domains,
        "is_public": bot.is_public,
        "last_error": bot.last_error,
        "created_at": bot.created_at,
        "updated_at": bot.updated_at,
    }
