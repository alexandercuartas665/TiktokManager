"""TikTok Business inbox synchronization workflow."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.providers.tiktok_business import TikTokBusinessProvider
from app.schemas import PlatformEnum, ProviderResult, TikTokBusinessInboxSyncRequest
from app.services.account_service import auto_refresh_tiktok_business_access_token, get_account_or_404

from .common import (
    _as_bool,
    _as_int,
    _decrypt_optional,
    _is_tiktok_business_token_error,
    _parse_source_created_at,
    _resolve_tiktok_business_id,
)
from .store import _upsert_inbox_comment, _upsert_tiktok_business_comment_summary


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

