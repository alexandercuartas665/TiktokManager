import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import InboxItem
from app.providers.tiktok import TikTokProvider
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import (
    InboxItemResponse,
    InboxSendMessageRequest,
    InboxScrapeRequest,
    PlatformEnum,
    ProviderResult,
    TikTokBusinessInboxSyncRequest,
    TikTokBusinessReplyRequest,
    TikTokInboxSyncRequest,
)
from app.security import decrypt_token
from app.services.account_service import auto_refresh_tiktok_business_access_token, get_account_or_404
from app.services.crm_service import (
    persist_failed_outbound_message_for_unsupported_platform,
    persist_outbound_message,
    upsert_inbound_message_from_inbox_item,
)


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
    title = str(video.get("title") or video.get("video_description") or "Video sin título")
    comments_total = _as_int(video.get("comment_count"), default=0)
    text = (
        f"{title} | video_id={video_id} | comentarios={comments_total}. "
        "TikTok no entregó texto de comentarios con los permisos actuales."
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


async def scrape_tiktok_comments_from_inbox_item(
    db: Session,
    *,
    item_id: int,
    payload: InboxScrapeRequest,
) -> ProviderResult:
    item = db.get(InboxItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"No existe inbox_item={item_id}.")
    if item.platform != PlatformEnum.tiktok.value:
        raise HTTPException(status_code=400, detail="Scraping experimental solo aplica a items TikTok.")

    raw_payload = _parse_raw_payload(item.raw_payload)
    video_url = _extract_video_url(raw_payload, item.thread_id)
    if not video_url:
        raise HTTPException(status_code=400, detail="No se encontro URL del video en este item.")

    trace: list[str] = [
        f"item_id={item.id}",
        f"external_id={item.external_id}",
        f"thread_id={item.thread_id}",
        f"source_created_at={item.source_created_at.isoformat() if item.source_created_at else 'none'}",
        f"received_at={item.received_at.isoformat()}",
        f"video_url={video_url}",
        f"video_title={_extract_video_title(raw_payload) or 'none'}",
        f"max_comments={payload.max_comments}",
    ]
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    }

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(video_url, headers=headers)
    except httpx.HTTPError as exc:
        _persist_scrape_last(item=item, payload=raw_payload, success=False, trace=trace)
        db.commit()
        return ProviderResult(
            success=False,
            platform=PlatformEnum.tiktok,
            action="scrape_comments",
            message=f"Error de red en scraping: {exc}",
            data={"trace": trace},
        )

    trace.append(f"http_status={response.status_code}")
    if response.status_code >= 400:
        _persist_scrape_last(item=item, payload=raw_payload, success=False, trace=trace)
        db.commit()
        return ProviderResult(
            success=False,
            platform=PlatformEnum.tiktok,
            action="scrape_comments",
            message=f"Pagina TikTok devolvio HTTP {response.status_code}.",
            data={"trace": trace},
        )

    html = response.text
    trace.append(f"html_length={len(html)}")
    blocks = _extract_embedded_json_blocks(html)
    trace.append(f"json_blocks={len(blocks)}")

    comments: list[dict[str, object]] = []
    for idx, block in enumerate(blocks, start=1):
        partial = _collect_possible_comments_from_json_tree(block, max_comments=payload.max_comments)
        trace.append(f"block_{idx}_comments={len(partial)}")
        for item_comment in partial:
            comments.append(item_comment)
            if len(comments) >= payload.max_comments:
                break
        if len(comments) >= payload.max_comments:
            break

    # Deduplicacion simple por id+text
    unique: list[dict[str, object]] = []
    seen: set[str] = set()
    for c in comments:
        key = f"{c.get('id')}::{c.get('text')}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    if not unique:
        trace.append("no_comments_extracted")
        trace.append("tip=El HTML publico de TikTok no expuso comentarios (normal con anti-bot/login).")
        _persist_scrape_last(item=item, payload=raw_payload, success=False, trace=trace)
        db.commit()
        return ProviderResult(
            success=False,
            platform=PlatformEnum.tiktok,
            action="scrape_comments",
            message="No se pudo extraer texto de comentarios desde HTML publico.",
            data={"video_url": video_url, "trace": trace},
        )

    target_video_id = str(item.thread_id or "").strip()
    cross_matches = 0
    for c in unique:
        possible_video = str(c.get("aweme_id") or c.get("item_id") or "").strip()
        if target_video_id and possible_video and possible_video == target_video_id:
            c["matches_thread_id"] = True
            cross_matches += 1
        else:
            c["matches_thread_id"] = False

    trace.append(f"comments_extracted={len(unique)}")
    trace.append(f"cross_matches_thread_id={cross_matches}")
    for idx, c in enumerate(unique[:5], start=1):
        preview = str(c.get("text") or "").strip()
        preview = preview[:90] + ("..." if len(preview) > 90 else "")
        trace.append(
            "comment_{idx}: id={id} author={author} create_time={create_time} "
            "digg={digg} replies={replies} match_video={match} text={text}".format(
                idx=idx,
                id=c.get("id"),
                author=c.get("author"),
                create_time=c.get("create_time"),
                digg=c.get("digg_count"),
                replies=c.get("reply_count"),
                match=c.get("matches_thread_id"),
                text=preview,
            )
        )

    _persist_scrape_last(item=item, payload=raw_payload, success=True, trace=trace, comments=unique)
    db.commit()
    return ProviderResult(
        success=True,
        platform=PlatformEnum.tiktok,
        action="scrape_comments",
        message=f"Scraping experimental completo. Comentarios detectados: {len(unique)}.",
        items=unique,
        data={"video_url": video_url, "trace": trace},
    )


