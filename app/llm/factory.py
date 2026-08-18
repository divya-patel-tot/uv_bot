from app.config import get_settings
from app.llm.base import LLMProvider
from app.llm.custom_provider import CustomAPIProvider
from app.llm.groq_provider import GroqProvider
from app.models.bot import Bot
from app.models.enums import LLMProviderType
from app.models.user import User
from app.services.encryption import decrypt_secret

settings = get_settings()


def get_llm_provider(bot: Bot) -> LLMProvider:
    """The one place chat-handling code branches on provider type. Adding a
    third provider later means adding a branch here, not touching Section 7.
    """
    if bot.llm_provider == LLMProviderType.custom:
        return CustomAPIProvider()
    return GroqProvider()


def resolve_llm_config(bot: Bot, owner: User) -> dict:
    """Builds the config dict passed to LLMProvider.generate/stream,
    resolving the Groq key in priority order: bot-level key -> owner-level
    default key -> platform fallback key (only if enabled via settings).
    Decrypts stored secrets at the point of use only.
    """
    if bot.llm_provider == LLMProviderType.custom:
        if not bot.custom_api_config:
            raise ValueError("bot is configured for a custom provider but has no custom_api_config")
        config = dict(bot.custom_api_config)
        if config.get("auth_header_value"):
            config["auth_header_value"] = decrypt_secret(config["auth_header_value"])
        config["temperature"] = bot.temperature
        config["max_tokens"] = bot.max_tokens
        return config

    api_key = None
    if bot.groq_api_key_encrypted:
        api_key = decrypt_secret(bot.groq_api_key_encrypted)
    elif owner.default_groq_api_key_encrypted:
        api_key = decrypt_secret(owner.default_groq_api_key_encrypted)
    elif settings.ALLOW_PLATFORM_GROQ_FALLBACK and settings.GROQ_API_KEY:
        api_key = settings.GROQ_API_KEY

    if not api_key:
        raise ValueError(
            "no Groq API key available for this bot (no bot key, no owner default key, "
            "and platform fallback is disabled)"
        )

    return {
        "api_key": api_key,
        "model": bot.groq_model or settings.DEFAULT_GROQ_MODEL,
        "temperature": bot.temperature,
        "max_tokens": bot.max_tokens,
    }
