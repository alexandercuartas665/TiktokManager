"""Facade for inbox services.

This file preserves the historical import path (`app.services.inbox_service`)
while the implementation is split in `inbox_service_parts`.
"""

from app.services.inbox_service_parts import (
    list_inbox_items,
    reply_tiktok_business_inbox_comment,
    scrape_tiktok_comments_from_inbox_item,
    send_message_from_inbox_item,
    sync_tiktok_business_comments_to_inbox,
    sync_tiktok_comments_to_inbox,
    to_inbox_response,
)

__all__ = [
    "list_inbox_items",
    "reply_tiktok_business_inbox_comment",
    "scrape_tiktok_comments_from_inbox_item",
    "send_message_from_inbox_item",
    "sync_tiktok_business_comments_to_inbox",
    "sync_tiktok_comments_to_inbox",
    "to_inbox_response",
]

