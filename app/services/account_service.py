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
from app.providers.factory import ProviderFactory
from app.providers.tiktok import TikTokProvider
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import (
    AccountResponse,
    AccountUpsertRequest,
    ActionRequest,
    PlatformEnum,
    ProviderResult,
    TikTokBusinessAuthUrlRequest,
    TikTokBusinessAuthUrlResponse,
    TikTokBusinessExchangeCodeRequest,
    TikTokBusinessRefreshTokenRequest,
    TikTokAuthUrlRequest,
    TikTokAuthUrlResponse,
    TikTokExchangeCodeRequest,
    TikTokRefreshTokenRequest,
)
from app.security import decrypt_token, encrypt_token, mask_token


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


def to_account_response(account: SocialAccount) -> AccountResponse:
    raw_token = _decrypt_optional(account.token_encrypted)
    token_masked = mask_token(raw_token or "") if raw_token else "token-no-legible"
    refresh_raw = _decrypt_optional(account.refresh_token_encrypted)

    return AccountResponse(
        id=account.id,
        platform=PlatformEnum(account.platform),
        name=account.name,
        token_masked=token_masked,
        refresh_token_masked=mask_token(refresh_raw) if refresh_raw else None,
        client_key=account.client_key,
        has_client_secret=bool(account.client_secret_encrypted),
        business_id=account.business_id,
        oauth_scope=account.oauth_scope,
        oauth_redirect_uri=account.oauth_redirect_uri,
        token_expires_at=account.token_expires_at,
        test_comment_target=account.test_comment_target,
        test_dm_target=account.test_dm_target,
        enabled=account.enabled,
        last_status=account.last_status,
        last_status_detail=account.last_status_detail,
        last_tested_at=account.last_tested_at,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


def list_accounts(db: Session) -> list[AccountResponse]:
    rows = db.execute(select(SocialAccount).order_by(SocialAccount.platform.asc())).scalars().all()
    return [to_account_response(row) for row in rows]


def get_account_by_platform(db: Session, platform: PlatformEnum) -> SocialAccount | None:
    return db.execute(select(SocialAccount).where(SocialAccount.platform == platform.value)).scalar_one_or_none()


def get_account_or_404(db: Session, platform: PlatformEnum) -> SocialAccount:
    account = get_account_by_platform(db, platform)
    if not account:
        raise HTTPException(status_code=404, detail=f"No existe una cuenta configurada para {platform.value}.")
    return account


def _can_create_account_without_token(platform: PlatformEnum, payload: AccountUpsertRequest) -> bool:
    if platform == PlatformEnum.tiktok:
        return bool(payload.client_key and payload.client_secret)
    if platform == PlatformEnum.tiktok_business:
        return bool(payload.client_key and payload.client_secret and payload.business_id)
    return False


def upsert_account(db: Session, platform: PlatformEnum, payload: AccountUpsertRequest) -> AccountResponse:
    account = get_account_by_platform(db, platform)
    incoming_name = payload.name or _resolve_default_name(platform)

    if not account and not payload.token and not _can_create_account_without_token(platform, payload):
        raise HTTPException(status_code=400, detail="Debes enviar token al crear una cuenta nueva.")

    if account:
        account.name = incoming_name
        account.test_comment_target = payload.test_comment_target
        account.test_dm_target = payload.test_dm_target
        account.enabled = payload.enabled
        if payload.token:
            account.token_encrypted = encrypt_token(payload.token)
        if payload.refresh_token:
            account.refresh_token_encrypted = encrypt_token(payload.refresh_token)
        if payload.client_key is not None:
            account.client_key = payload.client_key
        if payload.client_secret:
            account.client_secret_encrypted = encrypt_token(payload.client_secret)
        if payload.business_id is not None:
            account.business_id = payload.business_id
        if payload.oauth_scope is not None:
            account.oauth_scope = payload.oauth_scope
        if payload.oauth_redirect_uri is not None:
            account.oauth_redirect_uri = payload.oauth_redirect_uri
        account.updated_at = datetime.now(timezone.utc)
    else:
        account = SocialAccount(
            platform=platform.value,
            name=incoming_name,
            token_encrypted=encrypt_token(payload.token or f"bootstrap-{uuid4().hex}"),
            refresh_token_encrypted=encrypt_token(payload.refresh_token) if payload.refresh_token else None,
            client_key=payload.client_key,
            client_secret_encrypted=encrypt_token(payload.client_secret) if payload.client_secret else None,
            business_id=payload.business_id,
            oauth_scope=payload.oauth_scope,
            oauth_redirect_uri=payload.oauth_redirect_uri,
            token_expires_at=None,
            test_comment_target=payload.test_comment_target,
            test_dm_target=payload.test_dm_target,
            enabled=payload.enabled,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(account)

    db.commit()
    db.refresh(account)
    return to_account_response(account)


async def run_action(db: Session, platform: PlatformEnum, action: str, payload: ActionRequest) -> ProviderResult:
    account = get_account_or_404(db, platform)
    if not account.enabled:
        raise HTTPException(status_code=400, detail=f"La cuenta {platform.value} esta deshabilitada.")

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        raise HTTPException(status_code=400, detail=f"No hay access token disponible para {platform.value}.")
    token_fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]

    settings = get_settings()
    provider = ProviderFactory.get_provider(platform, simulation_mode=settings.simulation_mode)
    target_id = payload.target_id
    if not target_id:
        target_id = account.test_comment_target if "comment" in action else account.test_dm_target

    if action == "validate_token":
        if platform == PlatformEnum.tiktok_business and hasattr(provider, "list_videos"):
            business_id = (account.business_id or "").strip()
            if not business_id:
                raise HTTPException(status_code=400, detail="Falta business_id en la cuenta TikTok Business.")

            probe_result = await provider.list_videos(
                token,
                business_id=business_id,
                cursor=0,
                max_count=1,
            )
            error_code = probe_result.data.get("code") if isinstance(probe_result.data, dict) else None
            if not probe_result.success and str(error_code) == "40105":
                refreshed, refreshed_token, refresh_msg = await auto_refresh_tiktok_business_access_token(db, account)
                if refreshed and refreshed_token:
                    retry_result = await provider.list_videos(
                        refreshed_token,
                        business_id=business_id,
                        cursor=0,
                        max_count=1,
                    )
                    if retry_result.success:
                        probe_result = ProviderResult(
                            success=True,
                            platform=platform,
                            action="validate_token",
                            message=f"Token TikTok Business validado tras refresh automático. {refresh_msg}",
                            capabilities=retry_result.capabilities,
                            data={
                                "business_id": business_id,
                                "refreshed_automatically": True,
                                "refresh_message": refresh_msg,
                                **(retry_result.data if isinstance(retry_result.data, dict) else {}),
                            },
                            items=retry_result.items if isinstance(retry_result.items, list) else [],
                        )
                    else:
                        probe_result = ProviderResult(
                            success=False,
                            platform=platform,
                            action="validate_token",
                            message=(
                                f"Token no valido después del refresh automático. "
                                f"refresh={refresh_msg} | retry={retry_result.message}"
                            ),
                            capabilities=retry_result.capabilities,
                            data={
                                "business_id": business_id,
                                "refreshed_automatically": True,
                                "refresh_message": refresh_msg,
                                **(retry_result.data if isinstance(retry_result.data, dict) else {}),
                            },
                            items=retry_result.items if isinstance(retry_result.items, list) else [],
                        )
                else:
                    probe_result = ProviderResult(
                        success=False,
                        platform=platform,
                        action="validate_token",
                        message=f"Token no valido y no se pudo refrescar automáticamente: {refresh_msg}",
                        capabilities=probe_result.capabilities,
                        data={
                            "business_id": business_id,
                            "refreshed_automatically": False,
                            "refresh_message": refresh_msg,
                            **(probe_result.data if isinstance(probe_result.data, dict) else {}),
                        },
                        items=probe_result.items if isinstance(probe_result.items, list) else [],
                    )
            result = ProviderResult(
                success=probe_result.success,
                platform=platform,
                action="validate_token",
                message=(
                    probe_result.message
                    if probe_result.success
                    else f"Token TikTok Business no valido: {probe_result.message}"
                ),
                capabilities={
                    "read_comments": True,
                    "write_comment": True,
                    "read_messages": False,
                    "write_dm": False,
                },
                data={
                    "business_id": business_id,
                    "token_fingerprint": token_fingerprint,
                    "token_expires_at": account.token_expires_at.isoformat() if account.token_expires_at else None,
                    **(probe_result.data if isinstance(probe_result.data, dict) else {}),
                },
                items=probe_result.items if isinstance(probe_result.items, list) else [],
            )
            if (
                not result.success
                and str(error_code) == "40001"
                and account.test_comment_target
                and account.test_comment_target != business_id
            ):
                result.message = (
                    f"{result.message} | Sugerencia: prueba business_id={account.test_comment_target} "
                    "(open_id obtenido en el OAuth)."
                )
                if isinstance(result.data, dict):
                    result.data["suggested_business_id"] = account.test_comment_target
        else:
            result = await provider.validate_token(token)
    elif action == "read_comments":
        result = await provider.read_comments(token, target_id=target_id, dry_run=payload.dry_run)
    elif action == "write_comment":
        msg = payload.message or settings.default_comment_reply
        result = await provider.write_comment(token, target_id=target_id, message=msg, dry_run=payload.dry_run)
    elif action == "read_messages":
        result = await provider.read_messages(token, target_id=target_id, dry_run=payload.dry_run)
    elif action == "write_dm":
        msg = payload.message or settings.default_test_message
        result = await provider.write_direct_message(token, target_id=target_id, message=msg, dry_run=payload.dry_run)
    else:
        raise HTTPException(status_code=400, detail=f"Accion no soportada: {action}")

    account.last_status = "ok" if result.success else "error"
    account.last_status_detail = result.message
    account.last_tested_at = datetime.now(timezone.utc)
    account.updated_at = datetime.now(timezone.utc)
    db.commit()

    return result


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
            detail="No se encontró code_verifier para TikTok. Genera una nueva URL OAuth.",
        )
    return verifier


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
    """Intenta refresh automático usando refresh_token guardado.

    Devuelve (success, new_access_token, message).
    """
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
