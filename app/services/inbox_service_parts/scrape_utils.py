"""Utilities for extracting TikTok comments from public HTML snapshots."""

import json
import re
from datetime import datetime, timezone

from app.models import InboxItem


def _collect_possible_comments_from_json_tree(root: object, *, max_comments: int) -> list[dict[str, object]]:
    # Heuristica para estructuras JSON de TikTok renderizadas en HTML.
    found: list[dict[str, object]] = []
    stack: list[object] = [root]
    visited = 0
    max_nodes = 200_000

    while stack and len(found) < max_comments and visited < max_nodes:
        current = stack.pop()
        visited += 1

        if isinstance(current, dict):
            text = current.get("text")
            has_text = isinstance(text, str) and text.strip() != ""
            looks_like_comment = has_text and (
                "cid" in current
                or "comment_id" in current
                or "aweme_id" in current
                or "item_id" in current
                or "reply_comment_total" in current
                or "digg_count" in current
            )
            if looks_like_comment:
                user_obj = current.get("user")
                nickname = None
                if isinstance(user_obj, dict):
                    nickname = user_obj.get("nickname") or user_obj.get("unique_id") or user_obj.get("uid")
                if not nickname:
                    nickname = current.get("author_name") or current.get("username")
                found.append(
                    {
                        "id": current.get("cid") or current.get("comment_id") or current.get("id"),
                        "text": text.strip(),
                        "author": nickname or "unknown",
                        "create_time": current.get("create_time"),
                        "digg_count": current.get("digg_count"),
                        "reply_count": current.get("reply_comment_total") or current.get("reply_count"),
                        "aweme_id": current.get("aweme_id"),
                        "item_id": current.get("item_id"),
                        "raw_keys": sorted(current.keys())[:30],
                    }
                )

            values = list(current.values())
            for value in reversed(values):
                if isinstance(value, (dict, list)):
                    stack.append(value)

        elif isinstance(current, list):
            for value in reversed(current):
                if isinstance(value, (dict, list)):
                    stack.append(value)

    return found


def _extract_embedded_json_blocks(html: str) -> list[dict[str, object]]:
    blocks: list[dict[str, object]] = []
    patterns = [
        r'<script[^>]*id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        r'<script[^>]*id="SIGI_STATE"[^>]*>(.*?)</script>',
        r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, html, re.DOTALL | re.IGNORECASE):
            raw = match.group(1).strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                blocks.append(parsed)
    return blocks


def _persist_scrape_last(
    *,
    item: InboxItem,
    payload: dict[str, object],
    success: bool,
    trace: list[str],
    comments: list[dict[str, object]] | None = None,
) -> None:
    preview: list[dict[str, object]] = []
    if comments:
        for c in comments[:10]:
            text = str(c.get("text") or "").strip()
            preview.append(
                {
                    "id": c.get("id"),
                    "author": c.get("author"),
                    "create_time": c.get("create_time"),
                    "digg_count": c.get("digg_count"),
                    "reply_count": c.get("reply_count"),
                    "text": text[:220],
                }
            )

    payload["scrape_last"] = {
        "at": datetime.now(timezone.utc).isoformat(),
        "success": success,
        "comments_extracted": len(comments or []),
        "trace": trace[-80:],
        "preview": preview,
    }
    item.raw_payload = json.dumps(payload, ensure_ascii=False)
    item.updated_at = datetime.now(timezone.utc)

