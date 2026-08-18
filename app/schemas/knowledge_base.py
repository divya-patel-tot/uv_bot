from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.enums import DocumentSourceType, DocumentStatus


class KnowledgeBaseTextCreate(BaseModel):
    source_type: DocumentSourceType
    source_name: str = Field(min_length=1, max_length=500)
    url: str | None = None
    raw_text: str | None = None

    @model_validator(mode="after")
    def _validate_payload(self) -> "KnowledgeBaseTextCreate":
        if self.source_type == DocumentSourceType.url and not self.url:
            raise ValueError("url is required when source_type is 'url'")
        if self.source_type == DocumentSourceType.raw_text and not self.raw_text:
            raise ValueError("raw_text is required when source_type is 'raw_text'")
        if self.source_type == DocumentSourceType.file_upload:
            raise ValueError("file_upload documents must be created via the multipart upload endpoint")
        return self


class KnowledgeBaseDocumentRead(BaseModel):
    id: str
    bot_id: str
    source_type: DocumentSourceType
    source_name: str
    status: DocumentStatus
    error_message: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class KnowledgeBaseStatusRead(BaseModel):
    id: str
    status: DocumentStatus
    chunk_count: int
    error_message: str | None

    model_config = {"from_attributes": True}
