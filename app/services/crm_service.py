import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import InboxItem, Lead, MessageLog
from app.schemas import LeadResponse, MessageLogResponse, PlatformEnum


def to_lead_response(lead: Lead) -> LeadResponse:
    return LeadResponse.model_validate(lead)


def list_leads(db: Session, *, limit: int = 500) -> list[LeadResponse]:
    final_limit = max(1, min(2000, limit))
    rows = db.execute(select(Lead).order_by(Lead.created_at.desc(), Lead.id.desc()).limit(final_limit)).scalars().all()
    return [to_lead_response(row) for row in rows]


def add_lead_from_inbox_item(db: Session, *, inbox_item_id: int) -> LeadResponse:
    item = db.get(InboxItem, inbox_item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"No existe inbox_item={inbox_item_id}.")

    existing = db.execute(
        select(Lead).where(
            Lead.platform == item.platform,
            Lead.source_external_id == item.external_id,
        )
    ).scalar_one_or_none()

    now = datetime.now(timezone.utc)
    if existing:
        existing.source_inbox_item_id = item.id
        existing.source_thread_id = item.thread_id
        existing.author_id = item.author_id
        existing.author_name = item.author_name
        existing.updated_at = now
        db.commit()
        db.refresh(existing)
        return to_lead_response(existing)

    lead = Lead(
        platform=item.platform,
        source_inbox_item_id=item.id,
        source_external_id=item.external_id,
        source_thread_id=item.thread_id,
        author_id=item.author_id,
        author_name=item.author_name,
        status="new",
        estimated_value="$0",
        notes=None,
        created_at=now,
        updated_at=now,
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return to_lead_response(lead)


def _to_message_log_response(message: MessageLog) -> MessageLogResponse:
    return MessageLogResponse.model_validate(message)


def upsert_inbound_message_from_inbox_item(db: Session, item: InboxItem) -> MessageLog:
    existing = db.execute(
        select(MessageLog).where(
            MessageLog.platform == item.platform,
            MessageLog.direction == "inbound",
            MessageLog.external_id == item.external_id,
        )
    ).scalar_one_or_none()

    payload = {"source": "inbox_item", "inbox_item_id": item.id}
    now = datetime.now(timezone.utc)
    if existing:
        existing.inbox_item_id = item.id
        existing.item_type = item.item_type
        existing.thread_id = item.thread_id
        existing.author_id = item.author_id
        existing.author_name = item.author_name
        existing.text = item.text
        existing.delivery_status = "received"
        existing.raw_payload = json.dumps(payload, ensure_ascii=False)
        existing.updated_at = now
        return existing

    row = MessageLog(
        inbox_item_id=item.id,
        platform=item.platform,
        direction="inbound",
        item_type=item.item_type,
        external_id=item.external_id,
        thread_id=item.thread_id,
        author_id=item.author_id,
        author_name=item.author_name,
        text=item.text,
        delivery_status="received",
        raw_payload=json.dumps(payload, ensure_ascii=False),
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    return row


def persist_outbound_message(
    db: Session,
    *,
    inbox_item_id: int,
    platform: str,
    item_type: str,
    thread_id: str | None,
    author_id: str | None,
    author_name: str | None,
    text: str,
    delivery_status: str,
    external_id: str | None = None,
    provider_code: str | None = None,
    provider_request_id: str | None = None,
    raw_payload: dict[str, object] | None = None,
) -> MessageLog:
    now = datetime.now(timezone.utc)
    row = MessageLog(
        inbox_item_id=inbox_item_id,
        platform=platform,
        direction="outbound",
        item_type=item_type,
        external_id=external_id,
        thread_id=thread_id,
        author_id=author_id,
        author_name=author_name,
        text=text,
        delivery_status=delivery_status,
        provider_code=provider_code,
        provider_request_id=provider_request_id,
        raw_payload=json.dumps(raw_payload or {}, ensure_ascii=False),
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    return row


def list_message_logs_for_inbox_item(
    db: Session,
    *,
    inbox_item_id: int,
    limit: int = 300,
) -> list[MessageLogResponse]:
    item = db.get(InboxItem, inbox_item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"No existe inbox_item={inbox_item_id}.")

    upsert_inbound_message_from_inbox_item(db, item)
    db.commit()

    final_limit = max(1, min(2000, limit))
    rows = db.execute(
        select(MessageLog)
        .where(MessageLog.inbox_item_id == inbox_item_id)
        .order_by(MessageLog.created_at.asc(), MessageLog.id.asc())
        .limit(final_limit)
    ).scalars().all()
    return [_to_message_log_response(row) for row in rows]


def persist_failed_outbound_message_for_unsupported_platform(
    db: Session,
    *,
    item: InboxItem,
    text: str,
    reason: str,
) -> MessageLogResponse:
    row = persist_outbound_message(
        db,
        inbox_item_id=item.id,
        platform=item.platform,
        item_type=item.item_type,
        thread_id=item.thread_id,
        author_id=item.author_id,
        author_name=item.author_name,
        text=text,
        delivery_status="failed",
        raw_payload={"reason": reason},
    )
    db.commit()
    db.refresh(row)
    return _to_message_log_response(row)


def get_platform_enum_from_string(value: str) -> PlatformEnum:
    return PlatformEnum(value)
