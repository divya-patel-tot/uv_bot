from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.llm.base import LLMAuthError, LLMProviderError, LLMRateLimitError, LLMUpstreamError
from app.llm.factory import get_llm_provider, resolve_llm_config
from app.models.user import User
from app.schemas.bot import BotCreate, BotRead, BotUpdate
from app.schemas.common import PaginatedResponse
from app.services.bot_service import (
    bot_to_read_dict,
    create_bot,
    delete_bot,
    duplicate_bot,
    get_owned_bot,
    list_bots,
    update_bot,
)

router = APIRouter(prefix="/bots", tags=["bots"])


@router.post("", response_model=BotRead, status_code=status.HTTP_201_CREATED)
async def create_bot_route(
    payload: BotCreate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    bot = await create_bot(db, current_user.id, payload)
    return bot_to_read_dict(bot)


@router.get("", response_model=PaginatedResponse[BotRead])
async def list_bots_route(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bots, total = await list_bots(db, current_user.id, page, page_size)
    return PaginatedResponse(items=[bot_to_read_dict(b) for b in bots], total=total, page=page, page_size=page_size)


@router.get("/{bot_id}", response_model=BotRead)
async def get_bot_route(
    bot_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    bot = await get_owned_bot(db, bot_id, current_user.id)
    return bot_to_read_dict(bot)


@router.patch("/{bot_id}", response_model=BotRead)
async def update_bot_route(
    bot_id: str,
    payload: BotUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await get_owned_bot(db, bot_id, current_user.id)
    bot = await update_bot(db, bot, payload)
    return bot_to_read_dict(bot)


@router.delete("/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot_route(
    bot_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    bot = await get_owned_bot(db, bot_id, current_user.id)
    await delete_bot(db, bot)


@router.post("/{bot_id}/duplicate", response_model=BotRead, status_code=status.HTTP_201_CREATED)
async def duplicate_bot_route(
    bot_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    bot = await get_owned_bot(db, bot_id, current_user.id)
    clone = await duplicate_bot(db, bot)
    return bot_to_read_dict(clone)


@router.post("/{bot_id}/test-message")
async def test_message_route(
    bot_id: str,
    payload: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Lets the owner test the bot from the dashboard. Reuses the same
    LLMProvider generation path as the public widget but through an
    authenticated, non-rate-limited route - not the public chat endpoint.
    """
    bot = await get_owned_bot(db, bot_id, current_user.id)
    message = (payload or {}).get("message", "").strip()
    if not message:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "message is required")

    provider = get_llm_provider(bot)
    try:
        config = resolve_llm_config(bot, current_user)
        messages = [
            {"role": "system", "content": bot.system_prompt},
            {"role": "user", "content": message},
        ]
        response = await provider.generate(messages, config)
    except LLMAuthError as exc:
        bot.last_error = f"Authentication failed: {exc}"
        await db.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The configured LLM credentials were rejected") from exc
    except LLMRateLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "The LLM provider is rate-limiting requests") from exc
    except (LLMUpstreamError, LLMProviderError, ValueError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    return {
        "content": response.content,
        "tokens_used": response.tokens_used,
        "latency_ms": response.latency_ms,
    }
