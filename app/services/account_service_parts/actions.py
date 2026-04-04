"""Execution of provider actions against configured social accounts."""

import hashlib
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.providers.factory import ProviderFactory
from app.schemas import ActionRequest, PlatformEnum, ProviderResult

from .oauth_tiktok_business import auto_refresh_tiktok_business_access_token
from .shared import _decrypt_optional, get_account_or_404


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
                            message=f"Token TikTok Business validado tras refresh automatico. {refresh_msg}",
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
                                f"Token no valido despues del refresh automatico. "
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
                        message=f"Token no valido y no se pudo refrescar automaticamente: {refresh_msg}",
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

