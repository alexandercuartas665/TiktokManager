"""Facade for account services.

This module keeps the public import surface stable while delegating the
implementation to focused modules under `account_service_parts`.
"""

from app.services.account_service_parts import (
    auto_refresh_tiktok_business_access_token,
    build_tiktok_auth_url,
    build_tiktok_business_auth_url,
    exchange_tiktok_business_code,
    exchange_tiktok_code,
    get_account_by_platform,
    get_account_or_404,
    list_accounts,
    refresh_tiktok_business_token,
    refresh_tiktok_token,
    run_action,
    to_account_response,
    upsert_account,
)

__all__ = [
    "auto_refresh_tiktok_business_access_token",
    "build_tiktok_auth_url",
    "build_tiktok_business_auth_url",
    "exchange_tiktok_business_code",
    "exchange_tiktok_code",
    "get_account_by_platform",
    "get_account_or_404",
    "list_accounts",
    "refresh_tiktok_business_token",
    "refresh_tiktok_token",
    "run_action",
    "to_account_response",
    "upsert_account",
]

