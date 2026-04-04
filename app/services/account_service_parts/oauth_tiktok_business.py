"""TikTok Business OAuth URL generation, code exchange and token refresh."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SocialAccount
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import (
    PlatformEnum,
    ProviderResult,
    TikTokBusinessAuthUrlRequest,
    TikTokBusinessAuthUrlResponse,
    TikTokBusinessExchangeCodeRequest,
    TikTokBusinessRefreshTokenRequest,
)
from app.security import encrypt_token

from .shared import (
    _decrypt_optional,
    _ensure_tiktok_business_account,
    _persist_tiktok_tokens,
    _resolve_tiktok_business_credentials,
    _resolve_tiktok_business_redirect_uri,
    _resolve_tiktok_business_scope,
    get_account_or_404,
)


def build_tiktok_business_auth_url(
    db: Session,
    payload: TikTokBusinessAuthUrlRequest,
) -> TikTokBusinessAuthUrlResponse:
    settings = get_settings()
    account = _ensure_tiktok_business_account(db)
    app_id, app_secret = _resolve_tiktok_business_credentials(
        account,
        app_id=payload.app_id,
        app_secret=payload.app_secret,
    )
    redirect_uri = _resolve_tiktok_business_redirect_uri(account, payload.redirect_uri)
    scope = _resolve_tiktok_business_scope(account, payload.scope)
    state = payload.state or uuid4().hex

    account.client_key = app_id
    account.client_secret_encrypted = encrypt_token(app_secret)
    account.oauth_redirect_uri = redirect_uri
    account.oauth_scope = scope
    if payload.business_id is not None:
        account.business_id = payload.business_id
    account.oauth_state = state
    account.updated_at = datetime.now(timezone.utc)
    db.commit()

    auth_url = TikTokBusinessProvider.build_authorize_url(
        authorize_url=settings.tiktok_biz_authorize_url,
        app_id=app_id,
        redirect_uri=redirect_uri,
        scope=scope,
        state=state,
    )
    return TikTokBusinessAuthUrlResponse(auth_url=auth_url, state=state)


async def exchange_tiktok_business_code(
    db: Session,
    payload: TikTokBusinessExchangeCodeRequest,
) -> ProviderResult:
    settings = get_settings()
    account = _ensure_tiktok_business_account(db)
    app_id, app_secret = _resolve_tiktok_business_credentials(
        account,
        app_id=payload.app_id,
        app_secret=payload.app_secret,
    )
    redirect_uri = _resolve_tiktok_business_redirect_uri(account, payload.redirect_uri)

    if payload.state and account.oauth_state and payload.state != account.oauth_state:
        raise HTTPException(status_code=400, detail="State de OAuth TikTok Business no coincide.")

    account.client_key = app_id
    account.client_secret_encrypted = encrypt_token(app_secret)
    account.oauth_redirect_uri = redirect_uri
    if payload.business_id is not None:
        account.business_id = payload.business_id
    oauth_code = (payload.auth_code or payload.code or "").strip()
    if not oauth_code:
        raise HTTPException(status_code=400, detail="Debes enviar auth_code o code de TikTok Business.")

    if settings.simulation_mode:
        fake_data = {
            "access_token": f"biz_sim_{uuid4().hex}",
            "refresh_token": f"biz_simr_{uuid4().hex}",
            "expires_in": 86400,
            "scope": account.oauth_scope or settings.tiktok_biz_scope,
            "token_type": "Bearer",
        }
        _persist_tiktok_tokens(account, fake_data)
        account.oauth_state = None
        account.last_status = "ok"
        account.last_status_detail = "Code TikTok Business canjeado en modo simulacion."
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok_business,
            action="exchange_code",
            message="Code TikTok Business canjeado en modo simulacion.",
            data=fake_data,
        )

    provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
    result = await provider.exchange_code_for_token(
        app_id=app_id,
        app_secret=app_secret,
        auth_code=oauth_code,
        redirect_uri=redirect_uri,
    )

    if result.success:
        _persist_tiktok_tokens(account, result.data)
        account.oauth_state = None

    error_code = None
    if isinstance(result.data, dict):
        error_code = result.data.get("code")

    if not result.success and error_code == 40105:
        hint = (
            " Verifica que redirect_uri sea EXACTAMENTE igual al usado al generar OAuth "
            f"({redirect_uri}) y genera un auth_code nuevo."
        )
        result.message = f"{result.message}{hint}"

    account.last_status = "ok" if result.success else "error"
    account.last_status_detail = result.message
    account.last_tested_at = datetime.now(timezone.utc)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()
    return result


async def refresh_tiktok_business_token(
    db: Session,
    payload: TikTokBusinessRefreshTokenRequest,
) -> ProviderResult:
    settings = get_settings()
    account = get_account_or_404(db, PlatformEnum.tiktok_business)
    app_id, app_secret = _resolve_tiktok_business_credentials(
        account,
        app_id=payload.app_id,
        app_secret=payload.app_secret,
    )

    refresh_token = payload.refresh_token or _decrypt_optional(account.refresh_token_encrypted)
    if not refresh_token:
        raise HTTPException(status_code=400, detail="No hay refresh_token disponible para TikTok Business.")

    account.client_key = app_id
    account.client_secret_encrypted = encrypt_token(app_secret)

    if settings.simulation_mode:
        fake_data = {
            "access_token": f"biz_sim_{uuid4().hex}",
            "refresh_token": f"biz_simr_{uuid4().hex}",
            "expires_in": 86400,
            "scope": account.oauth_scope or settings.tiktok_biz_scope,
            "token_type": "Bearer",
        }
        _persist_tiktok_tokens(account, fake_data)
        account.last_status = "ok"
        account.last_status_detail = "Access token TikTok Business refrescado en modo simulacion."
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok_business,
            action="refresh_token",
            message="Access token TikTok Business refrescado en modo simulacion.",
            data=fake_data,
        )

    provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
    result = await provider.refresh_access_token(
        app_id=app_id,
        app_secret=app_secret,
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


async def auto_refresh_tiktok_business_access_token(
    db: Session,
    account: SocialAccount,
) -> tuple[bool, str | None, str]:
    """Intenta refresh automático usando refresh_token guardado."""
    settings = get_settings()

    refresh_token = _decrypt_optional(account.refresh_token_encrypted)
    if not refresh_token:
        return (
            False,
            None,
            "No hay refresh_token guardado. Debes generar OAuth Business y canjear auth_code nuevamente.",
        )

    try:
        app_id, app_secret = _resolve_tiktok_business_credentials(
            account,
            app_id=None,
            app_secret=None,
        )
    except HTTPException as exc:
        return False, None, str(exc.detail)

    if settings.simulation_mode:
        fake_data = {
            "access_token": f"biz_sim_{uuid4().hex}",
            "refresh_token": f"biz_simr_{uuid4().hex}",
            "expires_in": 86400,
            "scope": account.oauth_scope or settings.tiktok_biz_scope,
            "token_type": "Bearer",
        }
        _persist_tiktok_tokens(account, fake_data)
        account.last_status = "ok"
        account.last_status_detail = "Refresh automatico TikTok Business en simulacion."
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        token = _decrypt_optional(account.token_encrypted)
        return True, token, "Refresh automatico completado en simulacion."

    provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
    result = await provider.refresh_access_token(
        app_id=app_id,
        app_secret=app_secret,
        refresh_token=refresh_token,
    )

    if not result.success:
        account.last_status = "error"
        account.last_status_detail = f"Refresh automatico fallo: {result.message}"
        account.last_tested_at = datetime.now(timezone.utc)
        account.updated_at = datetime.now(timezone.utc)
        db.commit()
        return False, None, f"Refresh automatico fallo: {result.message}"

    _persist_tiktok_tokens(account, result.data)
    account.last_status = "ok"
    account.last_status_detail = "Refresh automatico TikTok Business exitoso."
    account.last_tested_at = datetime.now(timezone.utc)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        return False, None, "Refresh reportado como exitoso, pero no se pudo leer el nuevo access_token."

    return True, token, "Refresh automatico TikTok Business exitoso."

