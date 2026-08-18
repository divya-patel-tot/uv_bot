import json
import logging
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.rate_limit import check_dual_rate_limit
from app.database import get_db
from app.llm.base import LLMAuthError, LLMRateLimitError
from app.llm.factory import get_llm_provider, resolve_llm_config
from app.llm.graph import ChatState, run_chat_turn_streaming
from app.config import get_settings
from app.models.bot import Bot
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.enums import BotStatus, ChannelType, DocumentStatus, MessageRole
from app.models.knowledge_base import KnowledgeBaseDocument
from app.models.message import Message
from app.models.user import User
from app.schemas.conversation import (
    LeadSubmitRequest,
    PublicChatRequest,
    StartConversationRequest,
    StartConversationResponse,
)
from app.schemas.widget import WidgetConfigResponse
from app.services.contact_extraction import extract_contact_fields, render_contact_template, resolve_doctor_link
from app.services.conversation_service import (
    get_or_create_conversation,
    merge_contact_fields,
    resolve_returning_contact,
    touch_conversation,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["public"])

FALLBACK_ERROR_MESSAGE = "I'm having trouble responding right now. Please try again in a moment."
RATE_LIMITED_MESSAGE = "This bot is receiving too many requests right now - please try again shortly."


async def _get_active_public_bot(db: AsyncSession, bot_id: str) -> Bot:
    result = await db.execute(select(Bot).where(Bot.id == bot_id))
    bot = result.scalar_one_or_none()
    # Never distinguish "doesn't exist" from "exists but disabled" to an
    # anonymous caller - both are 404.
    if bot is None or not bot.is_public or bot.status != BotStatus.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bot not found")
    return bot


async def _get_website_channel(db: AsyncSession, bot_id: str) -> Channel:
    result = await db.execute(
        select(Channel).where(Channel.bot_id == bot_id, Channel.channel_type == ChannelType.website)
    )
    channel = result.scalar_one_or_none()
    if channel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bot has no website channel configured")
    return channel


def _normalize_domain(host: str) -> str:
    host = host.lower().strip()
    return host[4:] if host.startswith("www.") else host


def _validate_origin(bot: Bot, request: Request) -> bool:
    """Anti-embedding-theft check (Section 7/8.4). allowed_domains is
    optional - empty/None means "allow any domain", the reasonable MVP
    default so owners aren't confused why a widget "doesn't work" on a
    domain they just added. When set, `www.` is normalized away on both
    sides before comparing, so owners don't need to list both variants.
    """
    if not bot.allowed_domains:
        return True

    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return False

    host = urlparse(origin).hostname or origin
    normalized = _normalize_domain(host)
    allowed = {_normalize_domain(d) for d in bot.allowed_domains}
    return normalized in allowed


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def _kb_has_indexed_documents(db: AsyncSession, bot_id: str) -> bool:
    count = await db.scalar(
        select(func.count())
        .select_from(KnowledgeBaseDocument)
        .where(KnowledgeBaseDocument.bot_id == bot_id, KnowledgeBaseDocument.status == DocumentStatus.indexed)
    )
    return bool(count)


async def _recent_history(db: AsyncSession, conversation_id: str, limit: int) -> list[dict]:
    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.role != MessageRole.system)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    messages = list(result.scalars().all())
    messages.reverse()
    return [{"role": m.role.value, "content": m.content} for m in messages]


def _pending_lead_capture_fields(bot: Bot, visitor_metadata: dict | None) -> list[dict] | None:
    config = bot.lead_capture_config
    if not config or not config.get("enabled"):
        return None
    fields = config.get("fields") or []
    collected = set((visitor_metadata or {}).keys())
    missing = [f for f in fields if f["key"] not in collected]
    return missing or None


@router.get("/bots/{bot_id}/widget-config", response_model=WidgetConfigResponse)
async def widget_config(bot_id: str, db: AsyncSession = Depends(get_db)):
    bot = await _get_active_public_bot(db, bot_id)
    return WidgetConfigResponse(
        bot_id=bot.id,
        name=bot.name,
        welcome_message=bot.welcome_message,
        starter_questions=bot.starter_questions,
        widget_theme_config=bot.widget_theme_config,
        lead_capture_config=bot.lead_capture_config,
    )


