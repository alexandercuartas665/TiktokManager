import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SocialVideo
from app.providers.tiktok import TikTokProvider
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import (
    PlatformEnum,
    ProviderResult,
    TikTokBusinessVideoSyncRequest,
    TikTokVideoSyncRequest,
    VideoItemResponse,
)
from app.security import decrypt_token
from app.services.account_service import auto_refresh_tiktok_business_access_token, get_account_or_404


def _decrypt_optional(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return decrypt_token(value)
    except ValueError:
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


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 1_000_000_000_000:
            timestamp = timestamp / 1000.0
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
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


def to_video_response(item: SocialVideo) -> VideoItemResponse:
    return VideoItemResponse.model_validate(item)


def list_videos(
    db: Session,
    *,
    platform: PlatformEnum | None = None,
    limit: int = 200,
) -> list[VideoItemResponse]:
    final_limit = max(1, min(1000, limit))
    query = select(SocialVideo).order_by(SocialVideo.synced_at.desc(), SocialVideo.id.desc()).limit(final_limit)
    if platform:
        query = query.where(SocialVideo.platform == platform.value)
    rows = db.execute(query).scalars().all()
    return [to_video_response(row) for row in rows]


def _upsert_video(
    db: Session,
    *,
    platform: PlatformEnum,
    video: dict[str, object],
) -> bool:
    external_id = str(video.get("id") or "").strip()
    if not external_id:
        return False

    existing = db.execute(
        select(SocialVideo).where(
            SocialVideo.platform == platform.value,
            SocialVideo.external_id == external_id,
        )
    ).scalar_one_or_none()

    now = datetime.now(timezone.utc)
    title = video.get("title")
    description = video.get("video_description")
    share_url = video.get("share_url")
    embed_link = video.get("embed_link")
    cover_image_url = video.get("cover_image_url")

    if existing:
        existing.title = str(title).strip() if isinstance(title, str) and title.strip() else None
        existing.description = str(description).strip() if isinstance(description, str) and description.strip() else None
        existing.share_url = str(share_url).strip() if isinstance(share_url, str) and share_url.strip() else None
        existing.embed_link = str(embed_link).strip() if isinstance(embed_link, str) and embed_link.strip() else None
        existing.cover_image_url = str(cover_image_url).strip() if isinstance(cover_image_url, str) and cover_image_url.strip() else None
        existing.source_created_at = _parse_datetime(video.get("create_time"))
        existing.comment_count = _as_int(video.get("comment_count"), default=0)
        existing.like_count = _as_int(video.get("like_count"), default=0)
        existing.view_count = _as_int(video.get("view_count"), default=0)
        existing.raw_payload = json.dumps(video, ensure_ascii=False)
        existing.synced_at = now
        existing.updated_at = now
        return False

    row = SocialVideo(
        platform=platform.value,
        external_id=external_id,
        title=str(title).strip() if isinstance(title, str) and title.strip() else None,
        description=str(description).strip() if isinstance(description, str) and description.strip() else None,
        share_url=str(share_url).strip() if isinstance(share_url, str) and share_url.strip() else None,
        embed_link=str(embed_link).strip() if isinstance(embed_link, str) and embed_link.strip() else None,
        cover_image_url=str(cover_image_url).strip() if isinstance(cover_image_url, str) and cover_image_url.strip() else None,
        source_created_at=_parse_datetime(video.get("create_time")),
        comment_count=_as_int(video.get("comment_count"), default=0),
        like_count=_as_int(video.get("like_count"), default=0),
        view_count=_as_int(video.get("view_count"), default=0),
        raw_payload=json.dumps(video, ensure_ascii=False),
        synced_at=now,
        updated_at=now,
    )
    db.add(row)
    return True


def _build_simulated_videos(max_videos: int) -> list[dict[str, object]]:
    total = max(1, min(max_videos, 5))
    base_now = datetime.now(timezone.utc)
    output: list[dict[str, object]] = []
    for idx in range(total):
        video_id = f"simvid_{uuid4().hex[:12]}"
        output.append(
            {
                "id": video_id,
                "title": f"Video simulado #{idx + 1}",
                "video_description": f"Descripcion de demo para video {idx + 1}",
                "create_time": int((base_now - timedelta(days=idx)).timestamp()),
                "share_url": f"https://www.tiktok.com/@demo/video/{video_id}",
                "embed_link": f"https://www.tiktok.com/embed/v2/{video_id}",
                "cover_image_url": "https://example.com/cover.jpg",
                "comment_count": idx + 1,
                "like_count": (idx + 1) * 7,
                "view_count": (idx + 1) * 100,
            }
        )
    return output


def _resolve_business_id(account, incoming_business_id: str | None) -> str:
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


async def sync_tiktok_videos(db: Session, payload: TikTokVideoSyncRequest) -> ProviderResult:
    trace: list[str] = []
    trace.append("Inicio sync videos TikTok.")
    settings = get_settings()

    account = get_account_or_404(db, PlatformEnum.tiktok)
    trace.append("Cuenta TikTok encontrada.")
    if not account.enabled:
        trace.append("Cuenta deshabilitada.")
        raise HTTPException(status_code=400, detail="La cuenta tiktok esta deshabilitada.")

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        trace.append("No hay access token.")
        raise HTTPException(status_code=400, detail="No hay access token disponible para tiktok.")
    trace.append("Access token disponible.")

    videos: list[dict[str, object]]
    if settings.simulation_mode:
        trace.append("SIMULATION_MODE=true. Se generan videos simulados.")
        videos = _build_simulated_videos(payload.max_videos)
    else:
        provider = TikTokProvider(PlatformEnum.tiktok)
        trace.append(f"Solicitando videos a TikTok (max_videos={payload.max_videos}, page_size<=20).")
        videos = []
        cursor = 0
        has_more = True
        page = 0
        max_pages = 50

        while has_more and len(videos) < payload.max_videos and page < max_pages:
            page += 1
            remaining = payload.max_videos - len(videos)
            page_size = max(1, min(20, remaining))
            trace.append(
                f"Pagina {page}: solicitando videos (cursor={cursor}, max_count={page_size})."
            )

            result = await provider.list_videos(token, cursor=cursor, max_count=page_size)
            if not result.success:
                trace.append(f"Error listando videos: {result.message}")
                return ProviderResult(
                    success=False,
                    platform=PlatformEnum.tiktok,
                    action="sync_videos",
                    message=f"No se pudieron sincronizar videos: {result.message}",
                    data={**result.data, "trace": trace},
                )

            page_videos = [item for item in result.items if isinstance(item, dict)]
            videos.extend(page_videos)

            meta = result.data if isinstance(result.data, dict) else {}
            next_cursor = _as_int(meta.get("cursor"), default=cursor)
            has_more = _as_bool(meta.get("has_more"), default=False)
            trace.append(
                f"Pagina {page}: recibidos={len(page_videos)}, acumulados={len(videos)}, has_more={has_more}, next_cursor={next_cursor}."
            )

            if has_more and next_cursor == cursor:
                trace.append(
                    "Cursor no avanzo aunque has_more=true. Se detiene para evitar ciclo infinito."
                )
                break
            cursor = next_cursor

            if not page_videos and not has_more:
                break

        videos = videos[: payload.max_videos]
        trace.append(f"Videos totales recibidos: {len(videos)}.")

    created = 0
    updated = 0
    scanned = 0
    for idx, video in enumerate(videos[: payload.max_videos], start=1):
        video_id = str(video.get("id") or "").strip()
        if not video_id:
            trace.append(f"Video #{idx}: sin id, omitido.")
            continue
        scanned += 1
        title = str(video.get("title") or video.get("video_description") or "Sin titulo")
        trace.append(f"Video #{idx}: id={video_id} titulo=\"{title[:80]}\".")
        was_created = _upsert_video(db, platform=PlatformEnum.tiktok, video=video)
        if was_created:
            created += 1
        else:
            updated += 1

    db.commit()
    trace.append("Persistencia de videos completada.")

    message = (
        f"Sincronizacion de videos finalizada. Escaneados: {scanned}, "
        f"creados: {created}, actualizados: {updated}."
    )
    return ProviderResult(
        success=True,
        platform=PlatformEnum.tiktok,
        action="sync_videos",
        message=message,
        data={
            "scanned": scanned,
            "created": created,
            "updated": updated,
            "trace": trace,
        },
    )


async def sync_tiktok_business_videos(db: Session, payload: TikTokBusinessVideoSyncRequest) -> ProviderResult:
    trace: list[str] = []
    trace.append("Inicio sync videos TikTok Business.")
    settings = get_settings()

    account = get_account_or_404(db, PlatformEnum.tiktok_business)
    trace.append("Cuenta TikTok Business encontrada.")
    if not account.enabled:
        trace.append("Cuenta deshabilitada.")
        raise HTTPException(status_code=400, detail="La cuenta tiktok-business esta deshabilitada.")

    token = _decrypt_optional(account.token_encrypted)
    if not token:
        trace.append("No hay access token.")
        raise HTTPException(status_code=400, detail="No hay access token disponible para tiktok-business.")
    trace.append("Access token disponible.")

    business_id = _resolve_business_id(account, payload.business_id)
    trace.append(f"business_id={business_id}.")

    videos: list[dict[str, object]]
    if settings.simulation_mode:
        trace.append("SIMULATION_MODE=true. Se generan videos simulados.")
        videos = _build_simulated_videos(payload.max_videos)
    else:
        provider = TikTokBusinessProvider(PlatformEnum.tiktok_business)
        trace.append(
            f"Solicitando videos a TikTok Business (max_videos={payload.max_videos}, page_size<=20)."
        )
        videos = []
        cursor = 0
        has_more = True
        page = 0
        max_pages = 50

        while has_more and len(videos) < payload.max_videos and page < max_pages:
            page += 1
            remaining = payload.max_videos - len(videos)
            page_size = max(1, min(20, remaining))
            trace.append(
                f"Pagina {page}: solicitando videos Business (cursor={cursor}, max_count={page_size})."
            )

            result = await provider.list_videos(
                token,
                business_id=business_id,
                cursor=cursor,
                max_count=page_size,
            )
            if not result.success:
                if _is_tiktok_business_token_error(result):
                    trace.append("Detectado error 40105 en videos. Intentando refresh automatico del token...")
                    refreshed, refreshed_token, refresh_message = await auto_refresh_tiktok_business_access_token(db, account)
                    trace.append(refresh_message)
                    if refreshed and refreshed_token:
                        token = refreshed_token
                        result = await provider.list_videos(
                            token,
                            business_id=business_id,
                            cursor=cursor,
                            max_count=page_size,
                        )
                        if result.success:
                            trace.append("Reintento de listado de videos exitoso tras refresh automatico.")
                if not result.success:
                    if _is_tiktok_business_token_error(result):
                        trace.append(
                            "Token Business sigue invalido/revocado tras refresh. "
                            "Genera URL OAuth Business y canjea un auth_code nuevo."
                        )
                trace.append(f"Error listando videos: {result.message}")
                return ProviderResult(
                    success=False,
                    platform=PlatformEnum.tiktok_business,
                    action="sync_videos",
                    message=f"No se pudieron sincronizar videos: {result.message}",
                    data={**result.data, "trace": trace},
                )

            page_videos = [item for item in result.items if isinstance(item, dict)]
            videos.extend(page_videos)

            meta = result.data if isinstance(result.data, dict) else {}
            next_cursor = _as_int(meta.get("cursor"), default=cursor)
            has_more = _as_bool(meta.get("has_more"), default=False)
            trace.append(
                f"Pagina {page}: recibidos={len(page_videos)}, acumulados={len(videos)}, has_more={has_more}, next_cursor={next_cursor}."
            )

            if has_more and next_cursor == cursor:
                trace.append("Cursor no avanzo aunque has_more=true. Se detiene para evitar ciclo infinito.")
                break
            cursor = next_cursor

            if not page_videos and not has_more:
                break

        videos = videos[: payload.max_videos]
        trace.append(f"Videos totales recibidos: {len(videos)}.")

    created = 0
    updated = 0
    scanned = 0
    for idx, video in enumerate(videos[: payload.max_videos], start=1):
        video_id = str(video.get("id") or "").strip()
        if not video_id:
            trace.append(f"Video #{idx}: sin id, omitido.")
            continue
        scanned += 1
        title = str(video.get("title") or video.get("video_description") or "Sin titulo")
        trace.append(f"Video #{idx}: id={video_id} titulo=\"{title[:80]}\".")
        was_created = _upsert_video(db, platform=PlatformEnum.tiktok_business, video=video)
        if was_created:
            created += 1
        else:
            updated += 1

    db.commit()
    trace.append("Persistencia de videos completada.")

    message = (
        f"Sincronizacion de videos Business finalizada. Escaneados: {scanned}, "
        f"creados: {created}, actualizados: {updated}."
    )
    return ProviderResult(
        success=True,
        platform=PlatformEnum.tiktok_business,
        action="sync_videos",
        message=message,
        data={
            "scanned": scanned,
            "created": created,
            "updated": updated,
            "trace": trace,
        },
    )
