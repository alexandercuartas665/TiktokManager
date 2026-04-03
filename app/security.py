import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


def _build_key(secret: str) -> bytes:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _get_fernet() -> Fernet:
    settings = get_settings()
    key = _build_key(settings.token_encryption_secret)
    return Fernet(key)


def encrypt_token(token: str) -> str:
    return _get_fernet().encrypt(token.encode("utf-8")).decode("utf-8")


def decrypt_token(token_encrypted: str) -> str:
    try:
        return _get_fernet().decrypt(token_encrypted.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("No se pudo descifrar el token con la llave actual.") from exc


def mask_token(raw_token: str) -> str:
    if not raw_token:
        return ""
    if len(raw_token) <= 8:
        return "*" * len(raw_token)
    return f"{raw_token[:4]}{'*' * (len(raw_token) - 8)}{raw_token[-4:]}"

