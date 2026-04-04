"""Shared helpers for account persistence and OAuth credential resolution."""

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SocialAccount
from app.schemas import PlatformEnum
from app.security import decrypt_token, encrypt_token


def _resolve_default_name(platform: PlatformEnum) -> str:
    if platform == PlatformEnum.tiktok_business:
        return "Cuenta TikTok Business"
    return f"Cuenta {platform.value.capitalize()}"


def _decrypt_optional(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return decrypt_token(value)
    except ValueError:
        return None


def get_account_by_platform(db: Session, platform: PlatformEnum) -> SocialAccount | None:
    return db.execute(select(SocialAccount).where(SocialAccount.platform == platform.value)).scalar_one_or_none()


def get_account_or_404(db: Session, platform: PlatformEnum) -> SocialAccount:
    account = get_account_by_platform(db, platform)
    if not account:
        raise HTTPException(status_code=404, detail=f"No existe una cuenta configurada para {platform.value}.")
    return account


def _ensure_tiktok_account(db: Session) -> SocialAccount:
    account = get_account_by_platform(db, PlatformEnum.tiktok)
    if not account:
        account = SocialAccount(
            platform=PlatformEnum.tiktok.value,
            name="Cuenta Tiktok",
            token_encrypted=encrypt_token(f"bootstrap-{uuid4().hex}"),
            enabled=True,
            last_status="never",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
    return account


def _ensure_tiktok_business_account(db: Session) -> SocialAccount:
    account = get_account_by_platform(db, PlatformEnum.tiktok_business)
    if not account:
        account = SocialAccount(
            platform=PlatformEnum.tiktok_business.value,
            name="Cuenta TikTok Business",
            token_encrypted=encrypt_token(f"bootstrap-{uuid4().hex}"),
            enabled=True,
            last_status="never",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
    return account


def _resolve_tiktok_client_credentials(
    account: SocialAccount,
    *,
    client_key: str | None,
    client_secret: str | None,
) -> tuple[str, str]:
    final_client_key = client_key or account.client_key
    secret_from_db = _decrypt_optional(account.client_secret_encrypted)
    final_client_secret = client_secret or secret_from_db
    if not final_client_key or not final_client_secret:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar client_key y client_secret de TikTok para continuar.",
        )
    return final_client_key, final_client_secret


def _resolve_tiktok_redirect_uri(account: SocialAccount, redirect_uri: str | None) -> str:
    final_redirect_uri = redirect_uri or account.oauth_redirect_uri
    if not final_redirect_uri:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar redirect_uri de TikTok para continuar.",
        )
    return final_redirect_uri


def _resolve_tiktok_business_credentials(
    account: SocialAccount,
    *,
    app_id: str | None,
    app_secret: str | None,
) -> tuple[str, str]:
    settings = get_settings()
    final_app_id = app_id or account.client_key or settings.tiktok_biz_app_id
    secret_from_db = _decrypt_optional(account.client_secret_encrypted)
    final_app_secret = app_secret or secret_from_db or settings.tiktok_biz_app_secret
    if not final_app_id or not final_app_secret:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar app_id y app_secret de TikTok Business para continuar.",
        )
    return final_app_id, final_app_secret


def _resolve_tiktok_business_redirect_uri(account: SocialAccount, redirect_uri: str | None) -> str:
    settings = get_settings()
    final_redirect_uri = (redirect_uri or account.oauth_redirect_uri or settings.tiktok_biz_redirect_uri or "").strip()
    if not final_redirect_uri:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar redirect_uri de TikTok Business para continuar.",
        )
    parsed = urlparse(final_redirect_uri)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=400,
            detail="redirect_uri de TikTok Business no es valido. Usa una URL absoluta (https://...).",
        )
    return final_redirect_uri


def _resolve_tiktok_business_scope(account: SocialAccount, scope: str | None) -> str:
    settings = get_settings()
    final_scope = scope or account.oauth_scope or settings.tiktok_biz_scope
    if not final_scope:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar scope de TikTok Business para continuar.",
        )
    return final_scope


def _generate_pkce_pair() -> tuple[str, str]:
    # RFC 7636: code_verifier length between 43 and 128 characters.
    code_verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")
    return code_verifier, code_challenge


def _resolve_tiktok_code_verifier(
    account: SocialAccount,
    *,
    state: str | None,
    incoming_code_verifier: str | None,
) -> str:
    if incoming_code_verifier:
        return incoming_code_verifier

    stored_state = account.oauth_state
    if state and stored_state and state != stored_state:
        raise HTTPException(status_code=400, detail="State de OAuth TikTok no coincide.")

    verifier = _decrypt_optional(account.oauth_code_verifier_encrypted)
    if not verifier:
        raise HTTPException(
            status_code=400,
            detail="No se encontro code_verifier para TikTok. Genera una nueva URL OAuth.",
        )
    return verifier


def _persist_tiktok_tokens(account: SocialAccount, token_data: dict[str, object]) -> None:
    access_token = token_data.get("access_token")
    if isinstance(access_token, str) and access_token:
        account.token_encrypted = encrypt_token(access_token)

    refresh_token = token_data.get("refresh_token")
    if isinstance(refresh_token, str) and refresh_token:
        account.refresh_token_encrypted = encrypt_token(refresh_token)

    expires_in = token_data.get("expires_in")
    if isinstance(expires_in, (int, float)):
        account.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))

