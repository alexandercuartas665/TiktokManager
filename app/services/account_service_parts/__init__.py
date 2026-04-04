"""Public API for account service operations (modularized implementation)."""

from .actions import run_action
from .crud import list_accounts, to_account_response, upsert_account
from .oauth_tiktok import build_tiktok_auth_url, exchange_tiktok_code, refresh_tiktok_token
from .oauth_tiktok_business import (
    auto_refresh_tiktok_business_access_token,
    build_tiktok_business_auth_url,
    exchange_tiktok_business_code,
    refresh_tiktok_business_token,
)
from .shared import get_account_by_platform, get_account_or_404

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

