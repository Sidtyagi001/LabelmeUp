"""Fernet encryption helpers for storage secrets at rest.

FERNET_KEY comes from .env (see .env.example).  Only the ciphertext is stored in
SQLite; decrypted secrets never leave the backend process.
"""
from cryptography.fernet import Fernet, InvalidToken

from .config import settings


class SecretDecryptError(Exception):
    pass


def _fernet():
    return Fernet(settings.fernet_key.encode("utf-8"))


def encrypt_secret(value: str) -> str:
    if value is None:
        value = ""
    return _fernet().encrypt(str(value).encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt((token or "").encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise SecretDecryptError("Stored storage secret cannot be decrypted") from exc
