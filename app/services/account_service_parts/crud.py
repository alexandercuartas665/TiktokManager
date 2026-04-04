"""CRUD operations for social account records."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SocialAccount
from app.schemas import AccountResponse, AccountUpsertRequest, PlatformEnum
from app.security import encrypt_token, mask_token

from .shared import (
    _decrypt_optional,
    _resolve_default_name,
    get_account_by_platform,
)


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

