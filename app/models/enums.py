import enum


class PlanTier(str, enum.Enum):
    free = "free"
    pro = "pro"
    enterprise = "enterprise"


class BotStatus(str, enum.Enum):
    draft = "draft"
    active = "active"
    paused = "paused"
    archived = "archived"


class LLMProviderType(str, enum.Enum):
    groq = "groq"
    custom = "custom"


class ChannelType(str, enum.Enum):
    website = "website"
    # Phase 2 - not yet implemented. Present so the migration path is visible
    # without requiring a schema change when WhatsApp support is added.
    whatsapp = "whatsapp"


class DocumentSourceType(str, enum.Enum):
    file_upload = "file_upload"
    url = "url"
    raw_text = "raw_text"


class DocumentStatus(str, enum.Enum):
    pending = "pending"
    processing = "processing"
    indexed = "indexed"
    failed = "failed"


class ConversationStatus(str, enum.Enum):
    active = "active"
    ended = "ended"
    abandoned = "abandoned"


class MessageRole(str, enum.Enum):
    user = "user"
    assistant = "assistant"
    system = "system"