async def sync_tiktok_comments_to_inbox(db: Session, payload: TikTokInboxSyncRequest) -> ProviderResult:
    trace: list[str] = []
    trace.append("Inicio de sincronizacion TikTok.")
    settings = get_settings()
    account = get_account_or_404(db, PlatformEnum.tiktok)
    trace.append("Cuenta TikTok encontrada en configuracion.")
    if not account.enabled:
        trace.append("Cuenta TikTok deshabilitada.")
        raise HTTPException(status_code=400, detail="La cuenta tiktok esta deshabilitada.")

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        trace.append("No hay access token en la cuenta.")
        raise HTTPException(status_code=400, detail="No hay access token disponible para tiktok.")
    trace.append("Access token disponible.")

    if settings.simulation_mode:
        trace.append("SIMULATION_MODE=true. Generando comentario simulado.")
        external_id = f"sim-comment-{uuid4().hex[:10]}"
        created, _ = _upsert_inbox_comment(
            db,
            platform=PlatformEnum.tiktok,
            external_id=external_id,
            thread_id="sim-video-001",
            author_id="sim-user-001",
            author_name="Sim User",
            author_avatar_url=None,
            text="Comentario simulado importado a la bandeja.",
            source_created_at=datetime.now(timezone.utc),
            raw_payload={
                "mode": "simulation",
                "video_id": "sim-video-001",
                "comment_id": external_id,
            },
        )
        db.commit()
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok,
            action="sync_inbox_comments",
            message="Sincronizacion TikTok simulada completada.",
            data={
                "created": 1 if created else 0,
                "updated": 0 if created else 1,
                "videos_scanned": 1,
                "trace": trace,
            },
        )

    provider = TikTokProvider(PlatformEnum.tiktok)
    trace.append(f"Consultando videos TikTok (max_videos={payload.max_videos}).")
    videos_result = await provider.list_videos(token, max_count=payload.max_videos)
    if not videos_result.success:
        trace.append(f"Error listando videos: {videos_result.message}")
        return ProviderResult(
            success=False,
            platform=PlatformEnum.tiktok,
            action="sync_inbox_comments",
            message=f"No se pudieron listar videos TikTok: {videos_result.message}",
            data={**videos_result.data, "trace": trace},
        )

    videos = videos_result.items
    trace.append(f"Videos obtenidos: {len(videos)}.")
    if not videos:
        trace.append("No hay videos para procesar.")
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok,
            action="sync_inbox_comments",
            message="Sincronizacion completada: no hay videos para procesar.",
            data={
                "created": 0,
                "updated": 0,
                "videos_scanned": 0,
                "videos_with_comments": 0,
                "trace": trace,
            },
        )

    created_count = 0
    updated_count = 0
    scanned_count = 0
    with_comments = 0
    summary_count = 0
    errors: list[str] = []

    client_secret = _decrypt_optional(account.client_secret_encrypted)
    research_client_token: str | None = None
    if account.client_key and client_secret:
        trace.append("Intentando obtener client token para Research API.")
        client_token_result = await provider.get_client_access_token(
            client_key=account.client_key,
            client_secret=client_secret,
        )
        if client_token_result.success:
            token_data = client_token_result.data.get("data", client_token_result.data)
            if isinstance(token_data, dict):
                research_client_token = token_data.get("access_token") or token_data.get("client_access_token")
                if isinstance(research_client_token, str):
                    research_client_token = research_client_token.strip() or None
            if research_client_token:
                trace.append("Client token Research API obtenido.")
            else:
                trace.append("Client token response sin access_token util.")
        else:
            errors.append(f"client_token: {client_token_result.message}")
            trace.append(f"No se obtuvo client token: {client_token_result.message}")
    else:
        trace.append("No hay client_key/client_secret para Research API; se usara fallback por comment_count.")

    for idx, video in enumerate(videos[: payload.max_videos], start=1):
        video_id = str(video.get("id") or "").strip()
        if not video_id:
            trace.append(f"Video #{idx}: sin id, se omite.")
            continue
        scanned_count += 1

        video_source_created = _parse_source_created_at(video.get("create_time"))
        comment_count = _as_int(video.get("comment_count"), default=0)
        title = str(video.get("title") or video.get("video_description") or "Sin titulo")
        title_preview = title[:80] + ("..." if len(title) > 80 else "")
        trace.append(
            f"Video #{idx}: id={video_id}, titulo=\"{title_preview}\", comment_count={comment_count}."
        )

        if research_client_token:
            trace.append(f"Video #{idx}: consultando comentarios via Research API.")
            comments_result = await provider.list_research_comments_for_video(
                research_client_token,
                video_id=video_id,
                max_count=payload.comments_per_video,
            )
            if comments_result.success:
                comments = comments_result.items
                trace.append(f"Video #{idx}: comentarios en respuesta Research={len(comments)}.")
                if comments:
                    with_comments += 1

                for item in comments:
                    external_id = str(item.get("id") or "").strip()
                    if not external_id:
                        continue
                    text = str(item.get("text") or "").strip()
                    if not text:
                        continue

                    author_name = (
                        item.get("username")
                        or item.get("display_name")
                        or item.get("author_name")
                        or "TikTok user"
                    )
                    author_id = item.get("author_id") or item.get("open_id")
                    author_avatar = item.get("author_avatar_url")
                    source_created = _parse_source_created_at(item.get("create_time"))

                    created, _ = _upsert_inbox_comment(
                        db,
                        platform=PlatformEnum.tiktok,
                        external_id=external_id,
                        thread_id=video_id,
                        author_id=str(author_id) if author_id else None,
                        author_name=str(author_name) if author_name else "TikTok user",
                        author_avatar_url=str(author_avatar) if author_avatar else None,
                        text=text,
                        source_created_at=source_created,
                        raw_payload={"video": video, "comment": item},
                    )
                    if created:
                        created_count += 1
                    else:
                        updated_count += 1
                if comments:
                    trace.append(f"Video #{idx}: comentarios guardados en inbox.")
                    continue
            else:
                errors.append(f"{video_id}: {comments_result.message}")
                trace.append(f"Video #{idx}: Research API fallo: {comments_result.message}")
                if "scope required" in comments_result.message.lower() or "scope_not_authorized" in comments_result.message.lower():
                    trace.append(
                        f"Video #{idx}: falta autorizacion de scope Research API "
                        "(research.data.basic) o aprobacion de Research Tools."
                    )

        if comment_count > 0:
            trace.append(f"Video #{idx}: usando fallback por comment_count>0 (sin texto de comentario).")
            created, _ = _upsert_tiktok_comment_summary(
                db,
                video=video,
                source_created_at=video_source_created,
            )
            if created:
                summary_count += 1
                trace.append(f"Video #{idx}: resumen creado en inbox.")
            else:
                updated_count += 1
                trace.append(f"Video #{idx}: resumen actualizado en inbox.")
        else:
            trace.append(f"Video #{idx}: comment_count=0, no se crea item.")

    db.commit()
    trace.append("Commit en base de datos completado.")

    if created_count == 0 and updated_count == 0 and summary_count == 0 and errors:
        trace.append("Resultado final: sin items creados/actualizados.")
        return ProviderResult(
            success=False,
            platform=PlatformEnum.tiktok,
            action="sync_inbox_comments",
            message=(
                "No se descargaron comentarios en texto. Revisa permisos TikTok "
                "(video.list y Research API con research.data.basic)."
            ),
            data={
                "created": 0,
                "updated": 0,
                "summaries": 0,
                "videos_scanned": scanned_count,
                "videos_with_comments": with_comments,
                "errors": errors[:10],
                "trace": trace,
            },
        )

    message = (
        f"Sincronizacion TikTok finalizada. Comentarios creados: {created_count}, "
        f"actualizados: {updated_count}, resúmenes: {summary_count}, videos revisados: {scanned_count}."
    )
    if errors:
        message += f" Videos con error: {len(errors)}."
    if summary_count > 0 and created_count == 0:
        message += " Nota: TikTok no entregó texto de comentarios; se guardaron resúmenes por video."

    return ProviderResult(
        success=True,
        platform=PlatformEnum.tiktok,
        action="sync_inbox_comments",
        message=message,
        data={
            "created": created_count,
            "updated": updated_count,
            "summaries": summary_count,
            "videos_scanned": scanned_count,
            "videos_with_comments": with_comments,
            "errors": errors[:10],
            "trace": trace,
        },
    )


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