@router.post("/bots/{bot_id}/conversations", response_model=StartConversationResponse, status_code=status.HTTP_201_CREATED)
async def start_conversation(
    bot_id: str, request: Request, payload: StartConversationRequest, db: AsyncSession = Depends(get_db)
):
    """Creates (or resumes) a conversation for a visitor before any message
    is sent. Needed so a `before_chat`-triggered lead capture form - shown
    the moment the widget opens - has a conversation_id to attach the
    submitted lead fields to via POST /conversations/{id}/lead, ahead of the
    first POST /chat call. Widgets without a before_chat trigger don't need
    to call this explicitly; POST /chat creates the conversation lazily.
    """
    bot = await _get_active_public_bot(db, bot_id)

    if not _validate_origin(bot, request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This domain is not authorized to embed this bot")

    channel = await _get_website_channel(db, bot.id)
    conversation = await get_or_create_conversation(
        db, bot_id=bot.id, channel_id=channel.id, visitor_id=payload.visitor_id, page_url=payload.page_url
    )

    contact = conversation.contact
    lead_config = bot.lead_capture_config or {}
    required_fields: list[str] = []
    if lead_config.get("enabled") and lead_config.get("trigger") == "before_chat":
        collected = set((contact.custom_fields or {}).keys())
        required_fields = [
            f["key"] for f in lead_config.get("fields", []) if f.get("required") and f["key"] not in collected
        ]

    return StartConversationResponse(
        conversation_id=conversation.id,
        visitor_metadata=contact.custom_fields,
        lead_capture_required_fields=required_fields,
    )


@router.post("/chat")
async def public_chat(request: Request, payload: PublicChatRequest, db: AsyncSession = Depends(get_db)):
    bot = await _get_active_public_bot(db, payload.bot_id)

    if not _validate_origin(bot, request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This domain is not authorized to embed this bot")

    allowed, message = check_dual_rate_limit(bot.id, payload.visitor_id, bot.rate_limit_per_minute)
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, message)

    if not payload.message.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "message must not be empty")

    channel = await _get_website_channel(db, bot.id)

    conversation = await get_or_create_conversation(
        db, bot_id=bot.id, channel_id=channel.id, visitor_id=payload.visitor_id, page_url=payload.page_url
    )
    contact = conversation.contact

    # before_chat lead capture is primarily enforced by the frontend (form
    # gates the chat UI), but re-checked here since the frontend can't be
    # trusted to have actually done so.
    lead_config = bot.lead_capture_config or {}
    if lead_config.get("enabled") and lead_config.get("trigger") == "before_chat":
        required_keys = {f["key"] for f in lead_config.get("fields", []) if f.get("required")}
        collected_keys = set((contact.custom_fields or {}).keys())
        if not required_keys.issubset(collected_keys):
            raise HTTPException(
                status.HTTP_428_PRECONDITION_REQUIRED,
                {
                    "code": "lead_required",
                    "message": "lead information must be submitted before chatting with this bot",
                    "missing": sorted(required_keys - collected_keys),
                },
            )

    settings = get_settings()

    owner_result = await db.execute(select(User).where(User.id == bot.owner_id))
    owner = owner_result.scalar_one()

    try:
        provider = get_llm_provider(bot)
        llm_config = resolve_llm_config(bot, owner)
    except ValueError as exc:
        # No usable API key configured at all - this is an owner-actionable
        # setup problem, not a transient failure.
        error_message = Message(
            conversation_id=conversation.id, role=MessageRole.assistant, content=FALLBACK_ERROR_MESSAGE, is_error=True
        )
        db.add(error_message)
        bot.last_error = str(exc)
        await db.commit()

        async def _config_error_stream():
            yield _sse("error", {"message": FALLBACK_ERROR_MESSAGE})

        return StreamingResponse(_config_error_stream(), media_type="text/event-stream")

    # History fetched before this turn's message is persisted, so it never
    # needs to be de-duplicated against the row we're about to add below.
    pre_turn_history = await _recent_history(db, conversation.id, settings.MAX_HISTORY_MESSAGES)

    if bot.contact_fields_config:
        extracted = await extract_contact_fields(
            provider,
            llm_config,
            bot.contact_fields_config,
            contact.custom_fields,
            pre_turn_history,
            payload.message,
        )
        if extracted:
            contact = await merge_contact_fields(db, contact, extracted)
            if "phone" in extracted:
                contact = await resolve_returning_contact(db, contact)
                conversation.contact_id = contact.id
                conversation.contact = contact

    if bot.doctors_config:
        link = resolve_doctor_link(
            bot.doctors_config,
            contact.custom_fields.get("branch"),
            contact.custom_fields.get("preferred_doctor"),
        )
        if link and contact.custom_fields.get("doctor_link") != link:
            contact = await merge_contact_fields(db, contact, {"doctor_link": link})

    user_message = Message(conversation_id=conversation.id, role=MessageRole.user, content=payload.message)
    db.add(user_message)
    await db.commit()
    await touch_conversation(db, conversation)

    kb_has_documents = await _kb_has_indexed_documents(db, bot.id)
    history = pre_turn_history
    system_prompt = render_contact_template(bot.system_prompt, contact.custom_fields)
    visitor_bits = {k: v for k, v in (contact.custom_fields or {}).items() if v}
    if visitor_bits:
        identity = ", ".join(f"{k}: {v}" for k, v in visitor_bits.items())
        system_prompt = (
            f"{system_prompt}\n\nThe visitor you are speaking with is already identified ({identity}). "
            "Use their name if you have it. Do not ask for these details again."
        )

    initial_state: ChatState = {
        "bot_id": bot.id,
        "system_prompt": system_prompt,
        "history": history,
        "user_message": payload.message,
        "kb_has_documents": kb_has_documents,
        "provider": provider,
        "llm_config": llm_config,
        "retrieved_chunks": [],
        "response_content": "",
        "tokens_used": None,
        "latency_ms": 0,
    }

    async def event_stream():
        content_so_far = ""
        try:
            async for kind, data in run_chat_turn_streaming(initial_state):
                if kind == "token":
                    content_so_far += data
                    yield _sse("token", {"delta": data})
                elif kind == "final":
                    retrieved_chunks = data.get("retrieved_chunks") or []
                    tokens_used = data.get("tokens_used")
                    latency_ms = data.get("latency_ms", 0)
                    final_content = data.get("response_content") or content_so_far

                    assistant_message = Message(
                        conversation_id=conversation.id,
                        role=MessageRole.assistant,
                        content=final_content,
                        tokens_used=tokens_used,
                        latency_ms=latency_ms,
                        retrieved_chunks=retrieved_chunks,
                    )
                    db.add(assistant_message)
                    await db.commit()
                    await db.refresh(assistant_message)
                    await touch_conversation(db, conversation)

                    if bot.last_error is not None:
                        bot.last_error = None
                        await db.commit()

                    user_message_count = await db.scalar(
                        select(func.count())
                        .select_from(Message)
                        .where(Message.conversation_id == conversation.id, Message.role == MessageRole.user)
                    )
                    lead_prompt = None
                    if (
                        lead_config.get("enabled")
                        and lead_config.get("trigger") == "after_n_messages"
                        and (lead_config.get("trigger_value") or 0) <= (user_message_count or 0)
                    ):
                        lead_prompt = _pending_lead_capture_fields(bot, contact.custom_fields)

                    yield _sse(
                        "done",
                        {
                            "conversation_id": conversation.id,
                            "message_id": assistant_message.id,
                            "tokens_used": tokens_used,
                            "latency_ms": latency_ms,
                            "retrieved_chunks": retrieved_chunks,
                            "lead_capture_prompt": lead_prompt,
                        },
                    )
        except LLMAuthError as exc:
            # Actionable by the OWNER, never surfaced to the anonymous
            # visitor beyond a generic message.
            logger.error("LLM auth error for bot %s: %s", bot.id, exc)
            bot.last_error = f"Authentication failed: {exc}"
            error_message = Message(
                conversation_id=conversation.id,
                role=MessageRole.assistant,
                content=FALLBACK_ERROR_MESSAGE,
                is_error=True,
            )
            db.add(error_message)
            await db.commit()
            yield _sse("error", {"message": FALLBACK_ERROR_MESSAGE})
        except LLMRateLimitError:
            yield _sse("error", {"message": RATE_LIMITED_MESSAGE})
        except Exception as exc:  # noqa: BLE001 - must never crash the stream; covers LLMUpstreamError too
            logger.exception("Chat turn failed for bot %s conversation %s", bot.id, conversation.id)
            error_message = Message(
                conversation_id=conversation.id,
                role=MessageRole.assistant,
                content=content_so_far or FALLBACK_ERROR_MESSAGE,
                is_error=True,
            )
            db.add(error_message)
            await db.commit()
            yield _sse("error", {"message": FALLBACK_ERROR_MESSAGE})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/conversations/{conversation_id}/lead")
