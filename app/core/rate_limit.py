"""Rate limiting, built on `slowapi` / its underlying `limits` engine.

Two things live here:

1. `limiter` - a standard slowapi Limiter (IP-keyed) for simple decorator use
   on routes like login (brute-force protection) via `@limiter.limit(...)`.
2. `check_dual_rate_limit` - the public chat endpoint needs a *dynamic*,
   per-bot-configurable limit (`Bot.rate_limit_per_minute`) plus a second,
   independent per-visitor limit, which isn't expressible as a static
   decorator string. It's built directly on the `limits` moving-window
   strategy that slowapi itself wraps, sharing the same storage backend
   (in-memory by default, or Redis via RATE_LIMIT_STORAGE_URI) - two layers:
   one key protects a bot from being hammered in aggregate, the other stops
   a single visitor from spamming that one bot.
"""

from limits import RateLimitItemPerMinute
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import get_settings

settings = get_settings()

limiter = Limiter(key_func=get_remote_address, storage_uri=settings.RATE_LIMIT_STORAGE_URI)

_storage = storage_from_string(settings.RATE_LIMIT_STORAGE_URI)
_strategy = MovingWindowRateLimiter(_storage)

# Visitor-level limit is intentionally stricter than the bot-level ceiling
# and floored so a very low bot-level limit doesn't round down to zero.
_VISITOR_LIMIT_FRACTION = 0.5
_VISITOR_LIMIT_MIN = 5


def check_dual_rate_limit(bot_id: str, visitor_id: str, bot_limit_per_minute: int) -> tuple[bool, str | None]:
    bot_item = RateLimitItemPerMinute(bot_limit_per_minute)
    if not _strategy.hit(bot_item, f"bot:{bot_id}"):
        return False, "this bot is receiving too many requests right now - please try again shortly"

    visitor_limit = max(_VISITOR_LIMIT_MIN, int(bot_limit_per_minute * _VISITOR_LIMIT_FRACTION))
    visitor_item = RateLimitItemPerMinute(visitor_limit)
    if not _strategy.hit(visitor_item, f"bot:{bot_id}:visitor:{visitor_id}"):
        return False, "you're sending messages too quickly - please slow down"

    return True, None
