from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.security import decode_access_token
from app.services.api_key_service import KEY_PREFIX, resolve_api_key
from app.services.auth_service import get_user_by_id

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Accepts either a JWT access token (dashboard/session use) or an
    `sk_live_...` API key (programmatic use) on the same Bearer header, so
    every authenticated route works for both without parallel route sets.
    """
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing credentials")

    token = credentials.credentials

    if token.startswith(KEY_PREFIX):
        api_key = await resolve_api_key(db, token)
        if api_key is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or revoked API key")
        user = await get_user_by_id(db, api_key.owner_id)
    else:
        payload = decode_access_token(token)
        if payload is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
        user = await get_user_by_id(db, payload["sub"])

    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or inactive")

    return user
