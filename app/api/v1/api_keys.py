from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.api_key import ApiKeyCreate, ApiKeyCreateResponse, ApiKeyRead
from app.services.api_key_service import create_api_key, list_api_keys, revoke_api_key

router = APIRouter(prefix="/account/api-keys", tags=["api-keys"])


@router.post("", response_model=ApiKeyCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key_route(
    payload: ApiKeyCreate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    api_key, plaintext = await create_api_key(db, current_user.id, payload.name)
    return ApiKeyCreateResponse(
        id=api_key.id,
        key_prefix=api_key.key_prefix,
        name=api_key.name,
        last_used_at=api_key.last_used_at,
        revoked_at=api_key.revoked_at,
        created_at=api_key.created_at,
        api_key=plaintext,
    )


@router.get("", response_model=list[ApiKeyRead])
async def list_api_keys_route(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await list_api_keys(db, current_user.id)


@router.delete("/{api_key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key_route(
    api_key_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    revoked = await revoke_api_key(db, current_user.id, api_key_id)
    if not revoked:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
