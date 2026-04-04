"""DB upsert helpers for inbox comments and summary placeholders."""

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import InboxItem
from app.schemas import PlatformEnum
from app.services.crm_service import upsert_inbound_message_from_inbox_item

from .common import _as_int


def _upsert_inbox_comment(
    db: Session,
    *,
    platform: PlatformEnum,
    external_id: str,
    thread_id: str | None,
    author_id: str | None,
    author_name: str | None,
    author_avatar_url: str | None,
    text: str,
    source_created_at: datetime | None,
    raw_payload: dict[str, object],
) -> tuple[bool, InboxItem]:
    existing = db.execute(
        select(InboxItem).where(
            InboxItem.platform == platform.value,
            InboxItem.external_id == external_id,
        )
    ).scalar_one_or_none()

    payload_raw = json.dumps(raw_payload, ensure_ascii=False)
    now = datetime.now(timezone.utc)

    if existing:
        existing.thread_id = thread_id
        existing.author_id = author_id
        existing.author_name = author_name
        existing.author_avatar_url = author_avatar_url
        existing.text = text
        existing.source_created_at = source_created_at
        existing.raw_payload = payload_raw
        existing.updated_at = now
        upsert_inbound_message_from_inbox_item(db, existing)
        return False, existing

    row = InboxItem(
        platform=platform.value,
        item_type="comment",
        external_id=external_id,
        thread_id=thread_id,
        author_id=author_id,
        author_name=author_name,
        author_avatar_url=author_avatar_url,
        text=text,
        source_created_at=source_created_at,
        raw_payload=payload_raw,
        unread=True,
        received_at=now,
        updated_at=now,
    )
    db.add(row)
    upsert_inbound_message_from_inbox_item(db, row)
    return True, row


def _upsert_tiktok_comment_summary(
    db: Session,
    *,
    video: dict[str, object],
    source_created_at: datetime | None,
) -> tuple[bool, InboxItem]:
    video_id = str(video.get("id") or "").strip() or "unknown-video"
    title = str(video.get("title") or video.get("video_description") or "Video sin titulo")
    comments_total = _as_int(video.get("comment_count"), default=0)
    text = (
        f"{title} | video_id={video_id} | comentarios={comments_total}. "
        "TikTok no entrego texto de comentarios con los permisos actuales."
    )
    return _upsert_inbox_comment(
        db,
        platform=PlatformEnum.tiktok,
        external_id=f"tiktok-video-summary-{video_id}",
        thread_id=video_id,
        author_id=None,
        author_name="Sistema TikTok",
        author_avatar_url=None,
        text=text,
        source_created_at=source_created_at,
        raw_payload={"video": video, "summary_only": True},
    )


def _upsert_tiktok_business_comment_summary(
    db: Session,
    *,
    business_id: str,
    video: dict[str, object],
    source_created_at: datetime | None,
) -> tuple[bool, InboxItem]:
    video_id = str(video.get("id") or "").strip() or "unknown-video"
    title = str(video.get("title") or video.get("video_description") or "Video sin titulo")
    comments_total = _as_int(video.get("comment_count"), default=0)
    text = (
        f"{title} | video_id={video_id} | business_id={business_id} | comentarios={comments_total}. "
        "TikTok Business no retorno texto en este lote."
    )
    return _upsert_inbox_comment(
        db,
        platform=PlatformEnum.tiktok_business,
        external_id=f"tiktok-biz-video-summary-{video_id}",
        thread_id=video_id,
        author_id=None,
        author_name="Sistema TikTok Business",
        author_avatar_url=None,
        text=text,
        source_created_at=source_created_at,
        raw_payload={"source": "tiktok_business", "business_id": business_id, "video": video, "summary_only": True},
    )

