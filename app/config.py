from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Core
    APP_NAME: str = "Universal Bot"
    ENVIRONMENT: str = "development"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./app.db"

    # Auth
    JWT_SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60

    # Encryption for owner-supplied secrets (Groq keys, custom API auth headers)
    ENCRYPTION_KEY: str = ""

    # LLM
    GROQ_API_KEY: str | None = None
    ALLOW_PLATFORM_GROQ_FALLBACK: bool = False
    DEFAULT_GROQ_MODEL: str = "openai/gpt-oss-120b"

    # CORS - dashboard (authenticated) vs public (widget) are handled separately.
    CORS_DASHBOARD_ORIGINS: str = "http://localhost:3000,http://192.168.0.174:3000"

    # Storage
    CHROMA_PERSIST_DIR: str = "./chroma_data"
    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_SIZE_MB: int = 10

    # Embeddings
    EMBEDDING_MODEL_NAME: str = "all-MiniLM-L6-v2"

    # Conversation
    CONVERSATION_INACTIVITY_MINUTES: int = 30
    MAX_HISTORY_MESSAGES: int = 20

    # Rate limiting fallback (in-memory) - set to a redis:// URL to use redis storage
    RATE_LIMIT_STORAGE_URI: str = "memory://"

    @property
    def cors_dashboard_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_DASHBOARD_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