async def submit_lead(conversation_id: str, payload: LeadSubmitRequest, db: AsyncSession = Depends(get_db)):
    """Separate from the chat endpoint on purpose - lead submission has its
    own validation responsibilities (Section 5.3) and shouldn't overload the
    chat endpoint's contract.
    """
    result = await db.execute(
        select(Conversation).options(selectinload(Conversation.contact)).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")

    bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
    bot = bot_result.scalar_one_or_none()
    lead_config = (bot.lead_capture_config if bot else None) or {}
    field_specs = {f["key"]: f for f in lead_config.get("fields", [])}

    validated: dict[str, str] = {}
    for key, value in payload.fields.items():
        spec = field_specs.get(key)
        value = (value or "").strip()
        if spec and spec.get("required") and not value:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"'{key}' is required")
        if value and spec:
            field_type = spec.get("type")
            if field_type == "email" and "@" not in value:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"'{key}' must be a valid email address")
            if field_type == "phone":
                digits = "".join(ch for ch in value if ch.isdigit())
                if len(digits) < 7:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"'{key}' must be a valid phone number")
        validated[key] = value

    contact = await merge_contact_fields(db, conversation.contact, validated)
    if "phone" in validated:
        contact = await resolve_returning_contact(db, contact)
    return {"visitor_metadata": contact.custom_fields}
