import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.api_key import ApiKey
from app.models.common import utcnow

KEY_PREFIX = "sk_live_"


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Returns (plaintext_key, key_hash, key_prefix)."""
    raw_key = f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"
    return raw_key, _hash_key(raw_key), raw_key[:12]


async def create_api_key(db: AsyncSession, owner_id: str, name: str) -> tuple[ApiKey, str]:
    plaintext, key_hash, key_prefix = generate_api_key()
    api_key = ApiKey(owner_id=owner_id, key_hash=key_hash, key_prefix=key_prefix, name=name)
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)
    return api_key, plaintext


async def resolve_api_key(db: AsyncSession, raw_key: str) -> ApiKey | None:
    key_hash = _hash_key(raw_key)
    result = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        return None
    api_key.last_used_at = utcnow()
    await db.commit()
    return api_key


async def revoke_api_key(db: AsyncSession, owner_id: str, api_key_id: str) -> bool:
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == api_key_id, ApiKey.owner_id == owner_id)
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        return False
    api_key.revoked_at = utcnow()
    await db.commit()
    return True


async def list_api_keys(db: AsyncSession, owner_id: str) -> list[ApiKey]:
    result = await db.execute(
        select(ApiKey).where(ApiKey.owner_id == owner_id).order_by(ApiKey.created_at.desc())
    )
    return list(result.scalars().all())
