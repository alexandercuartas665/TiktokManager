"""TikTok Business reply flow for inbox comments."""

import asyncio
import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import InboxItem
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import PlatformEnum, ProviderResult, TikTokBusinessReplyRequest
from app.services.account_service import auto_refresh_tiktok_business_access_token, get_account_or_404
from app.services.crm_service import persist_outbound_message

from .common import (
    _decrypt_optional,
    _is_tiktok_business_token_error,
    _log_reply_error,
    _parse_raw_payload,
    _resolve_tiktok_business_id,
)


async def reply_tiktok_business_inbox_comment(
    db: Session,
    *,
    item_id: int,
    payload: TikTokBusinessReplyRequest,
) -> ProviderResult:
    trace: list[str] = []
    trace.append(f"Inicio reply TikTok Business para item_id={item_id}.")
    item = db.get(InboxItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"No existe inbox_item={item_id}.")
    if item.platform != PlatformEnum.tiktok_business.value:
        raise HTTPException(status_code=400, detail="El item no pertenece a TikTok Business.")
    trace.append("Item de inbox encontrado y validado para TikTok Business.")

    account = get_account_or_404(db, PlatformEnum.tiktok_business)
    trace.append("Cuenta TikTok Business encontrada.")
    token = _decrypt_optional(account.token_encrypted)
    if not token:
        raise HTTPException(status_code=400, detail="No hay access token disponible para tiktok-business.")
    trace.append("Access token disponible.")

    business_id = _resolve_tiktok_business_id(account, payload.business_id)
    trace.append(f"business_id={business_id}.")
    raw_payload = _parse_raw_payload(item.raw_payload)
    video_data = raw_payload.get("video")
    video_id = payload.video_id or item.thread_id
    if not video_id and isinstance(video_data, dict):
        video_id = str(video_data.get("id") or "").strip() or None

    comment_id = payload.comment_id or item.external_id
    if comment_id and comment_id.startswith("tiktok-biz-video-summary-"):
        comment_id = None

    if not video_id:
        raise HTTPException(status_code=400, detail="No se pudo resolver video_id para responder el comentario.")
    if not comment_id:
        raise HTTPException(status_code=400, detail="No se pudo resolver comment_id para responder el comentario.")
    trace.append(f"video_id={video_id}.")
    trace.append(f"comment_id={comment_id}.")
    trace.append("Llamada preparada para endpoint de reply en TikTok Business.")

    settings = get_settings()
    if settings.simulation_mode:
        now = datetime.now(timezone.utc)
        simulated_reply_id = f"sim-reply-{uuid4().hex[:12]}"
        raw_payload["last_reply"] = {
            "at": now.isoformat(),
            "text": payload.message,
            "video_id": video_id,
            "comment_id": comment_id,
            "result": {"simulated": True, "comment_id": simulated_reply_id},
        }
        persist_outbound_message(
            db,
            inbox_item_id=item.id,
            platform=item.platform,
            item_type=item.item_type,
            thread_id=item.thread_id,
            author_id=item.author_id,
            author_name=item.author_name,
            text=payload.message.strip(),
            delivery_status="confirmed",
            external_id=simulated_reply_id,
            provider_code="SIMULATED",
            provider_request_id=f"sim-{uuid4().hex[:12]}",
            raw_payload={"simulated": True},
        )
        item.raw_payload = json.dumps(raw_payload, ensure_ascii=False)
        item.updated_at = now
        db.commit()
        trace.append("Modo simulacion activo: reply simulado persistido en raw_payload.")
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok_business,
            action="write_comment",
            message="Respuesta simulada enviada a comentario TikTok Business.",
            data={
                "simulated": True,
                "item_id": item_id,
                "video_id": video_id,
                "comment_id": comment_id,
                "business_id": business_id,
                "verification": {"attempted": True, "confirmed": True, "simulated": True},
                "trace": trace,
            },
        )

    provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
    trace.append("Invocando provider.reply_comment(...) ...")
    result = await provider.reply_comment(
        token,
        business_id=business_id,
        video_id=video_id,
        comment_id=comment_id,
        text=payload.message,
    )
    if not result.success and _is_tiktok_business_token_error(result):
        trace.append("Reply devolvio 40105. Intentando refresh automatico del access token...")
        refreshed, refreshed_token, refresh_message = await auto_refresh_tiktok_business_access_token(db, account)
        trace.append(refresh_message)
        if refreshed and refreshed_token:
            token = refreshed_token
            result = await provider.reply_comment(
                token,
                business_id=business_id,
                video_id=video_id,
                comment_id=comment_id,
                text=payload.message,
            )
            trace.append(f"Resultado provider.reply_comment tras refresh: success={result.success}.")

    trace.append(f"Resultado provider.reply_comment: success={result.success}.")
    if not result.success:
        trace.append(f"Detalle provider: {result.message}")
        _log_reply_error(
            "reply_provider_failed",
            inbox_item_id=item.id,
            platform=item.platform,
            comment_id=comment_id,
            video_id=video_id,
            business_id=business_id,
            provider_message=result.message,
            provider_data=result.data if isinstance(result.data, dict) else {"raw": result.data},
        )
    else:
        trace.append("TikTok Business confirmo envio de respuesta.")

    verification: dict[str, object] = {
        "attempted": False,
        "confirmed": False,
    }
    if result.success:
        reply_payload = result.data if isinstance(result.data, dict) else {}
        reply_data = reply_payload.get("data") if isinstance(reply_payload.get("data"), dict) else {}
        sent_reply_id = str(reply_data.get("comment_id") or "").strip()
        sent_reply_status = str(reply_data.get("status") or "").strip()
        if sent_reply_id:
            trace.append(f"Reply API devolvio comment_id={sent_reply_id}.")
        if sent_reply_status:
            trace.append(f"Reply API status={sent_reply_status}.")

        verification["attempted"] = True
        verification["provider_reply_id"] = sent_reply_id or None
        verification["provider_request_id"] = reply_payload.get("request_id")

        trace.append("Verificando visibilidad con endpoint /business/comment/reply/list/ ...")
        verification_confirmed = False
        verify_success = False
        last_verify_message = ""
        max_verify_attempts = 6
        verify_wait_seconds = 3
        for attempt in range(1, max_verify_attempts + 1):
            verify_result = await provider.list_replies_for_comment(
                token,
                business_id=business_id,
                video_id=video_id,
                comment_id=comment_id,
                max_count=20,
            )
            verify_success = verify_result.success
            last_verify_message = verify_result.message
            if not verify_result.success:
                trace.append(f"Intento verificacion #{attempt} fallo: {verify_result.message}")
                break

            replies = [entry for entry in verify_result.items if isinstance(entry, dict)]
            trace.append(
                f"Intento verificacion #{attempt}: reply/list devolvio {len(replies)} replies para el comentario padre."
            )
            observed_ids = [
                str(
                    entry.get("id")
                    or entry.get("comment_id")
                    or entry.get("cid")
                    or ""
                ).strip()
                for entry in replies
            ]
            observed_ids = [rid for rid in observed_ids if rid]
            if observed_ids:
                trace.append(f"Intento verificacion #{attempt}: reply_ids={','.join(observed_ids[:10])}")
            verification["observed_reply_ids"] = observed_ids[:20]

            matched = None
            if sent_reply_id:
                matched = next(
                    (
                        entry
                        for entry in replies
                        if str(
                            entry.get("id")
                            or entry.get("comment_id")
                            or entry.get("cid")
                            or ""
                        ).strip()
                        == sent_reply_id
                    ),
                    None,
                )
            if not matched:
                expected_text = payload.message.strip()
                matched = next(
                    (
                        entry
                        for entry in replies
                        if str(entry.get("text") or "").strip() == expected_text
                    ),
                    None,
                )

            if matched:
                matched_id = str(
                    matched.get("id")
                    or matched.get("comment_id")
                    or matched.get("cid")
                    or ""
                ).strip()
                matched_status = str(matched.get("status") or "").strip()
                verification["confirmed"] = True
                verification["matched_reply_id"] = matched_id or None
                verification["matched_status"] = matched_status or None
                verification["matched_create_time"] = matched.get("create_time")
                trace.append(
                    f"Verificacion OK: reply encontrado en TikTok (id={matched_id or 'n/a'}, status={matched_status or 'n/a'})."
                )
                verification_confirmed = True
                break

            if attempt < max_verify_attempts:
                trace.append(
                    f"Reply aun no visible en reply/list. Reintentando en {verify_wait_seconds} segundos..."
                )
                await asyncio.sleep(verify_wait_seconds)

        verification["verify_success"] = verify_success
        if not verification_confirmed:
            verification["confirmed"] = False
            if not verify_success:
                verification["error"] = last_verify_message
                trace.append(f"No se pudo verificar reply/list: {last_verify_message}")
            else:
                trace.append(
                    "Verificacion parcial: TikTok acepto el reply, pero no aparece en reply/list todavia."
                )

    result_data = result.data if isinstance(result.data, dict) else {"raw": result.data}
    provider_nested_data = result_data.get("data") if isinstance(result_data.get("data"), dict) else {}
    provider_reply_external_id = str(provider_nested_data.get("comment_id") or "").strip() or None
    provider_code = str(result_data.get("code")) if result_data.get("code") is not None else None
    provider_request_id = None
    request_candidate = result_data.get("request_id") or result_data.get("log_id")
    if isinstance(request_candidate, str) and request_candidate.strip():
        provider_request_id = request_candidate.strip()

    delivery_status = "failed"
    if result.success:
        delivery_status = "confirmed" if bool(verification.get("confirmed")) else "sent"

    persist_outbound_message(
        db,
        inbox_item_id=item.id,
        platform=item.platform,
        item_type=item.item_type,
        thread_id=item.thread_id,
        author_id=item.author_id,
        author_name=item.author_name,
        text=payload.message.strip(),
        delivery_status=delivery_status,
        external_id=provider_reply_external_id,
        provider_code=provider_code,
        provider_request_id=provider_request_id,
        raw_payload={
            "provider_result": result_data,
            "verification": verification,
            "trace": trace,
            "source_comment_id": comment_id,
            "source_video_id": video_id,
        },
    )

    now = datetime.now(timezone.utc)
    if result.success:
        raw_payload["last_reply"] = {
            "at": now.isoformat(),
            "text": payload.message,
            "video_id": video_id,
            "comment_id": comment_id,
            "result": result.data,
            "verification": verification,
        }
        item.raw_payload = json.dumps(raw_payload, ensure_ascii=False)
        item.updated_at = now
        db.commit()
        trace.append("Reply guardado en raw_payload del inbox item.")
    else:
        db.commit()
        trace.append("Reply fallido registrado en historial de mensajes.")

    final_message = result.message
    if result.success and verification.get("attempted") and not verification.get("confirmed"):
        final_message = f"{result.message} Envio aceptado por API, pero aun no confirmado en reply/list."
    return ProviderResult(
        success=result.success,
        platform=PlatformEnum.tiktok_business,
        action="write_comment",
        message=final_message,
        data={
            **result_data,
            "item_id": item_id,
            "video_id": video_id,
            "comment_id": comment_id,
            "business_id": business_id,
            "verification": verification,
            "trace": trace,
        },
        items=result.items,
    )

