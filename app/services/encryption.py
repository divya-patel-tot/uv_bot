"""Symmetric encryption for owner-supplied secrets (Groq keys, custom API
auth header values) stored at rest.

Uses Fernet with a key from settings.ENCRYPTION_KEY. Rotating that key
invalidates every previously-encrypted secret - a known, documented
limitation rather than something this MVP over-engineers a rotation scheme
for. If ENCRYPTION_KEY isn't set, a process-local key is generated so local
dev doesn't crash, but this is NOT safe for production - anything encrypted
will be unreadable after a restart.
"""

from functools import lru_cache

from cryptography.fernet import Fernet

from app.config import get_settings


@lru_cache
def _get_fernet() -> Fernet:
    settings = get_settings()
    key = settings.ENCRYPTION_KEY
    if not key:
        key = Fernet.generate_key().decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str:
    return _get_fernet().decrypt(ciphertext.encode()).decode()
