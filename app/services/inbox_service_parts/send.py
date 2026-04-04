"""Unified send action from inbox items, with per-platform dispatch."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import InboxItem
from app.schemas import InboxSendMessageRequest, PlatformEnum, ProviderResult, TikTokBusinessReplyRequest
from app.services.crm_service import persist_failed_outbound_message_for_unsupported_platform

from .common import _log_reply_error
from .reply_tiktok_business import reply_tiktok_business_inbox_comment


async def send_message_from_inbox_item(
    db: Session,
    *,
    item_id: int,
    payload: InboxSendMessageRequest,
) -> ProviderResult:
    item = db.get(InboxItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"No existe inbox_item={item_id}.")

    platform = item.platform
    if platform == PlatformEnum.tiktok_business.value and item.item_type == "comment":
        try:
            result = await reply_tiktok_business_inbox_comment(
                db,
                item_id=item_id,
                payload=TikTokBusinessReplyRequest(message=payload.message),
            )
            if not result.success:
                _log_reply_error(
                    "reply_failed_from_chat_send",
                    inbox_item_id=item.id,
                    platform=item.platform,
                    item_type=item.item_type,
                    message=result.message,
                    data=result.data,
                )
            return result
        except HTTPException as exc:
            detail = str(exc.detail)
            failed = persist_failed_outbound_message_for_unsupported_platform(
                db,
                item=item,
                text=payload.message.strip(),
                reason=f"HTTPException al enviar reply: {detail}",
            )
            _log_reply_error(
                "reply_http_exception",
                inbox_item_id=item.id,
                platform=item.platform,
                item_type=item.item_type,
                http_status=exc.status_code,
                detail=detail,
                input_text=payload.message.strip(),
            )
            return ProviderResult(
                success=False,
                platform=PlatformEnum(platform),
                action="write_comment",
                message=f"No se pudo enviar respuesta: {detail}",
                data={
                    "inbox_item_id": item_id,
                    "delivery_status": failed.delivery_status,
                    "trace": [
                        "send_message_from_inbox_item capturo HTTPException.",
                        f"status_code={exc.status_code}",
                        f"detail={detail}",
                        "Error registrado en logs/reply_errors.log.",
                    ],
                },
            )
        except Exception as exc:
            failed = persist_failed_outbound_message_for_unsupported_platform(
                db,
                item=item,
                text=payload.message.strip(),
                reason=f"Exception al enviar reply: {exc}",
            )
            _log_reply_error(
                "reply_unhandled_exception",
                inbox_item_id=item.id,
                platform=item.platform,
                item_type=item.item_type,
                error=str(exc),
                input_text=payload.message.strip(),
            )
            return ProviderResult(
                success=False,
                platform=PlatformEnum(platform),
                action="write_comment",
                message=f"No se pudo enviar respuesta: {exc}",
                data={
                    "inbox_item_id": item_id,
                    "delivery_status": failed.delivery_status,
                    "trace": [
                        "send_message_from_inbox_item capturo exception inesperada.",
                        f"error={exc}",
                        "Error registrado en logs/reply_errors.log.",
                    ],
                },
            )

    failed = persist_failed_outbound_message_for_unsupported_platform(
        db,
        item=item,
        text=payload.message.strip(),
        reason="Plataforma/tipo no soporta envio desde esta vista.",
    )
    _log_reply_error(
        "reply_unsupported_platform_or_type",
        inbox_item_id=item.id,
        platform=item.platform,
        item_type=item.item_type,
        reason="Plataforma/tipo no soporta envio desde esta vista.",
    )
    return ProviderResult(
        success=False,
        platform=PlatformEnum(platform),
        action="write_comment",
        message="Envio no soportado para esta plataforma o tipo de item.",
        data={
            "inbox_item_id": item_id,
            "delivery_status": failed.delivery_status,
            "trace": [
                "No se envio mensaje porque la plataforma/tipo no esta soportada.",
                "Error registrado en logs/reply_errors.log.",
            ],
        },
    )