async def sync_tiktok_business_comments_to_inbox(
    db: Session,
    payload: TikTokBusinessInboxSyncRequest,
) -> ProviderResult:
    trace: list[str] = []
    trace.append("Inicio de sincronizacion TikTok Business.")
    settings = get_settings()

    account = get_account_or_404(db, PlatformEnum.tiktok_business)
    trace.append("Cuenta TikTok Business encontrada.")
    if not account.enabled:
        trace.append("Cuenta TikTok Business deshabilitada.")
        raise HTTPException(status_code=400, detail="La cuenta tiktok-business esta deshabilitada.")

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        trace.append("No hay access token TikTok Business.")
        raise HTTPException(status_code=400, detail="No hay access token disponible para tiktok-business.")
    trace.append("Access token disponible.")

    business_id = _resolve_tiktok_business_id(account, payload.business_id)
    trace.append(f"business_id={business_id}.")

    if settings.simulation_mode:
        external_id = f"biz-comment-{uuid4().hex[:10]}"
        created, _ = _upsert_inbox_comment(
            db,
            platform=PlatformEnum.tiktok_business,
            external_id=external_id,
            thread_id="biz-sim-video-001",
            author_id="biz-sim-user-001",
            author_name="Biz Sim User",
            author_avatar_url=None,
            text="Comentario simulado importado desde TikTok Business.",
            source_created_at=datetime.now(timezone.utc),
            raw_payload={
                "source": "tiktok_business",
                "business_id": business_id,
                "video": {"id": "biz-sim-video-001", "title": "Video simulado"},
                "comment": {"id": external_id, "text": "Comentario simulado importado desde TikTok Business."},
            },
        )
        db.commit()
        trace.append("SIMULATION_MODE=true. Comentario simulado persistido.")
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok_business,
            action="sync_inbox_comments",
            message="Sincronizacion TikTok Business simulada completada.",
            data={
                "created": 1 if created else 0,
                "updated": 0 if created else 1,
                "videos_scanned": 1,
                "trace": trace,
            },
        )

    provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
    videos: list[dict[str, object]] = []
    cursor = 0
    has_more = True
    page = 0
    max_pages = 50

    trace.append(f"Consultando videos TikTok Business (max_videos={payload.max_videos}).")
    while has_more and len(videos) < payload.max_videos and page < max_pages:
        page += 1
        remaining = payload.max_videos - len(videos)
        page_size = max(1, min(20, remaining))
        trace.append(f"Videos pagina {page}: cursor={cursor} max_count={page_size}.")
        videos_result = await provider.list_videos(
            token,
            business_id=business_id,
            cursor=cursor,
            max_count=page_size,
        )
        if not videos_result.success:
            if _is_tiktok_business_token_error(videos_result):
                trace.append("Detectado error 40105 en listado de videos. Intentando refresh automatico...")
                refreshed, refreshed_token, refresh_message = await auto_refresh_tiktok_business_access_token(db, account)
                trace.append(refresh_message)
                if refreshed and refreshed_token:
                    token = refreshed_token
                    videos_result = await provider.list_videos(
                        token,
                        business_id=business_id,
                        cursor=cursor,
                        max_count=page_size,
                    )
                    if videos_result.success:
                        trace.append("Reintento de listado de videos exitoso tras refresh automatico.")
            if not videos_result.success and _is_tiktok_business_token_error(videos_result):
                trace.append(
                    "Token Business sigue invalido/revocado tras refresh. "
                    "Genera URL OAuth Business y canjea auth_code nuevo."
                )
            trace.append(f"Error listando videos: {videos_result.message}")
            return ProviderResult(
                success=False,
                platform=PlatformEnum.tiktok_business,
                action="sync_inbox_comments",
                message=f"No se pudieron listar videos TikTok Business: {videos_result.message}",
                data={**videos_result.data, "trace": trace},
            )

        batch = [item for item in videos_result.items if isinstance(item, dict)]
        videos.extend(batch)
        meta = videos_result.data if isinstance(videos_result.data, dict) else {}
        next_cursor = _as_int(meta.get("cursor"), default=cursor)
        has_more = _as_bool(meta.get("has_more"), default=False)
        trace.append(
            f"Videos pagina {page}: recibidos={len(batch)} acumulados={len(videos)} has_more={has_more} next_cursor={next_cursor}."
        )
        if has_more and next_cursor == cursor:
            trace.append("Cursor no avanzo en listado de videos. Se detiene para evitar ciclo.")
            break
        cursor = next_cursor

    videos = videos[: payload.max_videos]
    trace.append(f"Videos finales a procesar: {len(videos)}.")
    if not videos:
        return ProviderResult(
            success=True,
            platform=PlatformEnum.tiktok_business,
            action="sync_inbox_comments",
            message="Sincronizacion completada: no hay videos para procesar.",
            data={"created": 0, "updated": 0, "summaries": 0, "videos_scanned": 0, "trace": trace},
        )

    created_count = 0
    updated_count = 0
    summary_count = 0
    scanned_count = 0
    with_comments = 0
    errors: list[str] = []

    for idx, video in enumerate(videos, start=1):
        video_id = str(video.get("id") or "").strip()
        if not video_id:
            trace.append(f"Video #{idx}: sin id, omitido.")
            continue
        scanned_count += 1

        comment_count = _as_int(video.get("comment_count"), default=0)
        video_source_created = _parse_source_created_at(video.get("create_time"))
        title = str(video.get("title") or video.get("video_description") or "Sin titulo")
        title_preview = title[:80] + ("..." if len(title) > 80 else "")
        trace.append(
            f"Video #{idx}: id={video_id}, titulo=\"{title_preview}\", comment_count={comment_count}."
        )

        comments_result = await provider.list_comments_for_video(
            token,
            business_id=business_id,
            video_id=video_id,
            max_count=payload.comments_per_video,
        )
        if not comments_result.success:
            if _is_tiktok_business_token_error(comments_result):
                trace.append(f"Video #{idx}: error 40105 en comentarios. Intentando refresh automatico...")
                refreshed, refreshed_token, refresh_message = await auto_refresh_tiktok_business_access_token(db, account)
                trace.append(refresh_message)
                if refreshed and refreshed_token:
                    token = refreshed_token
                    comments_result = await provider.list_comments_for_video(
                        token,
                        business_id=business_id,
                        video_id=video_id,
                        max_count=payload.comments_per_video,
                    )
                    if comments_result.success:
                        trace.append(f"Video #{idx}: reintento de comentarios exitoso tras refresh automatico.")
            if not comments_result.success:
                errors.append(f"{video_id}: {comments_result.message}")
                trace.append(f"Video #{idx}: fallo listando comentarios: {comments_result.message}")
                if comment_count > 0:
                    created, _ = _upsert_tiktok_business_comment_summary(
                        db,
                        business_id=business_id,
                        video=video,
                        source_created_at=video_source_created,
                    )
                    if created:
                        summary_count += 1
                    else:
                        updated_count += 1
                continue

        comments = [item for item in comments_result.items if isinstance(item, dict)]
        trace.append(f"Video #{idx}: comentarios recibidos={len(comments)}.")
        if comments:
            with_comments += 1

        saved_for_video = 0
        for item in comments:
            comment_id = str(
                item.get("id")
                or item.get("comment_id")
                or item.get("cid")
                or ""
            ).strip()
            if not comment_id:
                continue

            text = str(item.get("text") or item.get("content") or "").strip()
            if not text:
                continue

            user = item.get("user")
            user_name = None
            user_id = None
            avatar = None
            if isinstance(user, dict):
                user_name = user.get("username") or user.get("display_name") or user.get("nickname")
                user_id = user.get("id") or user.get("uid")
                avatar = user.get("avatar_url")

            author_name = (
                user_name
                or item.get("author_name")
                or item.get("username")
                or "TikTok Business user"
            )
            author_id = user_id or item.get("author_id") or item.get("open_id")
            created_at = _parse_source_created_at(item.get("create_time"))

            created, _ = _upsert_inbox_comment(
                db,
                platform=PlatformEnum.tiktok_business,
                external_id=comment_id,
                thread_id=video_id,
                author_id=str(author_id) if author_id else None,
                author_name=str(author_name) if author_name else "TikTok Business user",
                author_avatar_url=str(avatar) if avatar else None,
                text=text,
                source_created_at=created_at,
                raw_payload={
                    "source": "tiktok_business",
                    "business_id": business_id,
                    "video": video,
                    "comment": item,
                },
            )
            if created:
                created_count += 1
            else:
                updated_count += 1
            saved_for_video += 1

        if saved_for_video == 0 and comment_count > 0:
            created, _ = _upsert_tiktok_business_comment_summary(
                db,
                business_id=business_id,
                video=video,
                source_created_at=video_source_created,
            )
            if created:
                summary_count += 1
            else:
                updated_count += 1
            trace.append(f"Video #{idx}: sin texto util; se guardo resumen.")
        else:
            trace.append(f"Video #{idx}: comentarios guardados={saved_for_video}.")

    db.commit()
    trace.append("Commit en base de datos completado.")

    message = (
        "Sincronizacion TikTok Business finalizada. "
        f"Creados: {created_count}, actualizados: {updated_count}, resumenes: {summary_count}, "
        f"videos revisados: {scanned_count}."
    )
    if errors:
        message += f" Videos con error: {len(errors)}."

    return ProviderResult(
        success=True,
        platform=PlatformEnum.tiktok_business,
        action="sync_inbox_comments",
        message=message,
        data={
            "created": created_count,
            "updated": updated_count,
            "summaries": summary_count,
            "videos_scanned": scanned_count,
            "videos_with_comments": with_comments,
            "errors": errors[:20],
            "trace": trace,
        },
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
