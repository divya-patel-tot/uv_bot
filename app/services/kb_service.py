import logging
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.enums import DocumentStatus
from app.models.knowledge_base import KnowledgeBaseDocument
from app.services.chroma_service import delete_document_chunks, upsert_chunks

logger = logging.getLogger(__name__)
settings = get_settings()

# ~500 tokens per chunk with ~50 token overlap, approximated via characters
# (4 chars/token is a reasonable rule of thumb, avoids pulling in a tokenizer
# just for splitting).
_splitter = RecursiveCharacterTextSplitter(chunk_size=2000, chunk_overlap=200)


def _safe_filename(filename: str) -> str:
    """Strips path components and disallowed characters so a user-supplied
    filename can never be used to escape UPLOAD_DIR via path traversal.
    """
    name = Path(filename).name
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", name)
    return name or "upload"


def save_uploaded_file(bot_id: str, document_id: str, filename: str, content: bytes) -> str:
    safe_name = _safe_filename(filename)
    directory = Path(settings.UPLOAD_DIR) / bot_id / document_id
    directory.mkdir(parents=True, exist_ok=True)
    file_path = directory / safe_name
    file_path.write_bytes(content)
    return str(file_path)


def extract_text_from_pdf(file_path: str) -> str:
    reader = PdfReader(file_path)
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


async def extract_text_from_url(url: str) -> str:
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        response = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; BotKB/1.0)"})
        response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()

    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def chunk_text(text: str) -> list[str]:
    return [c for c in _splitter.split_text(text) if c.strip()]


async def _set_status(
    db: AsyncSession, document: KnowledgeBaseDocument, status: DocumentStatus, error_message: str | None = None
) -> None:
    document.status = status
    document.error_message = error_message
    await db.commit()


async def process_document_pending(document_id: str) -> None:
    """Background task: chunk -> embed -> upsert into ChromaDB -> update
    status. Runs in its own DB session since it executes after the request's
    session has already been closed. Never lets an exception escape
    unhandled - a document must always end in `indexed` or `failed`, never
    stuck in `pending`/`processing` forever.
    """
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(KnowledgeBaseDocument).where(KnowledgeBaseDocument.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            logger.warning("KB document %s vanished before processing", document_id)
            return

        try:
            await _set_status(db, document, DocumentStatus.processing)

            text = document.raw_content or ""
            if not text.strip():
                raise ValueError("no extractable text found for this document")

            chunks = chunk_text(text)
            if not chunks:
                raise ValueError("document produced no chunks after splitting")

            chunk_count = upsert_chunks(document.bot_id, document.id, chunks)

            document.chunk_count = chunk_count
            await _set_status(db, document, DocumentStatus.indexed)
        except Exception as exc:  # noqa: BLE001 - must never crash the background task
            logger.exception("KB document %s failed to process", document_id)
            await _set_status(db, document, DocumentStatus.failed, error_message=str(exc)[:2000])


async def delete_document(db: AsyncSession, document: KnowledgeBaseDocument) -> None:
    delete_document_chunks(document.bot_id, document.id)

    if document.file_path:
        path = Path(document.file_path)
        if path.exists():
            path.unlink(missing_ok=True)

    await db.delete(document)
    await db.commit()
