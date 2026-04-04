"""Inbox list/read projections used by API endpoints."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import InboxItem
from app.schemas import InboxItemResponse, PlatformEnum

from .common import _build_inbox_debug_trace, _extract_video_title, _extract_video_url, _parse_raw_payload


def to_inbox_response(item: InboxItem) -> InboxItemResponse:
    payload = _parse_raw_payload(item.raw_payload)
    return InboxItemResponse(
        id=item.id,
        platform=PlatformEnum(item.platform),
        item_type=item.item_type,
        external_id=item.external_id,
        thread_id=item.thread_id,
        author_id=item.author_id,
        author_name=item.author_name,
        author_avatar_url=item.author_avatar_url,
        video_url=_extract_video_url(payload, item.thread_id),
        video_title=_extract_video_title(payload),
        text=item.text,
        source_created_at=item.source_created_at,
        unread=item.unread,
        received_at=item.received_at,
        updated_at=item.updated_at,
        debug_trace=_build_inbox_debug_trace(item, payload),
    )


def list_inbox_items(
    db: Session,
    *,
    platform: PlatformEnum | None = None,
    limit: int = 200,
) -> list[InboxItemResponse]:
    final_limit = max(1, min(1000, limit))
    query = select(InboxItem).order_by(InboxItem.received_at.desc(), InboxItem.id.desc()).limit(final_limit)
    if platform:
        query = query.where(InboxItem.platform == platform.value)
    rows = db.execute(query).scalars().all()
    return [to_inbox_response(row) for row in rows]

