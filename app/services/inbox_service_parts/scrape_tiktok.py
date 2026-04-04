"""TikTok (non-business) scraping and comment sync workflows."""

from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import InboxItem
from app.providers.tiktok import TikTokProvider
from app.schemas import InboxScrapeRequest, PlatformEnum, ProviderResult, TikTokInboxSyncRequest
from app.services.account_service import get_account_or_404

from .common import (
    _as_int,
    _decrypt_optional,
    _extract_video_title,
    _extract_video_url,
    _parse_raw_payload,
    _parse_source_created_at,
)
from .scrape_utils import (
    _collect_possible_comments_from_json_tree,
    _extract_embedded_json_blocks,
    _persist_scrape_last,
)
from .store import _upsert_inbox_comment, _upsert_tiktok_comment_summary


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
        f"actualizados: {updated_count}, resumenes: {summary_count}, videos revisados: {scanned_count}."
    )
    if errors:
        message += f" Videos con error: {len(errors)}."
    if summary_count > 0 and created_count == 0:
        message += " Nota: TikTok no entrego texto de comentarios; se guardaron resumenes por video."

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

