"""Shared parsing, tracing and guard helpers for inbox workflows."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from app.models import InboxItem
from app.schemas import ProviderResult
from app.security import decrypt_token

_reply_error_logger = logging.getLogger("redcontact.reply_errors")
if not _reply_error_logger.handlers:
    logs_dir = Path("logs")
    logs_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(logs_dir / "reply_errors.log", encoding="utf-8")
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    )
    _reply_error_logger.addHandler(file_handler)
    _reply_error_logger.setLevel(logging.INFO)
    _reply_error_logger.propagate = False


def _log_reply_error(event: str, **context: object) -> None:
    safe_context: dict[str, object] = {}
    for key, value in context.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe_context[key] = value
        else:
            try:
                safe_context[key] = json.dumps(value, ensure_ascii=False)
            except Exception:
                safe_context[key] = str(value)
    _reply_error_logger.error("%s | %s", event, json.dumps(safe_context, ensure_ascii=False))


def _decrypt_optional(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return decrypt_token(value)
    except ValueError:
        return None


def _parse_source_created_at(value: object) -> datetime | None:
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 1_000_000_000_000:
            timestamp = timestamp / 1000.0
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            return None

    return None


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            return default
    return default


def _as_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in {"1", "true", "t", "yes", "y", "si", "s"}:
            return True
        if raw in {"0", "false", "f", "no", "n"}:
            return False
    return default


def _parse_raw_payload(raw_payload: str | None) -> dict[str, object]:
    if not raw_payload:
        return {}
    try:
        payload = json.loads(raw_payload)
    except ValueError:
        return {}
    if isinstance(payload, dict):
        return payload
    return {}


def _extract_video_url(payload: dict[str, object], thread_id: str | None) -> str | None:
    video = payload.get("video")
    if isinstance(video, dict):
        for key in ("share_url", "embed_link"):
            value = video.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        video_id = str(video.get("id") or "").strip()
        if video_id:
            return f"https://www.tiktok.com/@_/video/{video_id}"

    if thread_id:
        return f"https://www.tiktok.com/@_/video/{thread_id}"
    return None


def _extract_video_title(payload: dict[str, object]) -> str | None:
    video = payload.get("video")
    if not isinstance(video, dict):
        return None
    title = video.get("title") or video.get("video_description")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return None


def _build_inbox_debug_trace(item: InboxItem, payload: dict[str, object]) -> list[str]:
    lines: list[str] = []
    lines.append(f"item_id={item.id} platform={item.platform} type={item.item_type}")
    lines.append(f"external_id={item.external_id}")
    if item.thread_id:
        lines.append(f"thread_id={item.thread_id}")
    if item.author_id:
        lines.append(f"author_id={item.author_id}")
    if item.author_name:
        lines.append(f"author_name={item.author_name}")
    if item.source_created_at:
        lines.append(f"source_created_at={item.source_created_at.isoformat()}")
    lines.append(f"received_at={item.received_at.isoformat()}")
    lines.append(f"updated_at={item.updated_at.isoformat()}")
    lines.append(f"unread={item.unread}")

    video_url = _extract_video_url(payload, item.thread_id)
    video_title = _extract_video_title(payload)
    if video_url:
        lines.append(f"video.url={video_url}")
    if video_title:
        lines.append(f"video.title_full={video_title}")

    video = payload.get("video")
    if isinstance(video, dict):
        video_id = str(video.get("id") or item.thread_id or "").strip()
        title = str(video.get("title") or video.get("video_description") or "").strip()
        comment_count = _as_int(video.get("comment_count"), default=-1)
        if video_id:
            lines.append(f"video.id={video_id}")
        if title:
            preview = title[:120] + ("..." if len(title) > 120 else "")
            lines.append(f"video.title={preview}")
        if comment_count >= 0:
            lines.append(f"video.comment_count={comment_count}")

    if payload.get("summary_only") is True:
        lines.append("mode=summary_only")
        lines.append("reason=TikTok no entrego texto de comentarios con los permisos actuales")

    comment = payload.get("comment")
    if isinstance(comment, dict):
        comment_id = str(comment.get("id") or "").strip()
        comment_text = str(comment.get("text") or "").strip()
        comment_created = comment.get("create_time")
        if comment_id:
            lines.append(f"comment.id={comment_id}")
        if comment_text:
            preview = comment_text[:140] + ("..." if len(comment_text) > 140 else "")
            lines.append(f"comment.text_preview={preview}")
        else:
            lines.append("comment.text_preview=(empty)")
        if comment_created is not None:
            lines.append(f"comment.create_time={comment_created}")

    scrape_last = payload.get("scrape_last")
    if isinstance(scrape_last, dict):
        at = scrape_last.get("at")
        success = scrape_last.get("success")
        total = scrape_last.get("comments_extracted")
        if at:
            lines.append(f"scrape_last.at={at}")
        lines.append(f"scrape_last.success={success}")
        lines.append(f"scrape_last.comments_extracted={total}")
        preview = scrape_last.get("preview")
        if isinstance(preview, list):
            for idx, item_preview in enumerate(preview[:5], start=1):
                if not isinstance(item_preview, dict):
                    continue
                pid = item_preview.get("id")
                pauthor = item_preview.get("author")
                pcreate = item_preview.get("create_time")
                ptext = str(item_preview.get("text") or "").strip()
                ptext_preview = ptext[:80] + ("..." if len(ptext) > 80 else "")
                lines.append(
                    f"scrape_preview[{idx}] id={pid} author={pauthor} create_time={pcreate} text={ptext_preview}"
                )

    if payload:
        lines.append(f"raw_payload_keys={','.join(sorted(payload.keys()))}")
    else:
        lines.append("raw_payload=(empty)")

    return lines


def _resolve_tiktok_business_id(account, incoming_business_id: str | None) -> str:
    candidate = (incoming_business_id or account.business_id or "").strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="Debes configurar business_id para TikTok Business.")
    return candidate


def _is_tiktok_business_token_error(result: ProviderResult) -> bool:
    message = (result.message or "").lower()
    if "code=40105" in message:
        return True
    if "access token is incorrect or has been revoked" in message:
        return True

    data = result.data if isinstance(result.data, dict) else {}
    code = data.get("code")
    if str(code) == "40105":
        return True
    raw = data.get("raw")
    if isinstance(raw, dict) and str(raw.get("code")) == "40105":
        return True
    return False

