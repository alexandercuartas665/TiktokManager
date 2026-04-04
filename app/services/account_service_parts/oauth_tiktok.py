"""TikTok OAuth URL generation, code exchange and token refresh."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.providers.tiktok import TikTokProvider
from app.schemas import (
    PlatformEnum,
    ProviderResult,
    TikTokAuthUrlRequest,
    TikTokAuthUrlResponse,
    TikTokExchangeCodeRequest,
    TikTokRefreshTokenRequest,
)
from app.security import encrypt_token

from .shared import (
    _decrypt_optional,
    _ensure_tiktok_account,
    _generate_pkce_pair,
    _persist_tiktok_tokens,
    _resolve_tiktok_client_credentials,
    _resolve_tiktok_code_verifier,
    _resolve_tiktok_redirect_uri,
    get_account_or_404,
)


def build_tiktok_auth_url(db: Session, payload: TikTokAuthUrlRequest) -> TikTokAuthUrlResponse:
    account = _ensure_tiktok_account(db)
    client_key, client_secret = _resolve_tiktok_client_credentials(
        account,
        client_key=payload.client_key,
        client_secret=payload.client_secret,
    )

    account.client_key = client_key
    account.client_secret_encrypted = encrypt_token(client_secret)
    redirect_uri = _resolve_tiktok_redirect_uri(account, payload.redirect_uri)
    account.oauth_redirect_uri = redirect_uri
    account.updated_at = datetime.now(timezone.utc)
    db.commit()

    state = payload.state or uuid4().hex
    code_verifier, code_challenge = _generate_pkce_pair()
    account.oauth_state = state
    account.oauth_code_verifier_encrypted = encrypt_token(code_verifier)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()

    url = TikTokProvider.build_authorize_url(
        client_key=client_key,
        redirect_uri=redirect_uri,
        scope=payload.scope,
        state=state,
        code_challenge=code_challenge,
    )
    return TikTokAuthUrlResponse(auth_url=url, state=state)


async def exchange_tiktok_code(db: Session, payload: TikTokExchangeCodeRequest) -> ProviderResult:
    settings = get_settings()
    account = _ensure_tiktok_account(db)
    client_key, client_secret = _resolve_tiktok_client_credentials(
        account,
        client_key=payload.client_key,
        client_secret=payload.client_secret,
    )

    account.client_key = client_key
    account.client_secret_encrypted = encrypt_token(client_secret)
    redirect_uri = _resolve_tiktok_redirect_uri(account, payload.redirect_uri)
    account.oauth_redirect_uri = redirect_uri
    code_verifier = _resolve_tiktok_code_verifier(
        account,
        state=payload.state,
        incoming_code_verifier=payload.code_verifier,
    )

    if settings.simulation_mode:
        fake_data = {
            "access_token": f"sim_{uuid4().hex}",
            "refresh_token": f"simr_{uuid4().hex}",
            "expires_in": 86400,
            "open_id": f"sim_open_{uuid4().hex[:8]}",
            "scope": "user.info.basic",
            "token_type": "Bearer",
        }
        _persist_tiktok_tokens(account, fake_data)
        account.oauth_state = None
        account.oauth_code_verifier_encrypted = None
        account.last_status = "ok"
        account.last_status_detail = "Code TikTok canjeado en modo simulacion."
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok,
            action="exchange_code",
            message="Code TikTok canjeado en modo simulacion.",
            data=fake_data,
        )

    provider = TikTokProvider(PlatformEnum.tiktok)
    result = await provider.exchange_code_for_token(
        client_key=client_key,
        client_secret=client_secret,
        code=payload.code,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )

    if result.success:
        _persist_tiktok_tokens(account, result.data)
        account.oauth_state = None
        if isinstance(result.data, dict):
            open_id = result.data.get("open_id")
            if isinstance(open_id, str) and open_id.strip():
                account.test_comment_target = open_id.strip()
        account.oauth_code_verifier_encrypted = None

    account.last_status = "ok" if result.success else "error"
    account.last_status_detail = result.message
    account.last_tested_at = datetime.now(timezone.utc)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()
    return result


async def refresh_tiktok_token(db: Session, payload: TikTokRefreshTokenRequest) -> ProviderResult:
    settings = get_settings()
    account = get_account_or_404(db, PlatformEnum.tiktok)
    client_key, client_secret = _resolve_tiktok_client_credentials(
        account,
        client_key=payload.client_key,
        client_secret=payload.client_secret,
    )

    refresh_token = payload.refresh_token or _decrypt_optional(account.refresh_token_encrypted)
    if not refresh_token:
        raise HTTPException(status_code=400, detail="No hay refresh_token disponible para TikTok.")

    account.client_key = client_key
    account.client_secret_encrypted = encrypt_token(client_secret)

    if settings.simulation_mode:
        fake_data = {
            "access_token": f"sim_{uuid4().hex}",
            "refresh_token": f"simr_{uuid4().hex}",
            "expires_in": 86400,
            "scope": "user.info.basic",
            "token_type": "Bearer",
        }
        _persist_tiktok_tokens(account, fake_data)
        account.last_status = "ok"
        account.last_status_detail = "Access token TikTok refrescado en modo simulacion."
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok,
            action="refresh_token",
            message="Access token TikTok refrescado en modo simulacion.",
            data=fake_data,
        )

    provider = TikTokProvider(PlatformEnum.tiktok)
    result = await provider.refresh_access_token(
        client_key=client_key,
        client_secret=client_secret,
        refresh_token=refresh_token,
    )

    if result.success:
        _persist_tiktok_tokens(account, result.data)

    account.last_status = "ok" if result.success else "error"
    account.last_status_detail = result.message
    account.last_tested_at = datetime.now(timezone.utc)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()
    return result

