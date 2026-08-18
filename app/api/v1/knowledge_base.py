from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models.enums import DocumentSourceType, DocumentStatus
from app.models.knowledge_base import KnowledgeBaseDocument
from app.models.user import User
from app.schemas.knowledge_base import (
    KnowledgeBaseDocumentRead,
    KnowledgeBaseStatusRead,
    KnowledgeBaseTextCreate,
)
from app.services.bot_service import get_owned_bot
from app.services.kb_service import (
    delete_document,
    extract_text_from_pdf,
    extract_text_from_url,
    process_document_pending,
    save_uploaded_file,
)

router = APIRouter(prefix="/bots/{bot_id}/knowledge-base", tags=["knowledge-base"])
settings = get_settings()

ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".txt", ".md"}
MAX_UPLOAD_BYTES = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024


async def _get_owned_document(
    db: AsyncSession, bot_id: str, document_id: str, owner_id: str
) -> KnowledgeBaseDocument:
    await get_owned_bot(db, bot_id, owner_id)  # tenant-scoping check
    result = await db.execute(
        select(KnowledgeBaseDocument).where(
            KnowledgeBaseDocument.id == document_id, KnowledgeBaseDocument.bot_id == bot_id
        )
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Knowledge base document not found")
    return document


@router.post("", response_model=KnowledgeBaseDocumentRead, status_code=status.HTTP_201_CREATED)
async def create_text_or_url_document(
    bot_id: str,
    payload: KnowledgeBaseTextCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await get_owned_bot(db, bot_id, current_user.id)

    raw_content = payload.raw_text
    document = KnowledgeBaseDocument(
        bot_id=bot.id,
        source_type=payload.source_type,
        source_name=payload.source_name,
        status=DocumentStatus.pending,
    )

    if payload.source_type == DocumentSourceType.url:
        try:
            raw_content = await extract_text_from_url(payload.url)
        except Exception as exc:  # noqa: BLE001 - never crash the request on a bad URL
            document.status = DocumentStatus.failed
            document.error_message = f"failed to fetch/parse URL: {exc}"[:2000]
            db.add(document)
            await db.commit()
            await db.refresh(document)
            return document

    document.raw_content = raw_content
    db.add(document)
    await db.commit()
    await db.refresh(document)

    background_tasks.add_task(process_document_pending, document.id)
    return document


@router.post("/upload", response_model=KnowledgeBaseDocumentRead, status_code=status.HTTP_201_CREATED)
async def upload_document(
    bot_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await get_owned_bot(db, bot_id, current_user.id)

    filename = file.filename or "upload"
    extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"unsupported file type '{extension}' - allowed: {sorted(ALLOWED_UPLOAD_EXTENSIONS)}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"file exceeds max size of {settings.MAX_UPLOAD_SIZE_MB}MB"
        )

    document = KnowledgeBaseDocument(
        bot_id=bot.id,
        source_type=DocumentSourceType.file_upload,
        source_name=title or filename,
        status=DocumentStatus.pending,
    )
    db.add(document)
    await db.flush()  # assign document.id for the storage path

    file_path = save_uploaded_file(bot.id, document.id, filename, content)
    document.file_path = file_path

    try:
        if extension == ".pdf":
            document.raw_content = extract_text_from_pdf(file_path)
        else:
            document.raw_content = content.decode("utf-8", errors="ignore")
    except Exception as exc:  # noqa: BLE001
        document.status = DocumentStatus.failed
        document.error_message = f"failed to extract text: {exc}"[:2000]
        await db.commit()
        await db.refresh(document)
        return document

    await db.commit()
    await db.refresh(document)

    background_tasks.add_task(process_document_pending, document.id)
    return document


@router.get("", response_model=list[KnowledgeBaseDocumentRead])
async def list_documents(
    bot_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await get_owned_bot(db, bot_id, current_user.id)
    result = await db.execute(
        select(KnowledgeBaseDocument)
        .where(KnowledgeBaseDocument.bot_id == bot_id)
        .order_by(KnowledgeBaseDocument.created_at.desc())
    )
    return list(result.scalars().all())


@router.get("/{document_id}/status", response_model=KnowledgeBaseStatusRead)
async def get_document_status(
    bot_id: str, document_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    """Poll-friendly endpoint - ingestion runs as a background task, so the
    frontend polls this after upload/URL/text creation until the document
    reaches `indexed` or `failed`.
    """
    return await _get_owned_document(db, bot_id, document_id, current_user.id)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document_route(
    bot_id: str, document_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    document = await _get_owned_document(db, bot_id, document_id, current_user.id)
    await delete_document(db, document)
